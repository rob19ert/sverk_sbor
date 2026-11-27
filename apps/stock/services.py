"""Все изменения склада — только через этот модуль.

Каждая операция — одна транзакция:
  1) блокируем позицию каталога и коробку (select_for_update), чтобы два человека
     не изменили один остаток одновременно;
  2) проверяем права и количество;
  3) меняем box.quantity и пишем строку в журнал;
  4) проверяем, не опустился ли общий остаток позиции до минимума (сигнал stock_low).
Порядок блокировок всегда одинаковый (сначала позиция, потом коробка) — так не бывает взаимных ожиданий.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.catalog.models import Item, Section
from apps.core.permissions import is_manager

from .models import Box, StockOperation, StorageLocation, new_box_code
from .queries import item_stock_total
from .signals import stock_low

K = StockOperation.Kind
MAX_QUANTITY = 1_000_000
# Что можно класть на склад: готовые изделия на склад не ставятся (ТЗ, раздел 3).
STOCK_SECTIONS = (Section.COMPONENTS, Section.BOARDS)


class StockError(Exception):
    """Операция невозможна по правилам (текст — для показа пользователю)."""


def _require_manager(user):
    if not is_manager(user):
        raise PermissionDenied


def clean_quantity(value, allow_zero=False):
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise StockError("Введите целое число.") from None
    if number < 0 or (number == 0 and not allow_zero):
        raise StockError("Количество должно быть больше нуля." if not allow_zero else "Количество не может быть меньше нуля.")
    if number > MAX_QUANTITY:
        raise StockError(f"Слишком большое количество (больше {MAX_QUANTITY}).")
    return number


def _clean_reason(reason):
    reason = (reason or "").strip()
    if not reason:
        raise StockError("Укажите причину.")
    return reason


def _lock(box):
    """Блокирует позицию и коробку (в этом порядке) и возвращает свежие данные из базы."""
    Item.objects.select_for_update().get(pk=box.item_id)
    return Box.objects.select_for_update().select_related("item").get(pk=box.pk)


def _record(user, box, kind, change, **extra):
    new_quantity = box.quantity + change
    if new_quantity < 0:
        raise StockError(f"В коробке только {box.quantity} шт.")
    box.quantity = new_quantity
    box.save()
    return StockOperation.objects.create(
        kind=kind, box=box, quantity_change=change, quantity_after=new_quantity, created_by=user, **extra
    )


def _notify_if_low(item, before, user):
    """Сигнал — только при пересечении минимума сверху вниз."""
    if item.min_stock <= 0:
        return
    after = item_stock_total(item)
    if before > item.min_stock >= after:
        stock_low.send(sender=Item, item=item, total=after, user=user)


def _check_item(item):
    if item.is_archived:
        raise StockError("Позиция в архиве каталога — на склад её положить нельзя.")
    if item.section not in STOCK_SECTIONS:
        raise StockError("На склад принимаются только компоненты и платы.")


def _check_location(location):
    if location.is_archived:
        raise StockError("Это место хранения в архиве.")


# --- Операции руководителя ------------------------------------------------------


@transaction.atomic
def receive_new_box(user, item, location, quantity):
    """Приход в новую коробку. Возвращает коробку."""
    _require_manager(user)
    quantity = clean_quantity(quantity)
    item = Item.objects.select_for_update().get(pk=item.pk)
    _check_item(item)
    _check_location(location)
    code = new_box_code()
    while Box.objects.filter(code=code).exists():  # совпадение почти невозможно, но проверяем
        code = new_box_code()
    box = Box.objects.create(code=code, item=item, location=location, created_by=user)
    _record(user, box, K.RECEIPT, quantity)
    return box


@transaction.atomic
def refill_box(user, box, quantity):
    """Приход в пустую коробку — QR-код остаётся прежним."""
    _require_manager(user)
    quantity = clean_quantity(quantity)
    box = _lock(box)
    if box.is_archived:
        raise StockError("Коробка в архиве.")
    if box.quantity != 0:
        raise StockError(f"Пополнить можно только пустую коробку, а в этой {box.quantity} шт.")
    _check_item(box.item)
    return _record(user, box, K.RECEIPT, quantity)


@transaction.atomic
def move_box(user, box, location):
    _require_manager(user)
    box = _lock(box)
    if box.is_archived:
        raise StockError("Коробка в архиве.")
    _check_location(location)
    if location.pk == box.location_id:
        raise StockError("Коробка уже лежит здесь.")
    old = box.location
    box.location = location
    return _record(user, box, K.MOVE, 0, from_location=old, to_location=location)


@transaction.atomic
def adjust_box(user, box, actual, reason):
    """Корректировка: фактическое количество + причина. В журнал идёт разница."""
    _require_manager(user)
    actual = clean_quantity(actual, allow_zero=True)
    reason = _clean_reason(reason)
    box = _lock(box)
    if box.is_archived:
        raise StockError("Коробка в архиве.")
    change = actual - box.quantity
    if change == 0:
        raise StockError("Фактическое количество совпадает с остатком — корректировать нечего.")
    before = item_stock_total(box.item)
    operation = _record(user, box, K.ADJUST, change, reason=reason)
    _notify_if_low(box.item, before, user)
    return operation


@transaction.atomic
def write_off(user, box, quantity, reason):
    """Списание брака или потерь: количество + причина."""
    _require_manager(user)
    quantity = clean_quantity(quantity)
    reason = _clean_reason(reason)
    box = _lock(box)
    if box.is_archived:
        raise StockError("Коробка в архиве.")
    before = item_stock_total(box.item)
    operation = _record(user, box, K.WRITEOFF, -quantity, reason=reason)
    _notify_if_low(box.item, before, user)
    return operation


@transaction.atomic
def set_box_archived(user, box, archived):
    _require_manager(user)
    box = _lock(box)
    if archived and box.quantity:
        raise StockError(f"В архив можно убрать только пустую коробку, а в этой {box.quantity} шт.")
    box.is_archived = archived
    box.save()
    return box


# --- Места хранения ---------------------------------------------------------------


def _save_location(location):
    try:
        location.full_clean()
    except ValidationError as e:
        raise StockError(" ".join(e.messages)) from None
    location.save()
    return location


@transaction.atomic
def create_location(user, name, parent=None):
    _require_manager(user)
    if parent is not None:
        if parent.is_archived:
            raise StockError("Место в архиве — внутрь ничего не добавить.")
        if parent.child_level is None:
            raise StockError("Внутрь ячейки ничего не добавить.")
        level = parent.child_level
    else:
        level = StorageLocation.Level.RACK
    return _save_location(StorageLocation(name=(name or "").strip(), parent=parent, level=level, created_by=user))


@transaction.atomic
def rename_location(user, location, name):
    _require_manager(user)
    location.name = (name or "").strip()
    return _save_location(location)


@transaction.atomic
def set_location_archived(user, location, archived):
    _require_manager(user)
    location = StorageLocation.objects.select_for_update().get(pk=location.pk)
    if archived:
        if location.boxes.filter(is_archived=False).exists():
            raise StockError("Здесь есть коробки. Переместите их или уберите пустые в архив.")
        if location.children.filter(is_archived=False).exists():
            raise StockError("Внутри есть места хранения. Сначала уберите в архив их.")
    elif location.parent_id and location.parent.is_archived:
        raise StockError("Сначала верните из архива место, в которое оно входит.")
    location.is_archived = archived
    location.save()
    return location
