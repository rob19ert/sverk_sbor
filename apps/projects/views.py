"""Страницы шаблонов изделий и проектов.

Смотреть могут все вошедшие. Права на изменения проверяются здесь
(@manager_required) и в services.py / stages.py.
"""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.accounts.models import User
from apps.core.permissions import admin_required, is_admin, is_manager, manager_required

from . import services, stages
from .bom import BomOwner, problem_lines_count
from .forms import ProjectForm, TemplateCreateForm, TemplateForm
from .history import project_history
from .models import Project, ProductTemplate, ProjectStage

S = Project.Status


def _with_progress(qs):
    return qs.select_related("manager", "template__item").annotate(
        stages_total=Count("stages", filter=Q(stages__is_removed=False)),
        stages_done=Count("stages", filter=Q(stages__is_removed=False, stages__status=ProjectStage.Status.DONE)),
    )


# --- Списки --------------------------------------------------------------------


def projects_list(request):
    projects = _with_progress(Project.objects.exclude(status__in=Project.CLOSED_STATUSES))
    return render(
        request,
        "projects/projects_list.html",
        {"tab": "active", "projects": projects, "can_edit": is_manager(request.user)},
    )


def projects_archive(request):
    projects = _with_progress(Project.objects.filter(status__in=Project.CLOSED_STATUSES)).order_by("-updated_at")
    return render(
        request,
        "projects/projects_list.html",
        {"tab": "archive", "projects": projects, "can_edit": is_manager(request.user)},
    )


def templates_list(request):
    templates = ProductTemplate.objects.select_related("item").annotate(
        stages_count=Count("stages", distinct=True), projects_count=Count("projects", distinct=True)
    )
    return render(
        request,
        "projects/templates_list.html",
        {"tab": "templates", "templates": templates, "can_edit": is_manager(request.user)},
    )


# --- Шаблоны -------------------------------------------------------------------


@manager_required
def template_create(request):
    initial = {}
    if request.GET.get("item", "").isdigit():
        initial["item"] = request.GET["item"]
    form = TemplateCreateForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        template = services.create_template(form.save(commit=False), request.user)
        messages.success(request, f"Шаблон «{template.name}» создан, этапы по умолчанию скопированы.")
        return redirect(template)
    return render(request, "projects/template_form.html", {"form": form, "title": "Новый шаблон изделия"})


def template_detail(request, pk):
    template = get_object_or_404(ProductTemplate.objects.select_related("item", "created_by"), pk=pk)
    stage_set = stages.TemplateStageSet(template)
    return render(
        request,
        "projects/template_detail.html",
        {
            "template": template,
            "stage_set": stage_set,
            "stages": stage_set.stages(),
            "can_edit": is_manager(request.user),
            "show_bom": is_manager(request.user),
            "tab": "template",
            "unavailable": template.unavailable_reason(),
            "projects": template.projects.order_by("-created_at")[:20],
        },
    )


@manager_required
def template_edit(request, pk):
    template = get_object_or_404(ProductTemplate.objects.select_related("item"), pk=pk)
    form = TemplateForm(request.POST or None, instance=template)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Шаблон сохранён.")
        return redirect(template)
    return render(
        request, "projects/template_form.html",
        {"form": form, "title": f"Шаблон «{template.name}»", "template": template},
    )


# --- Проекты -------------------------------------------------------------------


@manager_required
def project_create(request):
    initial = {"manager": request.user.pk}
    template_id = request.GET.get("template", "")
    if template_id.isdigit():
        template = ProductTemplate.objects.filter(pk=template_id).select_related("item").first()
        if template:
            initial.update(template=template.pk, name=template.name)
    form = ProjectForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            project = services.create_project(form.save(commit=False), request.user)
        except services.TransitionError as e:
            form.add_error("template", str(e))
        else:
            messages.success(request, f"Проект «{project.name}» создан.")
            problems = problem_lines_count(BomOwner("project", project))
            if problems:
                messages.warning(
                    request,
                    f"В BOM {problems} поз. снято с производства или убрано в архив — замените их на вкладке BOM.",
                )
            return redirect(project)
    return render(request, "projects/project_form.html", {"form": form, "title": "Новый проект"})


@manager_required
def project_edit(request, pk):
    project = get_object_or_404(Project, pk=pk)
    if project.is_closed:
        messages.error(request, "Завершённый или отменённый проект не меняется.")
        return redirect(project)
    form = ProjectForm(request.POST or None, instance=project, creating=False)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Проект сохранён.")
        return redirect(project)
    return render(
        request, "projects/project_form.html", {"form": form, "title": f"Проект «{project.name}»", "project": project}
    )


def _project_context(request, project, tab):
    user = request.user
    stage_list = list(project.active_stages())
    for stage in stage_list:
        stage.can_change = services.can_change_stage(user, stage)
    done = sum(1 for s in stage_list if s.status == ProjectStage.Status.DONE)
    statuses = services.allowed_project_statuses(user, project)
    return {
        "project": project,
        "tab": tab,
        "stages": stage_list,
        "stages_done": done,
        "stage_statuses": ProjectStage.Status.choices,
        "next_statuses": [s for s in statuses if s != S.CANCELLED],
        "can_cancel": S.CANCELLED in statuses,
        "can_review": services.can_review(user, project),
        "done_needs_verify": project.status == S.IN_PROGRESS and not project.is_verified and is_manager(user),
        "can_edit": is_manager(user) and not project.is_closed,
        "show_bom": is_manager(user),
    }


def project_detail(request, pk):
    project = get_object_or_404(
        Project.objects.select_related("manager", "template__item", "verified_by", "created_by"), pk=pk
    )
    return render(request, "projects/project_detail.html", _project_context(request, project, "overview"))


def project_history_view(request, pk):
    project = get_object_or_404(Project, pk=pk)
    context = _project_context(request, project, "history")
    # Записи о BOM — только тем, кому виден BOM.
    context["history"] = project_history(project, include_bom=is_manager(request.user))
    return render(request, "projects/project_history.html", context)


@manager_required
@require_POST
def project_status(request, pk):
    project = get_object_or_404(Project, pk=pk)
    new_status = request.POST.get("status", "")
    if new_status not in S.values:
        messages.error(request, "Нет такого статуса.")
        return redirect(project)
    if new_status == S.CANCELLED and request.POST.get("confirm") != "1":
        # Отмена — только через страницу подтверждения.
        return redirect("project_cancel", pk=project.pk)
    try:
        services.change_project_status(request.user, project, new_status)
    except services.TransitionError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, f"Статус проекта: «{S(new_status).label}».")
    return redirect(project)


def project_cancel(request, pk):
    project = get_object_or_404(Project, pk=pk)
    if not is_admin(request.user):
        raise PermissionDenied
    if request.method == "POST":
        try:
            services.change_project_status(request.user, project, S.CANCELLED)
        except services.TransitionError as e:
            messages.error(request, str(e))
        else:
            messages.success(request, f"Проект «{project.name}» отменён.")
        return redirect(project)
    error = services.project_status_error(request.user, project, S.CANCELLED)
    return render(request, "projects/project_cancel.html", {"project": project, "error": error})


@manager_required
@require_POST
def project_verify(request, pk):
    project = get_object_or_404(Project, pk=pk)
    try:
        services.verify_project(request.user, project)
    except services.TransitionError as e:
        messages.error(request, str(e))
    else:
        messages.success(request, "Проект отмечен как проверенный.")
    return redirect(project)


@manager_required
def project_return(request, pk):
    project = get_object_or_404(Project, pk=pk)
    comment, error = "", ""
    if request.method == "POST":
        comment = request.POST.get("comment", "")
        try:
            services.return_project(request.user, project, comment)
        except services.TransitionError as e:
            error = str(e)
        else:
            messages.success(request, "Проект возвращён в работу.")
            return redirect(project)
    elif not services.can_review(request.user, project):
        messages.error(request, "Вернуть в работу можно только проект в работе или на паузе.")
        return redirect(project)
    return render(request, "projects/project_return.html", {"project": project, "comment": comment, "error": error})


# --- Этапы проекта -------------------------------------------------------------


def stage_detail(request, pk):
    stage = get_object_or_404(ProjectStage.objects.select_related("project"), pk=pk)
    stage.can_change = services.can_change_stage(request.user, stage)
    return render(
        request,
        "projects/stage_detail.html",
        {"stage": stage, "project": stage.project, "stage_statuses": ProjectStage.Status.choices},
    )


@require_POST
def stage_status(request, pk):
    stage = get_object_or_404(ProjectStage.objects.select_related("project"), pk=pk)
    new_status = request.POST.get("status", "")
    back = request.POST.get("back") == "stage"
    back_url = stage.get_absolute_url() if back else stage.project.get_absolute_url()
    # Нет прав — 403 сразу, ещё до предупреждений.
    if not services.can_change_stage(request.user, stage) and not (stage.project.is_closed or stage.is_removed):
        raise PermissionDenied
    if new_status == ProjectStage.Status.DONE and request.POST.get("confirm") != "1":
        open_tasks = services.open_tasks_for_stage(stage)
        if open_tasks:
            # Предупреждаем, но не запрещаем.
            return render(
                request, "projects/stage_done_confirm.html",
                {"stage": stage, "open_tasks": open_tasks, "back": "stage" if back else ""},
            )
    try:
        services.change_stage_status(request.user, stage, new_status)
    except services.TransitionError as e:
        messages.error(request, str(e))
    return redirect(back_url)


# --- Редактор этапов (по умолчанию / шаблона / проекта) ------------------------


def _editor_set(request, kind, owner):
    stage_set = stages.get_stage_set(kind, owner)
    if not stage_set.can_edit(request.user):
        raise PermissionDenied
    return stage_set


def _editor_response(request, stage_set, error=""):
    context = {"stage_set": stage_set, "stages": stage_set.stages(), "editor_error": error}
    if request.htmx:
        return render(request, "projects/_stage_editor.html", context)
    if error:
        messages.error(request, error)
    return redirect("stage_editor", kind=stage_set.kind, owner=stage_set.owner_id)


def stage_editor(request, kind, owner):
    stage_set = _editor_set(request, kind, owner)
    return render(request, "projects/stage_editor.html", {"stage_set": stage_set, "stages": stage_set.stages()})


@require_POST
def stage_add(request, kind, owner):
    stage_set = _editor_set(request, kind, owner)
    after = request.POST.get("after", "")
    try:
        stages.add_stage(stage_set, request.user, request.POST.get("name"), int(after) if after.isdigit() else None)
    except stages.StageError as e:
        return _editor_response(request, stage_set, str(e))
    return _editor_response(request, stage_set)


@require_POST
def stage_rename(request, kind, owner, stage):
    stage_set = _editor_set(request, kind, owner)
    try:
        stages.rename_stage(stage_set, stage, request.POST.get("name"), request.POST.get("description"))
    except stages.StageError as e:
        return _editor_response(request, stage_set, str(e))
    return _editor_response(request, stage_set)


@require_POST
def stage_move(request, kind, owner, stage, direction):
    stage_set = _editor_set(request, kind, owner)
    stages.move_stage(stage_set, stage, direction)
    return _editor_response(request, stage_set)


@require_POST
def stage_remove(request, kind, owner, stage):
    stage_set = _editor_set(request, kind, owner)
    stages.remove_stage(stage_set, stage, request.user)
    return _editor_response(request, stage_set)


# --- Передача проекта со страницы блокировки ----------------------------------


@admin_required
@require_POST
def project_handover(request, pk, user):
    project = get_object_or_404(Project, pk=pk)
    person = get_object_or_404(User, pk=user)
    to = User.objects.filter(pk=request.POST.get("to") or 0).first()
    if to is None:
        messages.error(request, "Выберите, кому передать проект.")
    else:
        try:
            services.transfer_project_manager(request.user, project, to)
        except services.TransitionError as e:
            messages.error(request, str(e))
        else:
            messages.success(request, f"Проект «{project.name}» передан: {to.display_name}.")
    return redirect("user_block", pk=person.pk)
