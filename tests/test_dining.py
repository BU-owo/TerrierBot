"""Tests for cogs/campus/diningCog.py.

Fixtures in tests/fixtures/ are trimmed copies of real bu.edu pages fetched
2026-12-02:
  marciano_page.html   whole Marciano page, structure/order kept; scripts,
                       nutrition tables and most build-your-own ingredient
                       rows removed. Parses identically to the 2.5 MB original.
  menu_day_fragment.html  two meals from a ?menu_day= fragment
  open_now.html        all 27 Open Now places
Set DINING_FULL_PAGE=/path/to/saved/marciano.html to also run the
parse_hours_only check against an untrimmed page.
"""

from __future__ import annotations

import asyncio
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from cogs.campus import diningCog as d
from cogs.campus.diningCog import (
    EASTERN,
    HALLS,
    Meal,
    MenuItem,
    Period,
    build_hours_embed,
    build_menu_embed,
    build_open_now,
    build_open_now_embed,
    embed_lines,
    fmt_range,
    fmt_time,
    hall_status,
    highlights,
    parse_day_header,
    parse_hours,
    parse_hours_only,
    parse_meals,
    parse_open_now,
    parse_page,
    pick_meal,
    status_line,
)

FIXTURES = Path(__file__).parent / "fixtures"
TODAY = date(2026, 12, 2)  # Wednesday; the day the fixtures were captured


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def at(y: int, mo: int, dd: int, h: int, mi: int = 0) -> datetime:
    return datetime(y, mo, dd, h, mi, tzinfo=EASTERN)


NOW = at(2026, 12, 2, 16, 17)


@pytest.fixture(scope="module")
def page():
    return parse_page(fixture("marciano_page.html"), TODAY)


@pytest.fixture(scope="module")
def places():
    return parse_open_now(fixture("open_now.html"))


def meal_named(page, name):
    return next(m for m in page.menus[TODAY] if m.name == name)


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


@pytest.fixture(scope="module")
def handmade():
    return parse_hours(HANDMADE_HOURS, TODAY)


# ---------------------------------------------------------------------------
# Hours parsing
# ---------------------------------------------------------------------------


def test_hours_from_real_page(page):
    days = page.hours
    assert [dh.day for dh in days] == [TODAY + timedelta(days=i) for i in range(7)]
    assert [(p.label, p.range_text()) for p in days[0].periods] == [
        ("Breakfast", "7–11 AM"),
        ("Lunch", "11 AM–5 PM"),
        ("Dinner", "5–9 PM"),
    ]
    sunday = next(dh for dh in days if dh.day == date(2026, 12, 6))
    assert [p.label for p in sunday.periods] == ["Brunch", "Dinner"]
    assert page.skipped_days == []


def test_parse_hours_only_matches_full_parse(page):
    html = fixture("marciano_page.html")
    full = parse_hours(d._soup(html), TODAY)
    sliced = parse_hours_only(html, TODAY)
    assert [(h.day, h.periods, h.notes) for h in sliced] == [(h.day, h.periods, h.notes) for h in full]
    assert len(full) == 7


@pytest.mark.skipif(not os.environ.get("DINING_FULL_PAGE"), reason="set DINING_FULL_PAGE to a saved full hall page")
def test_parse_hours_only_matches_full_parse_untrimmed():
    html = Path(os.environ["DINING_FULL_PAGE"]).read_text(encoding="utf-8")
    full = parse_hours(d._soup(html), TODAY)
    assert [(h.day, h.periods) for h in parse_hours_only(html, TODAY)] == [(h.day, h.periods) for h in full]


def test_parse_hours_only_falls_back_without_markers():
    assert parse_hours_only("<html><body>nothing here</body></html>", TODAY) == []


def test_handmade_hours_sunday_closed_and_missing_list(handmade):
    days = {dh.day: dh for dh in handmade}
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
# Menu parsing
# ---------------------------------------------------------------------------


def test_page_menu_inline_only(page):
    assert list(page.menus) == [TODAY]  # other days are empty data-menu-src stubs
    assert sorted(page.menu_srcs) == [TODAY + timedelta(days=i) for i in range(1, 7)]
    assert page.menu_srcs[TODAY + timedelta(days=1)].endswith("?menu_day=2026-12-03")
    assert {m.name: len(m.items) for m in page.menus[TODAY]} == {"Breakfast": 16, "Lunch": 54, "Dinner": 55}
    # The site nav's li.menu-item must not be mistaken for a dish.
    assert "Rhetty To Go" not in {i.name for m in page.menus[TODAY] for i in m.items}


def test_lazy_page_keeps_inline_html(page):
    lazy = parse_page(fixture("marciano_page.html"), TODAY, parse_menus=False)
    assert lazy.menus == {} and list(lazy.inline_html) == [TODAY]
    assert [(m.name, m.items) for m in parse_meals(lazy.inline_html[TODAY])] == [
        (m.name, m.items) for m in page.menus[TODAY]
    ]


def test_item_fields_and_tag_split(page):
    items = {i.name: i for m in page.menus[TODAY] for i in m.items}
    donut = items["Powdered Sugar Donut"]
    assert (donut.station, donut.calories, donut.dietary) == ("Bakery", 235, ("vegetarian",))
    assert set(donut.allergens) == {"egg", "milk", "soy", "wheat"}
    assert donut.notice == "" and donut.nodata == ""  # "Notice:" with nothing after it

    compote = items["Apple-Brown Sugar Compote"]
    assert set(compote.dietary) == {"vegetarian", "vegan", "halal"}
    assert compote.codes == ["VG", "H"]  # vegan drops V
    assert compote.allergens == ("soy",)

    # Real "no nutrition data" item: no panel, so no tags, calories or allergen list.
    soup = items["Tomato Basil Soup"]
    assert (soup.station, soup.dietary, soup.allergens, soup.calories) == ("Soup", (), (), None)
    assert soup.nodata.startswith("Nutrition data is unavailable at this time")
    assert soup.allergen_info is False


def test_build_your_own_ignores_ingredient_tags(page):
    """Regression: the omelet station's ingredient rows (Diced Tomatoes: vegan)
    must not make the station itself vegan."""
    breakfast = meal_named(page, "Breakfast")
    omelet = next(i for i in breakfast.items if i.name == "Create Your Own Omelet Station")
    assert omelet.dietary == ("vegetarian", "halal")
    assert omelet.allergens == () and omelet.allergen_info is False
    assert omelet.nodata == "Nutrition varies with options."


def test_item_cool_food_notice_and_bare_nodata():
    html = """
    <li class="menu-meal-period"><h4><span class="js-meal-period-name" data-meal-period-slug="late-night">Late Night</span>
    <span class="js-meal-period-times">9:00 PM - 1:00 AM</span></h4><ol class="menu-dishes">
      <li class="menu-item menu-main menu-has-warning">
        <aside class="menu-warning menu-substitution"><em>Notice:</em> Made with almond milk today.</aside>
        <h4 class="menu-item-title">Mystery Soup</h4>
        <span class="menu-station">at the <strong class="js-sortby-station">Soup</strong>
          <ul class="menu-item-dietary-restriction"><li class="cool-food">Cool Food</li><li class="gluten-free">GF</li><li class="vegetarian">V</li><li class="milk">Milk</li></ul>
        </span>
        <ul class="menu-nutrition-overview"><li class="menu-nutrition-cals"><strong>120</strong> cals</li></ul>
      </li>
      <li class="menu-item menu-main menu-has-warning">
        <aside class="menu-warning menu-substitution"><em>Notice:</em> </aside>
        <div class="menu-item-wrapper"><h4 class="menu-item-title">Pasta Bar</h4>
        <span class="menu-station">at the <strong class="js-sortby-station">Saute</strong></span>
        <aside class="menu-nodata">Nutrition varies with options.</aside></div>
        <section class="nutrition-facts"><ul class="nutrition-facts-allergens js-filterby-allergen"></ul></section>
      </li>
    </ol></li>"""
    (meal,) = parse_meals(html)
    assert (meal.slug, meal.name) == ("late-night", "Late Night")
    soup, bar = meal.items
    assert soup.dietary == ("gluten-free", "vegetarian")  # cool-food ignored
    assert soup.allergens == ("milk",)  # non-dietary class in the dietary list -> allergen
    assert soup.notice == "Made with almond milk today." and soup.nodata == ""
    line = d.detail_line(soup, show_allergens=True)
    assert "`V GF` — 120 cal ⚠️ Made with almond milk today." in line and "contains: milk" in line
    # Bare aside.menu-nodata (no menu-warning class) still counts; empty list -> "none listed".
    assert bar.nodata == "Nutrition varies with options." and bar.allergen_info
    assert d.is_build_your_own(bar)  # nodata "varies with options" -> build-your-own
    assert "none listed" in d.detail_line(bar, show_allergens=True)


def test_fragment_parsing():
    meals = parse_meals(fixture("menu_day_fragment.html"))
    assert [m.name for m in meals] == ["Breakfast", "Dinner"]
    assert all(len(m.items) == 2 for m in meals)
    turnover = next(i for m in meals for i in m.items if i.name == "Apple Turnover")
    assert turnover.codes == ["VG", "H"] and set(turnover.allergens) == {"soy", "wheat"}
    pizza = next(i for m in meals for i in m.items if i.name == "Cheeseburger Pizza")
    assert pizza.dietary == ()
    assert {"tree-nuts", "peanuts", "shellfish", "fish", "sesame"} <= set(pizza.allergens)
    assert d.parse_menu_fragment(fixture("menu_day_fragment.html"))[0].items == meals[0].items


# ---------------------------------------------------------------------------
# Time formatting + Period
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text,expected",
    [
        ("7:00 AM - 11:00 AM", "7–11 AM"),
        ("11:00 AM - 5:00 PM", "11 AM–5 PM"),
        ("4:30 PM - 10:00 PM", "4:30–10 PM"),
        ("10:30 PM - 1:00 AM", "10:30 PM–1 AM"),
        ("5:00 PM - 12:00 AM", "5 PM–12 AM"),  # midnight close
        ("11:30 AM - 12:00 PM", "11:30 AM–12 PM"),
    ],
)
def test_fmt_range(text, expected):
    p = Period.parse(text, TODAY)
    assert fmt_range(p.start, p.end) == expected
    assert "–" in expected and ":00" not in expected


def test_fmt_time_and_24h_midnight():
    assert fmt_time(at(2026, 12, 2, 7)) == "7 AM"
    assert fmt_time(at(2026, 12, 2, 17, 30)) == "5:30 PM"
    assert fmt_time(at(2026, 12, 2, 0)) == "12 AM"
    assert fmt_time(at(2026, 12, 2, 12)) == "12 PM"
    p = Period.from_24h("07:00", "24:00", TODAY)
    assert fmt_range(p.start, p.end) == "7 AM–12 AM"
    assert d.fmt_clock(at(2026, 12, 2, 16, 0)) == "4:00 PM"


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
# hall_status / status_line / pick_meal
# ---------------------------------------------------------------------------


def test_hall_status_open_follows_back_to_back_meals(page):
    now = at(2026, 12, 2, 16, 30)
    st = hall_status(page.hours, now)
    assert st.open and st.current.label == "Lunch"
    assert st.closes_at == at(2026, 12, 2, 21)  # Lunch runs straight into Dinner
    assert status_line(st, now) == "Open now · Lunch until 5 PM"


def test_hall_status_between_meals(handmade):
    now = at(2026, 12, 5, 15)
    st = hall_status(handmade, now)
    assert not st.open and st.next.label == "Dinner"
    assert status_line(st, now) == "Closed · Dinner opens 5 PM"


def test_hall_status_after_close_goes_to_next_day(handmade):
    now = at(2026, 12, 5, 22)
    st = hall_status(handmade, now)
    assert st.next.start == at(2026, 12, 6, 10)
    assert status_line(st, now) == "Closed today · Brunch opens 10 AM tomorrow"


def test_hall_status_closed_day_skips_ahead(handmade):
    now = at(2026, 12, 7, 12)  # Monday "Closed", Tuesday no list
    st = hall_status(handmade, now)
    assert not st.open and st.next.start == at(2026, 12, 9, 7)
    assert status_line(st, now) == "Closed today · Breakfast opens 7 AM Wednesday"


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


def test_classify_dining_args():
    assert d.classify_dining_args(None, None, None) == (None, "today", None)
    assert d.classify_dining_args("tomorrow", None, None) == (None, "tomorrow", None)
    assert d.classify_dining_args("vegan", "dinner", None) == ("dinner", "today", "vegan")
    assert d.classify_dining_args("gf", "tomorrow", "lunch") == ("lunch", "tomorrow", "gluten-free")
    assert d.classify_dining_args("lunch", "dinner", None) is None


# ---------------------------------------------------------------------------
# /dining compact highlights
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name,hidden",
    [
        ("Ranch Dressing", True),
        ("Balsamic Vinegar", True),
        ("Olive Oil", True),
        ("Creamy Alfredo Sauce", True),
        ("Lemon Garlic Sauce", True),
        ("Shredded Asiago Cheese", True),
        ("Crushed Red Pepper", True),
        ("Mozzarella Cheese", True),
        ("Dinner Roll", True),
        ("Fresh Basil", True),
        ("Beef Gravy", True),
        # seen live at Warren/West 2026-12-02
        ("Shredded Iceberg Lettuce", True),
        ("Wasabi Spread", True),
        ("Sriracha Mayonnaise", True),
        ("Spicy Oil", True),
        ("Green Leaf Lettuce", True),
        ("Dill Pickle Slices", True),
        ("Sliced Red Onions", True),
        ("Lite Raspberry Vinaigrette", True),
        ("Tomato Basil Soup", False),
        ("Shredded Chicken Tacos", False),
        ("Spring Salad Mix", False),
        ("Pesto Grilled Chicken Sandwich", False),
        ("Fried Rice in Sesame Oil", False),
        ("Chicken with Peanut Sauce", False),
        ("Penne in Vodka Sauce", False),
        ("Mozzarella Sticks", False),
        ("Focaccia Caprese", False),
        ("Basil Pesto Pasta", False),
    ],
)
def test_extras_regex(name, hidden):
    item = MenuItem(name=name, station="X", dietary=(), allergens=(), calories=10)
    assert d.is_extra(item) is hidden


def test_lunch_compact(page):
    lunch = meal_named(page, "Lunch")
    e = build_menu_embed(HALLS["marciano"], TODAY, lunch, updated=NOW)
    text = e.description
    assert e.title == "Marciano Commons — Lunch"
    assert text.startswith("Wednesday, December 2 — 11 AM–5 PM")
    assert len(text.splitlines()) <= 15 and len(e) < 1800
    assert not e.fields
    assert "Tomato Basil Soup" in text
    for hidden in ("Ranch Dressing", "Olive Oil", "Shredded Asiago Cheese", "Balsamic Vinegar", "Crushed Red Pepper"):
        assert hidden not in text
    byo = [line for line in text.splitlines() if line.startswith("**Build-your-own:**")]
    assert byo == ["**Build-your-own:** Grill Works, Sandwich (Deli), Saute, Salad Bar"]
    assert "Create Your Own" not in text
    assert " cal" not in text and "Nutrition varies" not in text
    assert "`VG`" not in text  # no legend / per-item tags in compact
    concept = next(line for line in text.splitlines() if line.startswith("**Concept Kitchen:**"))
    assert concept.endswith("+7 more") and concept.count(",") == d.STATION_CAP - 1
    assert "Always tell the chef about allergies" in e.footer.text


def test_breakfast_and_dinner_dedupe(page):
    breakfast = build_menu_embed(HALLS["marciano"], TODAY, meal_named(page, "Breakfast")).description
    assert breakfast.count("Turkey Sausage Patty") == 1 and breakfast.count("Santa Fe Potatoes") == 1
    assert "**Gluten Free Kitchen:** Pancake" in breakfast  # GF duplicates dropped, unique item kept
    assert "**Build-your-own:** Omelet (Saute), Salad Bar" in breakfast
    dinner = build_menu_embed(HALLS["marciano"], TODAY, meal_named(page, "Dinner")).description
    assert dinner.count("Carrot Cake") == 1
    assert "Beef Gravy" not in dinner
    assert "**Build-your-own:** Grill Works, Sandwich (Deli), Saute, Salad Bar, Vegan" in dinner


def test_compact_trims_longest_station_without_cutting_lines():
    items = [
        MenuItem(name=f"Very Long Dish Name {s}-{i} With Extra Words", station=f"Station {s}",
                 dietary=(), allergens=(), calories=100)
        for s, n in ((1, 8), (2, 3), (3, 8), (4, 8), (5, 8), (6, 8), (7, 2))
        for i in range(n)
    ]
    meal = Meal(slug="lunch", name="Lunch", times="11:00 AM - 5:00 PM", items=items)
    e = build_menu_embed(HALLS["west"], TODAY, meal)
    assert len(e) <= d.COMPACT_BUDGET
    lines = e.description.splitlines()[2:]
    assert [line.split(":**")[0] for line in lines] == [f"**Station {s}" for s in range(1, 8)]  # page order kept
    assert any(line.endswith("more") for line in lines)
    assert all("Very Long Dish Name" in line for line in lines)  # every station keeps >= 1 name
    assert "**Station 7:** Very Long Dish Name 7-0 With Extra Words, Very Long Dish Name 7-1 With Extra Words" in lines


def test_details_view(page):
    lunch = meal_named(page, "Lunch")
    e = build_menu_embed(HALLS["marciano"], TODAY, lunch, details=True)
    assert d.DIETARY_LEGEND in e.description
    concept = next(f for f in e.fields if f.name == "Concept Kitchen")
    assert "Ranch Dressing" not in concept.value  # same item set as compact
    assert "- Meat Lasagna — 465 cal" in concept.value and "contains:" in concept.value
    byo = next(f for f in e.fields if f.name == "Build-your-own")
    assert "cal" not in byo.value  # nutrition varies -> no calories
    soup = next(f for f in e.fields if f.name == "Soup")
    assert "- Tomato Basil Soup\n  ↳ allergen info unavailable" in soup.value
    assert len(e) <= 6000 and all(len(f.value) <= 1024 for f in e.fields)


def test_station_view_shows_extras_without_bulk_calories(page):
    lunch = meal_named(page, "Lunch")
    e = build_menu_embed(HALLS["marciano"], TODAY, lunch, station="Concept Kitchen")
    assert e.title == "Marciano Commons — Lunch · Concept Kitchen"
    text = e.description
    assert d.DIETARY_LEGEND in text
    for extra in ("Ranch Dressing", "Olive Oil", "Shredded Asiago Cheese", "Creamy Alfredo Sauce"):
        assert extra in text
    assert "- Shredded Asiago Cheese `V H`\n" in text + "\n"  # 1780 cal suppressed
    assert "- Ranch Dressing `V`\n" in text
    assert "- Meat Lasagna — 465 cal" in text
    assert text.count("\n- ") == 25  # all items, one per line
    saute = build_menu_embed(HALLS["marciano"], TODAY, meal_named(page, "Breakfast"), station="Saute").description
    assert "Create Your Own Omelet Station `V H`" in saute and "215" not in saute


def test_diet_filter(page):
    lunch = meal_named(page, "Lunch")
    hl = highlights(lunch, "vegan")
    shown = [i for g in hl.groups for i in g.items] + [i for _, i in hl.build_your_own]
    assert shown and all("vegan" in i.dietary for i in shown)
    e = build_menu_embed(HALLS["marciano"], TODAY, lunch, diet="vegan")
    assert e.description.count("vegan") == 1 and "(`VG`)" in e.description
    assert "Tiramisu Cake" in e.description and "Meat Lasagna" not in e.description
    assert "`VG`" not in e.description.split("\n", 2)[2]  # tag noted once, not per line
    breakfast = meal_named(page, "Breakfast")
    assert "Omelet" not in build_menu_embed(HALLS["marciano"], TODAY, breakfast, diet="vegan").description
    none = Meal(slug="x", name="Lunch", times="", items=[MenuItem("Ham", "Deli", (), (), 100)])
    assert "No halal items are listed for Lunch." in build_menu_embed(HALLS["west"], TODAY, none, diet="halal").description


def test_compact_allergens_toggle(page):
    lunch = meal_named(page, "Lunch")
    e = build_menu_embed(HALLS["marciano"], TODAY, lunch, show_allergens=True)
    assert "Lemon Baked Salmon (fish)" in e.description
    assert "Tomato Basil Soup (allergen info unavailable" in e.description
    assert "Ranch Dressing" not in e.description and d.DIETARY_LEGEND not in e.description
    assert len(e) <= 6000


def test_details_embed_respects_discord_limits():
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
    for kwargs in ({"details": True}, {}, {"show_allergens": True}, {"station": "Station 3"}):
        e = build_menu_embed(HALLS["warren"], TODAY, meal, updated=NOW, stale=True, **kwargs)
        assert len(e) <= 6000
        assert len(e.fields) <= 25
        assert len(e.description or "") <= 4096
        assert all(len(f.value) <= 1024 and len(f.name) <= 256 for f in e.fields)
        assert e.footer.text.endswith("(stale)")


def test_pack_lines():
    assert d.pack_lines(["a", "b"]) == "a\nb"
    packed = d.pack_lines(["x" * 300] * 10)
    assert len(packed) <= 1024 and packed.endswith("+7 more")


# ---------------------------------------------------------------------------
# /dininghours
# ---------------------------------------------------------------------------


def test_hours_grouped_marciano_week(page):
    groups = d.hours_groups(page.hours)
    assert len(groups) == 3
    e = build_hours_embed(HALLS["marciano"], page.hours, NOW, updated=at(2026, 12, 2, 16, 14), stale=False)
    assert e.title == "Marciano Commons — Hours"
    assert e.description == "Open now · Lunch until 5 PM"
    names = [f.name for f in e.fields]
    assert names == ["Wed 12/2 (today), Thu 12/3, Fri 12/4, Mon 12/7, Tue 12/8", "Sat 12/5", "Sun 12/6"]
    assert e.fields[0].value == "Breakfast 7–11 AM · Lunch 11 AM–5 PM · Dinner 5–9 PM"
    assert e.fields[1].value.startswith("Breakfast 9–11 AM")
    assert e.fields[2].value == "Brunch 10 AM–4 PM · Dinner 4–9 PM"
    assert len(embed_lines(e)) <= 10
    assert e.footer.text == "Data from bu.edu · updated 4:14 PM"
    stale = build_hours_embed(HALLS["marciano"], page.hours, NOW, updated=at(2026, 12, 2, 16, 14), stale=True)
    assert stale.footer.text == "Data from bu.edu · updated 4:14 PM (stale)"


def test_hours_closed_days_own_group(handmade):
    now = at(2026, 12, 5, 22)
    e = build_hours_embed(HALLS["west"], handmade, now, updated=None, stale=False)
    fields = {f.name: f.value for f in e.fields}
    assert fields["Mon 12/7, Tue 12/8"] == "Closed"
    assert list(fields)[0] == "Sat 12/5 (today)"  # groups ordered by earliest date
    assert e.description == "Closed today · Brunch opens 10 AM tomorrow"


# ---------------------------------------------------------------------------
# /diningopen
# ---------------------------------------------------------------------------


def test_parse_open_now(places):
    by = {p.name: p for p in places}
    assert len(places) == 27
    assert "After Hours at West Campus" in by  # nested <span> suffix joined
    assert by["Tawa at the GSU"].area == "Other"  # missing campus
    assert by["Domino’s Pizza"].area == "Other"  # "Online Ordering"
    fenway = by["Fenway Campus Center Dining Room"]
    assert fenway.area == "Fenway" and [s.label for s in fenway.schedules] == ["Breakfast", "Lunch", "Dinner"]
    assert not by["Raising Cane’s Chicken Fingers"].has_hours
    assert d.hall_key_for(by["The Fresh Food Co. at Marciano Commons"]) == "marciano"
    assert d.hall_key_for(fenway) is None and d.hall_for_place(fenway).key == "fenway"


def test_short_names(places):
    shorts = d.short_names([p.name for p in places])
    assert shorts["Starbucks at The GSU"] == "Starbucks (GSU)"
    assert shorts["Starbucks at 700 Commonwealth"] == "Starbucks (700 Comm)"
    assert shorts["Starbucks at Questrom"] == "Starbucks (Questrom)"
    assert shorts["Basho Sushi at the GSU"] == "Basho Sushi"
    assert shorts["The Halal Shack at the GSU"] == "The Halal Shack"
    assert shorts["The Fresh Food Co. at Warren Towers"] == "Warren Towers"
    assert shorts["After Hours at West Campus"] == "After Hours at West Campus"  # suffix needed
    assert d.short_names(["Foo at the GSU", "Foo"]) == {"Foo at the GSU": "Foo (GSU)", "Foo": "Foo"}


def _group(report, prefix):
    return next(g for g in report.groups if fmt_time(g.closes_at) == prefix)


def test_open_now_today(places, page):
    r = build_open_now(places, {"marciano": page.hours}, NOW)
    assert [line.hall.short for line in r.halls] == ["Marciano", "Warren", "West", "Fenway"]
    closes = [g.closes_at for g in r.groups]
    assert closes == sorted(closes)
    assert _group(r, "2 AM").names == ["Domino’s Pizza"]  # 10:30 AM–2 AM
    assert _group(r, "12 AM").names == ["Buick Street Market"]  # 24:00 close
    assert _group(r, "7 PM").names == sorted(_group(r, "7 PM").names, key=str.casefold)
    assert r.no_hours == ["Raising Cane’s Chicken Fingers"]
    e = build_open_now_embed(r, NOW, area=None, updated=NOW, stale=False)
    lines = embed_lines(e)
    assert len(lines) <= 16
    assert e.title == "Open right now" and e.description == "Wed 4:17 PM"
    assert e.fields[0].name == "Dining halls"
    assert e.fields[0].value.splitlines()[0] == "Marciano · Lunch until 5 PM"  # Dinner follows: no ⚠️
    assert "Fenway · Lunch until 4:30 PM" in e.fields[0].value
    other = e.fields[1].value.splitlines()
    assert other[-1] == "No hours listed: Raising Cane’s Chicken Fingers"
    assert "**Until 2 AM:** Domino’s Pizza" in other
    assert "**Until 12 AM:** Buick Street Market" in other
    assert "**Until 5 PM ⚠️:** Urban Table" in other  # closes within the hour
    assert "The Fresh Food Co." not in "\n".join(lines)
    assert e.footer.text.startswith(d.GENERIC_HOURS_NOTE)
    assert "updated 4:17 PM" in e.footer.text
    assert "Warren, West: typical hours" in e.footer.text  # no hall pages given for those


def test_open_now_hall_override_wins(places, handmade):
    now = at(2026, 12, 7, 12)  # handmade Monday is "Closed"; Open Now's generic hours say Lunch
    r = build_open_now(places, {"marciano": handmade}, now)
    marciano = r.halls[0]
    assert marciano.hall.key == "marciano" and not marciano.status.open and not marciano.generic
    warren = next(line for line in r.halls if line.hall.key == "warren")
    assert warren.status.open and warren.generic  # no hall page -> typical hours


def test_open_now_closing_soon_and_overnight(places, page):
    r = build_open_now(places, {"marciano": page.hours}, at(2026, 12, 2, 20, 30))
    assert r.halls[0].closing_soon  # Dinner ends 9 PM and nothing follows
    r = build_open_now(places, {}, at(2026, 12, 2, 0, 30))
    assert _group(r, "1 AM").names == ["After Hours at West Campus"] and _group(r, "1 AM").closing_soon
    assert _group(r, "2 AM").names == ["Domino’s Pizza"]


def test_open_now_nothing_else_open(places):
    now = at(2026, 12, 2, 3, 0)
    r = build_open_now(places, {}, now)
    assert not r.groups
    e = build_open_now_embed(r, now, area=None, updated=None, stale=False)
    other = e.fields[-1].value.splitlines()
    assert other[0] == "Nothing else is open. Opening next:"
    assert other[1].endswith("Opens 7 AM")


def test_open_now_area_filter(places, page):
    r = build_open_now(places, {"marciano": page.hours}, NOW, area="West")
    assert [line.hall.short for line in r.halls] == ["West"]
    assert r.no_hours == ["Raising Cane’s Chicken Fingers"]
    names = {n for g in r.groups for n in g.names}
    assert "Buick Street Market" in names and "Saxbys" not in names


def test_open_now_group_trim():
    many = [d.Place(name=f"Place Number {i:03d} With A Long Name", area="Central", href="", schedules=[d.Schedule("", "11:00", "20:00")]) for i in range(60)]
    r = build_open_now(many, {}, NOW)
    e = build_open_now_embed(r, NOW, area=None, updated=None, stale=False)
    value = e.fields[-1].value
    assert len(value) <= 1024 and value.endswith("more")
    assert "Place Number 000 With A Long Name" in value


# ---------------------------------------------------------------------------
# Cog plumbing (no network)
# ---------------------------------------------------------------------------


def make_cog():
    bot = MagicMock()
    bot.report_exception = AsyncMock()
    bot.wait_until_ready = AsyncMock()
    return d.Dining(bot)


def fake_get(urls, *, fail=()):
    async def get(url):
        urls.append(url)
        if any(f in url for f in fail):
            raise d.DiningFetchError("timed out")
        if "open-now" in url:
            return fixture("open_now.html")
        if "menu_day" in url:
            return fixture("menu_day_fragment.html")
        return fixture("marciano_page.html")

    return get


def test_slash_hall_is_required_prefix_optional():
    cog = make_cog()
    for cmd in (cog.dining, cog.dininghours):
        assert cmd.app_command._params["hall"].required is True
    params = cog.dining.app_command._params
    assert params["meal"].required is False and params["diet"].required is False
    assert [c.value for c in params["diet"].choices] == ["vegan", "vegetarian", "gluten-free", "halal"]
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


def test_cache_single_flight_swr_and_stale():
    cog = make_cog()
    calls = 0

    async def loader():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        return calls

    async def failing():
        raise d.DiningFetchError("down")

    async def run():
        a, b = await asyncio.gather(cog._cached(("k",), 60, loader), cog._cached(("k",), 60, loader))
        assert (a.value, b.value, calls) == (1, 1, 1)

        # Expired but within MAX_STALE: returned immediately, refreshed in the background.
        cog._cache[("k",)].stored_mono -= 120
        swr = await cog._cached(("k",), 60, loader)
        assert swr.value == 1 and not swr.stale and ("k",) in cog._background
        await asyncio.gather(*cog._background.values())
        assert cog._cache[("k",)].value == 2

        # Refresh fails: keep serving the old copy, flagged stale.
        cog._cache[("k",)].stored_mono -= 120
        await cog._cached(("k",), 60, failing)
        await asyncio.gather(*cog._background.values())
        again = await cog._cached(("k",), 60, loader)
        assert again.value == 2 and again.stale

        # Older than MAX_STALE: blocks on a refresh; fails -> old copy, stale.
        cog._cache[("k",)].stored_mono -= d.MAX_STALE_SECONDS
        blocked = await cog._cached(("k",), 60, failing)
        assert blocked.value == 2 and blocked.stale
        with pytest.raises(d.DiningFetchError):
            await cog._cached(("other",), 60, failing)
        cog.bot.report_exception.assert_not_awaited()  # network errors don't alert

    asyncio.run(run())


def test_hall_page_lazy_menus_and_fragment():
    cog = make_cog()
    urls: list[str] = []
    cog._get_text = fake_get(urls)

    async def run():
        hall = HALLS["marciano"]
        page = await cog.hall_page(hall)
        assert page.value.menus == {} and TODAY in page.value.inline_html
        today = await cog.day_meals(hall, page, TODAY)
        assert [m.name for m in today.value] == ["Breakfast", "Lunch", "Dinner"]
        assert len(urls) == 1  # inline menu: no extra fetch
        tomorrow = await cog.day_meals(hall, page, TODAY + timedelta(days=1))
        assert [m.name for m in tomorrow.value] == ["Breakfast", "Dinner"]
        assert urls[-1] == "https://www.bu.edu/dining/location/marciano/?menu_day=2026-12-03"
        await cog.day_meals(hall, page, TODAY + timedelta(days=1))
        assert len(urls) == 2  # cached
        assert await cog.day_meals(hall, page, TODAY + timedelta(days=30)) is None

        async def empty_get(url):
            return "<html><body></body></html>"

        cog._get_text = empty_get
        with pytest.raises(d.DiningLayoutError):
            await cog.day_meals(hall, page, TODAY + timedelta(days=2))

    asyncio.run(run())


def test_open_now_data_hall_failure_falls_back():
    cog = make_cog()
    urls: list[str] = []
    cog._get_text = fake_get(urls, fail=("warren", "west"))

    async def run():
        data = await cog.open_now_data()
        assert set(data.hall_hours) == {"marciano"} and not data.places_failed
        assert len(urls) == 4  # all four sources requested concurrently
        r = build_open_now(data.places, data.hall_hours, NOW)
        assert r.fallback_halls == ["Warren", "West"]
        cog.bot.report_exception.assert_not_awaited()

        cog2 = make_cog()
        cog2._get_text = fake_get([], fail=("open-now",))
        data2 = await cog2.open_now_data()
        assert data2.places_failed and set(data2.hall_hours) == {"marciano", "warren", "west"}
        e = build_open_now_embed(build_open_now(data2.places, data2.hall_hours, NOW), NOW, area=None,
                                 updated=None, stale=False, others_missing=True)
        assert "Couldn't load the other locations" in e.fields[-1].value

        cog3 = make_cog()
        cog3._get_text = fake_get([], fail=("bu.edu",))
        with pytest.raises(d.DiningFetchError):
            await cog3.open_now_data()

    asyncio.run(run())


def test_warm_cache_populates_and_survives_failures(monkeypatch):
    monkeypatch.setattr(d, "WARM_JITTER_SECONDS", 0)
    cog = make_cog()
    cog._get_text = fake_get([], fail=("west",))

    async def run():
        await cog.warm_cache()  # one iteration
        assert {("open-now",), ("hall", "marciano"), ("hall", "warren")} <= set(cog._cache)
        assert ("hall", "west") not in cog._cache
        today = datetime.now(EASTERN).date()
        if today in cog._cache[("hall", "marciano")].value.inline_html:  # fixture date == today
            assert ("menu", "marciano", today.isoformat()) in cog._cache  # today's menu pre-parsed
        cog.bot.report_exception.assert_not_awaited()

    asyncio.run(run())


def test_menu_view_builds_and_renders(page):
    cog = make_cog()
    fetched = d.Fetched(page, NOW)

    async def run():
        meals = await cog.day_meals(HALLS["marciano"], fetched, TODAY)
        view = d.DiningView(cog, invoker_id=1, hall=HALLS["marciano"], page=fetched, day=TODAY, meals=meals, meal_idx=1)
        meal_select, station_select = [c for c in view.children if isinstance(c, d.discord.ui.Select)]
        assert [o.label for o in meal_select.options] == ["Breakfast", "Lunch", "Dinner"]
        assert meal_select.options[1].default and meal_select.options[1].description == "11 AM–5 PM"
        assert station_select.options[0].value == d.ALL_STATIONS and station_select.options[0].default
        assert "Concept Kitchen" in [o.label for o in station_select.options]
        buttons = {c.label: c for c in view.children if isinstance(c, d.discord.ui.Button)}
        assert set(buttons) == {"◀ Prev day", "Next day ▶", "Details", "Show allergens", "bu.edu menu"}
        assert buttons["◀ Prev day"].disabled and not buttons["Next day ▶"].disabled
        assert view.render().title == "Marciano Commons — Lunch" and not view.render().fields

        view.station = "Concept Kitchen"
        assert "Ranch Dressing" in view.render().description
        view.station, view.details = None, True
        view._build()
        assert view.render().fields
        assert {c.label: c for c in view.children if isinstance(c, d.discord.ui.Button)}["Show allergens"].disabled
        await view.on_timeout()
        assert all(c.disabled for c in view.children if not (isinstance(c, d.discord.ui.Button) and c.url))
        view.stop()

    asyncio.run(run())


def test_open_now_view_area_select_rerenders_without_fetch(places, page):
    cog = make_cog()
    cog._get_text = AsyncMock(side_effect=AssertionError("must not fetch"))
    data = d.OpenNowData(places=places, hall_hours={"marciano": page.hours}, places_failed=False, updated=NOW, stale=False)

    async def run():
        view = d.OpenNowView(cog, invoker_id=1, data=data, area=None)
        assert [o.label for o in view.area_select.options] == ["Area: All", "Area: Central", "Area: East", "Area: West", "Area: Fenway"]
        everything = view.render(NOW)
        interaction = MagicMock()
        interaction.response.defer = AsyncMock()
        interaction.edit_original_response = AsyncMock()
        interaction.data = {"values": ["East"]}
        await view._on_area(interaction)
        east = interaction.edit_original_response.await_args.kwargs["embed"]
        assert east.title == "Open right now · East" and len(east.fields[-1].value) < len(everything.fields[-1].value)
        assert [o.default for o in view.area_select.options] == [False, False, True, False, False]
        view.stop()

    asyncio.run(run())
