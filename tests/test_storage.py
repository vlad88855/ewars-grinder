"""Місце на складі під золото (продаж на ринку) і звірка караванів із Чумацьким двором.

Випадок 2026-11-30: у стані висіли 3 «фантомні» каравани (повернулися вночі, але записи лишились),
тож по необхідності гріндер вважав ліміт вичерпаним, не відправляв караванів з 02:07 і ще й не тримав
запас золота — найм з'їв усе до нуля, а склад 175k/180k забили Ферма й Мануфактура."""
import asyncio
import copy
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

from grinder import parse
from grinder.config import DEFAULTS
from grinder.state import DEFAULT_STATE
from grinder.tasks.market import Market
from grinder.tasks.storage import StorageTask, pending_returns
from grinder.view import Btn, View

from test_caravan_flow import make

S = json.loads((Path(__file__).parent / "samples.json").read_text(encoding="utf-8"))


def ago(minutes):
    return (datetime.now() - timedelta(minutes=minutes)).isoformat(timespec="seconds")


# --- розбір реальних екранів -----------------------------------------------------------

def test_parse_sell_screens():
    assert parse.market_amount(S["market_sell_qty"]["text"]) == 10000
    assert parse.market_sell_gold(S["market_sell_qty"]["text"]) == 542
    assert parse.market_sell_gold(S["market_sell_materials_qty"]["text"]) == 449
    assert parse.market_sell_gold(S["market_sell_empty"]["text"]) == 0
    assert parse.caravan_slots(S["csary_idle"]["text"]) == (0, 10)
    assert "Обмін завершено" in S["market_sell_done"]["text"]
    data = [d for _, d in S["market_sell_qty"]["buttons"]]
    assert "window_market_sf_10000_ok" in data and "window_market_sf_20000" in data


# --- фейковий ринок з продажем ----------------------------------------------------------

class SellMarket:
    RATES = {"sf": 18.45, "sp": 22.27}
    INC = [(10, "+10"), (50, "+50"), (100, "+100"), (500, "+500"), (1000, "+1k"), (5000, "+5k"),
           (10000, "+10k"), (50000, "+50k")]
    RES = {"sf": "food", "sp": "materials"}

    def __init__(self, res):
        self.res, self.screen, self.amount, self.done, self.clicks = res, "main", 0, "", []

    def bal(self):
        r = self.res
        return f"💼 Баланс: 💰 {r['gold']} 🍗 {r['food']} 🪵 {r['materials']}"

    def view(self):
        if self.screen == "main":
            return View(200, f"{self.done}🏪 Ринок\n📊 Курси (за 1 💰):\n🍗 Їжа: 15.7\n🪵 Матеріали: 18.9\n{self.bal()}",
                        buttons=[Btn("🍗 Продати їжу", b"window_market_sf"),
                                 Btn("🪵 Продати матеріали", b"window_market_sp")])
        c = self.screen
        gold = math.floor(self.amount / self.RATES[c])
        btns = [Btn(t, f"window_market_{c}_{self.amount + n}".encode()) for n, t in self.INC
                if self.amount + n <= self.res[self.RES[c]]]
        if self.amount:
            btns.append(Btn("✅ Підтвердити обмін", f"window_market_{c}_{self.amount}_ok".encode()))
        btns.append(Btn("⬅️ Назад", b"window_market_main"))
        return View(200, f"🍗 Продати\n📊 Кількість: {self.amount}\n🍗→💰: {gold}\n{self.bal()}", buttons=btns)

    def press(self, d):
        self.clicks.append(d)
        if d == "window_market_main":
            self.screen = "main"
        elif d in ("window_market_sf", "window_market_sp"):
            self.screen, self.amount = d.rsplit("_", 1)[1], 0
        elif d.endswith("_ok"):
            c, n = self.screen, int(d.split("_")[3])
            gold = math.floor(n / self.RATES[c])
            self.res["gold"] += gold
            self.res[self.RES[c]] -= n
            self.res["storage"] += gold - n
            self.screen, self.done = "main", "✅ Обмін завершено!\n"
        else:
            self.amount = int(d.rsplit("_", 1)[1])


class Sess:
    dry_run = False

    def __init__(self, market):
        self.m = market

    async def open_window(self, name):
        assert name == "Ринок"
        return self.m.view()

    async def close_window(self, force=False):
        self.m.screen = "main"

    async def click(self, view, btn, commit=False):
        assert btn is not None, "кнопку не знайдено"
        self.m.press(btn.ds)
        return self.m.view(), None


def setup(gold=356, food=104859, materials=72836, cap=180000, caravans=(), ranges="default"):
    cfg = copy.deepcopy(DEFAULTS)
    cfg["food_reserve"].update(enabled=True, min=10000, hours=3, max_share=0.5)
    if ranges != "default":                     # {} — без меж
        cfg["storage"].update(food=ranges.get("food"), materials=ranges.get("materials"))
    state = copy.deepcopy(DEFAULT_STATE)
    res = {"gold": gold, "food": food, "materials": materials, "storage": gold + food + materials,
           "storage_cap": cap}
    state["resources"].update(res)
    state["caravans_out"] = list(caravans)
    fake = SellMarket(res)
    s = Sess(fake)
    market = Market(s, cfg, state)
    return cfg, state, fake, StorageTask(s, cfg, state, market), market


def test_market_sell_exact_amount():
    cfg, state, fake, task, market = setup()
    gold = asyncio.run(market.sell("food", 23456))
    assert fake.res["food"] == 104859 - 23450                # кратно 10
    assert gold == math.floor(23450 / 18.45) and fake.res["gold"] == 356 + gold
    assert state["resources"]["food"] == fake.res["food"]    # баланс з екрана ринку
    assert any(c.endswith("_ok") for c in fake.clicks)


# --- діапазони: їжа 10–20k, матеріали 5–10k ------------------------------------------------

def test_over_range_sells_down_to_lower_bound():
    cfg, state, fake, task, market = setup(gold=50000, food=94859, materials=72836, cap=500000)
    asyncio.run(task.run_once())
    assert 10000 <= fake.res["food"] < 10010                  # до нижньої межі (кратно 10)
    assert 5000 <= fake.res["materials"] < 5010
    assert fake.res["gold"] == 50000 + math.floor(84850 / 18.45) + math.floor(67830 / 22.27)


def test_within_range_nothing_to_sell():
    cfg, state, fake, task, market = setup(gold=50000, food=19000, materials=9000, cap=500000)
    asyncio.run(task.run_once())
    assert fake.clicks == []


def test_hysteresis_between_bounds():
    """Між межами не продаємо: 15k їжі після продажу до 10k і приросту — ще в діапазоні."""
    cfg, state, fake, task, market = setup(gold=50000, food=15000, materials=7000, cap=500000)
    asyncio.run(task.run_once())
    assert fake.clicks == []


def test_food_reserve_raises_lower_bound():
    cfg, state, fake, task, market = setup(gold=50000, food=60000, materials=7000, cap=500000)
    state["food_rates"] = {"production": 500, "consumption": 600, "projected": 600, "at": ago(5)}
    cfg["food_reserve"]["hours"] = 5                           # дефіцит 100/хв × 5 год = 30 000
    asyncio.run(task.run_once())
    assert 30000 <= fake.res["food"] < 30010


# --- місце під каравани й аварійний продаж (без діапазонів) ------------------------------

def test_storage_sells_food_first_to_keep_room():
    cfg, state, fake, task, market = setup(gold=50000, food=90000, materials=35000, ranges={})  # 175k/180k
    asyncio.run(task.run_once())
    free = fake.res["storage_cap"] - fake.res["storage"]
    assert free >= cfg["storage"]["keep_free"]
    assert fake.res["materials"] == 35000                     # вистачило продати їжу
    assert fake.res["gold"] > 50000


def test_storage_keeps_room_for_caravan_return_and_food_reserve():
    rec = {"sent_at": ago(20), "gold": 45000, "multiplier": 1.72, "expected": 77400}
    cfg, state, fake, task, market = setup(gold=0, food=40000, materials=90000, caravans=[rec],
                                           ranges={"materials": [20000, 200000]})
    asyncio.run(task.run_once())
    assert fake.res["food"] >= 10000                          # запас їжі (food_reserve.min) не чіпаємо
    assert fake.res["materials"] >= 20000                     # нижня межа
    assert any("window_market_sp" in c for c in fake.clicks)  # дійшло й до матеріалів


def test_storage_nothing_to_do_when_room_is_enough():
    cfg, state, fake, task, market = setup(gold=20000, food=20000, materials=20000, ranges={})
    asyncio.run(task.run_once())
    assert fake.clicks == []


def test_idle_yard_and_no_gold_sells_surplus_for_a_caravan():
    """Ситуація 30.11 09:10: 898 💰, 🍗 94 859, 🪵 72 836, жоден караван не в дорозі. Без діапазонів усе
    зайве (понад 10k/20k) дасть лише ~6.7k (< 9 100) — продаємо тільки під місце; з 3 000 💰 — вистачає."""
    lows = {"food": [10000, 10 ** 9], "materials": [20000, 10 ** 9]}
    cfg, state, fake, task, market = setup(gold=898, food=94859, materials=72836, ranges=lows)
    asyncio.run(task.run_once())
    assert fake.res["materials"] == 72836 and fake.res["food"] > 80000    # лише під місце
    cfg, state, fake, task, market = setup(gold=3000, food=94859, materials=72836, ranges=lows)
    asyncio.run(task.run_once())
    assert fake.res["gold"] >= cfg["caravans"]["min_gold_idle"]        # вистачить на малий караван
    assert fake.res["food"] >= 10000 and fake.res["materials"] >= 20000


def test_no_emergency_sale_while_caravan_is_out():
    rec = {"sent_at": ago(20), "gold": 9100, "multiplier": 1.7, "expected": 15470}
    cfg, state, fake, task, market = setup(gold=100, food=19000, materials=9000, caravans=[rec])
    asyncio.run(task.run_once())
    assert fake.clicks == []                                    # золото вже везуть, у межах, місця досить


def test_pending_returns_ignores_phantoms():
    state = {"caravans_out": [{"sent_at": ago(30), "expected": 77400},
                              {"sent_at": ago(500), "expected": 76950}]}
    assert pending_returns(state) == 77400


# --- каравани: фантоми, запас золота, малий караван ---------------------------------------

def test_phantom_caravans_dropped_by_yard():
    task, fake, state = make([1.72], used=0)
    state["caravans_out"] = [{"sent_at": ago(m), "gold": 45000, "multiplier": 1.7, "expected": 76500,
                              "guard": {"Кірасир": 300}} for m in (100, 110, 120)]
    asyncio.run(task.run_once())
    assert fake.launched is not None                       # двір показав 0 у дорозі — відправили
    assert len(state["caravans_out"]) == 1                 # фантоми прибрано, лишився новий


def test_stale_caravans_dropped_by_age():
    task, fake, state = make([1.72], used=1)
    state["caravans_out"] = [{"sent_at": ago(400), "gold": 45000, "multiplier": 1.7, "guard": {}},
                             {"sent_at": ago(30), "gold": 45000, "multiplier": 1.7, "guard": {}}]
    asyncio.run(task.run_once())
    assert fake.launched is None                           # один справді в дорозі — ліміт 1
    assert len(state["caravans_out"]) == 1 and state["caravans_full"] is True


def test_small_caravan_when_yard_is_idle():
    task, fake, state = make([1.72], gold=9500)
    state["resources"]["gold"] = 9500
    asyncio.run(task.run_once())
    assert fake.launched is not None and fake.launched["load"] == 9500


def test_no_small_caravan_while_another_is_out():
    task, fake, state = make([1.72], gold=9500, used=1)
    task.c["max_at_once"] = 2
    state["resources"]["gold"] = 9500
    state["caravans_out"] = [{"sent_at": ago(20), "gold": 45000, "multiplier": 1.7, "guard": {}}]
    asyncio.run(task.run_once())
    assert fake.launched is None and fake.clicks == []    # золото ще прийде — малого не шлемо
