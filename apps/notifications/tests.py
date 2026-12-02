"""Уведомления: кто что получает (таблица из ТЗ, раздел 8) и что чужие не видны."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Item, Section
from apps.core.models import PortalSettings
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER
from apps.projects import services as project_services
from apps.projects.models import Project
from apps.stock import services as stock_services
from apps.tasks import services as task_services
from apps.tasks.models import Task

from . import services
from .models import Notification

PASSWORD = "Test-pass-2026!"
K = Notification.Kind
T = Task.Status


def make_user(username, roles=(), **fields):
    user = User.objects.create_user(username, password=PASSWORD, **fields)
    user.groups.set(Group.objects.filter(name__in=roles))
    return user


class NotifyTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.manager = make_user("manager", [MANAGER])
        cls.manager2 = make_user("manager2", [MANAGER])
        cls.assembler = make_user("assembler", [ASSEMBLER])
        cls.other = make_user("other", [ASSEMBLER])
        cls.project = project_services.create_project(
            Project(name="Проект А", deadline=timezone.localdate() + timedelta(days=30), manager=cls.manager), cls.manager
        )

    def new_task(self, assignees=None, by=None, **fields):
        data = {"title": "Пайка платы", "deadline": timezone.localdate() + timedelta(days=5), "project": self.project}
        data.update(fields)
        return task_services.create_task(by or self.manager, Task(**data), assignees or [self.assembler])

    def got(self, user, kind=None):
        qs = Notification.objects.filter(recipient=user)
        if kind:
            qs = qs.filter(kind=kind)
        return list(qs)


# --- Кто получает -------------------------------------------------------------------


class TaskEventTests(NotifyTestCase):
    def test_assigned_goes_to_assignees_not_to_author(self):
        task = self.new_task([self.assembler, self.other, self.manager])
        for user in (self.assembler, self.other):
            [n] = self.got(user, K.TASK_ASSIGNED)
            self.assertIn("Пайка платы", n.text)
            self.assertEqual(n.url, task.get_absolute_url())
            self.assertEqual(n.created_by, self.manager)
        self.assertEqual(self.got(self.manager), [])  # себе не приходит

    def test_only_new_assignees_on_edit(self):
        task = self.new_task([self.assembler])
        task_services.update_task(self.manager, task, [self.assembler, self.other])
        self.assertEqual(len(self.got(self.assembler, K.TASK_ASSIGNED)), 1)
        self.assertEqual(len(self.got(self.other, K.TASK_ASSIGNED)), 1)

    def test_blocked_user_gets_nothing(self):
        services.notify([self.other], K.TASK_ASSIGNED, "текст", "/")
        User.objects.filter(pk=self.other.pk).update(is_active=False)
        self.other.refresh_from_db()
        services.notify([self.other], K.TASK_ASSIGNED, "текст", "/")
        self.assertEqual(len(self.got(self.other)), 1)

    def test_review_goes_to_responsible_manager(self):
        task = self.new_task()
        task_services.change_status(self.assembler, task, T.IN_PROGRESS)
        task_services.change_status(self.assembler, task, T.REVIEW)
        self.assertEqual(len(self.got(self.manager, K.TASK_REVIEW)), 1)
        self.assertEqual(self.got(self.manager2), [])
        self.assertEqual(self.got(self.admin), [])

    def test_review_of_task_without_project_goes_to_its_manager(self):
        task = self.new_task(project=None, manager=self.manager2)
        task_services.change_status(self.assembler, task, T.IN_PROGRESS)
        task_services.change_status(self.assembler, task, T.REVIEW)
        self.assertEqual(len(self.got(self.manager2, K.TASK_REVIEW)), 1)
        self.assertEqual(self.got(self.manager), [])

    def test_returned_goes_to_assignees(self):
        task = self.new_task([self.assembler, self.other])
        Task.objects.filter(pk=task.pk).update(status=T.REVIEW)
        task_services.change_status(self.manager, task, T.IN_PROGRESS, comment="Перепаять R5")
        for user in (self.assembler, self.other):
            [n] = self.got(user, K.TASK_RETURNED)
            self.assertIn("Перепаять R5", n.text)

    def test_comment_goes_to_assignees_and_manager_but_not_author(self):
        task = self.new_task([self.assembler, self.other])
        self.client.force_login(self.assembler)
        self.client.post(reverse("comment_add", args=["tasks.task", task.pk]), {"text": "Нет припоя"})
        self.assertEqual(self.got(self.assembler, K.TASK_COMMENT), [])
        self.assertEqual(len(self.got(self.other, K.TASK_COMMENT)), 1)
        [n] = self.got(self.manager, K.TASK_COMMENT)
        self.assertIn("Нет припоя", n.text)
        self.assertEqual(self.got(self.manager2), [])

    def test_manager_comment_not_sent_to_himself(self):
        task = self.new_task([self.assembler])
        self.client.force_login(self.manager)
        self.client.post(reverse("comment_add", args=["tasks.task", task.pk]), {"text": "Проверьте"})
        self.assertEqual(self.got(self.manager, K.TASK_COMMENT), [])
        self.assertEqual(len(self.got(self.assembler, K.TASK_COMMENT)), 1)

    def test_project_comment_does_not_notify(self):
        self.client.force_login(self.assembler)
        self.client.post(reverse("comment_add", args=["projects.project", self.project.pk]), {"text": "Привет"})
        self.assertEqual(Notification.objects.count(), 0)


class ProjectEventTests(NotifyTestCase):
    def test_returned_project_goes_to_its_manager(self):
        Project.objects.filter(pk=self.project.pk).update(status=Project.Status.IN_PROGRESS)
        project_services.return_project(self.admin, self.project, "Нет фото упаковки")
        [n] = self.got(self.manager, K.PROJECT_RETURNED)
        self.assertIn("Нет фото упаковки", n.text)
        self.assertEqual(n.url, self.project.get_absolute_url())


class StockEventTests(NotifyTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.item = Item.objects.create(section=Section.COMPONENTS, name="Резистор 10 кОм", min_stock=5)
        cls.cell = stock_services.create_location(cls.manager, "Стеллаж 1")

    def new_box(self, quantity=10):
        return stock_services.receive_new_box(self.manager, self.item, self.cell, quantity)

    def test_writeoff_goes_to_responsible_manager(self):
        box = self.new_box()
        task = self.new_task([self.assembler])
        stock_services.issue_to_task(self.assembler, box, task, 2)
        [n] = self.got(self.manager, K.WRITEOFF)
        self.assertIn("Резистор 10 кОм", n.text)
        self.assertEqual(n.url, reverse("stock_confirmations"))
        self.assertEqual(self.got(self.manager2, K.WRITEOFF), [])

    def test_manager_writeoff_needs_no_confirmation(self):
        box = self.new_box()
        task = self.new_task([self.assembler])
        stock_services.issue_to_task(self.manager2, box, task, 2)
        self.assertEqual(Notification.objects.filter(kind=K.WRITEOFF).count(), 0)

    def test_discrepancy_goes_to_admins(self):
        superuser = User.objects.create_superuser("root", password=PASSWORD)
        box = self.new_box()
        stock_services.report_discrepancy(self.assembler, box, 7, "не хватает")
        self.assertEqual(len(self.got(self.admin, K.DISCREPANCY)), 1)
        self.assertEqual(len(self.got(superuser, K.DISCREPANCY)), 1)
        self.assertEqual(self.got(self.manager, K.DISCREPANCY), [])

    def test_low_stock_goes_to_warehouse_manager(self):
        settings = PortalSettings.load()
        settings.warehouse_manager = self.manager2
        settings.save()
        box = self.new_box(10)
        stock_services.write_off(self.manager, box, 6, "брак")  # 10 → 4, минимум 5
        [n] = self.got(self.manager2, K.STOCK_LOW)
        self.assertIn("осталось 4", n.text)
        self.assertEqual(self.got(self.admin, K.STOCK_LOW), [])

    def test_low_stock_without_warehouse_manager_goes_to_admins(self):
        box = self.new_box(10)
        stock_services.write_off(self.manager, box, 6, "брак")
        self.assertEqual(len(self.got(self.admin, K.STOCK_LOW)), 1)

    def test_notification_error_does_not_cancel_action(self):
        box = self.new_box(10)
        with mock.patch("apps.notifications.receivers.notify", side_effect=RuntimeError("сбой")), self.assertLogs(
            "apps.notifications.receivers", "ERROR"
        ):
            stock_services.write_off(self.manager, box, 6, "брак")
        box.refresh_from_db()
        self.assertEqual(box.quantity, 4)


# --- Страницы -----------------------------------------------------------------------


class PageTests(NotifyTestCase):
    def setUp(self):
        self.mine = services.notify([self.assembler], K.TASK_ASSIGNED, "Моё", "/tasks/", actor=self.manager)[0]
        self.foreign = services.notify([self.other], K.TASK_ASSIGNED, "Чужое", "/tasks/", actor=self.manager)[0]

    def test_list_shows_only_own(self):
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("notifications"))
        self.assertContains(page, "Моё")
        self.assertNotContains(page, "Чужое")

    def test_open_marks_read_and_redirects(self):
        self.client.force_login(self.assembler)
        response = self.client.get(reverse("notification_open", args=[self.mine.pk]))
        self.assertRedirects(response, "/tasks/", fetch_redirect_response=False)
        self.mine.refresh_from_db()
        self.assertTrue(self.mine.is_read)

    def test_foreign_notification_is_404(self):
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get(reverse("notification_open", args=[self.foreign.pk])).status_code, 404)
        self.foreign.refresh_from_db()
        self.assertFalse(self.foreign.is_read)

    def test_external_url_not_followed(self):
        bad = services.notify([self.assembler], K.TASK_ASSIGNED, "x", "https://evil.example/")[0]
        self.client.force_login(self.assembler)
        response = self.client.get(reverse("notification_open", args=[bad.pk]))
        self.assertRedirects(response, reverse("notifications"), fetch_redirect_response=False)

    def test_read_all_only_own_and_post_only(self):
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get(reverse("notifications_read_all")).status_code, 405)
        self.client.post(reverse("notifications_read_all"))
        self.assertEqual(services.unread_count(self.assembler), 0)
        self.assertEqual(services.unread_count(self.other), 1)

    def test_bell_counter_in_header(self):
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("tasks"))
        self.assertEqual(page.context["unread_notifications"], 1)
        self.assertContains(page, 'id="bell"')

    def test_bell_for_guest_is_empty(self):
        response = self.client.get(reverse("notifications_bell"))
        self.assertEqual(response.status_code, 204)

    def test_guest_redirected_to_login(self):
        response = self.client.get(reverse("notifications"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])
