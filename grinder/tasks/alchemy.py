"""Дім Алхіміка: «🔮 Створити діамант» раз на 2 години (кулдаун читається з екрана).
Кнопку «⚗ Створити золото» (витрачає діаманти) гріндер не натискає ніколи.
Запас на караван тут не тримаємо: спроба коштує лише 2 500 раз на 2 год."""
from __future__ import annotations

import logging

from .. import parse
from ..session import UnexpectedState
from ..util import rnd

log = logging.getLogger("grinder")


class AlchemyTask:
    def __init__(self, session, cfg: dict, state: dict):
        self.s = session
        self.c = cfg["alchemy"]
        self.state = state

    async def run_once(self) -> float:
        gold = self.state.get("resources", {}).get("gold")
        cost = self.state.get("prices", {}).get("alchemy", {}).get("gold")
        if gold is not None and cost and gold < cost:
            log.info("🔮 На спробу не вистачить золота (%d, потрібно %d) — не заходжу", gold, cost)
            self.state["alchemy_wants_gold"] = True
            return 5 * 60
        self.state["alchemy_wants_gold"] = False
        try:
            return await self._run()
        finally:
            try:
                await self.s.close_window(force=True)
            except Exception as e:
                log.debug("Не вдалося закрити вікно: %s", e)

    def _after(self, seconds: float) -> float:
        return seconds + rnd(self.c["extra_delay_min"]) * 60

    async def _run(self) -> float:
        w = await self.s.open_window("Дім Алхіміка")
        info = parse.alchemy(w.text)
        if info is None:
            raise UnexpectedState("Не розібрав вікно алхіміка")
        if info.get("cost"):
            self.state.setdefault("prices", {})["alchemy"] = {"gold": int(info["cost"])}
        if info["cooldown"]:
            log.info("🔮 Алхімік відпочиває ще %.0f хв", info["cooldown"] / 60)
            return self._after(info["cooldown"])
        gold, cost = self.state["resources"].get("gold"), info["cost"] or 0
        if gold is not None and gold < cost:
            log.info("🔮 Не вистачає золота на спробу (%d, потрібно %d)", gold, cost)
            self.state["alchemy_wants_gold"] = True
            return 5 * 60
        w, alert = await self.s.click(w, w.find(data="window_alchemy_create"), commit=True)
        if self.s.dry_run:
            log.info("[DRY] спробував би створити діамант (%d золота, шанс %s%%)", cost, info["chance"])
            return 30 * 60
        after = parse.alchemy(w.text) or {}
        st = self.state["stats"]
        st["alchemy_tries"] = st.get("alchemy_tries", 0) + 1
        if after.get("diamonds") is not None and info["diamonds"] is not None and after["diamonds"] > info["diamonds"]:
            st["diamonds_made"] = st.get("diamonds_made", 0) + 1
            log.info("💎 Діамант створено! Тепер %d", after["diamonds"])
        else:
            log.info("🔮 Не вийшло цього разу (шанс %s%%)%s", info["chance"], f" — {alert}" if alert else "")
        return self._after(after.get("cooldown") or 7200)
