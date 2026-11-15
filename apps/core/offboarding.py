"""Реестр «хвостов» — незакрытых дел сотрудника перед блокировкой.

Каждое приложение добавляет сюда свои проверки (в AppConfig.ready):

    from apps.core.offboarding import Tail, register

    @register
    def unfinished_tasks(user):
        tasks = ...
        if not tasks:
            return []
        return [Tail("Незавершённые задачи", [str(t) for t in tasks], url)]

Проверка получает пользователя и возвращает список Tail (пустой — хвостов нет).
Заблокировать сотрудника можно, только когда все проверки вернули пустые списки.
"""
from dataclasses import dataclass, field

_checks = []


@dataclass
class Tail:
    title: str  # что это, например «Неиспользованные приглашения»
    items: list = field(default_factory=list)  # конкретные записи
    url: str = ""  # где это исправить


def register(check):
    if check not in _checks:
        _checks.append(check)
    return check


def get_tails(user):
    tails = []
    for check in _checks:
        tails.extend(check(user))
    return tails
