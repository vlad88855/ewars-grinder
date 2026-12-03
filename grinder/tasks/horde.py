"""Івент орди: `caravans.mode: auto` — великі каравани, доки Велика орда не перехопить караван.

Після першого ж «🚩 Велика орда перехопила ваш караван.» гріндер перемикається на безпечні каравани
(`state.horde.safe`) і далі нічого не перевіряє. Звичайний напад («⚔️ На Ваш караван напали!») —
не привід: охорона його відбиває. Назад на великі — команда `!large` у Збережених (або
`caravans.horde_hold_hours` > 0: через стільки годин після останнього перехоплення — сам).
`!safe` — примусово безпечні. `caravans.mode: large | safe` — як раніше, без автоматики.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from ..state import now_iso

log = logging.getLogger("grinder")

HORDE_TEXT = "орда перехопила ваш караван"


def is_horde_intercept(text: str) -> bool:
    return HORDE_TEXT in (text or "").lower()


def caravan_mode(cfg: dict, state: dict) -> str:
    """large | safe — який режим караванів діє зараз."""
    c = cfg.get("caravans") or {}
    mode = str(c.get("mode", "large")).lower()
    if mode != "auto":
        return mode
    h = state.get("horde") or {}
    if not h.get("safe"):
        return "large"
    hold = float(c.get("horde_hold_hours") or 0)
    if hold > 0 and h.get("at"):
        try:
            if datetime.now() - datetime.fromisoformat(h["at"]) > timedelta(hours=hold):
                h["safe"] = False
                log.info("🐪 Орда не перехоплювала караванів %.0f год — повертаюсь до великих караванів", hold)
                return "large"
        except (TypeError, ValueError):
            pass
    return "safe"


def on_horde(cfg: dict, state: dict) -> bool:
    """Орда перехопила караван. True — режим щойно перемкнувся на безпечні."""
    h = state.setdefault("horde", {})
    h["at"] = now_iso()
    h["count"] = int(h.get("count") or 0) + 1
    if str((cfg.get("caravans") or {}).get("mode", "large")).lower() != "auto":
        return False
    was = h.get("safe")
    h["safe"] = True
    return not was


def set_mode(cfg: dict, state: dict, mode: str) -> str:
    """Команди !large / !safe. Повертає відповідь для Збережених."""
    if str((cfg.get("caravans") or {}).get("mode", "large")).lower() != "auto":
        return f"⚠️ caravans.mode у config — не auto, а {cfg['caravans'].get('mode')}: команда нічого не змінює."
    h = state.setdefault("horde", {})
    if mode == "safe":
        h["safe"] = True
        h["at"] = now_iso()
        log.info("🛡️ Команда !safe: лише безпечні каравани")
        return "🛡️ Лише безпечні каравани (назад — !large)."
    h["safe"] = False
    log.info("💰 Команда !large: знову великі каравани з охороною")
    return "💰 Знову великі каравани з охороною. Перехопить орда — сам перейду на безпечні."
