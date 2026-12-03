"""Ринок, академія, алхімік, найм, флот — на фейкових вікнах із такими ж кнопками/data, як у лозі."""
import asyncio
import copy
import json
import math
from pathlib import Path

from grinder import parse
from grinder.config import DEFAULTS
from grinder.state import DEFAULT_STATE
from grinder.tasks.academy import AcademyTask
from grinder.tasks.alchemy import AlchemyTask
from grinder.tasks.market import Market
from grinder.view import Btn, View

S = json.loads((Path(__file__).parent / "samples.json").read_text(encoding="utf-8"))


def sample(key):
    s = S[key]
    return View(1, s["text"], buttons=[Btn(t, d.encode() if d else None) for t, d in s["buttons"]])


# --- розбір нових екранів (реальні тексти) -------------------------------------------

def test_parse_new_screens():
    assert parse.academy_topup(S["academy_topup"]["text"]) == {
        "budget": 11, "cost": {"gold": 10000, "food": 10000, "materials": 10000}, "max": 1}
    assert parse.academy_topup(S["academy_topup_empty"]["text"])["max"] == 0
    assert parse.alchemy(S["alchemy_ready"]["text"])["cooldown"] == 0
    assert parse.alchemy(S["alchemy_cooldown"]["text"])["cooldown"] == 7199
    t = sample("tavern_unit")
    plus, mx = parse.hire_options(t)
    assert sorted(plus) == [1, 5, 10, 20, 50] and mx[0] == 160
    assert parse.button_gold(mx[1]) == 54300
    assert parse.hire_owned_total(t.text) == 203 and parse.price_multiplier(t.text) == 1.5
    assert parse.hire_list(sample("stables_list"))["шведський драгун"][2] == {"gold": 100, "food": 100, "materials": 60}
    assert parse.queue_full(S["stables_full"]["text"])
    assert parse.market_rates(S["market_main"]["text"]) == {"food": 15.8, "materials": 19.5}
    assert parse.market_amount(S["market_buy_qty"]["text"]) == 10000
    assert parse.market_price(S["market_buy_qty"]["text"]) == 634


# --- фейковий світ ----------------------------------------------------------------------

class World:
    def __init__(self, gold=200000, food=2000, materials=2000):
        self.res = {"gold": gold, "food": food, "materials": materials, "storage": 0, "storage_cap": 500000}
        self.clicks = []


class FakeMarket:
    RATES = {"bf": 15.8, "bp": 19.5}
    INC = [(10, "+10"), (50, "+50"), (100, "+100"), (500, "+500"), (1000, "+1k"), (5000, "+5k"),
           (10000, "+10k"), (50000, "+50k")]

    def __init__(self, world):
        self.w, self.screen, self.amount, self.done = world, "main", 0, ""

    def bal(self):
        r = self.w.res
        return f"💼 Баланс: 💰 {r['gold']} 🍗 {r['food']} 🪵 {r['materials']}"

    def view(self):
        if self.screen == "main":
            return View(200, f"{self.done}🏪 Ринок\n📊 Курси (за 1 💰):\n🍗 Їжа: 15.8\n🪵 Матеріали: 19.5\n{self.bal()}",
                        buttons=[Btn("🍗 Купити їжу", b"window_market_bf"), Btn("🪵 Купити матеріали", b"window_market_bp")])
        c = self.screen
        price = math.ceil(self.amount / self.RATES[c])
        btns = [Btn(t, f"window_market_{c}_{self.amount + n}".encode()) for n, t in self.INC]
        if self.amount:
            btns.append(Btn("✅ Підтвердити обмін", f"window_market_{c}_{self.amount}_ok".encode()))
        btns.append(Btn("⬅️ Назад", b"window_market_main"))
        return View(200, f"🍗 Купити\n📊 Кількість: {self.amount}\n💰: {price}\n{self.bal()}", buttons=btns)

    def press(self, d):
        if d == "window_market_main":
            self.screen = "main"
        elif d in ("window_market_bf", "window_market_bp"):
            self.screen, self.amount = d.rsplit("_", 1)[1], 0
        elif d.endswith("_ok"):
            c, n = self.screen, int(d.split("_")[3])
            price = math.ceil(n / self.RATES[c])
            self.w.res["gold"] -= price
            self.w.res["food" if c == "bf" else "materials"] += n
            self.screen, self.done = "main", "✅ Обмін завершено!\n"
        else:
            self.amount = int(d.rsplit("_", 1)[1])


class FakeAcademy:
    def __init__(self, world, budget=11, start="main"):
        self.w, self.budget, self.screen = world, budget, start

    def view(self):
        if self.screen == "main":
            return View(300, "♟️ Військова академія", buttons=[Btn("🔬 Дослідження", b"window_militaryacademy_research")])
        if self.screen == "research":
            return View(300, "🔬 Дослідження", buttons=[Btn("💰 Поповнити бюджет", b"window_militaryacademy_topup")])
        r = self.w.res
        mx = min(r["gold"], r["food"], r["materials"]) // 10000
        text = (f"💰 Поповнення бюджету Академії\nПоточний бюджет: {self.budget} внесків\nОбрано: 1 внесок\n"
                f"Вартість поповнення:\n💰 Золото: 10 000\n🍗 Їжа: 10 000\n🪵 Матеріали: 10 000\n"
                f"Доступний максимум: {mx} внесків")
        btns = [Btn("✅ Підтвердити", b"window_militaryacademy_fc:m:1")] if mx else []
        return View(300, text, buttons=btns + [Btn("⬅️ Назад", b"window_militaryacademy_research")])

    def press(self, d):
        if d == "window_militaryacademy_research":
            self.screen = "research"
        elif d == "window_militaryacademy_topup":
            self.screen = "topup"
        elif d.startswith("window_militaryacademy_fc:"):
            for k in ("gold", "food", "materials"):
                self.w.res[k] -= 10000
            self.budget += 1


class FakeAlchemy:
    def __init__(self, world, cooldown=0):
        self.w, self.cooldown, self.diamonds = world, cooldown, 43

    def view(self):
        cd = "✅" if not self.cooldown else "01:59:59"
        return View(400, f"💎 Дім Алхіміка\n💎 Діаманти: {self.diamonds}\n🎯 Шанс створення діаманту: 41%\n"
                         f"⏳ Час очікування: {cd}\n\n🔮 Створити діамант — вартість: 2500 золота, шанс: 41%",
                    buttons=[Btn("🔮 Створити діамант", b"window_alchemy_create"),
                             Btn("⚗ Створити золото", b"window_alchemy_gold")])

    def press(self, d):
        assert d == "window_alchemy_create"
        self.w.res["gold"] -= 2500
        self.diamonds += 1
        self.cooldown = 7199


class FakeHire:
    """Шинок (gold only, з 'наявні + замовлені') або Стайні (gold/food/materials)."""
    def __init__(self, world, kind, owned=0, room=160, unit=None):
        self.w, self.kind, self.owned, self.room, self.screen = world, kind, owned, room, "main"
        self.code, self.name = ("crs", "Кірасир") if kind == "tavern" else ("sdr", "Шведський драгун")
        self.price = {"gold": 300} if kind == "tavern" else {"gold": 100, "food": 100, "materials": 60}
        if unit:
            self.code, self.name, self.price = unit
        self.hired = 0

    def view(self):
        p = f"window_{self.kind}"
        if self.screen == "main":
            return View(500, f"Будівля\n📜 Черга: {160 - self.room}/160", buttons=[Btn("📜 Найняти", f"{p}_hire".encode())])
        if self.screen == "list":
            label = " ".join(f"{e} {self.price[k]}" for k, e in (("gold", "💰"), ("food", "🍗"), ("materials", "🪵"))
                             if k in self.price)
            return View(500, "Список", buttons=[Btn(f"{self.name} ({label})", f"{p}_hire_{self.code}".encode())])
        text = f"📯 {self.name}\n"
        if self.kind == "tavern":
            text += f"Для ціни враховано (наявні + замовлені): {self.owned + self.hired}\n📈 Поточна ціна ринку: ×1.50\n"
        text += f"📜 Черга: {180 - self.room}/180\n"
        afford = min((self.w.res[k] // v for k, v in self.price.items()), default=10**9)
        if getattr(self, "hide_when_poor", False) and afford < 1:
            # як у грі: ресурсів не вистачає навіть на одного — кнопок найму немає
            return View(500, text + "⚠️ Недостатньо ресурсів", buttons=[Btn("⬅️ Назад", f"{p}_hire".encode())])
        room = min(self.room, afford) if getattr(self, "hide_when_poor", False) else self.room
        btns = [Btn(f"+{n} {self.name}", f"{p}_hire_{self.code}_{n}".encode()) for n in (1, 5, 10, 20, 50) if n <= room]
        if room:
            btns.append(Btn(f"+Max x{room}", f"{p}_hire_{self.code}_{room}".encode()))
        return View(500, text, buttons=btns + [Btn("⬅️ Назад", f"{p}_hire".encode())])

    def press(self, d):
        tail = d.split("_hire", 1)[1]
        if tail == "":
            self.screen = "list"
        elif tail == f"_{self.code}":
            self.screen = "unit"
        else:
            n = int(tail.rsplit("_", 1)[1])
            for k, v in self.price.items():
                self.w.res[k] -= v * n
            self.hired += n
            self.room -= n


class MultiSession:
    def __init__(self, world, windows, state, dry_run=False):
        self.world, self.windows, self.state, self.dry_run = world, windows, state, dry_run
        self.current = None
        self.opened = []

    def _sync(self):
        self.state["resources"].update(self.world.res)
        r = self.world.res
        self.state["resources"]["storage"] = r["gold"] + r["food"] + r["materials"]
        self.state["resources"]["seq"] = self.state["resources"].get("seq", 0) + 1

    async def open_window(self, name):
        self.current = self.windows[name]
        self.opened.append(name)
        if hasattr(self.current, "on_open"):      # вікно відкривається з початку (реєстр — з 1-ї сторінки)
            self.current.on_open()
        self._sync()
        return self.current.view()

    async def close_window(self, force=False):
        self.current = None

    async def recover(self):
        self.current = None

    async def click(self, view, btn, commit=False):
        assert btn is not None, "кнопку не знайдено"
        assert "alchemy_gold" not in btn.ds
        if commit and self.dry_run:
            return view, None
        self.world.clicks.append(btn.ds)
        self.current.press(btn.ds)
        self._sync()
        return self.current.view(), None


def setup(windows_factory, dry=False, **world_kw):
    cfg = copy.deepcopy(DEFAULTS)
    # базові числа тестів (писались під них): без мінімуму їжі, докупівля з малим запасом
    cfg["food_reserve"].update(min=0, hours=3, max_share=0.5)
    cfg["market"]["buffer"] = 200
    state = copy.deepcopy(DEFAULT_STATE)
    world = World(**world_kw)
    windows = windows_factory(world)
    s = MultiSession(world, windows, state, dry)
    s._sync()
    market = Market(s, cfg, state)
    return cfg, state, world, windows, s, market


def test_market_buy_exact_amount():
    cfg, state, world, win, s, market = setup(lambda w: {"Ринок": FakeMarket(w)})
    price = asyncio.run(market.buy("food", 12345))
    assert world.res["food"] == 2000 + 12350           # округлено до 10
    assert price == math.ceil(12350 / 15.8)
    assert state["market_rates"] == {"food": 15.8, "materials": 19.5}


def test_academy_buys_resources_and_contributes():
    def wins(w):
        return {"Ринок": FakeMarket(w), "Військова академія": FakeAcademy(w, start="topup")}
    cfg, state, world, win, s, market = setup(wins, gold=150000)
    cfg["academy"]["max_per_run"] = 3
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    acad = win["Військова академія"]
    assert acad.budget == 14                            # 3 внески
    assert world.res["gold"] >= cfg["reserve_gold"]
    assert s.opened == ["Військова академія", "Ринок", "Ринок", "Військова академія"]


def test_academy_respects_gold_reserve():
    def wins(w):
        return {"Ринок": FakeMarket(w), "Військова академія": FakeAcademy(w)}
    cfg, state, world, win, s, market = setup(wins, gold=52000)
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    assert win["Військова академія"].budget == 11 and world.clicks == ["window_militaryacademy_research",
                                                                       "window_militaryacademy_topup"]


def test_academy_waits_for_upgrades():
    cfg, state, world, win, s, market = setup(lambda w: {"Військова академія": FakeAcademy(w)})
    state["upgrades_waiting"] = ["Склад"]
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    assert s.opened == []


def test_alchemy_ready_and_cooldown():
    cfg, state, world, win, s, market = setup(lambda w: {"Дім Алхіміка": FakeAlchemy(w)})
    delay = asyncio.run(AlchemyTask(s, cfg, state).run_once())
    assert win["Дім Алхіміка"].diamonds == 44 and state["stats"]["diamonds_made"] == 1
    assert 7199 + 60 <= delay <= 7199 + 300
    delay2 = asyncio.run(AlchemyTask(s, cfg, state).run_once())
    assert world.clicks == ["window_alchemy_create"] and delay2 >= 7199


def test_alchemy_first_in_priority():
    from grinder.app import TASK_NAMES
    assert TASK_NAMES[0] == "alchemy"


def test_alchemy_tries_below_caravan_reserve():
    """45 000 золота (= запас каравану): раніше алхімік чекав 47 500, тепер пробує одразу."""
    cfg, state, world, win, s, market = setup(lambda w: {"Дім Алхіміка": FakeAlchemy(w)}, gold=45000)
    asyncio.run(AlchemyTask(s, cfg, state).run_once())
    assert world.clicks == ["window_alchemy_create"] and world.res["gold"] == 42500


def test_alchemy_short_of_gold_waits_for_caravan():
    cfg, state, world, win, s, market = setup(lambda w: {"Дім Алхіміка": FakeAlchemy(w)}, gold=1000)
    state["prices"]["alchemy"] = {"gold": 2500}
    delay = asyncio.run(AlchemyTask(s, cfg, state).run_once())
    assert s.opened == [] and delay == 300 and state["alchemy_wants_gold"] is True
    world.res["gold"] = 80000                     # караван повернувся
    s._sync()
    asyncio.run(AlchemyTask(s, cfg, state).run_once())
    assert world.clicks == ["window_alchemy_create"] and state["alchemy_wants_gold"] is False


HKP = ("hkp", "Хакапеліт", {"gold": 88, "food": 88, "materials": 48})


def test_dry_run_spends_nothing():
    def wins(w):
        return {"Ринок": FakeMarket(w), "Військова академія": FakeAcademy(w), "Дім Алхіміка": FakeAlchemy(w)}
    cfg, state, world, win, s, market = setup(wins, dry=True)
    before = dict(world.res)
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    asyncio.run(AlchemyTask(s, cfg, state).run_once())
    assert world.res == before


class FakeBuilding:
    """Як «🏰 Оборона міста»: вартість у тексті, кнопка ⬆️ лише коли ресурсів досить."""
    def __init__(self, world, cost=15000):
        self.w, self.cost, self.upgrading = world, cost, False

    def ok(self):
        return all(self.w.res[k] >= self.cost for k in ("gold", "food", "materials"))

    def view(self):
        if self.upgrading:
            return View(600, "🏰 Оборона міста\n🏰 Оборона міста: 7→8 ⌛️ 11:59:59\n"
                             "Покращення завершиться: 28.11.2026 07:12", buttons=[])
        text = (f"🏰 Оборона міста\nПокращення: 7 → 8\n💰 Золото: {self.cost}\n🍗 Їжа: {self.cost}\n"
                f"🪵 Матеріали: {self.cost}\n⌛️ 12:00:00" + ("" if self.ok() else "\n⚠️ Недостатньо ресурсів"))
        btns = [Btn("⬆️ Покращити до рівня 8", b"window_defense_upgrade")] if self.ok() else []
        return View(600, text, buttons=btns + [Btn("❌ Закрити", b"window_defense_close")])

    def press(self, d):
        assert d == "window_defense_upgrade" and self.ok()
        for k in ("gold", "food", "materials"):
            self.w.res[k] -= self.cost
        self.upgrading = True


def test_upgrade_buys_missing_resources():
    from grinder.tasks.upgrades import UpgradeTask

    def wins(w):
        return {"Ринок": FakeMarket(w), "🏰 Оборона": FakeBuilding(w)}
    cfg, state, world, win, s, market = setup(wins, gold=100000, food=1000, materials=1000)
    cfg["upgrades"]["buildings"] = ["Оборона"]

    async def go_section(section, fresh=False, want_info=False):
        return None
    s.go_section = go_section
    asyncio.run(UpgradeTask(s, cfg, state, market).run_once())
    assert win["🏰 Оборона"].upgrading and state["stats"]["upgrades"] == 1
    assert state["upgrades_waiting"] == []


def test_upgrade_waits_when_gold_short():
    from grinder.tasks.upgrades import UpgradeTask
    cfg, state, world, win, s, market = setup(lambda w: {"Ринок": FakeMarket(w), "🏰 Оборона": FakeBuilding(w)},
                                              gold=50000, food=1000, materials=1000)
    cfg["upgrades"]["buildings"] = ["Оборона"]

    async def go_section(section, fresh=False, want_info=False):
        return None
    s.go_section = go_section
    asyncio.run(UpgradeTask(s, cfg, state, market).run_once())
    assert not win["🏰 Оборона"].upgrading and state["upgrades_waiting"] == ["Оборона"]
    assert "Ринок" not in s.opened


def _upg(gold, **kw):
    from grinder.tasks.upgrades import UpgradeTask
    cfg, state, world, win, s, market = setup(lambda w: {"Ринок": FakeMarket(w), "🏰 Оборона": FakeBuilding(w)},
                                              gold=gold, **kw)
    cfg["upgrades"]["buildings"] = ["Оборона"]
    sections = []

    async def go_section(section, fresh=False, want_info=False):
        sections.append(section)
        return None
    s.go_section = go_section
    return UpgradeTask(s, cfg, state, market), state, world, win, s, sections


def test_upgrade_cache_skips_busy_building():
    import time
    task, state, world, win, s, sections = _upg(100000, food=20000, materials=20000)
    asyncio.run(task.run_once())
    e = state["buildings"]["оборона"]
    assert e["status"] == "busy" and abs(e["busy_until"] - (time.time() + 43199)) < 5
    opened = list(s.opened)
    delay = asyncio.run(task.run_once())          # будівля зайнята — у меню не ходимо
    assert s.opened == opened and len(sections) == 1
    assert delay <= 50 * 60                       # звичайний інтервал (upgrades.every_min)


def test_upgrade_cache_waits_until_affordable():
    task, state, world, win, s, sections = _upg(50000, food=1000, materials=1000)
    asyncio.run(task.run_once())
    assert state["buildings"]["оборона"]["status"] == "waiting"
    assert state["buildings"]["оборона"]["cost"] == {"gold": 15000, "food": 15000, "materials": 15000}
    n = len(s.opened)
    asyncio.run(task.run_once())                  # золота все ще мало — не відвідуємо
    assert len(s.opened) == n and state["upgrades_waiting"] == ["Оборона"]
    world.res["gold"] = 200000                    # прийшов караван
    s._sync()
    asyncio.run(task.run_once())
    assert win["🏰 Оборона"].upgrading and state["upgrades_waiting"] == []


def test_section_info_marks_busy_without_visit():
    from grinder.tasks.upgrades import UpgradeTask
    cfg, state, world, win, s, market = setup(lambda w: {"🌾 Ферма": None})
    cfg["upgrades"]["buildings"] = ["Ферма", "Склад"]

    async def go_section(section, fresh=False, want_info=False):
        return View(9, S["production"]["text"])
    s.go_section = go_section
    asyncio.run(UpgradeTask(s, cfg, state, market).run_once())
    assert s.opened == []
    assert state["buildings"]["ферма"]["status"] == "busy" and state["buildings"]["склад"]["status"] == "busy"


def test_broken_building_does_not_stop_others():
    from grinder.session import UnexpectedState
    from grinder.tasks.upgrades import UpgradeTask
    cfg, state, world, win, s, market = setup(lambda w: {"Ринок": FakeMarket(w), "🏰 Оборона": FakeBuilding(w)},
                                              gold=100000, food=20000, materials=20000)
    cfg["upgrades"]["buildings"] = ["Обсерваторія", "Оборона"]
    orig = s.open_window

    async def open_window(name):
        if "Обсерваторія" in name:
            s.opened.append(name)
            raise UnexpectedState("Не відкрилось вікно після «🔭 Обсерваторія»")
        return await orig(name)
    s.open_window = open_window

    async def go_section(section, fresh=False, want_info=False):
        return None
    s.go_section = go_section
    task = UpgradeTask(s, cfg, state, market)
    asyncio.run(task.run_once())                       # винятку назовні немає
    assert state["buildings"]["обсерваторія"]["status"] == "error"
    assert win["🏰 Оборона"].upgrading
    n = s.opened.count("🔭 Обсерваторія")
    asyncio.run(task.run_once())                       # повторно в обсерваторію не лізе
    assert s.opened.count("🔭 Обсерваторія") == n


def _academy_world(gold, food, materials, cap):
    def wins(w):
        w.res["storage_cap"] = cap
        return {"Ринок": FakeMarket(w), "Військова академія": FakeAcademy(w, start="topup")}
    return setup(wins, gold=gold, food=food, materials=materials)


def test_academy_storage_tight_like_in_log():
    """22:20 у лозі: склад 122 507/148 000, їжі й матеріалів мало — раніше купівлю блокувало."""
    cfg, state, world, win, s, market = _academy_world(gold=111000, food=4638, materials=7112, cap=148000)
    s._sync()
    assert state["resources"]["storage"] == 122750
    cfg["academy"]["max_per_run"] = 5
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    acad = win["Військова академія"]
    assert acad.budget > 11                                   # внески таки зроблено
    assert world.res["gold"] >= 45000
    peak_limit = 148000 + cfg["market"]["peak_overflow"]
    assert world.res["gold"] + world.res["food"] + world.res["materials"] < 122750   # склад звільнився


def test_academy_runs_when_storage_overflowing_even_if_upgrades_wait():
    cfg, state, world, win, s, market = _academy_world(gold=160000, food=3000, materials=3000, cap=148000)
    s._sync()                                                  # склад 166 000 / 148 000 — переповнений
    state["upgrades_waiting"] = ["Походи"]
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    assert win["Військова академія"].budget > 11
    assert world.res["gold"] + world.res["food"] + world.res["materials"] < 148000


def test_reserve_released_when_all_caravans_out():
    cfg, state, world, win, s, market = _academy_world(gold=52000, food=20000, materials=20000, cap=500000)
    s._sync()
    state["caravans_full"] = True                              # обидва каравани в дорозі
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    assert win["Військова академія"].budget >= 13              # 52 000 золота → кілька внесків без запасу 45 000
    assert market.reserve() == 0
    state["caravans_full"] = False
    assert market.reserve() == 45000


GRENADIER = ("sgr", "Шведський гренадер", {"gold": 120, "food": 80, "materials": 40})


def _army(room=200, gold=200000, food=50000, materials=50000, minimum=None):
    from grinder.tasks.army import ArmyTask

    def wins(w):
        return {"Ринок": FakeMarket(w), "Казарми": FakeHire(w, "barracks", room=room, unit=GRENADIER),
                "Стайні": FakeHire(w, "stables", room=room)}
    cfg, state, world, win, s, market = setup(wins, gold=gold, food=food, materials=materials)
    cfg["army"]["minimum"] = minimum or {"Шведський гренадер": 500}

    async def go_section(section, fresh=False, want_info=False):
        return View(9, S["army"]["text"])          # реальний текст: гренадерів 345 + 89 у черзі = 434
    s.go_section = go_section
    return ArmyTask(s, cfg, state, market), cfg, state, world, win, s, market


def test_army_hires_up_to_minimum():
    task, cfg, state, world, win, s, market = _army()
    asyncio.run(task.run_once())
    assert win["Казарми"].hired == 66 and state["army_waiting"] == []


def test_army_full_queue_does_not_block_academy():
    """Черга казарм забита — золото не допоможе, тож академія НЕ має чекати (інакше ресурси згорять)."""
    task, cfg, state, world, win, s, market = _army(room=20)
    asyncio.run(task.run_once())
    assert win["Казарми"].hired == 20
    assert state["army_waiting"] == []
    assert state["army_blocked"] == ["Шведський гренадер 454/500 (черга найму заповнена)"]
    s.windows["Військова академія"] = FakeAcademy(world)
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    assert s.windows["Військова академія"].budget > 11            # внески йдуть


def test_army_queue_completely_full():
    task, cfg, state, world, win, s, market = _army(room=0)
    asyncio.run(task.run_once())
    assert win["Казарми"].hired == 0 and state["army_waiting"] == [] and state["army_blocked"]


def test_army_short_on_gold_blocks_academy():
    task, cfg, state, world, win, s, market = _army(gold=50000)
    asyncio.run(task.run_once())
    assert state["army_waiting"] and not state["army_blocked"]
    s.windows["Військова академія"] = FakeAcademy(world)
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    assert s.windows["Військова академія"].budget == 11            # бракує золота → академія чекає


def test_army_counts_caravan_escort():
    task, cfg, state, world, win, s, market = _army(minimum={"Шведський драгун": 400})
    state["caravans_out"] = [{"gold": 45000, "multiplier": 1.7, "guard": {"Шведський драгун": 150}}]
    asyncio.run(task.run_once())                                 # 263 вдома/в черзі + 150 у караванах ≥ 400
    assert win["Стайні"].hired == 0 and state["army_waiting"] == []
    state["caravans_out"] = []                                   # караван повернувся без них — загинули
    asyncio.run(task.run_once())
    assert win["Стайні"].hired == 137


def test_army_limited_by_gold():
    task, cfg, state, world, win, s, market = _army(gold=50000, food=50000, materials=50000)
    asyncio.run(task.run_once())                                 # (50000-45000)/120 ≈ 41
    assert 0 < win["Казарми"].hired < 66 and world.res["gold"] >= 45000
    assert state["army_waiting"]


class FakeYard:
    """Верф як у лозі: головний екран із лічильниками, екран корабля з ціною й «Замовити»."""
    PRICE = {"heavy": {"gold": 15000, "materials": 60000}, "light": {"gold": 5000, "materials": 25000}}

    def __init__(self, world, building=0, queue=0):
        self.w, self.building, self.queue, self.screen = world, building, queue, "yard"
        self.level, self.upgrading, self.n = 6, False, 0

    def view(self):
        if self.screen == "yard":
            up = "Покращення завершиться: 28.11.2026 09:00" if self.upgrading else \
                f"⬆️ Рівень {self.level + 1}\n⌛️ 8 годин\n💰 Золото: 2900\n🍗 Їжа: 1800\n🪵 Матеріали: 1900"
            text = (f"🛠️ Верф\nРівень: {self.level}\n🔨 Будується: {self.building}/3\n"
                    f"⌛ У черзі: {self.queue}/12\n➖➖➖\n{up}")
            btns = [Btn("Шлюп", b"window_shipyard_detail:light"), Btn("Бриг", b"window_shipyard_detail:heavy")]
            if not self.upgrading:
                btns.append(Btn("⬆️ Покращити будівлю", f"window_shipyard_up:yard:{self.level}".encode()))
            return View(700, text, buttons=btns + [Btn("❌ Закрити", b"window_shipyard_close")])
        kind = self.screen
        p = self.PRICE[kind]
        self.n += 1
        text = (f"🚤 Бриг\n🪙 Ціна корабля\n💰 Золото: {p['gold']}\n🪵 Матеріали: {p['materials']}\n"
                f"➖➖➖\n📦 На складі\n💰 Золото: {self.w.res['gold']}")
        return View(700, text, buttons=[Btn("🔨 Замовити корабель", f"window_shipyard_buy:{kind}:{self.n:032x}".encode()),
                                        Btn("⬅️ Назад", b"window_shipyard_yard")])

    def press(self, d):
        if d == "window_shipyard_yard":
            self.screen = "yard"
        elif d.startswith("window_shipyard_detail:"):
            self.screen = d.split(":")[1]
        elif d.startswith("window_shipyard_buy:"):
            p = self.PRICE[d.split(":")[1]]
            assert all(self.w.res[k] >= v for k, v in p.items()), "замовлення без ресурсів"
            for k, v in p.items():
                self.w.res[k] -= v
            if self.building < 3:
                self.building += 1
            else:
                self.queue += 1
        elif d.startswith("window_shipyard_up:"):
            need = {"gold": 2900, "food": 1800, "materials": 1900}
            assert all(self.w.res[k] >= v for k, v in need.items()), "покращення без ресурсів"
            for k, v in need.items():
                self.w.res[k] -= v
            self.upgrading = True


def _yard(target=3, **kw):
    from grinder.tasks.fleet import FleetTask
    building = kw.pop("building", 0)

    def wins(w):
        return {"Ринок": FakeMarket(w), "Верф": FakeYard(w, building=building), "🛠️ Верф": None,
                "Морський реєстр": FakeRegistry({})}
    cfg, state, world, win, s, market = setup(wins, **kw)
    win["🛠️ Верф"] = win["Верф"]
    cfg["fleet"].update(enabled=True, ships=[{"building": "Верф", "ship": "Бриг", "target": target}])
    return FleetTask(s, cfg, state, market), cfg, state, world, win, s, market


def test_shipyard_orders_brigs_buying_materials():
    task, cfg, state, world, win, s, market = _yard(target=2, gold=150000, food=10000, materials=5000)
    asyncio.run(task.run_once())
    yard = win["Верф"]
    assert yard.building == 2 and state["shipyard_waiting"] == [] and state["stats"]["ships"] == 2
    assert "Ринок" in s.opened and world.res["gold"] >= 45000


def test_shipyard_waits_for_gold_and_blocks_academy():
    task, cfg, state, world, win, s, market = _yard(gold=50000, food=10000, materials=0)
    asyncio.run(task.run_once())
    assert win["Верф"].building == 0 and state["shipyard_waiting"] == ["Бриг 0/3"]
    s.windows["Військова академія"] = FakeAcademy(world)
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    assert s.windows["Військова академія"].budget == 11


def test_shipyard_full_does_nothing():
    task, cfg, state, world, win, s, market = _yard(gold=200000, building=3)
    asyncio.run(task.run_once())
    assert world.clicks == [] and state["shipyard_waiting"] == []


class FakeDock:
    """Сухий док (зразок drydock_main): кнопки кораблів шукаються за текстом. callback_data тут
    вигадані — справжніх гріндер не знає й не потребує."""
    PRICE = {"Бойовий галеон": {"gold": 30000, "materials": 120000},
             "Лінійний корабель": {"gold": 50000, "materials": 150000}}

    def __init__(self, world, ships=("Бойовий галеон",), slots=(1, 2), building=0, queue=0):
        self.w, self.ships, self.slots = world, list(ships), slots
        self.building, self.queue, self.screen, self.n = building, queue, "dock", 0
        self.release = "01.01.2099 00:00"

    def view(self):
        if self.screen == "dock":
            text = (f"⚒️ Сухий док\nРівень: 7\n🔨 Будується: {self.building}/{self.slots[0]}\n"
                    f"⌛ У черзі: {self.queue}/{self.slots[1]}\n"
                    f"Найближче звільнення місця для будівництва: {self.release}\n"
                    f"➖➖➖\nПокращення завершиться: 30.11.2026 09:00")
            btns = [Btn(n, f"window_drydock_x:{i}".encode()) for i, n in enumerate(self.ships)]
            return View(710, text, buttons=btns + [Btn("🔄 Оновити", b"window_drydock_dock"),
                                                    Btn("❌ Закрити", b"window_drydock_close")])
        p = self.PRICE[self.screen]
        self.n += 1
        text = (f"🛳 {self.screen}\n🪙 Ціна корабля\n💰 Золото: {p['gold']}\n🪵 Матеріали: {p['materials']}\n"
                f"➖➖➖\n📦 На складі\n💰 Золото: {self.w.res['gold']}")
        return View(710, text, buttons=[Btn("🔨 Замовити корабель", f"window_drydock_y:{self.n}".encode()),
                                        Btn("⬅️ Назад", b"window_drydock_back")])

    def press(self, d):
        if d in ("window_drydock_dock", "window_drydock_back"):
            self.screen = "dock"
        elif d.startswith("window_drydock_x:"):
            self.screen = self.ships[int(d.split(":")[1])]
        elif d.startswith("window_drydock_y:"):
            p = self.PRICE[self.screen]
            assert all(self.w.res[k] >= v for k, v in p.items()), "замовлення без ресурсів"
            for k, v in p.items():
                self.w.res[k] -= v
            if self.building < self.slots[0]:
                self.building += 1
            else:
                self.queue += 1
            self.screen = "dock"


DOCKS = [{"building": "Сухий док", "ship": ["Лінійний корабель", "Бойовий галеон"], "target": 3},
         {"building": "Верф", "ship": "Бриг", "target": 3}]


def _fleet(ships=("Бойовий галеон",), **kw):
    from grinder.tasks.fleet import FleetTask

    def wins(w):
        return {"Ринок": FakeMarket(w), "Верф": FakeYard(w), "Сухий док": FakeDock(w, ships=ships),
                "Морський реєстр": FakeRegistry({})}
    cfg, state, world, win, s, market = setup(wins, **kw)
    cfg["fleet"].update(enabled=True, ships=copy.deepcopy(DOCKS))
    return FleetTask(s, cfg, state, market), cfg, state, world, win, s, market


def test_fleet_orders_galleons_in_drydock_and_brigs_in_yard():
    task, cfg, state, world, win, s, market = _fleet(gold=400000, food=10000, materials=0)
    asyncio.run(task.run_once())
    dock, yard = win["Сухий док"], win["Верф"]
    assert (dock.building, dock.queue) == (1, 2)                 # 3 галеони: 1 будується + 2 у черзі
    assert yard.building == 3 and state["stats"]["ships"] == 6
    assert state["shipyard_waiting"] == [] and world.res["gold"] >= 45000
    assert state["prices"]["ship:сухий док"] == {"gold": 30000, "materials": 120000}


def test_fleet_switches_to_line_ship_when_it_unlocks():
    task, cfg, state, world, win, s, market = _fleet(ships=("Бойовий галеон", "Лінійний корабель"),
                                                     gold=400000, food=10000, materials=0)
    cfg["fleet"]["ships"] = cfg["fleet"]["ships"][:1]
    cfg["fleet"]["max_per_run"] = 1
    asyncio.run(task.run_once())
    assert win["Сухий док"].building == 1
    assert state["prices"]["ship:сухий док"]["gold"] == 50000      # замовлено лінійний, не галеон


def test_fleet_drydock_short_on_gold_still_orders_brigs_and_blocks_academy():
    task, cfg, state, world, win, s, market = _fleet(gold=70000, food=10000, materials=60000)
    asyncio.run(task.run_once())
    assert win["Сухий док"].building == 0 and win["Верф"].building == 1
    # галеон: 30k + матеріали на 120k > золото понад запас; бриг — матеріали є, на один вистачає
    assert state["shipyard_waiting"] == ["Бойовий галеон 0/3", "Бриг 1/3"]
    s.windows["Військова академія"] = FakeAcademy(world)
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    assert s.windows["Військова академія"].budget == 11            # академія чекає золота на галеон
    # наступного разу Сухий док знаємо як недоступний — не заходимо, але й не забуваємо, що чекаємо
    s.opened.clear()
    asyncio.run(task.run_once())
    assert "Сухий док" not in s.opened and state["shipyard_waiting"] == ["Бойовий галеон 0/3", "Бриг 1/3"]


def test_fleet_ships_config():
    import pytest
    from grinder.config import ConfigError, fleet_ships
    assert fleet_ships({"ships": [{"building": "Верф", "ship": "Бриг", "target": 30}]}) == [
        {"building": "Верф", "ships": ["Бриг"], "target": 30}]
    with pytest.raises(ConfigError):
        fleet_ships({"ships": [{"building": "Верф", "ship": "Бриг"}]})       # без target


def test_shipyard_upgrade_button_present_but_resources_short():
    """Верф показує «⬆️ Покращити будівлю» навіть без ресурсів — гріндер має докупити й покращити."""
    from grinder.tasks.upgrades import UpgradeTask
    task, cfg, state, world, win, s, market = _yard(gold=100000, food=100, materials=100)
    cfg["upgrades"]["buildings"] = ["Верф"]

    async def go_section(section, fresh=False, want_info=False):
        return None
    s.go_section = go_section
    asyncio.run(UpgradeTask(s, cfg, state, market).run_once())
    assert win["Верф"].upgrading and state["buildings"]["верф"]["status"] == "busy"
    asyncio.run(UpgradeTask(s, cfg, state, market).run_once())   # покращується → не ходимо
    assert s.opened.count("🛠️ Верф") == 2                       # відкрили, докупили, відкрили знову


def test_market_rounds_purchase():
    cfg, state, world, win, s, market = setup(lambda w: {"Ринок": FakeMarket(w)}, food=1000)
    asyncio.run(market.ensure({"food": 13170}, keep_gold=0))
    assert world.res["food"] == 1000 + 13000          # 12170 + 200 → округлено до 13000
    clicks = [c for c in world.clicks if c.startswith("window_market_bf_") and not c.endswith("_ok")]
    assert len(clicks) <= 4                            # +10k, +1k, +1k, +1k — а не десятки


def test_market_survives_burned_gold():
    """Поки ходили по меню, золото згоріло — купівля не вдалась, але без винятку."""
    cfg, state, world, win, s, market = setup(lambda w: {"Ринок": FakeMarket(w)}, gold=100000, food=0)
    orig = win["Ринок"].press

    def press(d):
        orig(d)
        if d == "window_market_bf":
            world.res["gold"] = 10                     # склад переповнився — золото «згоріло»
    win["Ринок"].press = press
    ok = asyncio.run(market.ensure({"food": 20000}, keep_gold=0))
    assert ok is False and world.res["food"] == 0


def test_no_double_subtraction_when_ticker_arrives_during_click():
    """Лог 13:01: після найму 160 Кірасирів гріндер вирішив, що золота 0 (тікер + локальне віднімання)."""
    cfg, state, world, win, s, market = setup(lambda w: {"Шинок": FakeHire(w, "tavern", owned=0)}, gold=110000)
    asyncio.run(_army_task(s, cfg, state, market, {"Кірасир": 81 + 160}).run_once())
    assert win["Шинок"].hired > 0
    assert state["resources"]["gold"] == world.res["gold"] > 0          # а не 0


def test_local_subtraction_when_no_ticker_yet():
    cfg, state, world, win, s, market = setup(lambda w: {}, gold=100000)
    seq = market.seq()
    market.spend(seq, {"gold": 30000})
    assert state["resources"]["gold"] == 70000                         # тікера не було — віднімаємо самі
    state["resources"]["seq"] += 1                                     # прийшов тікер
    market.spend(seq, {"gold": 30000})
    assert state["resources"]["gold"] == 70000                         # вже враховано — не віднімаємо


def test_no_menu_walking_when_gold_is_below_reserve():
    """Скарга: при 45к золота він проклікував усі вкладки, хоча знав, що нічого не купить.
    (Алхімік запасу не тримає — спроба коштує 2 500 — тож його тут немає.)"""
    from grinder.tasks.army import ArmyTask
    from grinder.tasks.fleet import FleetTask
    from grinder.tasks.guard_hiring import GuardHiringTask

    def wins(w):
        return {"Ринок": FakeMarket(w), "Шинок": FakeHire(w, "tavern"), "Казарми": FakeHire(w, "barracks", unit=GRENADIER),
                "Військова академія": FakeAcademy(w), "Верф": FakeYard(w)}
    cfg, state, world, win, s, market = setup(wins, gold=45000, food=50000, materials=50000)
    cfg["army"]["minimum"] = {"Шведський гренадер": 900}
    cfg["fleet"].update(enabled=True, ships=[{"building": "Верф", "ship": "Бриг", "target": 30}])
    state["prices"] = {"ship:верф": {"gold": 15000, "materials": 60000}, "academy": {"gold": 10000, "food": 10000, "materials": 10000}}
    state["guard_sets"] = {"sets": 2, "limit": 7, "have": [250, 450]}     # минулий захід охорони
    state["shipyard_short"] = {"верф": "Бриг 3/15"}                     # минулий захід флоту: чекає золота

    async def go_section(section, fresh=False, want_info=False):
        s.opened.append("section:" + section)
        return View(9, S["army"]["text"])
    s.go_section = go_section

    asyncio.run(GuardHiringTask(s, cfg, state, market).run_once())
    state["reinforce_waiting"] = []                      # інакше флот і армія чекали б охорону, не заходячи
    asyncio.run(ArmyTask(s, cfg, state, market).run_once())
    asyncio.run(FleetTask(s, cfg, state, market).run_once())
    asyncio.run(AcademyTask(s, cfg, state, market).run_once())
    from grinder.tasks.upgrades import UpgradeTask
    cfg["upgrades"]["buildings"] = ["Верф", "Казарми"]
    asyncio.run(UpgradeTask(s, cfg, state, market).run_once())
    assert s.opened == [] and world.clicks == []          # жодного заходу в меню


def _army_task(s, cfg, state, market, minimum):
    """ArmyTask зі складом армії з реального зразка (кірасирів 81, шв. драгунів 263)."""
    from grinder.tasks.army import ArmyTask
    cfg["army"]["minimum"] = minimum

    async def go_section(section, fresh=False, want_info=False):
        return View(9, S["army"]["text"])
    s.go_section = go_section
    return ArmyTask(s, cfg, state, market)


def test_cached_unit_price_skips_building():
    cfg, state, world, win, s, market = setup(lambda w: {"Шинок": FakeHire(w, "tavern")}, gold=200000)
    asyncio.run(_army_task(s, cfg, state, market, {"Кірасир": 91}).run_once())   # ціну запам'ятали
    assert state["prices"]["unit:кірасир"] == {"gold": 300} and win["Шинок"].hired == 10
    world.res["gold"] = 45100                                          # понад запас лише 100 < 300
    s._sync()
    n = len(s.opened)
    asyncio.run(_army_task(s, cfg, state, market, {"Кірасир": 101}).run_once())
    assert len(s.opened) == n and state["army_waiting"] == ["Кірасир 81/101"]   # не заходив


def test_menus_resume_when_gold_returns():
    cfg, state, world, win, s, market = setup(lambda w: {"Шинок": FakeHire(w, "tavern")}, gold=45000)
    task = _army_task(s, cfg, state, market, {"Кірасир": 91})
    asyncio.run(task.run_once())
    assert s.opened == []
    world.res["gold"] = 120000                                         # повернувся караван
    s._sync()
    asyncio.run(task.run_once())
    assert win["Шинок"].hired == 10


def test_army_buys_food_when_buttons_hidden_for_lack_of_resources():
    """Лог 17:40: Стайні «📜 Черга: 47/180 … ⚠️ Недостатньо ресурсів», кнопок немає (їжі 877).
    Раніше це вважалось «черга заповнена» і нічого не наймалось."""
    from grinder.tasks.army import ArmyTask

    def wins(w):
        st = FakeHire(w, "stables", room=133)
        st.hide_when_poor = True
        return {"Ринок": FakeMarket(w), "Стайні": st}
    cfg, state, world, win, s, market = setup(wins, gold=83000, food=877, materials=16000)
    cfg["army"]["minimum"] = {"Шведський драгун": 300}

    async def go_section(section, fresh=False, want_info=False):
        return View(9, S["army"]["text"])          # драгунів 263 → треба 37
    s.go_section = go_section
    asyncio.run(ArmyTask(s, cfg, state, market).run_once())
    assert win["Стайні"].hired == 37 and "Ринок" in s.opened
    assert state["army_waiting"] == [] and state["army_blocked"] == []


def test_army_hidden_buttons_without_money_is_gold_not_queue():
    from grinder.tasks.army import ArmyTask

    def wins(w):
        st = FakeHire(w, "stables", room=133)
        st.hide_when_poor = True
        return {"Ринок": FakeMarket(w), "Стайні": st}
    cfg, state, world, win, s, market = setup(wins, gold=45050, food=0, materials=0)   # понад запас лише 50
    cfg["army"]["minimum"] = {"Шведський драгун": 300}

    async def go_section(section, fresh=False, want_info=False):
        return View(9, S["army"]["text"])
    s.go_section = go_section
    asyncio.run(ArmyTask(s, cfg, state, market).run_once())
    assert win["Стайні"].hired == 0
    assert state["army_waiting"] and not state["army_blocked"]     # причина — гроші, а не черга


class FakeAlchemyHouse:
    """Дім Алхіміка: вартість «💰 9900 🍗 6600 🪵 5000», кнопка покращення лише коли вистачає."""
    COST = {"gold": 9900, "food": 6600, "materials": 5000}

    def __init__(self, world):
        self.w, self.upgrading = world, False

    def ok(self):
        return all(self.w.res[k] >= v for k, v in self.COST.items())

    def view(self):
        if self.upgrading:
            return View(800, "💎 Дім Алхіміка\n🏗 Рівень: 10\n⌛️ 3d 00:00:00\nПокращення завершиться: 01.12.2026 17:00",
                        buttons=[Btn("🔮 Створити діамант", b"window_alchemy_create")])
        text = S["alchemy_upgrade"]["text"]
        btns = [Btn("🔮 Створити діамант", b"window_alchemy_create"), Btn("⚗ Створити золото", b"window_alchemy_gold")]
        if self.ok():
            text = text.replace("\n➖➖➖➖➖➖➖\n⚠️ Недостатньо ресурсів", "")
            btns.append(Btn("⬆️ Покращити до рівня 11", b"window_alchemy_upgrade"))
        return View(800, text, buttons=btns + [Btn("❌ Закрити", b"window_alchemy_close")])

    def press(self, d):
        assert d == "window_alchemy_upgrade" and self.ok()
        for k, v in self.COST.items():
            self.w.res[k] -= v
        self.upgrading = True


def test_alchemy_house_upgrade_with_emoji_costs():
    from grinder.tasks.upgrades import UpgradeTask
    cfg, state, world, win, s, market = setup(
        lambda w: {"Ринок": FakeMarket(w), "💎 Дім Алхіміка": FakeAlchemyHouse(w)}, gold=83000, food=877, materials=16000)
    cfg["upgrades"]["buildings"] = ["Дім Алхіміка"]

    async def go_section(section, fresh=False, want_info=False):
        return None
    s.go_section = go_section
    asyncio.run(UpgradeTask(s, cfg, state, market).run_once())
    assert win["💎 Дім Алхіміка"].upgrading and state["buildings"]["дім алхіміка"]["status"] == "busy"


# --- запас їжі (config.food_reserve) ------------------------------------------------------------

from grinder.state import now_iso
from grinder.tasks.food import FoodTask


def _food(prod=500, cons=2000, projected=None, age_min=0, **world_kw):
    cfg, state, world, win, s, market = setup(lambda w: {"Ринок": FakeMarket(w)}, **world_kw)
    if prod is not None:
        from datetime import datetime, timedelta
        at = (datetime.now() - timedelta(minutes=age_min)).isoformat(timespec="seconds")
        state["food_rates"] = {"production": prod, "consumption": cons, "projected": projected, "at": at}
    return cfg, state, world, win, s, market


def test_food_reserve_three_hours_of_deficit():
    """Приклад користувача: їдять 2000/хв, Ферма 500/хв → 1500 × 3 год = 270 000."""
    cfg, state, world, win, s, market = _food()
    cfg["food_reserve"]["max_share"] = 1
    assert market.food_reserve() == 270000
    cfg["food_reserve"]["hours"] = 1
    assert market.food_reserve() == 90000
    cfg["food_reserve"]["max_share"] = 0.1                 # не більше 10 % складу (500 000)
    assert market.food_reserve() == 50000


def test_food_reserve_uses_projected_and_min_food():
    cfg, state, world, win, s, market = _food(prod=510, cons=462, projected=601)   # як у реальному меню
    assert market.food_reserve() == 91 * 180
    cfg["food_reserve"]["use_projected"] = False
    assert market.food_reserve() == 0                       # зараз Ферма встигає
    cfg["food_reserve"]["min"] = 20000
    assert market.food_reserve() == 20000


def test_food_stale_rates_ignored():
    cfg, state, world, win, s, market = _food(age_min=200)
    assert market.food_reserve() == 0
    cfg["food_reserve"]["min"] = 7000
    assert market.food_reserve() == 7000


def test_food_task_buys_up_to_reserve():
    cfg, state, world, win, s, market = _food(prod=510, cons=462, projected=601, food=2000)
    asyncio.run(FoodTask(s, cfg, state, market).run_once())
    assert world.res["food"] >= 91 * 180
    assert state["stats"]["food_bought"] > 0 and "Ринок" in s.opened


def test_food_task_nothing_when_enough():
    cfg, state, world, win, s, market = _food(food=300000)
    asyncio.run(FoodTask(s, cfg, state, market).run_once())
    assert s.opened == []


def test_food_task_does_not_overflow_storage():
    cfg, state, world, win, s, market = _food(food=2000)
    world.res["gold"] = 20000                               # склад: 20000 + 2000 + 2000 = 24000
    world.res["storage_cap"] = 24000                        # повний
    s._sync()
    cfg["food_reserve"]["min"] = 50000
    cfg["food_reserve"]["max_share"] = 1
    asyncio.run(FoodTask(s, cfg, state, market).run_once())
    assert s.opened == []                                   # місця немає — не купуємо, щоб не згоріло
    world.res["storage_cap"] = 40000                        # тепер вільно 16 000
    s._sync()
    asyncio.run(FoodTask(s, cfg, state, market).run_once())
    assert world.res["gold"] + world.res["food"] + world.res["materials"] <= 40000


def test_food_task_limited_by_gold():
    cfg, state, world, win, s, market = _food(gold=1000, food=0)
    asyncio.run(FoodTask(s, cfg, state, market).run_once())
    assert 0 < world.res["food"] <= 1000 * 15.8 and world.res["gold"] >= 0


def test_spending_keeps_food_reserve():
    """Найм/внесок, що їсть їжу, докуповує стільки, щоб запас після нього лишився."""
    cfg, state, world, win, s, market = _food(food=8000)
    cfg["food_reserve"]["min"] = 10000
    state["food_rates"] = {}
    assert market.deficits({"food": 5000}) == {"food": 7000}
    assert market.deficits({"gold": 100, "materials": 10}) == {}     # дія без їжі — запас не чіпає
    assert asyncio.run(market.ensure({"food": 5000}, keep_gold=0))
    assert world.res["food"] >= 15000


# --- охорона караванів має перевагу над армією -------------------------------------------

def test_guard_hiring_runs_right_before_army():
    from grinder.app import TASK_NAMES, task_ready
    assert TASK_NAMES.index("guard_hiring") < TASK_NAMES.index("army")
    tasks = {"guard_hiring": 1, "army": 1}
    next_at = {"guard_hiring": 1000.0, "army": 0.0}
    assert task_ready("guard_hiring", tasks, next_at, set(), now=10)     # армії час → охороні теж
    assert not task_ready("army", tasks, next_at, set(), now=10)         # без охорони в проході — ні
    assert task_ready("army", tasks, next_at, {"guard_hiring"}, now=10)
    assert not task_ready("guard_hiring", tasks, {"guard_hiring": 1000.0, "army": 500.0}, set(), now=10)
    assert task_ready("army", {"army": 1}, {"army": 0.0}, set(), now=10)  # охорону вимкнено


def test_guard_short_on_gold_holds_army():
    task, cfg, state, world, win, s, market = _army()
    state["reinforce_waiting"] = ["Шведський драгун/Карабінер 268/400"]
    asyncio.run(task.run_once())
    assert win["Казарми"].hired == 0 and state["army_waiting"]          # армія чекає, академія теж
    state["reinforce_waiting"] = []
    asyncio.run(task.run_once())
    assert win["Казарми"].hired == 66


def test_config_new_format_and_old_format_error(tmp_path):
    import pytest
    from grinder.config import ConfigError, load_config
    p = tmp_path / "c.yaml"
    p.write_text("reserve_gold: 30000\narmy:\n  minimum: {Фузилер: 500}\n"
                 "fleet:\n  ships:\n    - {building: Верф, ship: Бриг, target: 30}\n", encoding="utf-8")
    cfg = load_config(p)
    assert cfg["reserve_gold"] == 30000 and cfg["army"]["minimum"] == {"Фузилер": 500}
    assert cfg["caravans"]["guard_size"] == 300 and "speedup" in cfg["never_click"]
    p.write_text("caravan:\n  enabled: true\n", encoding="utf-8")       # формат до v38
    with pytest.raises(ConfigError, match="старого формату"):
        load_config(p)
    p.write_text("caravans:\n  max_at_onse: 3\n", encoding="utf-8")     # опечатка — не мовчки
    with pytest.raises(ConfigError, match="caravans.max_at_onse"):
        load_config(p)


# --- прохід найму: один захід у будівлю на всіх її юнітів (v32) ------------------------------

class FakeMultiHire:
    """Будівля з кількома юнітами: головний екран → список → екран юніта (з «⬅️ Назад» до списку)."""
    def __init__(self, world, kind, units, room=500):
        self.w, self.kind, self.units, self.room, self.screen = world, kind, units, room, "main"
        self.hired = {name: 0 for _, name, _ in units}

    def _queue(self):
        return f"📜 Черга: {500 - self.room}/500"

    def view(self):
        p = f"window_{self.kind}"
        if self.screen == "main":
            return View(500, f"Будівля\n{self._queue()}", buttons=[Btn("📜 Найняти", f"{p}_hire".encode())])
        if self.screen == "list":
            btns = []
            for code, name, price in self.units:
                label = " ".join(f"{e} {price[k]}" for k, e in (("gold", "💰"), ("food", "🍗"), ("materials", "🪵"))
                                 if k in price)
                btns.append(Btn(f"{name} ({label})", f"{p}_hire_{code}".encode()))
            return View(500, f"Список\n{self._queue()}", buttons=btns + [Btn("⬅️ Назад", f"{p}_main".encode())])
        code, name, price = next(u for u in self.units if u[0] == self.screen)
        btns = [Btn(f"+{n} {name}", f"{p}_hire_{code}_{n}".encode()) for n in (1, 5, 10, 20, 50) if n <= self.room]
        if self.room:
            btns.append(Btn(f"+Max x{self.room}", f"{p}_hire_{code}_{self.room}".encode()))
        return View(500, f"📯 {name}\n{self._queue()}", buttons=btns + [Btn("⬅️ Назад", f"{p}_hire".encode())])

    def press(self, d):
        tail = d.split("_hire", 1)[1] if "_hire" in d else None
        if d.endswith("_main"):
            self.screen = "main"
        elif tail == "":
            self.screen = "list"
        elif tail.count("_") == 1:
            self.screen = tail[1:]
        else:
            _, code, n = tail.split("_")
            n = int(n)
            name, price = next((nm, pr) for c, nm, pr in self.units if c == code)
            for k, v in price.items():
                self.w.res[k] -= v * n
            self.hired[name] += n
            self.room -= n


CRB = ("crb", "Карабінер", {"gold": 150})
FSL = ("fsl", "Фузилер", {"gold": 80})
SWP = ("swp", "Швейцарський пікінер", {"gold": 100})
SDR = ("sdr", "Шведський драгун", {"gold": 100, "food": 100, "materials": 60})


def _army_multi(gold=500000, food=200000, materials=200000, minimum=None, prices=None):
    from grinder.tasks.army import ArmyTask

    def wins(w):
        return {"Ринок": FakeMarket(w), "Шинок": FakeMultiHire(w, "tavern", [CRB, FSL, SWP]),
                "Стайні": FakeMultiHire(w, "stables", [HKP, SDR])}
    cfg, state, world, win, s, market = setup(wins, gold=gold, food=food, materials=materials)
    cfg["army"]["minimum"] = minimum
    if prices:
        state["prices"].update(prices)

    async def go_section(section, fresh=False, want_info=False):
        return View(9, S["army"]["text"])          # Хакапелітів 125, Шведських драгунів 263, решти з тесту 0
    s.go_section = go_section
    return ArmyTask(s, cfg, state, market), cfg, state, world, win, s, market


def test_army_one_visit_per_building():
    """Скарга 30.11: для кожного рядка army окремо заходив у будівлю."""
    task, cfg, state, world, win, s, market = _army_multi(minimum={
        "Карабінер": 30, "Хакапеліт": 145, "Фузилер": 60, "Швейцарський пікінер": 10})
    asyncio.run(task.run_once())
    assert win["Шинок"].hired == {"Карабінер": 30, "Фузилер": 60, "Швейцарський пікінер": 10}
    assert win["Стайні"].hired["Хакапеліт"] == 20
    assert s.opened.count("Шинок") == 1 and s.opened.count("Стайні") == 1
    assert state["army_waiting"] == [] and state["army_blocked"] == []


def test_army_plan_keeps_priority_when_gold_short():
    """Золота на Карабінерів і Хакапелітів, але не на Фузилерів: хоча в Шинок заходимо раніше
    за Стайні, Фузилери (нижчий пріоритет) не з'їдають золото Хакапелітів."""
    task, cfg, state, world, win, s, market = _army_multi(
        gold=45000 + 30 * 150 + 20 * 88, minimum={"Карабінер": 30, "Хакапеліт": 145, "Фузилер": 40},
        prices={"unit:карабінер": {"gold": 150}, "unit:хакапеліт": {"gold": 88, "food": 88, "materials": 48},
                "unit:фузилер": {"gold": 80}})
    asyncio.run(task.run_once())
    assert win["Шинок"].hired["Карабінер"] == 30 and win["Шинок"].hired["Фузилер"] == 0
    assert win["Стайні"].hired["Хакапеліт"] == 20
    assert state["army_waiting"] == ["Фузилер 0/40"]
    assert world.res["gold"] >= 45000


def test_army_buys_resources_once_per_building():
    task, cfg, state, world, win, s, market = _army_multi(
        food=0, materials=0, minimum={"Хакапеліт": 175, "Шведський драгун": 313},
        prices={"unit:хакапеліт": {"gold": 88, "food": 88, "materials": 48},
                "unit:шведський драгун": {"gold": 100, "food": 100, "materials": 60}})
    asyncio.run(task.run_once())
    assert win["Стайні"].hired == {"Хакапеліт": 50, "Шведський драгун": 50}
    # зайшли (місце в черзі), докупили все одним походом, повернулись — і більше не виходили
    assert [n for n in s.opened if n == "Стайні"] == ["Стайні", "Стайні"]
    first_back = s.opened.index("Стайні", 1)
    assert "Ринок" not in s.opened[first_back:]


# --- флот за ціллю (fleet): реєстр + уся черга до цілі ------------------------------------

def test_parse_fleet_registry_pages():
    assert parse.fleet_registry(S["fleet_registry_p1"]["text"]) == {"бриг": 5}
    assert parse.fleet_registry(S["fleet_registry_p2"]["text"]) == {"бриг": 1, "лінійний корабель": 2}
    assert parse.fleet_registry(S["naval_registry"]["text"]) == {"бриг": 1}
    assert parse.fleet_registry(S["yard"]["text"]) is None
    assert parse.shipyard_counts(S["drydock_building"]["text"]) == {"building": (2, 2), "queue": (0, 18)}


class FakeRegistry:
    """«📜 Морський реєстр» як у botctl 02.12: по 5 кораблів, «▶️» — наступна сторінка."""
    ICON = {"Бриг": "🚤", "Лінійний корабель": "🚢"}

    def __init__(self, ships: dict[str, int], broken=False):
        self.list = [n for n, k in ships.items() for _ in range(k)]
        self.page, self.broken = 0, broken

    def view(self):
        if self.broken:
            return View(720, "⚓ Флот\n📋 Ваші кораблі\nУ порту: 8")
        chunk = self.list[self.page * 5:(self.page + 1) * 5]
        body = "\n\n".join(f"{self.ICON[n]} {n} #{i + 1}\n❤️ 100/100 HP\nУ порту" for i, n in enumerate(chunk))
        text = f"📜 Морський реєстр\n➖➖➖\n📋 Ваші кораблі\n{body}\n➖➖➖\n📖 Оберіть клас корабля"
        btns = []
        if self.page > 0:
            btns.append(Btn("◀️", f"window_shiplog_registry:{self.page - 1}".encode()))
        if (self.page + 1) * 5 < len(self.list):
            btns.append(Btn("▶️", f"window_shiplog_registry:{self.page + 1}".encode()))
        return View(720, text, buttons=btns + [Btn("Бриг", f"window_shiplog_class:heavy:{self.page}".encode()),
                                               Btn("❌ Закрити", b"window_shiplog_close")])

    def on_open(self):
        self.page = 0

    def press(self, d):
        if d.startswith("window_shiplog_registry:"):
            self.page = int(d.split(":")[1])


FLEET = [{"building": "Верф", "ship": "Бриг", "target": 30},
         {"building": "Сухий док", "ship": "Лінійний корабель", "target": 15}]


def _fleet_goal(built=None, yard=(3, 0), dock=(2, 0), broken=False, **kw):
    from grinder.tasks.fleet import FleetTask
    built = {"Бриг": 6, "Лінійний корабель": 2} if built is None else built

    def wins(w):
        return {"Ринок": FakeMarket(w), "Верф": FakeYard(w, building=yard[0], queue=yard[1]),
                "Сухий док": FakeDock(w, ships=("Бойовий галеон", "Фрегат", "Лінійний корабель"), slots=(2, 18),
                                      building=dock[0], queue=dock[1]),
                "Морський реєстр": FakeRegistry(built, broken)}
    kw.setdefault("materials", 10_000_000)
    cfg, state, world, win, s, market = setup(wins, **kw)
    cfg["fleet"].update(enabled=True, ships=copy.deepcopy(FLEET))
    cfg["reserve_gold"] = 0
    return FleetTask(s, cfg, state, market), cfg, state, world, win, s, market


def test_fleet_goal_fills_whole_queue_up_to_target():
    """Зайве золото — у черги (02.12): замовляє, поки є місце в черзі й ціль не досягнута."""
    task, cfg, state, world, win, s, market = _fleet_goal(gold=10_000_000)
    cfg["fleet"]["max_per_run"] = 50
    asyncio.run(task.run_once())
    assert (win["Сухий док"].building, win["Сухий док"].queue) == (2, 11)    # 2 готових + 13 = ціль 15
    assert (win["Верф"].building, win["Верф"].queue) == (3, 12)              # черга Верфі повна (12/12)
    assert s.opened.count("Морський реєстр") == 1                         # реєстр — раз за захід
    asyncio.run(task.run_once())                                          # ціль/місце є — нічого не дозамовляє
    assert win["Сухий док"].queue == 11 and win["Верф"].queue == 12


def test_fleet_goal_max_per_run_limits_one_pass():
    task, cfg, state, world, win, s, market = _fleet_goal(gold=10_000_000)
    asyncio.run(task.run_once())
    assert win["Сухий док"].queue == 4 and win["Верф"].queue == 4


def test_fleet_goal_stops_at_total_fleet():
    """Готових 13 лінкорів + 2 будуються = 15 — більше не замовляти; бригів 30 — теж."""
    task, cfg, state, world, win, s, market = _fleet_goal(built={"Бриг": 30, "Лінійний корабель": 13},
                                                          gold=1_000_000, yard=(0, 0))
    asyncio.run(task.run_once())
    assert win["Сухий док"].queue == 0 and win["Верф"].building == 0
    assert world.clicks.count("window_shiplog_registry:1") == 1 and not any("_y:" in c for c in world.clicks)


def test_fleet_goal_last_ships_only_up_to_target():
    task, cfg, state, world, win, s, market = _fleet_goal(built={"Бриг": 29, "Лінійний корабель": 12},
                                                          gold=1_000_000, yard=(0, 0))
    asyncio.run(task.run_once())
    assert win["Сухий док"].queue == 1 and win["Верф"].building == 1     # 12+2+1 = 15, 29+1 = 30


def test_fleet_goal_free_build_slots_before_queues():
    """Лінкори будуються, а Верф простоює: золото спершу на вільні місця Верфі, не в чергу лінкорів."""
    task, cfg, state, world, win, s, market = _fleet_goal(gold=35000, yard=(1, 0), dock=(2, 0))
    cfg["fleet"]["ships"] = list(reversed(cfg["fleet"]["ships"]))      # навіть якщо Сухий док перший
    asyncio.run(task.run_once())
    assert (win["Верф"].building, win["Верф"].queue) == (3, 0)
    assert win["Сухий док"].queue == 0 and world.res["gold"] == 5000


def test_fleet_goal_free_slot_short_on_gold_holds_queues():
    """Місце в Сухому доці вільне, а на лінкор золота нема — бриги в чергу не замовляються."""
    task, cfg, state, world, win, s, market = _fleet_goal(gold=40000, yard=(3, 0), dock=(1, 0))
    asyncio.run(task.run_once())
    assert win["Верф"].queue == 0 and win["Сухий док"].building == 1
    assert state["shipyard_waiting"] == ["Лінійний корабель 1/13"]
    assert state["shipyard_free_slots"]["сухий док"] == 1
    # наступного разу Сухий док відомо недоступний — не заходимо, але черги й далі чекають
    s.opened.clear()
    asyncio.run(task.run_once())
    assert "Сухий док" not in s.opened and win["Верф"].queue == 0


SHIP_PRICES = {"ship:сухий док": {"gold": 50000, "materials": 150000},
               "ship:верф": {"gold": 15000, "materials": 60000}}


def test_fleet_goal_line_ship_queue_before_brig_queue():
    """Місця зайняті: у черги спершу запас лінкорів (стільки, скільки місць будівництва), і поки на нього
    бракує золота, бриги в чергу не замовляються. Запас лінкорів є — тоді запас бригів (03.12)."""
    task, cfg, state, world, win, s, market = _fleet_goal(gold=45000)
    state["prices"] = copy.deepcopy(SHIP_PRICES)
    asyncio.run(task.run_once())
    assert win["Верф"].queue == 0 and win["Сухий док"].queue == 0 and world.res["gold"] == 45000
    assert state["shipyard_waiting"] == ["Лінійний корабель 2/4"]     # зайшли глянути — чекає золота
    s.opened.clear()
    asyncio.run(task.run_once())                    # тепер відомо, що чекає, — не заходимо
    assert "Сухий док" not in s.opened and win["Верф"].queue == 0
    world.res["gold"] = 120000
    asyncio.run(task.run_once())
    # 2 лінкори = запас доку (2 будуються + 2 у черзі); решта золота — на запас бригів (1 з 3)
    assert win["Сухий док"].queue == 2 and win["Верф"].queue == 1 and world.res["gold"] == 5000
    assert state["shipyard_waiting"] == ["Бриг 4/6"]


def test_fleet_goal_brig_reserve_before_more_line_ships():
    """Запас лінкорів у черзі вже є (2 будуються + 2 у черзі) — далі запас бригів, а вже потім
    наступні лінкори в чергу."""
    task, cfg, state, world, win, s, market = _fleet_goal(gold=50000, dock=(2, 2))
    state["prices"] = copy.deepcopy(SHIP_PRICES)
    cfg["fleet"]["max_per_run"] = 50
    asyncio.run(task.run_once())
    assert win["Сухий док"].queue == 2 and win["Верф"].queue == 3 and world.res["gold"] == 5000
    assert state["shipyard_waiting"] == ["Лінійний корабель 4/13"]
    market.res["gold"] = world.res["gold"] = 50000  # обидва запаси повні — зайве золото знову в лінкори
    asyncio.run(task.run_once())
    assert win["Сухий док"].queue == 3 and win["Верф"].queue == 3


def test_fleet_goal_line_ship_target_reached_does_not_hold_brig_queue():
    """Сухий док 4/4 (11 готових + 4 = ціль 15), на лінкор золота нема — бриги в чергу замовляються; а коли
    ціль знову з'являється (лінкор добудувався) — заходимо, бачимо й знову тримаємо черги бригів."""
    task, cfg, state, world, win, s, market = _fleet_goal(gold=1_000_000, dock=(2, 2),
                                                          built={"Бриг": 6, "Лінійний корабель": 11})
    state["prices"] = copy.deepcopy(SHIP_PRICES)
    cfg["fleet"]["max_per_run"] = 1
    asyncio.run(task.run_once())                 # Верф 3/0 → 1 бриг у черзі; док на цілі
    assert win["Верф"].queue == 1 and state["shipyard_waiting"] == []
    world.res["gold"] = 40000
    asyncio.run(task.run_once())
    assert win["Верф"].queue == 2                 # док на цілі — не тримає бриги
    win["Сухий док"].queue = 1                    # лінкор добудувався: 2 будуються + 1 у черзі < 4
    state["shipyard_reserve_full"]["сухий док"] = "2026-12-01T07:50:00"   # час звільнення місця минув
    world.res["gold"] = 40000
    asyncio.run(task.run_once())
    assert win["Верф"].queue == 2
    assert state["shipyard_waiting"] == ["Лінійний корабель 3/4"]


def test_fleet_goal_free_brig_slot_filled_while_line_ship_saves():
    task, cfg, state, world, win, s, market = _fleet_goal(gold=45000, yard=(2, 0))
    state["prices"] = copy.deepcopy(SHIP_PRICES)
    asyncio.run(task.run_once())
    assert (win["Верф"].building, win["Верф"].queue) == (3, 0) and world.res["gold"] == 30000


def test_storage_overflow_message_not_hire_queue():
    from grinder.parse import storage_overflow_msg
    assert storage_overflow_msg("⚠️ Склад переповнений!")
    assert storage_overflow_msg("📦💨 Склади переповнені! Втрачено: 38 💰, 430 🍗, 414 🪵")
    assert not storage_overflow_msg("📜 Черга: 200/200\n⚠️ Черга найму переповнена (200/200). Покращіть будівлю")


def test_fleet_goal_registry_unreadable_orders_nothing():
    task, cfg, state, world, win, s, market = _fleet_goal(gold=1_000_000, yard=(0, 0), dock=(0, 0), broken=True)
    asyncio.run(task.run_once())
    assert win["Верф"].building == 0 and win["Сухий док"].building == 0
    assert "Верф" not in s.opened


# --- орда: auto-режим караванів, охорона комплектами, черговість золота ----------------------------

def test_horde_intercept_switches_auto_to_safe_once():
    from grinder.tasks.horde import caravan_mode, is_horde_intercept, on_horde, set_mode
    from grinder.tasks.safe_caravan import safe_reserve
    assert is_horde_intercept(S["horde_intercept"]["text"])
    assert not is_horde_intercept(S["caravan_attacked"]["text"])      # звичайний напад — байдуже
    assert not is_horde_intercept(S["horde_defeat"]["text"])
    cfg, state = copy.deepcopy(DEFAULTS), copy.deepcopy(DEFAULT_STATE)
    cfg["caravans"]["mode"] = "auto"
    assert caravan_mode(cfg, state) == "large" and safe_reserve(cfg, state) is None
    assert on_horde(cfg, state) is True and caravan_mode(cfg, state) == "safe"
    assert safe_reserve(cfg, state) is not None                        # запас для безпечних — діє
    assert on_horde(cfg, state) is False and state["horde"]["count"] == 2
    assert "Знову великі" in set_mode(cfg, state, "large") and caravan_mode(cfg, state) == "large"
    set_mode(cfg, state, "safe")
    assert caravan_mode(cfg, state) == "safe"
    cfg["caravans"]["horde_hold_hours"] = 12                            # через 12 год без орди — знову великі
    state["horde"]["at"] = "2026-01-01T00:00:00"
    assert caravan_mode(cfg, state) == "large"


def test_horde_ignored_when_mode_is_fixed():
    from grinder.tasks.horde import caravan_mode, on_horde, set_mode
    cfg, state = copy.deepcopy(DEFAULTS), copy.deepcopy(DEFAULT_STATE)
    cfg["caravans"]["mode"] = "large"
    assert on_horde(cfg, state) is False and caravan_mode(cfg, state) == "large"
    assert "не auto" in set_mode(cfg, state, "safe")


GUARD = [{"count": 100, "units": ["Кірасир", "Хакапеліт"], "hire": "Хакапеліт"},
         {"count": 200, "units": ["Шведський драгун", "Карабінер"], "hire": "Шведський драгун"}]


def _guard(max_sets=3, **kw):
    from grinder.tasks.guard_hiring import GuardHiringTask

    def wins(w):
        return {"Ринок": FakeMarket(w), "Стайні": FakeHire(w, "stables", room=160)}
    kw.setdefault("food", 100000)
    kw.setdefault("materials", 100000)
    cfg, state, world, win, s, market = setup(wins, **kw)
    cfg["guard_hiring"].update(set=copy.deepcopy(GUARD), max_sets=max_sets)
    cfg["caravans"]["mode"] = "auto"

    async def go_section(section, fresh=False, want_info=False):
        s.opened.append("section:" + section)
        return View(9, S["army"]["text"])     # кірасирів 81 + хакапелітів 125; шв. драгунів 263, карабінерів 0
    s.go_section = go_section
    return GuardHiringTask(s, cfg, state, market), cfg, state, world, win, s, market


def test_guard_sets_hire_only_up_to_next_set():
    """Комплект = 100 важких + 200 легких. Є 2 важких і 1 легкий → комплектів 1; наймаємо лише до 2-го."""
    task, cfg, state, world, win, s, market = _guard(gold=200000)
    asyncio.run(task.run_once())
    assert win["Стайні"].hired == 400 - 263                       # шв. драгуни до 2 × 200
    assert state["guard_sets"]["sets"] == 1 and state["reinforce_waiting"] == []


def test_guard_sets_count_escort_and_stop_at_limit():
    task, cfg, state, world, win, s, market = _guard(max_sets=2, gold=200000)
    state["caravans_out"] = [{"sent_at": "2099-01-01T00:00:00", "gold": 45000, "multiplier": 1.7,
                              "guard": {"Шведський драгун": 200, "Кірасир": 100}}]
    asyncio.run(task.run_once())                                    # 3 важких + 2 легких = 2 комплекти
    assert win["Стайні"].hired == 0 and state["guard_sets"] == {"sets": 2, "limit": 2, "have": [306, 463]}


def test_guard_sets_idle_in_safe_mode():
    task, cfg, state, world, win, s, market = _guard(gold=200000)
    state["horde"] = {"safe": True, "at": "2099-01-01T00:00:00"}
    state["reinforce_waiting"] = ["щось старе"]
    asyncio.run(task.run_once())
    assert s.opened == [] and state["reinforce_waiting"] == []


def test_guard_sets_short_on_gold_holds_shipyard_then_army_waits_for_ships():
    from grinder.tasks.army import ArmyTask
    task, cfg, state, world, win, s, market = _guard(gold=45500)    # понад запас 45 000 — лише 500
    asyncio.run(task.run_once())
    assert win["Стайні"].hired == 5 and state["reinforce_waiting"] == ["Шведський драгун/Карабінер 268/400"]
    # флот чекає охорону
    cfg["fleet"].update(enabled=True, ships=[{"building": "Верф", "ship": "Бриг", "target": 30}])
    yard = FakeYard(world)
    s.windows["Верф"] = yard
    from grinder.tasks.fleet import FleetTask
    s.opened.clear()
    asyncio.run(FleetTask(s, cfg, state, market).run_once())
    assert s.opened == [] and yard.building == 0
    # армія чекає флот (флоту бракує золота), навіть коли охорона вже не чекає
    state["reinforce_waiting"] = []
    state["shipyard_waiting"] = ["Бриг 0/3"]
    cfg["army"]["minimum"] = {"Шведський гренадер": 900}
    asyncio.run(ArmyTask(s, cfg, state, market).run_once())
    assert s.opened == [] and state["army_waiting"] == ["після флоту: Бриг 0/3"]
