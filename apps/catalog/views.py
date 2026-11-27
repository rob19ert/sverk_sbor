"""Страницы каталога.

Смотреть каталог могут все вошедшие. Всё, что меняет данные, —
только администратор и руководитель (@manager_required, иначе 403).
"""
from collections import defaultdict
from urllib.parse import urlencode

from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.core.permissions import is_manager, manager_required

from .forms import CategoryForm, ItemForm, ItemMoveForm
from .models import Category, Item, Section, category_paths

SEARCH_LIMIT = 200
PICK_LIMIT = 20


def _section_or_404(value):
    if value not in Section.values:
        raise Http404("Нет такого раздела")
    return value


def _location_url(section, category):
    if category:
        return category.get_absolute_url()
    return reverse("catalog_section", args=[section])


# --- Просмотр ------------------------------------------------------------------


def catalog_index(request):
    return _catalog_page(request, Section.COMPONENTS, None)


def catalog_section(request, section):
    return _catalog_page(request, _section_or_404(section), None)


def catalog_category(request, pk):
    category = get_object_or_404(Category, pk=pk)
    return _catalog_page(request, category.section, category)


def _build_tree(children, parent_id, open_ids, current):
    nodes = []
    for cat in children.get(parent_id, []):
        nodes.append(
            {
                "cat": cat,
                "has_children": bool(children.get(cat.pk)),
                "is_open": cat.pk in open_ids,
                "is_current": current is not None and cat.pk == current.pk,
                "children": _build_tree(children, cat.pk, open_ids, current) if cat.pk in open_ids else [],
            }
        )
    return nodes


def _catalog_page(request, section, category):
    show_discontinued = request.GET.get("discontinued") == "1"
    show_archived = request.GET.get("archived") == "1"
    query = request.GET.get("q", "").strip()

    filters = {}
    if show_discontinued:
        filters["discontinued"] = "1"
    if show_archived:
        filters["archived"] = "1"

    categories = Category.objects.filter(section=section).order_by("name")
    if not show_archived:
        categories = categories.filter(is_archived=False)
    children = defaultdict(list)
    for cat in categories:
        children[cat.parent_id].append(cat)

    breadcrumbs = category.ancestors() if category else []
    open_ids = {c.pk for c in breadcrumbs}

    items = Item.objects.filter(section=section).select_related("category", "replacement")
    if not show_discontinued:
        items = items.filter(is_discontinued=False)
    if not show_archived:
        items = items.filter(is_archived=False)
    if query:
        # Поиск — по всему разделу, независимо от выбранной категории.
        items = items.filter(name__icontains=query)[:SEARCH_LIMIT]
    else:
        items = items.filter(category=category)
    items = list(items)
    paths = category_paths(section) if query else {}
    for item in items:
        item.category_path = paths.get(item.category_id, "")

    context = {
        "sections": Section.choices,
        "section": section,
        "section_label": Section(section).label,
        "category": category,
        "breadcrumbs": breadcrumbs,
        "tree": _build_tree(children, None, open_ids, category),
        "subcategories": [] if query else children.get(category.pk if category else None, []),
        "items": items,
        "query": query,
        "show_discontinued": show_discontinued,
        "show_archived": show_archived,
        "filters_qs": urlencode(filters),
        "can_edit": is_manager(request.user),
        "search_limit": SEARCH_LIMIT,
    }
    if request.htmx and request.htmx.target == "catalog-items":
        return render(request, "catalog/_items.html", context)
    return render(request, "catalog/index.html", context)


def item_detail(request, pk):
    item = get_object_or_404(Item.objects.select_related("category", "replacement", "created_by"), pk=pk)
    history = []
    records = list(item.history.select_related("history_user")[:30])
    for i, record in enumerate(records):
        changed = []
        older = records[i + 1] if i + 1 < len(records) else None
        if older is not None and record.history_type == "~":
            delta = record.diff_against(older, excluded_fields=["updated_at", "photo_thumb"])
            changed = [Item._meta.get_field(c.field).verbose_name for c in delta.changes]
        history.append({"record": record, "changed": changed})
    return render(
        request,
        "catalog/item_detail.html",
        {
            "item": item,
            "section_label": Section(item.section).label,
            "breadcrumbs": item.category.ancestors() if item.category else [],
            "stock_total": item.stock_total(),
            "stock_locations": item.stock_locations(),
            "replaces": item.replaces.filter(is_archived=False),
            "history": history,
            "can_edit": is_manager(request.user),
            "can_receive": is_manager(request.user) and not item.is_archived
            and item.section in (Section.COMPONENTS, Section.BOARDS),
        },
    )


# --- Категории -----------------------------------------------------------------


@manager_required
def category_create(request):
    section = _section_or_404(request.GET.get("section", ""))
    category = Category(section=section, created_by=request.user)
    initial = {}
    parent_id = request.GET.get("parent")
    if parent_id and parent_id.isdigit():
        initial["parent"] = parent_id
    form = CategoryForm(request.POST or None, instance=category, initial=initial)
    if request.method == "POST" and form.is_valid():
        category = form.save()
        messages.success(request, f"Категория «{category.name}» создана.")
        return redirect(category)
    return render(
        request,
        "catalog/category_form.html",
        {"form": form, "title": "Новая категория", "section_label": Section(section).label,
         "back_url": request.GET.get("next") or _location_url(section, None)},
    )


@manager_required
def category_edit(request, pk):
    category = get_object_or_404(Category, pk=pk)
    form = CategoryForm(request.POST or None, instance=category)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Категория сохранена.")
        return redirect(category)
    return render(
        request,
        "catalog/category_form.html",
        {"form": form, "title": f"Категория «{category.name}»", "category": category,
         "section_label": Section(category.section).label, "back_url": category.get_absolute_url()},
    )


@manager_required
@require_POST
def category_archive(request, pk):
    with transaction.atomic():
        category = get_object_or_404(Category.objects.select_for_update(), pk=pk)
        blocker = category.archive_blocker()
        if blocker:
            messages.error(request, blocker)
            return redirect(category)
        category.is_archived = True
        category.save()
    messages.success(request, f"Категория «{category.name}» убрана в архив.")
    return redirect(_location_url(category.section, category.parent))


@manager_required
@require_POST
def category_restore(request, pk):
    category = get_object_or_404(Category, pk=pk)
    blocker = category.restore_blocker()
    if blocker:
        messages.error(request, blocker)
    else:
        category.is_archived = False
        category.save()
        messages.success(request, f"Категория «{category.name}» возвращена из архива.")
    return redirect(category)


# --- Позиции -------------------------------------------------------------------


@manager_required
def item_create(request):
    section = _section_or_404(request.GET.get("section", ""))
    item = Item(section=section, created_by=request.user)
    initial = {}
    category_id = request.GET.get("category")
    if category_id and category_id.isdigit():
        initial["category"] = category_id
    form = ItemForm(request.POST or None, request.FILES or None, instance=item, initial=initial)
    if request.method == "POST" and form.is_valid():
        item = form.save()
        messages.success(request, f"Позиция «{item.name}» добавлена.")
        return redirect(item)
    return render(
        request,
        "catalog/item_form.html",
        {"form": form, "title": "Новая позиция", "item": item, "section_label": Section(section).label,
         "back_url": _location_url(section, None)},
    )


@manager_required
def item_edit(request, pk):
    item = get_object_or_404(Item, pk=pk)
    form = ItemForm(request.POST or None, request.FILES or None, instance=item, with_category=False)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Позиция сохранена.")
        return redirect(item)
    return render(
        request,
        "catalog/item_form.html",
        {"form": form, "title": f"Изменить: {item.name}", "item": item,
         "section_label": Section(item.section).label, "back_url": item.get_absolute_url()},
    )


@manager_required
def item_move(request, pk):
    item = get_object_or_404(Item, pk=pk)
    form = ItemMoveForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Позиция перемещена.")
        return redirect(item)
    return render(request, "catalog/item_move.html", {"form": form, "item": item})


@manager_required
@require_POST
def item_archive(request, pk):
    with transaction.atomic():
        item = get_object_or_404(Item.objects.select_for_update(), pk=pk)
        blocker = item.archive_blocker()
        if blocker:
            messages.error(request, blocker)
            return redirect(item)
        item.is_archived = True
        item.save()
    messages.success(request, f"Позиция «{item.name}» убрана в архив.")
    return redirect(item)


@manager_required
@require_POST
def item_restore(request, pk):
    item = get_object_or_404(Item, pk=pk)
    blocker = item.restore_blocker()
    if blocker:
        messages.error(request, blocker)
    else:
        item.is_archived = False
        item.save()
        messages.success(request, f"Позиция «{item.name}» возвращена из архива.")
    return redirect(item)


@manager_required
def item_pick(request):
    """Список позиций для выбора замены (подгружается через HTMX)."""
    section = _section_or_404(request.GET.get("section", ""))
    query = request.GET.get("pick_q", "").strip()
    items = []
    if query:
        qs = Item.objects.filter(section=section, is_archived=False, name__icontains=query)
        exclude = request.GET.get("exclude", "")
        if exclude.isdigit():
            qs = qs.exclude(pk=int(exclude))
        items = list(qs.order_by("name")[:PICK_LIMIT])
    return render(request, "catalog/_pick_list.html", {"items": items, "query": query})
