"""Кто какое уведомление получает (таблица из ТЗ, раздел 8).

Каждый обработчик подключён к сигналу своего раздела (apps.py → ready).
Сигналы отправляются внутри транзакции действия. Чтобы ошибка в уведомлении
не отменила само действие (например, списание), обработчик работает
в своей «точке сохранения» и при ошибке только пишет её в журнал.
"""
import logging
from functools import wraps

from django.db import transaction
from django.urls import reverse
from django.utils.text import Truncator

from apps.core.models import PortalSettings

from .models import Notification
from .services import admins, notify

K = Notification.Kind
log = logging.getLogger(__name__)


def safe(handler):
    @wraps(handler)
    def wrapper(*args, **kwargs):
        try:
            with transaction.atomic():
                handler(*args, **kwargs)
        except Exception:
            log.exception("Не удалось создать уведомление (%s)", handler.__name__)

    return wrapper


def short(text, limit=150):
    return Truncator(" ".join((text or "").split())).chars(limit)


# --- Задачи ------------------------------------------------------------------------


@safe
def on_task_assigned(sender, task, users, user, **kwargs):
    notify(users, K.TASK_ASSIGNED, f"Вам назначена задача «{task.title}»", task.get_absolute_url(), actor=user)


@safe
def on_task_sent_to_review(sender, task, user, **kwargs):
    notify([task.responsible_manager], K.TASK_REVIEW, f"Задача «{task.title}» ждёт проверки", task.get_absolute_url(), actor=user)


@safe
def on_task_returned(sender, task, user, comment, **kwargs):
    notify(
        task.assignees.all(),
        K.TASK_RETURNED,
        f"Задачу «{task.title}» вернули в работу: {short(comment)}",
        task.get_absolute_url(),
        actor=user,
    )


@safe
def on_task_commented(sender, task, comment, user, **kwargs):
    # Исполнители и ответственный руководитель (решение 02.12.2026).
    notify(
        [*task.assignees.all(), task.responsible_manager],
        K.TASK_COMMENT,
        f"Комментарий к задаче «{task.title}»: {short(comment.text)}",
        task.get_absolute_url(),
        actor=user,
    )


# --- Проекты -----------------------------------------------------------------------


@safe
def on_project_returned(sender, project, user, comment, **kwargs):
    text = getattr(comment, "text", comment)
    notify(
        [project.manager],
        K.PROJECT_RETURNED,
        f"Проект «{project.name}» вернули в работу: {short(text)}",
        project.get_absolute_url(),
        actor=user,
    )


# --- Склад -------------------------------------------------------------------------


@safe
def on_writeoff_needs_confirmation(sender, operation, user, **kwargs):
    task = operation.task
    notify(
        [task.responsible_manager],
        K.WRITEOFF,
        f"Списание ждёт подтверждения: {operation.box.item.name} — {abs(operation.quantity_change)} шт., "
        f"задача «{task.title}»",
        reverse("stock_confirmations"),
        actor=user,
    )


@safe
def on_discrepancy_reported(sender, discrepancy, user, **kwargs):
    box = discrepancy.box
    notify(
        admins(),
        K.DISCREPANCY,
        f"Расхождение в коробке {box.code} ({box.item.name}): в базе {discrepancy.recorded_quantity}, "
        f"на самом деле {discrepancy.actual_quantity}",
        reverse("stock_discrepancies"),
        actor=user,
    )


def stock_recipients():
    """Ответственный за склад из «Настроек»; если его нет или он заблокирован — администраторы."""
    manager = PortalSettings.load().warehouse_manager
    if manager is not None and manager.is_active:
        return [manager]
    return list(admins())


@safe
def on_stock_low(sender, item, total, user, **kwargs):
    notify(
        stock_recipients(),
        K.STOCK_LOW,
        f"Мало на складе: {item.name} — осталось {total}, минимум {item.min_stock}",
        item.get_absolute_url(),
        actor=user,
    )
