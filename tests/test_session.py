"""BotSession проти фейкового клієнта Telegram: навігація панеллю, вікна, кліки, заборонені кнопки."""
import asyncio
import copy

import pytest
from telethon import types

from grinder.config import DEFAULTS
from grinder.control import Control, StopRequested
from grinder.session import BotSession, UnexpectedState


def kb(*labels):
    return types.ReplyKeyboardMarkup([types.KeyboardButtonRow([types.KeyboardButton(l, types.ButtonTypeDefault())])
                                      for l in labels])


def inline(*pairs):
    return types.ReplyInlineMarkup([types.KeyboardInlineButtonRow(
        [types.KeyboardInlineButton(t, types.InlineButtonTypeCallback(d.encode()))]) for t, d in pairs])


class Msg:
    def __init__(self, client, mid, text, markup=None, out=False):
        self.client, self.id, self.raw_text, self.reply_markup, self.out = client, mid, text, markup, out

    async def click(self, data):
        self.client.clicked.append(data.decode())
        await self.client.on_click(self, data.decode())
        await asyncio.sleep(self.client.answer_delay)   # «повільна відповідь на callback»
        if self.client.answer_error:
            raise self.client.answer_error             # напр. зник інтернет, поки чекали відповідь
        return self.client.answer


class FakeClient:
    MAIN = ("🏢 Адміністрація", "🛡️ Армія", "📈 Економіка", "🏭 Виробництво", "🏛 Наука")

    def __init__(self):
        self.handlers, self.next_id, self.sent, self.clicked = [], 10, [], []
        self.answer_delay, self.answer, self.answer_error = 0, None, None
        self.poll_error, self.edit_delay = None, 0
        self.server, self.drop_edits = {}, False
        self.session = None

    def add_event_handler(self, fn, ev):
        self.handlers.append((fn, type(ev).__name__))

    async def iter_messages(self, bot, limit):
        yield Msg(self, 1, "📜 Ви увійшли до 🏠 Головне меню", kb(*self.MAIN))

    async def get_messages(self, bot, ids):
        if self.poll_error:
            raise self.poll_error
        return self.server.get(ids)

    def _id(self):
        self.next_id += 1
        return self.next_id

    async def bot_says(self, text, markup=None):
        await self.session._store(Msg(self, self._id(), text, markup), "NEW")

    async def send_message(self, bot, text):
        m = Msg(self, self._id(), text, out=True)
        self.sent.append(text)
        await self.session._store(m, "NEW")
        asyncio.get_running_loop().create_task(self.respond(text))
        return m

    async def respond(self, text):
        await asyncio.sleep(0.01)
        if text == "🏠 На головну":
            await self.bot_says("📜 Ви увійшли до 🏠 Головне меню", kb(*self.MAIN))
        elif text == "📈 Економіка":
            await self.bot_says("📜 Ви увійшли до 📈 Економіка", kb("🐪 Чумацький двір", "🏪 Ринок", "🏠 На головну"))
            await self.bot_says("💰 Економіка\n🏗️ Активні покращення будівель\n🐪 Чумацький двір: 9→10 ⌛️ 1d",
                                inline(("🔄 Оновити", "refresh_window_economy")))
        elif text == "🐪 Чумацький двір":
            await self.bot_says("🐪 Чумаки вітають Вас!", kb("📜 Відкрито вікно [🐪 Чумацький двір]",
                                                           "❌ Закрити вікно [🐪 Чумацький двір]"))
            self.window = Msg(self, self._id(), "🐪 Чумацький двір — Рівень 9\nМісця для караванів: 0/9",
                              inline(("🐪 Відправити караван", "window_csary_send"),
                                     ("⚡ Прискорити — 36 💎", "window_csary_speedup_abc")))
            await self.session._store(self.window, "NEW")
        elif text == "🏛 Наука":
            await self.bot_says("📜 Ви увійшли до 🏛 Наука", kb("💎 Дім Алхіміка", "♟️ Військова академія",
                                                              "🔭 Обсерваторія", "🏠 На головну"))
        elif text == "🔭 Обсерваторія":
            await self.bot_says("🔭 Астроном вітає Вас!", kb("📜 Відкрито вікно [🔭 Обсерваторія]",
                                                            "❌ Закрити вікно [🔭 Обсерваторія]"))
            self.window = Msg(self, self._id(), "🔭 Обсерваторія\nРівень: 1\nЗірки сьогодні мовчать.")
            await self.session._store(self.window, "NEW")
        elif text == "♟️ Військова академія":
            await self.bot_says("♟️ Військова академія", kb("📜 Відкрито вікно [♟️ Військова академія]",
                                                          "❌ Закрити вікно [♟️ Військова академія]"))
            # вікно відкрилось на підекрані, де назви академії немає
            self.window = Msg(self, self._id(), "💰 Поповнення бюджету Академії\nПоточний бюджет: 12 внесків",
                              inline(("⬅️ Назад", "window_militaryacademy_research")))
            await self.session._store(self.window, "NEW")
        elif text.startswith("❌ Закрити вікно"):
            await self.session._store(Msg(self, self.window.id, self.window.raw_text), "EDIT")
            await self.bot_says("👋 До побачення! 🐫", kb("🐪 Чумацький двір", "🏪 Ринок", "🏠 На головну"))

    async def on_click(self, msg, data):
        await asyncio.sleep(0.01 + self.edit_delay)
        if data == "window_csary_send":
            edited = Msg(self, msg.id, "🗺️ Оберіть торговий регіон",
                         inline(("🕌 Левантійські порти", "window_csary_region_Levantine")))
            self.server[msg.id] = edited
            if not self.drop_edits:
                await self.session._store(edited, "EDIT")


def make(dry=False):
    cfg = copy.deepcopy(DEFAULTS)
    cfg["live"] = not dry
    cfg["clicks"].update(delay_sec=[0, 0], reply_timeout_sec=2, edit_timeout_sec=1, plain_window_grace_sec=0.3)
    client = FakeClient()
    s = BotSession(client, "bot", cfg, Control("/nonexistent"))
    client.session = s
    return s, client


def test_open_click_close():
    async def go():
        s, c = make()
        await s.start()
        w = await s.open_window("Чумацький двір")
        assert w.text.startswith("🐪 Чумацький двір")
        assert c.sent == ["📈 Економіка", "🐪 Чумацький двір"]
        assert s.window_close_text == "❌ Закрити вікно [🐪 Чумацький двір]"
        w2, _ = await s.click(w, w.find(data="window_csary_send"))
        assert "регіон" in w2.text and w2.find(data="window_csary_region_Levantine")
        with pytest.raises(UnexpectedState):         # стара кнопка вже зникла
            await s.click(w, w.find(data="window_csary_send"))
        await s.close_window()
        assert s.window_close_text is None and c.sent[-1].startswith("❌ Закрити вікно")
        info = await s.go_section("Економіка", fresh=True, want_info=True)
        assert info and "Активні покращення" in info.text
    asyncio.run(go())


def test_never_click_diamonds():
    async def go():
        s, c = make()
        await s.start()
        w = await s.open_window("Чумацький двір")
        with pytest.raises(UnexpectedState):
            await s.click(w, w.find(data_re="speedup"))
        assert c.clicked == []
    asyncio.run(go())


def test_dry_run_commit_not_sent():
    async def go():
        s, c = make(dry=True)
        await s.start()
        w = await s.open_window("Чумацький двір")
        await s.click(w, w.find(data="window_csary_send"), commit=True)
        assert c.clicked == []
    asyncio.run(go())


def test_stop_file(tmp_path):
    async def go():
        s, c = make()
        s.control = Control(tmp_path)
        await s.start()
        (tmp_path / "STOP").write_text("")
        with pytest.raises(StopRequested):
            await s.open_window("Чумацький двір")
        assert c.sent == []
    asyncio.run(go())


def test_window_recognized_by_data_prefix():
    async def go():
        s, c = make()
        await s.start()
        w = await s.open_window("Військова академія")
        assert w.text.startswith("💰 Поповнення бюджету")
        assert c.sent == ["🏛 Наука", "♟️ Військова академія"]
    asyncio.run(go())


def test_click_does_not_wait_for_slow_callback_answer():
    import time

    async def go():
        s, c = make()
        await s.start()
        c.answer_delay = 4.0             # бот редагує одразу, але на callback відповідає через 4 с
        w = await s.open_window("Чумацький двір")
        t0 = time.monotonic()
        w2, alert = await s.click(w, w.find(data="window_csary_send"))
        assert time.monotonic() - t0 < 2.0
        assert "регіон" in w2.text
    asyncio.run(go())


def test_click_waits_for_slow_bot():
    # 02.12: бот відповів на вибір регіону за 16 с — гріндер вирішив, що великий караван недоступний
    async def go():
        s, c = make()
        s.h["slow_reply_sec"] = 3
        await s.start()
        c.edit_delay = 1.5               # редагування пізніше за edit_timeout_sec (1 с), відповіді ще немає
        w = await s.open_window("Чумацький двір")
        w2, _ = await s.click(w, w.find(data="window_csary_send"))
        assert "регіон" in w2.text
    asyncio.run(go())


def test_click_returns_alert_when_quick():
    class Ans:
        message = "Недостатньо ресурсів"

    async def go():
        s, c = make()
        await s.start()
        c.answer = Ans()
        w = await s.open_window("Чумацький двір")
        _, alert = await s.click(w, w.find(data="window_csary_send"))
        assert alert == "Недостатньо ресурсів"
    asyncio.run(go())


def test_click_without_edit_events_polls_message():
    import time

    async def go():
        s, c = make()
        s.h["edit_timeout_sec"] = 8
        await s.start()
        c.drop_edits = True              # Telegram не доставив подію «відредаговано»
        c.answer_delay = 6.0             # і на callback бот не відповідає
        w = await s.open_window("Чумацький двір")
        t0 = time.monotonic()
        w2, _ = await s.click(w, w.find(data="window_csary_send"))
        assert time.monotonic() - t0 < 2.5
        assert "регіон" in w2.text
    asyncio.run(go())


def test_window_without_inline_buttons():
    async def go():
        s, c = make()
        await s.start()
        w = await s.open_window("Обсерваторія")
        assert w.text.startswith("🔭 Обсерваторія") and w.buttons == []
        assert s.window_close_text == "❌ Закрити вікно [🔭 Обсерваторія]"
    asyncio.run(go())


def test_window_not_opening_is_unexpected_not_crash():
    """Лог 12:59: «'BotSession' object has no attribute '_no_reply'» — шлях, коли вікно не відкрилось."""
    async def go():
        s, c = make()
        await s.start()
        c.respond = lambda text: asyncio.sleep(0)          # бот мовчить
        with pytest.raises(UnexpectedState):
            await s.open_window("Чумацький двір")
        c.is_connected = lambda: False                     # мовчить, бо немає з'єднання
        from grinder.network import NetworkDown
        with pytest.raises(NetworkDown):
            await s.open_window("Чумацький двір")
    asyncio.run(go())


def test_chat_log_has_full_bot_text(tmp_path):
    import logging
    from grinder.util import setup_chat_log
    path = tmp_path / "bot_chat.log"
    setup_chat_log(str(path))
    chat = logging.getLogger("grinder.chat")
    try:
        async def go():
            s, c = make()
            await s.start()
            w = await s.open_window("Чумацький двір")
            await s.click(w, w.find(data="window_csary_send"))
        asyncio.run(go())
    finally:
        for h in list(chat.handlers):
            h.close()
            chat.removeHandler(h)
    text = path.read_text(encoding="utf-8")
    assert "Я → 📈 Економіка" in text
    assert "Місця для караванів: 0/9" in text            # повний текст вікна
    assert "кнопки: [🐪 Відправити караван]" in text
    assert "Я ⇢ [🐪 Відправити караван]" in text
    assert "🗺️ Оберіть торговий регіон" in text and "(змінено)" in text
    print(text)


def test_background_answer_failing_after_network_loss_is_quiet():
    """Лог 2026-11-29 01:55: зник інтернет — фонові відповіді на натискання падали з NetworkDown,
    і asyncio друкував ERROR «exception in shielded future» / «Task exception was never retrieved»."""
    import gc
    from grinder.network import NetworkDown

    async def go():
        loop = asyncio.get_running_loop()
        complaints = []
        loop.set_exception_handler(lambda l, ctx: complaints.append(ctx.get("message")))
        s, c = make()
        await s.start()
        w = await s.open_window("Чумацький двір")
        # 1) екран оновився, а відповідь на callback упала вже у фоні
        c.answer_delay, c.answer_error = 1.5, ConnectionError("[WinError 1232] мережа недосяжна")
        await s.click(w, w.find(data="window_csary_send"))
        await asyncio.sleep(2)
        # 2) подія редагування не прийшла, а перечитування саме впало без мережі — клік кидає NetworkDown,
        #    фонова відповідь лишається «сиротою» і теж падає
        await s.close_window()
        w = await s.open_window("Чумацький двір")
        c.drop_edits, c.poll_error = True, ConnectionError("[WinError 121] semaphore timeout")
        with pytest.raises(NetworkDown):
            await s.click(w, w.find(data="window_csary_send"))
        await asyncio.sleep(2)
        gc.collect()
        await asyncio.sleep(0)
        assert complaints == []
    asyncio.run(go())
