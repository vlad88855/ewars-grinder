"""Склад: їжа й матеріали — у вузьких діапазонах, усе інше місце — під золото.

Склад спільний (золото + їжа + матеріали). Ферма й Мануфактура доливають його безперервно; коли він
повний, золото, що повертає караван (+77k), згорає (25 % надлишку кожні ~7 хв), а з порожньою
кишенею навіть новий караван не відправиш. Тому:

- `food`, `materials`: тримаються в діапазоні [нижня, верхня]. Перевищили верхню межу —
  продаємо до нижньої (гістерезис: не бігаємо на ринок через кожні 300 одиниць).
- Нижню межу їжі підіймає запас їжі з розділу `food_reserve` (дефіцит × години), якщо він більший.
- Коли щось будується чи наймається, бракуюче докуповує `Market.ensure` прямо перед витратою, у
  тому самому кроці завдання, — тож склад цьому не заважає («правило на час покупки вимкнене»
  само собою: StorageTask ніколи не працює посеред чужої покупки).
- Додатково: місце під повернення караванів у дорозі (`keep_free` + сума × множник) і аварійний
  продаж, коли жоден караван не в дорозі, а золота не вистачає на вантаж (`sell_for_caravan`).
  Нижче нижньої межі не продаємо ніколи.

Курси продажу (бачили 2026-11-30): ~18.5 їжі й ~22.3 матеріалів за 1 💰.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta

from ..session import UnexpectedState
from ..util import rnd

log = logging.getLogger("grinder")

NAMES = {"food": "їжі", "materials": "матеріалів"}
RATES = {"food": 18.5, "materials": 22.3}       # скільки віддаємо за 1 💰 при продажу (бачили 2026-11-30)
SELL_ORDER = ("food", "materials")              # їжа — вигідніший курс


def pending_returns(state: dict, max_age_min: float = 180) -> int:
    """Скільки золота привезуть каравани в дорозі (старі записи — ймовірно, фантоми — не рахуємо)."""
    limit = datetime.now() - timedelta(minutes=max_age_min)
    total = 0
    for rec in state.get("caravans_out") or []:
        try:
            if datetime.fromisoformat(rec["sent_at"]) < limit:
                continue
        except (KeyError, TypeError, ValueError):
            pass
        total += int(rec.get("expected") or round(int(rec.get("gold", 0)) * float(rec.get("multiplier", 1))))
    return total


class StorageTask:
    def __init__(self, session, cfg: dict, state: dict, market):
        self.s = session
        self.c = cfg["storage"]
        self.cc = cfg["caravans"]
        self.state = state
        self.market = market

    def _later(self) -> float:
        return rnd(self.c["every_min"]) * 60

    def _pending(self) -> int:
        return pending_returns(self.state, float(self.cc.get("stale_after_min", 180)))

    def target_free(self) -> int:
        return int(self.c["keep_free"]) + self._pending()

    def range(self, resource: str) -> tuple[int, int | None]:
        """(нижня, верхня) межа; верхня None — без межі (продаємо лише під місце/на караван)."""
        r = self.c.get(resource)
        low, high = (int(r[0]), int(r[1])) if r else (0, None)
        if resource == "food":
            low = max(low, self.market.food_reserve())
            if high is not None:
                high = max(high, low)
        return low, high

    def sellable(self, resource: str) -> int:
        have = int(self.market.res.get(resource) or 0)
        return max(0, have - self.range(resource)[0])

    def over_range(self, resource: str) -> int:
        """Скільки продати, бо перевищено верхню межу (до нижньої); 0 — у межах."""
        have = int(self.market.res.get(resource) or 0)
        low, high = self.range(resource)
        return have - low if high is not None and have > high else 0

    def gold_short(self) -> int:
        """Скільки золота бракує на караван, коли жоден не в дорозі (інакше золото більше нізвідки)."""
        if not self.c.get("sell_for_caravan", True) or not self.cc.get("enabled"):
            return 0
        if self._pending():
            return 0
        gold = self.market.res.get("gold")
        if gold is None:
            return 0
        need = min(int(self.cc.get("min_gold", 30000)), int(self.cc.get("min_gold_idle", 9100)))
        return max(0, need - int(gold))

    async def run_once(self) -> float:
        res = self.market.res
        st, cap = res.get("storage"), res.get("storage_cap")
        if st is None or not cap:
            return self._later()
        order = SELL_ORDER
        free = int(cap) - int(st)
        target = min(self.target_free(), int(cap) // 2)    # більше половини складу не звільняємо
        short = target - free                               # бракує місця
        min_sell = int(self.c.get("min_sell", 2000))
        if short < min_sell:
            short = 0
        over = {r: self.over_range(r) for r in order}       # понад верхню межу діапазону
        gold_short = self.gold_short()                      # бракує золота на караван
        if gold_short > 0:
            # продавати «на караван» є сенс, лише якщо цього справді вистачить — інакше чекаємо шахту
            could = sum(self.sellable(r) / RATES[r] for r in order)
            if could < gold_short:
                log.info("🆘 Жоден караван не в дорозі, на караван бракує %d золота, а все зайве дасть лише "
                         "~%d — поки не продаю, чекаю шахту", gold_short, could)
                gold_short = 0
            else:
                log.info("🆘 Жоден караван не в дорозі, а золота %s — на караван бракує %d: продаю зайве",
                         res.get("gold"), gold_short)
        if not short and gold_short <= 0 and not any(over.values()):
            return self._later()
        if short:
            log.info("📦 Склад %d/%d: вільно %d, треба %d (під каравани в дорозі й виробництво) — продаю зайве",
                     st, cap, free, target)
        try:
            for resource in order:
                can = self.sellable(resource)
                if can < 10:
                    continue
                # продаючи X, звільняємо X − X/курс (золото теж лежить на складі) і отримуємо X/курс
                amount = 0.0
                if over[resource]:
                    low, high = self.range(resource)
                    log.info("📦 %s %d > %d — продаю до %d", NAMES[resource].capitalize(),
                             res.get(resource), high, low)
                    amount = over[resource]
                if short > 0:
                    amount = max(amount, math.ceil(short / (1 - 1 / RATES[resource]) / 1000) * 1000)
                if gold_short > 0:
                    amount = max(amount, math.ceil(gold_short * RATES[resource] * 1.02 / 1000) * 1000)
                amount = min(int(amount), can)
                if amount < 10:
                    continue
                gold = await self.market.sell(resource, amount)
                if gold is None:
                    break
                short -= amount - gold
                gold_short -= gold
        except UnexpectedState as e:
            log.warning("🏪 Продаж не вдався: %s", e)
        finally:
            await self.s.close_window(force=True)
        if short > min_sell or gold_short > 0:
            log.info("📦 Більше продавати нічого (нижче нижніх меж не продаю: їжа %d, матеріали %d) — "
                     "бракує ще %d місця, %d золота", self.range("food")[0], self.range("materials")[0],
                     max(0, short), max(0, gold_short))
        return self._later()
