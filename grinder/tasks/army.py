"""Мінімальний стан армії (config.army.minimum: {юніт: скільки}): наймати, поки не досягне.

Кількість = гарнізон + у черзі найму (з розділу «🛡️ Армія») + охорона караванів, які відправив
гріндер (відправлені вручну не враховуються). Черговість золота: охорона караванів → флот → армія →
академія. Поки охорона або флот чекають золота, армія не наймає; поки армія не досягла мінімуму,
академія чекає.
"""
from __future__ import annotations

import logging

from .. import parse
from ..session import UnexpectedState
from ..util import clean_name, norm, rnd
from .guard_hiring import escort
from .hiring import Hirer, Job, Planner, building_for, group_jobs

log = logging.getLogger("grinder")


class ArmyTask:
    def __init__(self, session, cfg: dict, state: dict, market):
        self.s = session
        self.cfg = cfg
        self.c = cfg["army"]
        self.state = state
        self.market = market
        self.hirer = Hirer(session, state, market)

    async def run_once(self) -> float:
        delay = rnd(self.c["every_min"]) * 60
        if not self.c["minimum"]:
            self.state["army_waiting"] = []
            return delay
        rw = self.state.get("reinforce_waiting") or []
        if rw:
            # донайм охорони має перевагу: поки він чекає золота, армія його не витрачає
            log.info("🛡️ Армія чекає: спершу донайм охорони (%s)", ", ".join(rw))
            self.state["army_waiting"] = [f"після донайму: {', '.join(rw)}"]
            return delay
        sw = self.state.get("shipyard_waiting") or []
        if sw and self.cfg["fleet"]["enabled"]:
            # флот важливіший за армію: поки верфі бракує золота, армія його не витрачає
            log.info("🛡️ Армія чекає: спершу флот (%s)", ", ".join(sw))
            self.state["army_waiting"] = [f"після флоту: {', '.join(sw)}"]
            return delay
        spare = self.market.spare_gold(self.market.reserve())
        if spare is not None and spare <= 0:
            log.info("🛡️ Армія: золота понад запас немає — перевірю пізніше, без заходу в меню")
            return delay
        try:
            await self._run()
        finally:
            try:
                await self.s.close_window(force=True)
            except Exception as e:
                log.debug("Не вдалося закрити вікно: %s", e)
        return delay

    async def _run(self) -> None:
        self.hirer.reset()
        info = await self.s.go_section("Армія", fresh=True, want_info=True)
        counts = parse.army_counts(info.text) if info else None
        if counts is None:
            raise UnexpectedState("Не бачу складу армії в розділі «Армія»")
        for k, n in escort(self.state).items():
            counts[k] = counts.get(k, 0) + n

        keep = self.market.reserve()
        waiting, blocked = [], []

        # 1) план: скільки кого бракує і на кого вистачить золота — у порядку пріоритету config
        planner = Planner(self.market, self.state, keep)
        planned: dict[str, int] = {}
        jobs: list[Job] = []
        for unit, target in self.c["minimum"].items():
            target = int(target)
            have = counts.get(norm(unit), 0) + planned.get(norm(unit), 0)
            if have >= target:
                continue
            building = building_for(unit)
            if not building:
                log.warning("Не знаю, де наймати «%s» (grinder/tasks/hiring.py, UNIT_BUILDING)", unit)
                continue
            n = planner.take(unit, target - have)
            if not n:
                waiting.append(f"{clean_name(unit)} {have}/{target}")    # бракує золота — академія почекає
                continue
            planned[norm(unit)] = planned.get(norm(unit), 0) + n
            jobs.append(Job(unit, building, n, [target]))

        # 2) найм: у кожну будівлю — один захід, усі її юніти підряд
        for building, group in group_jobs(jobs):
            await self.hirer.prebuy(building, group, keep)
            for job in group:
                have, target = counts.get(norm(job.unit), 0), max(job.refs)
                log.debug("🛡️ %s: є %d, мінімум %d — наймаю %d", job.unit, have, target, job.need)
                hired = await self.hirer.hire(building, job.unit, lambda w, n=job.need: n, keep,
                                              self.c["tavern_max_price"])
                counts[norm(job.unit)] = have + hired
                if hired < job.need:
                    label = f"{clean_name(job.unit)} {have + hired}/{target}"
                    reason = self.hirer.last_reason
                    if reason == "gold":
                        waiting.append(label)
                    else:
                        why = {"queue": "черга найму заповнена", "price": "ціна найманців вища за ліміт",
                               "missing": "немає в списку найму"}.get(reason, reason)
                        blocked.append(f"{label} ({why})")
        self.state["army_waiting"] = waiting
        self.state["army_blocked"] = blocked
        if waiting:
            log.info("🛡️ Армія ще не досягла мінімуму, бракує золота: %s", ", ".join(waiting))
        if blocked:
            log.info("🛡️ Армія чекає не золота (академія не блокується): %s", ", ".join(blocked))
