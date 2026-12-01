"""Склад в шаблонах:

    {% load stock_tags %}
    {% box_qr box %}                          — QR-код коробки (SVG, рисуется на сервере)
    {% task_stock task %}                     — блок «Взято со склада» на странице задачи
"""
import segno
from django import template
from django.utils.safestring import mark_safe

register = template.Library()

@register.inclusion_tag("stock/_task_stock.html", takes_context=True)
def task_stock(context, task):
    """Блок «Взято со склада» на странице задачи: списания, статус и кнопка «Вернуть на склад»."""
    from django.db.models import Sum
    from django.db.models.functions import Coalesce

    from apps.stock.models import StockOperation
    from apps.stock.services import can_take_for

    user = context["request"].user
    issues = list(
        task.stock_operations.filter(kind=StockOperation.Kind.ISSUE)
        .select_related("box__item", "box__location__parent__parent", "created_by")
        .annotate(back=Coalesce(Sum("followups__quantity_change"), 0))
        .order_by("created_at", "id")
    )
    for op in issues:
        op.left = op.taken - op.back
    return {
        "task": task,
        "issues": issues,
        "can_return": can_take_for(user, task),
        "can_take": not task.is_closed and can_take_for(user, task),
    }


@register.simple_tag
def box_qr(box):
    # Уровень коррекции M: код читается, даже если этикетка немного потёрта.
    # omitsize — размер задаёт CSS, картинка растягивается без потери чёткости.
    qr = segno.make(box.qr_url, error="m")
    svg = qr.svg_inline(scale=1, border=2, omitsize=True, title=f"Коробка {box.code}")
    return mark_safe(svg)  # SVG собран библиотекой из нашей же ссылки, пользовательского текста в нём нет
