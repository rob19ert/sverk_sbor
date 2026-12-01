"""Блок комментариев: {% load comments %} {% comments_block объект %}"""
from django import template

from django.template.loader import render_to_string

from apps.core.comments import comments_context, comments_template

register = template.Library()


@register.simple_tag(takes_context=True)
def comments_block(context, obj):
    data = comments_context(obj, context["request"].user)
    data["csrf_token"] = context.get("csrf_token")
    data["request"] = context["request"]
    return render_to_string(comments_template(obj), data)


@register.filter
def can_edit_comment(comment, user):
    return comment.can_edit(user)
