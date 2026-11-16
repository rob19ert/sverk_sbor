"""Демо-шаблон и проекты для manage.py seed_demo. Повторный запуск не создаёт дубликатов."""
from datetime import timedelta

from django.utils import timezone

from apps.catalog.models import Item, Section

from . import services
from .models import BomFolder, BomLine, Project, ProductTemplate, ProjectStage

DEMO_PRODUCT = "Квадрокоптер учебный К-1"

# BOM демо-шаблона: (папка или None, наименование позиции, количество, примечание).
# Снятый микроконтроллер — нарочно, чтобы была видна жёлтая подсветка и «Заменить на аналог».
DEMO_BOM = [
    ("Электроника", "Резистор 10 кОм 0603", 40, ""),
    ("Электроника", "Конденсатор 100 нФ 0603", 60, ""),
    ("Электроника", "STM32F405RGT6 (старая ревизия)", 10, "по одному на изделие"),
    ("Платы", "Плата ПК-1 ревизия B", 10, ""),
    (None, "Конденсатор 10 мкФ 0805", 20, "запас"),
]


def seed_template_bom(template, user):
    """Заполняет BOM шаблона, если он пуст. Модели — напрямую, минуя проверки:
    снятая позиция в демо-BOM нужна намеренно."""
    if template.bom_lines.exists():
        return
    folders = {}
    for folder_name, item_name, quantity, note in DEMO_BOM:
        item = Item.objects.filter(name=item_name).first()
        if item is None:
            continue
        folder = None
        if folder_name:
            if folder_name not in folders:
                folders[folder_name], _ = BomFolder.objects.get_or_create(
                    template=template, name=folder_name, defaults={"created_by": user}
                )
            folder = folders[folder_name]
        BomLine.objects.create(
            template=template, folder=folder, item=item, quantity=quantity, note=note, created_by=user
        )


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
    seed_template_bom(template, manager)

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
