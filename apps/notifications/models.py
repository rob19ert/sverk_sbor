"""Уведомления в колокольчике.

Уведомление создаётся при событии (см. receivers.py) и больше не меняется,
кроме отметки «прочитано». Текст сохраняется в момент события: если задачу
потом переименуют, старое уведомление останется понятным.
Уведомления не удаляются.
"""
from django.conf import settings
from django.db import models

from apps.core.models import BaseModel


class Notification(BaseModel):
    class Kind(models.TextChoices):
        TASK_ASSIGNED = "task_assigned", "Назначена задача"
        TASK_REVIEW = "task_review", "Задача на проверке"
        TASK_RETURNED = "task_returned", "Задачу вернули в работу"
        PROJECT_RETURNED = "project_returned", "Проект вернули в работу"
        TASK_COMMENT = "task_comment", "Комментарий к задаче"
        WRITEOFF = "writeoff", "Списание ждёт подтверждения"
        DISCREPANCY = "discrepancy", "Расхождение на складе"
        STOCK_LOW = "stock_low", "Мало на складе"

    # created_by (из BaseModel) — кто вызвал событие; пусто, если событие системное.
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="Кому", on_delete=models.PROTECT, related_name="notifications"
    )
    kind = models.CharField("Событие", max_length=30, choices=Kind.choices)
    text = models.CharField("Текст", max_length=500)
    url = models.CharField("Ссылка", max_length=300)
    read_at = models.DateTimeField("Прочитано", null=True, blank=True)

    class Meta:
        verbose_name = "Уведомление"
        verbose_name_plural = "Уведомления"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["recipient", "read_at"], name="notif_recipient_read")]

    def __str__(self):
        return self.text

    @property
    def is_read(self):
        return self.read_at is not None
