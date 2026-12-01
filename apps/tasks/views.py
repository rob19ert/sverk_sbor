"""Страницы задач.

Смотреть могут все вошедшие. Создают и правят задачи руководители и администратор
(@manager_required), статусы меняются через services.py — там же проверка прав.
"""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db.models import Case, IntegerField, Q, Value, When
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.accounts.models import User
from apps.core.permissions import admin_required, is_assembler, is_manager, manager_required
from apps.projects.models import Project
from apps.projects.services import TransitionError

from . import services
from .forms import TaskFilterForm, TaskForm, stages_for
from .models import Task

T = Task.Status
PAGE_SIZE = 50


def with_overdue_first(qs):
    """Сортировка: сначала просроченные, затем по дедлайну."""
    today = timezone.localdate()
    return qs.annotate(
        overdue_rank=Case(
            When(Q(deadline__lt=today) & ~Q(status__in=Task.CLOSED_STATUSES), then=Value(0)),
            default=Value(1),
            output_field=IntegerField(),
        )
    ).order_by("overdue_rank", "deadline", "id")


def default_scope(user):
    # Сборщику по умолчанию показываем его задачи, руководителям — все.
    return "mine" if is_assembler(user) and not is_manager(user) else "all"


def task_list(request):
    user = request.user
    form = TaskFilterForm(request.GET or None)
    f = form.cleaned_data if form.is_valid() else {}
    scope = f.get("scope") or default_scope(user)

    qs = Task.objects.select_related("project__manager", "stage", "manager").prefetch_related("assignees")
    if scope == "mine":
        qs = qs.filter(assignees=user)
    if f.get("status"):
        qs = qs.filter(status=f["status"])
    else:
        qs = qs.open()  # закрытые — только если выбран их статус
    if f.get("project") == "none":
        qs = qs.filter(project__isnull=True)
    elif f.get("project"):
        qs = qs.filter(project_id=f["project"])
    if f.get("assignee"):
        qs = qs.filter(assignees__id=f["assignee"])
    if f.get("overdue"):
        qs = qs.overdue()
    page = Paginator(with_overdue_first(qs.distinct()), PAGE_SIZE).get_page(request.GET.get("page"))
    overdue_count = qs.overdue().distinct().count()

    params = request.GET.copy()
    params.pop("page", None)
    params.pop("scope", None)
    return render(
        request,
        "tasks/task_list.html",
        {
            "form": form,
            "scope": scope,
            "page": page,
            "tasks": page.object_list,
            "filter_query": params.urlencode(),
            "status_label": T(f["status"]).label if f.get("status") else "",
            "has_filters": any(f.get(k) for k in ("status", "project", "assignee", "overdue")),
            "can_create": is_manager(user),
            "overdue_count": overdue_count,
        },
    )


def _save(request, form, task=None):
    """Сохранить форму через сервис; ошибки проверки вернуть в форму."""
    try:
        if task is None:
            return services.create_task(request.user, form.save(commit=False), form.cleaned_data["assignees"])
        return services.update_task(request.user, form.save(commit=False), form.cleaned_data["assignees"])
    except ValidationError as e:
        for field, errors in e.message_dict.items():
            form.add_error(field if field in form.fields else None, errors)
    except TransitionError as e:
        form.add_error(None, str(e))
    return None


@manager_required
def task_create(request):
    initial = {}
    project = None
    if request.GET.get("project", "").isdigit():
        project = Project.objects.filter(pk=request.GET["project"]).first()
        if project and project.is_closed:
            messages.error(request, "В завершённый или отменённый проект задачу добавить нельзя.")
            return redirect(project)
        if project:
            initial["project"] = project.pk
    form = TaskForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        task = _save(request, form)
        if task:
            messages.success(request, f"Задача «{task.title}» создана.")
            return redirect(task)
    return render(request, "tasks/task_form.html", {"form": form, "title": "Новая задача", "project": project})


@manager_required
def task_edit(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if task.is_closed:
        messages.error(request, "Закрытая задача не меняется.")
        return redirect(task)
    form = TaskForm(request.POST or None, instance=task)
    if request.method == "POST" and form.is_valid():
        if _save(request, form, task):
            messages.success(request, "Задача сохранена.")
            return redirect(task)
    return render(request, "tasks/task_form.html", {"form": form, "title": f"Задача «{task.title}»", "task": task})


@manager_required
def stage_options(request):
    """HTMX: список этапов выбранного проекта для формы задачи."""
    return render(request, "tasks/_stage_options.html", {"stages": stages_for(request.GET.get("project"))})


def task_detail(request, pk):
    task = get_object_or_404(
        Task.objects.select_related("project__manager", "stage", "manager", "created_by").prefetch_related("assignees"),
        pk=pk,
    )
    user = request.user
    transitions = services.allowed_transitions(user, task)
    return render(
        request,
        "tasks/task_detail.html",
        {
            "task": task,
            # «Вернуть в работу» — отдельной кнопкой со страницей комментария.
            "transitions": [s for s in transitions if not services.is_return(task.status, s)],
            "can_return": any(services.is_return(task.status, s) for s in transitions),
            "can_edit": is_manager(user) and not task.is_closed,
        },
    )


@require_POST
def task_status(request, pk):
    task = get_object_or_404(Task, pk=pk)
    new_status = request.POST.get("status", "")
    if services.is_return(task.status, new_status) and not request.POST.get("comment", "").strip():
        return redirect("task_return", pk=task.pk)
    try:
        services.change_status(request.user, task, new_status, request.POST.get("comment", ""))
    except TransitionError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"Статус задачи: «{T(new_status).label}».")
    return redirect(task)


def task_return(request, pk):
    task = get_object_or_404(Task, pk=pk)
    if not any(services.is_return(task.status, s) for s in services.allowed_transitions(request.user, task)):
        raise PermissionDenied
    comment, error = "", ""
    if request.method == "POST":
        comment = request.POST.get("comment", "").strip()
        try:
            services.change_status(request.user, task, T.IN_PROGRESS, comment)
        except TransitionError as e:
            error = str(e)
        else:
            messages.success(request, "Задача возвращена в работу.")
            return redirect(task)
    return render(request, "tasks/task_return.html", {"task": task, "comment": comment, "error": error})


# --- Передача дел со страницы блокировки ----------------------------------------


def _handover(request, pk, user, action):
    task = get_object_or_404(Task, pk=pk)
    person = get_object_or_404(User, pk=user)
    try:
        text = action(task, person)
    except TransitionError as e:
        messages.error(request, str(e))
    else:
        if text:
            messages.success(request, text)
    return redirect("user_block", pk=person.pk)


def _chosen(request):
    to = User.objects.filter(pk=request.POST.get("to") or 0).first()
    if to is None:
        raise TransitionError("Выберите, кому передать.")
    return to


@admin_required
@require_POST
def handover_remove(request, pk, user):
    def action(task, person):
        services.remove_assignee(request.user, task, person)
        return f"{person.display_name} убран(а) из исполнителей задачи «{task.title}»."

    return _handover(request, pk, user, action)


@admin_required
@require_POST
def handover_assignee(request, pk, user):
    def action(task, person):
        to = _chosen(request)
        services.transfer_assignee(request.user, task, person, to)
        return f"Задача «{task.title}» передана: {to.display_name}."

    return _handover(request, pk, user, action)


@admin_required
@require_POST
def handover_manager(request, pk, user):
    def action(task, person):
        to = _chosen(request)
        services.transfer_task_manager(request.user, task, to)
        return f"Ответственный за задачу «{task.title}»: {to.display_name}."

    return _handover(request, pk, user, action)
