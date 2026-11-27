"""Все изменения задач — только через этот модуль.

Страница спрашивает «что можно?» (для кнопок) и вызывает действие,
а действие ещё раз проверяет права и бросает PermissionDenied или TransitionError.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction

from apps.core.comments import add_comment
from apps.core.permissions import is_admin, is_manager
from apps.projects.forms import manager_choices
from apps.projects.services import TransitionError

from .models import Task
from .signals import task_assigned, task_returned, task_sent_to_review

T = Task.Status
OPEN_STATUSES = [s for s in T if s not in Task.CLOSED_STATUSES]

# --- Таблица переходов ---------------------------------------------------------

# Исполнитель — только в своей задаче. Из «На проверке» задачу двигает руководитель.
ASSIGNEE_TRANSITIONS = {
    T.NEW: {T.IN_PROGRESS, T.POSTPONED},
    T.IN_PROGRESS: {T.REVIEW, T.POSTPONED},
    T.POSTPONED: {T.IN_PROGRESS},
    T.REVIEW: set(),
    T.DONE: set(),
    T.CANCELLED: set(),
}

# Руководитель и администратор — любой переход из открытого статуса.
# Из «Готово» и «Отменена» задача не возвращается.
MANAGER_TRANSITIONS = {
    **{s: set(T) - {s} for s in OPEN_STATUSES},
    T.DONE: set(),
    T.CANCELLED: set(),
}

# «Вернуть в работу» — этот переход требует комментарий.
RETURN_TRANSITION = (T.REVIEW, T.IN_PROGRESS)
RETURN_LABEL = "Возврат в работу"


def is_assignee(user, task):
    return user.is_authenticated and user.is_active and task.assignees.filter(pk=user.pk).exists()


def allowed_transitions(user, task):
    """Статусы, в которые этот пользователь может перевести задачу (по порядку списка статусов)."""
    allowed = set()
    if is_manager(user):
        allowed |= MANAGER_TRANSITIONS[task.status]
    if is_assignee(user, task):
        allowed |= ASSIGNEE_TRANSITIONS[task.status]
    return [s for s in T if s in allowed]


def is_return(old, new):
    return (old, new) == RETURN_TRANSITION


@transaction.atomic
def change_status(user, task, new_status, comment=""):
    if new_status not in T.values:
        raise TransitionError("Нет такого статуса задачи.")
    task = Task.objects.select_for_update().get(pk=task.pk)
    old = task.status
    if task.is_closed:
        raise TransitionError("Задача закрыта — статус больше не меняется.")
    if new_status not in allowed_transitions(user, task):
        if new_status == old or new_status not in MANAGER_TRANSITIONS[old]:
            raise TransitionError("Такой переход невозможен.")
        raise PermissionDenied
    comment = (comment or "").strip()
    if is_return(old, new_status) and not comment:
        raise TransitionError("Напишите, что нужно исправить.")

    task.status = new_status
    task.save()
    if is_return(old, new_status):
        add_comment(task, user, comment, label=RETURN_LABEL)
        task_returned.send(sender=Task, task=task, user=user, comment=comment)
    elif new_status == T.REVIEW:
        task_sent_to_review.send(sender=Task, task=task, user=user)
    return task


# --- Создание и правка -----------------------------------------------------------


def _validate(task, assignees, old_project_id=None):
    """Серверные проверки, которые не зависят от формы."""
    if not assignees:
        raise ValidationError({"assignees": "Выберите хотя бы одного исполнителя."})
    if any(not u.is_active for u in assignees):
        raise ValidationError({"assignees": "Заблокированного сотрудника нельзя назначить исполнителем."})
    if task.project_id and task.project_id != old_project_id and task.project.is_closed:
        raise ValidationError({"project": "В завершённый или отменённый проект задачу добавить нельзя."})
    if task.project_id:
        task.manager = None  # руководитель берётся из проекта
    elif task.manager_id and not manager_choices().filter(pk=task.manager_id).exists():
        raise ValidationError({"manager": "Ответственным может быть только активный руководитель."})
    task.full_clean(exclude=["created_by"])


@transaction.atomic
def create_task(user, task, assignees):
    if not is_manager(user):
        raise PermissionDenied
    assignees = list(assignees)
    _validate(task, assignees)
    task.status = T.NEW
    task.created_by = user
    task.save()
    task.assignees.set(assignees)
    task_assigned.send(sender=Task, task=task, users=assignees, user=user)
    return task


@transaction.atomic
def update_task(user, task, assignees):
    if not is_manager(user):
        raise PermissionDenied
    old = Task.objects.select_for_update().get(pk=task.pk)
    if old.is_closed:
        raise TransitionError("Закрытая задача не меняется.")
    assignees = list(assignees)
    _validate(task, assignees, old_project_id=old.project_id)
    task.status = old.status  # статус меняется только кнопками
    task.save()
    before = set(old.assignees.values_list("pk", flat=True))
    task.assignees.set(assignees)
    added = [u for u in assignees if u.pk not in before]
    if added:
        task_assigned.send(sender=Task, task=task, users=added, user=user)
    return task


# --- Передача дел при блокировке ------------------------------------------------


def _handover_check(user, task):
    if not is_admin(user):
        raise PermissionDenied
    if task.is_closed:
        raise TransitionError("Задача уже закрыта.")


@transaction.atomic
def remove_assignee(user, task, person):
    """Убрать сотрудника из исполнителей (если исполнителей больше одного)."""
    task = Task.objects.select_for_update().get(pk=task.pk)
    _handover_check(user, task)
    if not task.assignees.filter(pk=person.pk).exists():
        raise TransitionError("Сотрудник не исполнитель этой задачи.")
    if task.assignees.count() < 2:
        raise TransitionError("Это единственный исполнитель — передайте задачу другому человеку.")
    task.assignees.remove(person)
    return task


@transaction.atomic
def transfer_assignee(user, task, person, to):
    """Заменить исполнителя person на to."""
    task = Task.objects.select_for_update().get(pk=task.pk)
    _handover_check(user, task)
    if not task.assignees.filter(pk=person.pk).exists():
        raise TransitionError("Сотрудник не исполнитель этой задачи.")
    if not to.is_active or to.pk == person.pk:
        raise TransitionError("Выберите другого, не заблокированного сотрудника.")
    already = task.assignees.filter(pk=to.pk).exists()
    task.assignees.remove(person)
    if not already:
        task.assignees.add(to)
        task_assigned.send(sender=Task, task=task, users=[to], user=user)
    return task


@transaction.atomic
def transfer_task_manager(user, task, to):
    """Сменить ответственного руководителя у задачи без проекта."""
    task = Task.objects.select_for_update().get(pk=task.pk)
    _handover_check(user, task)
    if task.project_id:
        raise TransitionError("У задачи с проектом руководитель берётся из проекта — передайте проект.")
    if to.pk == task.manager_id or not manager_choices().filter(pk=to.pk).exists():
        raise TransitionError("Выберите другого активного руководителя.")
    task.manager = to
    task.save()
    return task


# --- Отмена проекта -------------------------------------------------------------


def cancel_project_tasks(sender, project, user, **kwargs):
    """Обработчик сигнала project_cancelled: открытые задачи проекта → «Отменена»."""
    for task in Task.objects.select_for_update().filter(project=project).open():
        task.status = T.CANCELLED
        task.save()
