"""Страницы BOM. ВСЕ — только для руководителя и администратора (@manager_required):
сборщик получает 403 и по прямой ссылке, и в HTMX-запросах.

Окно выбора и формы открываются во всплывающем окне (#bom-modal-body).
После успешного действия сервер присылает обновлённый блок BOM (#bom)
и событие bomChanged — окно закрывается. При ошибке ответ переадресуется
обратно в окно (retarget), чтобы показать ошибку рядом с полями.
"""
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django_htmx.http import reswap, retarget, trigger_client_event

from apps.catalog.models import Category, Item, Section
from apps.core.permissions import manager_required

from . import bom
from .models import BOM_SECTIONS

PICKER_LIMIT = 50


def bom_url(owner):
    return reverse("bom_page", kwargs={"kind": owner.kind, "owner": owner.obj.pk})


def _bom_context(owner, user, error=""):
    groups, lines = owner.grouped()
    return {
        "owner": owner,
        "groups": groups,
        "lines_count": len(lines),
        "problems": sum(1 for ln in lines if ln.item.is_discontinued or ln.item.is_archived),
        "folders": [g["folder"] for g in groups if g["folder"]],
        "can_edit": owner.can_edit(user),
        "read_only_reason": owner.read_only_reason,
        "bom_error": error,
    }


def _changed(request, owner, message=""):
    """Ответ после успешного изменения."""
    if request.htmx:
        response = render(request, "projects/_bom.html", _bom_context(owner, request.user))
        return trigger_client_event(response, "bomChanged")
    if message:
        messages.success(request, message)
    return redirect(bom_url(owner))


def _bom_error(request, owner, error):
    """Ошибка действия над блоком (папки, удаление): показываем над BOM."""
    if request.htmx:
        response = render(request, "projects/_bom.html", _bom_context(owner, request.user, error))
        return retarget(response, "#bom")
    messages.error(request, error)
    return redirect(bom_url(owner))


def _modal(request, owner, template, context, is_error=False):
    """Содержимое всплывающего окна (или отдельная страница без HTMX)."""
    context = {"owner": owner, "bom_url": bom_url(owner), **context}
    if request.htmx:
        response = render(request, template, context)
        if is_error:
            response = reswap(retarget(response, "#bom-modal-body"), "innerHTML")
        return response
    return render(request, "projects/bom_modal_page.html", {**context, "inner_template": template})


def _editable(request, kind, owner_id):
    owner = bom.get_owner(kind, owner_id)
    if not owner.can_edit(request.user):
        # Права руководителя уже проверены декоратором — значит, проект закрыт.
        return owner, owner.read_only_reason
    return owner, None


# --- Страница BOM --------------------------------------------------------------


@manager_required
def bom_page(request, kind, owner):
    owner = bom.get_owner(kind, owner)
    context = _bom_context(owner, request.user)
    context.update({"tab": "bom", "show_bom": True, "bom_url": bom_url(owner)})
    if owner.is_project:
        context["project"] = owner.obj
    else:
        context["template"] = owner.obj
    return render(request, "projects/bom.html", context)


# --- Выбор позиции из каталога ---------------------------------------------------


@manager_required
def bom_picker(request, kind, owner):
    owner, error = _editable(request, kind, owner)
    if error:
        return _modal(request, owner, "projects/_bom_message.html", {"message": error})
    section = request.GET.get("section", Section.COMPONENTS)
    if section not in BOM_SECTIONS:
        section = Section.COMPONENTS
    query = request.GET.get("q", "").strip()
    category = None
    if request.GET.get("category", "").isdigit():
        category = Category.objects.filter(
            pk=request.GET["category"], section=section, is_archived=False
        ).first()
    items = bom.pickable_items().filter(section=section).select_related("category")
    if query:
        items = items.filter(name__icontains=query)
        subcategories = []
    else:
        items = items.filter(category=category)
        subcategories = Category.objects.filter(section=section, parent=category, is_archived=False)
    return _modal(
        request, owner, "projects/_bom_picker.html",
        {
            "sections": [(s, Section(s).label) for s in BOM_SECTIONS],
            "section": section,
            "query": query,
            "category": category,
            "breadcrumbs": category.ancestors() if category else [],
            "subcategories": subcategories,
            "items": list(items.order_by("name")[:PICKER_LIMIT]),
            "limit": PICKER_LIMIT,
        },
    )


def _add_form(request, owner, item, error="", duplicate=None, values=None, is_error=False):
    return _modal(
        request, owner, "projects/_bom_add_form.html",
        {
            "item": item,
            "item_blocked": bom.item_error(item) is not None,
            "folders": list(owner.folders()),
            "error": error,
            "duplicate": duplicate,
            "values": values or {"quantity": "1", "note": "", "folder": request.GET.get("folder", "")},
        },
        is_error=is_error,
    )


@manager_required
def bom_pick_item(request, kind, owner, item):
    owner, error = _editable(request, kind, owner)
    if error:
        return _modal(request, owner, "projects/_bom_message.html", {"message": error})
    item = get_object_or_404(Item, pk=item)
    return _add_form(request, owner, item, error=bom.item_error(item) or "")


@manager_required
@require_POST
def bom_add(request, kind, owner):
    owner = bom.get_owner(kind, owner)
    item = get_object_or_404(Item, pk=request.POST.get("item") or 0)
    values = {k: request.POST.get(k, "") for k in ("quantity", "note", "folder")}
    try:
        folder = owner.get_folder(values["folder"])
        bom.add_line(
            owner, request.user, item, values["quantity"], values["note"], folder,
            merge=request.POST.get("merge") == "1",
        )
    except bom.DuplicateLine as dup:
        return _add_form(request, owner, item, duplicate=dup.existing, values=values, is_error=True)
    except bom.BomError as e:
        return _add_form(request, owner, item, error=str(e), values=values, is_error=True)
    return _changed(request, owner, f"Добавлено: {item.name}.")


# --- Строки --------------------------------------------------------------------


@manager_required
def bom_line_edit(request, kind, owner, line):
    owner = bom.get_owner(kind, owner)
    line = owner.get_line(line)
    values = {"quantity": line.quantity, "note": line.note}
    error = ""
    if request.method == "POST":
        values = {"quantity": request.POST.get("quantity", ""), "note": request.POST.get("note", "")}
        try:
            bom.update_line(owner, request.user, line, values["quantity"], values["note"])
        except bom.BomError as e:
            error = str(e)
        else:
            return _changed(request, owner, "Строка сохранена.")
    return _modal(
        request, owner, "projects/_bom_line_form.html",
        {"line": line, "values": values, "error": error}, is_error=bool(error),
    )


@manager_required
def bom_line_move(request, kind, owner, line):
    owner = bom.get_owner(kind, owner)
    line = owner.get_line(line)
    error, duplicate, target = "", None, line.folder_id or ""
    if request.method == "POST":
        target = request.POST.get("folder", "")
        try:
            folder = owner.get_folder(target)
            bom.move_line(owner, request.user, line, folder, merge=request.POST.get("merge") == "1")
        except bom.DuplicateLine as dup:
            duplicate = dup.existing
        except bom.BomError as e:
            error = str(e)
        else:
            return _changed(request, owner, "Строка перенесена.")
    return _modal(
        request, owner, "projects/_bom_move_form.html",
        {"line": line, "folders": list(owner.folders()), "target": str(target), "error": error, "duplicate": duplicate},
        is_error=bool(error or duplicate),
    )


@manager_required
@require_POST
def bom_line_replace(request, kind, owner, line):
    owner = bom.get_owner(kind, owner)
    line = owner.get_line(line)
    try:
        bom.replace_with_analog(owner, request.user, line)
    except bom.BomError as e:
        return _bom_error(request, owner, str(e))
    return _changed(request, owner, "Позиция заменена на аналог.")


@manager_required
@require_POST
def bom_line_delete(request, kind, owner, line):
    owner = bom.get_owner(kind, owner)
    line = owner.get_line(line)
    try:
        bom.delete_line(owner, request.user, line)
    except bom.BomError as e:
        return _bom_error(request, owner, str(e))
    return _changed(request, owner, "Строка удалена.")


# --- Папки ---------------------------------------------------------------------


@manager_required
@require_POST
def bom_folder_add(request, kind, owner):
    owner = bom.get_owner(kind, owner)
    try:
        bom.create_folder(owner, request.user, request.POST.get("name"))
    except bom.BomError as e:
        return _bom_error(request, owner, str(e))
    return _changed(request, owner, "Папка создана.")


@manager_required
@require_POST
def bom_folder_rename(request, kind, owner, folder):
    owner = bom.get_owner(kind, owner)
    folder = owner.get_folder(folder)
    try:
        bom.rename_folder(owner, request.user, folder, request.POST.get("name"))
    except bom.BomError as e:
        return _bom_error(request, owner, str(e))
    return _changed(request, owner, "Папка переименована.")


@manager_required
@require_POST
def bom_folder_delete(request, kind, owner, folder):
    owner = bom.get_owner(kind, owner)
    folder = owner.get_folder(folder)
    try:
        bom.delete_folder(owner, request.user, folder)
    except bom.BomError as e:
        return _bom_error(request, owner, str(e))
    return _changed(request, owner, "Папка удалена.")
