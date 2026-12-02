"""Tests for cogs/campus/diningCog.py.

Fixtures in tests/fixtures/ are trimmed copies of real bu.edu pages fetched
2026-12-02 (nutrition tables stripped; markup otherwise unchanged).
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from cogs.campus import diningCog as d
from cogs.campus.diningCog import (
    EASTERN,
    HALLS,
    DayHours,
    Meal,
    MenuItem,
    Period,
    build_menu_embed,
    build_open_now,
    build_open_now_embed,
    hall_status,
    parse_day_header,
    parse_hours,
    parse_meals,
    parse_open_now,
    parse_page,
    pick_meal,
)

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 2)  # Wednesday; the day the fixtures were captured


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def at(y: int, mo: int, dd: int, h: int, mi: int = 0) -> datetime:
    return datetime(y, mo, dd, h, mi, tzinfo=EASTERN)


@pytest.fixture(scope="module")
def page():
    return parse_page(fixture("hall_marciano.html"), TODAY)


@pytest.fixture(scope="module")
def places():
    return parse_open_now(fixture("open_now.html"))


def place(places, prefix):
    return next(p for p in places if p.name.startswith(prefix))


# Hand-made hours: a weekday with a gap between meals, a Sunday with
# Brunch/Dinner, a closed day with non-time text, and a day with no list.
HANDMADE_HOURS = """
<div>
  <h4 class="location-single-hours-day">Saturday, December 5th</h4>
  <ol class="location-single-hours-list">
    <li class="location-hours-daygroup"><h5 class="daygroup-days">Lunch</h5><span class="daygroup-times">11:00 AM - 2:00 PM</span></li>
    <li class="location-hours-daygroup"><h5 class="daygroup-days">Dinner</h5><span class="daygroup-times">5:00 PM - 9:00 PM</span></li>
  </ol>
  <h4 class="location-single-hours-day">Sunday, December 6th</h4>
  <ol class="location-single-hours-list">
    <li class="location-hours-daygroup"><h5 class="daygroup-days">Brunch</h5><span class="daygroup-times">10:00 AM – 4:00 PM</span></li>
    <li class="location-hours-daygroup"><h5 class="daygroup-days">Dinner</h5><span class="daygroup-times">4:00 PM – 9:00 PM</span></li>
  </ol>
  <h4 class="location-single-hours-day">Monday, December 7th</h4>
  <ol class="location-single-hours-list">
    <li class="location-hours-daygroup"><h5 class="daygroup-days">All Day</h5><span class="daygroup-times">Closed</span></li>
  </ol>
  <h4 class="location-single-hours-day">Tuesday, December 8th</h4>
  <h4 class="location-single-hours-day">Wednesday, December 9th</h4>
  <ol class="location-single-hours-list">
    <li class="location-hours-daygroup"><h5 class="daygroup-days">Breakfast</h5><span class="daygroup-times">7:00 AM - 11:00 AM</span></li>
  </ol>
</div>
"""


# ---------------------------------------------------------------------------
# Hours
# ---------------------------------------------------------------------------


def test_hours_from_real_page(page):
    days = page.hours
    assert [dh.day for dh in days] == [TODAY + timedelta(days=i) for i in range(7)]
    wed = days[0]
    assert [(p.label, p.range_text()) for p in wed.periods] == [
        ("Breakfast", "7:00 AM – 11:00 AM"),
        ("Lunch", "11:00 AM – 5:00 PM"),
        ("Dinner", "5:00 PM – 9:00 PM"),
    ]
    sunday = next(dh for dh in days if dh.day == date(2026, 12, 6))
    assert [p.label for p in sunday.periods] == ["Brunch", "Dinner"]
    assert page.skipped_days == []


def test_handmade_hours_sunday_closed_and_missing_list():
    days = {dh.day: dh for dh in parse_hours(HANDMADE_HOURS, TODAY)}
    assert [p.label for p in days[date(2026, 12, 6)].periods] == ["Brunch", "Dinner"]
    closed = days[date(2026, 12, 7)]
    assert closed.closed and closed.notes == ["All Day Closed"]
    no_list = days[date(2026, 12, 8)]
    assert no_list.closed and no_list.notes == []
    # The Tuesday header has no list; it must not steal Wednesday's.
    assert [p.label for p in days[date(2026, 12, 9)].periods] == ["Breakfast"]


@pytest.mark.parametrize(
    "text,today,expected",
    [
        ("Wednesday, December 2nd", date(2026, 12, 2), date(2026, 12, 2)),
        ("Friday, January 1st", date(2026, 12, 29), date(2027, 1, 1)),  # Dec -> Jan
        ("Wednesday, December 30th", date(2027, 1, 2), date(2026, 12, 30)),  # page cached across New Year
        ("Thursday, Feb 29th", date(2028, 2, 27), date(2028, 2, 29)),
        ("Someday, Smarch 3rd", date(2026, 12, 2), None),
    ],
)
def test_day_header_year_inference(text, today, expected):
    assert parse_day_header(text, today) == expected


# ---------------------------------------------------------------------------
# Menus
# ---------------------------------------------------------------------------


def test_page_menu_inline_only(page):
    assert list(page.menus) == [TODAY]  # other days are empty data-menu-src stubs
    assert sorted(page.menu_srcs) == [TODAY + timedelta(days=i) for i in range(1, 7)]
    assert page.menu_srcs[TODAY + timedelta(days=1)].endswith("?menu_day=2026-12-03")
    meals = page.menus[TODAY]
    assert [(m.slug, m.name, m.times) for m in meals] == [
        ("breakfast", "Breakfast", "7:00 AM - 11:00 AM"),
        ("lunch", "Lunch", "11:00 AM - 5:00 PM"),
    ]
    # The site nav's li.menu-item must not be mistaken for a dish.
    names = [i.name for m in meals for i in m.items]
    assert len(names) == 6 and "Rhetty To Go" not in names


def test_item_fields_and_tag_split(page):
    items = {i.name: i for m in page.menus[TODAY] for i in m.items}
    donut = items["Powdered Sugar Donut"]
    assert donut.station == "Bakery"
    assert donut.calories == 235
    assert donut.dietary == ("vegetarian",)
    assert set(donut.allergens) == {"egg", "milk", "soy", "wheat"}
    assert donut.warning == ""  # "Notice:" with nothing after it

    compote = items["Apple-Brown Sugar Compote"]
    assert set(compote.dietary) == {"vegetarian", "vegan", "halal"}
    assert compote.codes == ["VG", "H"]  # vegan drops V
    assert compote.allergens == ("soy",)

    # Real "no nutrition data" item: no panel, so no tags, calories or allergen list.
    soup = items["Tomato Basil Soup"]
    assert (soup.station, soup.dietary, soup.allergens, soup.calories) == ("Soup", (), (), None)
    assert soup.warning.startswith("Nutrition data is unavailable at this time")
    assert soup.allergen_info is False
    line = d.item_line(soup, show_allergens=True)
    assert "⚠️ Nutrition data is unavailable" in line and "allergen info unavailable" in line
    assert "contains: none listed" not in line


def test_item_cool_food_warning_and_missing_calories():
    html = """
    <li class="menu-meal-period"><h4><span class="js-meal-period-name" data-meal-period-slug="late-night">Late Night</span>
    <span class="js-meal-period-times">9:00 PM - 1:00 AM</span></h4><ol class="menu-dishes">
      <li class="menu-item menu-main menu-has-warning">
        <aside class="menu-warning menu-substitution"><em>Notice:</em> Nutrition data is unavailable at this time.</aside>
        <h4 class="menu-item-title">Mystery Soup</h4>
        <span class="menu-station">at the <strong class="js-sortby-station">Soup</strong>
          <ul class="menu-item-dietary-restriction"><li class="cool-food">Cool Food</li><li class="gluten-free">GF</li><li class="vegetarian">V</li><li class="milk">Milk</li></ul>
        </span>
        <ul class="menu-nutrition-overview"><li class="menu-nutrition-cals"><strong></strong> cals</li></ul>
      </li>
      <li class="menu-item menu-main menu-has-warning">
        <aside class="menu-warning menu-substitution"><em>Notice:</em> </aside>
        <div class="menu-item-wrapper"><h4 class="menu-item-title">Grill Works</h4>
        <span class="menu-station">at the <strong class="js-sortby-station">Grill</strong></span>
        <aside class="menu-nodata">Nutrition varies with options.</aside></div>
        <section class="nutrition-facts"><ul class="nutrition-facts-allergens js-filterby-allergen"></ul></section>
      </li>
    </ol></li>"""
    (meal,) = parse_meals(html)
    assert (meal.slug, meal.name) == ("late-night", "Late Night")
    item, grill = meal.items
    # Bare aside.menu-nodata (no menu-warning class) still counts; empty list -> "none listed".
    assert grill.warning == "Nutrition varies with options." and grill.allergen_info
    assert "contains: none listed" in d.item_line(grill, show_allergens=True)
    assert item.dietary == ("gluten-free", "vegetarian")  # cool-food ignored
    assert item.allergens == ("milk",)  # non-dietary class in the dietary list -> allergen
    assert item.codes == ["V", "GF"]
    assert item.calories is None
    assert item.warning == "Nutrition data is unavailable at this time."
    line = d.item_line(item, show_allergens=True)
    assert "⚠️ Nutrition data is unavailable" in line and "contains: milk" in line
    assert "cal" not in line.split("⚠️")[0]


def test_fragment_parsing():
    meals = parse_meals(fixture("menu_day_fragment.html"))
    assert [m.name for m in meals] == ["Breakfast", "Dinner"]
    assert all(len(m.items) == 2 for m in meals)
    turnover = next(i for m in meals for i in m.items if i.name == "Apple Turnover")
    assert turnover.codes == ["VG", "H"] and set(turnover.allergens) == {"soy", "wheat"}
    pizza = next(i for m in meals for i in m.items if i.name == "Cheeseburger Pizza")
    assert pizza.dietary == ()
    assert {"tree-nuts", "peanuts", "shellfish", "fish", "sesame"} <= set(pizza.allergens)


# ---------------------------------------------------------------------------
# Period
# ---------------------------------------------------------------------------


def test_period_parse_12h():
    p = Period.parse("7:00 AM - 11:00 AM", TODAY, "Breakfast")
    assert (p.start, p.end) == (at(2026, 12, 2, 7), at(2026, 12, 2, 11))
    assert Period.parse("10:00 PM – 1:00 AM", TODAY).end == at(2026, 12, 3, 1)
    assert Period.parse("5 PM - 12:00 AM", TODAY).end == at(2026, 12, 3, 0)
    assert Period.parse("Noon - 2 p.m.", TODAY).start == at(2026, 12, 2, 12)
    assert Period.parse("Closed", TODAY) is None
    assert Period.parse("", TODAY) is None


def test_period_from_24h_edge_cases():
    assert Period.from_24h("07:00", "24:00", TODAY).end == at(2026, 12, 3, 0)
    over = Period.from_24h("22:30", "01:00", TODAY)
    assert (over.start, over.end) == (at(2026, 12, 2, 22, 30), at(2026, 12, 3, 1))
    assert Period.from_24h("10:30", "02:00", TODAY).end == at(2026, 12, 3, 2)
    assert Period.from_24h("", "", TODAY) is None
    assert Period.from_24h("11:00", "", TODAY) is None
    assert Period.from_24h("25:00", "26:00", TODAY) is None
    p = Period.from_24h("11:00", "20:00", TODAY)
    assert p.contains(at(2026, 12, 2, 11)) and not p.contains(at(2026, 12, 2, 20))


# ---------------------------------------------------------------------------
# hall_status / pick_meal
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def handmade():
    return parse_hours(HANDMADE_HOURS, TODAY)


def test_hall_status_open_follows_back_to_back_meals(page):
    st = hall_status(page.hours, at(2026, 12, 2, 16, 30))
    assert st.open and st.current.label == "Lunch"
    assert st.closes_at == at(2026, 12, 2, 21)  # Lunch runs straight into Dinner
    assert st.next.start == at(2026, 12, 3, 7)


def test_hall_status_between_meals(handmade):
    now = at(2026, 12, 5, 15)
    st = hall_status(handmade, now)
    assert not st.open and st.next.label == "Dinner"
    assert d.status_text(st, now) == "Closed — opens for Dinner at 5:00 PM"


def test_hall_status_after_close_goes_to_next_day(handmade):
    now = at(2026, 12, 5, 22)
    st = hall_status(handmade, now)
    assert not st.open and st.next.label == "Brunch" and st.next.start == at(2026, 12, 6, 10)
    assert "opens tomorrow for Brunch at 10:00 AM" in d.status_text(st, now)


def test_hall_status_closed_day_skips_ahead(handmade):
    now = at(2026, 12, 7, 12)  # Monday "Closed", Tuesday no list
    st = hall_status(handmade, now)
    assert not st.open and st.next.start == at(2026, 12, 9, 7)
    assert "opens Wednesday for Breakfast" in d.status_text(st, now)


def _meals(*spec):
    return [Meal(slug=n.lower(), name=n, times=t) for n, t in spec]


def test_pick_meal():
    meals = _meals(("Breakfast", "7:00 AM - 11:00 AM"), ("Lunch", "11:00 AM - 5:00 PM"), ("Dinner", "5:00 PM - 9:00 PM"))
    assert pick_meal(meals, TODAY, at(2026, 12, 2, 12)) == 1  # current
    assert pick_meal(meals, TODAY, at(2026, 12, 2, 6)) == 0  # next
    assert pick_meal(meals, TODAY, at(2026, 12, 2, 23)) == 2  # last
    assert pick_meal(meals, TODAY + timedelta(days=1), at(2026, 12, 2, 12)) == 0  # other day -> first
    gap = _meals(("Brunch", "10:00 AM - 2:00 PM"), ("Dinner", "5:00 PM - 9:00 PM"))
    assert pick_meal(gap, TODAY, at(2026, 12, 2, 15)) == 1
    assert pick_meal([], TODAY, at(2026, 12, 2, 12)) == 0


def test_find_meal_fallbacks():
    sunday = _meals(("Brunch", "10:00 AM - 4:00 PM"), ("Dinner", "4:00 PM - 9:00 PM"))
    assert d.find_meal(sunday, "dinner") == 1
    assert d.find_meal(sunday, "din") == 1
    assert d.find_meal(sunday, "breakfast") == 0  # -> Brunch
    weekday = _meals(("Breakfast", "x"), ("Lunch", "y"))
    assert d.find_meal(weekday, "brunch") == 0
    assert d.find_meal(weekday, "late night") is None


# ---------------------------------------------------------------------------
# Embed limits
# ---------------------------------------------------------------------------


def test_menu_embed_respects_discord_limits():
    items = [
        MenuItem(
            name=f"Extremely Long Dish Name Number {s}-{i} With Many Words " * 2,
            station=f"Station {s}",
            dietary=("vegan", "vegetarian", "gluten-free", "halal"),
            allergens=("soy", "wheat", "milk", "egg", "sesame", "tree-nuts"),
            calories=999,
        )
        for s in range(40)
        for i in range(30)
    ]
    meal = Meal(slug="dinner", name="Dinner", times="5:00 PM - 9:00 PM", items=items)
    for show in (False, True):
        e = build_menu_embed(HALLS["warren"], TODAY, meal, show_allergens=show, updated=at(2026, 12, 2, 14), stale=True)
        assert len(e) <= 6000
        assert len(e.fields) <= 25
        assert all(len(f.value) <= 1024 and len(f.name) <= 256 for f in e.fields)
        assert any(f.value.endswith("more") for f in e.fields)
        assert e.fields[-1].name == "More" and "more stations" in e.fields[-1].value
        assert e.footer.text.endswith("(stale)") and "Always tell the chef about allergies" in e.footer.text
        assert e.title == "Warren Towers — Dinner"


def test_menu_embed_lines(page):
    meal = page.menus[TODAY][0]
    e = build_menu_embed(HALLS["marciano"], TODAY, meal, updated=at(2026, 12, 2, 14, 5))
    assert e.description.startswith("Wednesday, December 2 — 7:00 AM - 11:00 AM")
    bakery = next(f for f in e.fields if f.name == "Bakery")
    assert "- Powdered Sugar Donut `V` — 235 cal" in bakery.value
    assert "updated 2:05 PM" in e.footer.text and "(stale)" not in e.footer.text
    e2 = build_menu_embed(HALLS["marciano"], TODAY, meal, show_allergens=True)
    assert "contains: egg, milk, soy, wheat" in next(f for f in e2.fields if f.name == "Bakery").value


def test_pack_lines():
    assert d.pack_lines(["a", "b"]) == "a\nb"
    packed = d.pack_lines(["x" * 300] * 10)
    assert len(packed) <= 1024 and packed.endswith("+7 more")


# ---------------------------------------------------------------------------
# Open Now
# ---------------------------------------------------------------------------


def test_parse_open_now(places):
    by = {p.name: p for p in places}
    assert "After Hours at West Campus" in by  # nested <span> suffix joined
    assert by["Tawa at the GSU"].area == "Other"  # missing campus
    assert by["Domino’s Pizza"].area == "Other"  # "Online Ordering"
    fenway = by["Fenway Campus Center Dining Room"]
    assert fenway.area == "Fenway" and [s.label for s in fenway.schedules] == ["Breakfast", "Lunch", "Dinner"]
    assert not by["Raising Cane’s Chicken Fingers"].has_hours
    assert by["The Fresh Food Co. at Marciano Commons"].slug == "marciano"
    assert d.hall_key_for(by["The Fresh Food Co. at Marciano Commons"]) == "marciano"
    assert d.hall_key_for(fenway) is None  # Fenway is linkout; generic hours


def _open_names(report):
    return {e.place.name: e for entries in report.open_by_area.values() for e in entries}


def test_open_now_overnight_and_yesterdays_span(places):
    r = build_open_now(places, {}, at(2026, 12, 2, 0, 30))
    names = _open_names(r)
    assert "After Hours at West Campus" in names  # 22:30 -> 01:00 from yesterday
    assert names["After Hours at West Campus"].closing_soon
    assert "Domino’s Pizza" in names and not names["Domino’s Pizza"].closing_soon
    assert "Buick Street Market" not in names
    assert [p.name for p in r.no_hours] == ["Raising Cane’s Chicken Fingers"]


def test_open_now_24_00_close_and_closing_soon(places):
    r = build_open_now(places, {}, at(2026, 12, 2, 23, 30))
    buick = _open_names(r)["Buick Street Market"]
    assert buick.text == "until 12:00 AM" and buick.closing_soon
    r = build_open_now(places, {}, at(2026, 12, 2, 19, 15))
    names = _open_names(r)
    assert names["Basho Express"].closing_soon  # closes 8:00 PM
    r = build_open_now(places, {}, at(2026, 12, 2, 18, 0))
    assert not _open_names(r)["Basho Express"].closing_soon


def test_open_now_per_meal_gap_and_labels(places):
    r = build_open_now(places, {}, at(2026, 12, 2, 11, 15))
    names = _open_names(r)
    assert "Fenway Campus Center Dining Room" not in names  # Breakfast ended 11:00, Lunch at 11:30
    assert any(pl.name.startswith("Fenway") and p.label == "Lunch" for pl, p in r.upcoming)
    r = build_open_now(places, {}, at(2026, 12, 2, 12))
    assert _open_names(r)["Fenway Campus Center Dining Room"].text == "Lunch until 4:30 PM"


def test_open_now_hall_override(places, handmade, page):
    now = at(2026, 12, 7, 12)  # handmade Monday is "Closed"; generic hours say Lunch
    r = build_open_now(places, {"marciano": handmade}, now)
    assert "The Fresh Food Co. at Marciano Commons" not in _open_names(r)
    assert r.overridden == ["marciano"]
    # With the real page's hours, Lunch until 5 isn't "closing soon" at 4:30 (Dinner follows).
    r = build_open_now(places, {"marciano": page.hours}, at(2026, 12, 2, 16, 30))
    e = _open_names(r)["The Fresh Food Co. at Marciano Commons"]
    assert e.text == "Lunch until 5:00 PM" and not e.closing_soon
    emb = build_open_now_embed(r, at(2026, 12, 2, 16, 30), area=None, updated=None, stale=False)
    assert "Marciano Commons: today's posted hours" in emb.footer.text
    assert d.GENERIC_HOURS_CAVEAT in emb.footer.text


def test_open_now_nothing_open_shows_next(places):
    now = at(2026, 12, 2, 3, 0)
    r = build_open_now(places, {}, now)
    assert not r.any_open
    emb = build_open_now_embed(r, now, area=None, updated=None, stale=False)
    nxt = next(f for f in emb.fields if f.name == "Opening next")
    assert nxt.value.splitlines()[0].endswith("opens at 7:00 AM")


def test_open_now_area_filter(places):
    r = build_open_now(places, {}, at(2026, 12, 2, 12), area="West")
    assert {e.place.area for entries in r.open_by_area.values() for e in entries} == {"West"}
    assert r.no_hours and r.no_hours[0].area == "West"


# ---------------------------------------------------------------------------
# Cog plumbing (no network)
# ---------------------------------------------------------------------------


def make_cog():
    bot = MagicMock()
    bot.report_exception = AsyncMock()
    return d.Dining(bot)


def test_slash_hall_is_required_prefix_optional():
    cog = make_cog()
    for cmd in (cog.dining, cog.dininghours):
        params = cmd.app_command._params
        assert params["hall"].required is True
    assert cog.dining.app_command._params["meal"].required is False
    assert cog.dining.clean_params["hall"].default is None  # prefix side: usage, not an error


def test_prefix_missing_hall_replies_with_usage():
    cog = make_cog()
    ctx = MagicMock()
    ctx.send = AsyncMock()
    ctx.defer = AsyncMock()
    asyncio.run(d.Dining.dining.callback(cog, ctx))
    ctx.send.assert_awaited_once_with(d.DINING_USAGE)
    ctx.send.reset_mock()
    asyncio.run(d.Dining.dining.callback(cog, ctx, "andover"))
    ctx.send.assert_awaited_once_with(d.DINING_USAGE)
    ctx.send.reset_mock()
    asyncio.run(d.Dining.dininghours.callback(cog, ctx))
    ctx.send.assert_awaited_once_with(d.HOURS_USAGE)
    ctx.defer.assert_not_awaited()


def test_cache_single_flight_ttl_and_stale():
    cog = make_cog()
    calls = 0

    async def loader():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return calls

    async def run():
        a, b = await asyncio.gather(cog._cached(("k",), 60, loader), cog._cached(("k",), 60, loader))
        assert (a.value, b.value, calls) == (1, 1, 1)
        cog._cache[("k",)].stored_mono -= 120  # expire

        async def failing():
            raise d.DiningFetchError("down")

        stale = await cog._cached(("k",), 60, failing)
        assert stale.value == 1 and stale.stale
        with pytest.raises(d.DiningFetchError):
            await cog._cached(("other",), 60, failing)

    asyncio.run(run())


def test_day_meals_inline_fragment_and_layout_error(page):
    cog = make_cog()
    fetched = d.Fetched(page, at(2026, 12, 2, 14))
    urls = []

    async def fake_get(url):
        urls.append(url)
        return fixture("menu_day_fragment.html")

    cog._get_text = fake_get

    async def run():
        today = await cog.day_meals(HALLS["marciano"], fetched, TODAY)
        assert [m.name for m in today.value] == ["Breakfast", "Lunch"] and urls == []
        tomorrow = await cog.day_meals(HALLS["marciano"], fetched, TODAY + timedelta(days=1))
        assert [m.name for m in tomorrow.value] == ["Breakfast", "Dinner"]
        assert urls == ["https://www.bu.edu/dining/location/marciano/?menu_day=2026-12-03"]
        await cog.day_meals(HALLS["marciano"], fetched, TODAY + timedelta(days=1))
        assert len(urls) == 1  # cached
        assert await cog.day_meals(HALLS["marciano"], fetched, TODAY + timedelta(days=30)) is None

        async def empty_get(url):
            return "<html><body></body></html>"

        cog._get_text = empty_get
        with pytest.raises(d.DiningLayoutError):
            await cog.day_meals(HALLS["marciano"], fetched, TODAY + timedelta(days=2))

    asyncio.run(run())


def test_view_builds_and_renders(page):
    cog = make_cog()
    fetched = d.Fetched(page, at(2026, 12, 2, 14))

    async def run():
        meals = await cog.day_meals(HALLS["marciano"], fetched, TODAY)
        view = d.DiningView(cog, invoker_id=1, hall=HALLS["marciano"], page=fetched, day=TODAY, meals=meals, meal_idx=1)
        select = next(c for c in view.children if isinstance(c, d.discord.ui.Select))
        assert [o.label for o in select.options] == ["Breakfast", "Lunch"] and select.options[1].default
        buttons = {c.label: c for c in view.children if isinstance(c, d.discord.ui.Button)}
        assert buttons["◀ Prev day"].disabled and not buttons["Next day ▶"].disabled
        assert buttons["bu.edu menu"].url == HALLS["marciano"].url
        assert view.render().title == "Marciano Commons — Lunch"
        view.show_allergens = True
        assert "contains:" in view.render().fields[0].value
        await view.on_timeout()
        assert all(c.disabled for c in view.children if not (isinstance(c, d.discord.ui.Button) and c.url))
        view.stop()

    asyncio.run(run())
