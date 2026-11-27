"""Счётчик у пункта меню «Склад»: сколько дел ждёт этого человека.

Руководителю — списания на подтверждение, администратору — плюс открытые расхождения.
Сборщику и гостю — ничего (и никаких запросов к базе).
"""
from apps.core.permissions import is_admin, is_manager


def counters(user):
    from .models import Discrepancy
    from .services import pending_for

    if not is_manager(user):
        return {"can_confirm": False, "is_admin": False, "pending": 0, "discrepancies": 0}
    admin = is_admin(user)
    return {
        "can_confirm": True,
        "is_admin": admin,
        "pending": pending_for(user).count(),
        "discrepancies": Discrepancy.objects.filter(status=Discrepancy.Status.OPEN).count() if admin else 0,
    }


def stock_badge(request):
    user = getattr(request, "user", None)
    if user is None or not is_manager(user):
        return {"stock_badge": 0}
    cached = getattr(request, "_stock_counters", None)
    if cached is None:
        cached = request._stock_counters = counters(user)
    return {"stock_badge": cached["pending"] + cached["discrepancies"], "stock_counters": cached}
