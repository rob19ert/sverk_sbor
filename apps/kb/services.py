"""Изменения базы знаний — только через этот модуль (права проверяются и здесь)."""
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction

from apps.core.permissions import is_manager

from .models import Entry, Tag, clean_tag_name, tag_key

MAX_TAGS = 15
TAG_MAX_LENGTH = 50


class KbError(Exception):
    """Действие невозможно по правилам (текст — для показа пользователю)."""


def split_tags(text):
    """«Прошивка, распиновки ,прошивка» → ["Прошивка", "распиновки"] (без дублей, порядок сохраняется)."""
    names, seen = [], set()
    for part in (text or "").replace(";", ",").split(","):
        name = clean_tag_name(part)
        if not name:
            continue
        if len(name) > TAG_MAX_LENGTH:
            raise KbError(f"Тег «{name[:20]}…» длиннее {TAG_MAX_LENGTH} знаков.")
        key = tag_key(name)
        if key not in seen:
            seen.add(key)
            names.append(name)
    if len(names) > MAX_TAGS:
        raise KbError(f"Не больше {MAX_TAGS} тегов у одной записи.")
    return names


def get_or_create_tags(user, names):
    """Существующие теги находятся без учёта регистра и пробелов, новые создаются на лету."""
    tags = []
    for name in names:
        key = tag_key(name)
        tag = Tag.objects.filter(key=key).first()
        if tag is None:
            try:
                with transaction.atomic():
                    tag = Tag.objects.create(name=name, created_by=user)
            except IntegrityError:  # тот же тег только что создал кто-то другой
                tag = Tag.objects.get(key=key)
        tags.append(tag)
    return tags


def _apply_source(entry, kind, url, upload):
    """Записывает ровно один источник: адрес ссылки или файл. upload — результат проверки формы или None."""
    entry.kind = kind
    if kind == Entry.Kind.LINK:
        entry.url = url
        # Старый файл с диска не удаляем: на него ссылается история записи.
        entry.file = entry.thumbnail = ""
        entry.original_name, entry.file_size = "", None
        return
    entry.url = ""
    if upload is None:
        return  # файл не меняли
    name = upload["name"]
    if kind == Entry.Kind.IMAGE:
        full, thumb = upload["image"]
        entry.file.save(name, full, save=False)
        entry.thumbnail.save("thumb.jpg", thumb, save=False)
    else:
        uploaded = upload["file"]
        uploaded.seek(0)
        entry.file.save(name, ContentFile(uploaded.read()), save=False)
        entry.thumbnail = ""
    entry.original_name = name
    entry.file_size = entry.file.size


@transaction.atomic
def save_entry(user, entry, data, upload=None):
    """Создание или изменение записи. Менять может любой вошедший; запись в архиве — нельзя."""
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied
    # Смотрим на базу, а не на объект из памяти: запись могли убрать в архив только что.
    if entry.pk and Entry.objects.select_for_update().get(pk=entry.pk).is_archived:
        raise KbError("Запись в архиве. Сначала руководитель должен вернуть её из архива.")
    tags = get_or_create_tags(user, split_tags(data.get("tags_text", "")))
    entry.title = data["title"].strip()
    entry.description = data.get("description", "").strip()
    _apply_source(entry, data["kind"], data.get("url", ""), upload)
    if entry.kind != Entry.Kind.LINK and not entry.file:
        raise KbError("Загрузите файл.")
    if not entry.pk:
        entry.created_by = user
    entry.save()
    entry.tags.set(tags)
    return entry


@transaction.atomic
def set_archived(user, entry, archived):
    """В архив — любой; вернуть из архива — только руководитель и администратор."""
    if not user.is_authenticated or not user.is_active:
        raise PermissionDenied
    if not archived and not is_manager(user):
        raise PermissionDenied
    entry = Entry.objects.select_for_update().get(pk=entry.pk)
    if entry.is_archived == archived:
        raise KbError("Запись уже в архиве." if archived else "Запись не в архиве.")
    entry.is_archived = archived
    entry.save()
    return entry
