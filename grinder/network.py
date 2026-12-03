"""Стійкість до зникнення інтернету (відключення світла, роутер, сон комп'ютера).

Ідея: втрата зв'язку — НЕ помилка гріндера. Він не рахує її в max_consecutive_errors,
нічого не помічає як «зламане», а просто чекає, поки Telegram знову відповідає, і продовжує.
"""
from __future__ import annotations

import asyncio
import logging
import time

log = logging.getLogger("grinder")


class NetworkDown(Exception):
    """Немає зв'язку з Telegram. Навмисно НЕ підклас UnexpectedState — щоб завдання
    його не «ковтали» (не позначали будівлі зламаними тощо), а він дійшов до головного циклу."""


def is_network_error(e: BaseException) -> bool:
    if isinstance(e, NetworkDown):
        return True
    if isinstance(e, (ConnectionError, OSError, asyncio.TimeoutError, asyncio.IncompleteReadError)):
        return True
    name = type(e).__name__
    # RPC-помилки Telethon, що означають проблеми сервера/мережі, а не наші
    return name in ("TimedOutError", "ServerError", "RpcCallFailError", "RpcMcgetFailError")


async def wait_online(client, control, *, first_delay: float = 15, max_delay: float = 120,
                      probe_timeout: float = 30) -> float:
    """Чекати, поки Telegram знову відповідає на запити. Повертає, скільки секунд чекали.
    Перериває лише стоп (StopRequested із control.sleep / check_stop)."""
    start = time.monotonic()
    delay = first_delay
    last_note = start
    while True:
        control.check_stop()
        try:
            if not client.is_connected():
                await asyncio.wait_for(client.connect(), probe_timeout * 2)
            if client.is_connected():
                await asyncio.wait_for(client.get_me(), probe_timeout)
                return time.monotonic() - start
        except Exception as e:
            if not is_network_error(e):
                log.debug("wait_online: %r", e)
        now = time.monotonic()
        if now - last_note >= 600:
            log.info("📡 Досі немає зв'язку (%.0f хв). Чекаю далі…", (now - start) / 60)
            last_note = now
        await control.sleep(delay)
        delay = min(max_delay, delay * 1.5)
