import logging
import random
import re
import sys

log = logging.getLogger("grinder")


def norm(s: str) -> str:
    """Текст без емодзі/розділових знаків, у нижньому регістрі — для порівняння назв."""
    s = re.sub(r"[^\w\s]|_", " ", s or "")
    return " ".join(s.lower().split())


def clean_name(s: str) -> str:
    """Прибирає емодзі на початку: '🍾 Шведський драгун' -> 'Шведський драгун'."""
    return re.sub(r"^[\W_]+", "", s or "").strip()


def rnd(value) -> float:
    """[a, b] -> випадкове число між a і b; число -> саме число."""
    if isinstance(value, (list, tuple)):
        a, b = value
        return random.uniform(float(a), float(b))
    return float(value)


def setup_logging(log_file: str | None, verbose: bool = False) -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    console.setFormatter(fmt)
    root.addHandler(console)
    if log_file:
        from logging.handlers import RotatingFileHandler
        # не більше ~4 файлів по 5 МБ — на сервері лог не з'їсть диск
        fh = RotatingFileHandler(log_file, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
        root.addHandler(fh)
    logging.getLogger("telethon").setLevel(logging.WARNING)


def setup_chat_log(path: str | None) -> None:
    """Окремий файл з усім листуванням із ботом (людський формат, з ротацією)."""
    chat = logging.getLogger("grinder.chat")
    chat.propagate = False
    chat.setLevel(logging.INFO)
    if not path:
        chat.disabled = True
        return
    from logging.handlers import RotatingFileHandler
    fh = RotatingFileHandler(path, maxBytes=5_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    chat.addHandler(fh)


def keep_awake(enable: bool) -> bool:
    """Windows: просимо систему не засинати, поки гріндер працює (як це роблять відеоплеєри).
    Екран при цьому може гаснути. Закриття кришки ноутбука/кнопка сну це не блокує."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if enable else 0)
        return ctypes.windll.kernel32.SetThreadExecutionState(flags) != 0
    except Exception as e:
        log.debug("keep_awake: %s", e)
        return False
