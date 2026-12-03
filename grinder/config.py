"""Налаштування: config.yaml поверх DEFAULTS.

У config.yaml — лише те, що людина справді міняє. Решта (паузи, тайм-аути, технічні межі) живе тут,
у DEFAULTS, і за потреби теж перевизначається в config.yaml тим самим ключем.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

from .state import _merge

DEFAULTS = {
    "bot": "ewars_bot",
    "live": False,                 # False — лише пише в лог, що зробив би (як --dry-run)
    "reserve_gold": 45000,         # золото на наступний караван: інші завдання його не чіпають

    # файли й служби
    "session_name": "grinder",     # grinder.session
    "state_file": "state.json",
    "log_file": "grinder.log",
    "chat_log": "bot_chat.log",    # усе листування з ботом ("" — не писати)
    "record_bot": False,           # писати все з чату ще й у bot_live.jsonl (як --record)
    "keep_awake": True,            # Windows: не давати комп'ютеру заснути
    "max_errors_in_row": 3,
    "on_too_many_errors": "pause",  # pause — перечекати error_pause_min і далі; stop — зупинитись
    "error_pause_min": 30,

    "caravans": {
        "enabled": True,
        "mode": "auto",            # large | safe | auto (великі, після перехоплення ордою — безпечні)
        "region": "Levantine",
        "min_multiplier": 1.70,
        "max_rerolls": 50,
        "max_at_once": 7,
        "min_gold": 30000,
        "min_gold_idle": 9100,     # жоден караван не в дорозі — їде й менший вантаж
        "guard_size": 300,
        "guard_min": 250,
        "guard": [{"name": "кіннота",
                   "first": {"Хакапеліт": 100, "Шведський драгун": 200},
                   "then": ["Карабінер", "Шведський драгун", "Кірасир", "Хакапеліт",
                            "Драгун", "Козак", "Сипах"]}],
        # безпечні каравани: регіон -> до якого множника ролити (вибір маршруту — tasks/safe_caravan.py)
        "safe_routes": {"Baltic": 1.14, "Danube": 1.19, "Levantine": 1.28, "Barbary": 1.37,
                        "EastIndia": 1.47},
        # технічне
        "horde_hold_hours": 0,     # auto: через стільки годин без орди — знову великі (0 — лише !large)
        "send_underguarded": True,  # підтверджувати «Караван недостатньо захищений» (охорона ≥ guard_min)
        "on_low_multiplier": "wait",   # wait — відкласти; send — відправити з тим, що випало
        "retry_after_low_min": [5, 10],
        "stagger_min": [2, 5],
        "after_return_delay_sec": [10, 40],
        "check_every_min": [10, 15],
        "no_guard_retry_min": [25, 40],
        "stale_after_min": 180,    # запис «в дорозі» довше — фантом (повернення пропущено)
        "safe_capital": "auto",    # скільки золота крутять безпечні (auto = місця × найбільший вигідний вантаж)
        "safe_min_gold": 1000,
        "safe_max_per_run": 10,
        "safe_max_rerolls": 12,
        "safe_max_at_once": None,  # None — усі місця двору
    },
    "guard_hiring": {
        "enabled": True,
        "max_sets": None,          # None — як caravans.max_at_once
        "set": [{"count": 100, "units": ["Кірасир", "Хакапеліт"], "hire": "Хакапеліт"},
                {"count": 200, "units": ["Шведський драгун", "Карабінер"], "hire": "Шведський драгун"}],
        "every_min": [20, 40],
        "tavern_max_price": 3,     # найманці Шинку дорожчають — вище цього множника не наймати
    },
    "fleet": {
        "enabled": False,
        "ships": [],               # [{building: Верф, ship: Бриг, target: 30}, ...]
        "every_min": [30, 60],
        "max_per_run": 4,          # замовлень в одній будівлі за захід
    },
    "army": {
        "enabled": False,
        "minimum": {},             # {юніт: скільки тримати}
        "every_min": [15, 30],
        "tavern_max_price": 3,
    },
    "upgrades": {
        "enabled": False,
        "buildings": ["Склад", "Чумацький двір", "Шахта", "Ферма", "Мануфактура",
                      "Стайні", "Шинок", "Казарми", "Гарматна ливарня", "Дім Алхіміка",
                      "Військова академія", "Обсерваторія", "Оборона", "Походи", "Верф",
                      "Сухий док"],
        "every_min": [30, 50],
        "max_age_hours": 12,           # навіть якщо все відомо — раз на стільки перевірити
        "recheck_no_button_hours": 6,  # будівля без кнопки покращення (макс. рівень тощо)
    },
    "storage": {
        "enabled": True,
        "keep_free": 15000,        # + місце під повернення караванів у дорозі
        "food": [10000, 20000],    # [нижня, верхня]: понад верхню — продати до нижньої
        "materials": [5000, 10000],
        "every_min": [4, 8],
        "min_sell": 2000,          # бракує менше місця — не морочитись
        "sell_for_caravan": True,  # жоден караван не в дорозі й золота замало — продати зайве на караван
    },
    "food_reserve": {
        "enabled": True,
        "hours": 8,                # тримати їжі на стільки годин дефіциту
        "min": 10000,              # і не менше ніж стільки взагалі
        "max_share": 0.2,          # але не більше цієї частки складу
        "use_projected": True,     # дефіцит — за «Після найму в черзі» (найгірший випадок)
        "every_min": [5, 10],
        "rates_max_age_min": 90,
    },
    "alchemy": {
        "enabled": True,
        "extra_delay_min": [1, 2],  # пауза після кулдауну
    },
    "academy": {
        "enabled": False,
        "every_min": [40, 70],
        "max_per_run": 5,
    },
    "market": {                    # докупівля їжі/матеріалів перед витратою — технічне
        "buy_missing": True,
        "buffer": 1000,
        "round_to": 1000,
        "peak_overflow": 25000,    # на скільки склад може на мить переповнитись між купівлею й витратою
        "overflow_ratio": 0.95,    # склад заповнений на стільки — позачергово звільняти місце
    },
    "clicks": {
        "delay_sec": [0.8, 1.5],   # пауза перед кожним натисканням
        "max_per_hour": 3000,
        "edit_timeout_sec": 8,
        "slow_reply_sec": 30,      # бот ще не відповів на натискання — чекати редагування до стількох секунд
        "reply_timeout_sec": 15,
        "answer_grace_sec": 1.0,
        "poll_after_sec": 0.7,
        "plain_window_grace_sec": 3.0,
        "rpc_timeout_sec": 60,     # запит до Telegram довше — вважаємо, що зв'язок зник
    },
    # частини callback_data, які гріндер НІКОЛИ не натисне (діаманти тощо). config може лише додати
    "never_click": ["speedup", "navup", "shield", "nickname", "p2p", "bulk", "morale", "alchemy_gold"],
}

# списки й словники, які в config.yaml замінюються цілком (а не зливаються з DEFAULTS)
REPLACED = {("caravans", "guard"), ("caravans", "safe_routes"), ("guard_hiring", "set"),
            ("fleet", "ships"), ("army", "minimum"), ("upgrades", "buildings")}

OLD_KEYS = {"caravan", "reinforce", "shipyard", "food", "humanize", "dry_run", "safety"}


class ConfigError(ValueError):
    """Помилка в config.yaml — гріндер не стартує й каже, що виправити."""


def load_config(path: str | Path) -> dict:
    path = Path(path)
    user = {}
    if path.exists():
        with open(path, encoding="utf-8") as f:
            user = yaml.safe_load(f) or {}
    old = sorted(OLD_KEYS & set(user))
    if old:
        raise ConfigError(f"{path.name} старого формату (є {', '.join(old)}). Перепишіть його за "
                          f"config.example.yaml — назви розділів змінились у v38")
    unknown = [k for k in user if k not in DEFAULTS]
    unknown += [f"{s}.{k}" for s, v in user.items() if isinstance(DEFAULTS.get(s), dict) and isinstance(v, dict)
                for k in v if k not in DEFAULTS[s]]
    if unknown:
        raise ConfigError(f"{path.name}: невідомі ключі {', '.join(unknown)} (опечатка? див. config.example.yaml)")
    cfg = _merge(copy.deepcopy(DEFAULTS), user)
    for section, key in REPLACED:
        if key in (user.get(section) or {}):
            cfg[section][key] = user[section][key] or type(DEFAULTS[section][key])()
    cfg["never_click"] = list(dict.fromkeys(DEFAULTS["never_click"] + list(user.get("never_click") or [])))
    fleet_ships(cfg["fleet"])               # перевірити записи одразу, а не посеред гри
    guard_groups(cfg["guard_hiring"])
    return cfg


def _as_list(v) -> list:
    return [] if v is None else list(v) if isinstance(v, (list, tuple)) else [v]


def fleet_ships(fleet: dict) -> list[dict]:
    """fleet.ships -> [{building, ships: [назва, …], target}]. ship може бути списком: замовляється
    перший, чия кнопка є на екрані будівлі."""
    out = []
    for d in fleet.get("ships") or []:
        ships = _as_list(d.get("ship") or d.get("ships"))
        if not d.get("building") or not ships or d.get("target") is None:
            raise ConfigError(f"fleet.ships: у записі {d} треба building, ship і target")
        out.append({"building": str(d["building"]), "ships": [str(s) for s in ships],
                    "target": int(d["target"])})
    return out


def guard_groups(gh: dict) -> list[dict]:
    """guard_hiring.set -> [{count, units: [хто рахується], hire: [кого наймати]}]."""
    out = []
    for g in gh.get("set") or []:
        if not g.get("units") or not g.get("count"):
            raise ConfigError(f"guard_hiring.set: у записі {g} треба units і count")
        out.append({"count": int(g["count"]), "units": _as_list(g["units"]), "hire": _as_list(g.get("hire"))})
    return out


def load_dotenv(path: str | Path = ".env") -> None:
    """Мінімальний .env: рядки KEY=VALUE. Не перезаписує вже задані змінні."""
    path = Path(path)
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def api_credentials() -> tuple[int, str]:
    try:
        return int(os.environ["TG_API_ID"]), os.environ["TG_API_HASH"]
    except (KeyError, ValueError) as e:
        import sys
        print(f"Немає або неправильна змінна {e}. Задайте TG_API_ID і TG_API_HASH у файлі .env "
              f"або через $env:TG_API_ID = ... у PowerShell.", file=sys.stderr)
        raise SystemExit(2)   # 2 = помилка налаштувань, перезапуск не допоможе
