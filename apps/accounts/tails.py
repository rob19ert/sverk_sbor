"""Проверки «хвостов» от раздела «Пользователи». Подключаются в apps.py."""
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.timezone import localtime

from apps.core.offboarding import Tail, register

from .models import Invitation


@register
def unused_invitations(user):
    invitations = Invitation.unused_by(user)
    if not invitations:
        return []
    items = [
        f"{inv.full_name} — действует до {date_format(localtime(inv.expires_at), 'SHORT_DATE_FORMAT')}"
        for inv in invitations
    ]
    return [Tail("Неиспользованные приглашения", items, reverse("staff_list") + "#invitations")]
