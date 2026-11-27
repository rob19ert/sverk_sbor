"""Страницы базы знаний.

Добавлять, менять и убирать в архив записи может любой вошедший.
Вкладка «Архив» и «Вернуть из архива» — только руководитель и администратор
(запись в архиве для остальных как будто не существует: 404).
Файлы отдаются только через kb_file — с проверкой входа и прав.
"""
from urllib.parse import quote, urlencode

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.core.permissions import is_manager

from . import services
from .forms import EntryForm
from .models import Entry, Tag, kb_storage, tag_key
from .services import KbError

PAGE_SIZE = 30
HISTORY_LIMIT = 50


def _visible(user):
    """Какие записи человек может открыть: руководитель — все, остальные — только не в архиве."""
    qs = Entry.objects.all()
    return qs if is_manager(user) else qs.filter(is_archived=False)


def _entry_or_404(user, pk):
    return get_object_or_404(_visible(user).select_related("created_by").prefetch_related("tags"), pk=pk)


def index(request):
    archived = request.GET.get("archived") == "1"
    if archived and not is_manager(request.user):
        raise PermissionDenied
    query = request.GET.get("q", "").strip()[:100]
    selected_keys = list(dict.fromkeys(tag_key(t) for t in request.GET.getlist("tag") if t.strip()))[:10]

    qs = Entry.objects.filter(is_archived=archived).prefetch_related("tags").select_related("created_by")
    for term in query.split():
        qs = qs.filter(Q(title__icontains=term) | Q(description__icontains=term))
    selected = list(Tag.objects.filter(key__in=selected_keys))
    for tag in selected:  # выбрано несколько тегов — у записи должны быть все
        qs = qs.filter(tags=tag)

    page = Paginator(qs.order_by("-updated_at", "-id"), PAGE_SIZE).get_page(request.GET.get("page"))
    params = request.GET.copy()
    params.pop("page", None)

    cloud = (
        Tag.objects.annotate(n=Count("entries", filter=Q(entries__is_archived=archived)))
        .filter(n__gt=0)
        .order_by("key")
    )
    selected_set = {t.key for t in selected}
    for tag in cloud:
        tag.is_selected = tag.key in selected_set
        keys = selected_set ^ {tag.key}  # щелчок по тегу — добавить или убрать его из фильтра
        tag.toggle_query = _query(query, sorted(keys), archived)
    return render(
        request,
        "kb/index.html",
        {
            "page": page,
            "entries": page.object_list,
            "filter_query": params.urlencode(),
            "query": query,
            "cloud": cloud,
            "selected": selected,
            "archived": archived,
            "can_manage": is_manager(request.user),
            "reset_query": _query("", [], archived),
        },
    )


def _query(q, keys, archived):
    pairs = []
    if archived:
        pairs.append(("archived", "1"))
    if q:
        pairs.append(("q", q))
    pairs += [("tag", k) for k in keys]
    return urlencode(pairs)


def _history(entry):
    """Кто, когда и что поменял: старое → новое значение по каждому полю."""
    records = list(entry.history.select_related("history_user")[:HISTORY_LIMIT + 1])
    rows = []
    for i, record in enumerate(records[:HISTORY_LIMIT]):
        older = records[i + 1] if i + 1 < len(records) else None
        changes = []
        if older is not None and record.history_type == "~":
            delta = record.diff_against(older, excluded_fields=["updated_at", "thumbnail", "file_size", "original_name"])
            for change in delta.changes:
                changes.append(_describe(record, older, change))
        rows.append({"record": record, "changes": changes})
    return rows, len(records) > HISTORY_LIMIT


def _describe(record, older, change):
    field = Entry._meta.get_field(change.field)
    label = str(field.verbose_name)
    if change.field == "tags":
        def names(value):
            ids = [row["tag"] for row in value]
            return ", ".join(t.name for t in Tag.objects.filter(pk__in=ids)) or "—"
        return {"label": label, "old": names(change.old), "new": names(change.new)}
    if change.field == "file":
        return {"label": label, "old": older.original_name or "—", "new": record.original_name or "—",
                "old_file_id": older.history_id if change.old else None}
    if change.field == "kind":
        return {"label": label, "old": Entry.Kind(change.old).label, "new": Entry.Kind(change.new).label}
    if change.field == "is_archived":
        return {"label": "Архив", "old": "в архиве" if change.old else "нет", "new": "в архиве" if change.new else "нет"}
    return {"label": label, "old": change.old or "—", "new": change.new or "—"}


def entry_detail(request, pk):
    entry = _entry_or_404(request.user, pk)
    can_manage = is_manager(request.user)
    tab = request.GET.get("tab", "")
    history, history_more = ([], False)
    if tab == "history":
        if not can_manage:
            raise PermissionDenied
        history, history_more = _history(entry)
    return render(
        request,
        "kb/entry_detail.html",
        {"entry": entry, "can_manage": can_manage, "tab": tab, "history": history, "history_more": history_more},
    )


def _tag_names():
    return list(Tag.objects.filter(entries__is_archived=False).distinct().order_by("key").values_list("name", flat=True))


def _form_page(request, form, entry=None):
    if request.method == "POST" and form.is_valid():
        target = entry or Entry()
        try:
            saved = services.save_entry(request.user, target, form.cleaned_data, form.upload_result)
        except KbError as e:
            form.add_error(None, str(e))
        else:
            messages.success(request, "Запись сохранена." if entry else "Запись добавлена.")
            return redirect(saved)
    return render(request, "kb/entry_form.html", {"form": form, "entry": entry, "tag_names": _tag_names()})


def entry_create(request):
    form = EntryForm(request.POST or None, request.FILES or None)
    return _form_page(request, form)


def entry_edit(request, pk):
    entry = _entry_or_404(request.user, pk)
    if entry.is_archived:
        messages.error(request, "Запись в архиве. Чтобы изменить, сначала верните её из архива.")
        return redirect(entry)
    form = EntryForm(request.POST or None, request.FILES or None, entry=entry)
    return _form_page(request, form, entry)


@require_POST
def entry_archive(request, pk, archived):
    entry = _entry_or_404(request.user, pk)
    try:
        services.set_archived(request.user, entry, archived)
    except KbError as e:
        messages.error(request, str(e))
        return redirect(entry)
    if archived:
        messages.success(request, f"«{entry.title}» убрана в архив. Вернуть её может руководитель.")
        return redirect("knowledge")
    messages.success(request, f"«{entry.title}» возвращена из архива.")
    return redirect(entry)


# --- Отдача файлов ---------------------------------------------------------------------


def _file_response(request, name, download_name, content_type):
    """Отдаёт файл после проверки прав.

    На сервере — заголовком X-Accel-Redirect (файл с диска отдаёт Caddy, Django только проверяет права),
    при разработке — сам Django. Оба варианта с одинаковыми защитными заголовками.
    """
    name = str(name or "")
    if not name:
        raise Http404("Файла нет")
    disposition = "attachment" if request.GET.get("download") == "1" else "inline"
    prefix = settings.KB_ACCEL_REDIRECT_PREFIX
    if prefix:
        response = HttpResponse(content_type=content_type)
        response["X-Accel-Redirect"] = prefix.rstrip("/") + "/" + quote(name)
    else:
        try:
            handle = kb_storage.open(name, "rb")
        except FileNotFoundError:
            raise Http404("Файл не найден на диске") from None
        response = FileResponse(handle, content_type=content_type)
    response["Content-Disposition"] = f"{disposition}; filename*=UTF-8''{quote(download_name)}"
    response["X-Content-Type-Options"] = "nosniff"  # браузер не «угадывает» тип — только наш
    response["Cache-Control"] = "private, max-age=3600"
    response["Referrer-Policy"] = "no-referrer"
    if content_type.startswith("image/"):
        # Картинка, открытая отдельно, не может выполнить скрипты.
        response["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox"
    return response


def _content_type(kind):
    return "image/jpeg" if kind == Entry.Kind.IMAGE else "application/pdf"


def entry_file(request, pk):
    entry = _entry_or_404(request.user, pk)
    return _file_response(request, entry.file.name, entry.download_name, _content_type(entry.kind))


def entry_thumb(request, pk):
    entry = _entry_or_404(request.user, pk)
    if not entry.is_image:
        raise Http404("Миниатюры нет")
    return _file_response(request, entry.thumbnail.name, "thumb.jpg", "image/jpeg")


def history_file(request, pk, history_id):
    """Старый файл из истории — чтобы руководитель мог восстановить испорченную запись."""
    if not is_manager(request.user):
        raise PermissionDenied
    entry = get_object_or_404(Entry, pk=pk)
    record = get_object_or_404(entry.history.all(), history_id=history_id)
    if record.kind == Entry.Kind.LINK:
        raise Http404("У ссылки нет файла")
    # В истории путь к файлу хранится строкой (так устроен simple-history).
    return _file_response(request, record.file, record.original_name or "file", _content_type(record.kind))
