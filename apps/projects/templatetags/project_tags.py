"""Цвета статусов: {% load project_tags %} <span class="badge {{ project.status|status_badge }}">"""
from django import template

register = template.Library()

COLORS = {
    # проект
    "planned": "text-bg-info",
    "paused": "text-bg-warning",
    "cancelled": "text-bg-secondary",
    # проект и этап
    "in_progress": "text-bg-primary",
    "done": "text-bg-success",
    # этап
    "not_started": "text-bg-light border",
}


@register.filter
def status_badge(status):
    return COLORS.get(status, "text-bg-secondary")


@register.filter
def percent(part, total):
    return round(100 * part / total) if total else 0
