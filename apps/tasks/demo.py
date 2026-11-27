"""Демо-задачи для manage.py seed_demo. Повторный запуск не создаёт дубликатов."""
from datetime import timedelta

from django.utils import timezone

from apps.accounts.models import User
from apps.projects.models import Project

from .models import Task

T = Task.Status


def seed_tasks(manager):
    """Несколько задач: с проектом и без, одна просроченная, одна на проверке."""
    today = timezone.localdate()
    assembler = User.objects.filter(username="assembler_demo").first()
    both = User.objects.filter(username="manager_assembler_demo").first()
    people = [u for u in (assembler, both) if u]
    if not people:
        return 0
    project = Project.objects.exclude(status__in=Project.CLOSED_STATUSES).order_by("pk").first()
    stages = list(project.active_stages()[:2]) if project else []
    demo = [
        ("Подготовить компоненты к пайке", project, stages[0] if stages else None, people, today + timedelta(days=3), T.IN_PROGRESS),
        ("Пайка основных узлов, первая партия", project, stages[1] if len(stages) > 1 else None, people[:1], today - timedelta(days=2), T.NEW),
        ("Проверить паяльную станцию", None, None, people[-1:], today + timedelta(days=1), T.REVIEW),
        ("Разобрать стеллаж 3", None, None, people, today + timedelta(days=7), T.NEW),
    ]
    created = 0
    for title, proj, stage, assignees, deadline, status in demo:
        if Task.objects.filter(title=title).exists():
            continue
        task = Task.objects.create(
            title=title, project=proj, stage=stage, manager=None if proj else manager,
            deadline=deadline, status=status, created_by=manager,
        )
        task.assignees.set(assignees)
        created += 1
    return created
