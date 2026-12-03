"""Покращення будівель за пріоритетом — з кешем у state.json, щоб не бігати по меню даремно.

Для кожної будівлі в state["buildings"] зберігається:
  status      busy | waiting | no_button
  busy_until  коли закінчиться поточне покращення (unix-час; з таймера ⌛️ у грі)
  cost        вартість наступного покращення (якщо гра її показала)
  checked_at  коли востаннє дивились
Будівлю відвідуємо лише якщо: її ще не бачили / покращення вже мало закінчитись /
на вартість тепер вистачає золота (з докупівлею на ринку) / запис застарів (max_age_hours).

Гра показує кнопку «⬆️ Покращити…» лише коли покращення доступне. Якщо у вікні
«⚠️ Недостатньо ресурсів» — гріндер докуповує їжу/матеріали за золото й повертається.
Будівлі, що чекають ресурсів, потрапляють у state.upgrades_waiting — академія чекає їх.
Золото на караван (reserve_gold) покращення не чіпають.
"""
from __future__ import annotations

import logging
import time

from .. import nav, parse
from ..session import UnexpectedState
from ..util import clean_name, norm, rnd

log = logging.getLogger("grinder")

CACHE_VERSION = 3   # змінюється, коли логіка кешу змінилась — старі записи перевіряються одразу


def find_upgrade_button(view):
    for b in view.buttons:
        if b.ds.endswith("_upgrade") or b.text.strip().startswith("⬆️ Покращити"):
            return b
    return None


class UpgradeTask:
    def __init__(self, session, cfg: dict, state: dict, market=None):
        self.s = session
        self.cfg = cfg
        self.c = cfg["upgrades"]
        self.state = state
        self.market = market

    def _keep(self) -> int:
        return self.market.reserve() if self.market is not None else int(self.cfg["reserve_gold"])

    @property
    def cache(self) -> dict:
        return self.state.setdefault("buildings", {})

    async def run_once(self) -> float:
        spare = self.market.spare_gold(self._keep()) if self.market is not None else None
        if spare is not None and spare <= 0:
            log.info("🏗️ Покращення: золота понад запас немає — не обходжу будівлі")
            return self._next_delay()
        try:
            await self._run()
        finally:
            try:
                await self.s.close_window(force=True)
            except Exception as e:
                log.debug("Не вдалося закрити вікно: %s", e)
        return self._next_delay()

    # --- рішення: чи йти дивитись ------------------------------------------------------
    def _need_visit(self, key: str) -> bool:
        e = self.cache.get(key)
        now = time.time()
        if not e or e.get("v") != CACHE_VERSION or now - e.get("checked_at", 0) > float(self.c["max_age_hours"]) * 3600:
            return True
        st = e.get("status")
        if st == "busy":
            return now >= e.get("busy_until", 0)
        if st == "waiting":
            cost = e.get("cost")
            return bool(cost) and self.market is not None and self.market.can_afford(cost, self._keep())
        if st in ("no_button", "error"):
            return now - e.get("checked_at", 0) > float(self.c["recheck_no_button_hours"]) * 3600
        return True

    def _next_delay(self) -> float:
        """Звичайний інтервал, але не пізніше, ніж закінчиться найближче покращення."""
        delay = rnd(self.c["every_min"]) * 60
        now = time.time()
        ends = [e["busy_until"] for e in self.cache.values()
                if e.get("status") == "busy" and e.get("busy_until", 0) > now]
        if ends:
            delay = min(delay, max(60.0, min(ends) - now + rnd([30, 120])))
        return delay

    def _set(self, key: str, label: str, status: str, **extra) -> None:
        self.cache[key] = {"label": clean_name(label), "status": status, "checked_at": time.time(),
                           "v": CACHE_VERSION, **extra}

    # --- прохід ---------------------------------------------------------------------
    async def _run(self) -> None:
        keep = self._keep()
        sections_seen: set[str] = set()
        for name in self.c["buildings"]:
            loc = nav.locate(name)
            if not loc:
                log.warning("Не знаю будівлю «%s» — пропускаю (перевірте config.yaml)", name)
                continue
            section, label = loc
            key = norm(label)
            if not self._need_visit(key):
                continue

            if section not in sections_seen:
                sections_seen.add(section)
                info = await self.s.go_section(section, fresh=True, want_info=True)
                if info:
                    self._update_from_section(section, info.text)
                if not self._need_visit(key):
                    continue

            try:
                await self._visit(key, label, keep)
            except UnexpectedState as e:
                # одна «дивна» будівля не повинна зупиняти весь гріндер
                hours = float(self.c["recheck_no_button_hours"])
                log.warning("🏗️ %s: %s — пропускаю, перевірю через %.0f год", clean_name(label), e, hours)
                self._set(key, label, "error", error=str(e))
                await self.s.recover()

        waiting = [e["label"] for k, e in self.cache.items()
                   if e.get("status") == "waiting" and k in {norm(n) for n in self.c["buildings"]}]
        self.state["upgrades_waiting"] = waiting

    def _update_from_section(self, section: str, text: str) -> None:
        etas = parse.active_upgrades_eta(text)
        now = time.time()
        for item in nav.SECTIONS[section]:
            k = norm(item)
            if k in etas:
                self._set(k, item, "busy", busy_until=now + etas[k])
            elif self.cache.get(k, {}).get("status") == "busy":
                # у списку активних її вже немає — покращення закінчилось, треба подивитись
                self.cache[k]["busy_until"] = 0

    async def _visit(self, key: str, label: str, keep: int) -> None:
        w = await self.s.open_window(label)
        btn = find_upgrade_button(w)
        cost = parse.upgrade_cost(w.text) or {}
        name = clean_name(label)
        if not btn:
            eta = parse.window_upgrade_eta(w.text)
            if eta is not None:
                self._set(key, label, "busy", busy_until=time.time() + eta)
                return
            if "Покращення завершиться" in w.text:
                # будується, але таймера ⌛ у вікні немає (як у Верфі) — глянемо за пів години
                self._set(key, label, "busy", busy_until=time.time() + 1800)
                return
            if parse.not_enough(w.text) and cost:
                btn, w = await self._buy_and_reopen(label, cost, keep)
                if not btn:
                    self._set(key, label, "waiting", cost=cost)
                    return
            else:
                log.info("%s: кнопки покращення немає (%s) — перевірю пізніше", name, w.short(60))
                self._set(key, label, "no_button")
                return
        elif cost:
            # деякі будівлі (Верф) показують кнопку, навіть коли ресурсів не вистачає
            if self.market is not None and not self.market.can_afford(cost, keep):
                log.info("⏭️ %s: на покращення %s бракує золота (з запасом %d) — відкладаю", name, cost, keep)
                self._set(key, label, "waiting", cost=cost)
                return
            if self.market is not None and self.market.deficits(cost):
                btn, w = await self._buy_and_reopen(label, cost, keep)
                if not btn:
                    self._set(key, label, "waiting", cost=cost)
                    return
        w, alert = await self.s.click(w, btn, commit=True)
        if self.s.dry_run:
            log.info("[DRY] покращив би %s (вартість %s)", label, cost or "?")
            self._set(key, label, "waiting", cost=cost)
            return
        if alert and "недостатньо" in alert.lower():
            log.info("⏭️ %s: бот каже «%s» — відкладаю", name, alert)
            self._set(key, label, "waiting", cost=cost)
            return
        if find_upgrade_button(w) is not None and not alert:
            raise UnexpectedState(f"{label}: після натискання нічого не змінилось")
        eta = parse.window_upgrade_eta(w.text)
        self._set(key, label, "busy", busy_until=time.time() + (eta if eta is not None else 600))
        self.state["stats"]["upgrades"] += 1
        log.info("🏗️ Запустив покращення: %s (вартість %s)%s", label, cost or "?",
                 f" — {alert}" if alert else "")

    async def _buy_and_reopen(self, label: str, cost: dict, keep: int):
        if self.market is None or not self.market.can_afford(cost, keep):
            log.info("⏳ %s: чекає ресурсів (вартість %s)", label, cost)
            return None, None
        await self.s.close_window()
        # куплене одразу йде на покращення — короткий пік складу допустимий
        if not await self.market.ensure(cost, keep, allow_peak=True):
            return None, None
        w = await self.s.open_window(label)
        btn = find_upgrade_button(w)
        if not btn and not self.s.dry_run:
            log.info("%s: докупив ресурси, але кнопки покращення так і немає", label)
        return btn, w
