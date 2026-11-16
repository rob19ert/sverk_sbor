"""Проверки «хвостов» от раздела «Проекты». Подключаются в apps.py."""
from django.urls import reverse

from apps.core.offboarding import Tail, register

from .models import Project


@register
def managed_projects(user):
    projects = Project.objects.filter(manager=user).exclude(status__in=Project.CLOSED_STATUSES)
    if not projects:
        return []
    return [
        Tail(
            "Проекты, где он ответственный руководитель",
            [f"{p.name} — {p.get_status_display()}" for p in projects],
            reverse("projects"),
        )
    ]
