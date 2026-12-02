"""Создание и чтение уведомлений."""
from django.db.models import Q
from django.utils import timezone
from django.utils.text import Truncator

from apps.accounts.models import User
from apps.core.permissions import ADMIN

from .models import Notification

TEXT_LIMIT = 500


def notify(recipients, kind, text, url, actor=None):
    """Создать уведомление каждому получателю.

    Не получают: тот, кто сам вызвал событие (actor), заблокированные,
    и никто не получает одно и то же уведомление дважды.
    """
    seen = set()
    rows = []
    for user in recipients:
        if user is None or not user.is_active or user.pk in seen:
            continue
        if actor is not None and user.pk == actor.pk:
            continue
        seen.add(user.pk)
        rows.append(
            Notification(
                recipient=user,
                kind=kind,
                text=Truncator(text).chars(TEXT_LIMIT),
                url=url,
                created_by=actor,
            )
        )
    Notification.objects.bulk_create(rows)
    return rows


def admins():
    """Активные администраторы (суперпользователь тоже администратор)."""
    return User.objects.filter(is_active=True).filter(Q(is_superuser=True) | Q(groups__name=ADMIN)).distinct()


def unread_for(user):
    return Notification.objects.filter(recipient=user, read_at__isnull=True)


def unread_count(user):
    if not user.is_authenticated:
        return 0
    return unread_for(user).count()


def mark_read(notification):
    if notification.read_at is None:
        notification.read_at = timezone.now()
        notification.save(update_fields=["read_at", "updated_at"])


def mark_all_read(user):
    return unread_for(user).update(read_at=timezone.now(), updated_at=timezone.now())
