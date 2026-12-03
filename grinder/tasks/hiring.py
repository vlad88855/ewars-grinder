"""Спільна логіка найму (охорона караванів, мінімальна армія).

Будівля → «📜 Найняти» → юніт → кнопки +1/+5/+10/+20/+50/+Max xN (одразу ставлять у чергу).
Перед наймом: обмеження черги (Max xN), ціни найманців (×), запас золота, докупівля їжі/матеріалів.

Прохід найму (v32): спершу `Planner` розподіляє золото понад запас між записами в порядку пріоритету
(за запам'ятаними цінами), потім `group_jobs` групує записи за будівлями, і в кожну будівлю гріндер
заходить один раз: ресурси на всю будівлю докуповує одним походом на ринок (`prebuy`), а між юнітами
ходить через «⬅️ Назад» на екрані юніта, не відкриваючи будівлю заново.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .. import parse
from ..session import UnexpectedState
from ..util import norm

log = logging.getLogger("grinder")


@dataclass
class Job:
    """Один юніт до найму в проході. need=None — скільки треба, видно лише на екрані юніта."""
    unit: str
    building: str
    need: int | None
    refs: list = field(default_factory=list)     # записи завдання, з яких зібрано цей юніт


class Planner:
    """Розподіл золота понад запас між записами в порядку пріоритету (за запам'ятаними цінами)."""

    def __init__(self, market, state: dict, keep: int):
        self.market, self.state, self.keep = market, state, keep
        self.committed: dict[str, int] = {}

    def _fits(self, price: dict, n: int) -> bool:
        need = dict(self.committed)
        for k, v in price.items():
            need[k] = need.get(k, 0) + v * n
        return self.market.can_afford(need, self.keep)

    def take(self, unit: str, need: int | None) -> int | None:
        """Скільки з `need` можна найняти після вищих за пріоритетом (0 — не вистачить і на одного).
        Ціни ще не бачили або золото невідоме — віддаємо все (перевірить сам найм)."""
        price = (self.state.get("prices") or {}).get(f"unit:{norm(unit)}")
        if self.market.res.get("gold") is None:
            return need
        if not price:
            spare = self.market.spare_gold(self.keep)
            return 0 if spare is not None and spare <= 0 else need
        lo, hi = 0, need if need is not None else 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self._fits(price, mid):
                lo = mid
            else:
                hi = mid - 1
        if need is None:
            return None if lo else 0
        for k, v in price.items():
            self.committed[k] = self.committed.get(k, 0) + v * lo
        return lo


def group_jobs(jobs: list[Job]) -> list[tuple[str, list[Job]]]:
    """Будівлі — у порядку першого запису; у будівлі — юніти в порядку пріоритету (однакові злиті)."""
    groups: dict[str, list[Job]] = {}
    for j in jobs:
        g = groups.setdefault(j.building, [])
        same = next((x for x in g if norm(x.unit) == norm(j.unit)), None)
        if same is None:
            g.append(j)
        else:
            same.need = None if same.need is None or j.need is None else same.need + j.need
            same.refs += j.refs
    return list(groups.items())

# Хто де наймається (за логами гри). Новий юніт — дописати сюди
UNIT_BUILDING = {
    "шведський драгун": "Стайні", "хакапеліт": "Стайні",
    "кірасир": "Шинок", "карабінер": "Шинок", "гренадер раннього строю": "Шинок",
    "фузилер": "Шинок", "швейцарський пікінер": "Шинок",
    "шведський гренадер": "Казарми", "шведська гвардія": "Казарми", "шведський пікінер": "Казарми",
    "шведська легка артилерія": "Гарматна ливарня", "шведська важка артилерія": "Гарматна ливарня",
}


def building_for(unit: str) -> str | None:
    return UNIT_BUILDING.get(norm(unit))


class Hirer:
    def __init__(self, session, state: dict, market):
        self.s = session
        self.state = state
        self.market = market
        # чому останній найм дав менше, ніж треба: ok | gold | queue | price | missing
        # (академія чекає лише на «gold» — забиту чергу чи дорожнечу золото не виправить)
        self.last_reason = "ok"
        self.reset()

    def reset(self) -> None:
        """Забути відкрите вікно (його закрили або пішли на ринок)."""
        self._at: str | None = None       # будівля, вікно якої зараз відкрите
        self._view = None                 # останній екран у ній (список найму або екран юніта)
        self._full: set[str] = set()      # будівлі з повною чергою в цьому проході

    def _keep_view(self, building: str, w) -> None:
        self._at, self._view = building, w

    async def _hire_list(self, building: str):
        """Список найму будівлі: з відкритого екрана юніта — «⬅️ Назад», інакше — відкрити будівлю."""
        w = self._view if self._at == building else None
        if w is not None and not parse.hire_list(w):
            back = w.find(data_re=r"_hire$")
            try:
                w = (await self.s.click(w, back))[0] if back else None
            except UnexpectedState as e:
                log.debug("%s: «Назад» не спрацював (%s) — відкриваю будівлю знову", building, e)
                w = None
        if w is None or not parse.hire_list(w):
            self.reset()
            w = await self.s.open_window(building)
            if parse.queue_full(w.text):
                return w
            if not parse.hire_list(w):   # вікно могло відкритись одразу на списку найму
                w, _ = await self.s.click(w, w.find(data_re=r"_hire$"))
        self._keep_view(building, w)
        return w

    async def room(self, building: str) -> int | None:
        """Скільки місця в черзі будівлі (з рядка «📜 Черга: a/b»); заходить у будівлю."""
        w = await self._hire_list(building)
        q = parse.hire_queue(w.text)
        if parse.queue_full(w.text) or (q and q[0] >= q[1]):
            log.info("%s: черга найму повна%s", building, f" ({q[0]}/{q[1]})" if q else "")
            self._full.add(building)
            return 0
        return (q[1] - q[0]) if q else None

    async def prebuy(self, building: str, jobs: list[Job], keep: int) -> None:
        """Їжа й матеріали на всю будівлю — одним походом на ринок (не більше, ніж влізе в чергу)."""
        room = await self.room(building)
        if room == 0:
            return
        total: dict[str, int] = {}
        left = room if room is not None else 10 ** 9
        for j in jobs:
            price = (self.state.get("prices") or {}).get(f"unit:{norm(j.unit)}")
            n = min(j.need or 0, left)
            if not price or n <= 0:
                continue
            left -= n
            for k, v in price.items():
                total[k] = total.get(k, 0) + v * n
        if not self.market.deficits(total):
            return
        n_res = {k: v for k, v in total.items() if k != "gold"}
        affordable = self.market.can_afford(total, keep)
        if not affordable:
            return          # на все не вистачить — кожен юніт докупить своє сам, скільки зможе
        await self.s.close_window()
        self.reset()
        log.info("🏪 %s: докуповую під найм усієї будівлі %s", building, n_res)
        await self.market.ensure(total, keep, allow_peak=True)

    async def _open_unit(self, building: str, unit: str):
        if building in self._full:
            self.last_reason = "queue"
            return None, None
        w = await self._hire_list(building)
        if parse.queue_full(w.text):
            log.info("%s: черга найму повна", building)
            self._full.add(building)
            self.last_reason = "queue"
            return None, None
        units = parse.hire_list(w)
        if norm(unit) not in units:
            log.warning("%s: немає юніта «%s» у списку найму (є: %s)", building, unit,
                        ", ".join(u[0] for u in units.values()) or "—")
            self.last_reason = "missing"
            return None, None
        name, code, price, btn = units[norm(unit)]
        self.market.remember_price(f"unit:{norm(unit)}", price)
        w, _ = await self.s.click(w, btn)
        self._keep_view(building, w)
        return w, price

    def _affordable(self, price: dict, n: int, keep: int) -> int:
        """Скільки з n юнітів можна оплатити (з докупівлею їжі/матеріалів) понад запас золота."""
        lo, hi = 0, n
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self.market.can_afford({k: v * mid for k, v in price.items()}, keep):
                lo = mid
            else:
                hi = mid - 1
        return lo

    async def hire(self, building: str, unit: str, need_fn, keep: int,
                   max_price_multiplier: float | None = None) -> int:
        """need_fn(view_екрана_юніта) -> скільки потрібно. Повертає, скільки найнято.
        Причину недобору пише в self.last_reason."""
        self.last_reason = "ok"
        if self.market.known_unaffordable(f"unit:{norm(unit)}", keep):
            log.debug("💰 %s: золота %s при запасі %d — навіть не заходжу в «%s»",
                     unit, self.market.res.get("gold"), keep, building)
            self.last_reason = "gold"
            return 0
        w, price = await self._open_unit(building, unit)
        if w is None:
            return 0
        need = need_fn(w)
        if need <= 0:
            return 0
        full_need = need
        mult = parse.price_multiplier(w.text)
        if mult and max_price_multiplier and mult > float(max_price_multiplier):
            log.info("💸 %s: ціна ×%.2f вища за ліміт ×%.2f — чекаю", unit, mult, max_price_multiplier)
            self.last_reason = "price"
            return 0
        plus, mx = parse.hire_options(w)
        q = parse.hire_queue(w.text)
        room = (q[1] - q[0]) if q else None      # справжнє місце в черзі — з рядка «📜 Черга: a/b»
        short_of_resources = False
        if not mx and not plus:
            if parse.not_enough(w.text) and (room is None or room > 0):
                # кнопок немає, бо бракує ресурсів (напр. їжі), а не місця — докупимо на ринку
                short_of_resources = True
                log.info("🪖 %s: «Недостатньо ресурсів» при вільній черзі %s — спробую докупити",
                         unit, f"{q[0]}/{q[1]}" if q else "?")
            else:
                self.last_reason = "queue"       # кнопок немає і черга справді заповнена
                return 0
        # «+Max xN» у грі враховує й поточні ресурси, тому обмежуємо саме чергою,
        # а Max — лише якщо рядка черги немає
        if room is not None:
            need = min(need, room)
        elif mx:
            need = min(need, mx[0])
        queue_limited = need < full_need
        want = need
        need = self._affordable(price, need, keep) if price else need
        gold_limited = need < want
        if need <= 0:
            log.info("💰 %s: не вистачає золота навіть на 1 (ціна %s, запас %d)", unit, price, keep)
            self.last_reason = "gold"
            return 0
        if need < want:
            log.info("💰 %s: вистачає лише на %d з %d", unit, need, want)

        res_need = {k: v * need for k, v in price.items()}
        if self.market.deficits(res_need):
            await self.s.close_window()
            self.reset()
            # куплене одразу йде на найм, тож короткий пік складу допустимий
            if not await self.market.ensure(res_need, keep, allow_peak=True):
                self.last_reason = "gold"
                return 0
            w, price = await self._open_unit(building, unit)
            if w is None:
                return 0

        hired, left = 0, need
        for _ in range(20):
            plus, mx = parse.hire_options(w)
            opts = dict(plus)
            if mx:
                opts[mx[0]] = mx[1]
            fit = sorted(n for n in opts if n <= left)
            if not fit:
                break
            n = fit[-1]
            btn = opts[n]
            cost = parse.button_gold(btn) or price.get("gold", 0) * n
            gold = self.state["resources"].get("gold")
            if gold is not None and gold - cost < keep:
                log.info("💰 %s: найм %d коштує %d, лишилось би менше %d — зупиняюсь", unit, n, cost, keep)
                gold_limited = True
                break
            seq0 = self.market.seq()
            w, alert = await self.s.click(w, btn, commit=True)
            self._keep_view(building, w)
            if self.s.dry_run:
                log.info("[DRY] найняв би %d × %s (%d золота)", n, unit, cost)
                break
            if alert and "недостатньо" in alert.lower():
                gold_limited = True
                break
            hired += n
            left -= n
            self.market.spend(seq0, {k: (cost if k == "gold" else v * n) for k, v in price.items()})
            if parse.queue_full(w.text):
                queue_limited = True
                self._full.add(building)
                break
        if hired < full_need and self.last_reason == "ok":
            if gold_limited or (short_of_resources and hired == 0):
                self.last_reason = "gold"
            else:
                self.last_reason = "queue" if queue_limited else "ok"
        if hired:
            log.info("🪖 Найняв %d × %s у «%s» (потрібно було %d)", hired, unit, building, want)
            self.state["stats"]["hired"] = self.state["stats"].get("hired", 0) + hired
        return hired
