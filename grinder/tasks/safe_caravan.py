"""Безпечні каравани (caravans.mode: safe, або auto після перехоплення ордою): без охорони, їх не
можна перехопити.

Маршрути (екрани гри 01.12.2026, «🛡️ Безпечний караван»): вантаж ≤ 20 % великого каравану,
час ×3, без охорони.

    маршрут      вантаж  повний час  множник
    Baltic        3000     30 хв    ×1.08–1.15
    Danube        6000     60 хв    ×1.10–1.20
    Levantine     9000    120 хв    ×1.15–1.30
    Barbary      12000    240 хв    ×1.20–1.40
    EastIndia    15000    360 хв    ×1.30–1.50

Як вибирається маршрут. Кожен маршрут дає на одне місце rate = вантаж × (множник − 1) / час
(золота за годину) і тримає в дорозі «вантаж» золота. Обмеження два: місця (10) і золото.
- Золота мало — важить прибуток на вкладене золото: Балтика (×1.14 за 30 хв ≈ 28 %/год).
- Золота вдосталь (≥ 9 000 на кожне вільне місце) — важить прибуток на місце: Левант
  (≈ 1 280/год проти Берберського 1 140 і Ост-Індії 1 190 — довгі маршрути гірші на місце).
- Між ними — суміш двох сусідніх маршрутів (так виходить з лінійної задачі: оптимум лежить на
  верхній опуклій оболонці точок (вантаж, rate)). Маршрути під оболонкою не беруться.
Правило вибору для чергового каравану: найбільший маршрут r з оболонки, для якого
вільне_золото ≥ вантаж(r) + (вільних_місць − 1) × вантаж(попереднього на оболонці);
так решті місць лишається золото хоча б на менший маршрут.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from .. import parse
from ..session import UnexpectedState
from ..state import now_iso
from .horde import caravan_mode

log = logging.getLogger("grinder")

UUID = r"[0-9a-f\-]{36}"

# регіон: (максимальний вантаж, повний час у хв, множник від, до, назва в грі)
SAFE_ROUTES = {
    "Baltic": (3000, 30, 1.08, 1.15, "Балтійський ринок"),
    "Danube": (6000, 60, 1.10, 1.20, "Дунайські факторії"),
    "Levantine": (9000, 120, 1.15, 1.30, "Левантійські порти"),
    "Barbary": (12000, 240, 1.20, 1.40, "Берберський берег"),
    "EastIndia": (15000, 360, 1.30, 1.50, "Ост-Індські компанії"),
}


@dataclass
class Route:
    region: str
    cap: int
    minutes: int
    lo: float
    hi: float
    target: float           # ролимо множник до цього

    @property
    def expected(self) -> float:
        """Середній множник, якщо ролити до target (рівномірно між target і hi)."""
        t = min(max(self.target, self.lo), self.hi)
        return (t + self.hi) / 2

    @property
    def rate(self) -> float:
        """Золота за годину з одного місця при повному вантажі."""
        return self.cap * (self.expected - 1) / self.minutes * 60


def routes_from_cfg(c: dict) -> list[Route]:
    """caravans.safe_routes -> маршрути."""
    out = []
    for region, target in (c.get("safe_routes") or {}).items():
        if region not in SAFE_ROUTES:
            raise ValueError(f"caravans.safe_routes: невідомий регіон «{region}» "
                             f"(є: {', '.join(SAFE_ROUTES)})")
        cap, minutes, lo, hi, _ = SAFE_ROUTES[region]
        out.append(Route(region, cap, minutes, lo, hi, float(target if target else lo)))
    return out


def hull(routes: list[Route]) -> list[Route]:
    """Верхня опукла оболонка точок (вантаж, rate) з початку координат, за зростанням вантажу.
    Маршрут під оболонкою не вигідний ні при якому співвідношенні золота й місць."""
    pts = sorted(routes, key=lambda r: (r.cap, -r.rate))
    out: list[Route] = []
    for r in pts:
        if out and r.cap == out[-1].cap:
            continue
        if out and r.rate <= out[-1].rate:
            continue                      # більше золота, а заробляє не більше — ніколи не краще
        while out:
            x0, y0 = (out[-2].cap, out[-2].rate) if len(out) > 1 else (0, 0.0)
            x1, y1 = out[-1].cap, out[-1].rate
            # out[-1] під відрізком (x0,y0)-(r) — викидаємо
            if (y1 - y0) * (r.cap - x0) <= (r.rate - y0) * (x1 - x0):
                out.pop()
            else:
                break
        out.append(r)
    return out


def pick(useful: list[Route], free_gold: int, free_slots: int, min_gold: int) -> tuple[Route, int] | None:
    """Маршрут і вантаж для чергового каравану або None (золота замало)."""
    if not useful or free_slots <= 0 or free_gold < min_gold:
        return None
    for i in range(len(useful) - 1, -1, -1):
        r = useful[i]
        lower = useful[i - 1].cap if i > 0 else 0
        if free_gold >= r.cap + (free_slots - 1) * lower:
            return r, r.cap
    first = useful[0]
    return first, min(first.cap, free_gold // 100 * 100)


def safe_reserve(cfg: dict, state: dict) -> int | None:
    """Запас золота для інших завдань (найм, флот, покращення…) у безпечному режимі.

    Каравани мають крутити safe_capital золота (типово «auto» = місця × найбільший вигідний вантаж,
    10 × 9 000 = 90 000 на Левант). Інші завдання тримають лише те, чого бракує до capital з
    урахуванням золота в дорозі: усі місця на Леванті — запас 0, увесь прибуток іде на витрати;
    каравани ще дрібні — золото лишається на більші маршрути. None — режим не safe (як було)."""
    c = cfg.get("caravans") or {}
    if not c.get("enabled", True) or caravan_mode(cfg, state) != "safe":
        return None
    want = c.get("safe_capital", "auto")
    if str(want).lower() == "auto":
        useful = hull(routes_from_cfg(c))
        slots = int(c.get("safe_max_at_once") or state.get("caravan_slots") or 10)
        capital = slots * (useful[-1].cap if useful else 0)
    else:
        capital = int(want or 0)
        if capital <= 0:
            return None
    invested = state.get("caravans_invested")
    if invested is None:
        invested = sum(int(r.get("gold") or 0) for r in state.get("caravans_out") or [])
    return max(0, capital - int(invested))


def invested_on_screen(text: str) -> int:
    """Сума «💰 Інвестовано: N золота» усіх караванів у дорозі (зокрема відправлених вручну)."""
    return sum(int(v) for v in re.findall(r"Інвестовано:\s*(\d+)", text))


def min_left_minutes(text: str) -> int | None:
    """Найменше «⏳ Залишилось: ~N хв» серед караванів на головному екрані двору."""
    vals = [int(m) for m in re.findall(r"Залишилось:\s*~\s*(\d+)\s*хв", text)]
    return min(vals) if vals else None


class SafeCaravans:
    """Викликається з CaravanTask у безпечному режимі. Вікно двору вже відкрите."""

    def __init__(self, task):
        self.t = task
        self.s = task.s
        self.c = task.c
        self.state = task.state
        self.useful = hull(routes_from_cfg(self.c))
        if not self.useful:
            raise ValueError("caravans.safe_routes порожній — нема куди слати безпечні каравани")

    async def run(self, w) -> float:
        t = self.t
        self.state["caravans_full"] = False      # запас інших завдань не відпускаємо
        w = await t._to_main(w)
        slots = parse.caravan_slots(w.text)
        if not slots:
            raise UnexpectedState("Не бачу кількості місць у Чумацькому дворі")
        used, total = slots
        t._reconcile(used)
        limit = min(total, int(self.c.get("safe_max_at_once") or total))   # без охорони — усі місця
        self.state["caravan_slots"] = limit
        # двір показує каравани сторінками (по 4, далі «➡️») — беремо більше з екрана й власних записів
        mine = sum(int(r.get("gold") or 0) for r in self.state.get("caravans_out") or [] if r.get("safe"))
        shown = len(re.findall(r"Інвестовано:", w.text))
        on_screen = invested_on_screen(w.text)
        if shown and used > shown:                    # решта на інших сторінках — у середньому як ці
            on_screen = on_screen * used // shown
        self.state["caravans_invested"] = max(on_screen, mine)
        sent_now = 0
        while used < limit and sent_now < int(self.c.get("safe_max_per_run", 10)):
            gold = self.state.get("resources", {}).get("gold")
            choice = pick(self.useful, max(0, int(gold or 0)), limit - used, int(self.c.get("safe_min_gold", 1000)))
            if choice is None:
                log.info("🛡️ Безпечні каравани: золота %s — замало, в дорозі %d/%d", gold, used, limit)
                break
            route, amount = choice
            w, ok = await self._send(w, route, amount, used)
            if not ok:
                break
            used += 1
            sent_now += 1
        left = min_left_minutes(w.text)
        if used >= limit:
            log.info("🛡️ Безпечні каравани: зайнято %d/%d місць, у дорозі %d золота; запас для інших завдань %s",
                 used, limit, self.state.get("caravans_invested") or 0, safe_reserve(self.t.cfg, self.state))
        if left is not None and used > 0:
            # прокинутись, коли повернеться найближчий (повернення ще й будить подією)
            return max(60.0, min((left + 1) * 60, t._minutes("check_every_min")))
        return t._minutes("check_every_min")

    async def _open_safe(self, w, region: str):
        type_re = rf"(?i)^window_csary_type_safe_{region}$"
        region_re = rf"(?i)^window_csary_region_{region}$"
        if not w.find(data_re=region_re) and not w.find(data_re=type_re):
            w, _ = await self.s.click(w, w.find(data="window_csary_send"))
        if not w.find(data_re=type_re):
            w, _ = await self.s.click(w, w.find(data_re=region_re))
        btn = w.find(data_re=type_re)
        if btn is None:
            raise UnexpectedState(f"Немає кнопки безпечного каравану ({region}): "
                                  + (", ".join(b.text for b in w.buttons) or w.short()))
        w, _ = await self.s.click(w, btn)
        if "множник прибутку" not in w.text or "не може бути перехоплений" not in w.text:
            raise UnexpectedState("Не відкрився екран безпечного каравану")
        return w

    async def _set_amount(self, w, amount: int, cap: int):
        w, _ = await self.s.click(w, w.find(data_re=rf"window_csary_{UUID}_gold$"))
        have = parse.my_gold(w.text)
        if have is not None:
            amount = min(amount, have // 100 * 100)
        if amount >= cap:
            w, _ = await self.s.click(w, w.find(data_re=r"_gadd_max$"))
        else:
            for _ in range(25):
                cur = (parse.safe_cargo(w.text) or (0, 0))[0]
                diff = amount - cur
                steps = [s for s in (10000, 5000, 1000, 500, 100) if s <= diff]
                if not steps:
                    break
                btn = w.find(data_re=rf"_gadd_{steps[0]}$")
                if btn is None:
                    break
                w, _ = await self.s.click(w, btn)
        load = (parse.safe_cargo(w.text) or (0, 0))[0]
        w, _ = await self.s.click(w, w.find(data_re=rf"window_csary_{UUID}_main$"))
        return w, load

    async def _send(self, w, route: Route, amount: int, used: int):
        t = self.t
        max_rerolls = int(self.c.get("safe_max_rerolls", 12))
        mult = None
        for attempt in range(max_rerolls + 1):
            w = await self._open_safe(w, route.region)
            mult = parse.multiplier(w.text)
            if mult is None:
                raise UnexpectedState("Не бачу множника на екрані безпечного каравану")
            if mult >= route.target - 1e-9 or attempt == max_rerolls:
                break
            self.state["stats"]["rerolls"] += 1
            w = await t._cancel(w)
        minutes = parse.safe_minutes(w.text) or route.minutes
        w, load = await self._set_amount(w, amount, route.cap)
        min_gold = int(self.c.get("safe_min_gold", 1000))
        if load < min_gold:
            log.info("🛡️ У безпечний караван лягає лише %d золота (мінімум %d) — не відправляю", load, min_gold)
            w = await t._cancel(w)
            return w, False
        label = f"{SAFE_ROUTES[route.region][4]}: {load} золота × {mult:.2f} ({minutes} хв)"
        if self.s.dry_run:
            log.info("[DRY] відправив би безпечний караван — %s", label)
            w = await t._cancel(w)
            return w, False
        w, alert = await self.s.click(w, w.find(data_re=r"_launch_\d+$"), commit=True)
        sent = parse.caravan_sent(w.text)
        after = parse.caravan_slots(w.text)
        if not sent and after and after[0] > used:
            sent = load                       # текст підтвердження ще не бачили — зараховуємо за місцями
        if not sent:
            raise UnexpectedState(f"Безпечний караван не відправився: {alert or w.short(200)}")
        self.state["caravans_out"].append({
            "sent_at": now_iso(), "region": route.region, "gold": sent, "multiplier": mult,
            "expected": round(sent * mult), "guard": {}, "travel_min": minutes, "safe": True,
        })
        self.state["stats"]["sent"] += 1
        self.state["caravans_invested"] = int(self.state.get("caravans_invested") or 0) + sent
        res = self.state.setdefault("resources", {})
        if res.get("gold") is not None:
            res["gold"] = max(0, int(res["gold"]) - sent)
        log.info("🛡️ Безпечний караван вирушив — %s", label)
        if parse.caravan_slots(w.text) is None:       # не головний екран двору (місць немає в тексті)
            w = await t._to_main(w)
        return w, True


def on_safe_returned(state: dict, info: dict) -> None:
    """«🛡️ Рейс безпечних караванів · ⚓ Балтійський ринок … Повернулися додому: k/n» —
    прибрати k найстаріших записів цього регіону (зайві добере _reconcile за двором)."""
    state["caravans_full"] = False
    st = state["stats"]
    st["returned"] += info.get("back") or 1
    if info.get("profit"):
        st["profit"] += info["profit"]
    region = next((code for code, v in SAFE_ROUTES.items() if v[4] == info.get("region")), None)
    out = state.get("caravans_out") or []
    mine = sorted((r for r in out if r.get("safe") and r.get("region") == region),
                  key=lambda r: r.get("sent_at") or "")
    for rec in mine[: info.get("back") or 1]:
        out.remove(rec)
    # вкладене повернулось додому: доставлено − прибуток (рахує й ручні каравани)
    if info.get("delivered") is not None and state.get("caravans_invested") is not None:
        back = info["delivered"] - (info.get("profit") or 0)
        state["caravans_invested"] = max(0, int(state["caravans_invested"]) - back)
