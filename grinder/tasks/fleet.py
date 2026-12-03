"""Флот: замовлення кораблів у корабельнях (config.fleet.ships).

    ships:
      - {building: Верф, ship: Бриг, target: 30}
      - {building: Сухий док, ship: Лінійний корабель, target: 40}

`target` — скільки таких кораблів хочемо мати всього: готові (з «📜 Морського реєстру») + будуються +
черга. Будівля замовляє, поки є місце (будівництво + черга) і ціль не досягнута. Черги довгі (18–20
місць), тож це й головний «злив» зайвого золота: лінкор будується ~43 год, бриг ~14,4 год.

Захід — у три фази:
1. ВІЛЬНІ МІСЦЯ БУДІВНИЦТВА в усіх будівлях (у порядку конфігу) — щоб жодна не простоювала. Якщо на
   вільне місце бракує золота, у черги нічого не замовляється: золото чекає на місце.
2. ЗАПАС ЧЕРГИ: у черзі кожної будівлі стільки кораблів, скільки в ній місць будівництва, — коли
   поточні добудуються, будівля одразу береться за наступні й не простоює. Дорожчі першими: поки
   четвірка лінкорів у черзі не набрана, бриги в чергу не йдуть; набрана — тоді запас бригів.
3. РЕШТА ЧЕРГ до цілі — знову дорожчі першими. Бракує золота на дорожчий — черги дешевших чекають;
   інакше бриги по 15k з'їдали б усе понад запас і лінкор (50k + 150k 🪵) не замовлявся б ніколи.

Ціна читається з екрана корабля, матеріали докуповуються на ринку (короткий пік складу допустимий).
`ship` може бути списком — замовляється перший, чия кнопка є на екрані будівлі.
"""
from __future__ import annotations

import logging
from datetime import datetime

from .. import parse
from ..config import fleet_ships
from ..session import UnexpectedState
from ..util import norm, rnd

log = logging.getLogger("grinder")

BUY_TEXT = r"Замовити корабель"
BACK_DATA = r"^window_\w+_(yard|dock)(:\d+)?$"     # «⬅️ Назад» / «🔄 Оновити» головного екрана
REGISTRY = "Морський реєстр"


def pipeline_target(dock: dict, counts: dict, built: int) -> int:
    """Скільки кораблів тримати в будівництві + черзі: усі місця, але не понад ціль."""
    room = counts["building"][1] + counts["queue"][1]
    return max(0, min(room, dock["target"] - built))


def reserve_target(counts: dict, target: int) -> int:
    """Фаза «запас черги»: місця будівництва зайняті + у черзі ще стільки ж (не понад ціль)."""
    return min(target, 2 * counts["building"][1])


def pick_ship(view, ships: list[str]):
    """Перший корабель зі списку, кнопка якого є на головному екрані будівлі. -> (назва, кнопка)."""
    for name in ships:
        btn = view.find(text=name)
        if btn is not None:
            return name, btn
    return None, None


def price_key(building: str) -> str:
    return f"ship:{norm(building)}"


class FleetTask:
    def __init__(self, session, cfg: dict, state: dict, market):
        self.s = session
        self.cfg = cfg
        self.c = cfg["fleet"]
        self.state = state
        self.market = market

    async def run_once(self) -> float:
        delay = rnd(self.c["every_min"]) * 60
        rw = self.state.get("reinforce_waiting") or []
        if rw and self.cfg["guard_hiring"]["enabled"]:
            # охорона караванів важливіша: каравани приносять золото, з якого будуються кораблі
            log.info("⚓ Флот чекає: спершу охорона караванів (%s)", ", ".join(rw))
            return delay
        prev = self.state.get("shipyard_short") or {}
        prev_free = self.state.get("shipyard_free_slots") or {}
        # запас черги набрано — до якого часу це правда (найближче звільнення місця будівництва, з екрана
        # будівлі). До того часу заходити в будівлю, на корабель якої нема золота, лише щоб це перевірити, не треба
        self._reserve_full: dict[str, str | bool] = self.state.setdefault("shipyard_reserve_full", {})
        short: dict[str, str] = {}
        free: dict[str, int] = {}                # вільні місця будівництва, які треба заповнити (-1 — ціль є)
        self._built: dict[str, int] | None = None
        self._registry_read = False
        self._done: dict[str, int] = {}          # замовлено за цей захід, по будівлях
        self._slots_short = False
        plan = fleet_ships(self.c)
        try:
            for phase in ("slots", "reserve", "queue"):
                if phase != "slots" and self._slots_short:
                    log.info("⚓ Черги чекають: на вільне місце будівництва бракує золота")
                    break
                if await self._phase(phase, plan, prev, prev_free, short, free):
                    break
        finally:
            self.state["shipyard_short"] = short
            self.state["shipyard_free_slots"] = {k: max(v, 0) for k, v in free.items()}
            self.state["shipyard_waiting"] = list(short.values())
            try:
                await self.s.close_window(force=True)
            except Exception as e:
                log.debug("Не вдалося закрити вікно: %s", e)
        return delay

    async def _phase(self, phase, plan, prev, prev_free, short, free) -> bool:
        """Одна фаза по всіх будівлях. True — дешевші черги чекають золота на дорожчий корабель (стоп)."""
        for dock in (plan if phase == "slots" else self._queue_order(plan)):
            key = norm(dock["building"])
            if phase != "slots" and free.get(key, 0) < 0:
                continue                         # ціль уже досягнута — бачили у фазі 1
            keep = self.market.reserve()
            if self.market.known_unaffordable(price_key(dock["building"]), keep):
                if phase == "slots":
                    if key in prev:              # не заходимо — лишаємо, що було відомо востаннє
                        short[key] = prev[key]
                    log.info("⚓ %s: на корабель не вистачить золота (%s, запас %d) — не заходжу",
                             dock["building"], self.market.res.get("gold"), keep)
                    free[key] = prev_free.get(key, 0)
                    self._slots_short = self._slots_short or (key in prev and free[key] > 0)
                    continue
                if phase == "reserve" and self._reserve_known_full(key):
                    continue                     # запас є — черга дешевших не чекає
                if key in prev:                  # відомо з минулого заходу: чекає золота — не заходимо
                    short[key] = prev[key]
                    log.info("⚓ Черги дешевших кораблів чекають: золото збирається на %s", prev[key])
                    return True
            msg, left_free = await self._dock(dock, phase)
            if phase == "slots":
                free[key] = left_free
            if not msg:
                short.pop(key, None)
                continue
            short[key] = msg
            if phase == "slots":
                self._slots_short = self._slots_short or left_free > 0
                continue
            log.info("⚓ Черги дешевших кораблів чекають: золото збирається на %s", msg)
            return True
        return False

    def _reserve_known_full(self, key: str) -> bool:
        v = self._reserve_full.get(key)
        if isinstance(v, str):
            try:
                return datetime.now() < datetime.fromisoformat(v)
            except ValueError:
                return False
        return bool(v)

    def _note_reserve(self, key: str, w, full: bool) -> None:
        release = parse.slot_release(w.text)
        self._reserve_full[key] = (release.isoformat() if release else True) if full else False

    def _queue_order(self, plan: list[dict]) -> list[dict]:
        """Порядок фази черг: дорожчі кораблі першими (невідома ціна — 0, тоді лишається порядок конфігу)."""
        prices = self.state.get("prices") or {}
        return sorted(plan, key=lambda d: -int((prices.get(price_key(d["building"])) or {}).get("gold", 0)))

    async def _to_main(self, w, building: str):
        for _ in range(3):
            if parse.shipyard_counts(w.text):
                return w
            back = w.find(text_re="Назад") or w.find(data_re=BACK_DATA)
            if back is None:
                break
            w, _ = await self.s.click(w, back)
        if not parse.shipyard_counts(w.text):
            w = await self.s.open_window(building)
        if not parse.shipyard_counts(w.text):
            raise UnexpectedState(f"Не бачу головного екрана «{building}»")
        return w

    async def _open(self, building: str):
        return await self._to_main(await self.s.open_window(building), building)

    async def _fleet_built(self) -> dict[str, int] | None:
        """Готові кораблі з «📜 Морського реєстру» (усі сторінки) -> {norm(клас): кількість}.
        Читається раз за захід і лише коли треба. None — не вдалося (тоді нічого не замовляємо)."""
        if self._registry_read:
            return self._built
        self._registry_read = True
        try:
            w = await self.s.open_window(REGISTRY)
            built: dict[str, int] = {}
            seen: set[str] = set()
            for _ in range(40):
                page = parse.fleet_registry(w.text)
                if page is None:
                    raise UnexpectedState(f"Не бачу «{REGISTRY}»: {w.short(150)}")
                for k, v in page.items():
                    built[k] = built.get(k, 0) + v
                nxt = next((b for b in w.buttons if b.text.strip().startswith("▶")), None)
                if nxt is None or nxt.ds in seen:
                    break
                seen.add(nxt.ds)
                w, _ = await self.s.click(w, nxt)
            self._built = built
            log.debug("⚓ Готові кораблі: %s", built)
        except UnexpectedState as e:
            log.warning("⚓ Не вдалося прочитати Морський реєстр (%s) — нічого не замовляю", e)
            self._built = None
        return self._built

    @staticmethod
    def _total(w) -> int:
        c = parse.shipyard_counts(w.text)
        return c["building"][0] + c["queue"][0]

    async def _dock(self, dock: dict, phase: str) -> tuple[str | None, int]:
        """Замовити кораблі в одній будівлі. phase «slots» — лише на вільні місця будівництва,
        «reserve» — черга до кількості місць будівництва, «queue» — до цілі разом із чергою. -> (рядок для shipyard_waiting, якщо бракує золота;
        скільки вільних місць будівництва лишилось незаповненими, -1 — ціль досягнута)."""
        building = dock["building"]
        key = norm(building)
        have = await self._fleet_built()
        if have is None:
            return None, -1
        built = sum(have.get(norm(s), 0) for s in dock["ships"])
        w = await self._open(building)
        total = self._total(w)
        cnt = parse.shipyard_counts(w.text)
        target = pipeline_target(dock, cnt, built)
        self._note_reserve(key, w, total >= reserve_target(cnt, target))
        if phase == "reserve":
            target = reserve_target(cnt, target)
        free_build = cnt["building"][1] - cnt["building"][0]
        room = free_build + (cnt["queue"][1] - cnt["queue"][0])
        want = target - total
        if phase == "slots":
            want = min(want, free_build)
        budget = int(self.c["max_per_run"]) - self._done.get(key, 0)

        def note() -> str:
            return f"{building}, у будівництві/черзі: {total}/{target}, флот {built + total}/{dock['target']}"

        if want <= 0 or room <= 0 or budget <= 0:
            log.debug("⚓ %s (%s): %s, вільно місць %d", building, phase, note(), room)
            return None, (-1 if total >= target else 0)
        name, _ = pick_ship(w, dock["ships"])
        if name is None:
            log.info("⚓ %s: немає кнопки жодного з кораблів %s (є: %s)", building, dock["ships"],
                     ", ".join(b.text for b in w.buttons))
            return None, 0

        ordered, gold_short = 0, False
        for _ in range(min(want, budget, room)):
            w, _ = await self.s.click(w, w.find(text=name))
            price = parse.ship_price(w.text)
            if not price:
                raise UnexpectedState(f"Не бачу ціни корабля «{name}»")
            self.market.remember_price(price_key(building), price)
            keep = self.market.reserve()
            if not self.market.can_afford(price, keep):
                log.info("⚓ %s: бракує золота на %s (з запасом %d)", name, price, keep)
                gold_short = True
                break
            if self.market.deficits(price):
                await self.s.close_window()
                if not await self.market.ensure(price, keep, allow_peak=True):
                    gold_short = True
                    break
                w = await self._open(building)
                w, _ = await self.s.click(w, w.find(text=name))
            buy = w.find(text_re=BUY_TEXT) or w.find(data_re=r"^window_\w+_buy:")
            w, alert = await self.s.click(w, buy, commit=True)
            if self.s.dry_run:
                log.info("[DRY] замовив би %s у «%s» (%s)", name, building, price)
                break
            # якщо гра попросить підтвердження — підтверджуємо один раз
            confirm = next((b for b in w.buttons if "Підтверд" in b.text and b.ds.startswith("window_")), None)
            if confirm is not None:
                w, alert = await self.s.click(w, confirm, commit=True)
            if alert and "недостатньо" in alert.lower():
                log.info("⚓ %s: бот каже «%s»", name, alert)
                gold_short = True
                break
            w = await self._to_main(w, building)
            now_total = self._total(w)
            if now_total <= total:
                log.warning("⚓ Замовлення «%s» не з'явилось у черзі «%s» (%s)", name, building, alert or w.short())
                break
            total, ordered = now_total, ordered + 1
            self._note_reserve(key, w, total >= reserve_target(cnt, pipeline_target(dock, cnt, built)))
            log.info("⚓ Замовив %s (%s). %s", name, price, note())

        if ordered:
            self.state["stats"]["ships"] = self.state["stats"].get("ships", 0) + ordered
            self._done[key] = self._done.get(key, 0) + ordered
        now = parse.shipyard_counts(w.text) or cnt
        left_free = -1 if total >= target else max(0, min(now["building"][1] - now["building"][0], target - total))
        msg = f"{name} {total}/{target}" if (total < target and gold_short) else None
        return msg, left_free
