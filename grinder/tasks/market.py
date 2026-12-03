"""Ринок: докупити їжу/матеріали за золото або продати їх за золото.

Екран кількості: кнопки +10 … +50k, у callback_data одразу підсумкова кількість
(window_market_bf_10010), підтвердження — window_market_bf_<N>_ok. Продаж — той самий екран
з кодами sf/sp, а замість «💰: N» рядок «🍗→💰: N» (скільки золота отримаємо). Бачили 2026-11-30:
10 000 їжі → 542 💰, 10 000 матеріалів → 449 💰."""
from __future__ import annotations

import logging
import math
import re
from datetime import datetime

from .. import parse
from ..session import UnexpectedState

log = logging.getLogger("grinder")

CODES = {"food": "bf", "materials": "bp"}   # buy food / buy production
SELL_CODES = {"food": "sf", "materials": "sp"}   # sell food / sell production
NAMES = {"food": "їжі", "materials": "матеріалів"}


def _increment(text: str) -> int | None:
    m = re.fullmatch(r"\+(\d+)(k?)", text.strip())
    if not m:
        return None
    return int(m.group(1)) * (1000 if m.group(2) else 1)


class Market:
    def __init__(self, session, cfg: dict, state: dict):
        self.s = session
        self.c = cfg["market"]
        self.cfg = cfg
        self.fc = cfg["food_reserve"]
        self.state = state

    @property
    def res(self) -> dict:
        return self.state.setdefault("resources", {})

    def _rates(self) -> dict:
        return self.state.get("market_rates") or {"food": 15.0, "materials": 15.0}

    def estimate_gold(self, resource: str, amount: int) -> int:
        """Скільки золота коштуватиме купівля (за останнім відомим курсом, з запасом 5%)."""
        if amount <= 0:
            return 0
        return math.ceil(amount / self._rates()[resource] * 1.05)

    # --- запас їжі (config.food_reserve) ------------------------------------------------
    def food_deficit_per_min(self) -> int | None:
        """Наскільки армія їсть більше, ніж виробляється (за «🌾 Огляд їжі»); None — даних немає/старі."""
        r = self.state.get("food_rates") or {}
        if r.get("production") is None or r.get("consumption") is None:
            return None
        try:
            age = (datetime.now() - datetime.fromisoformat(r["at"])).total_seconds() / 60
        except (KeyError, TypeError, ValueError):
            return None
        if age > float(self.fc.get("rates_max_age_min", 90)):
            return None
        cons = r["consumption"]
        if self.fc.get("use_projected", True) and r.get("projected") is not None:
            cons = max(cons, r["projected"])
        return max(0, int(cons) - int(r["production"]))

    def food_reserve(self) -> int:
        """Скільки їжі тримати завжди: max(min, дефіцит/хв × hours × 60), але не більше
        max_share складу. Витрати їжі (найм, покращення, академія) цей запас не чіпають."""
        if not self.fc.get("enabled"):
            return 0
        need = int(self.fc.get("min") or 0)
        deficit = self.food_deficit_per_min()
        if deficit:
            need = max(need, int(deficit * float(self.fc.get("hours", 3)) * 60))
        cap = self.res.get("storage_cap")
        if cap:
            need = min(need, int(cap * float(self.fc.get("max_share", 0.5))))
        return need

    def deficits(self, need: dict) -> dict:
        out = {}
        for k in CODES:
            want = int(need.get(k, 0))
            if k == "food" and want > 0:
                want += self.food_reserve()      # дія, що їсть їжу, не має залізти в запас
            short = want - int(self.res.get(k, 0) or 0)
            if short > 0:
                out[k] = short
        return out

    def total_gold_needed(self, need: dict) -> int:
        """Золото на саму дію + на докупівлю того, чого бракує."""
        return int(need.get("gold", 0)) + sum(self.estimate_gold(k, v) for k, v in self.deficits(need).items())

    # --- кеш цін: щоб не заходити в меню, коли й так ясно, що грошей немає ------------
    def remember_price(self, key: str, cost: dict | None) -> None:
        if cost:
            self.state.setdefault("prices", {})[key] = {k: int(v) for k, v in cost.items()}

    def known_unaffordable(self, key: str, keep_gold: int) -> bool:
        """True — якщо вже відомо, що на це не вистачить золота (за запам'ятаною ціною, а якщо
        ціни ще не бачили — коли золота взагалі немає понад запас). Невідоме золото → False."""
        gold = self.res.get("gold")
        if gold is None:
            return False
        cost = self.state.get("prices", {}).get(key)
        if cost:
            return not self.can_afford(cost, keep_gold)
        return gold - keep_gold <= 0

    def spare_gold(self, keep_gold: int) -> int | None:
        gold = self.res.get("gold")
        return None if gold is None else gold - keep_gold

    # --- облік витрат ------------------------------------------------------------------
    def seq(self) -> int:
        """Номер останнього оновлення ресурсів від бота (тікер, головне меню, баланс ринку)."""
        return int(self.res.get("seq", 0))

    def spend(self, seq_before: int, amounts: dict) -> None:
        """Відняти витрату локально, ЛИШЕ якщо бот ще не надіслав свіжі ресурси після дії.
        Інакше свіжі дані вже враховують витрату — повторне віднімання дало б «золота 0»."""
        if self.seq() != seq_before:
            return
        for k, v in amounts.items():
            if self.res.get(k) is not None:
                self.res[k] = max(0, int(self.res[k]) - int(v))
        if self.res.get("storage") is not None:
            self.res["storage"] = max(0, int(self.res["storage"]) - sum(int(v) for v in amounts.values()))

    # --- склад і запас золота ---------------------------------------------------------
    def storage_ratio(self) -> float | None:
        st, cap = self.res.get("storage"), self.res.get("storage_cap")
        return st / cap if st is not None and cap else None

    def storage_overflowing(self) -> bool:
        r = self.storage_ratio()
        return r is not None and r >= float(self.c["overflow_ratio"])

    def reserve(self) -> int:
        """Скільки золота лишати на наступний караван (reserve_gold) — для всіх, хто витрачає золото.
        Нового каравану не буде (усі місця зайняті або на нього нема охорони, а великий у дорозі) —
        золото на відправку привезе той, що повернеться: запас 0. Безпечні каравани: скільки бракує
        до safe_capital з урахуванням золота в дорозі (safe_reserve)."""
        from .safe_caravan import safe_reserve
        safe = safe_reserve(self.cfg, self.state)
        if safe is not None:
            return safe
        if self.state.get("caravans_full"):
            return 0
        return int(self.cfg["reserve_gold"])

    def peak_ok(self, need: dict) -> bool:
        """Куплене одразу витрачається (внесок/покращення/найм), тож склад після дії лише
        звільняється. Обмежуємо тільки короткочасний пік: склад + докупівля ≤ місткість + peak_overflow."""
        st, cap = self.res.get("storage"), self.res.get("storage_cap")
        if st is None or not cap:
            return True
        peak = st + sum(self.deficits(need).values())
        return peak <= cap + int(self.c["peak_overflow"])

    def can_afford(self, need: dict, keep_gold: int) -> bool:
        gold = self.res.get("gold")
        if gold is None:
            return False
        return gold - self.total_gold_needed(need) >= keep_gold

    async def ensure(self, need: dict, keep_gold: int, allow_peak: bool = False) -> bool:
        """Докуповує їжу/матеріали під `need`. False — якщо не вистачає золота або місця."""
        if not self.c["buy_missing"]:
            return not self.deficits(need)
        if not self.can_afford(need, keep_gold):
            log.info("💰 Не вистачає золота на %s (з запасом %d)", need, keep_gold)
            return False
        step = max(10, int(self.c["round_to"]))
        buy = {k: int(math.ceil((v + int(self.c["buffer"])) / step) * step)
               for k, v in self.deficits(need).items()}
        if not buy:
            return True
        if not allow_peak and not self.peak_ok(need):
            log.info("📦 Купівля %s на мить переповнила б склад більше ніж на %d (%s/%s) — меншими частинами",
                     buy, self.c["peak_overflow"], self.res.get("storage"), self.res.get("storage_cap"))
            return False
        ok = True
        try:
            for k, amount in buy.items():
                if await self.buy(k, amount) is None:
                    ok = False
                    break
        except UnexpectedState as e:
            # ресурси могли згоріти/змінитись, поки ми ходили по меню, — не падаємо, просто не цього разу
            log.warning("🏪 Купівля не вдалась: %s", e)
            ok = False
        finally:
            await self.s.close_window(force=True)
        return ok

    async def buy(self, resource: str, amount: int) -> int | None:
        """Купити. Повертає витрачене золото; None — якщо купити не вдалося (не виняток)."""
        code = CODES[resource]
        amount = int(math.ceil(amount / 10) * 10)
        w = await self.s.open_window("Ринок")
        if w.find(data=f"window_market_{code}") is None:      # вікно відкрилось не на головному екрані
            w, _ = await self.s.click(w, w.find(data="window_market_main"))
        self._remember(w.text)
        w, _ = await self.s.click(w, w.find(data=f"window_market_{code}"))
        for _ in range(40):
            diff = amount - (parse.market_amount(w.text) or 0)
            if diff <= 0:
                break
            steps = sorted(((inc, b) for b in w.buttons if (inc := _increment(b.text)) and inc <= diff),
                           key=lambda x: x[0])
            if not steps:
                break
            w, _ = await self.s.click(w, steps[-1][1])
        got = parse.market_amount(w.text) or 0
        price = parse.market_price(w.text) or 0
        self._remember(w.text)                       # реальний баланс з екрана ринку
        gold = self.res.get("gold")
        ok = w.find(data_re=rf"window_market_{code}_\d+_ok$")
        if (gold is not None and gold < price) or ok is None:
            log.warning("🏪 Не можу купити %d %s за %d золота (є %s) — мабуть, ресурси змінились",
                        got, NAMES[resource], price, gold)
            back = w.find(data="window_market_main")
            if back:
                await self.s.click(w, back)
            return None
        w, alert = await self.s.click(w, ok, commit=True)
        if self.s.dry_run:
            log.info("[DRY] купив би %d %s за %d золота", got, NAMES[resource], price)
            back = w.find(data="window_market_main")
            if back:
                await self.s.click(w, back)
            return 0
        if "Обмін завершено" not in w.text:
            log.warning("🏪 Обмін не відбувся: %s", alert or w.short())
            return None
        self._remember(w.text)
        if self.res.get("storage") is not None:
            self.res["storage"] += got - price
        self.state["stats"]["market_gold"] = self.state["stats"].get("market_gold", 0) + price
        log.info("🏪 Купив %d %s за %d золота", got, NAMES[resource], price)
        return price

    async def sell(self, resource: str, amount: int) -> int | None:
        """Продати. Повертає отримане золото; None — якщо продати не вдалося (не виняток)."""
        code = SELL_CODES[resource]
        amount = int(amount // 10 * 10)
        if amount < 10:
            return None
        w = await self.s.open_window("Ринок")
        if w.find(data=f"window_market_{code}") is None:
            w, _ = await self.s.click(w, w.find(data="window_market_main"))
        self._remember(w.text)
        have = self.res.get(resource)
        if have is not None:
            amount = min(amount, int(have) // 10 * 10)
        sell_btn = w.find(data=f"window_market_{code}")
        if sell_btn is None or amount < 10:
            log.warning("🏪 Немає кнопки продажу %s або нічого продавати", NAMES[resource])
            return None
        w, _ = await self.s.click(w, sell_btn)
        for _ in range(40):
            diff = amount - (parse.market_amount(w.text) or 0)
            if diff <= 0:
                break
            steps = sorted(((inc, b) for b in w.buttons if (inc := _increment(b.text)) and inc <= diff),
                           key=lambda x: x[0])
            if not steps:
                break
            w, _ = await self.s.click(w, steps[-1][1])
        got = parse.market_amount(w.text) or 0
        gold = parse.market_sell_gold(w.text) or 0
        self._remember(w.text)
        ok = w.find(data_re=rf"window_market_{code}_\d+_ok$")
        if ok is None or got <= 0 or got > amount:
            log.warning("🏪 Не можу продати %d %s (на екрані %d)", amount, NAMES[resource], got)
            back = w.find(data="window_market_main")
            if back:
                await self.s.click(w, back)
            return None
        w, alert = await self.s.click(w, ok, commit=True)
        if self.s.dry_run:
            log.info("[DRY] продав би %d %s за %d золота", got, NAMES[resource], gold)
            back = w.find(data="window_market_main")
            if back:
                await self.s.click(w, back)
            return 0
        if "Обмін завершено" not in w.text:
            log.warning("🏪 Обмін не відбувся: %s", alert or w.short())
            return None
        self._remember(w.text)
        if self.res.get("storage") is not None:
            self.res["storage"] = max(0, self.res["storage"] - got + gold)
        st = self.state["stats"]
        st["market_sold_gold"] = st.get("market_sold_gold", 0) + gold
        log.info("🏪 Продав %d %s за %d золота", got, NAMES[resource], gold)
        return gold

    def _remember(self, text: str) -> None:
        rates = parse.market_rates(text)
        if rates:
            self.state["market_rates"] = rates
        m = re.search(r"Баланс:\s*💰\s*(\d+)\s*🍗\s*(\d+)\s*🪵\s*(\d+)", text)
        if m:
            self.res.update(gold=int(m.group(1)), food=int(m.group(2)), materials=int(m.group(3)))
            self.res["seq"] = self.res.get("seq", 0) + 1
