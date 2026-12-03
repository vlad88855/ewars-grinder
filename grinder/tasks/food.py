"""Запас їжі: тримати щонайменше на `food_reserve.hours` годин дефіциту (або `food_reserve.min`).

Дефіцит = споживання − виробництво з блоку «🌾 Огляд їжі» головного меню (гріндер бачить його щоразу,
коли повертається на головну; з `use_projected` береться «Після найму в черзі», якщо воно більше).
Приклад: їдять 2 000/хв, Ферма дає 500/хв → дефіцит 1 500/хв × 3 год = 270 000 їжі (але не більше
`max_share` складу). Якщо їжі менше — докуповує на ринку, не переповнюючи склад.

Решта витрат (найм, покращення, академія) через Market.deficits цей запас теж не чіпають:
якщо дія їсть їжу, ринок докуповує стільки, щоб після неї запас лишився.
"""
from __future__ import annotations

import logging
import math

from ..util import rnd

log = logging.getLogger("grinder")


class FoodTask:
    def __init__(self, session, cfg: dict, state: dict, market):
        self.s = session
        self.c = cfg["food_reserve"]
        self.mc = cfg["market"]
        self.state = state
        self.market = market

    def _later(self) -> float:
        return rnd(self.c["every_min"]) * 60

    async def run_once(self) -> float:
        res = self.market.res
        reserve = self.market.food_reserve()
        food = res.get("food")
        if not reserve or food is None:
            return self._later()
        short = reserve - int(food)
        if short <= 0:
            return self._later()
        deficit = self.market.food_deficit_per_min()
        why = (f"дефіцит {deficit}/хв × {self.c['hours']} год" if deficit else f"мінімум {self.c['min']}")
        if not self.mc.get("buy_missing", True):
            log.info("🍗 Їжі %d, треба %d (%s), але ринок вимкнено", food, reserve, why)
            return self._later()

        amount = short + int(self.mc.get("buffer", 0))
        # не переповнювати склад: надлишок понад місткість згорає по 25 % кожні ~7 хв
        st, cap = res.get("storage"), res.get("storage_cap")
        if st is not None and cap:
            amount = min(amount, int(cap) - int(st))
        # скільки дозволяє золото (запас на караван тут не тримаємо: голод б'є по моралі)
        spare = self.market.spare_gold(0)
        if spare is not None:
            rate = self.market._rates()["food"]
            amount = min(amount, int(spare * rate / 1.05))
        amount = int(math.floor(amount / 10) * 10)
        if amount < 10:
            no_room = st is not None and cap and cap - st < 10
            log.info("🍗 Їжі %d, треба %d (%s) — бракує %s, чекаю", food, reserve, why,
                     "місця на складі" if no_room else "золота")
            return self._later()

        log.info("🍗 Їжі %d, треба тримати %d (%s) — докуповую %d", food, reserve, why, amount)
        try:
            got = await self.market.buy("food", amount)
        finally:
            try:
                await self.s.close_window(force=True)
            except Exception as e:
                log.debug("Не вдалося закрити вікно: %s", e)
        if got is not None and not self.s.dry_run:
            st_ = self.state["stats"]
            st_["food_bought"] = st_.get("food_bought", 0) + amount
        return self._later()
