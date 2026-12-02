"""Мелочи для шаблонов нового дизайна.

    {% load ui %}
    {{ count }} {{ count|ru_plural:"задача,задачи,задач" }}   — 1 задача, 3 задачи, 5 задач
    {% static_v "css/app.css" %}   — адрес файла с меткой версии (время изменения)
"""
import os

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static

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


@register.simple_tag
def static_v(path):
    """Адрес статического файла с ?v=<время изменения>.

    Браузер запоминает стили и скрипты; без метки после обновления он может
    показать новую страницу со старыми стилями (новые элементы тогда пропадают).
    Файл изменился — метка другая, и браузер скачивает его заново.
    """
    url = static(path)
    found = finders.find(path)
    if not found:
        return url
    return f"{url}?v={int(os.path.getmtime(found))}"
