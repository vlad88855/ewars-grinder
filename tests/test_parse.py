"""Перевірка розбору на реальних екранах із bot_live.jsonl."""
import json
from pathlib import Path

from grinder import parse
from grinder.tasks.caravan import on_caravan_returned, plan_guard
from grinder.tasks.upgrades import find_upgrade_button
from grinder.state import DEFAULT_STATE
from grinder.view import Btn, View
from grinder.util import norm
import copy

S = json.loads((Path(__file__).parent / "samples.json").read_text(encoding="utf-8"))


def view(key, vid=1):
    s = S[key]
    return View(vid, s["text"], buttons=[Btn(t, d.encode() if d else None) for t, d in s["buttons"]])


def test_ticker():
    r = parse.resources(S["ticker"]["text"])
    assert r == {"diamonds": 43, "gold": 91187, "food": 8729, "materials": 2130,
                 "storage": 102046, "storage_cap": 148000}


def test_csary_main():
    assert parse.caravan_slots(S["csary_main"]["text"]) == (1, 9)
    assert view("csary_main").find(data="window_csary_send")


def test_large_screen():
    t = S["large"]["text"]
    assert parse.multiplier(t) == 1.46
    assert parse.cargo(t) == 9100
    assert parse.soldiers(t) == (0, 300)
    assert view("large").find(data_re=r"_launch_\d+$")


def test_large_guarded():
    t = S["large_guarded"]["text"]
    assert parse.cargo(t) == 45000
    assert parse.soldiers(t) == (284, 300)
    assert parse.guard_on_screen(t) == {"Шведський драгун": 160, "Кірасир": 124}


def test_unit_buttons():
    units = parse.unit_buttons(view("units"))
    assert units[norm("Кірасир")][1] == 124
    assert units[norm("Шведський драгун")][1] == 160
    assert norm("Відправити максимум") not in units


def test_returned_and_losses():
    info = parse.caravan_returned(S["returned"]["text"])
    assert info["invested"] == 45000 and info["returned"] == 77850 and info["bonus"] == 2869
    assert info["guards"] == {"Хакапеліт": 99, "Шведський драгун": 107, "Кірасир": 81}
    st = copy.deepcopy(DEFAULT_STATE)
    # два каравани по 45 000 у дорозі; повернувся той, що з ×1.73 (77850)
    st["caravans_out"].append({"gold": 45000, "multiplier": 1.71, "guard": {"Кірасир": 150}})
    st["caravans_out"].append({"gold": 45000, "multiplier": 1.73, "guard": {"Кірасир": 90, "Шведський драгун": 107,
                                                                            "Хакапеліт": 100}})
    losses = on_caravan_returned(st, info)
    assert losses == {"Кірасир": 9, "Хакапеліт": 1}
    assert len(st["caravans_out"]) == 1 and st["caravans_out"][0]["multiplier"] == 1.71
    assert st["stats"]["profit"] == 77850 - 45000 + 2869


def test_sent():
    assert parse.caravan_sent(S["sent"]["text"]) == 45000
    assert parse.travel_minutes(S["large_guarded"]["text"]) == 60


def test_active_upgrades():
    assert parse.active_upgrades(S["economy"]["text"]) == {norm("Чумацький двір")}
    assert parse.active_upgrades(S["production"]["text"]) == {
        norm(x) for x in ("Ферма", "Склад", "Мануфактура", "Шахта")}


def test_upgrade_window():
    v = view("defense")
    assert find_upgrade_button(v).ds == "window_defense_upgrade"
    assert parse.upgrade_cost(v.text) == {"gold": 15000, "food": 15000, "materials": 15000}


def test_plan_guard():
    g = {"total": 300, "priority": [{"unit": "Кірасир", "count": 150},
                                    {"unit": "Шведський драгун", "count": 150}],
         "fill_with": ["Кірасир", "Хакапеліт", "Шведський драгун"]}
    avail = {norm("Кірасир"): 124, norm("Шведський драгун"): 160, norm("Хакапеліт"): 1}
    plan = plan_guard(avail, g, 300)
    assert plan == {norm("Кірасир"): 124, norm("Шведський драгун"): 160, norm("Хакапеліт"): 1}
    # ліміт маршруту менший
    assert sum(plan_guard(avail, g, 200).values()) == 200


def test_manual_caravan_not_matched():
    """Караван, відправлений вручну, не має «з'їдати» запис гріндера і рахувати хибні втрати."""
    info = parse.caravan_returned(S["returned"]["text"])          # повернув 77850 (×1.73)
    st = copy.deepcopy(DEFAULT_STATE)
    st["caravans_out"].append({"gold": 45000, "multiplier": 1.64, "guard": {"Хакапеліт": 81}})
    assert on_caravan_returned(st, info) is None
    assert len(st["caravans_out"]) == 1


def test_neighbour_multiplier_not_matched():
    """23:55 у лозі: повернувся ×1.73 (77850), а в стані був лише ×1.72 (77400) — це не він."""
    info = parse.caravan_returned(S["returned"]["text"])
    st = copy.deepcopy(DEFAULT_STATE)
    st["caravans_out"].append({"gold": 45000, "multiplier": 1.72, "guard": {"Хакапеліт": 31}})
    assert on_caravan_returned(st, info) is None and len(st["caravans_out"]) == 1


def test_upgrade_cost_emoji_format():
    """Лог 17:21: Дім Алхіміка і Шинок пишуть вартість як «💰 9900 🍗 6600 🪵 5000»."""
    assert parse.upgrade_cost(S["alchemy_upgrade"]["text"]) == {"gold": 9900, "food": 6600, "materials": 5000}
    assert parse.upgrade_cost(S["tavern_upgrade"]["text"]) == {"gold": 7000, "food": 4500, "materials": 3500}
    assert parse.not_enough(S["alchemy_upgrade"]["text"])
    assert parse.window_upgrade_eta(S["tavern_upgrade"]["text"]) is None      # «⌛️ 2d» — тривалість, не таймер
    # старі формати не зламались
    assert parse.upgrade_cost(S["yard"]["text"]) == {"gold": 2900, "food": 1800, "materials": 1900}


def test_hire_queue():
    assert parse.hire_queue(S["stables_not_enough"]["text"]) == (47, 180)
    assert parse.hire_options(view("stables_not_enough")) == ({}, None)


def test_main_menu_food_overview():
    t = S["main_menu"]["text"]
    assert parse.food_overview(t) == {"production": 510, "consumption": 462, "projected": 601}
    r = parse.resources(t)
    assert r["food"] == 1396 and r["storage"] == 3619 and r["storage_cap"] == 148000
    assert parse.food_overview(S["ticker"]["text"]) is None


def test_drydock_window():
    """Сухий док (Флот), відкрився кампанією: кнопка «⬆️ Покращити будівлю», ціна під «⬆️ Рівень 2»."""
    from grinder import nav
    assert nav.locate("Сухий док") == ("⚓ Флот", "⚒️ Сухий док")
    s = S["drydock_main"]
    w = View(1, s["text"], buttons=[Btn(t, d.encode() if d else None) for t, d in s["buttons"]])
    assert find_upgrade_button(w).text == "⬆️ Покращити будівлю"
    assert parse.upgrade_cost(w.text) == {"gold": 120, "food": 70, "materials": 80}
    busy = S["drydock_upgrading"]["text"]
    assert parse.upgrade_cost(busy) is None and "Покращення завершиться" in busy
    assert parse.window_upgrade_eta(busy) is None      # таймера ⌛ немає — як у Верфі
    assert parse.costs(S["ship_card_galleon"]["text"].split("📦")[0]) == {"gold": 30000, "materials": 120000}


# --- схеми охорони каравану (кіннота / піхота) ----------------------------------------

CAV = {"name": "кіннота", "first": {"Кірасир": 150}, "then": ["Кірасир", "Шведський драгун"]}
INF = {"name": "піхота", "first": {"Гренадер раннього строю": 150},
       "then": ["Гренадер раннього строю", "Фузилер", "Шведський гренадер", "Шведська гвардія"]}


def caravans(*sets):
    return {"guard_size": 300, "guard_min": 250, "guard": list(sets)}


def test_guard_sets_default_is_one_cavalry_set():
    from grinder.config import DEFAULTS
    from grinder.tasks.caravan import check_guard_sets, guard_sets
    sets = guard_sets(DEFAULTS["caravans"])
    assert len(sets) == 1 and sets[0]["total"] == 300 and sets[0]["min_total"] == 250
    assert sets[0]["priority"][0] == {"unit": "Хакапеліт", "count": 100}
    assert check_guard_sets(DEFAULTS["caravans"]) == []


def test_guard_sets_reject_mixing_and_artillery():
    import pytest
    from grinder.tasks.caravan import GuardConfigError, check_guard_sets
    with pytest.raises(GuardConfigError, match="змішано"):
        check_guard_sets(caravans({"name": "мікс", "then": ["Кірасир", "Фузилер"]}))
    with pytest.raises(GuardConfigError, match="гармати"):
        check_guard_sets(caravans({"name": "г", "then": ["Фузилер", "Шведська легка артилерія"]}))
    warn = check_guard_sets(caravans(CAV, {"name": "x", "then": ["Невідомий воїн"]}))
    assert len(warn) == 1 and "Невідомий воїн" in warn[0]


def test_choose_guard_cavalry_first_then_infantry():
    from grinder.tasks.caravan import choose_guard
    g = caravans(CAV, INF)
    n = norm
    rich = {n("Кірасир"): 200, n("Шведський драгун"): 200, n("Гренадер раннього строю"): 300}
    s, plan, _ = choose_guard(rich, g, 300)
    assert s["name"] == "кіннота" and set(plan) == {n("Кірасир"), n("Шведський драгун")}
    poor = {n("Кірасир"): 40, n("Шведський драгун"): 100, n("Гренадер раннього строю"): 120,
            n("Фузилер"): 30, n("Шведський гренадер"): 200, n("Шведська гвардія"): 10}
    s, plan, totals = choose_guard(poor, g, 300)
    assert s["name"] == "піхота" and totals["кіннота"] == 140
    assert plan == {n("Гренадер раннього строю"): 120, n("Фузилер"): 30, n("Шведський гренадер"): 150}
    s, plan, totals = choose_guard({n("Кірасир"): 40}, g, 300)
    assert s is None and plan == {} and totals == {"кіннота": 40, "піхота": 0}


def test_unit_classes_cover_hirable_units():
    from grinder.tasks.hiring import UNIT_BUILDING
    from grinder.units import unit_kind
    assert all(unit_kind(u) for u in UNIT_BUILDING)
    assert unit_kind("Кірасир") == "cavalry" and unit_kind("Фузилер") == "infantry"
    assert unit_kind("Шведська важка артилерія") == "artillery"


def test_slot_release_time():
    from datetime import datetime
    from grinder.parse import slot_release
    assert slot_release(S["drydock_building"]["text"]) == datetime(2026, 12, 3, 4, 28)
    assert slot_release(S["yard_building"]["text"]) == datetime(2026, 11, 28, 23, 40)
    assert slot_release("⚒️ Сухий док\n🔨 Будується: 0/4") is None
