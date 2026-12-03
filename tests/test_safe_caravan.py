"""Безпечні каравани (caravan.mode: safe): екрани з реального запису 01.12.2026, вибір маршруту, прохід."""
import asyncio
import copy
import json
import uuid
from pathlib import Path

from grinder import parse
from grinder.config import DEFAULTS
from grinder.state import DEFAULT_STATE
from grinder.tasks.caravan import CaravanTask
from grinder.tasks.safe_caravan import (SAFE_ROUTES, hull, min_left_minutes, on_safe_returned, pick,
                                        routes_from_cfg)
from grinder.view import Btn, View

S = json.loads((Path(__file__).parent / "samples.json").read_text(encoding="utf-8"))


def test_parse_safe_screens():
    assert parse.multiplier(S["safe_main"]["text"]) == 1.13
    assert parse.safe_minutes(S["safe_main"]["text"]) == 30
    assert parse.my_gold(S["safe_gold"]["text"]) == 27930
    assert parse.safe_cargo(S["safe_gold"]["text"]) == (100, 3000)
    assert parse.safe_returned(S["safe_return"]["text"]) == {
        "region": "Балтійський ринок", "back": 1, "of": 1, "delivered": 3420, "profit": 420}
    assert parse.safe_returned(S["csary_main"]["text"]) is None
    assert parse.safe_returned(S["safe_exchanged"]["text"]) is None     # півдороги, золото ще не вдома
    assert parse.caravan_slots(S["csary_safe_out"]["text"]) == (3, 10)
    assert min_left_minutes(S["csary_safe_out"]["text"]) == 0
    assert "(×1.08–1.15)" in S["csary_types_safe"]["buttons"][0][0]


def _useful():
    return hull(routes_from_cfg(DEFAULTS["caravans"]))


def test_hull_drops_long_routes():
    # Берберський берег і Ост-Індія заробляють на місце менше за Левант, а золота тримають більше
    assert [r.region for r in _useful()] == ["Baltic", "Danube", "Levantine"]


def test_pick_by_gold_per_slot():
    u = _useful()
    assert pick(u, 100000, 10, 1000)[0].region == "Levantine"
    assert pick(u, 45000, 10, 1000)[0].region == "Danube"          # 6000 + 9×3000 ≤ 45000
    assert pick(u, 15000, 5, 1000)[0].region == "Baltic"           # 6000 + 4×3000 > 15000
    assert pick(u, 9000, 1, 1000)[0].region == "Levantine"         # одне місце — найбільший
    assert pick(u, 2050, 3, 1000)[1] == 2000                        # неповна Балтика, кратно 100
    assert pick(u, 500, 3, 1000) is None
    assert pick(u, 50000, 0, 1000) is None


# --- фейковий двір -------------------------------------------------------------------------

class FakeSafeYard:
    """Екрани й data — як у записі botctl 01.12 (головний → регіон → тип → безпечний → сума)."""

    def __init__(self, mults, gold=45000, used=0, total=10, sent_text=True):
        self.mults, self.gold, self.used, self.total = list(mults), gold, used, total
        self.sent_text = sent_text
        self.screen, self.uid, self.region, self.mult, self.load = "main", None, None, None, 100
        self.launched, self.last_sent = [], None

    def b(self, text, suffix):
        return Btn(text, f"window_csary_{self.uid}_{suffix}".encode())

    def view(self):
        sc = self.screen
        if sc == "main":
            text = (f"✅ Караван вирушив із вантажем у {self.last_sent} золота!\n"
                    if self.last_sent and self.sent_text else "")
            text += f"🐪 Чумацький двір — Рівень 10\n📦 Місця для караванів: {self.used}/{self.total}\n"
            text += "".join("➖➖➖\n🛡️ Цей караван не може бути перехоплений.\n⏳ Залишилось: ~25 хв\n"
                            for _ in range(self.used))
            btns = [Btn("🤝 P2P-каравани", b"window_csary_p2p_home")]
            if self.used < self.total:          # усі місця зайняті — у грі цих кнопок немає, є «➡️»
                btns += [Btn("🐪 Відправити караван", b"window_csary_send"),
                         Btn("🛡️ Відправити максимум золота безпечно", b"window_csary_bulk")]
            else:
                btns += [Btn("➡️", b"window_csary_page_1")]
            btns += [Btn("❌ Закрити", b"window_csary_close")]
        elif sc == "regions":
            text = "🗺️ Оберіть торговий регіон для каравану:"
            btns = [Btn(v[4], f"window_csary_region_{k}".encode()) for k, v in SAFE_ROUTES.items()]
        elif sc == "types":
            cap, _, lo, hi, _ = SAFE_ROUTES[self.region]
            text = f"🐫 Оберіть тип каравану\n🛡️ Безпечний караван\nМаксимальний вантаж: {cap} золота."
            btns = [Btn(f"🛡️ Безпечний караван (×{lo:.2f}–{hi:.2f})", f"window_csary_type_safe_{self.region}".encode()),
                    Btn("💰 Великий караван", f"window_csary_type_large_{self.region}".encode()),
                    Btn("⬅️ Назад", b"window_csary_send")]
        else:
            cap, minutes = SAFE_ROUTES[self.region][:2]
            text = (f"🗺️ Регіон: {SAFE_ROUTES[self.region][4]} | множник прибутку: ×{self.mult:.2f}\n"
                    f"🛡️ Цей караван не може бути перехоплений.\n"
                    f"💰 Вкладення: {self.load} золота → Повернення: {round(self.load * self.mult)} золота\n"
                    f"⏳ Повний час маршруту: {minutes} хв (×3)")
            m = int(round(self.mult * 100))
            if sc == "safe":
                btns = [self.b("💰 Вказати суму", "gold"), self.b("🗺️ Змінити регіон", "route"),
                        self.b("🛡️ Відправити максимум безпечно", f"safemax_{m}"),
                        self.b("🐪 Відправити караван", f"launch_{m}"), self.b("❌ Скасувати похід", "cancel")]
            else:
                text += f"\n💰 Ваше золото: {self.gold}\n📦 Вантаж: {self.load}/{cap} золота"
                btns = [self.b(f"+{k}", f"gadd_{k}") for k in (100, 500, 1000, 5000, 10000)]
                btns += [self.b("+Max", "gadd_max"), self.b("⬅️ Назад", "main")]
        return View(100, text, buttons=btns)

    def press(self, data: str):
        if data == "window_csary_send":
            self.screen = "regions"
        elif data.startswith("window_csary_region_"):
            self.region, self.screen = data.rsplit("_", 1)[1], "types"
        elif data.startswith("window_csary_type_safe_"):
            self.uid, self.mult = str(uuid.uuid4()), self.mults.pop(0)
            self.screen, self.load = "safe", 100
        else:
            assert "bulk" not in data and "safemax" not in data, data
            suffix = data.split(f"window_csary_{self.uid}_", 1)[1]
            cap = SAFE_ROUTES[self.region][0]
            if suffix == "cancel":
                self.screen = "main"
            elif suffix == "gold":
                self.screen = "gold"
            elif suffix == "main":
                self.screen = "safe"
            elif suffix == "gadd_max":
                self.load = min(cap, self.gold)
            elif suffix.startswith("gadd_"):
                self.load = min(cap, self.gold, self.load + int(suffix.split("_")[1]))
            elif suffix.startswith("launch_"):
                self.launched.append((self.region, self.load, self.mult))
                self.gold -= self.load
                self.used += 1
                self.last_sent = self.load
                self.screen = "main"
            else:
                raise AssertionError(f"невідома кнопка {data}")


class FakeSession:
    def __init__(self, fake, state, dry_run=False):
        self.fake, self.state, self.dry_run = fake, state, dry_run

    async def open_window(self, name):
        assert name == "Чумацький двір"
        self.fake.screen = "main"
        self.state["resources"]["gold"] = self.fake.gold
        return self.fake.view()

    async def close_window(self, force=False):
        pass

    async def click(self, view, btn, commit=False):
        assert btn is not None, f"кнопку не знайдено на екрані {self.fake.screen}"
        if btn.ds.split("_")[-2:-1] == ["launch"] or "_launch_" in btn.ds:
            assert commit, "відправка — лише commit=True"
        if commit and self.dry_run:
            return view, None
        self.fake.press(btn.ds)
        return self.fake.view(), None


def make(mults, dry=False, **kw):
    cfg = copy.deepcopy(DEFAULTS)
    cfg["caravans"]["mode"] = "safe"
    cfg["caravans"]["max_at_once"] = 7        # ліміт великих караванів безпечних не стосується
    state = copy.deepcopy(DEFAULT_STATE)
    fake = FakeSafeYard(mults, **kw)
    s = FakeSession(fake, state, dry)
    return CaravanTask(s, cfg, state), fake, state


def test_safe_fills_slots_with_optimal_mix():
    task, fake, state = make([1.20] * 20, gold=45000)
    asyncio.run(task.run_once())
    regions = [r for r, _, _ in fake.launched]
    assert regions.count("Danube") == 5 and regions.count("Baltic") == 5, regions
    assert fake.gold == 0 and fake.used == 10
    assert len(state["caravans_out"]) == 10 and all(r["safe"] for r in state["caravans_out"])
    assert state["caravans_out"][0]["travel_min"] == 60 and state["caravans_out"][0]["guard"] == {}


def test_safe_rerolls_to_target():
    # Левант: ціль 1.27; 1.16 і 1.20 — рерол, 1.29 — відправка
    task, fake, state = make([1.16, 1.20, 1.29], gold=9000, total=1)
    asyncio.run(task.run_once())
    assert fake.launched == [("Levantine", 9000, 1.29)]
    assert state["stats"]["rerolls"] == 2


def test_safe_sends_anyway_after_max_rerolls():
    task, fake, state = make([1.08] * 30, gold=3000, total=1)
    task.c["safe_max_rerolls"] = 3
    asyncio.run(task.run_once())
    assert fake.launched == [("Baltic", 3000, 1.08)]


def test_safe_partial_load():
    task, fake, state = make([1.15] * 5, gold=2400, total=3)
    asyncio.run(task.run_once())
    assert fake.launched == [("Baltic", 2400, 1.15)]


def test_safe_counts_launch_by_slots_without_confirmation_text():
    task, fake, state = make([1.15] * 3, gold=3000, total=1, sent_text=False)
    asyncio.run(task.run_once())
    assert state["caravans_out"][0]["gold"] == 3000


def test_safe_dry_run_launches_nothing():
    task, fake, state = make([1.15] * 3, dry=True, gold=3000, total=1)
    asyncio.run(task.run_once())
    assert fake.launched == [] and state["caravans_out"] == []


def test_safe_return_removes_record():
    state = copy.deepcopy(DEFAULT_STATE)
    state["caravans_out"] = [
        {"sent_at": "2026-12-01T14:00:00", "region": "Baltic", "gold": 3000, "safe": True, "guard": {}},
        {"sent_at": "2026-12-01T14:05:00", "region": "Baltic", "gold": 3000, "safe": True, "guard": {}},
        {"sent_at": "2026-12-01T13:00:00", "region": "Levantine", "gold": 45000, "guard": {"Кірасир": 100}},
    ]
    on_safe_returned(state, parse.safe_returned(S["safe_return"]["text"]))
    assert [r["sent_at"] for r in state["caravans_out"]] == ["2026-12-01T14:05:00", "2026-12-01T13:00:00"]
    assert state["stats"]["profit"] == 420


def test_reserve_tops_up_capital_then_frees_profit():
    from grinder.tasks.market import Market
    cfg = copy.deepcopy(DEFAULTS)
    cfg["caravans"]["mode"] = "safe"
    state = copy.deepcopy(DEFAULT_STATE)
    state["caravan_slots"] = 10
    m = Market(None, cfg, state)
    state["caravans_invested"] = 24000                 # 8 Балтик
    assert m.reserve() == 66000                        # 90 000 − 24 000: золото лишається на більші маршрути
    state["caravans_invested"] = 90000                 # усі на Леванті — увесь прибуток можна витрачати
    assert m.reserve() == 0
    cfg["caravans"]["safe_capital"] = 0
    assert m.reserve() == 45000                        # safe_capital: 0 — звичайний reserve_gold
    cfg["caravans"]["mode"] = "large"
    cfg["caravans"]["safe_capital"] = "auto"
    assert m.reserve() == 45000


def test_safe_run_tracks_invested_and_return_releases_it():
    task, fake, state = make([1.30] * 5, gold=9000, total=1)
    asyncio.run(task.run_once())
    assert state["caravans_invested"] == 9000 and state["caravan_slots"] == 1
    state["caravans_invested"] = 12000
    on_safe_returned(state, {"region": "Балтійський ринок", "back": 1, "of": 1, "delivered": 3420, "profit": 420})
    assert state["caravans_invested"] == 9000


def test_safe_full_yard_has_no_send_button():
    task, fake, state = make([1.20] * 3, gold=20000, used=10, total=10)
    delay = asyncio.run(task.run_once())
    assert fake.launched == [] and delay >= 60
    task, fake, state = make([1.20] * 3, gold=3000, used=9, total=10)   # десятий — і екран без кнопки
    asyncio.run(task.run_once())
    assert len(fake.launched) == 1
