"""Цвета статусов проектов и этапов:

    {% load project_tags %}
    <span class="px-chip {{ project.status|status_chip }}">
"""
from django import template

register = template.Library()

CHIPS = {
    # проект
    "planned": "px-chip-violet",
    "paused": "px-chip-amber",
    "cancelled": "px-chip-gray",
    # проект и этап
    "in_progress": "px-chip-green",
    "done": "px-chip-blue",
    # этап
    "not_started": "px-chip-gray",
}


@register.filter
def status_chip(status):
    return CHIPS.get(status, "px-chip-gray")


@register.filter
def percent(part, total):
    return round(100 * part / total) if total else 0
