"""Стан гріндера у JSON-файлі. Запис атомарний (tmp + replace), тож аварійне
вимкнення не зіпсує файл. Щоб потім зберігати стан деінде (БД, сервер),
достатньо написати клас з такими ж load()/save()."""
from __future__ import annotations

import copy
import json
import os
from datetime import datetime
from pathlib import Path

DEFAULT_STATE = {
    "version": 1,
    "resources": {},            # останні відомі ресурси (з «тікера» бота)
    "caravans_out": [],         # каравани, які відправив гріндер і які ще не повернулись
    "last_multipliers": [],     # останні випавші множники (для статистики)
    "buildings": {},            # кеш будівель: статус, коли закінчиться покращення, вартість
    "upgrades_waiting": [],     # будівлі, які чекають ресурсів (академія чекає їх)
    "army_waiting": [],         # юніти, яких ще менше за мінімум (академія чекає їх)
    "army_blocked": [],         # не досягли мінімуму з інших причин (черга, ціна) — академію не блокують
    "reinforce_waiting": [],    # охорона караванів не добрала через золото — флот і армія чекають
    "alchemy_wants_gold": False,  # алхімік чекає золота — розбудити його разом із караваном
    "shipyard_waiting": [],     # кораблів менше за ціль (академія чекає)
    "shipyard_short": {},       # те саме по будівлях флоту: {norm(будівля): "Бриг 1/3"}
    "market_rates": {},
    "food_rates": {},           # «🌾 Огляд їжі» з головного меню: виробництво/споживання за хв, коли бачили
    "prices": {},               # останні бачені ціни (юніти, кораблі, внесок, алхімік) — щоб не ходити даремно
    "stats": {"sent": 0, "returned": 0, "profit": 0, "rerolls": 0, "upgrades": 0,
              "hired": 0, "academy": 0, "alchemy_tries": 0, "diamonds_made": 0, "market_gold": 0},
}

# ключі старих версій, які більше ніхто не читає (v38: донайм за загиблими й каравани «по необхідності»)
OBSOLETE = ("losses_pending", "reinforce_short", "food_wants_gold", "shipyard_at_target")


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class JsonStateStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> dict:
        if not self.path.exists():
            return copy.deepcopy(DEFAULT_STATE)
        with open(self.path, encoding="utf-8") as f:
            state = _merge(DEFAULT_STATE, json.load(f))
        for key in OBSOLETE:
            state.pop(key, None)
        return state

    def save(self, state: dict) -> None:
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)
