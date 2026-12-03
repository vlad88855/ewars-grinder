"""Симуляція вікна «Чумацький двір» (кнопки й callback_data як у реальному лозі)
і прогін CaravanTask від реролу до відправки."""
import asyncio
import copy
import uuid

from grinder.config import DEFAULTS
from grinder.state import DEFAULT_STATE
from grinder.tasks.caravan import CaravanTask
from grinder.view import Btn, View

UNITS = {"crs": ("Кірасир", 124), "sdr": ("Шведський драгун", 160),
         "hkp": ("Хакапеліт", 1), "sgr": ("Шведський гренадер", 341)}


class FakeCsary:
    def __init__(self, mults, units=UNITS, gold=120000, used=0, stay_on_unit=True, large=True):
        self.large = large
        self.mults = list(mults)
        self.units = {k: [n, c] for k, (n, c) in units.items()}
        self.gold, self.used = gold, used
        self.stay_on_unit = stay_on_unit
        self.screen, self.uid, self.mult = "main", None, None
        self.guard, self.load, self.unit = {}, 9100, None
        self.launched = None
        self.clicks = []

    def b(self, text, suffix):
        return Btn(text, f"window_csary_{self.uid}_{suffix}".encode())

    def view(self):
        sc = self.screen
        if sc in ("main", "sent"):
            text = (f"✅ Караван вирушив із вантажем у {self.load} золота!\n" if sc == "sent" else "")
            text += f"🐪 Чумацький двір — Рівень 9\n📦 Місця для караванів: {self.used}/9"
            btns = [Btn("🐪 Відправити караван", b"window_csary_send"),
                    Btn("❌ Закрити", b"window_csary_close")]
        elif sc == "regions":
            text, btns = "🗺️ Оберіть торговий регіон", [
                Btn("🕌 Левантійські порти", b"window_csary_region_Levantine")]
        elif sc == "types":
            text = "🐫 Оберіть тип каравану"
            btns = [Btn("🛡️ Безпечний караван (×1.15–1.30)", b"window_csary_type_safe_Levantine")]
            if self.large:
                btns.append(Btn("💰 Великий караван", b"window_csary_type_large_Levantine"))
            btns.append(Btn("⬅️ Назад", b"window_csary_send"))
        elif sc == "confirm":
            text = "⚠️ Караван недостатньо захищений!"
            btns = [self.b("⚠️ Відправити", f"lc_{int(self.mult*100)}"), self.b("⬅️ Назад", "main")]
        else:
            total = sum(self.guard.values())
            lines = "".join(f"🐎 {self.units[k][0]} x{n}\n" for k, n in self.guard.items())
            text = (f"💰 Великий караван\n🗺️ Регіон: 🕌 Левантійські порти | множник прибутку: ×{self.mult:.2f}\n"
                    f"Вантаж: {self.load} золота\nСолдати: {total}/300\n"
                    + (f"🛡️ Охорона:\n{lines}➖➖➖\n" if lines else "")
                    + "⏳ Подорож туди й назад: 60 хв (🏇 Швидка)")
            if sc == "large":
                btns = [self.b("💰 Вказати суму", "gold"), self.b("🛡️ Обрати охорону", "units"),
                        self.b("⚔️ Відправити караван", f"launch_{int(self.mult*100)}"),
                        self.b("❌ Скасувати похід", "cancel")]
            elif sc == "units":
                btns = [self.b(f"{n} ({c - self.guard.get(k, 0)})", f"add_{k}")
                        for k, (n, c) in self.units.items() if c - self.guard.get(k, 0) > 0]
                btns += [self.b("⬅️ Назад", "main")]
            elif sc == "unit":
                left = self.units[self.unit][1] - self.guard.get(self.unit, 0)
                btns = ([self.b(f"+{k}", f"add_{self.unit}_{k}") for k in (1, 5, 10, 20, 50)] +
                        [self.b("+All", f"add_{self.unit}_all")]) if left > 0 else []
                btns += [self.b("⬅️ Назад", "units")]
            elif sc == "gold":
                btns = [self.b("+Max", "gadd_max"), self.b("+10000", "gadd_10000"), self.b("⬅️ Назад", "main")]
        return View(100, text, buttons=btns)

    def press(self, data: str):
        self.clicks.append(data)
        sc = self.screen
        if data == "window_csary_send":
            self.screen = "regions"
        elif data == "window_csary_region_Levantine":
            self.screen = "types"
        elif data == "window_csary_type_large_Levantine":
            self.uid, self.mult = str(uuid.uuid4()), self.mults.pop(0)
            self.screen, self.guard, self.load = "large", {}, 9100
        else:
            suffix = data.split(f"window_csary_{self.uid}_", 1)[1]
            if suffix == "cancel":
                self.screen = "main"
            elif suffix == "main":
                self.screen = "large"
            elif suffix == "units":
                self.screen = "units"
            elif suffix == "gold":
                self.screen = "gold"
            elif suffix == "gadd_max":
                self.load = min(45000, self.gold)
            elif suffix.startswith("launch_") or suffix.startswith("lc_"):
                if suffix.startswith("launch_") and sum(self.guard.values()) < 300:
                    self.screen = "confirm"
                else:
                    self.launched = {"mult": self.mult, "guard": dict(self.guard), "load": self.load}
                    self.used += 1
                    self.screen = "sent"
            elif suffix.startswith("add_"):
                parts = suffix.split("_")
                if len(parts) == 2:
                    self.unit, self.screen = parts[1], "unit"
                else:
                    code, k = parts[1], parts[2]
                    left = self.units[code][1] - self.guard.get(code, 0)
                    n = left if k == "all" else min(int(k), left)
                    self.guard[code] = self.guard.get(code, 0) + n
                    if not self.stay_on_unit:
                        self.screen = "units"
            else:
                raise AssertionError(f"невідома кнопка {data} на екрані {sc}")


class FakeSession:
    def __init__(self, fake, dry_run=False):
        self.fake, self.dry_run = fake, dry_run
        self.window_open = False

    async def open_window(self, name):
        self.window_open = True
        self.fake.screen = "main"
        return self.fake.view()

    async def close_window(self, force=False):
        self.window_open = False

    async def click(self, view, btn, commit=False):
        assert btn is not None, f"кнопку не знайдено на екрані {self.fake.screen}"
        if commit and self.dry_run:
            return view, None
        self.fake.press(btn.ds)
        return self.fake.view(), None


def make(mults, dry=False, **kw):
    cfg = copy.deepcopy(DEFAULTS)
    # базові числа тестів: один караван за раз, охорона «150 Кірасирів + 150 Шв. драгунів»
    cfg["caravans"].update(max_rerolls=5, max_at_once=1, stagger_min=[3, 8], guard=[
        {"name": "кіннота", "first": {"Кірасир": 150, "Шведський драгун": 150},
         "then": ["Кірасир", "Карабінер", "Хакапеліт", "Шведський драгун", "Драгун", "Козак", "Сипах"]}])
    state = copy.deepcopy(DEFAULT_STATE)
    fake = FakeCsary(mults, **kw)
    task = CaravanTask(FakeSession(fake, dry), cfg, state)
    return task, fake, state


def test_reroll_guard_and_send():
    task, fake, state = make([1.46, 1.59, 1.72])
    delay = asyncio.run(task.run_once())
    assert fake.launched == {"mult": 1.72, "guard": {"crs": 124, "sdr": 160, "hkp": 1}, "load": 45000}
    assert state["stats"]["rerolls"] == 2 and state["stats"]["sent"] == 1
    assert state["caravans_out"][0]["guard"] == {"Кірасир": 124, "Шведський драгун": 160, "Хакапеліт": 1}
    assert state["caravans_out"][0]["travel_min"] is None or state["caravans_out"][0]["travel_min"] == 60
    assert 3 * 60 <= delay <= 8 * 60
    assert not task.s.window_open
    # охорона додавалась кнопками: +All для повних загонів
    assert any(c.endswith("_add_crs_all") for c in fake.clicks)
    assert not any("speedup" in c for c in fake.clicks)


def test_units_screen_returns_to_list():
    task, fake, state = make([1.75], stay_on_unit=False)
    asyncio.run(task.run_once())
    assert fake.launched["guard"] == {"crs": 124, "sdr": 160, "hkp": 1}


def test_low_multiplier_waits():
    task, fake, state = make([1.41] * 6)
    asyncio.run(task.run_once())
    assert fake.launched is None and fake.screen == "main"
    assert state["stats"]["rerolls"] == 5


def test_dry_run_does_not_launch():
    task, fake, state = make([1.71], dry=True)
    asyncio.run(task.run_once())
    assert fake.launched is None and state["stats"]["sent"] == 0
    assert fake.screen == "main"  # чернетку каравану скасовано


def test_not_enough_cavalry():
    task, fake, state = make([1.41, 1.42, 1.73], units={"crs": ("Кірасир", 40), "sgr": ("Шведський гренадер", 341)})
    delay = asyncio.run(task.run_once())
    assert fake.launched is None and fake.screen == "main"
    # жодного реролу: охорону перевірено одразу на першому екрані
    assert sum(c.endswith("type_large_Levantine") for c in fake.clicks) == 1
    assert state["stats"]["rerolls"] == 0 and delay >= 25 * 60


def test_no_guard_with_large_caravan_out_frees_reserve():
    """Охорони нема, але великий караван у дорозі — запас золота іншим не тримаємо (він привезе)."""
    units = {"crs": ("Кірасир", 40), "sgr": ("Шведський гренадер", 341)}
    task, fake, state = make([1.73], units=units)
    asyncio.run(task.run_once())
    assert not state["caravans_full"]                       # у дорозі нічого — запас потрібен
    task, fake, state = make([1.73, 1.73], units=units, used=1)
    task.c["max_at_once"] = 7
    state["caravans_out"] = [{"gold": 9000, "safe": True}]
    asyncio.run(task.run_once())
    assert not state["caravans_full"]                       # безпечний караван 45k не привезе
    state["caravans_out"].append({"gold": 45000, "multiplier": 1.7, "expected": 76500})
    asyncio.run(task.run_once())
    assert state["caravans_full"] and fake.launched is None


def test_slots_full():
    task, fake, state = make([1.73], used=1)
    asyncio.run(task.run_once())
    assert fake.clicks == []


def test_second_caravan_uses_remaining_cavalry():
    units = {"crs": ("Кірасир", 300), "sdr": ("Шведський драгун", 300)}
    task, fake, state = make([1.72, 1.71], units=units)
    task.c["max_at_once"] = 2
    asyncio.run(task.run_once())
    for code, n in fake.launched["guard"].items():   # охорона першого каравану пішла з дому
        fake.units[code][1] -= n
    fake.launched = None
    asyncio.run(task.run_once())
    assert fake.launched["guard"] == {"crs": 150, "sdr": 150} and fake.used == 2
    asyncio.run(task.run_once())                     # третій — ліміт max_at_once
    assert fake.used == 2


def test_low_gold_skips_without_clicking():
    task, fake, state = make([1.75])
    state["resources"]["gold"] = 8000
    delay = asyncio.run(task.run_once())
    assert fake.clicks == [] and fake.launched is None and delay >= 10 * 60


def test_large_caravan_not_offered_is_not_an_error():
    """Лог 02:29: на екрані типу немає «Великий караван» — раніше це була помилка (3 поспіль → стоп)."""
    task, fake, state = make([1.75], large=False)
    delay = asyncio.run(task.run_once())                       # без винятку
    assert fake.launched is None and delay >= 10 * 60
    assert not any("type_large" in c for c in fake.clicks)


def test_infantry_caravan_when_cavalry_short():
    units = {"crs": ("Кірасир", 40), "sdr": ("Шведський драгун", 60),
             "egr": ("Гренадер раннього строю", 130), "sgr": ("Шведський гренадер", 341)}
    task, fake, state = make([1.72], units=units)
    task.c["guard"] = [
        {"name": "кіннота", "then": ["Кірасир", "Шведський драгун"]},
        {"name": "піхота", "first": {"Гренадер раннього строю": 150}, "then": ["Шведський гренадер"]},
    ]
    asyncio.run(task.run_once())
    assert fake.launched["guard"] == {"egr": 130, "sgr": 170}          # до 300
    rec = state["caravans_out"][0]
    assert rec["guard_set"] == "піхота" and "Кірасир" not in rec["guard"]


