"""Остатки на складе одним запросом — без отдельного запроса на каждую позицию.

    items = with_stock(Item.objects.all())          # у каждой позиции .stock_sum
    lines = BomLine.objects.annotate(item_stock=stock_subquery("item_id"))
"""
from django.db.models import IntegerField, OuterRef, Subquery, Sum
from django.db.models.functions import Coalesce

from .models import Box


def stock_subquery(item_ref="pk"):
    """Сумма остатков по неархивным коробкам позиции (0, если коробок нет)."""
    total = (
        Box.objects.filter(item=OuterRef(item_ref), is_archived=False)
        .order_by()
        .values("item")
        .annotate(total=Sum("quantity"))
        .values("total")
    )
    return Coalesce(Subquery(total, output_field=IntegerField()), 0)


def with_stock(items_qs):
    """Добавляет к позициям поле stock_sum — его использует Item.stock_total()."""
    return items_qs.annotate(stock_sum=stock_subquery("pk"))


def item_stock_total(item):
    return Box.objects.filter(item=item, is_archived=False).aggregate(total=Coalesce(Sum("quantity"), 0))["total"]


def item_boxes(item):
    """Непустые коробки позиции с местами хранения — один запрос."""
    return list(Box.objects.with_location().filter(item=item, is_archived=False, quantity__gt=0).order_by("code"))
