"""Задачи в шаблонах:

    {% load task_tags %}
    <span class="badge {{ task.status|task_badge }}">
    {% project_tasks project %}   — блок задач на странице проекта
"""
from django import template

from apps.core.permissions import is_manager

register = template.Library()

COLORS = {
    "new": "text-bg-info",
    "in_progress": "text-bg-primary",
    "review": "text-bg-warning",
    "done": "text-bg-success",
    "postponed": "text-bg-light border",
    "cancelled": "text-bg-secondary",
}


@register.filter
def task_badge(status):
    return COLORS.get(status, "text-bg-secondary")


@register.inclusion_tag("tasks/_project_tasks.html", takes_context=True)
def project_tasks(context, project):
    """Задачи проекта по этапам: открытые сверху, закрытые ниже и бледнее."""
    from apps.tasks.models import Task
    from apps.tasks.views import with_overdue_first

    tasks = list(
        with_overdue_first(Task.objects.filter(project=project))
        .select_related("stage")
        .prefetch_related("assignees")
    )
    tasks.sort(key=lambda t: t.is_closed)  # сортировка устойчивая: порядок внутри сохраняется
    groups = []
    for stage in project.stages.all():
        stage_tasks = [t for t in tasks if t.stage_id == stage.pk]
        if stage_tasks or not stage.is_removed:
            groups.append({"title": stage.name + (" (этап удалён)" if stage.is_removed else ""), "tasks": stage_tasks})
    no_stage = [t for t in tasks if t.stage_id is None]
    if no_stage:
        groups.append({"title": "Без этапа", "tasks": no_stage})
    user = context["request"].user
    return {
        "project": project,
        "groups": [g for g in groups if g["tasks"]],
        "total": len(tasks),
        "can_add": is_manager(user) and not project.is_closed,
    }
