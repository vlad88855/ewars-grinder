"""Спрощене представлення повідомлення бота: текст + кнопки."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .util import norm


@dataclass
class Btn:
    text: str
    data: bytes | None = None

    @property
    def ds(self) -> str:
        return self.data.decode("utf-8", "replace") if self.data else ""


@dataclass
class View:
    id: int
    text: str
    out: bool = False
    buttons: list[Btn] = field(default_factory=list)   # інлайн-кнопки під повідомленням
    keyboard: list[str] | None = None                   # нижня панель (None = повідомлення її не міняє)

    @classmethod
    def from_message(cls, m) -> "View":
        v = cls(id=m.id, text=m.raw_text or "", out=bool(m.out))
        mk = m.reply_markup
        if mk is None:
            return v
        kind = type(mk).__name__
        rows = getattr(mk, "rows", None) or []
        if "Inline" in kind:
            for row in rows:
                for b in getattr(row, "buttons", []):
                    data = getattr(b, "data", None)
                    if data is None:  # новий формат Telethon: KeyboardInlineButton.type.data
                        data = getattr(getattr(b, "type", None), "data", None)
                    v.buttons.append(Btn(b.text, data))
        elif kind == "ReplyKeyboardMarkup":
            v.keyboard = [b.text for row in rows for b in getattr(row, "buttons", [])]
        elif "Hide" in kind:
            v.keyboard = []
        return v

    def find(self, *, data: str | None = None, data_re: str | None = None,
             text: str | None = None, text_re: str | None = None) -> Btn | None:
        for b in self.buttons:
            if data is not None and b.ds != data:
                continue
            if data_re is not None and not re.search(data_re, b.ds):
                continue
            if text is not None and norm(b.text) != norm(text):
                continue
            if text_re is not None and not re.search(text_re, b.text):
                continue
            return b
        return None

    def has_data_prefix(self, prefix: str) -> bool:
        return any(b.ds.startswith(prefix) for b in self.buttons)

    def short(self, n: int = 80) -> str:
        first = self.text.split("\n", 1)[0]
        return first[:n]
