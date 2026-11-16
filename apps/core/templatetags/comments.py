"""Блок комментариев: {% load comments %} {% comments_block объект %}"""
from django import template

from apps.core.comments import comments_context

register = template.Library()


@register.inclusion_tag("core/_comments.html", takes_context=True)
def comments_block(context, obj):
    data = comments_context(obj, context["request"].user)
    data["csrf_token"] = context.get("csrf_token")
    data["request"] = context["request"]
    return data


@register.filter
def can_edit_comment(comment, user):
    return comment.can_edit(user)
