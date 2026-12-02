from datetime import timedelta

from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.core.models import Comment
from apps.core.offboarding import get_tails
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER
from apps.projects import services as project_services
from apps.projects.models import Project
from apps.projects.services import TransitionError

from . import services
from .models import Task
from .signals import task_assigned, task_commented, task_returned, task_sent_to_review

PASSWORD = "Test-pass-2026!"
T = Task.Status
TODAY = timezone.localdate


def make_user(username, roles=(), **fields):
    user = User.objects.create_user(username, password=PASSWORD, **fields)
    user.groups.set(Group.objects.filter(name__in=roles))
    return user


class TasksTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.manager = make_user("manager", [MANAGER])
        cls.assembler = make_user("assembler", [ASSEMBLER])
        cls.other = make_user("other", [ASSEMBLER])
        cls.project = cls.new_project("Проект А")
        cls.project_b = cls.new_project("Проект Б")

    @classmethod
    def new_project(cls, name):
        project = Project(name=name, deadline=TODAY() + timedelta(days=30), manager=cls.manager)
        return project_services.create_project(project, cls.manager)

    def new_task(self, status=T.NEW, assignees=None, project="default", **fields):
        project = self.project if project == "default" else project
        data = {"title": "Задача", "deadline": TODAY() + timedelta(days=5), "project": project}
        if project is None:
            data["manager"] = self.manager
        data.update(fields)
        task = services.create_task(self.manager, Task(**data), assignees or [self.assembler])
        if status != T.NEW:
            Task.objects.filter(pk=task.pk).update(status=status)
            task.refresh_from_db()
        return task

    def catch(self, signal):
        calls = []

        def handler(sender, **kwargs):
            calls.append(kwargs)

        signal.connect(handler)
        self.addCleanup(signal.disconnect, handler)
        return calls


# --- Матрица «роль × переход» -----------------------------------------------------

# Что разрешено исполнителю — выписано прямо из ТЗ, независимо от кода.
ASSIGNEE_ALLOWED = {
    (T.NEW, T.IN_PROGRESS),
    (T.POSTPONED, T.IN_PROGRESS),
    (T.IN_PROGRESS, T.REVIEW),
    (T.NEW, T.POSTPONED),
    (T.IN_PROGRESS, T.POSTPONED),
}
CLOSED = {T.DONE, T.CANCELLED}


def manager_allowed(old, new):
    return old not in CLOSED and old != new


class TransitionMatrixTests(TasksTestCase):
    def check(self, actor, expected, assignees=None):
        for old in T:
            for new in T:
                with self.subTest(actor=actor.username, old=old.value, new=new.value):
                    task = self.new_task(old, assignees=assignees)
                    allowed = expected(old, new)
                    self.assertEqual(new in services.allowed_transitions(actor, task), allowed)
                    if allowed:
                        services.change_status(actor, task, new, comment="Поправить пайку")
                        task.refresh_from_db()
                        self.assertEqual(task.status, new)
                    else:
                        with self.assertRaises((PermissionDenied, TransitionError)):
                            services.change_status(actor, task, new, comment="Поправить пайку")
                        task.refresh_from_db()
                        self.assertEqual(task.status, old)

    def test_assignee(self):
        self.check(self.assembler, lambda old, new: (old, new) in ASSIGNEE_ALLOWED)

    def test_assembler_not_assignee_changes_nothing(self):
        self.check(self.other, lambda old, new: False)

    def test_manager(self):
        self.check(self.manager, manager_allowed)

    def test_admin(self):
        self.check(self.admin, manager_allowed)

    def test_manager_and_assembler_in_own_task_has_manager_rights(self):
        both = make_user("both", [MANAGER, ASSEMBLER])
        self.check(both, manager_allowed, assignees=[both])

    def test_blocked_assignee_changes_nothing(self):
        task = self.new_task(T.NEW)
        User.objects.filter(pk=self.assembler.pk).update(is_active=False)
        self.assembler.refresh_from_db()
        self.assertEqual(services.allowed_transitions(self.assembler, task), [])


class TransitionRulesTests(TasksTestCase):
    def test_return_requires_comment(self):
        task = self.new_task(T.REVIEW)
        with self.assertRaises(TransitionError):
            services.change_status(self.manager, task, T.IN_PROGRESS, comment="   ")
        task.refresh_from_db()
        self.assertEqual(task.status, T.REVIEW)

    def test_return_saves_comment_and_sends_signal(self):
        calls = self.catch(task_returned)
        task = self.new_task(T.REVIEW)
        services.change_status(self.manager, task, T.IN_PROGRESS, comment="Перепаять разъём")
        comment = Comment.objects.get(object_id=task.pk, label=services.RETURN_LABEL)
        self.assertEqual(comment.text, "Перепаять разъём")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["comment"], "Перепаять разъём")

    def test_review_signal(self):
        calls = self.catch(task_sent_to_review)
        task = self.new_task(T.IN_PROGRESS)
        services.change_status(self.assembler, task, T.REVIEW)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["task"].pk, task.pk)

    def test_unknown_status(self):
        with self.assertRaises(TransitionError):
            services.change_status(self.manager, self.new_task(), "lost")


# --- Страницы и права ------------------------------------------------------------


class PermissionPageTests(TasksTestCase):
    def form_data(self, **extra):
        data = {
            "title": "Новая",
            "project": self.project.pk,
            "deadline": (TODAY() + timedelta(days=3)).isoformat(),
            "assignees": [self.assembler.pk],
        }
        data.update(extra)
        return data

    def test_assembler_cannot_create_task(self):
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get(reverse("task_create")).status_code, 403)
        self.assertEqual(self.client.post(reverse("task_create"), self.form_data()).status_code, 403)
        self.assertFalse(Task.objects.exists())
        with self.assertRaises(PermissionDenied):
            services.create_task(self.assembler, Task(title="x", deadline=TODAY(), project=self.project), [self.assembler])

    def test_assembler_cannot_edit_task(self):
        task = self.new_task()
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get(reverse("task_edit", args=[task.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("task_edit", args=[task.pk]), self.form_data()).status_code, 403)
        self.assertEqual(self.client.get(reverse("task_stage_options")).status_code, 403)

    def test_assembler_cannot_change_foreign_task(self):
        task = self.new_task(T.NEW, assignees=[self.other])
        self.client.force_login(self.assembler)
        response = self.client.post(reverse("task_status", args=[task.pk]), {"status": T.IN_PROGRESS})
        self.assertEqual(response.status_code, 403)
        task.refresh_from_db()
        self.assertEqual(task.status, T.NEW)

    def test_assembler_changes_own_task(self):
        task = self.new_task(T.NEW)
        self.client.force_login(self.assembler)
        self.client.post(reverse("task_status", args=[task.pk]), {"status": T.IN_PROGRESS})
        task.refresh_from_db()
        self.assertEqual(task.status, T.IN_PROGRESS)

    def test_assembler_cannot_mark_done_via_url(self):
        task = self.new_task(T.REVIEW)
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.post(reverse("task_status", args=[task.pk]), {"status": T.DONE}).status_code, 403)
        self.assertEqual(self.client.get(reverse("task_return", args=[task.pk])).status_code, 403)

    def test_detail_shows_only_allowed_buttons(self):
        task = self.new_task(T.IN_PROGRESS)
        self.client.force_login(self.assembler)
        page = self.client.get(task.get_absolute_url()).content.decode()
        self.assertIn('value="review"', page)
        self.assertIn('value="postponed"', page)
        self.assertNotIn('value="done"', page)
        self.assertNotIn('value="cancelled"', page)
        self.assertNotIn("Изменить", page)
        self.client.force_login(self.other)
        page = self.client.get(task.get_absolute_url()).content.decode()
        self.assertNotIn(reverse("task_status", args=[task.pk]), page)

    def test_return_button_goes_to_comment_page(self):
        task = self.new_task(T.REVIEW)
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(task.get_absolute_url()), "Вернуть в работу")
        response = self.client.post(reverse("task_status", args=[task.pk]), {"status": T.IN_PROGRESS})
        self.assertRedirects(response, reverse("task_return", args=[task.pk]))
        page = self.client.post(reverse("task_return", args=[task.pk]), {"comment": ""})
        self.assertEqual(page.status_code, 200)
        task.refresh_from_db()
        self.assertEqual(task.status, T.REVIEW)
        self.client.post(reverse("task_return", args=[task.pk]), {"comment": "Не работает прошивка"})
        task.refresh_from_db()
        self.assertEqual(task.status, T.IN_PROGRESS)

    def test_manager_creates_task_with_several_assignees(self):
        calls = self.catch(task_assigned)
        self.client.force_login(self.manager)
        stage = self.project.active_stages().first()
        response = self.client.post(
            reverse("task_create"), self.form_data(stage=stage.pk, assignees=[self.assembler.pk, self.other.pk])
        )
        task = Task.objects.get()
        self.assertRedirects(response, task.get_absolute_url())
        self.assertEqual(set(task.assignees.all()), {self.assembler, self.other})
        self.assertEqual(task.responsible_manager, self.manager)
        self.assertIsNone(task.manager)
        self.assertEqual(task.created_by, self.manager)
        self.assertEqual(len(calls), 1)

    def test_edit_signals_only_new_assignees(self):
        task = self.new_task(assignees=[self.assembler])
        calls = self.catch(task_assigned)
        self.client.force_login(self.manager)
        self.client.post(reverse("task_edit", args=[task.pk]), self.form_data(assignees=[self.assembler.pk, self.other.pk]))
        self.assertEqual([u.pk for u in calls[0]["users"]], [self.other.pk])

    def test_blocked_user_not_offered_and_rejected(self):
        blocked = make_user("blocked", [ASSEMBLER], is_active=False)
        self.client.force_login(self.manager)
        self.assertNotContains(self.client.get(reverse("task_create")), "blocked")
        self.client.post(reverse("task_create"), self.form_data(assignees=[blocked.pk]))
        self.assertFalse(Task.objects.exists())

    def test_task_without_project_requires_manager(self):
        self.client.force_login(self.manager)
        page = self.client.post(reverse("task_create"), self.form_data(project=""))
        self.assertEqual(page.status_code, 200)
        self.assertFalse(Task.objects.exists())
        self.client.post(reverse("task_create"), self.form_data(project="", manager=self.admin.pk))
        task = Task.objects.get()
        self.assertEqual(task.responsible_manager, self.admin)

    def test_assembler_cannot_be_task_manager(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("task_create"), self.form_data(project="", manager=self.assembler.pk))
        self.assertFalse(Task.objects.exists())


class StageAndProjectTests(TasksTestCase):
    def test_stage_from_other_project_rejected_by_form(self):
        foreign_stage = self.project_b.active_stages().first()
        self.client.force_login(self.manager)
        page = self.client.post(
            reverse("task_create"),
            {
                "title": "Чужой этап",
                "project": self.project.pk,
                "stage": foreign_stage.pk,
                "deadline": TODAY().isoformat(),
                "assignees": [self.assembler.pk],
            },
        )
        self.assertEqual(page.status_code, 200)
        self.assertFalse(Task.objects.exists())

    def test_stage_from_other_project_rejected_by_service(self):
        task = Task(title="x", deadline=TODAY(), project=self.project, stage=self.project_b.active_stages().first())
        with self.assertRaises(ValidationError):
            services.create_task(self.manager, task, [self.assembler])
        self.assertFalse(Task.objects.exists())

    def test_stage_options_only_from_project(self):
        self.client.force_login(self.manager)
        page = self.client.get(reverse("task_stage_options"), {"project": self.project.pk}).content.decode()
        for stage in self.project.active_stages():
            self.assertIn(f'value="{stage.pk}"', page)
        for stage in self.project_b.active_stages():
            self.assertNotIn(f'value="{stage.pk}"', page)

    def test_closed_project_rejected(self):
        for status in (Project.Status.DONE, Project.Status.CANCELLED):
            with self.subTest(status=status):
                Project.objects.filter(pk=self.project_b.pk).update(status=status)
                self.project_b.refresh_from_db()
                with self.assertRaises(ValidationError):
                    services.create_task(self.manager, Task(title="x", deadline=TODAY(), project=self.project_b), [self.assembler])
                self.client.force_login(self.manager)
                self.assertRedirects(
                    self.client.get(reverse("task_create") + f"?project={self.project_b.pk}"), self.project_b.get_absolute_url()
                )
        self.assertFalse(Task.objects.exists())

    def test_project_page_shows_tasks_and_button(self):
        self.new_task(title="Пайка платы", stage=self.project.active_stages().first())
        self.client.force_login(self.manager)
        page = self.client.get(self.project.get_absolute_url())
        self.assertContains(page, "Пайка платы")
        self.assertContains(page, f"{reverse('task_create')}?project={self.project.pk}")
        self.client.force_login(self.assembler)
        self.assertNotContains(self.client.get(self.project.get_absolute_url()), "+ Задача по этому проекту")

    def test_project_cancel_cancels_open_tasks(self):
        open_task = self.new_task(T.IN_PROGRESS)
        done_task = self.new_task(T.DONE)
        project_services.change_project_status(self.admin, self.project, Project.Status.CANCELLED)
        open_task.refresh_from_db()
        done_task.refresh_from_db()
        self.assertEqual(open_task.status, T.CANCELLED)
        self.assertEqual(done_task.status, T.DONE)

    def test_has_tasks_in_project(self):
        self.assertFalse(project_services.has_tasks_in_project(self.assembler, self.project))
        task = self.new_task()
        self.assertTrue(project_services.has_tasks_in_project(self.assembler, self.project))
        self.assertFalse(project_services.has_tasks_in_project(self.other, self.project))
        self.assertFalse(project_services.has_tasks_in_project(self.assembler, self.project_b))
        Task.objects.filter(pk=task.pk).update(status=T.CANCELLED)
        self.assertFalse(project_services.has_tasks_in_project(self.assembler, self.project))

    def test_assignee_can_change_stage(self):
        stage = self.project.active_stages().first()
        self.assertFalse(project_services.can_change_stage(self.assembler, stage))
        self.new_task()
        self.assertTrue(project_services.can_change_stage(self.assembler, stage))

    def test_open_tasks_for_stage(self):
        stage = self.project.active_stages().first()
        open_task = self.new_task(stage=stage)
        self.new_task(T.DONE, stage=stage)
        self.new_task()  # без этапа
        self.assertEqual(project_services.open_tasks_for_stage(stage), [open_task])


# --- Просрочка и список ------------------------------------------------------------


class OverdueAndListTests(TasksTestCase):
    def test_overdue_rule(self):
        yesterday, today = TODAY() - timedelta(days=1), TODAY()
        cases = [
            (yesterday, T.NEW, True),
            (yesterday, T.IN_PROGRESS, True),
            (yesterday, T.REVIEW, True),
            (yesterday, T.POSTPONED, True),
            (yesterday, T.DONE, False),
            (yesterday, T.CANCELLED, False),
            (today, T.NEW, False),
            (today + timedelta(days=1), T.NEW, False),
        ]
        for deadline, status, expected in cases:
            with self.subTest(deadline=deadline, status=status):
                task = self.new_task(status, deadline=deadline)
                self.assertEqual(task.is_overdue, expected)
                self.assertEqual(Task.objects.overdue().filter(pk=task.pk).exists(), expected)

    def test_list_overdue_marked_and_first(self):
        later = self.new_task(title="Позже", deadline=TODAY() + timedelta(days=9))
        late = self.new_task(title="Опоздали", deadline=TODAY() - timedelta(days=3))
        self.client.force_login(self.manager)
        response = self.client.get(reverse("tasks"))
        self.assertContains(response, "Просрочена")
        self.assertEqual(list(response.context["tasks"]), [late, later])

    def test_closed_hidden_until_status_filter(self):
        self.new_task(title="Открытая")
        self.new_task(T.DONE, title="Сделанная")
        self.client.force_login(self.manager)
        page = self.client.get(reverse("tasks"))
        self.assertContains(page, "Открытая")
        self.assertNotContains(page, "Сделанная")
        page = self.client.get(reverse("tasks"), {"status": T.DONE})
        self.assertContains(page, "Сделанная")
        self.assertNotContains(page, "Открытая")

    def test_assembler_sees_own_by_default(self):
        self.new_task(title="Моя", assignees=[self.assembler])
        self.new_task(title="Чужая", assignees=[self.other])
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("tasks"))
        self.assertContains(page, "Моя")
        self.assertNotContains(page, "Чужая")
        self.assertNotContains(page, "+ Новая задача")
        self.assertContains(self.client.get(reverse("tasks"), {"scope": "all"}), "Чужая")
        # Руководителю по умолчанию — все.
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse("tasks")), "Чужая")

    def test_filters(self):
        self.new_task(title="Проектная", assignees=[self.other])
        self.new_task(title="Стеллаж", project=None)
        self.new_task(title="Просроченная", deadline=TODAY() - timedelta(days=1))
        self.client.force_login(self.manager)
        url = reverse("tasks")
        page = self.client.get(url, {"project": "none"})
        self.assertContains(page, "Стеллаж")
        self.assertNotContains(page, "Проектная")
        page = self.client.get(url, {"assignee": self.other.pk})
        self.assertContains(page, "Проектная")
        self.assertNotContains(page, "Просроченная")
        page = self.client.get(url, {"overdue": "on"})
        self.assertEqual([t.title for t in page.context["tasks"]], ["Просроченная"])

    def test_task_list_has_own_address(self):
        # Главная (/) теперь своя страница (apps/home), список задач — по /tasks/.
        self.client.force_login(self.assembler)
        response = self.client.get(reverse("tasks"))
        self.assertTemplateUsed(response, "tasks/task_list.html")


# --- Комментарии ------------------------------------------------------------------


class CommentTests(TasksTestCase):
    def test_assembler_comments_task_and_signal_sent(self):
        calls = self.catch(task_commented)
        task = self.new_task()
        self.client.force_login(self.other)
        self.client.post(reverse("comment_add", args=["tasks.task", task.pk]), {"text": "Нет припоя"})
        comment = Comment.objects.get(object_id=task.pk)
        self.assertEqual(comment.created_by, self.other)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["task"].pk, task.pk)
        self.assertContains(self.client.get(task.get_absolute_url()), "Нет припоя")

    def test_project_comment_does_not_send_task_signal(self):
        calls = self.catch(task_commented)
        self.client.force_login(self.other)
        self.client.post(reverse("comment_add", args=["projects.project", self.project.pk]), {"text": "Привет"})
        self.assertEqual(calls, [])


# --- Хвосты и передача дел -------------------------------------------------------


class OffboardingTests(TasksTestCase):
    def tail_titles(self, user):
        return [t.title for t in get_tails(user)]

    def test_unfinished_tasks_tail(self):
        self.assertNotIn("Незавершённые задачи", self.tail_titles(self.assembler))
        task = self.new_task(T.POSTPONED)
        self.assertIn("Незавершённые задачи", self.tail_titles(self.assembler))
        Task.objects.filter(pk=task.pk).update(status=T.DONE)
        self.assertNotIn("Незавершённые задачи", self.tail_titles(self.assembler))

    def test_shared_task_offers_remove_single_offers_transfer(self):
        shared = self.new_task(title="Общая", assignees=[self.assembler, self.other])
        single = self.new_task(title="Одна", assignees=[self.assembler])
        self.client.force_login(self.admin)
        page = self.client.get(reverse("user_block", args=[self.assembler.pk])).content.decode()
        self.assertIn(reverse("task_handover_remove", args=[shared.pk, self.assembler.pk]), page)
        self.assertIn(reverse("task_handover_assignee", args=[single.pk, self.assembler.pk]), page)
        self.assertNotIn(reverse("task_handover_assignee", args=[shared.pk, self.assembler.pk]), page)

        self.client.post(reverse("task_handover_remove", args=[shared.pk, self.assembler.pk]))
        self.assertEqual(list(shared.assignees.all()), [self.other])
        calls = self.catch(task_assigned)
        response = self.client.post(
            reverse("task_handover_assignee", args=[single.pk, self.assembler.pk]), {"to": self.other.pk}
        )
        self.assertRedirects(response, reverse("user_block", args=[self.assembler.pk]))
        self.assertEqual(list(single.assignees.all()), [self.other])
        self.assertEqual(len(calls), 1)
        self.assertNotIn("Незавершённые задачи", self.tail_titles(self.assembler))

    def test_cannot_remove_last_assignee(self):
        task = self.new_task(assignees=[self.assembler])
        with self.assertRaises(TransitionError):
            services.remove_assignee(self.admin, task, self.assembler)
        self.assertEqual(list(task.assignees.all()), [self.assembler])

    def test_managed_task_and_project_transfer(self):
        task = self.new_task(project=None, manager=self.manager)
        titles = self.tail_titles(self.manager)
        self.assertIn("Задачи без проекта, где он ответственный руководитель", titles)
        self.assertIn("Проекты, где он ответственный руководитель", titles)
        self.client.force_login(self.admin)
        self.client.post(reverse("task_handover_manager", args=[task.pk, self.manager.pk]), {"to": self.admin.pk})
        for project in (self.project, self.project_b):
            self.client.post(reverse("project_handover", args=[project.pk, self.manager.pk]), {"to": self.admin.pk})
        task.refresh_from_db()
        self.assertEqual(task.manager, self.admin)
        self.assertEqual(Project.objects.filter(manager=self.admin).count(), 2)
        self.assertEqual(get_tails(self.manager), [])

    def test_transfer_manager_only_to_manager(self):
        task = self.new_task(project=None, manager=self.manager)
        with self.assertRaises(TransitionError):
            services.transfer_task_manager(self.admin, task, self.assembler)
        with self.assertRaises(TransitionError):
            project_services.transfer_project_manager(self.admin, self.project, self.assembler)

    def test_handover_admin_only(self):
        task = self.new_task(project=None, manager=self.manager)
        urls = [
            reverse("task_handover_remove", args=[task.pk, self.assembler.pk]),
            reverse("task_handover_assignee", args=[task.pk, self.assembler.pk]),
            reverse("task_handover_manager", args=[task.pk, self.manager.pk]),
            reverse("project_handover", args=[self.project.pk, self.manager.pk]),
        ]
        for user in (self.manager, self.assembler):
            self.client.force_login(user)
            for url in urls:
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(self.client.post(url, {"to": self.other.pk}).status_code, 403)
        self.assertEqual(list(task.assignees.all()), [self.assembler])
