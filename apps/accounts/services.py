"""Действия с пользователями, которые нужны в нескольких местах."""
from django.contrib.auth import SESSION_KEY
from django.contrib.sessions.models import Session
from django.db.models import Q
from django.utils import timezone

from apps.core.permissions import ADMIN

from .models import User


def end_user_sessions(user):
    """Завершает все входы пользователя на всех устройствах.

    Сессий немного (15 человек), поэтому просто перебираем действующие.
    """
    for session in Session.objects.filter(expire_date__gt=timezone.now()):
        if str(session.get_decoded().get(SESSION_KEY)) == str(user.pk):
            session.delete()


def active_admins():
    """Действующие администраторы (роль «Администратор» или суперпользователь)."""
    return User.objects.filter(is_active=True).filter(
        Q(is_superuser=True) | Q(groups__name=ADMIN)
    ).distinct()


def is_last_admin(user):
    """Этот человек — единственный действующий администратор."""
    return not active_admins().exclude(pk=user.pk).exists()


def block_user(user):
    user.is_active = False
    user.save(update_fields=["is_active", "updated_at"])
    end_user_sessions(user)


def unblock_user(user):
    user.is_active = True
    user.save(update_fields=["is_active", "updated_at"])
