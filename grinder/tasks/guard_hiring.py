"""Донайм охорони караванів комплектами (config.guard_hiring).

    set:                               # один комплект = по count з кожної групи
      - {count: 100, units: [Кірасир, Хакапеліт], hire: Хакапеліт}
      - {count: 200, units: [Шведський драгун, Карабінер], hire: Шведський драгун}

Рахуються всі `units` групи: гарнізон + черга найму (розділ «🛡️ Армія») + охорона караванів у дорозі.
Комплектів = min(група // count). Поки їх менше за max_sets, за захід наймається рівно ДО НАСТУПНОГО
комплекту (юнітами з `hire`) — під наступний караван, а не вся армія одразу. Загиблі в бою
поповнюються самі собою: їх просто немає в підрахунку. Безпечним караванам охорона не потрібна.

Поки на комплект бракує золота (state.reinforce_waiting), флот і армія золото не витрачають.
"""
from __future__ import annotations

import logging

from .. import parse
from ..config import guard_groups
from ..session import UnexpectedState
from ..util import clean_name, norm, rnd
from .hiring import Hirer, building_for
from .horde import caravan_mode

log = logging.getLogger("grinder")


def escort(state: dict) -> dict[str, int]:
    """Скільки юнітів зараз в охороні караванів у дорозі: norm(назва) -> кількість."""
    out: dict[str, int] = {}
    for rec in state.get("caravans_out", []):
        for name, n in (rec.get("guard") or {}).items():
            out[norm(name)] = out.get(norm(name), 0) + n
    return out


class GuardHiringTask:
    def __init__(self, session, cfg: dict, state: dict, market):
        self.s = session
        self.cfg = cfg
        self.c = cfg["guard_hiring"]
        self.state = state
        self.market = market
        self.hirer = Hirer(session, state, market)

    def _limit(self) -> int:
        return int(self.c.get("max_sets") or self.cfg["caravans"]["max_at_once"])

    async def run_once(self) -> float:
        delay = rnd(self.c["every_min"]) * 60
        groups = guard_groups(self.c)
        if not self.cfg["caravans"].get("enabled", True) or caravan_mode(self.cfg, self.state) != "large":
            self.state["reinforce_waiting"] = []        # безпечним караванам охорона не потрібна
            log.debug("🐎 Охорона: каравани безпечні — не наймаю")
            return delay
        limit = self._limit()
        prev = self.state.get("guard_sets") or {}
        spare = self.market.spare_gold(self.market.reserve())
        if spare is not None and spare <= 0 and prev.get("limit") == limit and prev.get("sets") is not None:
            # золота понад запас немає — без заходу в меню; чекаємо, як і минулого разу
            if prev["sets"] < limit:
                self.state["reinforce_waiting"] = [f"охорона під караван {prev['sets'] + 1}/{limit}"]
                log.info("🐎 Охорона: комплектів %d/%d, золота понад запас немає — чекаю", prev["sets"], limit)
            else:
                self.state["reinforce_waiting"] = []
            return delay
        waiting: list[str] = []
        try:
            waiting = await self._hire(groups, limit)
        finally:
            self.state["reinforce_waiting"] = waiting
            try:
                await self.s.close_window(force=True)
            except Exception as e:
                log.debug("Не вдалося закрити вікно: %s", e)
        if waiting:
            log.info("🐎 Охорона чекає золота: %s — флот і армія поки не витрачають", ", ".join(waiting))
        return delay

    async def _hire(self, groups: list[dict], limit: int) -> list[str]:
        self.hirer.reset()
        info = await self.s.go_section("Армія", fresh=True, want_info=True)
        counts = parse.army_counts(info.text) if info else None
        if counts is None:
            raise UnexpectedState("Не бачу складу армії в розділі «Армія»")
        for k, n in escort(self.state).items():
            counts[k] = counts.get(k, 0) + n
        have = [sum(counts.get(norm(u), 0) for u in g["units"]) for g in groups]
        sets = min((h // g["count"] for h, g in zip(have, groups)), default=0)
        self.state["guard_sets"] = {"sets": sets, "limit": limit, "have": have}
        if sets >= limit:
            log.debug("🐎 Охорона: комплектів %d/%d — досить", sets, limit)
            return []
        target = sets + 1

        def label(g: dict, n: int) -> str:
            return f"{'/'.join(clean_name(u) for u in g['units'])} {n}/{target * g['count']}"

        log.info("🐎 Охорона: комплектів %d/%d — наймаю під наступний караван (%s)", sets, limit,
                 ", ".join(label(g, h) for h, g in zip(have, groups)))
        keep = self.market.reserve()
        waiting = []
        for h, g in zip(have, groups):
            need = target * g["count"] - h
            for unit in g["hire"]:
                if need <= 0:
                    break
                building = building_for(unit)
                if not building:
                    log.warning("Не знаю, де наймати «%s» (grinder/tasks/hiring.py, UNIT_BUILDING)", unit)
                    continue
                need -= await self.hirer.hire(building, unit, lambda w, n=need: n, keep,
                                              self.c["tavern_max_price"])
                if self.hirer.last_reason == "gold":
                    break
            if need > 0:
                if self.hirer.last_reason == "gold":
                    waiting.append(label(g, target * g["count"] - need))
                else:
                    log.info("🐎 Охорона: %s — бракує не золота (%s)", label(g, target * g["count"] - need),
                             self.hirer.last_reason)
        return waiting
