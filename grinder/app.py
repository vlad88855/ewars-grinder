from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
import time
from pathlib import Path

from . import __version__, parse
from .config import ConfigError, api_credentials, load_config, load_dotenv
from .control import Control, StopRequested
from .network import NetworkDown, is_network_error, wait_online
from .session import BotSession, UnexpectedState
from .state import JsonStateStore, now_iso
from .tasks.academy import AcademyTask
from .tasks.alchemy import AlchemyTask
from .tasks.army import ArmyTask
from .tasks.safe_caravan import on_safe_returned
from .tasks.horde import caravan_mode, is_horde_intercept, on_horde, set_mode
from .tasks.caravan import CaravanTask, GuardConfigError, check_guard_sets, on_caravan_returned
from .tasks.fleet import FleetTask
from .tasks.food import FoodTask
from .tasks.guard_hiring import GuardHiringTask
from .tasks.market import Market
from .tasks.storage import StorageTask
from .tasks.upgrades import UpgradeTask

from .portable import SingleInstance, data_dir, make_backup, restore_backup, resolve
from .util import keep_awake, rnd, setup_chat_log, setup_logging

# Завдання = розділи config.yaml; порядок = пріоритет у межах одного проходу. Алхімік перший: спроба
# раз на 2 год коштує лише 2 500, а інакше решта встигає витратити золото і він «не вміщається».
# Запас їжі — одразу за ним: голод б'є по моралі (а з нею по охороні караванів).
TASK_NAMES = ["alchemy", "storage", "food_reserve", "caravans", "upgrades", "guard_hiring", "army", "fleet",
              "academy"]


def task_ready(name: str, tasks, next_at: dict, ran: set, now: float) -> bool:
    """Чи запускати завдання в цьому проході. Охорона караванів має перевагу над армією: вона
    запускається щоразу, коли настав час армії (у TASK_NAMES вона йде перед нею), а армія без
    охорони в тому самому проході не запускається — перенесеться на наступний прохід."""
    if name == "guard_hiring" and "army" in tasks and now >= next_at["army"]:
        return True
    if name == "army" and "guard_hiring" in tasks and "guard_hiring" not in ran:
        return False
    return now >= next_at[name]

log = logging.getLogger("grinder")

# хто витрачає золото — після каравану (і при переповненні) йдуть у тому самому проході, одразу
# за караваном (порядок TASK_NAMES): спершу новий повний караван, потім усе, що лишилось понад запас
GOLD_SPENDERS = ("upgrades", "guard_hiring", "army", "fleet", "academy")


def wake_after(reasons: set, tasks, next_at: dict, state: dict, cfg: dict, now: float) -> None:
    """Позачергово запланувати завдання після події: повернувся караван / склад переповнений."""
    def soon(name: str, at: float) -> None:
        if name in tasks:
            next_at[name] = min(next_at[name], at)

    spend_at = None
    if "caravan" in reasons:
        soon("storage", now + rnd([10, 30]))      # караван привіз золото на склад — перевірити місце
        if "caravans" in tasks:
            soon("caravans", now + rnd(cfg["caravans"]["after_return_delay_sec"]))
            spend_at = next_at["caravans"]
            # алхімік, що чекав на золото, іде в тому самому проході
            if state.get("alchemy_wants_gold"):
                soon("alchemy", spend_at)
        else:
            spend_at = now + rnd([20, 60])
    if "overflow" in reasons:
        at = now + rnd([20, 60])
        soon("storage", at)
        soon("caravans", at)                       # новий караван забирає золото зі складу
        spend_at = min(spend_at, next_at.get("caravans", at)) if spend_at else next_at.get("caravans", at)
    if spend_at is not None:
        for name in GOLD_SPENDERS:
            soon(name, spend_at)


def parse_args():
    p = argparse.ArgumentParser(prog="grinder", description=f"Гріндер для @ewars_bot, v{__version__}")
    p.add_argument("-c", "--config", default="config.yaml")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="реально натискати (live: true)")
    mode.add_argument("--dry-run", action="store_true", help="лише показувати, що зробив би")
    p.add_argument("--once", action="store_true", help="виконати кожне завдання один раз і вийти")
    p.add_argument("--task", choices=TASK_NAMES, action="append",
                   help="запустити лише вказані завдання")
    p.add_argument("-v", "--verbose", action="store_true", help="детальний лог у консолі")
    p.add_argument("--watch", action="store_true",
                   help="лише спостерігати: нічого не натискати, писати все з чату з ботом у bot_live.jsonl")
    p.add_argument("--record", action="store_true",
                   help="працювати як звичайно і паралельно писати все в bot_live.jsonl")
    p.add_argument("--data", help="папка з даними (config.yaml, .env, сесія, стан); "
                                  "за замовчуванням GRINDER_DATA або поточна папка")
    p.add_argument("--login", action="store_true", help="лише увійти в Telegram (створити сесію) і вийти")
    p.add_argument("--backup", action="store_true", help="запакувати дані для перенесення в zip і вийти")
    p.add_argument("--restore", metavar="ZIP", help="розпакувати бекап у папку даних і вийти")
    return p.parse_args()


def status_text(cfg, state, control) -> str:
    r = state.get("resources", {})
    st = state["stats"]
    mults = state.get("last_multipliers", [])[-10:]
    lines = [
        f"🤖 Гріндер: {'LIVE' if cfg['live'] else 'DRY-RUN'}"
        f"{' ⏸️ пауза' if control.paused else ''}",
        f"💰 {r.get('gold', '?')} 🍗 {r.get('food', '?')} 🪵 {r.get('materials', '?')} "
        f"📦 {r.get('storage', '?')}/{r.get('storage_cap', '?')}",
        f"🐪 Каравани: {caravan_mode(cfg, state)}"
        f"{' (auto; орда перехоплювала: ' + str((state.get('horde') or {}).get('at', '—'))[:16] + ')' if str(cfg['caravans'].get('mode')).lower() == 'auto' else ''}",
        f"🐪 У дорозі: {len(state['caravans_out'])} | відправлено {st['sent']}, "
        f"повернулось {st['returned']}, прибуток {st['profit']}",
        f"🎲 Реролів: {st['rerolls']} | останні: {', '.join(f'{m:.2f}' for m in mults) or '—'}",
        f"🏗️ Покращень: {st['upgrades']} | чекають ресурсів: {', '.join(state.get('upgrades_waiting') or []) or '—'}",
        f"🪖 Донайнято: {st.get('hired', 0)} | ♟️ внесків: {st.get('academy', 0)} | "
        f"🔮 спроб: {st.get('alchemy_tries', 0)}, 💎 +{st.get('diamonds_made', 0)} | "
        f"🏪 на ринку: {st.get('market_gold', 0)} золота",
    ]
    fr = state.get("food_rates") or {}
    if fr:
        lines.append(f"🍗 Їжа: +{fr.get('production')}/хв, їдять {fr.get('consumption')}/хв, "
                     f"після черги {fr.get('projected') or '?'}/хв | докуплено {st.get('food_bought', 0)}")
    if state.get("shipyard_waiting") or st.get("ships"):
        lines.append(f"⚓ Кораблів замовлено: {st.get('ships', 0)} | "
                     f"до цілі: {', '.join(state.get('shipyard_waiting') or []) or '✅'}")
    if state.get("army_waiting"):
        lines.append(f"🛡️ Армія до мінімуму (бракує золота): {', '.join(state['army_waiting'])}")
    gs = state.get("guard_sets")
    if gs and cfg["guard_hiring"]["enabled"]:
        lines.append(f"🐎 Охорона караванів: комплектів {gs.get('sets')}/{gs.get('limit')}")
    if state.get("reinforce_waiting"):
        lines.append(f"🐎 Охорона чекає золота (флот і армія чекають): {', '.join(state['reinforce_waiting'])}")
    if state.get("army_blocked"):
        lines.append(f"🛡️ Армія до мінімуму (чекає черги/ціни): {', '.join(state['army_blocked'])}")
    return "\n".join(lines)


async def run(args) -> None:
    from telethon import TelegramClient

    workdir = data_dir(args.data)
    load_dotenv(workdir / ".env")
    try:
        cfg = load_config(resolve(workdir, args.config))
        guard_warnings = check_guard_sets(cfg["caravans"])
    except (ConfigError, GuardConfigError) as e:
        print(f"Помилка в config.yaml: {e}", file=sys.stderr)
        raise SystemExit(2)
    if args.live:
        cfg["live"] = True
    elif args.dry_run:
        cfg["live"] = False
    setup_logging(resolve(workdir, cfg["log_file"]), args.verbose)
    setup_chat_log(str(resolve(workdir, cfg["chat_log"])) if cfg.get("chat_log") else None)
    log.debug("Папка даних: %s", workdir)
    for wmsg in guard_warnings:
        log.warning("⚠️ caravans.guard: %s", wmsg)

    lock = SingleInstance(workdir / "grinder.lock")
    if not lock.acquire():
        log.error("У папці %s вже працює інший гріндер — другий не запускаю.", workdir)
        return

    control = Control(workdir)
    control.clear_stale_stop_file()
    control.install_signals()

    store = JsonStateStore(resolve(workdir, cfg["state_file"]))
    state = store.load()

    if cfg["keep_awake"] and keep_awake(True):
        log.info("💡 Комп'ютер не засинатиме, поки гріндер працює (екран може гаснути)")
    api_id, api_hash = api_credentials()
    # connection_retries=-1: перепідключатися без кінця (світло/роутер зникли на години);
    # catch_up: після повернення зв'язку отримати пропущені події (повернення караванів тощо)
    client = TelegramClient(str(resolve(workdir, cfg["session_name"])), api_id, api_hash,
                            connection_retries=-1, retry_delay=15, auto_reconnect=True,
                            catch_up=True)
    if args.login:
        await client.start()
    else:
        while True:     # старт без інтернету — не вихід, а очікування мережі
            try:
                await asyncio.wait_for(client.start(), 120)
                break
            except Exception as e:
                if not is_network_error(e):
                    raise
                log.warning("📡 Немає зв'язку з Telegram (%s) — чекаю мережу…", e or type(e).__name__)
                try:
                    await client.disconnect()
                except Exception:
                    pass
                await control.sleep(30)

    async def net_retry(fn):
        """Виконати крок запуску; якщо мережа зникла — дочекатися й повторити."""
        while True:
            try:
                return await fn()
            except Exception as e:
                if not is_network_error(e):
                    raise
                log.warning("📡 Зв'язок зник під час запуску (%s) — чекаю…", e)
                await wait_online(client, control)

    if args.login:
        me = await client.get_me()
        log.info("✅ Увійшов як %s (id %s). Сесію збережено — тепер можна запускати гріндер.",
                 getattr(me, "username", None) or getattr(me, "first_name", "?"), me.id)
        await client.disconnect()
        return
    try:
        bot = await net_retry(lambda: client.get_entity(cfg["bot"]))
        session = BotSession(client, bot, cfg, control)
        wake = asyncio.Event()
        wake_reasons: set[str] = set()
        last_overflow_wake = [0.0]

        def on_event(view, kind):
            food = parse.food_overview(view.text)
            if food:
                state["food_rates"] = dict(food, at=now_iso())
            res = parse.resources(view.text)
            if res:
                state["resources"].update(res, at=now_iso())
                state["resources"]["seq"] = state["resources"].get("seq", 0) + 1
                st, cap = state["resources"].get("storage"), state["resources"].get("storage_cap")
                ratio = float(cfg["market"]["overflow_ratio"])
                if st and cap and st >= cap * ratio and time.time() - last_overflow_wake[0] > 300:
                    last_overflow_wake[0] = time.time()
                    log.info("📦 Склад %d/%d — позачергово звільняю місце (%s)", st, cap,
                             ", ".join(n for n, on in (("продаж", cfg["storage"]["enabled"]),
                                                       ("покращення", cfg["upgrades"]["enabled"]),
                                                       ("академія", cfg["academy"]["enabled"])) if on)
                             or "нічим: storage, upgrades і academy вимкнено")
                    wake_reasons.add("overflow")
                    wake.set()
            if kind != "NEW":
                return
            ret = parse.caravan_returned(view.text)
            if ret:
                losses = on_caravan_returned(state, ret)
                log.info("🏠 Караван повернувся: %s → %s золота%s", ret["invested"], ret["returned"],
                         f", втрати {losses}" if losses else "")
                store.save(state)
                wake_reasons.add("caravan")
                wake.set()
            elif (safe_ret := parse.safe_returned(view.text)):
                on_safe_returned(state, safe_ret)
                log.info("🏠 Безпечні каравани повернулись (%s): %s/%s, доставлено %s, прибуток %s",
                         safe_ret["region"], safe_ret["back"], safe_ret["of"], safe_ret["delivered"],
                         safe_ret["profit"])
                store.save(state)
                wake_reasons.add("caravan")
                wake.set()
            elif is_horde_intercept(view.text):
                if on_horde(cfg, state):
                    log.warning("🚩 Велика орда перехопила караван — далі лише безпечні каравани "
                                "(назад — !large у Збережених)")
                    wake_reasons.add("caravan")
                    wake.set()
                else:
                    log.warning("🚩 Велика орда перехопила караван (режим караванів: %s)",
                                caravan_mode(cfg, state))
                store.save(state)
            elif "На Ваш караван напали" in view.text:
                log.info("⚔️ На караван напали (бій триває)")
            elif parse.storage_overflow_msg(view.text):
                log.warning("📦 Склад переповнений — ресурси згоряють!")

        session.listeners.append(on_event)
        if args.watch or args.record or cfg.get("record_bot"):
            session.record_path = str(resolve(workdir, "bot_live.jsonl"))
            log.info("📝 Записую все з чату з ботом у %s", session.record_path)
            if args.watch:
                session.listeners.append(
                    lambda v, kind: log.info("%s %s #%d: %s", kind, "Я " if v.out else "БОТ", v.id,
                                             v.short(100)) if kind == "NEW" or not v.out else None)
        await net_retry(session.start)
        def mode_cmd(mode):
            def run():
                reply = set_mode(cfg, state, mode)
                store.save(state)
                wake_reasons.add("caravan")
                wake.set()
                return reply
            return run
        await net_retry(lambda: control.attach_telegram(
            client, lambda: status_text(cfg, state, control),
            {"!large": mode_cmd("large"), "!safe": mode_cmd("safe")}))

        market = Market(session, cfg, state)
        factories = {
            "caravans": lambda: CaravanTask(session, cfg, state),
            "upgrades": lambda: UpgradeTask(session, cfg, state, market),
            "guard_hiring": lambda: GuardHiringTask(session, cfg, state, market),
            "army": lambda: ArmyTask(session, cfg, state, market),
            "fleet": lambda: FleetTask(session, cfg, state, market),
            "alchemy": lambda: AlchemyTask(session, cfg, state),
            "academy": lambda: AcademyTask(session, cfg, state, market),
            "food_reserve": lambda: FoodTask(session, cfg, state, market),
            "storage": lambda: StorageTask(session, cfg, state, market),
        }
        selected = set(args.task or [])
        tasks = {}
        for name in TASK_NAMES:   # порядок = пріоритет у межах одного проходу
            if (name in selected) if selected else cfg[name]["enabled"]:
                tasks[name] = factories[name]()
        if "guard_hiring" not in tasks:
            state["reinforce_waiting"] = []   # інакше старий запис назавжди зупинив би армію
        if args.watch:
            log.info("👀 Режим спостерігача: гріндер нічого не натискає. Грайте самі; "
                     "зупинка — Ctrl+C, файл STOP або !stop.")
            while True:
                await control.sleep(3600)
        if not tasks:
            log.error("Немає увімкнених завдань (перевірте config.yaml)")
            return

        log.info("Старт v%s: %s, завдання: %s. Зупинка: Ctrl+C, файл STOP або !stop у Збережених.",
                 __version__, "LIVE" if cfg["live"] else "DRY-RUN (нічого не витрачає)", ", ".join(tasks))
        next_at = {name: 0.0 for name in tasks}
        errors_in_row = 0

        while True:
            await control.wait_if_paused()
            ran: set[str] = set()
            for name, task in tasks.items():
                if not task_ready(name, tasks, next_at, ran, time.time()):
                    continue
                ran.add(name)
                await control.wait_if_paused()
                try:
                    delay = await task.run_once()
                    errors_in_row = 0
                except StopRequested:
                    raise
                except UnexpectedState as e:
                    errors_in_row += 1
                    log.warning("⚠️ %s: %s", name, e)
                    await session.recover()
                    delay = 120 * errors_in_row
                except Exception as e:
                    if is_network_error(e):
                        # зник інтернет/світло — це не помилка гріндера: чекаємо і продовжуємо
                        store.save(state)
                        log.warning("📡 Зв'язок зник (%s: %s). Чекаю, поки повернеться…", name, e)
                        waited = await wait_online(client, control)
                        log.info("📡 Зв'язок відновлено (не було %.0f хв). Продовжую.", waited / 60)
                        await session.recover()
                        delay = rnd([10, 40])
                        if waited > 300:   # за довгу перерву каравани/алхімік могли «дозріти»
                            for n in next_at:
                                next_at[n] = min(next_at[n], time.time() + rnd([30, 120]))
                    else:
                        errors_in_row += 1
                        log.exception("Помилка в завданні %s", name)
                        await session.recover()
                        delay = 120 * errors_in_row
                next_at[name] = time.time() + delay
                store.save(state)
                if errors_in_row >= int(cfg["max_errors_in_row"]):
                    if cfg["on_too_many_errors"] == "stop":
                        control.request_stop(f"{errors_in_row} помилок підряд — перевірте grinder.log")
                        control.check_stop()
                    pause = float(cfg["error_pause_min"]) * 60
                    log.warning("⚠️ %d помилок підряд — пауза %.0f хв, потім пробую знову "
                                "(перевірте grinder.log)", errors_in_row, pause / 60)
                    await session.recover()
                    await control.sleep(pause)
                    errors_in_row = 0
            if args.once:
                break
            sleep_for = max(1.0, min(next_at.values()) - time.time())
            log.info("💤 Наступна дія через %.0f хв", sleep_for / 60)
            if await control.sleep(sleep_for, wake=wake):
                wake.clear()
                reasons, _ = set(wake_reasons), wake_reasons.clear()
                wake_after(reasons, tasks, next_at, state, cfg, time.time())
    except StopRequested as e:
        log.info("Зупинено: %s", e)
    finally:
        store.save(state)
        if "session" in locals():
            session.cancel_background()
            try:
                await asyncio.wait_for(session.close_window(force=True), 15)
            except Exception:
                pass
        try:
            await asyncio.wait_for(client.disconnect(), 10)
        except Exception:
            pass
        if cfg["keep_awake"]:
            keep_awake(False)
        log.info("Стан збережено у %s. Бувай!", cfg["state_file"])
        lock.release()


def main() -> None:
    """Коди виходу: 0 — штатна зупинка; 1 — збій (run.bat/run.sh/systemd перезапустять);
    2 — помилка налаштувань (перезапуск не допоможе)."""
    args = parse_args()
    if args.backup or args.restore:
        workdir = data_dir(args.data)
        cfg = load_config(resolve(workdir, args.config))
        if args.backup:
            path = make_backup(workdir, cfg, args.config)
            print(f"✅ Бекап: {path}\n⚠️ Там сесія Telegram і ключі API — нікому не передавайте.")
        else:
            for line in restore_backup(workdir, Path(args.restore)):
                print(line)
        return
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print("Аварійна зупинка (стан уже збережено перед виходом).")
    except StopRequested:
        pass
    except SystemExit:
        raise
    except Exception:
        logging.getLogger("grinder").exception("Гріндер аварійно завершився")
        sys.exit(1)
