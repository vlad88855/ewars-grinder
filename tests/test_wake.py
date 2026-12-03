"""Після повернення каравану: спершу новий повний караван, потім у тому самому проході — усі, хто
витрачає золото (охорона, армія, флот, покращення). Лог 30.11 16:30–16:44: золото прийшло, а донайм
чекав свого розкладу (раз на 20–40 хв), склад переповнився золотом і воно згоріло."""
import copy

from grinder.app import GOLD_SPENDERS, TASK_NAMES, task_ready, wake_after
from grinder.config import DEFAULTS
from grinder.state import DEFAULT_STATE

FAR = 10 ** 9


def plan(names):
    return {n: FAR for n in names}


def run_order(tasks, next_at, now):
    """Які завдання підуть у проході о `now` і в якому порядку (як головний цикл)."""
    ran = set()
    order = []
    for name in TASK_NAMES:
        if name in tasks and task_ready(name, tasks, next_at, ran, now):
            ran.add(name)
            order.append(name)
    return order


def test_caravan_return_sends_caravan_then_spenders_in_same_pass():
    cfg, state = copy.deepcopy(DEFAULTS), copy.deepcopy(DEFAULT_STATE)
    tasks = ["storage", "food_reserve", "caravans", "upgrades", "guard_hiring", "army", "fleet"]
    next_at = plan(tasks)
    wake_after({"caravan"}, tasks, next_at, state, cfg, now=1000.0)
    at = next_at["caravans"]
    lo, hi = cfg["caravans"]["after_return_delay_sec"]
    assert 1000 + lo <= at <= 1000 + hi
    for name in ("upgrades", "guard_hiring", "army", "fleet"):
        assert next_at[name] == at
    assert next_at["food_reserve"] == FAR                         # їжа йде перед караваном — її не будимо
    order = run_order(tasks, next_at, at)
    assert order.index("caravans") < order.index("guard_hiring") < order.index("army")
    assert set(order) >= {"caravans", "upgrades", "guard_hiring", "army", "fleet"}


def test_overflow_wakes_caravan_and_spenders():
    cfg, state = copy.deepcopy(DEFAULTS), copy.deepcopy(DEFAULT_STATE)
    tasks = ["storage", "caravans", "guard_hiring", "army", "fleet"]
    next_at = plan(tasks)
    wake_after({"overflow"}, tasks, next_at, state, cfg, now=0.0)
    assert all(next_at[n] <= 60 for n in tasks)
    assert next_at["guard_hiring"] == next_at["caravans"]


def test_without_caravan_task_spenders_still_wake():
    cfg, state = copy.deepcopy(DEFAULTS), copy.deepcopy(DEFAULT_STATE)
    tasks = ["guard_hiring", "army"]
    next_at = plan(tasks)
    wake_after({"caravan"}, tasks, next_at, state, cfg, now=0.0)
    assert next_at["guard_hiring"] <= 60 and next_at["army"] <= 60


def test_spenders_list_is_known_tasks():
    assert set(GOLD_SPENDERS) <= set(TASK_NAMES)
