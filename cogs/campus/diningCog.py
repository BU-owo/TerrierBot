"""BU Dining hours and menus.

Data comes from bu.edu/dining (server-rendered HTML, parsed with BeautifulSoup):

* Hall pages (marciano / warren / west, ~2.5 MB each): 7 days of date-specific
  hours near the top, then today's menu inline; other days come from a
  ``?menu_day=YYYY-MM-DD`` fragment with the same markup. We only ever parse
  the slice we need (hours block, or one day's menu with the bulky nutrition
  tables stripped) — parsing whole pages cost ~1.4 s each.
* The Open Now page: one *generic* schedule per location (not per date). The
  open/closed flag on that page is filled in by JS, so we compute it ourselves.
* Fenway is run by Sodexo, whose site disallows automated access, so Fenway is
  link-only (``source="linkout"``). Its hours still come from the Open Now page.

Caching: stale-while-revalidate in memory (no shelve), plus a 15-minute
background loop that keeps Open Now + the hall pages warm.

The parsers/formatters at the top are pure functions so they can be tested
without Discord or the network (see tests/test_dining.py).
"""

from __future__ import annotations

import asyncio
import html as html_lib
import logging
import random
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
from discord.ext import commands, tasks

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
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=8)  # per request

# The cache is the rate limiter: every member's command reads from here.
HALL_TTL_SECONDS = 30 * 60
MENU_TTL_SECONDS = 30 * 60
OPEN_NOW_TTL_SECONDS = 15 * 60
# Past its TTL, a cached copy is still served instantly (and refreshed in the
# background) for this long; only older-or-missing data blocks a command.
MAX_STALE_SECONDS = 6 * 60 * 60
WARM_INTERVAL_MINUTES = 15
WARM_JITTER_SECONDS = 5.0

VIEW_TIMEOUT_SECONDS = 5 * 60
CLOSING_SOON = timedelta(minutes=60)

DINING_USAGE = "Usage: `=dining <marciano|warren|west|fenway> [meal] [today|tomorrow] [vegan|vegetarian|gluten-free|halal]`"
HOURS_USAGE = "Usage: `=dininghours <marciano|warren|west>`"
OPEN_USAGE = "Usage: `=diningopen [Central|East|West|Fenway]`"
DISCLAIMER = "Always tell the chef about allergies"
GENERIC_HOURS_NOTE = "Other places: typical hours, may differ on weekends/breaks"


@dataclass(frozen=True)
class HallConfig:
    key: str
    name: str
    short: str  # used in /diningopen's "Dining halls" list
    area: str  # fallback if the Open Now page doesn't list the hall
    # "bu": scraped from bu.edu/dining/location/<key>/.
    # "linkout": no fetcher (yet) — /dining just links to `url`. A real Fenway
    # fetcher can be added here if BU Dining approves a data route.
    source: Literal["bu", "linkout"]
    url: str


HALLS: dict[str, HallConfig] = {
    "marciano": HallConfig("marciano", "Marciano Commons", "Marciano", "East", "bu", DINING_BASE_URL + "location/marciano/"),
    "warren": HallConfig("warren", "Warren Towers", "Warren", "Central", "bu", DINING_BASE_URL + "location/warren/"),
    "west": HallConfig("west", "West Campus", "West", "West", "bu", DINING_BASE_URL + "location/west/"),
    "fenway": HallConfig("fenway", "Fenway Campus Center", "Fenway", "Fenway", "linkout", FENWAY_MENU_URL),
}
BU_HALLS = [h for h in HALLS.values() if h.source == "bu"]

AREAS = ("Central", "East", "West", "Fenway")

# /diningopen short names. Exact (case-insensitive) overrides first; then the
# generic rules in short_names(): drop SHORT_NAME_PREFIXES, drop " at the GSU"
# (or turn it into " (GSU)" when the shortened name would be ambiguous).
SHORT_NAMES: dict[str, str] = {
    "starbucks at the gsu": "Starbucks (GSU)",
    "starbucks at 700 commonwealth": "Starbucks (700 Comm)",
    "starbucks at questrom": "Starbucks (Questrom)",
}
SHORT_NAME_PREFIXES = ("The Fresh Food Co. at ",)
GSU_SUFFIX_RE = re.compile(r"\s+at the GSU$", re.IGNORECASE)

# Dietary tag class -> short code. Vegan implies vegetarian, so V is dropped
# when VG is present. Every other tag class is treated as an allergen.
DIETARY_CODES: dict[str, str] = {"vegan": "VG", "vegetarian": "V", "gluten-free": "GF", "halal": "H"}
IGNORED_TAGS = {"cool-food"}
DIETARY_LEGEND = "`VG` vegan · `V` vegetarian · `GF` gluten-free · `H` halal"

# `diet` argument values (the tag classes above) plus prefix-friendly aliases.
DIET_ALIASES: dict[str, str] = {
    "vegan": "vegan", "vg": "vegan",
    "vegetarian": "vegetarian", "veg": "vegetarian", "v": "vegetarian",
    "gluten-free": "gluten-free", "glutenfree": "gluten-free", "gluten": "gluten-free", "gf": "gluten-free",
    "halal": "halal",
}

# Loose meal-name matching for the optional `meal` argument (user intent only;
# the actual meal list always comes from the page).
MEAL_FALLBACKS: dict[str, tuple[str, ...]] = {
    "breakfast": ("brunch",),
    "lunch": ("brunch",),
    "brunch": ("breakfast", "lunch"),
}

# Condiments, toppings, sauces and breads: hidden from the compact highlights
# (still listed in the station view). Matched against the WHOLE item name
# (fullmatch, case-insensitive), so each alternative must describe the entire
# name; "Tomato Basil Soup" or "Penne with Vodka Sauce" stay visible. Add new
# alternatives on their own line.
EXTRAS_RE = re.compile(
    r"""
      (?!.*\b(?:with|in|over|on|topped)\b)       # "Chicken with Peanut Sauce" is a dish
      .*\b(?:sauce|dressing|vinaigrette|vinegar|gravy|spread|mayonnaise|mayo|aioli|oil)
    | crushed\ red\ pepper(?:\ flakes)?
    | shredded\ \w+                              # "Shredded Lettuce"
    | shredded\ \w+\ (?:cheese|lettuce|cabbage|carrots?)   # "Shredded Asiago Cheese", "Shredded Iceberg Lettuce"
    | (?:fresh\ |shredded\ )?mozzarella(?:\ cheese)?
    | dinner\ rolls?
    | fresh\ basil
    | (?:green\ leaf\ |iceberg\ |romaine\ )?lettuce(?:\ leaves)?
    | (?:dill\ )?pickles?(?:\ slices|\ chips)?
    | sliced\ (?:red\ )?(?:tomatoes|onions|jalapenos|cucumbers)
    """,
    re.IGNORECASE | re.VERBOSE,
)
# "Create Your Own …" / "Grill Works" stations, plus anything BU marks
# "Nutrition varies with options." (its menu-nodata text for build-your-own).
# "Nutrition data is unavailable" (e.g. soups) is NOT build-your-own.
BUILD_YOUR_OWN_RE = re.compile(r"(?:create your own|grill works)\b", re.IGNORECASE)
NUTRITION_VARIES_RE = re.compile(r"varies with options", re.IGNORECASE)

STATION_CAP = 8  # names per station line in the compact view
COMPACT_BUDGET = 1500  # total embed chars for the compact view
COMPACT_ALLERGEN_BUDGET = 3800  # allergens appended per name need more room
STATION_VIEW_LIMIT = 3600  # description chars for one station's full list
ALL_STATIONS = "__all__"
ALL_AREAS = "__all__"

EMBED_TOTAL_BUDGET = 5500
FIELD_VALUE_LIMIT = 1024
MAX_STATION_FIELDS = 24
ITEM_LINE_LIMIT = 300

DINING_COLOR = discord.Color.from_rgb(204, 0, 0)

# Locale-independent names (strftime %a/%A/%B follow the process locale).
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December")
_MONTH_NUM = {name.lower(): i for i, name in enumerate(MONTHS, start=1)}
_TIME_RE = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*([ap])\.?\s*m\.?", re.IGNORECASE)
_DAY_HEADER_RE = re.compile(r"([A-Za-z]+)\.?\s+(\d{1,2})(?:st|nd|rd|th)?\b")

# Bulky, unused parts of a menu (nutrition tables, ingredients, legal text,
# descriptions): ~75% of a menu's bytes. Removed before parsing; dietary and
# allergen lists are untouched.
_HEAVY_RE = re.compile(
    r'<table\b.*?</table>'
    r'|<aside class="(?:filter-legal|nutrition-facts-ingredients|nutrition-facts-sidenote)"[^>]*>.*?</aside>'
    r'|<p class="menu-description">.*?</p>',
    re.DOTALL,
)
_MENU_OL_RE = re.compile(r"<ol\b[^>]*\bjs-menu-bydate\b[^>]*>", re.IGNORECASE)


# ---------------------------------------------------------------------------
# Time formatting (shared by every command)
# ---------------------------------------------------------------------------


def _hm(dt: datetime | time) -> tuple[str, str]:
    hour = dt.hour % 12 or 12
    number = f"{hour}" if dt.minute == 0 else f"{hour}:{dt.minute:02d}"
    return number, ("AM" if dt.hour < 12 else "PM")


def fmt_time(dt: datetime | time) -> str:
    """7 AM, 5:30 PM, 12 AM (midnight). No zero-padding, no ":00"."""
    number, suffix = _hm(dt)
    return f"{number} {suffix}"


def fmt_range(start: datetime | time, end: datetime | time) -> str:
    """7–11 AM, 11 AM–5 PM, 4:30–10 PM, 10:30 PM–1 AM, 7 AM–12 AM (en dash).
    AM/PM is merged only when both ends share it on the same day; a span that
    crosses midnight keeps both ("7–12 AM" would read as midnight to noon)."""
    a, sa = _hm(start)
    b, sb = _hm(end)
    if isinstance(start, datetime) and isinstance(end, datetime):
        same_half = sa == sb and start.date() == end.date() and start < end
    else:
        same_half = sa == sb and start < end  # type: ignore[operator]
    return f"{a}–{b} {sb}" if same_half else f"{a} {sa}–{b} {sb}"


def fmt_clock(dt: datetime) -> str:
    """A timestamp (always with minutes): 4:17 PM."""
    return f"{dt.hour % 12 or 12}:{dt.minute:02d} {'AM' if dt.hour < 12 else 'PM'}"


def fmt_day(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()]}, {MONTHS[d.month - 1]} {d.day}"


def fmt_short_day(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()][:3]} {d.month}/{d.day}"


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
        return fmt_range(self.start, self.end)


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


@dataclass
class DayHours:
    day: date
    label: str  # as shown on the page, e.g. "Wednesday, December 2nd"
    periods: list[Period] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # non-time text, e.g. "Closed"

    @property
    def closed(self) -> bool:
        return not self.periods

    @property
    def signature(self) -> tuple:
        """Identical schedules compare equal regardless of date."""
        return tuple(
            (p.label, p.start.time(), p.end.time(), (p.end.date() - p.start.date()).days) for p in self.periods
        )


@dataclass(frozen=True)
class MenuItem:
    name: str
    station: str
    dietary: tuple[str, ...]  # class names, e.g. ("vegan", "gluten-free")
    allergens: tuple[str, ...]  # class names, e.g. ("soy", "tree-nuts")
    calories: int | None
    notice: str = ""  # "Notice:" substitution aside text (usually empty)
    # aside.menu-nodata text: "Nutrition varies with options." (build-your-own
    # stations) or "Nutrition data is unavailable…" (e.g. soups).
    nodata: str = ""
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

    def times_text(self, day: date) -> str:
        p = self.period(day)
        return p.range_text() if p is not None else self.times


@dataclass
class HallPage:
    hours: list[DayHours]
    menus: dict[date, list[Meal]]  # parsed inline menus (only when parse_menus=True)
    menu_srcs: dict[date, str]  # day -> ?menu_day= fragment URL
    skipped_days: list[str] = field(default_factory=list)  # hour headers we couldn't parse
    # Unparsed (already stripped) inline menu HTML, parsed lazily per day.
    inline_html: dict[date, str] = field(default_factory=dict)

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


def strip_heavy(html: str) -> str:
    return _HEAVY_RE.sub("", html)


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
        month = _MONTH_NUM.get(name.lower()) or next(
            (v for k, v in _MONTH_NUM.items() if len(name) >= 3 and k.startswith(name.lower())), None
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


def parse_hours_only(html: str, today: date, skipped: list[str] | None = None) -> list[DayHours]:
    """Hours from a full hall page without parsing the ~2.4 MB of menus: the
    hours block sits near the top, so parse only from the first
    ``location-single-hours`` to the start of the menu section (~20 KB).
    Falls back to the whole document if the markers aren't found."""
    start = html.find("location-single-hours")
    if start < 0:
        return parse_hours(html, today, skipped)
    start = max(0, html.rfind("<", 0, start))
    ends = [i for i in (html.find("js-menu-bydate", start), html.find("menu-meal-period", start)) if i > 0]
    end = html.rfind("<", start, min(ends)) if ends else len(html)
    return parse_hours(html[start:end if end > start else len(html)], today, skipped)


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


def parse_menu_fragment(html: str) -> list[Meal]:
    """A ``?menu_day=`` response (~2.3 MB): strip the bulk, then parse."""
    return parse_meals(strip_heavy(html))


def _parse_item(li: Tag) -> MenuItem | None:
    name = _text(li.select_one("h4.menu-item-title"))
    if not name:
        return None
    station = _text(li.select_one("strong.js-sortby-station"))
    # Build-your-own items nest a panel per ingredient (each with its own
    # dietary/allergen lists). Those describe the ingredients, not the item:
    # "Create Your Own Omelet Station" must not inherit "vegan" from Diced
    # Tomatoes. Only the item's own card counts.
    for cyo in li.select("section.cyo-nutrition-facts, .cyo-nutrition, ul.nutrition-label-cyo"):
        cyo.decompose()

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

    # Two kinds of aside: the "Notice:" substitution one (usually empty) and
    # aside.menu-nodata, which may or may not also carry the menu-warning class.
    notices: list[str] = []
    nodata: list[str] = []
    for warn_el in li.select("aside.menu-warning, aside.menu-nodata"):
        is_nodata = "menu-nodata" in (warn_el.get("class") or [])
        text = re.sub(r"^\s*notice:\s*", "", _text(warn_el), flags=re.IGNORECASE).strip()
        target = nodata if is_nodata else notices
        if text and text not in target:
            target.append(text)

    return MenuItem(
        name=name,
        station=station,
        dietary=tuple(dietary),
        allergens=tuple(allergens),
        calories=calories,
        notice=" ".join(notices),
        nodata=" ".join(nodata),
        allergen_info=bool(allergens) or li.select_one(".nutrition-facts-allergens") is not None,
    )


def _menu_sections(html: str) -> list[tuple[date, str | None, str]]:
    """(day, data-menu-src, raw body) for each ``ol.js-menu-bydate``, found by
    regex so the multi-MB document is never parsed as a whole."""
    matches = list(_MENU_OL_RE.finditer(html))
    out: list[tuple[date, str | None, str]] = []
    for i, m in enumerate(matches):
        tag = m.group(0)
        date_m = re.search(r'data-menudate="([^"]+)"', tag)
        if not date_m:
            continue
        try:
            day = date.fromisoformat(date_m.group(1).strip())
        except ValueError:
            continue
        src_m = re.search(r'data-menu-src="([^"]+)"', tag)
        end = matches[i + 1].start() if i + 1 < len(matches) else len(html)
        out.append((day, html_lib.unescape(src_m.group(1)) if src_m else None, html[m.start():end]))
    return out


def parse_page(html: str, today: date, *, parse_menus: bool = True) -> HallPage:
    """Parse a full hall page: hours (sliced) + inline menu(s). Empty ``ol``s
    that only carry ``data-menu-src`` (the other days) are recorded, not
    parsed. With ``parse_menus=False`` the inline menu is kept as stripped
    HTML for lazy parsing (the cog does this; /diningopen needs hours only)."""
    skipped: list[str] = []
    hours = parse_hours_only(html, today, skipped)
    page = HallPage(hours=hours, menus={}, menu_srcs={}, skipped_days=skipped)
    for day, src, body in _menu_sections(html):
        if src:
            page.menu_srcs[day] = src
        if "menu-meal-period" in body:
            stripped = strip_heavy(body)
            if parse_menus:
                page.menus[day] = parse_meals(stripped)
            else:
                page.inline_html[day] = stripped
    return page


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
            area = "Other"  # "Online Ordering", or no campus at all (Tawa)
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


def opens_text(p: Period, now: datetime) -> str:
    """"Dinner opens 5 PM", "Breakfast opens 7 AM tomorrow", "Opens 11 AM Friday"."""
    what = f"{p.label} opens" if p.label else "Opens"
    delta = (p.start.date() - now.date()).days
    when = "" if delta <= 0 else " tomorrow" if delta == 1 else f" {WEEKDAYS[p.start.weekday()]}"
    return f"{what} {fmt_time(p.start)}{when}"


def open_text(st: Status) -> str:
    """"Lunch until 5 PM" / "until 8 PM" for an open status."""
    assert st.current is not None
    return f"{st.current.label + ' ' if st.current.label else ''}until {fmt_time(st.current.end)}"


def status_line(st: Status, now: datetime) -> str:
    """"Open now · Lunch until 5 PM" / "Closed · Dinner opens 5 PM" /
    "Closed today · Breakfast opens 7 AM tomorrow"."""
    if st.open and st.current is not None:
        return f"Open now · {open_text(st)}"
    if st.next is None:
        return "Closed · no upcoming hours posted"
    later = st.next.start.date() > now.date()
    return f"{'Closed today' if later else 'Closed'} · {opens_text(st.next, now)}"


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


# ---------------------------------------------------------------------------
# /diningopen model (pure)
# ---------------------------------------------------------------------------


def short_names(names: list[str]) -> dict[str, str]:
    """Display names for /diningopen (see SHORT_NAMES)."""
    first: dict[str, tuple[str, bool]] = {}
    for name in names:
        override = SHORT_NAMES.get(name.casefold())
        if override:
            first[name] = (override, False)
            continue
        short = name
        for prefix in SHORT_NAME_PREFIXES:
            if short.lower().startswith(prefix.lower()):
                short = short[len(prefix):]
        stripped = GSU_SUFFIX_RE.sub("", short)
        first[name] = (stripped, stripped != short)
    counts: dict[str, int] = {}
    for short, _ in first.values():
        counts[short.casefold()] = counts.get(short.casefold(), 0) + 1
    out: dict[str, str] = {}
    for name, (short, had_gsu) in first.items():
        if counts[short.casefold()] > 1:
            short = f"{short} (GSU)" if had_gsu else name
        out[name] = short
    return out


def hall_for_place(place: Place) -> HallConfig | None:
    return HALLS.get(place.slug)


def hall_key_for(place: Place) -> str | None:
    """Hall key when this Open Now place has date-specific hall-page hours."""
    hall = hall_for_place(place)
    return hall.key if hall is not None and hall.source == "bu" else None


@dataclass
class HallLine:
    hall: HallConfig
    status: Status
    closing_soon: bool
    generic: bool  # BU hall shown with Open Now's typical hours (hall page failed)


@dataclass
class CloseGroup:
    closes_at: datetime
    names: list[str]
    closing_soon: bool
    shown: int = 0

    def __post_init__(self) -> None:
        self.shown = self.shown or len(self.names)


@dataclass
class OpenNowReport:
    halls: list[HallLine]
    groups: list[CloseGroup]  # open non-hall places, by closing time ascending
    upcoming: list[tuple[str, Period]]  # closed non-hall places, soonest opening first
    no_hours: list[str]

    @property
    def fallback_halls(self) -> list[str]:
        return [line.hall.short for line in self.halls if line.generic]


def build_open_now(
    places: list[Place],
    hall_hours: dict[str, list[DayHours]],
    now: datetime,
    area: str | None = None,
) -> OpenNowReport:
    """Halls (Marciano/Warren/West from their date-specific pages, Fenway from
    Open Now) + everything else grouped by when it closes."""
    shorts = short_names([p.name for p in places])
    by_hall = {h.key: p for p in places if (h := hall_for_place(p)) is not None}
    report = OpenNowReport(halls=[], groups=[], upcoming=[], no_hours=[])

    for hall in HALLS.values():
        place = by_hall.get(hall.key)
        hall_area = place.area if place is not None else hall.area
        if area is not None and hall_area != area:
            continue
        generic = False
        if hall.source == "bu" and hall.key in hall_hours:
            periods = [p for dh in hall_hours[hall.key] for p in dh.periods]
        elif place is not None and place.has_hours:
            periods = place.periods(now.date())
            generic = hall.source == "bu"
        else:
            continue
        st = status_for_periods(periods, now)
        soon = st.open and st.closes_at is not None and st.closes_at - now <= CLOSING_SOON
        report.halls.append(HallLine(hall=hall, status=st, closing_soon=soon, generic=generic))

    groups: dict[datetime, list[str]] = {}
    for place in places:
        if hall_for_place(place) is not None:
            continue
        if area is not None and place.area != area:
            continue
        name = shorts[place.name]
        if not place.has_hours:
            report.no_hours.append(name)
            continue
        st = status_for_periods(place.periods(now.date()), now)
        if st.open and st.closes_at is not None:
            groups.setdefault(st.closes_at, []).append(name)
        elif st.next is not None:
            report.upcoming.append((name, st.next))
    for closes_at in sorted(groups):
        report.groups.append(
            CloseGroup(
                closes_at=closes_at,
                names=sorted(groups[closes_at], key=str.casefold),
                closing_soon=closes_at - now <= CLOSING_SOON,
            )
        )
    report.upcoming.sort(key=lambda np: (np[1].start, np[0].casefold()))
    report.no_hours.sort(key=str.casefold)
    return report


# ---------------------------------------------------------------------------
# Embeds (pure)
# ---------------------------------------------------------------------------


def _footer(updated: datetime | None, stale: bool, *, lead: str | None = DISCLAIMER) -> str:
    parts = [lead] if lead else []
    parts.append("data from bu.edu" if lead else "Data from bu.edu")
    if updated is not None:
        parts.append(f"updated {fmt_clock(updated.astimezone(EASTERN))}")
    return " · ".join(parts) + (" (stale)" if stale else "")


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _esc(text: str) -> str:
    return discord.utils.escape_markdown(text)


def _norm_name(name: str) -> str:
    return " ".join(name.split()).casefold()


def is_extra(item: MenuItem) -> bool:
    return EXTRAS_RE.fullmatch(" ".join(item.name.split())) is not None


def is_build_your_own(item: MenuItem) -> bool:
    return BUILD_YOUR_OWN_RE.match(item.name.strip()) is not None or NUTRITION_VARIES_RE.search(item.nodata) is not None


def build_your_own_label(item: MenuItem) -> str:
    """"Create Your Own Omelet Station" @ Saute -> "Omelet (Saute)";
    "Create Your Own" @ Salad Bar -> "Salad Bar"; "Grill Works" -> itself."""
    name = " ".join(item.name.split())
    if not re.match(r"create your own\b", name, re.IGNORECASE):
        return name
    rest = re.sub(r"^create your own\s*", "", name, flags=re.IGNORECASE)
    rest = re.sub(r"\s*station$", "", rest, flags=re.IGNORECASE).strip()
    station = item.station.strip()
    if not rest:
        return station or name
    if not station or rest.casefold() == station.casefold():
        return rest
    return f"{rest} ({station})"


def _allergen_text(item: MenuItem) -> str:
    if item.allergens:
        return ", ".join(a.replace("-", " ") for a in item.allergens)
    return "none listed" if item.allergen_info else "allergen info unavailable — ask a manager"


def detail_line(item: MenuItem, *, show_allergens: bool, name: str | None = None) -> str:
    """One item per line with tags and calories. Calories are left off for
    extras (bulk pans: "Shredded Asiago Cheese — 1780 cal") and items whose
    nutrition varies / is unavailable."""
    line = f"- {_esc(name or item.name)}"
    codes = item.codes
    if codes:
        line += f" `{' '.join(codes)}`"
    if item.calories is not None and not item.nodata and not is_extra(item):
        line += f" — {item.calories} cal"
    if item.notice:
        line += f" ⚠️ {_esc(item.notice)}"
    if show_allergens:
        prefix = "contains: " if item.allergens else ""
        line += f"\n  ↳ {prefix}{_allergen_text(item)}"
    return _clip(line, ITEM_LINE_LIMIT)


@dataclass
class StationGroup:
    station: str
    items: list[MenuItem]
    shown: int  # how many names the compact line shows

    @property
    def hidden(self) -> int:
        return len(self.items) - self.shown


@dataclass
class Highlights:
    groups: list[StationGroup]
    build_your_own: list[tuple[str, MenuItem]]  # (label, item)
    extras_hidden: int

    @property
    def empty(self) -> bool:
        return not self.groups and not self.build_your_own


def highlights(meal: Meal, diet: str | None = None) -> Highlights:
    """The compact selection: diet filter -> build-your-own collapsed ->
    extras hidden -> dedupe by name (first station wins) -> cap per station."""
    groups: dict[str, list[MenuItem]] = {}
    byo: list[tuple[str, MenuItem]] = []
    seen: set[str] = set()
    byo_seen: set[str] = set()
    extras = 0
    for item in meal.items:
        if diet and diet not in item.dietary:
            continue
        if is_build_your_own(item):
            label = build_your_own_label(item)
            if label.casefold() not in byo_seen:
                byo_seen.add(label.casefold())
                byo.append((label, item))
            continue
        if is_extra(item):
            extras += 1
            continue
        key = _norm_name(item.name)
        if key in seen:
            continue
        seen.add(key)
        groups.setdefault(item.station or "Other", []).append(item)
    return Highlights(
        groups=[StationGroup(s, its, min(len(its), STATION_CAP)) for s, its in groups.items()],
        build_your_own=byo,
        extras_hidden=extras,
    )


def _compact_name(item: MenuItem, show_allergens: bool) -> str:
    name = _esc(item.name)
    return f"{name} ({_allergen_text(item)})" if show_allergens else name


def compact_lines(hl: Highlights, *, show_allergens: bool = False, budget: int | None = None) -> list[str]:
    """One line per station ("**Station:** A, B, C +N more") plus one
    build-your-own line. If ``budget`` is given, names are dropped from the
    longest station line until the lines fit; lines are never cut mid-name."""

    visible = len(hl.groups)  # stations rendered (the rest summarized)

    def render() -> list[str]:
        out = []
        for g in hl.groups[:visible]:
            names = ", ".join(_compact_name(i, show_allergens) for i in g.items[: g.shown])
            more = f" +{g.hidden} more" if g.hidden else ""
            out.append(f"**{_esc(g.station)}:** {names}{more}")
        if hl.build_your_own:
            out.append("**Build-your-own:** " + ", ".join(_esc(label) for label, _ in hl.build_your_own))
        if visible < len(hl.groups):
            out.append(f"+{len(hl.groups) - visible} more stations — pick one below")
        return out

    lines = render()
    if budget is None:
        return lines
    while len("\n".join(lines)) > budget:
        shrinkable = [(len(lines[i]), i) for i, g in enumerate(hl.groups[:visible]) if g.shown > 1]
        if shrinkable:
            _, idx = max(shrinkable, key=lambda li: (li[0], -li[1]))  # longest line; ties -> earliest station
            hl.groups[idx].shown -= 1
        elif visible > 1:
            visible -= 1  # every station is down to one name: summarize the last ones
        else:
            break
        lines = render()
    return lines


def _menu_header(day: date, meal: Meal, note: str | None, diet: str | None, legend: bool) -> list[str]:
    times = meal.times_text(day)
    desc = [f"{fmt_day(day)} — {times}" if times else fmt_day(day)]
    if note:
        desc.append(f"_{note}_")
    if diet:
        desc.append(f"Showing **{diet}** items only (`{DIETARY_CODES[diet]}`)")
    if legend:
        desc.append(DIETARY_LEGEND)
    return desc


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
    details: bool = False,
    station: str | None = None,
    diet: str | None = None,
    updated: datetime | None = None,
    stale: bool = False,
    note: str | None = None,
) -> discord.Embed:
    """Three presentations of one meal:

    * compact (default): one line per station, extras hidden, no tags/cals;
    * ``details``: the same items, one per line with tags, calories, allergens;
    * ``station``: every item at one station (extras included), with tags/cals.
    """
    if station is not None:
        return _station_embed(hall, day, meal, station, show_allergens=show_allergens or details,
                              diet=diet, updated=updated, stale=stale, note=note)
    hl = highlights(meal, diet)
    embed = discord.Embed(title=f"{hall.name} — {meal.name}", url=hall.url, color=DINING_COLOR)
    embed.set_footer(text=_footer(updated, stale))

    if hl.empty:
        desc = _menu_header(day, meal, note, diet, legend=False)
        desc.append(f"\nNo {diet} items are listed for {meal.name}." if diet else "\nNo dishes are listed for this meal.")
        embed.description = "\n".join(desc)
        return embed

    if not details:
        header = "\n".join(_menu_header(day, meal, note, diet, legend=False))
        budget = COMPACT_ALLERGEN_BUDGET if show_allergens else COMPACT_BUDGET
        fixed = len(embed.title or "") + len(embed.footer.text or "") + len(header) + 2
        lines = compact_lines(hl, show_allergens=show_allergens, budget=max(200, budget - fixed))
        embed.description = header + "\n\n" + "\n".join(lines)
        return embed

    # Details: the compact selection, one item per line.
    embed.description = "\n".join(_menu_header(day, meal, note, diet, legend=True))
    sections: list[tuple[str, list[str]]] = []
    for g in hl.groups:
        lines = [detail_line(i, show_allergens=True) for i in g.items[:STATION_CAP]]
        if len(g.items) > STATION_CAP:
            lines.append(f"+{len(g.items) - STATION_CAP} more — pick the station below")
        sections.append((g.station, lines))
    if hl.build_your_own:
        sections.append((
            "Build-your-own",
            [detail_line(item, show_allergens=True, name=label) for label, item in hl.build_your_own],
        ))
    _add_station_fields(embed, sections)
    return embed


def _station_embed(
    hall: HallConfig,
    day: date,
    meal: Meal,
    station: str,
    *,
    show_allergens: bool,
    diet: str | None,
    updated: datetime | None,
    stale: bool,
    note: str | None,
) -> discord.Embed:
    items = [i for i in meal.items if (i.station or "Other") == station and (not diet or diet in i.dietary)]
    desc = _menu_header(day, meal, note, diet, legend=True)
    if items:
        desc.append("")
        desc.append(pack_lines([detail_line(i, show_allergens=show_allergens) for i in items], STATION_VIEW_LIMIT))
    else:
        desc.append(f"\nNo {diet + ' ' if diet else ''}items are listed at {station} for {meal.name}.")
    embed = discord.Embed(
        title=_clip(f"{hall.name} — {meal.name} · {station}", 256),
        url=hall.url,
        description="\n".join(desc),
        color=DINING_COLOR,
    )
    embed.set_footer(text=_footer(updated, stale))
    return embed


def meal_stations(meal: Meal) -> list[str]:
    """Stations in page order (including ones that only hold extras)."""
    out: list[str] = []
    for item in meal.items:
        s = item.station or "Other"
        if s not in out:
            out.append(s)
    return out


def _add_station_fields(embed: discord.Embed, sections: list[tuple[str, list[str]]]) -> None:
    names = [s for s, _ in sections]
    note_reserve = 200  # room for the "+N more stations" field
    added = 0
    for station, lines in sections:
        if added >= MAX_STATION_FIELDS:
            break
        value = pack_lines(lines)
        fname = _clip(station, 256)
        if len(embed) + len(fname) + len(value) > EMBED_TOTAL_BUDGET - note_reserve:
            room = EMBED_TOTAL_BUDGET - note_reserve - len(embed) - len(fname)
            if room < 80:
                break
            value = pack_lines(lines, room)
        embed.add_field(name=fname, value=value, inline=False)
        added += 1
    rest = names[added:]
    if rest:
        more = _clip(f"+{len(rest)} more station{'s' if len(rest) != 1 else ''}: " + ", ".join(rest), 180)
        embed.add_field(name="More", value=more, inline=False)


def build_closed_embed(hall: HallConfig, dh: DayHours, *, updated: datetime | None, stale: bool) -> discord.Embed:
    lines = [f"{hall.name} has no meal hours listed for {fmt_day(dh.day)}."]
    if dh.notes:
        lines.append("Posted: " + "; ".join(dh.notes))
    embed = discord.Embed(title=f"{hall.name} — Closed", url=hall.url, description="\n".join(lines), color=DINING_COLOR)
    embed.set_footer(text=_footer(updated, stale))
    return embed


def schedule_text(dh: DayHours) -> str:
    if dh.closed:
        return "Closed"
    return " · ".join(f"{p.label + ' ' if p.label else ''}{p.range_text()}" for p in dh.periods)


def hours_groups(hours: list[DayHours]) -> list[list[DayHours]]:
    """Days with identical schedules grouped (consecutive or not), ordered by
    each group's earliest date. All closed days share one group."""
    groups: dict[tuple, list[DayHours]] = {}
    for dh in sorted(hours, key=lambda d: d.day):
        groups.setdefault(dh.signature, []).append(dh)
    return list(groups.values())


def build_hours_embed(
    hall: HallConfig, hours: list[DayHours], now: datetime, *, updated: datetime | None, stale: bool
) -> discord.Embed:
    embed = discord.Embed(
        title=f"{hall.name} — Hours",
        url=hall.url,
        description=status_line(hall_status(hours, now), now),
        color=DINING_COLOR,
    )
    today = now.date()
    for group in hours_groups(hours)[:25]:
        dates = ", ".join(fmt_short_day(dh.day) + (" (today)" if dh.day == today else "") for dh in group)
        embed.add_field(name=_clip(dates, 256), value=_clip(schedule_text(group[0]), 1024), inline=False)
    embed.set_footer(text=_footer(updated, stale, lead=None))
    return embed


def _group_line(g: CloseGroup) -> str:
    names = ", ".join(_esc(n) for n in g.names[: g.shown])
    more = f" +{len(g.names) - g.shown} more" if g.shown < len(g.names) else ""
    return f"**Until {fmt_time(g.closes_at)}{' ⚠️' if g.closing_soon else ''}:** {names}{more}"


def build_open_now_embed(
    report: OpenNowReport,
    now: datetime,
    *,
    area: str | None,
    updated: datetime | None,
    stale: bool,
    others_missing: bool = False,
) -> discord.Embed:
    embed = discord.Embed(
        title="Open right now" + (f" · {area}" if area else ""),
        url=OPEN_NOW_URL,
        description=f"{WEEKDAYS[now.weekday()][:3]} {fmt_clock(now)}",
        color=DINING_COLOR,
    )

    if report.halls:
        lines = []
        for line in report.halls:
            st = line.status
            if st.open and st.current is not None:
                text = open_text(st) + (" ⚠️" if line.closing_soon else "")
            else:
                text = status_line(st, now)
            lines.append(f"{line.hall.short} · {text}")
        embed.add_field(name="Dining halls", value=_clip("\n".join(lines), FIELD_VALUE_LIMIT), inline=False)

    # Copies, so trimming below doesn't mutate the report.
    groups = [] if others_missing else [CloseGroup(g.closes_at, g.names, g.closing_soon) for g in report.groups]
    fixed: list[str] = []  # non-group lines
    if others_missing:
        fixed.append("_Couldn't load the other locations right now._")
    elif not groups and report.upcoming:
        fixed.append("Nothing else is open. Opening next:")
        fixed.extend(f"{_esc(name)} · {opens_text(p, now)}" for name, p in report.upcoming[:6])
    elif not groups:
        fixed.append("Nothing else is open.")
    if report.no_hours:
        fixed.append("No hours listed: " + ", ".join(_esc(n) for n in report.no_hours))

    def value() -> str:
        return "\n".join([_group_line(g) for g in groups] + fixed)

    # Over the field limit: drop names from the longest group, never mid-name.
    text = value()
    while len(text) > FIELD_VALUE_LIMIT and groups:
        longest = max((g for g in groups if g.shown > 1), key=lambda g: len(_group_line(g)), default=None)
        if longest is None:
            break
        longest.shown -= 1
        text = value()
    embed.add_field(name="Everything else", value=_clip(text, FIELD_VALUE_LIMIT), inline=False)

    footer = [GENERIC_HOURS_NOTE]
    if report.fallback_halls:
        footer.append(f"{', '.join(report.fallback_halls)}: typical hours (bu.edu didn't respond)")
    if updated is not None:
        footer.append(f"updated {fmt_clock(updated.astimezone(EASTERN))}")
    embed.set_footer(text=" · ".join(footer) + (" (stale)" if stale else ""))
    return embed


def build_fenway_embed() -> discord.Embed:
    hall = HALLS["fenway"]
    return discord.Embed(
        title=f"{hall.name} — Menu",
        url=hall.url,
        description=(
            "Fenway's dining room is run by Sodexo, so its menu lives on their site, not bu.edu.\n"
            "Today's hours are in `/diningopen`."
        ),
        color=DINING_COLOR,
    )


def embed_lines(embed: discord.Embed) -> list[str]:
    """Rendered text lines (description, then each field's name and value)."""
    lines = (embed.description or "").splitlines()
    for f in embed.fields:
        lines.append(str(f.name))
        lines.extend(str(f.value).splitlines())
    return lines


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
    stale: bool = False  # True when the last refresh failed and this is an older copy


@dataclass
class _CacheEntry:
    value: Any
    fetched_at: datetime
    stored_mono: float
    failed: bool = False


@dataclass
class OpenNowData:
    places: list[Place]
    hall_hours: dict[str, list[DayHours]]
    places_failed: bool
    updated: datetime | None
    stale: bool


def _bad_menu(hours: DayHours | None, meals: list[Meal]) -> bool:
    """Hours say the hall is open but we parsed no meals / no dishes."""
    if hours is None or not hours.periods:
        return False
    return not meals or sum(len(m.items) for m in meals) == 0


# ---------------------------------------------------------------------------
# Views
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
        diet: str | None = None,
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
        self.details = False
        self.station: str | None = None  # None = all-stations highlights
        self.diet: str | None = diet
        self.note: str | None = None
        self.message: discord.Message | None = None
        self._build()

    # -- rendering ---------------------------------------------------------

    @property
    def days(self) -> list[date]:
        return self.page.value.days

    def _meal_list(self) -> list[Meal]:
        return self.meals.value if self.meals is not None else []

    def _current_meal(self) -> Meal | None:
        meals = self._meal_list()
        return meals[min(self.meal_idx, len(meals) - 1)] if meals else None

    def render(self) -> discord.Embed:
        stale = self.page.stale or (self.meals.stale if self.meals else False)
        updated = self.meals.fetched_at if self.meals else self.page.fetched_at
        meal = self._current_meal()
        if meal is None:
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
        return build_menu_embed(
            self.hall,
            self.day,
            meal,
            show_allergens=self.show_allergens,
            details=self.details,
            station=self.station,
            diet=self.diet,
            updated=updated,
            stale=stale,
            note=self.note,
        )

    def _build(self) -> None:
        self.clear_items()
        meals = self._meal_list()
        meal = self._current_meal()
        if meal is not None and self.station not in meal_stations(meal):
            self.station = None
        if meals:
            select: discord.ui.Select = discord.ui.Select(
                placeholder="Pick a meal",
                options=[
                    discord.SelectOption(
                        label=_clip(m.name, 100),
                        value=str(i),
                        description=_clip(m.times_text(self.day), 100) or None,
                        default=(i == self.meal_idx),
                    )
                    for i, m in enumerate(meals[:25])
                ],
                row=0,
            )
            select.callback = self._on_select  # type: ignore[method-assign]
            self.add_item(select)

        if meal is not None and meal.items:
            station_select: discord.ui.Select = discord.ui.Select(
                placeholder="Pick a station to see everything it has",
                options=[
                    discord.SelectOption(
                        label="All stations (highlights)", value=ALL_STATIONS, default=self.station is None
                    )
                ]
                + [
                    discord.SelectOption(
                        label=_clip(s, 100),
                        value=_clip(s, 100),
                        description=f"{sum(1 for i in meal.items if (i.station or 'Other') == s)} items",
                        default=(s == self.station),
                    )
                    for s in meal_stations(meal)[:24]
                ],
                row=1,
            )
            station_select.callback = self._on_station  # type: ignore[method-assign]
            self.add_item(station_select)

        idx = self.days.index(self.day) if self.day in self.days else -1
        prev_btn: discord.ui.Button = discord.ui.Button(
            label="◀ Prev day", style=discord.ButtonStyle.secondary, disabled=idx <= 0, row=2
        )
        prev_btn.callback = self._on_prev  # type: ignore[method-assign]
        next_btn: discord.ui.Button = discord.ui.Button(
            label="Next day ▶", style=discord.ButtonStyle.secondary,
            disabled=idx < 0 or idx >= len(self.days) - 1, row=2,
        )
        next_btn.callback = self._on_next  # type: ignore[method-assign]
        details_btn: discord.ui.Button = discord.ui.Button(
            label="Hide details" if self.details else "Details",
            style=discord.ButtonStyle.primary if self.details else discord.ButtonStyle.secondary,
            disabled=not meals,
            row=2,
        )
        details_btn.callback = self._on_details  # type: ignore[method-assign]
        # Details already include allergens, so the toggle only matters without them.
        allergen_btn: discord.ui.Button = discord.ui.Button(
            label="Hide allergens" if self.show_allergens else "Show allergens",
            style=discord.ButtonStyle.primary if self.show_allergens else discord.ButtonStyle.secondary,
            disabled=not meals or self.details,
            row=2,
        )
        allergen_btn.callback = self._on_allergens  # type: ignore[method-assign]
        self.add_item(prev_btn)
        self.add_item(next_btn)
        self.add_item(details_btn)
        self.add_item(allergen_btn)
        self.add_item(discord.ui.Button(label="bu.edu menu", style=discord.ButtonStyle.link, url=self.hall.url, row=2))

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
            self.station = None
            self.note = None
        await self._refresh(interaction)

    async def _on_station(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        values = (interaction.data or {}).get("values") or []  # type: ignore[union-attr]
        if values:
            self.station = None if values[0] == ALL_STATIONS else values[0]
        await self._refresh(interaction)

    async def _on_details(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        self.details = not self.details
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
        current = self._current_meal()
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
        found = find_meal(meal_list, current.slug) if current is not None else None
        self.meal_idx = found if found is not None else pick_meal(meal_list, new_day, datetime.now(EASTERN))
        self.note = None
        await self._refresh(interaction)

    async def on_timeout(self) -> None:
        _disable(self)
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


def _disable(view: discord.ui.View) -> None:
    for item in view.children:
        if isinstance(item, discord.ui.Button) and item.style == discord.ButtonStyle.link:
            continue
        if isinstance(item, (discord.ui.Button, discord.ui.Select)):
            item.disabled = True


class OpenNowView(discord.ui.View):
    """Area select that re-renders from the data already fetched (no refetch)."""

    def __init__(self, cog: Dining, *, invoker_id: int, data: OpenNowData, area: str | None) -> None:
        super().__init__(timeout=VIEW_TIMEOUT_SECONDS)
        self.cog = cog
        self.invoker_id = invoker_id
        self.data = data
        self.area = area
        self.message: discord.Message | None = None
        self.area_select: discord.ui.Select = discord.ui.Select(placeholder="Area", options=self._options(), row=0)
        self.area_select.callback = self._on_area  # type: ignore[method-assign]
        self.add_item(self.area_select)
        self.add_item(discord.ui.Button(label="Open Now on bu.edu", style=discord.ButtonStyle.link, url=OPEN_NOW_URL, row=1))

    def _options(self) -> list[discord.SelectOption]:
        return [discord.SelectOption(label="Area: All", value=ALL_AREAS, default=self.area is None)] + [
            discord.SelectOption(label=f"Area: {a}", value=a, default=self.area == a) for a in AREAS
        ]

    def render(self, now: datetime | None = None) -> discord.Embed:
        now = now or datetime.now(EASTERN)
        report = build_open_now(self.data.places, self.data.hall_hours, now, self.area)
        return build_open_now_embed(
            report, now, area=self.area, updated=self.data.updated, stale=self.data.stale,
            others_missing=self.data.places_failed,
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.invoker_id:
            await interaction.response.send_message(
                "This list belongs to someone else — run `/diningopen` yourself.", ephemeral=True
            )
            return False
        return True

    async def _on_area(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        values = (interaction.data or {}).get("values") or []  # type: ignore[union-attr]
        if values:
            self.area = None if values[0] == ALL_AREAS else values[0]
            self.area_select.options = self._options()
        await interaction.edit_original_response(embed=self.render(), view=self)

    async def on_timeout(self) -> None:
        _disable(self)
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item[Any]) -> None:
        await self.cog.bot.report_exception(category="dining", affected="view:open-now", error=error)


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------


HALL_CHOICES = [app_commands.Choice(name=h.name, value=h.key) for h in HALLS.values()]
BU_HALL_CHOICES = [app_commands.Choice(name=h.name, value=h.key) for h in BU_HALLS]
MEAL_CHOICES = [app_commands.Choice(name=m.title(), value=m) for m in ("breakfast", "brunch", "lunch", "dinner")]
DAY_CHOICES = [app_commands.Choice(name="Today", value="today"), app_commands.Choice(name="Tomorrow", value="tomorrow")]
AREA_CHOICES = [app_commands.Choice(name=a, value=a) for a in AREAS]
DIET_CHOICES = [app_commands.Choice(name=d.title(), value=d) for d in DIETARY_CODES]


def classify_dining_args(*args: str | None) -> tuple[str | None, str, str | None] | None:
    """Sort the optional /dining args into (meal, day, diet) by value, so the
    prefix form can take them in any order (`=dining warren vegan tomorrow`).
    Returns None if two values claim the same slot."""
    meal: str | None = None
    day: str | None = None
    diet: str | None = None
    for raw in args:
        value = (raw or "").strip().lower()
        if not value:
            continue
        if value in ("today", "tomorrow") and day is None:
            day = value
        elif value in DIET_ALIASES and diet is None:
            diet = DIET_ALIASES[value]
        elif meal is None:
            meal = value
        else:
            return None
    return meal, day or "today", diet


async def setup(bot: TerrierBot) -> None:
    await bot.add_cog(Dining(bot))


class Dining(commands.Cog, name="Dining", description="BU dining hall menus and hours."):
    def __init__(self, bot: TerrierBot) -> None:
        self.bot = bot
        self._session: aiohttp.ClientSession | None = None
        self._cache: dict[tuple[str, ...], _CacheEntry] = {}
        self._locks: dict[tuple[str, ...], asyncio.Lock] = {}
        self._background: dict[tuple[str, ...], asyncio.Task[Any]] = {}
        self._user_agent = USER_AGENT
        print("Dining Cog Ready")

    async def cog_load(self) -> None:
        self._session = aiohttp.ClientSession(timeout=REQUEST_TIMEOUT)
        self.warm_cache.start()

    async def cog_unload(self) -> None:
        self.warm_cache.cancel()
        for task in list(self._background.values()):
            task.cancel()
        if self._session is not None:
            await self._session.close()
            self._session = None

    # -- HTTP ----------------------------------------------------------------

    async def _get_text(self, url: str) -> str:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(timeout=REQUEST_TIMEOUT)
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

    async def _fetch_parse(self, label: str, url: str, parser: Callable[..., Any], *args: Any) -> Any:
        """GET + parse in a worker thread, logging per-step timings."""
        t0 = monotonic_time.perf_counter()
        body = await self._get_text(url)
        t1 = monotonic_time.perf_counter()
        result = await asyncio.to_thread(parser, body, *args)
        t2 = monotonic_time.perf_counter()
        log.info(
            "dining %s: fetch %.0f ms, %d bytes, parse %.0f ms",
            label, (t1 - t0) * 1000, len(body.encode()), (t2 - t1) * 1000,
        )
        return result

    # -- cache (stale-while-revalidate) --------------------------------------

    async def _cached(self, key: tuple[str, ...], ttl: float, loader: Callable[[], Awaitable[Any]]) -> Fetched:
        """Fresh copy -> return it. Expired copy (< MAX_STALE) -> return it now
        and refresh in the background. Nothing usable -> block on a fetch."""
        entry = self._cache.get(key)
        if entry is not None:
            age = monotonic_time.monotonic() - entry.stored_mono
            if age < ttl:
                return Fetched(entry.value, entry.fetched_at, entry.failed)
            if age < MAX_STALE_SECONDS:
                self._refresh_in_background(key, loader)
                return Fetched(entry.value, entry.fetched_at, entry.failed)
        return await self._refresh(key, loader)

    async def _refresh(self, key: tuple[str, ...], loader: Callable[[], Awaitable[Any]]) -> Fetched:
        """Single-flight load. On failure, keeps serving the old copy (marked
        stale); raises only when there is nothing cached at all."""
        requested = monotonic_time.monotonic()
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            entry = self._cache.get(key)
            if entry is not None and entry.stored_mono >= requested:
                return Fetched(entry.value, entry.fetched_at, entry.failed)  # someone else just refreshed
            try:
                value = await loader()
            except (DiningFetchError, DiningLayoutError) as exc:
                if entry is None:
                    raise
                entry.failed = True
                if isinstance(exc, DiningLayoutError):
                    await self.report_layout("/".join(key), exc)
                else:
                    log.warning("dining refresh failed for %s, serving cached copy: %s", key, exc)
                return Fetched(entry.value, entry.fetched_at, stale=True)
            now = datetime.now(EASTERN)
            self._cache[key] = _CacheEntry(value, now, monotonic_time.monotonic())
            return Fetched(value, now)

    def _refresh_in_background(self, key: tuple[str, ...], loader: Callable[[], Awaitable[Any]]) -> None:
        if key in self._background:
            return

        async def run() -> None:
            try:
                await self._refresh(key, loader)
            except DiningFetchError as exc:
                log.warning("dining background refresh failed for %s: %s", key, exc)
            except DiningLayoutError as exc:
                await self.report_layout("/".join(key), exc)
            except Exception as exc:  # never let a background task die silently
                await self.bot.report_exception(category="dining", affected="/".join(key), error=exc)

        task = asyncio.create_task(run())
        self._background[key] = task
        task.add_done_callback(lambda _t: self._background.pop(key, None))

    # -- data accessors --------------------------------------------------------

    def _hall_loader(self, hall: HallConfig) -> Callable[[], Awaitable[HallPage]]:
        async def load() -> HallPage:
            today = datetime.now(EASTERN).date()
            page: HallPage = await self._fetch_parse(
                f"hall:{hall.key}", hall.url, lambda body: parse_page(body, today, parse_menus=False)
            )
            if not page.hours:
                raise DiningLayoutError(f"no hours parsed from {hall.url}")
            if page.skipped_days:
                log.warning("dining: unparsed hour headers for %s: %s", hall.key, page.skipped_days)
            return page

        return load

    async def hall_page(self, hall: HallConfig) -> Fetched:
        """Hours + menu index for a hall (inline menu kept unparsed)."""
        return await self._cached(("hall", hall.key), HALL_TTL_SECONDS, self._hall_loader(hall))

    async def day_meals(self, hall: HallConfig, page: Fetched, day: date) -> Fetched | None:
        """Meals for ``day``: the page's inline menu if it has one (parsed on
        first use), else the ``?menu_day=`` fragment. None if ``day`` isn't in
        the posted hours. Robust at midnight: a cached page whose inline day
        is yesterday just means today comes from the fragment."""
        hp: HallPage = page.value
        dh = hp.day_hours(day)
        if dh is None:
            return None
        if day in hp.menus:
            meals = hp.menus[day]
            if _bad_menu(dh, meals):
                raise DiningLayoutError(f"{hall.key}: hours listed for {day} but no menu items parsed (inline)")
            return Fetched(meals, page.fetched_at, page.stale)

        if day in hp.inline_html:
            inline = hp.inline_html[day]

            async def load() -> list[Meal]:
                t0 = monotonic_time.perf_counter()
                meals = await asyncio.to_thread(parse_meals, inline)
                log.info("dining menu:%s:%s inline parse %.0f ms", hall.key, day, (monotonic_time.perf_counter() - t0) * 1000)
                if _bad_menu(dh, meals):
                    raise DiningLayoutError(f"{hall.key}: hours listed for {day} but no menu items parsed (inline)")
                return meals
        else:
            url = hp.menu_srcs.get(day) or f"{hall.url}?menu_day={day.isoformat()}"

            async def load() -> list[Meal]:
                meals = await self._fetch_parse(f"menu:{hall.key}:{day}", url, parse_menu_fragment)
                if _bad_menu(dh, meals):
                    raise DiningLayoutError(f"{hall.key}: hours listed for {day} but no menu items parsed (fragment)")
                return meals

        return await self._cached(("menu", hall.key, day.isoformat()), MENU_TTL_SECONDS, load)

    async def _open_now_loader(self) -> list[Place]:
        places = await self._fetch_parse("open-now", OPEN_NOW_URL, parse_open_now)
        if not places:
            raise DiningLayoutError("no locations parsed from the Open Now page")
        return places

    async def open_now(self) -> Fetched:
        return await self._cached(("open-now",), OPEN_NOW_TTL_SECONDS, self._open_now_loader)

    async def open_now_data(self) -> OpenNowData:
        """Open Now + the three hall pages, concurrently. Any one source may
        fail: a hall falls back to its typical Open Now hours; if Open Now
        fails, the halls are still shown. Raises only if everything failed."""
        results = await asyncio.gather(
            self.open_now(), *(self.hall_page(h) for h in BU_HALLS), return_exceptions=True
        )
        opened, hall_results = results[0], results[1:]
        sources: list[Fetched] = []
        failures: list[tuple[str, BaseException]] = []

        places: list[Place] = []
        if isinstance(opened, BaseException):
            failures.append(("open-now", opened))
        else:
            places = opened.value
            sources.append(opened)
        hall_hours: dict[str, list[DayHours]] = {}
        for hall, res in zip(BU_HALLS, hall_results):
            if isinstance(res, BaseException):
                failures.append((hall.key, res))
            else:
                hall_hours[hall.key] = res.value.hours
                sources.append(res)

        for affected, exc in failures:
            if isinstance(exc, DiningFetchError):
                log.warning("dining: %s unavailable for /diningopen: %s", affected, exc)
            elif isinstance(exc, Exception):
                await self.report_layout(affected, exc)
        if not sources:
            raise DiningFetchError("no dining sources reachable")
        return OpenNowData(
            places=places,
            hall_hours=hall_hours,
            places_failed=isinstance(opened, BaseException),
            updated=min(s.fetched_at for s in sources),
            stale=any(s.stale for s in sources),
        )

    # -- background warming --------------------------------------------------

    @tasks.loop(minutes=WARM_INTERVAL_MINUTES)
    async def warm_cache(self) -> None:
        """Keep Open Now + hall pages (and today's parsed menus) warm so
        commands almost always hit the cache. Failures are logged; layout
        problems are reported (deduped by report_exception's cooldown)."""
        jobs: list[tuple[str, Callable[[], Awaitable[Any]]]] = [("open-now", self._warm_open_now)]
        jobs += [(h.key, (lambda h=h: self._warm_hall(h))) for h in BU_HALLS]
        for label, job in jobs:
            await asyncio.sleep(random.uniform(0, WARM_JITTER_SECONDS))
            try:
                await job()
            except DiningFetchError as exc:
                log.warning("dining warm-up: %s failed: %s", label, exc)
            except DiningLayoutError as exc:
                await self.report_layout(label, exc)
            except Exception as exc:
                await self.bot.report_exception(category="dining", affected=f"warm:{label}", error=exc)

    async def _warm_open_now(self) -> None:
        await self._refresh(("open-now",), self._open_now_loader)

    async def _warm_hall(self, hall: HallConfig) -> None:
        page = await self._refresh(("hall", hall.key), self._hall_loader(hall))
        await self.day_meals(hall, page, datetime.now(EASTERN).date())

    @warm_cache.before_loop
    async def _before_warm(self) -> None:
        await self.bot.wait_until_ready()

    # -- error helpers -------------------------------------------------------

    @staticmethod
    def friendly_error(url: str) -> str:
        return f"Couldn't load BU Dining right now — check the official page instead: <{url}>"

    async def report_layout(self, affected: str, exc: BaseException) -> None:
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
        diet="Only show items tagged vegan / vegetarian / gluten-free / halal",
    )
    @app_commands.choices(hall=HALL_CHOICES, meal=MEAL_CHOICES, day=DAY_CHOICES, diet=DIET_CHOICES)
    async def dining(
        self,
        ctx: Context,
        hall: str | None = None,
        meal: str | None = None,
        day: str | None = None,
        diet: str | None = None,
    ) -> None:
        """Show a dining hall menu. =dining <marciano|warren|west|fenway> [meal] [today|tomorrow] [diet]"""
        hall_cfg = HALLS.get((hall or "").strip().lower())
        if hall_cfg is None:
            await ctx.send(DINING_USAGE)
            return
        parsed = classify_dining_args(meal, day, diet)
        if parsed is None:
            await ctx.send(DINING_USAGE)
            return
        meal, day_key, diet = parsed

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
            weekday = WEEKDAYS[target.weekday()]
            if found is not None:
                idx = found
                got = meal_list[found]
                if not (got.slug.lower().startswith(wanted) or got.name.lower().startswith(wanted)):
                    note = f"No {meal.strip().title()} on {weekday} — showing {got.name}."
            else:
                note = f"No {meal.strip().title()} listed for {weekday} — showing {meal_list[idx].name}."

        view = DiningView(
            self, invoker_id=ctx.author.id, hall=hall_cfg, page=page, day=target, meals=meals, meal_idx=idx,
            diet=diet,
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
        await ctx.defer()
        area_key: str | None = None
        if area:
            area_key = next((a for a in AREAS if a.lower() == area.strip().lower()), None)
            if area_key is None:
                await ctx.send(OPEN_USAGE)
                return
        try:
            data = await self.open_now_data()
        except (DiningFetchError, DiningLayoutError) as exc:
            await self._handle_error(ctx, "open-now", OPEN_NOW_URL, exc)
            return
        view = OpenNowView(self, invoker_id=ctx.author.id, data=data, area=area_key)
        view.message = await ctx.send(embed=view.render(), view=view)


# Slash: `hall` is required (Discord enforces it). Prefix: the Python default of
# None lets `=dining` with no hall reply with a one-line usage instead of the
# bot-wide "Missing argument" error. _params is shared by the copies discord.py
# makes when the cog is instantiated; tests/test_dining.py guards this.
for _cmd in (Dining.dining, Dining.dininghours):
    _cmd.app_command._params["hall"].required = True  # type: ignore[union-attr]
