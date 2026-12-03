"""Стійкість до зникнення інтернету: мережеві помилки → NetworkDown, очікування зв'язку."""
import asyncio
import copy

import pytest

from grinder.config import DEFAULTS
from grinder.control import Control, StopRequested
from grinder.network import NetworkDown, is_network_error, wait_online
from grinder.session import BotSession, UnexpectedState


def _session():
    cfg = copy.deepcopy(DEFAULTS)
    cfg["clicks"]["rpc_timeout_sec"] = 0.2
    return BotSession(object(), "bot", cfg, Control("/nonexistent"))


def test_call_maps_network_errors():
    s = _session()

    async def boom_conn():
        raise ConnectionError("Cannot send requests while disconnected")

    async def boom_os():
        raise OSError(64, "The specified network name is no longer available")

    async def hang():
        await asyncio.sleep(5)

    async def bug():
        raise KeyError("справжня помилка коду")

    for fn in (boom_conn, boom_os, hang):
        with pytest.raises(NetworkDown):
            asyncio.run(s._call(fn))
    with pytest.raises(KeyError):                       # не мережа — не маскуємо
        asyncio.run(s._call(bug))
    assert not issubclass(NetworkDown, UnexpectedState)  # завдання не «ковтають» відключення


def test_is_network_error():
    assert is_network_error(ConnectionError()) and is_network_error(asyncio.TimeoutError())
    assert is_network_error(OSError()) and not is_network_error(ValueError())


class FlakyClient:
    """Перші offline_rounds перевірок — немає з'єднання, далі get_me ще раз падає, потім усе ок."""
    def __init__(self, offline_rounds=3):
        self.left, self.connected, self.fail_get_me = offline_rounds, False, True
        self.connect_calls = 0

    def is_connected(self):
        return self.connected

    async def connect(self):
        self.connect_calls += 1
        self.left -= 1
        if self.left > 0:
            raise ConnectionError("no network")
        self.connected = True

    async def get_me(self):
        if self.fail_get_me:
            self.fail_get_me = False
            raise ConnectionError("flap")
        return object()


def test_wait_online_waits_until_telegram_answers():
    c = FlakyClient(offline_rounds=3)
    waited = asyncio.run(wait_online(c, Control("/nonexistent"), first_delay=0.01, max_delay=0.02))
    assert c.connected and c.connect_calls == 3 and waited >= 0


def test_wait_online_can_be_stopped(tmp_path):
    ctl = Control(tmp_path)
    (tmp_path / "STOP").write_text("")
    with pytest.raises(StopRequested):
        asyncio.run(wait_online(FlakyClient(offline_rounds=10**6), ctl, first_delay=0.01))


def test_upgrade_does_not_mark_building_broken_on_network_loss():
    import sys
    sys.path.insert(0, "tests")
    import test_tasks as t
    from grinder.tasks.upgrades import UpgradeTask
    cfg, state, world, win, s, market = t.setup(lambda w: {"🏰 Оборона": t.FakeBuilding(w)})
    cfg["upgrades"]["buildings"] = ["Оборона"]

    async def open_window(name):
        raise NetworkDown("WinError 64")
    s.open_window = open_window

    async def go_section(section, fresh=False, want_info=False):
        return None
    s.go_section = go_section
    with pytest.raises(NetworkDown):
        asyncio.run(UpgradeTask(s, cfg, state, market).run_once())
    assert "оборона" not in state["buildings"]          # не «error» на 6 годин


def test_market_lets_network_loss_through():
    import sys
    sys.path.insert(0, "tests")
    import test_tasks as t
    cfg, state, world, win, s, market = t.setup(lambda w: {"Ринок": t.FakeMarket(w)}, food=0)

    async def open_window(name):
        raise NetworkDown("router off")
    s.open_window = open_window
    with pytest.raises(NetworkDown):
        asyncio.run(market.ensure({"food": 5000}, keep_gold=0))


def test_main_loop_survives_outage(tmp_path, monkeypatch, caplog):
    """Повний run(): завдання ловить відключення інтернету → гріндер чекає і продовжує, а не падає."""
    import argparse
    import logging
    import types as pytypes
    import telethon
    import grinder.app as app

    (tmp_path / "config.yaml").write_text(
        "caravans: {enabled: false}\nupgrades: {enabled: false}\nguard_hiring: {enabled: false}\n"
        "army: {enabled: false}\nfleet: {enabled: false}\nacademy: {enabled: false}\n"
        "storage: {enabled: false}\nfood_reserve: {enabled: false}\n"
        "alchemy: {enabled: true}\nkeep_awake: false\nlog_file: grinder.log\n", encoding="utf-8")
    monkeypatch.setenv("TG_API_ID", "1")
    monkeypatch.setenv("TG_API_HASH", "x")

    class FakeClient:
        def __init__(self, *a, **kw):
            self.kw, self.connected, self.offline = kw, True, 0
        async def start(self): pass
        async def get_entity(self, name): return "bot"
        def add_event_handler(self, *a): pass
        async def iter_messages(self, *a, **kw):
            if False:
                yield None
        def is_connected(self): return self.connected
        async def connect(self):
            self.offline -= 1
            if self.offline <= 0:
                self.connected = True
        async def get_me(self):
            if not self.connected:
                raise ConnectionError("offline")
            return pytypes.SimpleNamespace(id=1)
        async def disconnect(self): pass

    clients = []
    monkeypatch.setattr(telethon, "TelegramClient", lambda *a, **kw: clients.append(FakeClient(*a, **kw)) or clients[-1])

    calls = []

    class FlakyAlchemy:
        def __init__(self, s, cfg, state):
            self.s = s
        async def run_once(self):
            calls.append(len(calls))
            if len(calls) == 1:
                clients[0].connected, clients[0].offline = False, 3     # світло зникло
                raise NetworkDown("WinError 64")
            if len(calls) == 2:
                (tmp_path / "STOP").write_text("")                      # після відновлення — стоп
            return 1.0
    monkeypatch.setattr(app, "AlchemyTask", FlakyAlchemy)

    async def fast_wait(client, control, **kw):
        return await wait_online(client, control, first_delay=0.01, max_delay=0.01)
    monkeypatch.setattr(app, "wait_online", fast_wait)
    monkeypatch.setattr(app, "rnd", lambda v: 0.2)           # без довгих пауз у тесті

    args = argparse.Namespace(config="config.yaml", live=False, dry_run=True, once=False, task=None,
                              verbose=False, data=str(tmp_path), login=False, backup=False, restore=None,
                              watch=False, record=False)
    caplog.set_level(logging.INFO, logger="grinder")
    asyncio.run(app.run(args))
    text = caplog.text
    assert "Зв'язок зник" in text and "Зв'язок відновлено" in text
    assert len(calls) >= 2                                   # після відключення завдання працювало далі
    assert "помилок підряд" not in text
    assert clients[0].kw["connection_retries"] == -1 and clients[0].kw["catch_up"] is True
