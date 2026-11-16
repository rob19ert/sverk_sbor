"""Лента «История» проекта: изменения полей проекта, этапов (в том числе удаление) и BOM.

Записи о BOM показываются только руководителю и администратору."""
from datetime import date

from django.utils.formats import date_format

from .models import BomFolder, BomLine, Project, ProjectStage

# Служебные поля, изменения которых в ленте не показываем.
SKIP_FIELDS = ["updated_at", "order", "created_by", "removed_by", "removed_at", "verified_by", "verified_at"]


def _value(field, value):
    if value in (None, ""):
        return "—"
    if field.choices:
        return dict(field.choices).get(value, value)
    if field.get_internal_type() == "BooleanField":
        return "да" if value else "нет"
    if isinstance(value, date):
        return date_format(value, "SHORT_DATE_FORMAT")
    if field.is_relation and field.related_model is BomFolder:
        return _folder_name(value)
    if field.is_relation:
        obj = field.related_model._default_manager.filter(pk=value).first()
        return str(obj) if obj else "—"
    return str(value)


def _describe(records, model, created_text, subject, deleted_text=None):
    """records — записи истории одного объекта, от старых к новым.
    created_text и deleted_text — строка или функция от записи истории."""
    entries, prev = [], None
    for record in records:
        lines = []
        if record.history_type == "+":
            lines.append(created_text(record) if callable(created_text) else created_text)
        elif record.history_type == "-" and deleted_text:
            lines.append(deleted_text(record) if callable(deleted_text) else deleted_text)
        elif record.history_type == "~" and prev is not None:
            delta = record.diff_against(prev, excluded_fields=SKIP_FIELDS)
            for change in delta.changes:
                if change.field == "is_removed":
                    lines.append("удалён" if change.new else "восстановлен")
                    continue
                field = model._meta.get_field(change.field)
                lines.append(
                    f"{field.verbose_name}: {_value(field, change.old)} → {_value(field, change.new)}"
                )
        if lines:
            entries.append(
                {"date": record.history_date, "user": record.history_user, "subject": subject(record), "lines": lines}
            )
        prev = record
    return entries


def _folder_name(folder_id):
    """Название папки, даже если папку уже удалили (берём из её истории)."""
    folder = BomFolder.objects.filter(pk=folder_id).first() or BomFolder.history.filter(id=folder_id).first()
    return folder.name if folder else "—"


def _group(records):
    by_id = {}
    for record in records:
        by_id.setdefault(record.id, []).append(record)
    return by_id.values()


def _history_qs(model, **filters):
    return model.history.filter(**filters).select_related("history_user").order_by("history_date", "history_id")


def project_history(project, include_bom=False):
    """Лента истории проекта. Записи о BOM — только если include_bom (руководителям)."""
    entries = _describe(
        list(_history_qs(Project, id=project.pk)), Project, "проект создан", lambda r: "Проект"
    )
    for records in _group(_history_qs(ProjectStage, project_id=project.pk)):
        entries += _describe(records, ProjectStage, "этап добавлен", lambda r: f"Этап «{r.name}»")
    if include_bom:
        for records in _group(_history_qs(BomLine, project_id=project.pk)):
            entries += _describe(
                records, BomLine,
                lambda r: f"добавлена, {r.quantity} шт." + (f", папка «{_folder_name(r.folder_id)}»" if r.folder_id else ""),
                lambda r: f"BOM: «{r.item.name}»",
                deleted_text=lambda r: f"удалена ({r.quantity} шт.)",
            )
        for records in _group(_history_qs(BomFolder, project_id=project.pk)):
            entries += _describe(
                records, BomFolder, "папка создана", lambda r: f"BOM: папка «{r.name}»", deleted_text="папка удалена"
            )
    entries.sort(key=lambda e: e["date"], reverse=True)
    return entries
