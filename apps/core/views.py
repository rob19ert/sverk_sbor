from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.static import serve

from .comments import add_comment, comments_context, get_target
from .forms import PortalSettingsForm
from .models import Comment, PortalSettings
from .permissions import admin_required, manager_required
from .signals import comment_added
from .themes import DEFAULT_THEME, THEMES, theme_context


def home(request):
    """Стартовая страница портала — список задач (настоящая главная появится на шаге 10)."""
    from apps.tasks.views import task_list

    return task_list(request)


def stub(request, title):
    """Заглушка для разделов, которые ещё не сделаны."""
    return render(request, "core/stub.html", {"title": title})


@admin_required
def portal_settings(request):
    settings_obj = PortalSettings.load()
    form = PortalSettingsForm(request.POST or None, instance=settings_obj)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if obj.created_by is None:
            obj.created_by = request.user
        obj.save()
        messages.success(request, "Настройки сохранены.")
        return redirect("portal_settings")
    return render(request, "core/settings.html", {"form": form})


@admin_required
def styleguide(request):
    """Витрина оформления: все детали дизайна в одной из тем (?theme=...).

    Служебная страница для проверки дизайна — только администратору.
    """
    from django import forms

    theme = request.GET.get("theme")
    if theme not in THEMES:
        theme = DEFAULT_THEME

    class DemoForm(forms.Form):
        title = forms.CharField(label="Название задачи", help_text="Коротко, что сделать.")
        part = forms.CharField(label="Партномер", initial="STM32F103c8t6", required=False)
        value = forms.CharField(label="Номинал", initial="10 mΩ ±1%", required=False)
        project = forms.ChoiceField(label="Проект", choices=[("", "— выберите —"), ("1", "БП-24"), ("2", "ЩУ-04")])
        deadline = forms.DateField(label="Срок", widget=forms.DateInput(attrs={"type": "date"}))
        note = forms.CharField(label="Комментарий", widget=forms.Textarea(attrs={"rows": 3}), required=False)
        urgent = forms.BooleanField(label="Срочно", required=False)
        photo = forms.ImageField(label="Фото", required=False)

    # Пустую отправку тоже проверяем: витрина показывает, как выглядят ошибки. Ничего не сохраняется.
    form = DemoForm(request.POST if request.method == "POST" else None)
    if form.is_bound:
        form.is_valid()
    return render(request, "core/styleguide.html", {
        **theme_context(theme),
        "themes": THEMES,
        "form": form,
        "demo_rows": [
            {"title": "Собрать блок питания", "code": "СБ-148", "project": "БП-24", "who": "А. Лебедева",
             "status": "В работе", "due": "27.11.2026", "overdue": True},
            {"title": "Проверить жгут проводов", "code": "СБ-151", "project": "ЩУ-04", "who": "И. Соколов",
             "status": "На проверке", "due": "28.11.2026", "overdue": False},
            {"title": "Подготовить корпус", "code": "СБ-156", "project": "Стенд Т-12", "who": "М. Волкова",
             "status": "К сборке", "due": "30.11.2026", "overdue": False},
        ],
    })


def media(request, path):
    """Загруженные файлы (фото каталога) — только для вошедших.

    Вход проверяет LoginRequiredMiddleware, как и для любой страницы.
    На этапе 10 отдачу передадим Caddy, сохранив проверку входа.
    """
    return serve(request, path, document_root=settings.MEDIA_ROOT)


# --- Комментарии ---------------------------------------------------------------

COMMENT_MAX_LENGTH = 5000


def _clean_comment_text(text):
    text = (text or "").strip()
    if not text:
        return text, "Напишите текст комментария."
    if len(text) > COMMENT_MAX_LENGTH:
        return text, f"Слишком длинный комментарий (больше {COMMENT_MAX_LENGTH} знаков)."
    return text, ""


def _comments_response(request, target, error=""):
    if request.htmx:
        return render(request, "core/_comments.html", comments_context(target, request.user, error))
    if error:
        messages.error(request, error)
    return redirect(target.get_absolute_url() + "#comments")


@require_POST
def comment_add(request, target, pk):
    """Писать комментарии могут все вошедшие."""
    obj = get_target(target, pk)
    text, error = _clean_comment_text(request.POST.get("text"))
    if not error:
        with transaction.atomic():
            comment = add_comment(obj, request.user, text)
            comment_added.send(sender=type(obj), target=obj, comment=comment, user=request.user)
    return _comments_response(request, obj, error)


def comment_edit(request, pk):
    comment = get_object_or_404(Comment, pk=pk)
    if not comment.can_edit(request.user):
        raise PermissionDenied
    back_url = comment.target.get_absolute_url() + "#comments"
    text, error = comment.text, ""
    if request.method == "POST":
        text, error = _clean_comment_text(request.POST.get("text"))
        if not error:
            if text != comment.text:
                comment.text = text
                comment.edited_at = timezone.now()
                comment.save()
            messages.success(request, "Комментарий исправлен.")
            return redirect(back_url)
    return render(request, "core/comment_edit.html", {"text": text, "error": error, "back_url": back_url})


@manager_required
@require_POST
def comment_hide(request, pk):
    comment = get_object_or_404(Comment, pk=pk)
    if not comment.is_hidden:
        comment.is_hidden = True
        comment.hidden_by = request.user
        comment.hidden_at = timezone.now()
        comment.save()
    return _comments_response(request, comment.target)


@manager_required
@require_POST
def comment_unhide(request, pk):
    comment = get_object_or_404(Comment, pk=pk)
    if comment.is_hidden:
        comment.is_hidden = False
        comment.hidden_by = None
        comment.hidden_at = None
        comment.save()
    return _comments_response(request, comment.target)
