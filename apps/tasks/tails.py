"""Проверки «хвостов» от раздела «Задачи». Подключаются в apps.py."""
from django.urls import reverse
from django.utils.formats import date_format

from apps.accounts.models import User
from apps.core.offboarding import Tail, TailAction, TailItem, person_choices, register
from apps.projects.forms import manager_choices

from .models import Task


def _text(task):
    where = f" ({task.project.name})" if task.project_id else ""
    return f"{task.title}{where} — {task.get_status_display()}, срок {date_format(task.deadline, 'SHORT_DATE_FORMAT')}"


@register
def unfinished_tasks(user):
    tasks = Task.objects.open().filter(assignees=user).select_related("project").prefetch_related("assignees")
    if not tasks:
        return []
    people = person_choices(User.objects.assignable(), exclude=user)
    items = []
    for task in tasks:
        if len(task.assignees.all()) > 1:
            action = TailAction("Убрать из исполнителей", reverse("task_handover_remove", args=[task.pk, user.pk]))
        else:
            action = TailAction("Передать", reverse("task_handover_assignee", args=[task.pk, user.pk]), choices=people)
        items.append(TailItem(_text(task), [action]))
    return [Tail("Незавершённые задачи", items, reverse("tasks") + f"?scope=all&assignee={user.pk}")]


@register
def managed_tasks(user):
    """Задачи без проекта, где он ответственный руководитель (у задач с проектом — см. проекты)."""
    tasks = Task.objects.open().filter(project__isnull=True, manager=user)
    if not tasks:
        return []
    managers = person_choices(manager_choices(), exclude=user)
    items = [
        TailItem(_text(t), [TailAction("Передать", reverse("task_handover_manager", args=[t.pk, user.pk]), choices=managers)])
        for t in tasks
    ]
    return [Tail("Задачи без проекта, где он ответственный руководитель", items, "")]
