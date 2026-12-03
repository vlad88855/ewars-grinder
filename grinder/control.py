"""Керування гріндером: стоп / пауза.

Способи зупинити:
  * Ctrl+C у консолі (вдруге — аварійно, одразу);
  * створити файл STOP у робочій папці;
  * написати `!stop` у «Збережені повідомлення» (Saved Messages) з телефона.
Пауза: файл PAUSE або `!pause` / `!resume`. Статус: `!status`. Каравани (mode: auto): `!large` / `!safe`.
"""
from __future__ import annotations

import asyncio
import logging
import signal
import time
from pathlib import Path

log = logging.getLogger("grinder")


class StopRequested(Exception):
    pass


class Control:
    def __init__(self, workdir: str | Path = "."):
        self.workdir = Path(workdir)
        self.stop_flag = False
        self.stop_reason = ""
        self.remote_paused = False
        self._pause_announced = False

    # --- стан -----------------------------------------------------------
    @property
    def stop_file(self) -> Path:
        return self.workdir / "STOP"

    @property
    def pause_file(self) -> Path:
        return self.workdir / "PAUSE"

    def request_stop(self, reason: str) -> None:
        if not self.stop_flag:
            log.warning("🛑 Зупинка: %s. Завершую поточний крок…", reason)
        self.stop_flag = True
        self.stop_reason = reason

    def _poll_files(self) -> None:
        if not self.stop_flag and self.stop_file.exists():
            self.request_stop("знайдено файл STOP")

    @property
    def paused(self) -> bool:
        return self.remote_paused or self.pause_file.exists()

    def clear_stale_stop_file(self) -> None:
        if self.stop_file.exists():
            self.stop_file.unlink()
            log.info("Видалив старий файл STOP із минулого запуску.")

    # --- точки перевірки -----------------------------------------------------
    def check_stop(self) -> None:
        self._poll_files()
        if self.stop_flag:
            raise StopRequested(self.stop_reason)

    async def wait_if_paused(self) -> None:
        """Пауза діє між завданнями (щоб не кидати вікно гри посеред дії)."""
        while True:
            self.check_stop()
            if not self.paused:
                if self._pause_announced:
                    log.info("▶️ Продовжую роботу.")
                    self._pause_announced = False
                return
            if not self._pause_announced:
                log.info("⏸️ Пауза (видаліть файл PAUSE або напишіть !resume).")
                self._pause_announced = True
            await asyncio.sleep(1)

    async def sleep(self, seconds: float, wake: asyncio.Event | None = None) -> bool:
        """Сон, який перериває стоп. Повертає True, якщо розбудила подія `wake`."""
        end = time.monotonic() + max(0.0, seconds)
        while True:
            self.check_stop()
            if wake is not None and wake.is_set():
                return True
            left = end - time.monotonic()
            if left <= 0:
                return False
            await asyncio.sleep(min(1.0, left))

    # --- Ctrl+C ---------------------------------------------------------------
    def install_signals(self) -> None:
        """Ctrl+C (SIGINT) і SIGTERM (systemctl stop / docker stop) — м'яка зупинка."""
        def on_int(signum, frame):
            if self.stop_flag:
                raise KeyboardInterrupt
            self.request_stop("Ctrl+C (натисніть ще раз для аварійного виходу)")

        def on_term(signum, frame):
            self.request_stop("сигнал зупинки від системи (SIGTERM)")

        signal.signal(signal.SIGINT, on_int)
        if hasattr(signal, "SIGTERM"):
            try:
                signal.signal(signal.SIGTERM, on_term)
            except (ValueError, OSError):
                pass

    install_sigint = install_signals   # стара назва

    # --- команди з Saved Messages --------------------------------------------
    async def attach_telegram(self, client, status_fn, commands: dict | None = None) -> None:
        """commands: {"!large": fn() -> відповідь} — додаткові команди."""
        from telethon import events

        me = await client.get_me()

        async def on_cmd(ev):
            cmd = (ev.raw_text or "").strip().lower()
            if cmd == "!stop":
                self.request_stop("команда !stop")
                await ev.reply("🛑 Гріндер зупиняється.")
            elif cmd == "!pause":
                self.remote_paused = True
                await ev.reply("⏸️ Пауза після поточного кроку. !resume — продовжити.")
            elif cmd == "!resume":
                self.remote_paused = False
                await ev.reply("▶️ Продовжую.")
            elif cmd == "!status":
                await ev.reply(status_fn())
            elif commands and cmd in commands:
                await ev.reply(commands[cmd]())

        client.add_event_handler(on_cmd, events.NewMessage(chats=me.id, outgoing=True))
