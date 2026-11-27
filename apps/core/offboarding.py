"""Реестр «хвостов» — незакрытых дел сотрудника перед блокировкой.

Каждое приложение добавляет сюда свои проверки (в AppConfig.ready):

    from apps.core.offboarding import Tail, register

    @register
    def unfinished_tasks(user):
        tasks = ...
        if not tasks:
            return []
        return [Tail("Незавершённые задачи", [str(t) for t in tasks], url)]

Строка хвоста может быть просто текстом или TailItem с кнопками действий
прямо на странице блокировки:

    TailItem("Пайка платы — В работе", [
        TailAction("Убрать из исполнителей", url),                   # просто кнопка
        TailAction("Передать", url, choices=[(user.pk, "ФИО"), ...]), # выбор человека + кнопка
    ])

Действие — POST на url; выбранный человек приходит в поле «to».

Проверка получает пользователя и возвращает список Tail (пустой — хвостов нет).
Заблокировать сотрудника можно, только когда все проверки вернули пустые списки.
"""
from dataclasses import dataclass, field

_checks = []


@dataclass
class TailAction:
    label: str
    url: str
    choices: list = None  # [(pk, имя)] — если задан, рядом выбор человека


@dataclass
class TailItem:
    text: str
    actions: list = field(default_factory=list)


@dataclass
class Tail:
    title: str  # что это, например «Неиспользованные приглашения»
    items: list = field(default_factory=list)  # конкретные записи (строки или TailItem)
    url: str = ""  # где это исправить


def register(check):
    if check not in _checks:
        _checks.append(check)
    return check


def get_tails(user):
    tails = []
    for check in _checks:
        tails.extend(check(user))
    for tail in tails:
        tail.items = [i if isinstance(i, TailItem) else TailItem(str(i)) for i in tail.items]
    return tails


def person_choices(users, exclude):
    """Список для выбора «кому передать»: все, кроме уходящего сотрудника."""
    return [(u.pk, u.display_name) for u in users if u.pk != exclude.pk]
