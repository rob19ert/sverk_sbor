"""Число непрочитанных уведомлений для колокольчика — во всех шаблонах как `unread_notifications`."""
from .services import unread_count


def bell(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {"unread_notifications": 0}
    return {"unread_notifications": unread_count(user)}
