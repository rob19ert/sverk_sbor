"""Вывод имени пользователя в шаблонах.

    {% load people %}
    {{ task.created_by|person }}   →  «Иванов Иван Иванович» или «… (уволен)»
"""
from django import template

register = template.Library()


@register.filter
def person(user):
    if user is None:
        return "—"
    return user.display_name
