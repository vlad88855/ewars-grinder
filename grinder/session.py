"""Взаємодія з ботом: натискання кнопок панелі, інлайн-кнопок, очікування відповідей."""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque

from telethon import errors, events

from . import nav
from .control import Control
from .network import NetworkDown, is_network_error
from .util import norm, rnd
from .view import Btn, View

log = logging.getLogger("grinder")
chat = logging.getLogger("grinder.chat")   # bot_chat.log — усе листування з ботом


def _chat_text(v: View) -> str:
    body = "\n".join("    " + line for line in (v.text or "").splitlines()) or "    (без тексту)"
    if v.buttons:
        body += "\n    кнопки: " + " ".join(f"[{b.text}]" for b in v.buttons)
    if v.keyboard:
        body += "\n    панель: " + " | ".join(v.keyboard)
    return body


def _consume(task) -> None:
    """Забрати результат фонової задачі, щоб asyncio не скаржився на невитягнутий виняток."""
    if not task.cancelled() and task.exception() is not None:
        log.debug("Фонова відповідь на натискання: %s", task.exception())


class UnexpectedState(Exception):
    """Бот відповів не так, як очікувалось. Завдання переривається, гріндер відновлюється."""


class BotSession:
    def __init__(self, client, bot, cfg: dict, control: Control):
        self.client = client
        self.bot = bot
        self.cfg = cfg
        self.h = cfg["clicks"]
        self.control = control
        self.dry_run = not cfg["live"]
        self.never_click = [s.lower() for s in cfg["never_click"]]

        self.views: dict[int, View] = {}
        self.raw: dict[int, object] = {}
        self.ver: dict[int, int] = {}
        self.cond = asyncio.Condition()
        self.keyboard: list[str] = []
        self.kb_msg_id = 0
        self.listeners = []          # callback(view, kind) для подій гри
        self._actions = deque()      # час кожної дії для ліміту на годину
        self._background: set = set()  # відповіді на натискання, які ще довершуються
        self.record_path = None        # якщо задано — усе з чату з ботом пишеться в jsonl

    # --- події ------------------------------------------------------------------
    async def start(self) -> None:
        if not getattr(self, "_handlers_added", False):    # start() може повторюватись після обриву мережі
            self.client.add_event_handler(self._on_new, events.NewMessage(chats=self.bot))
            self.client.add_event_handler(self._on_edit, events.MessageEdited(chats=self.bot))
            self._handlers_added = True
        async for m in self.client.iter_messages(self.bot, limit=40):
            v = View.from_message(m)
            if not v.out and v.keyboard is not None:
                self._set_keyboard(v)
                break
        log.debug("Поточна панель: %s", self.keyboard)

    async def _on_new(self, ev):
        await self._store(ev.message, "NEW")

    async def _on_edit(self, ev):
        await self._store(ev.message, "EDIT")

    def record(self, row: dict) -> None:
        """Записати подію в bot_live.jsonl (той самий формат, що й у watch_bot.py)."""
        if not self.record_path:
            return
        import json
        from datetime import datetime

        def enc(o):
            if isinstance(o, bytes):
                return {"hex": o.hex(), "utf8": o.decode("utf-8", "replace")}
            if isinstance(o, datetime):
                return o.isoformat()
            return str(o)
        row = {"t": datetime.now().isoformat(timespec="seconds"), **row}
        try:
            with open(self.record_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False, default=enc) + "\n")
        except OSError as e:
            log.debug("Не вдалося записати %s: %s", self.record_path, e)

    def _chat_log(self, v: View, kind: str) -> None:
        if chat.disabled or not chat.handlers:
            return
        if v.out:
            if kind == "NEW":
                chat.info("Я → %s", v.text)
            return
        prev = self.views.get(v.id)
        sig = lambda x: (x.text, [(b.text, b.data) for b in x.buttons], x.keyboard)
        if kind != "NEW" and prev is not None and sig(prev) == sig(v):
            return                                   # редагування без змін — не дублюємо
        from .parse import TICKER
        if TICKER.search(v.text or "") and "\n" not in (v.text or "").strip():
            chat.info("БОТ #%d (ресурси): %s", v.id, v.text.strip())
            return
        label = "нове" if kind == "NEW" else "змінено"
        chat.info("БОТ #%d (%s):\n%s", v.id, label, _chat_text(v))

    async def _store(self, m, kind: str) -> View:
        if self.record_path and kind in ("NEW", "EDIT"):
            mk = getattr(m, "reply_markup", None)
            self.record({"event": kind, "id": m.id, "from_me": bool(m.out), "text": m.raw_text,
                         "markup": mk.to_dict() if mk is not None and hasattr(mk, "to_dict") else None})
        v = View.from_message(m)
        try:
            self._chat_log(v, kind)
        except Exception as e:                           # журнал ніколи не має ламати роботу
            log.debug("bot_chat.log: %s", e)
        self.views[v.id] = v
        self.raw[v.id] = m
        self.ver[v.id] = self.ver.get(v.id, 0) + 1
        if not v.out and v.keyboard is not None:
            self._set_keyboard(v)
        async with self.cond:
            self.cond.notify_all()
        if not v.out and kind in ("NEW", "EDIT"):
            for cb in self.listeners:
                try:
                    cb(v, kind)
                except Exception:
                    log.exception("Помилка в обробнику подій")
        return v

    async def _poll_changed(self, mid: int) -> bool:
        """Перечитати повідомлення напряму; True — якщо воно змінилось."""
        m = await self._call(self.client.get_messages, self.bot, ids=mid)
        if not m:
            return False
        new, old = View.from_message(m), self.views.get(mid)
        sig = lambda v: (v.text, [(b.text, b.data) for b in v.buttons])
        if old is not None and sig(new) == sig(old):
            return False
        await self._store(m, "FETCH")
        return True

    def _no_reply(self, msg: str) -> Exception:
        """Бот мовчить: якщо при цьому немає з'єднання — це мережа, а не «дивна відповідь»."""
        connected = getattr(self.client, "is_connected", lambda: True)()
        return UnexpectedState(msg) if connected else NetworkDown(msg + " (немає з'єднання)")

    def _set_keyboard(self, v: View) -> None:
        if v.id >= self.kb_msg_id:
            self.kb_msg_id = v.id
            self.keyboard = v.keyboard or []

    async def _wait(self, pred, timeout: float):
        async with self.cond:
            try:
                return await asyncio.wait_for(self.cond.wait_for(pred), timeout)
            except asyncio.TimeoutError:
                return pred()

    # --- панель знизу -------------------------------------------------------------
    @property
    def window_close_text(self) -> str | None:
        for k in self.keyboard:
            if k.startswith("❌ Закрити вікно"):
                return k
        return None

    def _kb_label(self, name: str) -> str | None:
        n = norm(name)
        for k in self.keyboard:
            if norm(k) == n:
                return k
        return None

    async def _before_action(self) -> None:
        self.control.check_stop()
        now = time.monotonic()
        while self._actions and now - self._actions[0] > 3600:
            self._actions.popleft()
        limit = int(self.h["max_per_hour"])
        if len(self._actions) >= limit:
            wait = 3600 - (now - self._actions[0]) + 1
            log.info("Ліміт %d дій/год — чекаю %.0f с", limit, wait)
            await self.control.sleep(wait)
        await self.control.sleep(rnd(self.h["delay_sec"]))
        self._actions.append(time.monotonic())

    async def press(self, name: str, *, window_keyword: str | None = None,
                    window_code: str | None = None, force: bool = False) -> View | int:
        """Надіслати текст кнопки нижньої панелі. Повертає вікно (якщо чекали вікно) або id."""
        label = self._kb_label(name) or name
        if force:
            await asyncio.sleep(rnd(self.h["delay_sec"]))
        else:
            await self._before_action()
        log.debug("→ %s", label)
        sent = await self._call(self.client.send_message, self.bot, label)
        sid = sent.id
        timeout = float(self.h["reply_timeout_sec"])
        if window_keyword:
            return await self._await_window(sid, label, window_keyword, window_code, timeout)
        if not await self._wait(lambda: self.kb_msg_id > sid, timeout):
            raise self._no_reply(f"Бот не відповів на «{label}»")
        return sid

    async def _await_window(self, sid: int, label: str, keyword: str, code: str | None, timeout: float) -> View:
        """Чекаємо повідомлення вікна з кнопками window_…. Якщо панель уже перемкнулась на
        «❌ Закрити вікно [...]», а такого повідомлення нема (вікно без інлайн-кнопок, як
        Обсерваторія) — за кілька секунд беремо останнє повідомлення бота як вікно."""
        deadline = time.monotonic() + timeout
        kb_seen_at = None
        while True:
            win = self._window_after(sid, keyword, code)
            if win:
                return win
            now = time.monotonic()
            if kb_seen_at is None and self.kb_msg_id > sid and self.window_close_text:
                kb_seen_at = now
            if kb_seen_at is not None and now - kb_seen_at >= float(self.h["plain_window_grace_sec"]):
                plain = self._plain_window_after(sid, keyword)
                if plain:
                    log.debug("Вікно «%s» без інлайн-кнопок: %s", label, plain.short())
                    return plain
            if now >= deadline:
                raise self._no_reply(f"Не відкрилось вікно після «{label}»")
            await self._wait(lambda: self._window_after(sid, keyword, code)
                             or (kb_seen_at is None and self.kb_msg_id > sid), 0.5)

    def _plain_window_after(self, sid: int, keyword: str) -> View | None:
        """Останнє повідомлення бота після sid; переважно те, де є назва будівлі."""
        kw = norm(keyword)
        cands = [v for v in self.views.values() if v.id > sid and not v.out]
        if not cands:
            return None
        named = [v for v in cands if kw in norm(v.text)]
        pool = named or [v for v in cands if v.id != self.kb_msg_id] or cands
        return max(pool, key=lambda v: v.id)

    def _window_after(self, sid: int, keyword: str, code: str | None = None) -> View | None:
        kw = norm(keyword)
        best = None
        for v in self.views.values():
            if v.id <= sid or v.out or not v.has_data_prefix("window_"):
                continue
            if kw in norm(v.text) or (code and v.has_data_prefix(f"window_{code}_")):
                if best is None or v.id > best.id:
                    best = v
        return best

    def _info_after(self, sid: int) -> View | None:
        for v in sorted(self.views.values(), key=lambda x: x.id, reverse=True):
            if v.id > sid and not v.out and v.has_data_prefix("refresh_window_"):
                return v
        return None

    async def close_window(self, force: bool = False) -> None:
        text = self.window_close_text
        if text:
            await self.press(text, force=force)

    async def go_section(self, section: str, fresh: bool = False, want_info: bool = False) -> View | None:
        """Перейти в розділ. want_info — дочекатися інфо-повідомлення розділу (список покращень)."""
        await self.close_window()
        if fresh or not self._kb_label(section):
            await self.press(nav.HOME)
        sid = await self.press(section)
        if not want_info:
            return None
        return await self._wait(lambda: self._info_after(sid), 5)

    async def open_window(self, name: str) -> View:
        loc = nav.locate(name)
        if not loc:
            raise ValueError(f"Невідома будівля: {name}")
        section, label = loc
        await self.close_window()
        if not self._kb_label(label):
            await self.go_section(section)
        return await self.press(label, window_keyword=nav.window_keyword(label),
                                window_code=nav.window_code(label))

    def cancel_background(self) -> None:
        for t in list(self._background):
            t.cancel()

    async def recover(self) -> None:
        """Після помилки: закрити вікно і повернутись у головне меню."""
        try:
            await self.close_window(force=True)
        except Exception as e:
            log.debug("recover/close: %s", e)
        try:
            await self.press(nav.HOME, force=True)
        except Exception as e:
            log.debug("recover/home: %s", e)

    # --- інлайн-кнопки -----------------------------------------------------------------
    async def click(self, view: View, btn: Btn | None, *, commit: bool = False) -> tuple[View, str | None]:
        """Натиснути інлайн-кнопку і дочекатися, поки бот відредагує повідомлення.
        commit=True — дія, що щось витрачає (у dry_run не виконується)."""
        if btn is None:
            have = ", ".join(b.text for b in view.buttons)[:300] or "кнопок немає"
            raise UnexpectedState(f"Не знайшов потрібної кнопки на екрані «{view.short()}» (є: {have})")
        low = btn.ds.lower()
        if any(p in low for p in self.never_click):
            raise UnexpectedState(f"Заборонена кнопка «{btn.text}» ({btn.ds}) — не натискаю")
        current = self.views.get(view.id, view)
        if btn.data not in [b.data for b in current.buttons]:
            raise UnexpectedState(f"Кнопка «{btn.text}» зникла з екрана")
        if commit and self.dry_run:
            log.info("[DRY] натиснув би «%s»", btn.text)
            return current, None
        await self._before_action()
        log.debug("⇢ [%s] %s", btn.text, btn.ds)
        chat.info("Я ⇢ [%s]", btn.text)
        self.record({"event": "CLICK", "id": view.id, "from_me": True, "text": btn.text, "data": btn.ds})
        ver0 = self.ver.get(view.id, 0)
        msg = self.raw[view.id]
        t0 = time.monotonic()

        # Відповідь на натискання (GetBotCallbackAnswer) багато ботів дають із запізненням або
        # не дають зовсім — тоді Telegram тримає запит до свого тайм-ауту (кілька секунд).
        # Тому не чекаємо її: головне — редагування повідомлення, яке приходить окремою подією.
        answer = asyncio.ensure_future(self._call(msg.click, data=btn.data))
        # Відразу «прив'язуємо» задачу: що б не сталося далі (навіть NetworkDown посеред очікування
        # редагування), її результат буде забрано, і asyncio не сипатиме «exception was never retrieved»
        answer.add_done_callback(_consume)
        self._background.add(answer)
        answer.add_done_callback(self._background.discard)
        edited = lambda: self.ver.get(view.id, 0) > ver0
        deadline = t0 + float(self.h["edit_timeout_sec"])
        step, how, polls = float(self.h["poll_after_sec"]), "подія", 0
        # Чекаємо подію «повідомлення відредаговано». Якщо вона забарилась — самі
        # перечитуємо повідомлення раз на секунду (подія може прийти пізно або не прийти).
        while not edited() and time.monotonic() < deadline:
            await self._wait(edited, max(0.05, min(step, deadline - time.monotonic())))
            if edited():
                break
            polls += 1
            if await self._poll_changed(view.id):
                how = "перечитав"
                break
            step = 1.0
            if not edited() and time.monotonic() >= deadline and not answer.done()                     and deadline < t0 + float(self.h["slow_reply_sec"]):
                # бот ще навіть не відповів на натискання — він просто повільний, а не «екран без змін»
                deadline = t0 + float(self.h["slow_reply_sec"])
                log.debug("   бот повільно відповідає на «%s» — чекаю до %d с", btn.text, self.h["slow_reply_sec"])
        t_edit = time.monotonic() - t0
        if not edited():
            how = "без змін"
            if answer.done():
                log.debug("   бот не змінив екран після «%s»", btn.text)
        ans = None
        # asyncio.wait не скасовує задачу (на відміну від wait_for + shield, який у Python 3.13+
        # друкує «exception in shielded future», коли відповідь падає вже у фоні)
        await asyncio.wait({answer}, timeout=float(self.h["answer_grace_sec"]))
        if answer.done() and not answer.cancelled():
            if answer.exception() is not None:
                raise answer.exception()
            ans = answer.result()
        log.debug("   екран оновився за %.1f с (%s, перечитувань: %d), відповідь бота: %s", t_edit, how, polls,
                  f"{time.monotonic() - t0:.1f} с" if answer.done() else "не дочекався")
        alert = getattr(ans, "message", None)
        if alert:
            log.info("Бот: %s", alert)
            chat.info("БОТ (спливаюче): %s", alert)
        return self.views[view.id], alert

    async def _call(self, fn, *args, **kwargs):
        for attempt in range(3):
            try:
                return await asyncio.wait_for(fn(*args, **kwargs), float(self.h["rpc_timeout_sec"]))
            except asyncio.TimeoutError:
                raise NetworkDown(f"Telegram не відповідає {self.h['rpc_timeout_sec']} с")
            except errors.FloodWaitError as e:
                log.warning("Telegram просить зачекати %s с (FloodWait)", e.seconds)
                await self.control.sleep(e.seconds + 2)
            except (errors.MessageIdInvalidError, errors.DataInvalidError) as e:
                raise UnexpectedState(f"Повідомлення/кнопка вже недійсні: {e}")
            except NetworkDown:
                raise
            except Exception as e:
                if is_network_error(e):
                    raise NetworkDown(f"{type(e).__name__}: {e}") from e
                raise
        raise UnexpectedState("Забагато FloodWait підряд")
