"""Склад в шаблонах:

    {% load stock_tags %}
    {% box_qr box %}                          — QR-код коробки (SVG, рисуется на сервере)
    <span class="badge {{ op.kind|op_badge }}">
"""
import segno
from django import template
from django.utils.safestring import mark_safe

register = template.Library()

COLORS = {
    "receipt": "text-bg-success",
    "issue": "text-bg-primary",
    "return": "text-bg-info",
    "move": "text-bg-light border",
    "adjust": "text-bg-warning",
    "writeoff": "text-bg-danger",
}


@register.simple_tag
def box_qr(box):
    # Уровень коррекции M: код читается, даже если этикетка немного потёрта.
    # omitsize — размер задаёт CSS, картинка растягивается без потери чёткости.
    qr = segno.make(box.qr_url, error="m")
    svg = qr.svg_inline(scale=1, border=2, omitsize=True, title=f"Коробка {box.code}")
    return mark_safe(svg)  # SVG собран библиотекой из нашей же ссылки, пользовательского текста в нём нет


@register.filter
def op_badge(kind):
    return COLORS.get(kind, "text-bg-secondary")
