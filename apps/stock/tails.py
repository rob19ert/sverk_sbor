"""Проверки «хвостов» от склада. Подключаются в apps.py."""
from django.urls import reverse
from django.utils.formats import date_format
from django.utils.timezone import localtime

from apps.core.offboarding import Tail, register

from .models import StockOperation
from .services import responsible_q


@register
def unconfirmed_writeoffs(user):
    """Списания сборщиков, которые этот человек должен подтвердить как ответственный руководитель.

    Администратор может подтвердить их сам на странице «На подтверждение» — или сначала
    передать проект/задачу другому руководителю: тогда списания уйдут к новому ответственному.
    """
    ops = (
        StockOperation.objects.filter(kind=StockOperation.Kind.ISSUE, confirmation=StockOperation.Confirmation.PENDING)
        .filter(responsible_q(user))
        .select_related("box__item", "task", "created_by")
        .order_by("created_at")
    )
    if not ops:
        return []
    items = [
        f"{op.taken} шт. {op.box.item.name} — задача «{op.task.title}», "
        f"{op.created_by.display_name if op.created_by else '—'}, {date_format(localtime(op.created_at), 'SHORT_DATE_FORMAT')}"
        for op in ops
    ]
    return [Tail("Неподтверждённые списания со склада", items, reverse("stock_confirmations"))]
