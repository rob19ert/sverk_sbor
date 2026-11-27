"""Проверки «хвостов» от раздела «Проекты». Подключаются в apps.py."""
from django.urls import reverse

from apps.core.offboarding import Tail, TailAction, TailItem, person_choices, register

from .forms import manager_choices
from .models import Project


@register
def managed_projects(user):
    projects = Project.objects.filter(manager=user).exclude(status__in=Project.CLOSED_STATUSES)
    if not projects:
        return []
    choices = person_choices(manager_choices(), exclude=user)
    items = [
        TailItem(
            f"{p.name} — {p.get_status_display()} (задачи проекта перейдут вместе с ним)",
            [TailAction("Передать", reverse("project_handover", args=[p.pk, user.pk]), choices=choices)],
        )
        for p in projects
    ]
    return [
        Tail(
            "Проекты, где он ответственный руководитель",
            items,
            reverse("projects"),
        )
    ]
