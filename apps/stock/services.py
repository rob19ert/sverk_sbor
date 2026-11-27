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
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.catalog.models import Item, Section
from apps.core.permissions import is_admin, is_manager
from apps.tasks.models import Task

from .models import Box, Discrepancy, StockOperation, StorageLocation, new_box_code
from .queries import item_stock_total
from .signals import discrepancy_reported, stock_low, writeoff_needs_confirmation

K = StockOperation.Kind
C = StockOperation.Confirmation
D = Discrepancy.Status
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


# --- Списание под задачу, возврат, подтверждение (шаг 8) ---------------------------
#
# Защита от двойной отправки: форма несёт одноразовый номер (client_token).
# Номер проверяется ПОСЛЕ блокировки коробки — второй одновременный запрос ждёт
# первый и потом видит уже записанную операцию. Тогда возвращается она, а новой нет.
# Последний рубеж — уникальность client_token в базе.


def _duplicate(token):
    if not token:
        return None
    return StockOperation.objects.filter(client_token=token).first()


def issue_tasks(user):
    """Задачи, под которые можно списывать: руководителю — все открытые, остальным — свои открытые."""
    qs = Task.objects.open().select_related("project")
    if not is_manager(user):
        qs = qs.filter(assignees=user)
    return qs.distinct().order_by("deadline", "title")


def can_take_for(user, task):
    """Списывать и возвращать по задаче: руководитель/администратор или исполнитель задачи."""
    return is_manager(user) or task.assignees.filter(pk=user.pk).exists()


def responsible_q(user, prefix="task__"):
    """Условие «пользователь — ответственный руководитель задачи» для фильтра запросов."""
    return Q(**{f"{prefix}project__manager": user}) | Q(
        **{f"{prefix}project__isnull": True, f"{prefix}manager": user}
    )


def can_confirm(user, operation):
    """Подтвердить или отклонить может администратор или ответственный руководитель задачи."""
    if is_admin(user):
        return True
    return is_manager(user) and operation.task.responsible_manager == user


def pending_for(user):
    """Списания, которые ждут подтверждения именно от этого человека."""
    qs = StockOperation.objects.filter(kind=K.ISSUE, confirmation=C.PENDING)
    if is_admin(user):
        return qs
    if is_manager(user):
        return qs.filter(responsible_q(user))
    return qs.none()


def returnable(issue):
    """Сколько ещё можно вернуть по списанию: взято − возвращено − вернулось при отклонении."""
    back = issue.followups.aggregate(total=Coalesce(Sum("quantity_change"), 0))["total"]
    return issue.taken - back


@transaction.atomic
def issue_to_task(user, box, task, quantity, token=None):
    """Списание под задачу. Остаток уменьшается сразу.

    Сборщик — только под свои открытые задачи, списание ждёт подтверждения.
    У руководителя и администратора оно подтверждается сразу.
    """
    quantity = clean_quantity(quantity)
    box = _lock(box)
    duplicate = _duplicate(token)
    if duplicate:
        return duplicate
    task = Task.objects.select_related("project__manager", "manager").get(pk=task.pk)
    if not can_take_for(user, task):
        raise PermissionDenied
    if task.is_closed:
        raise StockError(f"Задача «{task.get_status_display()}» — под неё списывать нельзя.")
    if box.is_archived:
        raise StockError("Коробка в архиве.")
    self_confirmed = is_manager(user)
    before = item_stock_total(box.item)
    operation = _record(
        user, box, K.ISSUE, -quantity, task=task, client_token=token,
        confirmation=C.CONFIRMED if self_confirmed else C.PENDING,
        confirmed_by=user if self_confirmed else None,
        confirmed_at=timezone.now() if self_confirmed else None,
    )
    _notify_if_low(box.item, before, user)
    if not self_confirmed:
        writeoff_needs_confirmation.send(sender=StockOperation, operation=operation, user=user)
    return operation


def _lock_issue(issue):
    """Блокирует коробку списания (через _lock) и само списание; возвращает свежие (коробка, списание)."""
    box = _lock(issue.box)
    issue = StockOperation.objects.select_for_update(of=("self",)).select_related(
        "task__project__manager", "task__manager"
    ).get(pk=issue.pk)
    if issue.kind != K.ISSUE:
        raise StockError("Это не списание под задачу.")
    return box, issue


@transaction.atomic
def return_to_box(user, issue, quantity, token=None):
    """Возврат неиспользованного в ту же коробку. Без подтверждения, виден в журнале.

    Можно и после закрытия задачи: компоненты часто остаются после «Готово».
    """
    quantity = clean_quantity(quantity)
    box, issue = _lock_issue(issue)
    duplicate = _duplicate(token)
    if duplicate:
        return duplicate
    if not can_take_for(user, issue.task):
        raise PermissionDenied
    if issue.confirmation == C.REJECTED:
        raise StockError("Списание отклонено — количество уже вернулось в коробку.")
    if box.is_archived:
        raise StockError("Коробка в архиве. Попросите руководителя вернуть её из архива.")
    left = returnable(issue)
    if quantity > left:
        raise StockError(f"Вернуть можно не больше {left} шт.: столько взято по этой строке и ещё не возвращено.")
    return _record(user, box, K.RETURN, quantity, task=issue.task, source_operation=issue, client_token=token)


def _mark(issue, user, status):
    issue.confirmation = status
    issue.confirmed_by = user
    issue.confirmed_at = timezone.now()
    issue.save(update_fields=["confirmation", "confirmed_by", "confirmed_at", "updated_at"])
    return issue


def _check_pending(user, issue):
    if not can_confirm(user, issue):
        raise PermissionDenied
    if issue.confirmation != C.PENDING:
        raise StockError(f"Списание уже обработано: {issue.get_confirmation_display().lower()}.")


@transaction.atomic
def confirm_issue(user, issue):
    _box, issue = _lock_issue(issue)
    _check_pending(user, issue)
    return _mark(issue, user, C.CONFIRMED)


@transaction.atomic
def reject_issue(user, issue):
    """Отклонение: невозвращённая часть списания возвращается в коробку отдельной строкой журнала.

    Причина не нужна. Если сборщик уже вернул часть — возвращается только остальное.
    """
    box, issue = _lock_issue(issue)
    _check_pending(user, issue)
    left = returnable(issue)
    if left > 0:
        _record(user, box, K.REJECT, left, task=issue.task, source_operation=issue)
    return _mark(issue, user, C.REJECTED)


def confirm_many(user, issues):
    """«Подтвердить всё выбранное». Каждое — своей транзакцией; уже обработанные пропускаются.

    Возвращает число подтверждённых. Если хоть одно чужое — PermissionDenied до любых изменений.
    """
    issues = list(issues)
    if any(not can_confirm(user, issue) for issue in issues):
        raise PermissionDenied
    done = 0
    for issue in issues:
        try:
            confirm_issue(user, issue)
        except StockError:
            continue
        done += 1
    return done


# --- Расхождения ---------------------------------------------------------------------


@transaction.atomic
def report_discrepancy(user, box, actual, comment="", token=None):
    """«Сообщить о расхождении»: доступно всем. Остаток НЕ меняется."""
    actual = clean_quantity(actual, allow_zero=True)
    box = Box.objects.select_for_update().get(pk=box.pk)
    if token:
        duplicate = Discrepancy.objects.filter(client_token=token).first()
        if duplicate:
            return duplicate
    if box.is_archived:
        raise StockError("Коробка в архиве.")
    if actual == box.quantity:
        raise StockError(f"По базе в коробке тоже {box.quantity} шт. — расхождения нет.")
    discrepancy = Discrepancy.objects.create(
        box=box, recorded_quantity=box.quantity, actual_quantity=actual,
        comment=(comment or "").strip(), created_by=user, client_token=token,
    )
    discrepancy_reported.send(sender=Discrepancy, discrepancy=discrepancy, user=user)
    return discrepancy


def _lock_open_discrepancy(user, discrepancy):
    if not is_admin(user):
        raise PermissionDenied
    discrepancy = Discrepancy.objects.select_for_update().select_related("box").get(pk=discrepancy.pk)
    if not discrepancy.is_open:
        raise StockError("Это расхождение уже закрыто.")
    return discrepancy


def _resolve(discrepancy, user, status, operation=None):
    discrepancy.status = status
    discrepancy.resolved_by = user
    discrepancy.resolved_at = timezone.now()
    discrepancy.adjust_operation = operation
    discrepancy.save()
    return discrepancy


@transaction.atomic
def fix_discrepancy(user, discrepancy, actual, reason):
    """«Исправить остаток»: обычная корректировка, и расхождение закрывается как исправленное."""
    discrepancy = _lock_open_discrepancy(user, discrepancy)
    operation = adjust_box(user, discrepancy.box, actual, reason)
    return _resolve(discrepancy, user, D.FIXED, operation)


@transaction.atomic
def close_discrepancy(user, discrepancy):
    """«Закрыть без изменений»."""
    discrepancy = _lock_open_discrepancy(user, discrepancy)
    return _resolve(discrepancy, user, D.CLOSED)
