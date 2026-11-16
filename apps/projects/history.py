"""Лента «История» проекта: изменения полей проекта и его этапов, в том числе удаление этапов."""
from datetime import date

from django.utils.formats import date_format

from .models import Project, ProjectStage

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
    if field.is_relation:
        obj = field.related_model._default_manager.filter(pk=value).first()
        return str(obj) if obj else "—"
    return str(value)


def _describe(records, model, created_text, subject):
    """records — записи истории одного объекта, от старых к новым."""
    entries, prev = [], None
    for record in records:
        lines = []
        if record.history_type == "+":
            lines.append(created_text)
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


def project_history(project):
    entries = _describe(
        list(project.history.select_related("history_user").order_by("history_date", "history_id")),
        Project,
        "проект создан",
        lambda r: "Проект",
    )
    by_stage = {}
    stage_records = (
        ProjectStage.history.filter(project_id=project.pk)
        .select_related("history_user")
        .order_by("history_date", "history_id")
    )
    for record in stage_records:
        by_stage.setdefault(record.id, []).append(record)
    for records in by_stage.values():
        entries += _describe(records, ProjectStage, "этап добавлен", lambda r: f"Этап «{r.name}»")
    entries.sort(key=lambda e: e["date"], reverse=True)
    return entries
