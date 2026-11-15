"""Проверки «хвостов» от общего раздела. Подключаются в apps.py."""
from django.urls import reverse

from .models import PortalSettings
from .offboarding import Tail, register


@register
def warehouse_manager(user):
    if PortalSettings.load().warehouse_manager_id != user.pk:
        return []
    return [Tail("Ответственный за склад", [], reverse("portal_settings"))]
