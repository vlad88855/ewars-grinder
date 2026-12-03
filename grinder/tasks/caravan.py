"""Цикл караванів: рерол множника → охорона → золото → відправка."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
import re

from .. import parse
from ..session import UnexpectedState
from ..state import now_iso
from ..units import KIND_NAMES, unit_kind
from ..util import norm, rnd
from .horde import caravan_mode

log = logging.getLogger("grinder")

UUID = r"[0-9a-f\-]{36}"


class CaravanUnavailable(Exception):
    """Гра не пропонує великий караван (найчастіше — замало золота). Це не помилка."""


class GuardConfigError(ValueError):
    """Неправильні схеми охорони в config.yaml (змішано піхоту й кінноту, гармати тощо)."""


def guard_sets(c: dict) -> list[dict]:
    """Схеми охорони з caravans.guard у порядку пріоритету -> [{name, total, min_total, priority, fill_with}].
    У конфігу схема — {name, first: {юніт: скільки}, then: [юніти, якими добирати до guard_size]}."""
    out = []
    for i, s in enumerate(c.get("guard") or [], 1):
        first = s.get("first") or {}
        out.append({"name": s.get("name") or f"схема {i}",
                    "total": int(c.get("guard_size", 300)),
                    "min_total": int(c.get("guard_min", c.get("guard_size", 300))),
                    "priority": [{"unit": u, "count": int(n)} for u, n in first.items()],
                    "fill_with": list(s.get("then") or [])})
    return out


def check_guard_sets(c: dict) -> list[str]:
    """Кидає GuardConfigError, якщо в схемі змішано піхоту й кінноту або є гармати.
    Повертає попередження (юніти, клас яких невідомий)."""
    errors, warnings = [], []
    for s in guard_sets(c):
        kinds: dict[str, list[str]] = {}
        for name in [p["unit"] for p in s["priority"]] + s["fill_with"]:
            kind = unit_kind(name)
            if kind is None:
                warnings.append(f"схема «{s['name']}»: не знаю класу юніта «{name}» (див. docs/UNITS.md)")
            elif name not in kinds.setdefault(kind, []):
                kinds[kind].append(name)
        if "artillery" in kinds:
            errors.append(f"схема «{s['name']}»: гармати в охорону не беремо ({', '.join(kinds['artillery'])})")
        if "infantry" in kinds and "cavalry" in kinds:
            errors.append(f"схема «{s['name']}»: змішано піхоту ({', '.join(kinds['infantry'])}) і кінноту "
                          f"({', '.join(kinds['cavalry'])}) — розділіть на дві схеми")
    if errors:
        raise GuardConfigError("; ".join(errors))
    return warnings


def set_kind(s: dict) -> str:
    kinds = {unit_kind(n) for n in [p["unit"] for p in s["priority"]] + s["fill_with"]} - {None}
    return KIND_NAMES.get(kinds.pop(), "?") if len(kinds) == 1 else "?"


def choose_guard(available: dict[str, int], c: dict, route_limit: int | None):
    """Перша схема, якої вистачає (набирається >= min_total). -> (схема | None, план, {назва: набирається})."""
    totals = {}
    for s in guard_sets(c):
        plan = plan_guard(available, s, route_limit)
        totals[s["name"]] = sum(plan.values())
        if totals[s["name"]] >= int(s["min_total"]):
            return s, plan, totals
    return None, {}, totals


def plan_guard(available: dict[str, int], s: dict, route_limit: int | None) -> dict[str, int]:
    """available: norm(назва) -> скільки є. Повертає norm(назва) -> скільки взяти."""
    left = int(s["total"])
    if route_limit:
        left = min(left, route_limit)
    plan: dict[str, int] = {}

    def take(name: str, want: int) -> None:
        nonlocal left
        key = norm(name)
        n = max(0, min(want, available.get(key, 0) - plan.get(key, 0), left))
        if n:
            plan[key] = plan.get(key, 0) + n
            left -= n

    for p in s["priority"]:
        take(p["unit"], int(p["count"]))
    for name in s["fill_with"]:
        if left <= 0:
            break
        take(name, left)
    return plan


class CaravanTask:
    def __init__(self, session, cfg: dict, state: dict):
        self.s = session
        self.cfg = cfg
        self.c = cfg["caravans"]
        self.state = state

    def _minutes(self, key: str) -> float:
        return rnd(self.c[key]) * 60

    def _drop_stale(self) -> None:
        """Записи «в дорозі», старші за stale_after_min, — фантоми (повернення пропущено)."""
        stale = float(self.c.get("stale_after_min", 180))
        out = self.state.get("caravans_out") or []
        keep = []
        for rec in out:
            try:
                limit = datetime.now() - timedelta(minutes=max(stale, float(rec.get("travel_min") or 0) + 30))
                if datetime.fromisoformat(rec["sent_at"]) < limit:
                    continue
            except (KeyError, TypeError, ValueError):
                pass
            keep.append(rec)
        if len(keep) < len(out):
            log.info("🐪 Прибрав %d застарілих записів караванів (довше %s хв у дорозі)",
                     len(out) - len(keep), self.c.get("stale_after_min", 180))
            self.state["caravans_out"] = keep

    def _reconcile(self, used: int) -> None:
        """Чумацький двір показує, скільки караванів справді в дорозі. Зайві записи в стані
        (повернення не зіставилось) — прибрати, найстаріші першими."""
        out = self.state.get("caravans_out") or []
        if len(out) > used:
            out.sort(key=lambda r: r.get("sent_at") or "")
            log.info("🐪 У дворі в дорозі %d, у стані %d — прибираю %d зайвих записів",
                     used, len(out), len(out) - used)
            self.state["caravans_out"] = out[len(out) - used:] if used else []

    def _min_gold(self, idle: bool) -> int:
        """Мінімальний вантаж. Коли жоден караван не в дорозі, золото більше нізвідки не прийде —
        тоді відправляємо й менший караван (min_gold_idle), щоб не застрягнути з порожньою кишенею."""
        mg = int(self.c["min_gold"])
        return min(mg, int(self.c.get("min_gold_idle", mg))) if idle else mg

    # --- головне --------------------------------------------------------------
    async def run_once(self) -> float:
        """Одна спроба відправити караван. Повертає, через скільки секунд пробувати знову."""
        self._drop_stale()
        if caravan_mode(self.cfg, self.state) == "safe":
            from .safe_caravan import SafeCaravans
            safe = SafeCaravans(self)          # перевіряє config до заходу в меню
            w = await self.s.open_window("Чумацький двір")
            try:
                return await safe.run(w)
            finally:
                try:
                    await self.s.close_window(force=True)
                except Exception as e:
                    log.debug("Не вдалося закрити вікно: %s", e)
        out = len(self.state.get("caravans_out") or [])
        gold = self.state.get("resources", {}).get("gold")
        min_gold = self._min_gold(idle=out == 0)
        if gold is not None and gold < min_gold:
            # навіть не ходимо в меню: на караван не вистачить (вантаж від 9 100, бажано min_gold)
            log.info("💰 На караван замало золота: %d (мінімум %d) — чекаю", gold, min_gold)
            return self._minutes("check_every_min")
        w = await self.s.open_window("Чумацький двір")
        try:
            return await self._run(w)
        finally:
            try:
                await self.s.close_window(force=True)
            except Exception as e:
                log.debug("Не вдалося закрити вікно: %s", e)

    async def _to_main(self, w):
        """Вікно могло відкритись на недоробленій чернетці каравану — скасовуємо її.
        (Екрани вибору регіону/типу _open_large вміє продовжити сам.)"""
        for _ in range(4):
            btn = (w.find(data_re=rf"window_csary_{UUID}_cancel$")
                   or w.find(data_re=rf"window_csary_{UUID}_main$")
                   or w.find(data_re=rf"window_csary_{UUID}_units$"))
            if btn is None:
                break
            w, _ = await self.s.click(w, btn)
        # усі місця зайняті — кнопки «Відправити караван» немає, але це головний екран (є «Місця для караванів»)
        if not (w.find(data="window_csary_send") or w.find(data_re=r"window_csary_(region|type_large)_")
                or parse.caravan_slots(w.text)):
            raise UnexpectedState("Не можу повернутись на головний екран Чумацького двору")
        return w

    async def _run(self, w) -> float:
        try:
            return await self._run_inner(w)
        except CaravanUnavailable as e:
            log.info("🐪 Великий караван зараз недоступний (на екрані: %s) — спробую пізніше", e)
            return self._minutes("check_every_min")

    async def _run_inner(self, w) -> float:
        c = self.c
        w = await self._to_main(w)
        slots = parse.caravan_slots(w.text)
        used = None
        if slots:
            used, total = slots
            self._reconcile(used)
            limit = min(total, int(c["max_at_once"]))
            self.state["caravans_full"] = used >= limit
            if used >= limit:
                log.info("🐪 Зайнято %d/%d місць (ліміт %d) — чекаю повернення", used, total, limit)
                return self._minutes("check_every_min")

        # 1. Рерол множника
        mult = None
        for attempt in range(int(c["max_rerolls"]) + 1):
            w = await self._open_large(w)
            if attempt == 0:
                # спершу переконатись, що охорони вистачає — інакше рерол марний
                w, enough = await self._guard_available(w)
                if not enough:
                    await self._cancel(w)
                    # охорони нема, а великий караван у дорозі — золото на наступну відправку привезе він,
                    # тож запас іншим завданням не тримаємо (Market.reserve): інакше золото копиться, і
                    # повернення (+77k) переповнює склад. Повернення каравану знімає прапорець.
                    if any(not r.get("safe") for r in self.state.get("caravans_out") or []):
                        self.state["caravans_full"] = True
                    return self._minutes("no_guard_retry_min")
            mult = parse.multiplier(w.text)
            if mult is None:
                raise UnexpectedState("Не бачу множника на екрані каравану")
            self._remember_mult(mult)
            log.info("🎲 Спроба %d: множник ×%.2f (потрібно ≥ ×%.2f)", attempt + 1, mult, c["min_multiplier"])
            if mult >= float(c["min_multiplier"]) - 1e-9:
                break
            if attempt == int(c["max_rerolls"]):
                if c["on_low_multiplier"] == "send":
                    log.info("Ліміт реролів — відправляю з ×%.2f", mult)
                    break
                await self._cancel(w)
                delay = self._minutes("retry_after_low_min")
                log.info("Ліміт реролів вичерпано — повторю через %.0f хв", delay / 60)
                return delay
            self.state["stats"]["rerolls"] += 1
            w = await self._cancel(w)

        # 2. Охорона
        w, guard = await self._set_guard(w)
        if guard is None:
            await self._cancel(w)
            return self._minutes("check_every_min")

        # 3. Золото
        w = await self._set_gold(w)
        load = parse.cargo(w.text) or 0
        min_gold = self._min_gold(idle=used == 0 if used is not None else not self.state.get("caravans_out"))
        if load < min_gold:
            log.info("💰 У караван лягає лише %d золота (мінімум %d) — пропускаю", load, min_gold)
            await self._cancel(w)
            return self._minutes("check_every_min")

        # 4. Відправка
        launch = w.find(data_re=r"_launch_\d+$")
        if self.s.dry_run:
            log.info("[DRY] відправив би караван: %d золота, ×%.2f, охорона %s", load, mult, guard)
            await self._cancel(w)
            return self._minutes("check_every_min")
        w, alert = await self.s.click(w, launch, commit=True)
        if "недостатньо захищений" in w.text.lower():
            confirm = w.find(data_re=r"_lc_\d+$")
            if c["send_underguarded"] and confirm:
                w, alert = await self.s.click(w, confirm, commit=True)
            else:
                log.info("Бот попереджає про слабку охорону — скасовую (send_underguarded: false)")
                back = w.find(data_re=r"_main$")
                if back:
                    w, _ = await self.s.click(w, back)
                await self._cancel(w)
                return self._minutes("check_every_min")
        sent = parse.caravan_sent(w.text)
        if not sent:
            raise UnexpectedState(f"Караван не відправився: {alert or w.short(150)}")

        after = parse.caravan_slots(w.text)
        if after:
            self.state["caravans_full"] = after[0] >= min(after[1], int(c["max_at_once"]))
        travel = parse.travel_minutes(w.text)
        self.state["caravans_out"].append({
            "sent_at": now_iso(), "region": c["region"], "gold": sent,
            "multiplier": mult, "expected": round(sent * mult), "guard": guard, "travel_min": travel,
            "guard_set": getattr(self, "_guard_set", None),
        })
        self.state["stats"]["sent"] += 1
        multi = len(guard_sets(c)) > 1
        log.info("✅ Караван вирушив: %d золота × %.2f, охорона %s%s", sent, mult, guard,
                 f" (схема «{self._guard_set}», дорога {travel} хв)" if multi else "")
        return self._minutes("stagger_min")

    def _remember_mult(self, mult: float) -> None:
        lst = self.state.setdefault("last_multipliers", [])
        lst.append(mult)
        del lst[:-200]

    # --- кроки ---------------------------------------------------------------
    async def _open_large(self, w):
        region = self.c["region"]
        region_btn = f"window_csary_region_{region}"
        type_btn = f"window_csary_type_large_{region}"
        if not w.find(data=region_btn) and not w.find(data=type_btn):
            w, _ = await self.s.click(w, w.find(data="window_csary_send"))
        if not w.find(data=type_btn):
            w, _ = await self.s.click(w, w.find(data=region_btn))
        if not w.find(data=type_btn):
            raise CaravanUnavailable(", ".join(b.text for b in w.buttons) or w.short())
        w, _ = await self.s.click(w, w.find(data=type_btn))
        if "множник прибутку" not in w.text:
            raise UnexpectedState("Не відкрився екран великого каравану")
        return w

    async def _cancel(self, w):
        btn = w.find(data_re=rf"window_csary_{UUID}_cancel$")
        if btn is None:  # ми глибше в меню — спершу назад на основний екран каравану
            back = w.find(data_re=rf"window_csary_{UUID}_main$")
            if back:
                w, _ = await self.s.click(w, back)
                btn = w.find(data_re=rf"window_csary_{UUID}_cancel$")
        w, _ = await self.s.click(w, btn)
        if w.find(data="window_csary_send") is None:
            raise UnexpectedState("Після скасування не повернувся на головний екран двору")
        return w

    def _no_guard_log(self, totals: dict, avail: dict) -> None:
        sets = guard_sets(self.c)
        got = ", ".join(f"{s['name']} {totals.get(s['name'], 0)}/{s['min_total']}" for s in sets)
        have = {v[0]: v[1] for v in avail.values()}
        log.info("🐎 Замало охорони для каравану (набирається: %s). Є: %s", got, have)

    async def _guard_available(self, w):
        w, _ = await self.s.click(w, w.find(data_re=r"_units$"))
        avail = parse.unit_buttons(w)
        limit = (parse.soldiers(w.text) or (None, None))[1]
        chosen, _, totals = choose_guard({k: v[1] for k, v in avail.items()}, self.c, limit)
        if chosen is None:
            self._no_guard_log(totals, avail)
        w, _ = await self.s.click(w, w.find(data_re=rf"window_csary_{UUID}_main$"))
        return w, chosen is not None

    async def _set_guard(self, w):
        w, _ = await self.s.click(w, w.find(data_re=r"_units$"))
        avail = parse.unit_buttons(w)
        limit = (parse.soldiers(w.text) or (None, None))[1]
        chosen, plan, totals = choose_guard({k: v[1] for k, v in avail.items()}, self.c, limit)
        total = sum(plan.values())
        pretty = {avail[k][0]: n for k, n in plan.items()}
        if chosen is None:
            self._no_guard_log(totals, avail)
            w, _ = await self.s.click(w, w.find(data_re=r"_main$"))
            return w, None
        self._guard_set = chosen["name"]
        if len(guard_sets(self.c)) > 1:
            log.info("🛡️ Охорона: схема «%s» (%s), %d бійців", chosen["name"], set_kind(chosen), total)
        for key, n in plan.items():
            w = await self._add_units(w, key, n, avail[key][1])
        w, _ = await self.s.click(w, w.find(data_re=rf"window_csary_{UUID}_main$"))
        on_screen = parse.soldiers(w.text)
        if on_screen and on_screen[0] != total:
            log.warning("Охорона на екрані %d, а планував %d", on_screen[0], total)
        return w, pretty

    def _unit_btn(self, w, key: str):
        for b in w.buttons:
            if re.search(r"_add_[a-z]+$", b.ds):
                m = re.match(r"^(.*?)\s*\(\d+\)\s*$", b.text)
                if m and norm(m.group(1)) == key:
                    return b
        return None

    async def _add_units(self, w, key: str, n: int, available: int):
        w, _ = await self.s.click(w, self._unit_btn(w, key))
        left, clicks = n, 0
        while left > 0 and clicks < 30:
            plus = {}
            for b in w.buttons:
                m = re.fullmatch(r"\+(\d+|All)", b.text.strip())
                if m:
                    plus[m.group(1)] = b
            if not plus:
                again = self._unit_btn(w, key)
                if again is None:
                    break
                w, _ = await self.s.click(w, again)
                clicks += 1
                continue
            if left >= available and "All" in plus:
                btn, step = plus["All"], left
            else:
                steps = sorted(int(k) for k in plus if k != "All" and int(k) <= left)
                if not steps:
                    break
                step = steps[-1]
                btn = plus[str(step)]
            w, _ = await self.s.click(w, btn)
            left -= step
            available -= step
            clicks += 1
        if left > 0:
            log.warning("Не вдалося додати %d юнітів (%s)", left, key)
        back = w.find(data_re=rf"window_csary_{UUID}_units$")
        if back:
            w, _ = await self.s.click(w, back)
        return w

    async def _set_gold(self, w):
        """Вантаж — завжди максимум, який дозволяє гра (до 45 000)."""
        w, _ = await self.s.click(w, w.find(data_re=rf"window_csary_{UUID}_gold$"))
        w, _ = await self.s.click(w, w.find(data_re=r"_gadd_max$"))
        w, _ = await self.s.click(w, w.find(data_re=rf"window_csary_{UUID}_main$"))
        return w


def on_caravan_returned(state: dict, info: dict) -> dict[str, int] | None:
    """Зіставляє повернений караван із відправленим (за очікуваною сумою повернення —
    сума × множник; одна лише сума 45 000 у всіх однакова) і рахує втрати охорони.
    Караван, відправлений вручну, ні з чим не зіставиться — втрати тоді не рахуються."""
    state["caravans_full"] = False
    out = state["caravans_out"]
    state["stats"]["returned"] += 1
    if info.get("returned") and info.get("invested"):
        state["stats"]["profit"] += info["returned"] - info["invested"] + (info.get("bonus") or 0)
    best, best_diff = None, None
    for i, rec in enumerate(out):
        if rec.get("gold") != info.get("invested"):
            continue
        expected = rec.get("expected") or round(rec["gold"] * rec.get("multiplier", 0))
        diff = abs(expected - (info.get("returned") or 0))
        if best_diff is None or diff < best_diff:
            best, best_diff = i, diff
    # повернення = сума × множник точно (45000 × 1.73 = 77850); сусідній множник дає різницю 450,
    # тому допуск лише на округлення
    if best is None or best_diff > 50:
        return None
    match = out.pop(best)
    if info.get("guards") is None:
        return None
    back = {norm(k): v for k, v in info["guards"].items()}
    losses = {}
    for name, n in match["guard"].items():
        lost = n - back.get(norm(name), 0)
        if lost > 0:
            losses[name] = lost       # лише для логу: донайм рахує армію наново (guard_hiring)
    return losses
