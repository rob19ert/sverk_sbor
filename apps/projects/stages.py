"""Редактор этапов — один на три места.

  default  — этапы по умолчанию (правит администратор);
  template — этапы шаблона изделия (руководитель и администратор);
  project  — этапы проекта (руководитель и администратор, пока проект не закрыт).

Действия: добавить в конец, вставить после этапа, переименовать,
сдвинуть ↑/↓, удалить. После каждого действия этапы нумеруются заново 1, 2, 3…
"""
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils import timezone

from apps.core.permissions import is_admin, is_manager

from .models import DefaultStage, Project, ProductTemplate, ProjectStage, TemplateStage

NAME_MAX_LENGTH = 200


class StageSet:
    kind = ""
    model = None
    owner_field = None

    def __init__(self, owner=None):
        self.owner = owner

    @property
    def owner_id(self):
        return self.owner.pk if self.owner else 0

    def queryset(self):
        qs = self.model.objects.all()
        if self.owner_field:
            qs = qs.filter(**{self.owner_field: self.owner})
        return qs.order_by("order", "id")

    def stages(self):
        return list(self.queryset())

    def get_stage(self, stage_id):
        return get_object_or_404(self.queryset(), pk=stage_id)

    def can_edit(self, user):
        return is_manager(user)

    def new_stage(self, **fields):
        if self.owner_field:
            fields[self.owner_field] = self.owner
        return self.model(**fields)

    def remove(self, stage, user):
        stage.delete()


class DefaultStageSet(StageSet):
    kind = "default"
    model = DefaultStage
    title = "Этапы по умолчанию"
    hint = "Копируются в каждый новый шаблон изделия и в проект без шаблона. Уже созданные шаблоны и проекты не меняются."

    def can_edit(self, user):
        return is_admin(user)

    @property
    def back_url(self):
        return reverse("portal_settings")


class TemplateStageSet(StageSet):
    kind = "template"
    model = TemplateStage
    owner_field = "template"
    hint = "Изменения касаются только новых проектов."

    @property
    def title(self):
        return f"Этапы шаблона «{self.owner.name}»"

    @property
    def back_url(self):
        return self.owner.get_absolute_url()


class ProjectStageSet(StageSet):
    kind = "project"
    model = ProjectStage
    owner_field = "project"
    hint = "Изменения касаются только этого проекта. Удалённый этап остаётся в истории проекта."

    @property
    def title(self):
        return f"Этапы проекта «{self.owner.name}»"

    @property
    def back_url(self):
        return self.owner.get_absolute_url()

    def queryset(self):
        return super().queryset().filter(is_removed=False)

    def can_edit(self, user):
        return is_manager(user) and not self.owner.is_closed

    def remove(self, stage, user):
        stage.is_removed = True
        stage.removed_by = user
        stage.removed_at = timezone.now()
        stage.save()


def get_stage_set(kind, owner_id):
    if kind == "default":
        return DefaultStageSet()
    if kind == "template":
        return TemplateStageSet(get_object_or_404(ProductTemplate.objects.select_related("item"), pk=owner_id))
    if kind == "project":
        return ProjectStageSet(get_object_or_404(Project, pk=owner_id))
    raise Http404("Нет такого списка этапов")


# --- Действия ----------------------------------------------------------------


class StageError(Exception):
    pass


def clean_name(name):
    name = (name or "").strip()
    if not name:
        raise StageError("Введите название этапа.")
    if len(name) > NAME_MAX_LENGTH:
        raise StageError(f"Название длиннее {NAME_MAX_LENGTH} знаков.")
    return name


def _renumber(stages):
    changed = []
    for i, stage in enumerate(stages, start=1):
        if stage.order != i:
            stage.order = i
            changed.append(stage)
    if changed:
        # bulk_update не пишет историю: перестановки — не повод засорять её.
        type(changed[0]).objects.bulk_update(changed, ["order"])


@transaction.atomic
def add_stage(stage_set, user, name, after_id=None):
    """Новый этап в конец списка или сразу после этапа after_id."""
    name = clean_name(name)
    stages = stage_set.stages()
    position = len(stages)
    if after_id:
        ids = [s.pk for s in stages]
        if after_id not in ids:
            raise StageError("Этап, после которого вставляем, не найден.")
        position = ids.index(after_id) + 1
    stage = stage_set.new_stage(name=name, order=position + 1, created_by=user)
    stage.save()
    stages.insert(position, stage)
    _renumber(stages)
    return stage


@transaction.atomic
def rename_stage(stage_set, stage_id, name, description):
    stage = stage_set.get_stage(stage_id)
    stage.name = clean_name(name)
    stage.description = (description or "").strip()
    stage.save()
    return stage


@transaction.atomic
def move_stage(stage_set, stage_id, direction):
    stages = stage_set.stages()
    ids = [s.pk for s in stages]
    if stage_id not in ids:
        raise Http404
    i = ids.index(stage_id)
    j = i - 1 if direction == "up" else i + 1
    if 0 <= j < len(stages):
        stages[i], stages[j] = stages[j], stages[i]
        _renumber(stages)


@transaction.atomic
def remove_stage(stage_set, stage_id, user):
    stage = stage_set.get_stage(stage_id)
    stage_set.remove(stage, user)
    _renumber(stage_set.stages())
