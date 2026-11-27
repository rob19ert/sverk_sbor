"""Задачи.

Задача может быть привязана к проекту и этапу или быть сама по себе
(например, «Разобрать стеллаж 3»). Исполнителей может быть несколько,
статус у них общий. Статусы меняются только через services.py.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone
from simple_history.models import HistoricalRecords

from apps.core.models import BaseModel
from apps.projects.models import Project, ProjectStage


class TaskQuerySet(models.QuerySet):
    def open(self):
        return self.exclude(status__in=Task.CLOSED_STATUSES)

    def overdue(self):
        return self.open().filter(deadline__lt=timezone.localdate())


class Task(BaseModel):
    class Status(models.TextChoices):
        NEW = "new", "Новая"
        IN_PROGRESS = "in_progress", "В работе"
        REVIEW = "review", "На проверке"
        DONE = "done", "Готово"
        POSTPONED = "postponed", "Отложена"
        CANCELLED = "cancelled", "Отменена"

    CLOSED_STATUSES = (Status.DONE, Status.CANCELLED)

    title = models.CharField("Название", max_length=200)
    description = models.TextField("Описание", blank=True)
    project = models.ForeignKey(
        Project, verbose_name="Проект", null=True, blank=True, on_delete=models.PROTECT, related_name="tasks"
    )
    stage = models.ForeignKey(
        ProjectStage, verbose_name="Этап", null=True, blank=True, on_delete=models.PROTECT, related_name="tasks"
    )
    # Только для задач без проекта. У задач с проектом руководитель берётся из проекта.
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Ответственный руководитель",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="managed_tasks",
    )
    assignees = models.ManyToManyField(settings.AUTH_USER_MODEL, verbose_name="Исполнители", related_name="tasks")
    deadline = models.DateField("Дедлайн")
    status = models.CharField("Статус", max_length=20, choices=Status.choices, default=Status.NEW)

    history = HistoricalRecords(m2m_fields=[assignees])

    objects = TaskQuerySet.as_manager()

    class Meta:
        verbose_name = "Задача"
        verbose_name_plural = "Задачи"
        ordering = ["deadline", "id"]
        constraints = [
            # Этап без проекта не бывает.
            models.CheckConstraint(condition=Q(stage__isnull=True) | Q(project__isnull=False), name="task_stage_needs_project"),
        ]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("task_detail", args=[self.pk])

    @property
    def responsible_manager(self):
        """Ответственный руководитель: из проекта, а у задачи без проекта — свой."""
        if self.project_id:
            return self.project.manager
        return self.manager

    @property
    def is_closed(self):
        return self.status in self.CLOSED_STATUSES

    @property
    def is_overdue(self):
        """Просрочена: дедлайн раньше сегодняшнего дня, и задача не закрыта."""
        return not self.is_closed and self.deadline < timezone.localdate()

    def clean(self):
        errors = {}
        if self.stage_id and not self.project_id:
            errors["stage"] = "Этап можно выбрать только вместе с проектом."
        elif self.stage_id and self.stage.project_id != self.project_id:
            errors["stage"] = "Этот этап относится к другому проекту."
        elif self.stage_id and self.stage.is_removed:
            errors["stage"] = "Этот этап удалён из проекта."
        if not self.project_id and not self.manager_id:
            errors["manager"] = "Для задачи без проекта укажите ответственного руководителя."
        if errors:
            raise ValidationError(errors)
