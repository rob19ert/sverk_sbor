"""Демо-шаблон и проекты для manage.py seed_demo. Повторный запуск не создаёт дубликатов."""
from datetime import timedelta

from django.utils import timezone

from apps.catalog.models import Item, Section

from . import services
from .models import Project, ProductTemplate, ProjectStage

DEMO_PRODUCT = "Квадрокоптер учебный К-1"


def seed_projects(manager):
    """Возвращает (новых шаблонов, новых проектов)."""
    item = Item.objects.filter(section=Section.PRODUCTS, name=DEMO_PRODUCT).first()
    if item is None:
        return 0, 0
    new_templates = new_projects = 0
    template = ProductTemplate.objects.filter(item=item).first()
    if template is None:
        template = services.create_template(
            ProductTemplate(item=item, description="Учебный квадрокоптер для курсов пилотирования."), manager
        )
        new_templates += 1

    today = timezone.localdate()
    demo = [
        ("К-1, партия 1 (10 шт.)", 10, today + timedelta(days=14), 2),
        ("К-1, партия 2 (20 шт.)", 20, today + timedelta(days=45), 0),
    ]
    for name, quantity, deadline, done_stages in demo:
        if Project.objects.filter(name=name).exists():
            continue
        project = services.create_project(
            Project(name=name, quantity=quantity, deadline=deadline, manager=manager, template=template), manager
        )
        new_projects += 1
        if done_stages:
            services.change_project_status(manager, project, Project.Status.IN_PROGRESS)
            stages = list(project.active_stages())
            for stage in stages[:done_stages]:
                services.change_stage_status(manager, stage, ProjectStage.Status.DONE)
            services.change_stage_status(manager, stages[done_stages], ProjectStage.Status.IN_PROGRESS)
    return new_templates, new_projects
