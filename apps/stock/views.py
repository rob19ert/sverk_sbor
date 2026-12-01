"""Страницы склада.

Смотреть склад могут все вошедшие. Приход, перемещение, корректировка, списание брака,
места хранения и подтверждение списаний — только руководитель и администратор;
расхождения разбирает администратор. Списание под задачу и возврат — исполнитель задачи
или руководитель. Права проверяются и здесь, и повторно в services.py.
"""
from datetime import datetime, time

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.db.models.functions import Coalesce
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.catalog.models import Item
from apps.core.permissions import admin_required, is_admin, is_manager, manager_required

from . import services
from .forms import (
    AdjustForm, DiscrepancyForm, IssueForm, JournalFilterForm, MoveForm, ReceiveForm, RefillForm, ReturnForm,
    WriteOffForm,
)
from .models import CODE_ALPHABET, CODE_LENGTH, Box, Discrepancy, StockOperation, StorageLocation
from .queries import stock_subquery
from .services import STOCK_SECTIONS, StockError

PAGE_SIZE = 50
PICK_LIMIT = 20


def _page(request, qs):
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)
    return page, params.urlencode()


# --- Страница «Склад»: коробки, журнал, места ---------------------------------------


def box_search(qs, query):
    """Каждое слово запроса должно найтись в названии позиции, коде коробки или имени места."""
    for term in query.replace("/", " ").split():
        qs = qs.filter(
            Q(item__name__icontains=term)
            | Q(code__icontains=term)
            | Q(location__name__icontains=term)
            | Q(location__parent__name__icontains=term)
            | Q(location__parent__parent__name__icontains=term)
        )
    return qs


def warehouse(request):
    query = request.GET.get("q", "").strip()[:100]
    only_empty = request.GET.get("empty") == "on"
    archived = request.GET.get("archived") == "on"
    # item_total — остаток позиции по всем коробкам: по нему видно «Мало» (не больше минимума).
    qs = Box.objects.with_location().filter(is_archived=archived).annotate(item_total=stock_subquery("item_id"))
    if only_empty:
        qs = qs.filter(quantity=0)
    if query:
        qs = box_search(qs, query)
    page, filter_query = _page(request, qs.order_by("item__name", "code"))
    return render(
        request,
        "stock/warehouse.html",
        {
            "tab": "boxes",
            "page": page,
            "boxes": page.object_list,
            "filter_query": filter_query,
            "query": query,
            "only_empty": only_empty,
            "archived": archived,
            "can_edit": is_manager(request.user),
        },
    )


def journal(request):
    form = JournalFilterForm(request.GET or None)
    f = form.cleaned_data if form.is_valid() else {}
    qs = StockOperation.objects.select_related(
        "box__item", "created_by", "task", "confirmed_by", "source_operation",
        "from_location__parent__parent", "to_location__parent__parent",
    )
    if f.get("kind"):
        qs = qs.filter(kind=f["kind"])
    if f.get("item"):
        qs = qs.filter(box__item__name__icontains=f["item"])
    if f.get("user"):
        qs = qs.filter(created_by_id=f["user"])
    tz = timezone.get_current_timezone()
    if f.get("date_from"):
        qs = qs.filter(created_at__gte=datetime.combine(f["date_from"], time.min, tzinfo=tz))
    if f.get("date_to"):
        qs = qs.filter(created_at__lte=datetime.combine(f["date_to"], time.max, tzinfo=tz))
    page, filter_query = _page(request, qs)
    return render(
        request,
        "stock/journal.html",
        {
            "tab": "journal",
            "form": form,
            "page": page,
            "operations": page.object_list,
            "filter_query": filter_query,
            "can_edit": is_manager(request.user),
        },
    )


def locations(request):
    show_archived = request.GET.get("archived") == "on"
    all_locations = list(StorageLocation.objects.all())
    box_counts = {}
    for loc_id in Box.objects.filter(is_archived=False).values_list("location_id", flat=True):
        box_counts[loc_id] = box_counts.get(loc_id, 0) + 1
    children = {}
    for loc in all_locations:
        loc.box_count = box_counts.get(loc.pk, 0)
        children.setdefault(loc.parent_id, []).append(loc)

    def tree(parent_id):
        nodes = sorted(children.get(parent_id, []), key=lambda x: x.name.lower())
        return [
            {"loc": loc, "children": tree(loc.pk)} for loc in nodes if show_archived or not loc.is_archived
        ]

    return render(
        request,
        "stock/locations.html",
        {"tab": "locations", "tree": tree(None), "show_archived": show_archived, "can_edit": is_manager(request.user)},
    )


# --- Места хранения: изменения --------------------------------------------------


@manager_required
@require_POST
def location_add(request):
    parent = None
    if request.POST.get("parent"):
        parent = get_object_or_404(StorageLocation, pk=request.POST["parent"])
    try:
        loc = services.create_location(request.user, request.POST.get("name"), parent)
    except StockError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"Добавлено: {loc.full_name}.")
    return redirect("stock_locations")


@manager_required
@require_POST
def location_rename(request, pk):
    loc = get_object_or_404(StorageLocation, pk=pk)
    try:
        services.rename_location(request.user, loc, request.POST.get("name"))
    except StockError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"Переименовано: {loc.full_name}.")
    return redirect("stock_locations")


@manager_required
@require_POST
def location_archive(request, pk, archived):
    loc = get_object_or_404(StorageLocation, pk=pk)
    try:
        services.set_location_archived(request.user, loc, archived)
    except StockError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"«{loc.full_name}» {'убрано в архив' if archived else 'возвращено из архива'}.")
    return redirect("stock_locations")


# --- Коробка ------------------------------------------------------------------------


def get_box(code):
    code = (code or "").strip().upper()
    if len(code) != CODE_LENGTH:
        raise Http404("Коробка не найдена")
    return get_object_or_404(Box.objects.with_location().select_related("item__replacement"), code=code)


def box_detail(request, code):
    box = get_box(code)
    if code != box.code:
        return redirect(box)  # код набрали маленькими буквами — показываем правильный адрес
    operations = box.operations.select_related(
        "created_by", "task", "confirmed_by", "source_operation", "from_location__parent__parent", "to_location__parent__parent"
    )[:100]
    return render(
        request,
        "stock/box_detail.html",
        {
            "box": box,
            "operations": operations,
            "can_edit": is_manager(request.user),
            "is_new": request.GET.get("new") == "1",
            "can_issue": not box.is_archived and box.quantity > 0 and services.issue_tasks(request.user).exists(),
            "open_discrepancies": (
                box.discrepancies.filter(status=Discrepancy.Status.OPEN).count() if is_admin(request.user) else 0
            ),
        },
    )


def _operation_page(request, box, form, title, action, success):
    """Общая страница операции с коробкой: форма → сервис → назад к коробке."""
    if request.method == "POST" and form.is_valid():
        try:
            action(form.cleaned_data)
        except StockError as e:
            form.add_error(None, str(e))
        else:
            messages.success(request, success)
            return redirect(box)
    return render(request, "stock/box_operation.html", {"box": box, "form": form, "title": title})


@manager_required
def box_refill(request, code):
    box = get_box(code)
    form = RefillForm(request.POST or None)
    return _operation_page(
        request, box, form, "Пополнить пустую коробку",
        lambda d: services.refill_box(request.user, box, d["quantity"]), "Коробка пополнена.",
    )


@manager_required
def box_move(request, code):
    box = get_box(code)
    form = MoveForm(request.POST or None, box=box)
    return _operation_page(
        request, box, form, "Переместить коробку",
        lambda d: services.move_box(request.user, box, d["location"]), "Коробка перемещена.",
    )


@manager_required
def box_adjust(request, code):
    box = get_box(code)
    form = AdjustForm(request.POST or None)
    return _operation_page(
        request, box, form, "Корректировка остатка",
        lambda d: services.adjust_box(request.user, box, d["actual"], d["reason"]), "Остаток исправлен.",
    )


@manager_required
def box_writeoff(request, code):
    box = get_box(code)
    form = WriteOffForm(request.POST or None)
    return _operation_page(
        request, box, form, "Списание брака или потерь",
        lambda d: services.write_off(request.user, box, d["quantity"], d["reason"]), "Списано.",
    )


@manager_required
@require_POST
def box_archive(request, code, archived):
    box = get_box(code)
    try:
        services.set_box_archived(request.user, box, archived)
    except StockError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Коробка убрана в архив." if archived else "Коробка возвращена из архива.")
    return redirect(box)


# --- Приход в новую коробку -------------------------------------------------------


@manager_required
def receive(request):
    initial = {}
    if request.GET.get("item", "").isdigit():
        initial["item"] = request.GET["item"]
    if request.GET.get("location", "").isdigit():
        initial["location"] = request.GET["location"]
    form = ReceiveForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            box = services.receive_new_box(request.user, d["item"], d["location"], d["quantity"])
        except StockError as e:
            form.add_error(None, str(e))
        else:
            messages.success(request, f"Приход оформлен: коробка {box.code}, {d['quantity']} шт.")
            return redirect(box.get_absolute_url() + "?new=1")
    return render(request, "stock/receive.html", {"form": form})


@manager_required
def item_pick(request):
    """HTMX: позиции для прихода (компоненты и платы, не архивные; снятые — можно)."""
    query = request.GET.get("pick_q", "").strip()
    items = []
    if query:
        items = list(
            Item.objects.filter(section__in=STOCK_SECTIONS, is_archived=False, name__icontains=query)
            .order_by("name")[:PICK_LIMIT]
        )
    return render(request, "catalog/_pick_list.html", {"items": items, "query": query})


# --- Этикетки ---------------------------------------------------------------------


def labels(request):
    """Страница печати этикеток: ?box=КОД&box=КОД… — каждая этикетка на своей странице."""
    codes = [c.strip().upper() for c in request.GET.getlist("box") if c.strip()][:200]
    boxes = {b.code: b for b in Box.objects.with_location().filter(code__in=codes)}
    ordered = [boxes[c] for c in dict.fromkeys(codes) if c in boxes]
    if not ordered:
        raise Http404("Не выбрано ни одной коробки")
    return render(request, "stock/labels.html", {"boxes": ordered})


# --- Шаг 8: сканер, списание под задачу, возврат, подтверждение, расхождения ---------


def scan(request):
    """Сканер QR-кодов + ручной поиск коробки, если камера не работает."""
    query = request.GET.get("q", "").strip()[:100]
    boxes = []
    if query:
        code = query.upper()
        if len(code) == CODE_LENGTH:
            box = Box.objects.filter(code=code).first()
            if box:
                return redirect(box)
        qs = box_search(Box.objects.with_location().filter(is_archived=False), query)
        boxes = list(qs.order_by("item__name", "code")[:30])
    return render(
        request, "stock/scan.html",
        {
            "query": query, "boxes": boxes, "code_length": CODE_LENGTH, "code_alphabet": CODE_ALPHABET,
            "portal_url": settings.PORTAL_URL,
        },
    )


def _token(form):
    return form.cleaned_data["token"]


def box_issue(request, code):
    box = get_box(code)
    tasks = services.issue_tasks(request.user)
    form = IssueForm(request.POST or None, tasks=tasks, box=box)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            op = services.issue_to_task(request.user, box, d["task"], d["quantity"], _token(form))
        except StockError as e:
            form.add_error(None, str(e))
        else:
            return redirect("stock_op_done", pk=op.pk)
    return render(request, "stock/box_issue.html", {"box": box, "form": form, "has_tasks": tasks.exists()})


def _issue_or_404(pk):
    return get_object_or_404(
        StockOperation.objects.select_related(
            "box__item", "box__location__parent__parent", "task__project__manager", "task__manager", "created_by"
        ),
        pk=pk, kind=StockOperation.Kind.ISSUE,
    )


def op_return(request, pk):
    issue = _issue_or_404(pk)
    if not services.can_take_for(request.user, issue.task):
        raise PermissionDenied
    left = services.returnable(issue)
    form = ReturnForm(request.POST or None, left=left)
    if request.method == "POST" and form.is_valid():
        try:
            op = services.return_to_box(request.user, issue, form.cleaned_data["quantity"], _token(form))
        except StockError as e:
            form.add_error(None, str(e))
        else:
            return redirect("stock_op_done", pk=op.pk)
    return render(request, "stock/op_return.html", {"issue": issue, "box": issue.box, "form": form, "left": left})


def op_done(request, pk):
    """Крупное подтверждение после списания или возврата. Повторная отправка формы ведёт сюда же."""
    op = get_object_or_404(StockOperation.objects.select_related("box__item", "task"), pk=pk)
    if op.created_by_id != request.user.pk and not is_manager(request.user):
        raise PermissionDenied
    return render(request, "stock/op_done.html", {"op": op, "box": op.box})


@manager_required
def confirmations(request):
    ops = (
        services.pending_for(request.user)
        .select_related("box__item", "box__location__parent__parent", "task__project", "created_by")
        .annotate(back=Coalesce(Sum("followups__quantity_change"), 0))
        .order_by("created_at", "id")
    )
    return render(request, "stock/confirmations.html", {"tab": "confirm", "operations": ops, "can_edit": True})


@manager_required
@require_POST
def confirmations_action(request):
    """Одна форма на всю страницу: «Подтвердить»/«Отклонить» у строки или «Подтвердить всё выбранное»."""
    base = StockOperation.objects.select_related("task__project__manager", "task__manager").filter(
        kind=StockOperation.Kind.ISSUE
    )
    try:
        if request.POST.get("confirm"):
            services.confirm_issue(request.user, get_object_or_404(base, pk=request.POST["confirm"]))
            messages.success(request, "Списание подтверждено.")
        elif request.POST.get("reject"):
            services.reject_issue(request.user, get_object_or_404(base, pk=request.POST["reject"]))
            messages.success(request, "Списание отклонено, количество вернулось в коробку.")
        else:
            ids = [i for i in request.POST.getlist("op") if i.isdigit()]
            if not ids:
                messages.warning(request, "Ничего не выбрано.")
            else:
                done = services.confirm_many(request.user, base.filter(pk__in=ids))
                messages.success(request, f"Подтверждено списаний: {done}.")
    except StockError as e:
        messages.error(request, str(e))
    return redirect("stock_confirmations")


def box_discrepancy(request, code):
    box = get_box(code)
    form = DiscrepancyForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.report_discrepancy(request.user, box, d["actual"], d["comment"], _token(form))
        except StockError as e:
            form.add_error(None, str(e))
        else:
            messages.success(
                request, "Спасибо! Администратор получит сообщение и поправит остаток. Пока остаток в портале прежний."
            )
            return redirect(box)
    return render(request, "stock/box_discrepancy.html", {"box": box, "form": form})


@admin_required
def discrepancies(request):
    show_all = request.GET.get("all") == "on"
    qs = Discrepancy.objects.select_related("box__item", "box__location__parent__parent", "created_by", "resolved_by")
    if not show_all:
        qs = qs.filter(status=Discrepancy.Status.OPEN)
    page, filter_query = _page(request, qs)
    return render(
        request, "stock/discrepancies.html",
        {
            "tab": "discrepancies", "page": page, "items": page.object_list, "filter_query": filter_query,
            "show_all": show_all, "can_edit": True,
        },
    )


@admin_required
def discrepancy_fix(request, pk):
    """«Исправить остаток»: форма корректировки с подставленным числом из сообщения."""
    discrepancy = get_object_or_404(
        Discrepancy.objects.select_related("box__item", "box__location__parent__parent", "created_by"), pk=pk
    )
    if not discrepancy.is_open:
        messages.info(request, "Это расхождение уже закрыто.")
        return redirect("stock_discrepancies")
    box = discrepancy.box
    who = discrepancy.created_by.display_name if discrepancy.created_by else "—"
    reason = f"Расхождение, сообщил(а): {who}" + (f". {discrepancy.comment}" if discrepancy.comment else "")
    form = AdjustForm(request.POST or None, initial={"actual": discrepancy.actual_quantity, "reason": reason[:500]})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            services.fix_discrepancy(request.user, discrepancy, d["actual"], d["reason"])
        except StockError as e:
            form.add_error(None, str(e))
        else:
            messages.success(request, f"Остаток коробки {box.code} исправлен, расхождение закрыто.")
            return redirect("stock_discrepancies")
    return render(
        request, "stock/box_operation.html",
        {
            "box": box, "form": form, "title": "Исправить остаток по расхождению",
            "cancel_url": reverse("stock_discrepancies"),
        },
    )


@admin_required
@require_POST
def discrepancy_close(request, pk):
    try:
        services.close_discrepancy(request.user, get_object_or_404(Discrepancy, pk=pk))
    except StockError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Расхождение закрыто без изменений.")
    return redirect("stock_discrepancies")
