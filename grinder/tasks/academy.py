"""Внески в бюджет Військової академії.

Шлях: вікно академії → 🔬 Дослідження → 💰 Поповнити бюджет → ✅ Підтвердити (1 внесок за натискання).
Вартість внеску щоразу читається з екрана (зараз 10 000 золота, їжі й матеріалів).

Академія — головний «злив» складу: кожен внесок забирає 30 000 ресурсів. Тому:
  * докупівля + внесок йдуть частинами, щоб склад на мить не переповнився сильніше за market.peak_overflow;
  * якщо склад майже повний (market.overflow_ratio), академія не чекає покращень — інакше ресурси згорять.
"""
from __future__ import annotations

import logging

from .. import parse
from ..session import UnexpectedState
from ..util import rnd

log = logging.getLogger("grinder")


class AcademyTask:
    def __init__(self, session, cfg: dict, state: dict, market):
        self.s = session
        self.c = cfg["academy"]
        self.state = state
        self.market = market

    async def run_once(self) -> float:
        delay = rnd(self.c["every_min"]) * 60
        if not self.market.storage_overflowing():
            # академія — остання в черзі на золото: спершу покращення, армія й кораблі
            for key, what in (("upgrades_waiting", "покращення"), ("army_waiting", "мінімум армії"),
                              ("shipyard_waiting", "кораблі")):
                if self.state.get(key):
                    log.info("♟️ Академія чекає: спершу %s (%s)", what, ", ".join(self.state[key]))
                    return delay
        keep = self.market.reserve()
        if self.market.known_unaffordable("academy", keep):
            log.info("♟️ На внесок не вистачить золота (%s, запас %d) — не заходжу",
                     self.market.res.get("gold"), keep)
            return delay
        try:
            await self._run()
        finally:
            try:
                await self.s.close_window(force=True)
            except Exception as e:
                log.debug("Не вдалося закрити вікно: %s", e)
        return delay

    async def _to_topup(self):
        w = await self.s.open_window("Військова академія")
        for _ in range(4):
            if parse.academy_topup(w.text):
                return w
            btn = w.find(data="window_militaryacademy_topup") or w.find(data="window_militaryacademy_research")
            if btn is None:
                btn = w.find(data="window_militaryacademy_main")   # якийсь інший підекран
            w, _ = await self.s.click(w, btn)
        raise UnexpectedState("Не знайшов екран поповнення бюджету академії")

    def _times(self, cost: dict, k: int) -> dict:
        return {r: v * k for r, v in cost.items()}

    async def _run(self) -> None:
        keep = self.market.reserve()
        w = await self._to_topup()
        info = parse.academy_topup(w.text)
        cost = info["cost"] or {"gold": 10000, "food": 10000, "materials": 10000}
        self.market.remember_price("academy", cost)
        gold = self.state["resources"].get("gold")
        if gold is None:
            log.info("♟️ Ще не знаю, скільки золота — пропускаю")
            return
        n = 0   # скільки внесків загалом можна зробити (з докупівлею) понад запас золота
        for k in range(int(self.c["max_per_run"]), 0, -1):
            if self.market.can_afford(self._times(cost, k), keep):
                n = k
                break
        if n <= 0:
            log.info("♟️ На внесок бракує золота: є %d, потрібно ≈ %d + запас %d",
                     gold, self.market.total_gold_needed(cost), keep)
            return

        done = 0
        while done < n:
            # найбільша частина, для якої пік складу під час докупівлі прийнятний; 1 — завжди можна,
            # бо внесок одразу забирає більше, ніж докуплено (склад лише звільняється)
            batch = 1
            for k in range(n - done, 1, -1):
                if self.market.peak_ok(self._times(cost, k)):
                    batch = k
                    break
            need = self._times(cost, batch)
            if self.market.deficits(need):
                await self.s.close_window()
                await self.market.ensure(need, keep, allow_peak=(batch == 1))
                w = await self._to_topup()
                if self.market.deficits(cost) and not self.s.dry_run:
                    log.info("♟️ Не вдалося докупити ресурси навіть на один внесок")
                    break
            made, w = await self._contribute(w, batch)
            if self.s.dry_run:
                log.info("[DRY] зробив би %d внесків в академію (%s за кожен)", n, cost)
                return
            if made == 0:
                break
            done += made
        if done:
            self.state["stats"]["academy"] = self.state["stats"].get("academy", 0) + done
            log.info("♟️ Зробив %d внесків в академію", done)

    async def _contribute(self, w, count: int):
        made = 0
        for _ in range(count):
            ok = w.find(data_re=r"window_militaryacademy_fc:")
            if ok is None:
                break
            before = (parse.academy_topup(w.text) or {}).get("budget")
            seq0 = self.market.seq()
            w, alert = await self.s.click(w, ok, commit=True)
            if self.s.dry_run:
                return 0, w
            after = (parse.academy_topup(w.text) or {}).get("budget")
            if after is None or before is None or after <= before:
                # ресурси могли згоріти між купівлею і внеском — просто зупиняємось на цей раз
                log.warning("♟️ Внесок не зарахувався (%s) — спробую пізніше", alert or w.short())
                break
            made += 1
            self.market.spend(seq0, self._cost_of(w))
        return made, w

    def _cost_of(self, w) -> dict:
        info = parse.academy_topup(w.text) or {}
        return info.get("cost") or {"gold": 10000, "food": 10000, "materials": 10000}
