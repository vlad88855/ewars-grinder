"""Розбір текстів бота. Усі регулярки звірені з реальним логом."""
from __future__ import annotations

import re

from .util import clean_name, norm
from .view import View


def _int(pattern: str, text: str) -> int | None:
    m = re.search(pattern, text)
    return int(m.group(1)) if m else None


# --- ресурси ---------------------------------------------------------------

# Службове повідомлення, яке бот постійно редагує: "💎 43  💰 91187 🍗 8729 🪵 2130  📦 102046/148000"
TICKER = re.compile(r"💎\s*(\d+)\s+💰\s*(\d+)\s+🍗\s*(\d+)\s+🪵\s*(\d+)\s+📦\s*(\d+)\s*/\s*(\d+)")


def resources(text: str) -> dict | None:
    m = TICKER.search(text)
    if m:
        d, g, f, mat, st, cap = map(int, m.groups())
        return {"diamonds": d, "gold": g, "food": f, "materials": mat, "storage": st, "storage_cap": cap}
    if "Золото:" in text and "Склади:" in text:  # головне меню
        out = {}
        for key, pat in (("gold", r"Золото:\s*(\d+)"), ("food", r"Їжа:\s*(\d+)"),
                         ("materials", r"Матеріали:\s*(\d+)"), ("diamonds", r"Діаманти:\s*(\d+)"),
                         ("cavalry", r"Кавалерія:\s*(\d+)")):
            v = _int(pat, text)
            if v is not None:
                out[key] = v
        m = re.search(r"Склади:\s*(\d+)\s*/\s*(\d+)", text)
        if m:
            out["storage"], out["storage_cap"] = int(m.group(1)), int(m.group(2))
        return out or None
    return None


def food_overview(text: str) -> dict | None:
    """Блок «🌾 Огляд їжі» головного меню (за хвилину):
    🍗 Загальне виробництво: 510/хв · 🍖 Споживання: 462/хв · 👥 Після найму в черзі: 601/хв."""
    if "Огляд їжі" not in text:
        return None
    prod = _int(r"Загальне виробництво:\s*(\d+)\s*/\s*хв", text)
    cons = _int(r"Споживання:\s*(\d+)\s*/\s*хв", text)
    if prod is None or cons is None:
        return None
    return {"production": prod, "consumption": cons,
            "projected": _int(r"Після найму в черзі:\s*(\d+)\s*/\s*хв", text)}


# --- Чумацький двір ----------------------------------------------------------

def caravan_slots(text: str) -> tuple[int, int] | None:
    m = re.search(r"Місця для караванів:\s*(\d+)\s*/\s*(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def multiplier(text: str) -> float | None:
    m = re.search(r"множник прибутку:\s*×\s*([\d.,]+)", text)
    return float(m.group(1).replace(",", ".")) if m else None


def cargo(text: str) -> int | None:
    return _int(r"Вантаж:\s*(\d+)\s*золота", text)


def soldiers(text: str) -> tuple[int, int] | None:
    m = re.search(r"Солдати:\s*(\d+)\s*/\s*(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def travel_minutes(text: str) -> int | None:
    return _int(r"Подорож туди й назад:\s*(\d+)\s*хв", text)


_UNIT_LINE = re.compile(r"^\W*(.+?)\s+x(\d+)\s*$")


def units_block(text: str, header: str) -> dict[str, int] | None:
    """Рядки 'emoji Назва xN' одразу після рядка-заголовка (напр. 'Охорона:')."""
    m = re.search(re.escape(header) + r"[ \t]*\n((?:[^\n]*x\d+[ \t]*(?:\n|$))+)", text)
    if not m:
        return None
    out: dict[str, int] = {}
    for line in m.group(1).splitlines():
        mm = _UNIT_LINE.match(line.strip())
        if mm:
            name = clean_name(mm.group(1))
            out[name] = out.get(name, 0) + int(mm.group(2))
    return out


def guard_on_screen(text: str) -> dict[str, int]:
    return units_block(text, "Охорона:") or {}


def unit_buttons(view: View) -> dict[str, tuple[str, int, object]]:
    """Список юнітів на екрані вибору охорони: norm(назва) -> (назва, доступно, кнопка)."""
    out = {}
    for b in view.buttons:
        if not re.search(r"_add_[a-z]+$", b.ds):
            continue
        m = re.match(r"^(.*?)\s*\((\d+)\)\s*$", b.text)
        if m:
            name = clean_name(m.group(1))
            out[norm(name)] = (name, int(m.group(2)), b)
    return out


def caravan_sent(text: str) -> int | None:
    return _int(r"Караван вирушив із вантажем у\s*(\d+)\s*золота", text)


def my_gold(text: str) -> int | None:
    """Екран суми каравану: «💰 Ваше золото: 27930»."""
    return _int(r"Ваше золото:\s*(\d+)", text)


def safe_cargo(text: str) -> tuple[int, int] | None:
    """Екран суми безпечного каравану: «📦 Вантаж: 100/3000 золота» -> (вантаж, максимум)."""
    m = re.search(r"Вантаж:\s*(\d+)\s*/\s*(\d+)\s*золота", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def safe_minutes(text: str) -> int | None:
    """«⏳ Повний час маршруту: 30 хв (×3)»."""
    return _int(r"Повний час маршруту:\s*(\d+)\s*хв", text)


def safe_returned(text: str) -> dict | None:
    """«🛡️ Рейс безпечних караванів · ⚓ Балтійський ринок … Повернулися додому: 1/1 караванів
    💰 Доставлено: 3420 золота 📈 Прибуток: 420 золота». На півдорозі приходить ще одне —
    «📦 Завершили обмін: 1/1 … Вкладено … Після обміну» — це НЕ повернення (золото ще в дорозі)."""
    if "Рейс безпечних караванів" not in text or "Повернулися додому" not in text:
        return None
    m = re.search(r"Рейс безпечних караванів\s*·\s*\W*\s*(.+)", text)
    k = re.search(r"Повернулися додому:\s*(\d+)\s*/\s*(\d+)", text)
    return {
        "region": m.group(1).strip() if m else None,
        "back": int(k.group(1)) if k else None, "of": int(k.group(2)) if k else None,
        "delivered": _int(r"Доставлено:\s*(\d+)", text),
        "profit": _int(r"Прибуток:\s*(\d+)", text),
    }


def caravan_returned(text: str) -> dict | None:
    if "караван повернувся" not in text.lower():
        return None
    m = re.search(r"Регіон:\s*(.+)", text)
    return {
        "region": clean_name(m.group(1)) if m else None,
        "invested": _int(r"Інвестовано:\s*(\d+)", text),
        "returned": _int(r"Повернено:\s*(\d+)", text),
        "bonus": _int(r"Подяка купця:\s*\+?(\d+)", text),
        "guards": units_block(text, "Охоронці повернулися:"),  # None = блоку немає
    }


# --- будівлі -----------------------------------------------------------------

def active_upgrades(text: str) -> set[str]:
    """'🐪 Чумацький двір: 9→10 ⌛️ ...' у повідомленнях розділів -> {norm(назва)}."""
    return {norm(m.group(1)) for m in re.finditer(r"^(.+?):\s*\d+\s*→\s*\d+\s*⌛", text, re.M)}


def upgrade_cost(text: str) -> dict | None:
    """Вартість наступного рівня. Заголовок буває «Покращення: 7 → 8» (Оборона),
    «⬆️ Рівень 7» (Верф), «⬆️ Покращити до рівня 11» (Алхімік), «🍻 Покращити Шинок до рівня 10»."""
    found = [m.start() for m in (re.search(r"Покращення", text), re.search(r"⬆\ufe0f?\s*Рівень", text),
                                 re.search(r"Покращити\b[^\n]*рівня", text)) if m]
    if not found:
        return None
    return costs(text[min(found):]) or None


# --- числа з пробілами ("10 000", "54 300") ---------------------------------

_NUM = r"(\d[\d   ]*\d|\d)"


def num(s: str) -> int:
    return int(re.sub(r"[   ]", "", s))


def _num(pattern: str, text: str) -> int | None:
    m = re.search(pattern.replace("{N}", _NUM), text)
    return num(m.group(1)) if m else None


def costs(text: str) -> dict:
    """Вартість у двох форматах бота:
      '💰 Золото: 10 000 / 🍗 Їжа: … / 🪵 Матеріали: …'   (Оборона, Академія, кораблі)
      '💰 9900 🍗 6600 🪵 5000'                             (Дім Алхіміка, Шинок)
    -> {'gold':…, 'food':…, 'materials':…}"""
    out = {}
    for key, word in (("gold", "Золото"), ("food", "Їжа"), ("materials", "Матеріали")):
        v = _num(word + r":\s*{N}", text)
        if v is not None:
            out[key] = v
    if not out:
        for key, emo in (("gold", "💰"), ("food", "🍗"), ("materials", "🪵")):
            v = _num(emo + r"\s*{N}", text)
            if v is not None:
                out[key] = v
    return out


def hire_queue(text: str) -> tuple[int, int] | None:
    """'📜 Черга: 47/180' -> (47, 180)"""
    m = re.search(r"Черга:\s*(\d+)\s*/\s*(\d+)", text)
    return (int(m.group(1)), int(m.group(2))) if m else None


def not_enough(text: str) -> bool:
    return "Недостатньо ресурсів" in text


# --- найм ----------------------------------------------------------------------

def hire_list(view: View) -> dict[str, tuple[str, str, dict, object]]:
    """Екран 'Найняти': norm(назва) -> (назва, код, ціна за 1, кнопка).
    Кнопки: 'Хакапеліт (💰 88 🍗 88 🪵 48)' / 'Кірасир (💰 300)', data ..._hire_<код>."""
    out = {}
    for b in view.buttons:
        m = re.search(r"_hire_([a-z]+)$", b.ds)
        if not m:
            continue
        name = clean_name(b.text.split("(")[0])
        price = {}
        for key, emo in (("gold", "💰"), ("food", "🍗"), ("materials", "🪵")):
            v = _num(emo + r"\s*{N}", b.text)
            if v is not None:
                price[key] = v
        out[norm(name)] = (name, m.group(1), price, b)
    return out


def hire_options(view: View) -> tuple[dict[int, object], tuple[int, object] | None]:
    """Екран юніта: {+N: кнопка}, (Max N, кнопка). Data ..._hire_<код>_<N>."""
    plus, mx = {}, None
    for b in view.buttons:
        m = re.search(r"_hire_[a-z]+_(\d+)$", b.ds)
        if not m:
            continue
        n = int(m.group(1))
        if "Max" in b.text:
            mx = (n, b)
        else:
            plus[n] = b
    return plus, mx


def hire_owned_total(text: str) -> int | None:
    """Шинок: 'Для ціни враховано (наявні + замовлені): 203' — усі юніти, і ті, що в караванах."""
    return _num(r"наявні \+ замовлені\):\s*{N}", text)


def price_multiplier(text: str) -> float | None:
    m = re.search(r"Поточна ціна ринку:\s*×\s*([\d.,]+)", text)
    return float(m.group(1).replace(",", ".")) if m else None


def queue_full(text: str) -> bool:
    return "Черга найму переповнена" in text


def storage_overflow_msg(text: str) -> bool:
    """«⚠️ Склад переповнений!» / «📦💨 Склади переповнені! Втрачено…» — але не «Черга найму переповнена»
    (до v37 через неї в лог ішло хибне «📦 Склад переповнений»)."""
    return re.search(r"склад\w*\s+переповнен", text, re.I) is not None


def button_gold(btn) -> int | None:
    return _num(r"💰\s*{N}", btn.text)


# --- ринок -----------------------------------------------------------------------

def market_rates(text: str) -> dict:
    out = {}
    for key, word in (("food", "Їжа"), ("materials", "Матеріали")):
        m = re.search(word + r":\s*([\d.,]+)", text)
        if m:
            out[key] = float(m.group(1).replace(",", "."))
    return out


def market_amount(text: str) -> int | None:
    return _num(r"Кількість:\s*{N}", text)


def market_price(text: str) -> int | None:
    """Скільки золота коштує обрана кількість ('💰: 634')."""
    return _num(r"💰:\s*{N}", text)


def market_sell_gold(text: str) -> int | None:
    """Скільки золота дадуть за обрану кількість при продажу ('🍗→💰: 542', '🪵→💰: 449')."""
    return _num(r"→💰:\s*{N}", text)


# --- академія ----------------------------------------------------------------------

def academy_topup(text: str) -> dict | None:
    if "Поповнення бюджету Академії" not in text:
        return None
    i = text.find("Вартість поповнення")
    return {
        "budget": _num(r"Поточний бюджет:\s*{N}", text),
        "cost": costs(text[i:]) if i >= 0 else {},
        "max": _num(r"Доступний максимум:\s*{N}", text),
    }


# --- алхімік ----------------------------------------------------------------------

def alchemy(text: str) -> dict | None:
    if "Дім Алхіміка" not in text or "Шанс" not in text:
        return None
    m = re.search(r"Час очікування:\s*(\S+)", text)
    cooldown = 0
    if m and m.group(1) != "✅":
        mm = re.match(r"(\d+):(\d+):(\d+)", m.group(1))
        cooldown = int(mm.group(1)) * 3600 + int(mm.group(2)) * 60 + int(mm.group(3)) if mm else None
    return {
        "diamonds": _num(r"Діаманти:\s*{N}", text),
        "chance": _num(r"Шанс створення діаманту:\s*{N}", text),
        "cost": _num(r"Створити діамант — вартість:\s*{N}", text),
        "cooldown": cooldown,     # 0 = можна створювати, None = не зміг розібрати
    }


# --- таймери покращень ---------------------------------------------------------------

_DUR = r"⌛️?\s*(?:(\d+)d\s+)?(\d+):(\d+):(\d+)"


def _dur(m) -> int:
    d, h, mi, s = (int(x) if x else 0 for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def active_upgrades_eta(text: str) -> dict[str, int]:
    """Повідомлення розділу: '🐪 Чумацький двір: 9→10 ⌛️ 1d 14:52:43' -> {norm(назва): секунд до кінця}."""
    out = {}
    for m in re.finditer(r"^(.+?):\s*\d+\s*→\s*\d+\s*" + _DUR, text, re.M):
        d, h, mi, s = (int(x) if x else 0 for x in m.groups()[1:])
        out[norm(m.group(1))] = d * 86400 + h * 3600 + mi * 60 + s
    return out


def window_upgrade_eta(text: str) -> int | None:
    """Вікно будівлі, що зараз покращується: секунд до кінця (таймер перед 'Покращення завершиться')."""
    i = text.find("Покращення завершиться")
    if i < 0:
        return None
    found = list(re.finditer(_DUR, text[:i]))
    return _dur(found[-1]) if found else None


# --- армія -----------------------------------------------------------------------------

def army_counts(text: str) -> dict[str, int] | None:
    """Розділ «🛡️ Армія»: гарнізон + «У процесі найму» -> {norm(назва): кількість}.
    (Юніти в караванах тут не показані — їх додає ArmyTask зі стану.)"""
    if "Гарнізон" not in text:
        return None
    out: dict[str, int] = {}
    for header in ("Гарнізон", "У процесі найму"):
        for name, n in (units_block(text, header) or {}).items():
            out[norm(name)] = out.get(norm(name), 0) + n
    return out


# --- верф -----------------------------------------------------------------------------

def shipyard_counts(text: str) -> dict | None:
    """'🔨 Будується: 0/3', '⌛ У черзі: 0/12' -> {'building': (0, 3), 'queue': (0, 12)}"""
    b = re.search(r"Будується:\s*(\d+)\s*/\s*(\d+)", text)
    q = re.search(r"У черзі:\s*(\d+)\s*/\s*(\d+)", text)
    if not b:
        return None
    return {"building": (int(b.group(1)), int(b.group(2))),
            "queue": (int(q.group(1)), int(q.group(2))) if q else (0, 0)}


def slot_release(text: str):
    """'Найближче звільнення місця для будівництва: 04.12.2026 07:50' -> datetime (час гри = місцевий)."""
    from datetime import datetime
    m = re.search(r"звільнення місця[^:]*:\s*(\d{2}\.\d{2}\.\d{4} \d{2}:\d{2})", text)
    return datetime.strptime(m.group(1), "%d.%m.%Y %H:%M") if m else None


def fleet_registry(text: str) -> dict[str, int] | None:
    """Сторінка «📜 Морський реєстр» (по 5 кораблів, ▶️ — далі): '🚤 Бриг #2', '🚢 Лінійний корабель #17'
    -> {norm(клас): кількість}. Кораблі в будівництві й черзі тут не показані."""
    if "Морський реєстр" not in text:
        return None
    out: dict[str, int] = {}
    for m in re.finditer(r"^[^\w\n]*?([^\W\d][^#\n]*?)\s*#\d+\s*$", text, re.M):
        k = norm(m.group(1))
        out[k] = out.get(k, 0) + 1
    return out


def ship_price(text: str) -> dict | None:
    """Екран корабля: блок «🪙 Ціна корабля» (до «📦 На складі»)."""
    i = text.find("Ціна корабля")
    if i < 0:
        return None
    j = text.find("На складі", i)
    return costs(text[i:j if j > 0 else None]) or None
