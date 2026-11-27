"""Все изменения статусов проектов и этапов — только через этот модуль.

Здесь же проверка прав: страница спрашивает «можно ли?» (для кнопок)
и вызывает действие, а действие ещё раз проверяет права и бросает
PermissionDenied или TransitionError.
"""
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.utils import timezone

from apps.core.comments import add_comment
from apps.core.permissions import is_admin, is_manager

from .bom import copy_bom
from .models import DefaultStage, Project, ProjectStage, TemplateStage
from .signals import project_cancelled, project_returned

S = Project.Status

# Разрешённые переходы статуса проекта. Из «Завершён» и «Отменён» — никуда.
PROJECT_TRANSITIONS = {
    S.PLANNED: {S.IN_PROGRESS, S.PAUSED, S.CANCELLED},
    S.IN_PROGRESS: {S.PAUSED, S.DONE, S.CANCELLED},
    S.PAUSED: {S.IN_PROGRESS, S.CANCELLED},
    S.DONE: set(),
    S.CANCELLED: set(),
}
# Где можно ставить «Проверено» и «Вернуть в работу».
REVIEW_STATUSES = {S.IN_PROGRESS, S.PAUSED}

RETURN_LABEL = "Возврат в работу"


class TransitionError(Exception):
    """Переход невозможен по правилам (текст — для показа пользователю)."""


# --- Связь с задачами ---------------------------------------------------------


def has_tasks_in_project(user, project):
    """Есть ли у пользователя в проекте задачи (кроме отменённых)."""
    from apps.tasks.models import Task

    if not user.is_authenticated or not user.is_active:
        return False
    return (
        Task.objects.filter(project=project, assignees=user).exclude(status=Task.Status.CANCELLED).exists()
    )


def open_tasks_for_stage(stage):
    """Незакрытые задачи этапа."""
    from apps.tasks.models import Task

    return list(Task.objects.filter(stage=stage).open())


# --- Создание ----------------------------------------------------------------


@transaction.atomic
def create_template(template, user):
    """Сохраняет новый шаблон и копирует в него этапы по умолчанию."""
    if not is_manager(user):
        raise PermissionDenied
    template.created_by = user
    template.save()
    TemplateStage.objects.bulk_create(
        TemplateStage(template=template, name=s.name, order=i, description=s.description, created_by=user)
        for i, s in enumerate(DefaultStage.objects.all(), start=1)
    )
    return template


@transaction.atomic
def create_project(project, user):
    """Сохраняет новый проект и копирует этапы — всё в одной транзакции.

    С шаблоном — этапы и BOM шаблона, без шаблона — этапы по умолчанию и пустой BOM.
    """
    if not is_manager(user):
        raise PermissionDenied
    if project.template_id:
        reason = project.template.unavailable_reason()
        if reason:
            raise TransitionError(f"Из этого шаблона нельзя создать проект: {reason}")
        source = project.template.stages.all()
    else:
        source = DefaultStage.objects.all()
    project.created_by = user
    project.status = S.PLANNED
    project.save()
    # Через save(), а не bulk_create, — чтобы появление этапов попало в историю.
    for i, s in enumerate(source, start=1):
        ProjectStage.objects.create(
            project=project, name=s.name, order=i, description=s.description, created_by=user
        )
    # BOM — в той же транзакции. Строки копируются без записей в историю:
    # в ней достаточно «проект создан».
    if project.template_id:
        copy_bom(project.template, project, user)
    return project


# --- Статус проекта ----------------------------------------------------------


def project_status_error(user, project, new_status):
    """Почему нельзя перевести проект в new_status (None — можно)."""
    if not is_manager(user):
        return "Статус проекта меняют руководитель и администратор."
    if new_status == S.CANCELLED and not is_admin(user):
        return "Отменить проект может только администратор."
    if new_status not in PROJECT_TRANSITIONS.get(project.status, set()):
        return (
            f"Нельзя перевести проект из «{project.get_status_display()}» "
            f"в «{S(new_status).label}»."
        )
    if new_status == S.DONE and not project.is_verified:
        return "Завершить проект можно только после отметки «Проверено»."
    return None


def allowed_project_statuses(user, project):
    """Куда пользователь может перевести проект сейчас (для кнопок)."""
    return [s for s in S if s != project.status and project_status_error(user, project, s) is None]


def change_project_status(user, project, new_status):
    with transaction.atomic():
        project = Project.objects.select_for_update().get(pk=project.pk)
        if not is_manager(user):
            raise PermissionDenied
        if new_status == S.CANCELLED and not is_admin(user):
            raise PermissionDenied
        error = project_status_error(user, project, new_status)
        if error:
            raise TransitionError(error)
        project.status = new_status
        project.save()
        if new_status == S.CANCELLED:
            project_cancelled.send(sender=Project, project=project, user=user)
    return project


# --- «Проверено» и «Вернуть в работу» -----------------------------------------


def can_review(user, project):
    return is_manager(user) and project.status in REVIEW_STATUSES


def verify_project(user, project):
    with transaction.atomic():
        project = Project.objects.select_for_update().get(pk=project.pk)
        if not is_manager(user):
            raise PermissionDenied
        if project.status not in REVIEW_STATUSES:
            raise TransitionError("«Проверено» ставят проекту в работе или на паузе.")
        if project.is_verified:
            raise TransitionError("Проект уже отмечен как проверенный.")
        project.is_verified = True
        project.verified_by = user
        project.verified_at = timezone.now()
        project.save()
    return project


def return_project(user, project, comment):
    """Вернуть проект в работу: комментарий обязателен, отметка «Проверено» снимается."""
    comment = (comment or "").strip()
    with transaction.atomic():
        project = Project.objects.select_for_update().get(pk=project.pk)
        if not is_manager(user):
            raise PermissionDenied
        if project.status not in REVIEW_STATUSES:
            raise TransitionError("Вернуть в работу можно только проект в работе или на паузе.")
        if not comment:
            raise TransitionError("Напишите, что нужно исправить.")
        project.is_verified = False
        project.verified_by = None
        project.verified_at = None
        project.status = S.IN_PROGRESS
        project.save()
        note = add_comment(project, user, comment, label=RETURN_LABEL)
        project_returned.send(sender=Project, project=project, user=user, comment=note)
    return project


# --- Статус этапа ------------------------------------------------------------


def stage_status_error(user, stage):
    """Почему пользователь не может менять статус этого этапа (None — может)."""
    project = stage.project
    if stage.is_removed:
        return "Этап удалён."
    if project.is_closed:
        return "Проект завершён или отменён — этапы не меняются."
    if is_manager(user):
        return None
    if user.is_authenticated and user.is_active and has_tasks_in_project(user, project):
        return None
    return "Статус этапа меняют руководители и сборщики, у которых есть задачи в этом проекте."


def can_change_stage(user, stage):
    return stage_status_error(user, stage) is None


def change_stage_status(user, stage, new_status):
    if new_status not in ProjectStage.Status.values:
        raise TransitionError("Нет такого статуса этапа.")
    with transaction.atomic():
        stage = ProjectStage.objects.select_for_update().select_related("project").get(pk=stage.pk)
        error = stage_status_error(user, stage)
        if error:
            # Нет прав — 403; права есть, но проект закрыт — понятное сообщение.
            if stage.project.is_closed or stage.is_removed:
                raise TransitionError(error)
            raise PermissionDenied
        if stage.status != new_status:
            stage.status = new_status
            stage.save()
    return stage


# --- Передача проекта при блокировке сотрудника ---------------------------------


@transaction.atomic
def transfer_project_manager(user, project, to):
    """Сменить ответственного руководителя проекта (со страницы блокировки)."""
    from .forms import manager_choices

    if not is_admin(user):
        raise PermissionDenied
    project = Project.objects.select_for_update().get(pk=project.pk)
    if project.is_closed:
        raise TransitionError("Проект уже закрыт.")
    if to.pk == project.manager_id or not manager_choices().filter(pk=to.pk).exists():
        raise TransitionError("Выберите другого активного руководителя.")
    project.manager = to
    project.save()
    return project
