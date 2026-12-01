"""Мелочи для шаблонов нового дизайна.

    {% load ui %}
    {{ count }} {{ count|ru_plural:"задача,задачи,задач" }}   — 1 задача, 3 задачи, 5 задач
"""
from django import template

register = template.Library()


@register.filter
def ru_plural(number, forms):
    """Русское окончание по числу: forms = "одна,две,пять" (задача,задачи,задач)."""
    one, few, many = [f.strip() for f in forms.split(",")]
    try:
        n = abs(int(number))
    except (TypeError, ValueError):
        return many
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many
