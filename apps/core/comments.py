"""Комментарии к записям разных разделов.

Раздел разрешает комментировать свою модель (в AppConfig.ready):

    from apps.core.comments import register_target
    register_target(Project)

У модели должен быть get_absolute_url() — туда возвращаемся после действий.
В шаблоне блок комментариев выводится тегом:

    {% load comments %}
    {% comments_block project %}
"""
from django.contrib.contenttypes.models import ContentType
from django.http import Http404
from django.shortcuts import get_object_or_404

from .models import Comment
from .permissions import is_manager

_targets = {}


def register_target(model):
    _targets[model._meta.label_lower] = model
    return model


def target_label(obj):
    return obj._meta.label_lower


def get_target(label, pk):
    model = _targets.get(label)
    if model is None:
        raise Http404("К этой записи нельзя оставлять комментарии")
    return get_object_or_404(model, pk=pk)


def comments_for(obj, user):
    """Комментарии к записи, новые сверху. Скрытые видят только руководители."""
    qs = Comment.objects.filter(
        content_type=ContentType.objects.get_for_model(obj), object_id=obj.pk
    ).select_related("created_by", "hidden_by")
    if not is_manager(user):
        qs = qs.filter(is_hidden=False)
    return qs


def add_comment(obj, user, text, label=""):
    return Comment.objects.create(
        content_type=ContentType.objects.get_for_model(obj),
        object_id=obj.pk,
        text=text.strip(),
        label=label,
        created_by=user,
    )


# ВРЕМЕННО, на время перехода на новый дизайн: записи, чьи страницы уже переведены,
# получают блок комментариев в новом оформлении (core/_comments.html), остальные —
# в старом (core/_comments_legacy.html). Когда переведём проекты — убрать.
NEW_DESIGN_TARGETS = {"tasks.task"}


def comments_template(obj):
    if target_label(obj) in NEW_DESIGN_TARGETS:
        return "core/_comments.html"
    return "core/_comments_legacy.html"


def comments_context(obj, user, error=""):
    return {
        "target": obj,
        "target_label": target_label(obj),
        "comments": comments_for(obj, user),
        "can_hide": is_manager(user),
        "comment_error": error,
        "user": user,
    }
