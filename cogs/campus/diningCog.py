"""BU Dining hours and menus.

Data comes from bu.edu/dining (server-rendered HTML, parsed with BeautifulSoup):

* Hall pages (marciano / warren / west): 7 days of date-specific hours plus
  today's menu inline; other days come from a ``?menu_day=YYYY-MM-DD``
  fragment with the same markup.
* The Open Now page: one *generic* schedule per location (not per date). The
  open/closed flag on that page is filled in by JS, so we compute it ourselves.
* Fenway is run by Sodexo, whose site disallows automated access, so Fenway is
  link-only (``source="linkout"``). Its hours still come from the Open Now page.

The parsers at the top of this module are pure functions so they can be tested
without Discord or the network (see tests/test_dining.py).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time as monotonic_time
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import aiohttp
import discord
from bs4 import BeautifulSoup, Tag
from discord import app_commands
from discord.ext import commands

if TYPE_CHECKING:
    from bot import Context, TerrierBot

log = logging.getLogger(__name__)

EASTERN = ZoneInfo("America/New_York")

DINING_BASE_URL = "https://www.bu.edu/dining/"
OPEN_NOW_URL = DINING_BASE_URL + "open-now/"
FENWAY_MENU_URL = "https://bufenway.sodexomyway.com/en-us/locations/"

# Descriptive UA first; if bu.edu ever rejects it (403), fall back to a
# browser-like one for the rest of the cog's lifetime.
USER_AGENT = "TerrierBot/1.0 (BU Terrier Hub Discord bot; dining hours/menus; +https://www.bu.edu/dining/)"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
HTTP_TIMEOUT = aiohttp.ClientTimeout(total=20)

# The cache is the rate limiter: every member's command reads from here.
PAGE_TTL_SECONDS = 30 * 60
MENU_TTL_SECONDS = 30 * 60
OPEN_NOW_TTL_SECONDS = 15 * 60

VIEW_TIMEOUT_SECONDS = 5 * 60
CLOSING_SOON = timedelta(minutes=60)

DINING_USAGE = "Usage: `=dining <marciano|warren|west|fenway> [meal] [today|tomorrow]`"
HOURS_USAGE = "Usage: `=dininghours <marciano|warren|west>`"
DISCLAIMER = "Always tell the chef about allergies"
GENERIC_HOURS_CAVEAT = "Other locations show typical hours; weekends, holidays and breaks may differ."


@dataclass(frozen=True)
class HallConfig:
    key: str
    name: str
    # "bu": scraped from bu.edu/dining/location/<key>/.
    # "linkout": no fetcher (yet) — /dining just links to `url`. A real Fenway
    # fetcher can be added here if BU Dining approves a data route.
    source: Literal["bu", "linkout"]
    url: str


HALLS: dict[str, HallConfig] = {
    "marciano": HallConfig("marciano", "Marciano Commons", "bu", DINING_BASE_URL + "location/marciano/"),
    "warren": HallConfig("warren", "Warren Towers", "bu", DINING_BASE_URL + "location/warren/"),
    "west": HallConfig("west", "West Campus", "bu", DINING_BASE_URL + "location/west/"),
    "fenway": HallConfig("fenway", "Fenway Campus Center", "linkout", FENWAY_MENU_URL),
}
BU_HALLS = [h for h in HALLS.values() if h.source == "bu"]

AREAS = ("Central", "East", "West", "Fenway")
AREA_ORDER = (*AREAS, "Other")

# Dietary tag class -> short code. Vegan implies vegetarian, so V is dropped
# when VG is present. Every other tag class is treated as an allergen.
DIETARY_CODES: dict[str, str] = {"vegan": "VG", "vegetarian": "V", "gluten-free": "GF", "halal": "H"}
IGNORED_TAGS = {"cool-food"}
DIETARY_LEGEND = "`VG` vegan · `V` vegetarian · `GF` gluten-free · `H` halal"

# Loose meal-name matching for the optional `meal` argument (user intent only;
# the actual meal list always comes from the page).
MEAL_FALLBACKS: dict[str, tuple[str, ...]] = {
    "breakfast": ("brunch",),
    "lunch": ("brunch",),
    "brunch": ("breakfast", "lunch"),
}

EMBED_TOTAL_BUDGET = 5500
FIELD_VALUE_LIMIT = 1024
MAX_STATION_FIELDS = 24
ITEM_LINE_LIMIT = 300

DINING_COLOR = discord.Color.from_rgb(204, 0, 0)

_MONTHS = {
    name: i
    for i, name in enumerate(
        ["january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"],
        start=1,
    )
}
_TIME_RE = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?", re.IGNORECASE)
_DAY_HEADER_RE = re.compile(r"([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b")


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Period:
    """One open span. ``end`` may be on the next calendar day (overnight)."""

    label: str
    start: datetime
    end: datetime

    @classmethod
    def parse(cls, text: str, day: date, label: str = "") -> Period | None:
        """Parse "7:00 AM - 11:00 AM" (12h, any dash) on ``day``.

        Returns None for non-time text such as "Closed". An end at or before
        the start (e.g. "10:00 PM - 1:00 AM", "... - 12:00 AM") rolls to the
        next day.
        """
        normalized = re.sub(r"\bnoon\b", "12:00 PM", text, flags=re.IGNORECASE)
        normalized = re.sub(r"\bmidnight\b", "12:00 AM", normalized, flags=re.IGNORECASE)
        matches = _TIME_RE.findall(normalized)
        if len(matches) < 2:
            return None
        try:
            start_t, end_t = (_to_time(*m) for m in matches[:2])
        except ValueError:
            return None
        return cls._span(label, day, start_t, end_t)

    @classmethod
    def from_24h(cls, open_s: str, close_s: str, day: date, label: str = "") -> Period | None:
        """Build from Open Now's data-open/data-close ("HH:MM", 24h).

        "24:00" means midnight at the end of ``day`` (strptime can't parse it).
        Blank values mean "no hours listed" and return None.
        """
        try:
            start_t = _parse_hhmm(open_s)
            end_t = _parse_hhmm(close_s)
        except ValueError:
            return None
        if start_t is None or end_t is None:
            return None
        if end_t == "24:00":
            end_t = time(0, 0)
        if start_t == "24:00":
            start_t = time(0, 0)
        return cls._span(label, day, start_t, end_t)  # type: ignore[arg-type]

    @classmethod
    def _span(cls, label: str, day: date, start_t: time, end_t: time) -> Period:
        start = datetime.combine(day, start_t, tzinfo=EASTERN)
        end_day = day + timedelta(days=1) if end_t <= start_t else day
        end = datetime.combine(end_day, end_t, tzinfo=EASTERN)
        return cls(label=label, start=start, end=end)

    def contains(self, now: datetime) -> bool:
        return self.start <= now < self.end

    def range_text(self) -> str:
        return f"{fmt_time(self.start)} – {fmt_time(self.end)}"


def _to_time(hour_s: str, minute_s: str, ampm: str) -> time:
    hour = int(hour_s)
    minute = int(minute_s or 0)
    if not 1 <= hour <= 12 or not 0 <= minute <= 59:
        raise ValueError(f"bad 12h time {hour_s}:{minute_s} {ampm}")
    hour %= 12
    if ampm.lower() == "p":
        hour += 12
    return time(hour, minute)


def _parse_hhmm(value: str | None) -> time | str | None:
    """"07:30" -> time(7, 30); "24:00" -> "24:00" sentinel; "" -> None."""
    value = (value or "").strip()
    if not value:
        return None
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", value)
    if not m:
        raise ValueError(f"bad 24h time {value!r}")
    hour, minute = int(m.group(1)), int(m.group(2))
    if hour == 24 and minute == 0:
        return "24:00"
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"bad 24h time {value!r}")
    return time(hour, minute)


def fmt_time(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


def fmt_day(d: date) -> str:
    return f"{d:%A, %B} {d.day}"


@dataclass
class DayHours:
    day: date
    label: str  # as shown on the page, e.g. "Wednesday, December 2nd"
    periods: list[Period] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # non-time text, e.g. "Closed"

    @property
    def closed(self) -> bool:
        return not self.periods


@dataclass(frozen=True)
class MenuItem:
    name: str
    station: str
    dietary: tuple[str, ...]  # class names, e.g. ("vegan", "gluten-free")
    allergens: tuple[str, ...]  # class names, e.g. ("soy", "tree-nuts")
    calories: int | None
    warning: str = ""
    # False when the item has no allergen list at all (no nutrition data), as
    # opposed to a list that is present but empty.
    allergen_info: bool = True

    @property
    def codes(self) -> list[str]:
        tags = set(self.dietary)
        if "vegan" in tags:
            tags.discard("vegetarian")
        return [code for cls, code in DIETARY_CODES.items() if cls in tags]


@dataclass
class Meal:
    slug: str
    name: str
    times: str
    items: list[MenuItem] = field(default_factory=list)

    def period(self, day: date) -> Period | None:
        return Period.parse(self.times, day, self.name)


@dataclass
class HallPage:
    hours: list[DayHours]
    menus: dict[date, list[Meal]]  # inline menus only (normally just today)
    menu_srcs: dict[date, str]  # day -> ?menu_day= fragment URL
    skipped_days: list[str] = field(default_factory=list)  # hour headers we couldn't parse

    def day_hours(self, day: date) -> DayHours | None:
        for dh in self.hours:
            if dh.day == day:
                return dh
        return None

    @property
    def days(self) -> list[date]:
        return [dh.day for dh in self.hours]


@dataclass(frozen=True)
class Schedule:
    label: str  # "Lunch" for per-meal places, "" otherwise
    open: str  # raw data-open, "HH:MM" or ""
    close: str  # raw data-close, "HH:MM" / "24:00" or ""

    @property
    def has_hours(self) -> bool:
        return bool(self.open.strip() and self.close.strip())


@dataclass
class Place:
    name: str
    area: str  # Central / East / West / Fenway / Other
    href: str
    schedules: list[Schedule]

    @property
    def slug(self) -> str:
        parts = [p for p in urlparse(self.href).path.split("/") if p]
        if "location" in parts:
            idx = parts.index("location")
            if idx + 1 < len(parts):
                return parts[idx + 1]
        return parts[-1] if parts else ""

    @property
    def has_hours(self) -> bool:
        return any(s.has_hours for s in self.schedules)

    def periods(self, around: date) -> list[Period]:
        """Generic schedule laid out on the day before/of/after ``around``
        (yesterday's overnight spans matter at 12:30 AM)."""
        out: list[Period] = []
        for offset in (-1, 0, 1):
            day = around + timedelta(days=offset)
            for s in self.schedules:
                p = Period.from_24h(s.open, s.close, day, s.label)
                if p is not None:
                    out.append(p)
        return sorted(out, key=lambda p: p.start)


@dataclass(frozen=True)
class Status:
    open: bool
    current: Period | None
    next: Period | None
    closes_at: datetime | None  # end of the contiguous run of periods we're in


# ---------------------------------------------------------------------------
# Parsers (pure)
# ---------------------------------------------------------------------------


def _soup(source: str | Tag) -> Tag:
    if isinstance(source, Tag):
        return source
    try:
        return BeautifulSoup(source, "lxml")
    except Exception:  # lxml missing/broken: stdlib parser still works, just slower
        return BeautifulSoup(source, "html.parser")


def _text(node: Tag | None) -> str:
    return " ".join(node.get_text(" ", strip=True).split()) if node is not None else ""


def infer_date(month: int, day: int, today: date) -> date | None:
    """The hours list has no year: pick the year that puts the date nearest
    ``today`` (so "January 2nd" seen on Dec 30 is next year)."""
    best: date | None = None
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            candidate = date(year, month, day)
        except ValueError:
            continue
        if best is None or abs((candidate - today).days) < abs((best - today).days):
            best = candidate
    return best


def parse_day_header(text: str, today: date) -> date | None:
    for name, num in _DAY_HEADER_RE.findall(text):
        month = _MONTHS.get(name.lower()) or next(
            (v for k, v in _MONTHS.items() if len(name) >= 3 and k.startswith(name.lower())), None
        )
        if month:
            return infer_date(month, int(num), today)
    return None


def parse_hours(source: str | Tag, today: date, skipped: list[str] | None = None) -> list[DayHours]:
    soup = _soup(source)
    days: list[DayHours] = []
    for header in soup.select("h4.location-single-hours-day"):
        label = _text(header)
        day = parse_day_header(label, today)
        if day is None:
            if skipped is not None:
                skipped.append(label)
            continue
        dh = DayHours(day=day, label=label)
        hours_list = _following_hours_list(header)
        if hours_list is not None:
            for group in hours_list.select("li.location-hours-daygroup"):
                meal = _text(group.select_one("h5.daygroup-days"))
                times = _text(group.select_one("span.daygroup-times"))
                period = Period.parse(times, day, meal)
                if period is not None:
                    dh.periods.append(period)
                else:
                    note = " ".join(x for x in (meal, times) if x) or _text(group)
                    if note:
                        dh.notes.append(note)
            if not hours_list.select("li.location-hours-daygroup"):
                stray = _text(hours_list)
                if stray:
                    dh.notes.append(stray)
        dh.periods.sort(key=lambda p: p.start)
        days.append(dh)
    days.sort(key=lambda d: d.day)
    return days


def _following_hours_list(header: Tag) -> Tag | None:
    """The ol.location-single-hours-list after ``header``, but not past the
    next day's header (a closed day might have no list at all)."""
    for sib in header.find_next_siblings():
        if not isinstance(sib, Tag):
            continue
        classes = sib.get("class") or []
        if sib.name == "h4" and "location-single-hours-day" in classes:
            return None
        if sib.name == "ol" and "location-single-hours-list" in classes:
            return sib
    return None


def parse_meals(source: str | Tag) -> list[Meal]:
    """Parse ``li.menu-meal-period`` blocks from a hall page node or a
    ``?menu_day=`` fragment (same markup, no wrapper)."""
    root = _soup(source)
    meals: list[Meal] = []
    for period in root.select("li.menu-meal-period"):
        name_el = period.select_one(".js-meal-period-name")
        name = _text(name_el)
        slug = (name_el.get("data-meal-period-slug") if name_el is not None else None) or name.lower()
        meal = Meal(slug=str(slug), name=name or str(slug).title(), times=_text(period.select_one(".js-meal-period-times")))
        for li in period.select("li.menu-item"):
            item = _parse_item(li)
            if item is not None:
                meal.items.append(item)
        meals.append(meal)
    return meals


def _parse_item(li: Tag) -> MenuItem | None:
    name = _text(li.select_one("h4.menu-item-title"))
    if not name:
        return None
    station = _text(li.select_one("strong.js-sortby-station"))

    dietary: list[str] = []
    allergens: list[str] = []

    # Dietary tags show up twice per item (card + nutrition panel); allergens
    # live in the nutrition panel's own list. Anything that isn't a known
    # dietary tag is treated as an allergen wherever it appears.
    for tag_li in li.select(".menu-item-dietary-restriction li, .nutrition-facts-allergens li"):
        for tag_class in tag_li.get("class") or []:
            if tag_class in IGNORED_TAGS:
                continue
            target = dietary if tag_class in DIETARY_CODES else allergens
            if tag_class not in target:
                target.append(tag_class)

    calories: int | None = None
    cals_text = _text(li.select_one(".menu-nutrition-cals strong")).replace(",", "")
    if re.fullmatch(r"\d+", cals_text):
        calories = int(cals_text)

    # An item can carry several warnings: a "Notice:" substitution aside
    # (usually empty) and a "menu-nodata" one ("Nutrition data is unavailable…",
    # "Nutrition varies with options."), which may or may not also have the
    # menu-warning class.
    warnings: list[str] = []
    for warn_el in li.select("aside.menu-warning, aside.menu-nodata"):
        text = re.sub(r"^\s*notice:\s*", "", _text(warn_el), flags=re.IGNORECASE).strip()
        if text and text not in warnings:
            warnings.append(text)

    return MenuItem(
        name=name,
        station=station,
        dietary=tuple(dietary),
        allergens=tuple(allergens),
        calories=calories,
        warning=" ".join(warnings),
        allergen_info=bool(allergens) or li.select_one(".nutrition-facts-allergens") is not None,
    )


def parse_page(source: str | Tag, today: date) -> HallPage:
    """Parse a full hall page: hours + the inline menu(s). Empty ``ol``s that
    only carry ``data-menu-src`` (the other days) are recorded, not parsed."""
    soup = _soup(source)
    skipped: list[str] = []
    hours = parse_hours(soup, today, skipped)
    menus: dict[date, list[Meal]] = {}
    menu_srcs: dict[date, str] = {}
    for ol in soup.select("ol.js-menu-bydate"):
        try:
            day = date.fromisoformat(str(ol.get("data-menudate") or "").strip())
        except ValueError:
            continue
        src = ol.get("data-menu-src")
        if src:
            menu_srcs[day] = str(src)
        if ol.select_one("li.menu-meal-period") is not None:
            menus[day] = parse_meals(ol)
    return HallPage(hours=hours, menus=menus, menu_srcs=menu_srcs, skipped_days=skipped)


def parse_open_now(source: str | Tag) -> list[Place]:
    soup = _soup(source)
    places: list[Place] = []
    for li in soup.select("li.dining-opennow-item"):
        # The <span> inside the title is the suffix ("at the GSU").
        name = _text(li.select_one("h3.js-sortby-title"))
        if not name:
            continue
        area = _text(li.select_one(".dining-opennow-campus span"))
        if area not in AREAS:
            area = "Other"
        link = li.select_one("a.js-openitem-wrap")
        href = str(link.get("href") or "") if link is not None else ""
        schedules: list[Schedule] = []
        for div in li.select("div.dining-opennow-schedule"):
            label = _text(div.select_one("strong")).rstrip(":").strip()
            schedules.append(
                Schedule(label=label, open=str(div.get("data-open") or ""), close=str(div.get("data-close") or ""))
            )
        places.append(Place(name=name, area=area, href=href, schedules=schedules))
    return places


# ---------------------------------------------------------------------------
# Status / selection logic (pure)
# ---------------------------------------------------------------------------


def status_for_periods(periods: list[Period], now: datetime) -> Status:
    ordered = sorted(periods, key=lambda p: p.start)
    current = next((p for p in ordered if p.contains(now)), None)
    upcoming = next((p for p in ordered if p.start > now), None)
    if current is None:
        return Status(open=False, current=None, next=upcoming, closes_at=None)
    # Follow back-to-back meals (Lunch 11–5 then Dinner 5–9) to the real close.
    closes_at = current.end
    extended = True
    while extended:
        extended = False
        for p in ordered:
            if p.start <= closes_at < p.end:
                closes_at = p.end
                extended = True
    upcoming = next((p for p in ordered if p.start >= closes_at), None)
    return Status(open=True, current=current, next=upcoming, closes_at=closes_at)


def hall_status(hours: list[DayHours], now: datetime) -> Status:
    return status_for_periods([p for dh in hours for p in dh.periods], now)


def status_text(status: Status, now: datetime) -> str:
    if status.open and status.current is not None:
        what = f"{status.current.label} " if status.current.label else ""
        return f"Open — {what}until {fmt_time(status.current.end)}"
    if status.next is not None:
        return f"Closed — {opens_phrase(status.next, now)}"
    return "Closed — no upcoming hours listed"


def opens_phrase(p: Period, now: datetime) -> str:
    when = ""
    delta_days = (p.start.date() - now.date()).days
    if delta_days == 1:
        when = "tomorrow "
    elif delta_days > 1:
        when = f"{p.start:%A} "
    meal = f"for {p.label} " if p.label else ""
    return f"opens {when}{meal}at {fmt_time(p.start)}"


def pick_meal(meals: list[Meal], day: date, now: datetime) -> int:
    """Default meal: for today, the current meal if open, else the next one,
    else the last; for other days, the first."""
    if not meals:
        return 0
    if day != now.date():
        return 0
    spans = [(i, m.period(day)) for i, m in enumerate(meals)]
    spans = [(i, p) for i, p in spans if p is not None]
    for i, p in spans:
        if p.contains(now):
            return i
    for i, p in sorted(spans, key=lambda ip: ip[1].start):
        if p.start > now:
            return i
    return len(meals) - 1


def find_meal(meals: list[Meal], wanted: str) -> int | None:
    wanted = wanted.strip().lower()
    if not wanted:
        return None
    for i, m in enumerate(meals):
        if wanted in (m.slug.lower(), m.name.lower()):
            return i
    for i, m in enumerate(meals):
        if m.name.lower().startswith(wanted) or m.slug.lower().startswith(wanted):
            return i
    for alt in MEAL_FALLBACKS.get(wanted, ()):
        for i, m in enumerate(meals):
            if alt in (m.slug.lower(), m.name.lower()):
                return i
    return None


@dataclass
class OpenEntry:
    place: Place
    text: str  # "until 8:00 PM" / "Lunch until 5:00 PM"
    closing_soon: bool
    closes_at: datetime


@dataclass
class OpenNowReport:
    open_by_area: dict[str, list[OpenEntry]]
    upcoming: list[tuple[Place, Period]]  # soonest first; only used when nothing is open
    no_hours: list[Place]
    overridden: list[str]  # hall keys whose date-specific hours were used

    @property
    def any_open(self) -> bool:
        return any(self.open_by_area.values())


def hall_key_for(place: Place) -> str | None:
    slug = place.slug
    hall = HALLS.get(slug)
    return hall.key if hall is not None and hall.source == "bu" else None


def build_open_now(
    places: list[Place],
    hall_hours: dict[str, list[DayHours]],
    now: datetime,
    area: str | None = None,
) -> OpenNowReport:
    report = OpenNowReport(open_by_area={a: [] for a in AREA_ORDER}, upcoming=[], no_hours=[], overridden=[])
    for place in places:
        if area is not None and place.area != area:
            continue
        key = hall_key_for(place)
        if key is not None and key in hall_hours:
            periods = [p for dh in hall_hours[key] for p in dh.periods]
            report.overridden.append(key)
        elif place.has_hours:
            periods = place.periods(now.date())
        else:
            report.no_hours.append(place)
            continue
        st = status_for_periods(periods, now)
        if st.open and st.current is not None and st.closes_at is not None:
            what = f"{st.current.label} " if st.current.label else ""
            report.open_by_area[place.area].append(
                OpenEntry(
                    place=place,
                    text=f"{what}until {fmt_time(st.current.end)}",
                    closing_soon=st.closes_at - now <= CLOSING_SOON,
                    closes_at=st.closes_at,
                )
            )
        elif st.next is not None:
            report.upcoming.append((place, st.next))
    for entries in report.open_by_area.values():
        entries.sort(key=lambda e: e.place.name.lower())
    report.upcoming.sort(key=lambda pp: pp[1].start)
    return report


# ---------------------------------------------------------------------------
# Embeds (pure)
# ---------------------------------------------------------------------------


def _footer(updated: datetime | None, stale: bool, *, disclaimer: bool = True) -> str:
    parts = [DISCLAIMER] if disclaimer else []
    parts.append("data from bu.edu")
    if updated is not None:
        parts.append(f"updated {fmt_time(updated.astimezone(EASTERN))}")
    text = " · ".join(parts)
    return text + (" (stale)" if stale else "")


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def item_line(item: MenuItem, *, show_allergens: bool) -> str:
    line = f"- {discord.utils.escape_markdown(item.name)}"
    codes = item.codes
    if codes:
        line += f" `{' '.join(codes)}`"
    if item.calories is not None:
        line += f" — {item.calories} cal"
    if item.warning:
        line += f" ⚠️ {discord.utils.escape_markdown(item.warning)}"
    if show_allergens:
        if item.allergens:
            line += "\n  ↳ contains: " + ", ".join(a.replace("-", " ") for a in item.allergens)
        elif item.allergen_info:
            line += "\n  ↳ contains: none listed"
        else:
            line += "\n  ↳ allergen info unavailable — ask a manager"
    return _clip(line, ITEM_LINE_LIMIT)


def pack_lines(lines: list[str], limit: int = FIELD_VALUE_LIMIT) -> str:
    """Join as many lines as fit in ``limit``, ending with "+N more"."""
    reserve = len(f"\n+{len(lines)} more")
    out: list[str] = []
    used = 0
    for line in lines:
        add = len(line) + (1 if out else 0)
        is_last = len(out) == len(lines) - 1
        if used + add + (0 if is_last else reserve) > limit:
            break
        out.append(line)
        used += add
    hidden = len(lines) - len(out)
    if hidden:
        out.append(f"+{hidden} more")
    return "\n".join(out) or "​"


def build_menu_embed(
    hall: HallConfig,
    day: date,
    meal: Meal,
    *,
    show_allergens: bool = False,
    updated: datetime | None = None,
    stale: bool = False,
    note: str | None = None,
) -> discord.Embed:
    desc = [f"{fmt_day(day)} — {meal.times}" if meal.times else fmt_day(day)]
    if note:
        desc.append(f"_{note}_")
    desc.append(DIETARY_LEGEND)
    embed = discord.Embed(
        title=f"{hall.name} — {meal.name}",
        url=hall.url,
        description="\n".join(desc),
        color=DINING_COLOR,
    )
    embed.set_footer(text=_footer(updated, stale))

    stations: dict[str, list[MenuItem]] = {}
    for item in meal.items:
        stations.setdefault(item.station or "Other", []).append(item)

    if not stations:
        embed.add_field(name="No items", value="No dishes are listed for this meal.", inline=False)
        return embed

    names = list(stations)
    note_reserve = 200  # room for the "+N more stations" field
    added = 0
    for station in names:
        if added >= MAX_STATION_FIELDS:
            break
        value = pack_lines([item_line(i, show_allergens=show_allergens) for i in stations[station]])
        fname = _clip(station, 256)
        if len(embed) + len(fname) + len(value) > EMBED_TOTAL_BUDGET - note_reserve:
            # Try a shorter version of this station before giving up.
            room = EMBED_TOTAL_BUDGET - note_reserve - len(embed) - len(fname)
            if room < 80:
                break
            value = pack_lines([item_line(i, show_allergens=show_allergens) for i in stations[station]], room)
        embed.add_field(name=fname, value=value, inline=False)
        added += 1

    rest = names[added:]
    if rest:
        more = _clip(f"+{len(rest)} more station{'s' if len(rest) != 1 else ''}: " + ", ".join(rest), 180)
        embed.add_field(name="More", value=more, inline=False)
    return embed


def build_closed_embed(hall: HallConfig, dh: DayHours, *, updated: datetime | None, stale: bool) -> discord.Embed:
    lines = [f"{hall.name} has no meal hours listed for {fmt_day(dh.day)}."]
    if dh.notes:
        lines.append("Posted: " + "; ".join(dh.notes))
    embed = discord.Embed(title=f"{hall.name} — Closed", url=hall.url, description="\n".join(lines), color=DINING_COLOR)
    embed.set_footer(text=_footer(updated, stale))
    return embed


def build_hours_embed(
    hall: HallConfig, hours: list[DayHours], now: datetime, *, updated: datetime | None, stale: bool
) -> discord.Embed:
    st = hall_status(hours, now)
    embed = discord.Embed(
        title=f"{hall.name} — Hours",
        url=hall.url,
        description=status_text(st, now),
        color=DINING_COLOR,
    )
    for dh in hours[:24]:
        name = fmt_day(dh.day) + (" (today)" if dh.day == now.date() else "")
        if dh.periods:
            value = "\n".join(
                f"{p.label + ': ' if p.label else ''}{p.range_text()}" for p in dh.periods
            )
        else:
            value = "Closed" + (f" ({'; '.join(dh.notes)})" if dh.notes else "")
        embed.add_field(name=("📍 " if dh.day == now.date() else "") + name, value=_clip(value, 1024), inline=False)
    embed.set_footer(text=_footer(updated, stale, disclaimer=False))
    return embed


def build_open_now_embed(
    report: OpenNowReport,
    now: datetime,
    *,
    area: str | None,
    updated: datetime | None,
    stale: bool,
) -> discord.Embed:
    title = "Open right now" + (f" — {area}" if area else "")
    desc = [f"As of {now:%A} {fmt_time(now)}"]
    if report.any_open:
        desc.append("⚠️ = closes within the hour")
    else:
        desc.append("Nothing's open right now.")
    embed = discord.Embed(title=title, url=OPEN_NOW_URL, description="\n".join(desc), color=DINING_COLOR)

    for a in AREA_ORDER:
        entries = report.open_by_area.get(a) or []
        if not entries:
            continue
        lines = [
            f"{discord.utils.escape_markdown(e.place.name)} — {e.text}{' ⚠️' if e.closing_soon else ''}"
            for e in entries
        ]
        embed.add_field(name=a, value=pack_lines(lines), inline=False)

    if not report.any_open and report.upcoming:
        lines = [
            f"{discord.utils.escape_markdown(place.name)} — {opens_phrase(p, now)}"
            for place, p in report.upcoming[:10]
        ]
        embed.add_field(name="Opening next", value=pack_lines(lines), inline=False)

    if report.no_hours:
        names = ", ".join(p.name for p in report.no_hours)
        embed.add_field(
            name="No hours listed",
            value=_clip(names if len(report.no_hours) <= 4 else f"{len(report.no_hours)} locations", 1024),
            inline=False,
        )

    overridden = [HALLS[k].name for k in HALLS if k in report.overridden]
    footer = ["bu.edu/dining/open-now"]
    if overridden:
        footer.append(f"{', '.join(overridden)}: today's posted hours.")
    footer.append(GENERIC_HOURS_CAVEAT)
    text = " · ".join(footer)
    if updated is not None:
        text += f" · updated {fmt_time(updated.astimezone(EASTERN))}"
    if stale:
        text += " (stale)"
    embed.set_footer(text=text)
    return embed


def build_fenway_embed() -> discord.Embed:
    hall = HALLS["fenway"]
    embed = discord.Embed(
        title=f"{hall.name} — Menu",
        url=hall.url,
        description=(
            "Fenway's dining room is run by Sodexo, so its menu lives on their site, not bu.edu.\n"
            "Today's hours are in `/diningopen`."
        ),
        color=DINING_COLOR,
    )
    return embed


# ---------------------------------------------------------------------------
# Fetching + cache
# ---------------------------------------------------------------------------


class DiningFetchError(Exception):
    """bu.edu unreachable / timed out / non-2xx, with nothing cached to fall back on."""


class DiningLayoutError(Exception):
    """The page loaded but didn't contain what we expect (markup probably changed)."""


@dataclass
class Fetched:
    value: Any
    fetched_at: datetime
    stale: bool = False


@dataclass
class _CacheEntry:
    value: Any
    fetched_at: datetime
    stored_mono: float


def _bad_menu(hours: DayHours | None, meals: list[Meal]) -> bool:
    """Hours say the hall is open but we parsed no meals / no dishes."""
    if hours is None or not hours.periods:
        return False
    return not meals or sum(len(m.items) for m in meals) == 0


# ---------------------------------------------------------------------------
# View
# ---------------------------------------------------------------------------


class DiningView(discord.ui.View):
    def __init__(
        self,
        cog: Dining,
        *,
        invoker_id: int,
        hall: HallConfig,
        page: Fetched,
        day: date,
        meals: Fetched | None,
        meal_idx: int,
    ) -> None:
        super().__init__(timeout=VIEW_TIMEOUT_SECONDS)
        self.cog = cog
        self.invoker_id = invoker_id
        self.hall = hall
        self.page = page
        self.day = day
        self.meals = meals
        self.meal_idx = meal_idx
        self.show_allergens = False
        self.note: str | None = None
        self.message: discord.Message | None = None
        self._build()

    # -- rendering ---------------------------------------------------------

    @property
    def days(self) -> list[date]:
        return self.page.value.days

    def _meal_list(self) -> list[Meal]:
        return self.meals.value if self.meals is not None else []

    def render(self) -> discord.Embed:
        meals = self._meal_list()
        stale = self.page.stale or (self.meals.stale if self.meals else False)
        updated = self.meals.fetched_at if self.meals else self.page.fetched_at
        if not meals:
            dh = self.page.value.day_hours(self.day) or DayHours(self.day, fmt_day(self.day))
            if dh.closed:
                return build_closed_embed(self.hall, dh, updated=updated, stale=stale)
            embed = discord.Embed(
                title=f"{self.hall.name} — {fmt_day(self.day)}",
                url=self.hall.url,
                description="No menu is posted for this day yet.",
                color=DINING_COLOR,
            )
            embed.set_footer(text=_footer(updated, stale))
            return embed
        idx = min(self.meal_idx, len(meals) - 1)
        return build_menu_embed(
            self.hall,
            self.day,
            meals[idx],
            show_allergens=self.show_allergens,
            updated=updated,
            stale=stale,
            note=self.note,
        )

    def _build(self) -> None:
        self.clear_items()
        meals = self._meal_list()
        if meals:
            select: discord.ui.Select = discord.ui.Select(
                placeholder="Pick a meal",
                options=[
                    discord.SelectOption(
                        label=_clip(m.name, 100),
                        value=str(i),
                        description=_clip(m.times, 100) or None,
                        default=(i == self.meal_idx),
                    )
                    for i, m in enumerate(meals[:25])
                ],
                row=0,
            )
            select.callback = self._on_select  # type: ignore[method-assign]
            self.add_item(select)

        idx = self.days.index(self.day) if self.day in self.days else -1
        prev_btn: discord.ui.Button = discord.ui.Button(
            label="◀ Prev day", style=discord.ButtonStyle.secondary, disabled=idx <= 0, row=1
        )
        prev_btn.callback = self._on_prev  # type: ignore[method-assign]
        next_btn: discord.ui.Button = discord.ui.Button(
            label="Next day ▶", style=discord.ButtonStyle.secondary,
            disabled=idx < 0 or idx >= len(self.days) - 1, row=1,
        )
        next_btn.callback = self._on_next  # type: ignore[method-assign]
        allergen_btn: discord.ui.Button = discord.ui.Button(
            label="Hide allergens" if self.show_allergens else "Show allergens",
            style=discord.ButtonStyle.primary if self.show_allergens else discord.ButtonStyle.secondary,
            disabled=not meals,
            row=1,
        )
        allergen_btn.callback = self._on_allergens  # type: ignore[method-assign]
        self.add_item(prev_btn)
        self.add_item(next_btn)
        self.add_item(allergen_btn)
        self.add_item(discord.ui.Button(label="bu.edu menu", style=discord.ButtonStyle.link, url=self.hall.url, row=1))

    async def _refresh(self, interaction: discord.Interaction) -> None:
        self._build()
        await interaction.edit_original_response(embed=self.render(), view=self)

    # -- callbacks ---------------------------------------------------------

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.invoker_id:
            await interaction.response.send_message(
                "This menu belongs to someone else — run `/dining` yourself to browse.", ephemeral=True
            )
            return False
        return True

    async def _on_select(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        values = (interaction.data or {}).get("values") or []  # type: ignore[union-attr]
        if values:
            self.meal_idx = int(values[0])
            self.note = None
        await self._refresh(interaction)

    async def _on_allergens(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.show_allergens = not self.show_allergens
        await self._refresh(interaction)

    async def _on_prev(self, interaction: discord.Interaction) -> None:
        await self._change_day(interaction, -1)

    async def _on_next(self, interaction: discord.Interaction) -> None:
        await self._change_day(interaction, +1)

    async def _change_day(self, interaction: discord.Interaction, step: int) -> None:
        await interaction.response.defer()
        days = self.days
        if self.day not in days:
            return
        new_idx = days.index(self.day) + step
        if not 0 <= new_idx < len(days):
            return
        new_day = days[new_idx]
        current_name = self._meal_list()[self.meal_idx].slug if self._meal_list() else None
        try:
            meals = await self.cog.day_meals(self.hall, self.page, new_day)
        except (DiningFetchError, DiningLayoutError) as exc:
            if isinstance(exc, DiningLayoutError):
                await self.cog.report_layout(self.hall.key, exc)
            await interaction.followup.send(self.cog.friendly_error(self.hall.url), ephemeral=True)
            return
        self.day = new_day
        self.meals = meals
        meal_list = self._meal_list()
        found = find_meal(meal_list, current_name) if current_name else None
        self.meal_idx = found if found is not None else pick_meal(meal_list, new_day, datetime.now(EASTERN))
        self.note = None
        await self._refresh(interaction)

    async def on_timeout(self) -> None:
        for item in self.children:
            if isinstance(item, discord.ui.Button) and item.style == discord.ButtonStyle.link:
                continue
            if isinstance(item, (discord.ui.Button, discord.ui.Select)):
                item.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item[Any]) -> None:
        await self.cog.bot.report_exception(category="dining", affected=f"view:{self.hall.key}", error=error)
        try:
            await interaction.followup.send(self.cog.friendly_error(self.hall.url), ephemeral=True)
        except discord.HTTPException:
            pass


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------


HALL_CHOICES = [app_commands.Choice(name=h.name, value=h.key) for h in HALLS.values()]
BU_HALL_CHOICES = [app_commands.Choice(name=h.name, value=h.key) for h in BU_HALLS]
MEAL_CHOICES = [app_commands.Choice(name=m.title(), value=m) for m in ("breakfast", "brunch", "lunch", "dinner")]
DAY_CHOICES = [app_commands.Choice(name="Today", value="today"), app_commands.Choice(name="Tomorrow", value="tomorrow")]
AREA_CHOICES = [app_commands.Choice(name=a, value=a) for a in AREAS]


async def setup(bot: TerrierBot) -> None:
    await bot.add_cog(Dining(bot))


class Dining(commands.Cog, name="Dining", description="BU dining hall menus and hours."):
    def __init__(self, bot: TerrierBot) -> None:
        self.bot = bot
        self._session: aiohttp.ClientSession | None = None
        self._cache: dict[tuple[str, ...], _CacheEntry] = {}
        self._locks: dict[tuple[str, ...], asyncio.Lock] = {}
        self._user_agent = USER_AGENT
        print("Dining Cog Ready")

    async def cog_load(self) -> None:
        self._session = aiohttp.ClientSession(timeout=HTTP_TIMEOUT)

    async def cog_unload(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    # -- HTTP + cache --------------------------------------------------------

    async def _get_text(self, url: str) -> str:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=HTTP_TIMEOUT)
        try:
            for attempt in range(2):
                headers = {"User-Agent": self._user_agent, "Accept": "text/html"}
                async with self._session.get(url, headers=headers) as resp:
                    if resp.status == 403 and attempt == 0 and self._user_agent != BROWSER_USER_AGENT:
                        log.warning("bu.edu returned 403 for TerrierBot UA; falling back to browser UA")
                        self._user_agent = BROWSER_USER_AGENT
                        continue
                    resp.raise_for_status()
                    return await resp.text()
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise DiningFetchError(f"{type(exc).__name__}: {exc}") from exc
        raise DiningFetchError(f"bu.edu rejected request for {url}")

    async def _cached(
        self, key: tuple[str, ...], ttl: float, loader: Callable[[], Awaitable[Any]]
    ) -> Fetched:
        """TTL cache with per-key single-flight; serves stale data if a refresh fails."""

        def fresh(entry: _CacheEntry | None) -> bool:
            return entry is not None and monotonic_time.monotonic() - entry.stored_mono < ttl

        entry = self._cache.get(key)
        if fresh(entry):
            assert entry is not None
            return Fetched(entry.value, entry.fetched_at)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            entry = self._cache.get(key)
            if fresh(entry):
                assert entry is not None
                return Fetched(entry.value, entry.fetched_at)
            try:
                value = await loader()
            except (DiningFetchError, DiningLayoutError) as exc:
                if entry is not None:
                    log.warning("dining refresh failed for %s, serving stale: %s", key, exc)
                    if isinstance(exc, DiningLayoutError):
                        await self.report_layout("/".join(key), exc)
                    return Fetched(entry.value, entry.fetched_at, stale=True)
                raise
            now = datetime.now(EASTERN)
            self._cache[key] = _CacheEntry(value, now, monotonic_time.monotonic())
            return Fetched(value, now)

    # -- data accessors --------------------------------------------------------

    async def hall_page(self, hall: HallConfig) -> Fetched:
        async def load() -> HallPage:
            html = await self._get_text(hall.url)
            page = await asyncio.to_thread(parse_page, html, datetime.now(EASTERN).date())
            if not page.hours:
                raise DiningLayoutError(f"no hours parsed from {hall.url}")
            if page.skipped_days:
                log.warning("dining: unparsed hour headers for %s: %s", hall.key, page.skipped_days)
            return page

        return await self._cached(("page", hall.key), PAGE_TTL_SECONDS, load)

    async def day_meals(self, hall: HallConfig, page: Fetched, day: date) -> Fetched | None:
        """Meals for ``day``: the page's inline menu if it has one, else the
        ``?menu_day=`` fragment. None if ``day`` isn't in the posted hours."""
        hp: HallPage = page.value
        dh = hp.day_hours(day)
        if dh is None:
            return None
        if day in hp.menus:
            meals = hp.menus[day]
            if _bad_menu(dh, meals):
                raise DiningLayoutError(f"{hall.key}: hours listed for {day} but no menu items parsed (inline)")
            return Fetched(meals, page.fetched_at, page.stale)

        async def load() -> list[Meal]:
            url = hp.menu_srcs.get(day) or f"{hall.url}?menu_day={day.isoformat()}"
            html = await self._get_text(url)
            meals = await asyncio.to_thread(parse_meals, html)
            if _bad_menu(dh, meals):
                raise DiningLayoutError(f"{hall.key}: hours listed for {day} but no menu items parsed (fragment)")
            return meals

        return await self._cached(("menu", hall.key, day.isoformat()), MENU_TTL_SECONDS, load)

    async def open_now(self) -> Fetched:
        async def load() -> list[Place]:
            html = await self._get_text(OPEN_NOW_URL)
            places = await asyncio.to_thread(parse_open_now, html)
            if not places:
                raise DiningLayoutError("no locations parsed from the Open Now page")
            return places

        return await self._cached(("open-now",), OPEN_NOW_TTL_SECONDS, load)

    # -- error helpers -------------------------------------------------------

    @staticmethod
    def friendly_error(url: str) -> str:
        return f"Couldn't load BU Dining right now — check the official page instead: <{url}>"

    async def report_layout(self, affected: str, exc: Exception) -> None:
        await self.bot.report_exception(category="dining", affected=affected, error=exc)

    async def _handle_error(self, ctx: Context, affected: str, url: str, exc: Exception) -> None:
        if isinstance(exc, DiningLayoutError):
            await self.report_layout(affected, exc)
        else:
            log.warning("dining fetch failed (%s): %s", affected, exc)
        await ctx.send(self.friendly_error(url))

    # -- commands ------------------------------------------------------------

    @commands.hybrid_command(name="dining", description="See a BU dining hall's menu.")
    @app_commands.describe(
        hall="Which dining hall",
        meal="Which meal (default: the current or next one)",
        day="Today or tomorrow (default: today)",
    )
    @app_commands.choices(hall=HALL_CHOICES, meal=MEAL_CHOICES, day=DAY_CHOICES)
    async def dining(
        self, ctx: Context, hall: str | None = None, meal: str | None = None, day: str | None = None
    ) -> None:
        """Show a dining hall menu. =dining <marciano|warren|west|fenway> [meal] [today|tomorrow]"""
        hall_cfg = HALLS.get((hall or "").strip().lower())
        if hall_cfg is None:
            await ctx.send(DINING_USAGE)
            return
        # Prefix form lets people write `=dining warren tomorrow`.
        if meal and meal.strip().lower() in ("today", "tomorrow") and day is None:
            meal, day = None, meal
        day_key = (day or "today").strip().lower()
        if day_key not in ("today", "tomorrow"):
            await ctx.send(DINING_USAGE)
            return

        if hall_cfg.source == "linkout":
            view = discord.ui.View()
            view.add_item(discord.ui.Button(label="Fenway menu (Sodexo)", style=discord.ButtonStyle.link, url=hall_cfg.url))
            await ctx.send(embed=build_fenway_embed(), view=view)
            return

        await ctx.defer()
        now = datetime.now(EASTERN)
        target = now.date() + timedelta(days=1 if day_key == "tomorrow" else 0)
        try:
            page = await self.hall_page(hall_cfg)
            meals = await self.day_meals(hall_cfg, page, target)
        except (DiningFetchError, DiningLayoutError) as exc:
            await self._handle_error(ctx, hall_cfg.key, hall_cfg.url, exc)
            return

        if meals is None:
            await ctx.send(f"{hall_cfg.name} hasn't posted hours for {fmt_day(target)} yet — <{hall_cfg.url}>")
            return

        meal_list: list[Meal] = meals.value
        note: str | None = None
        idx = pick_meal(meal_list, target, now)
        if meal and meal_list:
            wanted = meal.strip().lower()
            found = find_meal(meal_list, wanted)
            if found is not None:
                idx = found
                got = meal_list[found]
                if not (got.slug.lower().startswith(wanted) or got.name.lower().startswith(wanted)):
                    note = f"No {meal.strip().title()} on {target:%A} — showing {got.name}."
            else:
                note = f"No {meal.strip().title()} listed for {target:%A} — showing {meal_list[idx].name}."

        view = DiningView(
            self, invoker_id=ctx.author.id, hall=hall_cfg, page=page, day=target, meals=meals, meal_idx=idx
        )
        view.note = note
        view.message = await ctx.send(embed=view.render(), view=view)

    @commands.hybrid_command(name="dininghours", description="See a BU dining hall's hours for the week.")
    @app_commands.describe(hall="Which dining hall")
    @app_commands.choices(hall=BU_HALL_CHOICES)
    async def dininghours(self, ctx: Context, hall: str | None = None) -> None:
        """Show a dining hall's 7-day hours. =dininghours <marciano|warren|west>"""
        key = (hall or "").strip().lower()
        if key == "fenway":
            await ctx.send(f"Fenway's hours are in `/diningopen area:Fenway`; its menu is on Sodexo's site: <{FENWAY_MENU_URL}>")
            return
        hall_cfg = HALLS.get(key)
        if hall_cfg is None or hall_cfg.source != "bu":
            await ctx.send(HOURS_USAGE)
            return
        await ctx.defer()
        try:
            page = await self.hall_page(hall_cfg)
        except (DiningFetchError, DiningLayoutError) as exc:
            await self._handle_error(ctx, hall_cfg.key, hall_cfg.url, exc)
            return
        embed = build_hours_embed(
            hall_cfg, page.value.hours, datetime.now(EASTERN), updated=page.fetched_at, stale=page.stale
        )
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="diningopen", description="See which BU dining locations are open right now.")
    @app_commands.describe(area="Only show one campus area")
    @app_commands.choices(area=AREA_CHOICES)
    async def diningopen(self, ctx: Context, area: str | None = None) -> None:
        """Show what's open right now. =diningopen [Central|East|West|Fenway]"""
        area_key: str | None = None
        if area:
            area_key = next((a for a in AREAS if a.lower() == area.strip().lower()), None)
            if area_key is None:
                await ctx.send("Usage: `=diningopen [Central|East|West|Fenway]`")
                return
        await ctx.defer()
        try:
            opened = await self.open_now()
        except (DiningFetchError, DiningLayoutError) as exc:
            await self._handle_error(ctx, "open-now", OPEN_NOW_URL, exc)
            return

        places: list[Place] = opened.value
        wanted = {
            hall_key_for(p) for p in places if (area_key is None or p.area == area_key)
        } - {None}
        halls = [HALLS[k] for k in HALLS if k in wanted]
        results = await asyncio.gather(*(self.hall_page(h) for h in halls), return_exceptions=True)
        hall_hours: dict[str, list[DayHours]] = {}
        stale = opened.stale
        for h, res in zip(halls, results):
            if isinstance(res, BaseException):
                # Fall back to the generic Open Now hours for this hall.
                if isinstance(res, DiningLayoutError):
                    await self.report_layout(h.key, res)
                else:
                    log.warning("dining: hall page %s failed in /diningopen: %s", h.key, res)
                continue
            hall_hours[h.key] = res.value.hours
            stale = stale or res.stale

        now = datetime.now(EASTERN)
        report = build_open_now(places, hall_hours, now, area_key)
        embed = build_open_now_embed(report, now, area=area_key, updated=opened.fetched_at, stale=stale)
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Open Now on bu.edu", style=discord.ButtonStyle.link, url=OPEN_NOW_URL))
        await ctx.send(embed=embed, view=view)


# Slash: `hall` is required (Discord enforces it). Prefix: the Python default of
# None lets `=dining` with no hall reply with a one-line usage instead of the
# bot-wide "Missing argument" error. _params is shared by the copies discord.py
# makes when the cog is instantiated; tests/test_dining.py guards this.
for _cmd in (Dining.dining, Dining.dininghours):
    _cmd.app_command._params["hall"].required = True  # type: ignore[union-attr]
