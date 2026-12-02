"""Главная и поиск: каждый видит свои блоки и только разрешённое."""
from datetime import timedelta

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Item, Section
from apps.core.models import PortalSettings
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER
from apps.kb.models import Entry
from apps.projects import services as project_services
from apps.projects.models import Project
from apps.stock import services as stock_services
from apps.tasks import services as task_services
from apps.tasks.models import Task

PASSWORD = "Test-pass-2026!"
T = Task.Status
TODAY = timezone.localdate


def make_user(username, roles=()):
    user = User.objects.create_user(username, password=PASSWORD)
    user.groups.set(Group.objects.filter(name__in=roles))
    return user


class HomeTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.manager = make_user("manager", [MANAGER])
        cls.manager2 = make_user("manager2", [MANAGER])
        cls.assembler = make_user("assembler", [ASSEMBLER])
        cls.other = make_user("other", [ASSEMBLER])
        cls.project = project_services.create_project(
            Project(name="Усилитель УМ-3", deadline=TODAY() + timedelta(days=30), manager=cls.manager), cls.manager
        )

    def new_task(self, title, assignees, status=T.NEW, **fields):
        data = {"title": title, "deadline": TODAY() + timedelta(days=5), "project": self.project, **fields}
        task = task_services.create_task(self.manager, Task(**data), assignees)
        if status != T.NEW:
            Task.objects.filter(pk=task.pk).update(status=status)
        return task


class HomeTests(HomeTestCase):
    def test_home_is_own_page_and_menu_item(self):
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("home"))
        self.assertTemplateUsed(page, "home/home.html")
        self.assertEqual(page.context["menu_active"], "home")

    def test_my_tasks_overdue_first_and_only_mine_open(self):
        self.new_task("Позже", [self.assembler], deadline=TODAY() + timedelta(days=9))
        self.new_task("Просрочена", [self.assembler], deadline=TODAY() - timedelta(days=1))
        self.new_task("Чужая", [self.other])
        self.new_task("Готовая", [self.assembler], status=T.DONE)
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("home"))
        self.assertEqual([t.title for t in page.context["my_tasks"]], ["Просрочена", "Позже"])

    def test_assembler_sees_no_manager_blocks(self):
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("home"))
        for block in ("review", "my-projects", "stock-actions", "low-stock"):
            self.assertNotContains(page, f'data-block="{block}"')
        self.assertContains(page, 'data-block="my-tasks"')
        self.assertContains(page, 'data-block="notifications"')

    def test_manager_sees_only_own_review_and_projects(self):
        self.new_task("Ждёт проверки", [self.assembler], status=T.REVIEW)
        self.new_task("Чужая проверка", [self.assembler], status=T.REVIEW, project=None, manager=self.manager2)
        self.client.force_login(self.manager)
        page = self.client.get(reverse("home"))
        self.assertEqual([t.title for t in page.context["review_tasks"]], ["Ждёт проверки"])
        self.assertEqual(page.context["my_projects"], [self.project])
        self.client.force_login(self.manager2)
        page = self.client.get(reverse("home"))
        self.assertEqual([t.title for t in page.context["review_tasks"]], ["Чужая проверка"])
        self.assertEqual(page.context["my_projects"], [])

    def test_admin_sees_all_review_and_discrepancies(self):
        self.new_task("Ждёт проверки", [self.assembler], status=T.REVIEW)
        self.client.force_login(self.admin)
        page = self.client.get(reverse("home"))
        self.assertEqual(page.context["review_count"], 1)
        self.assertIn("discrepancy_count", page.context)

    def test_low_stock_for_warehouse_manager_only(self):
        low = Item.objects.create(section=Section.COMPONENTS, name="Конденсатор", min_stock=5)
        Item.objects.create(section=Section.COMPONENTS, name="Без минимума")
        enough = Item.objects.create(section=Section.COMPONENTS, name="Хватает", min_stock=1)
        cell = stock_services.create_location(self.manager, "Стеллаж 1")
        stock_services.receive_new_box(self.manager, enough, cell, 3)
        settings = PortalSettings.load()
        settings.warehouse_manager = self.manager2
        settings.save()

        self.client.force_login(self.manager2)
        page = self.client.get(reverse("home"))
        self.assertEqual(page.context["low_items"], [low])  # нет коробок = 0 ≤ 5
        self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(reverse("home")), 'data-block="low-stock"')

    def test_low_stock_goes_to_admin_when_no_warehouse_manager(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("home")), 'data-block="low-stock"')
        self.client.force_login(self.manager)
        self.assertNotContains(self.client.get(reverse("home")), 'data-block="low-stock"')


class SearchTests(HomeTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.item = Item.objects.create(section=Section.BOARDS, name="Плата усилителя")
        Item.objects.create(section=Section.BOARDS, name="Старая плата усилителя", is_archived=True)
        cell = stock_services.create_location(cls.manager, "Стеллаж 7")
        cls.box = stock_services.receive_new_box(cls.manager, cls.item, cell, 4)
        Entry.objects.create(kind=Entry.Kind.LINK, title="Схема усилителя", url="https://example.com/a")
        Entry.objects.create(kind=Entry.Kind.LINK, title="Старая схема усилителя", url="https://example.com/b", is_archived=True)

    def search(self, user, q):
        self.client.force_login(user)
        page = self.client.get(reverse("search"), {"q": q})
        return {g["title"]: [str(o) for o in g["results"]] for g in page.context["groups"]}, page

    def test_finds_in_all_sections(self):
        self.new_task("Собрать усилитель", [self.assembler])
        found, _ = self.search(self.assembler, "усилит")
        self.assertEqual(found["Задачи"], ["Собрать усилитель"])
        self.assertEqual(found["Проекты"], ["Усилитель УМ-3"])  # регистр букв не важен
        self.assertEqual(found["Каталог"], ["Плата усилителя"])
        self.assertEqual(found["Склад"], [str(self.box)])
        self.assertEqual(found["База знаний"], ["Схема усилителя"])

    def test_archive_not_shown(self):
        found, page = self.search(self.manager, "старая")
        self.assertEqual(found["Каталог"], [])
        self.assertEqual(found["База знаний"], [])
        self.assertEqual(page.context["found"], 0)

    def test_all_words_must_match(self):
        found, _ = self.search(self.assembler, "плата стеллаж 7")
        self.assertEqual(found["Склад"], [str(self.box)])
        self.assertEqual(found["Каталог"], [])

    def test_short_query(self):
        _, page = self.search(self.assembler, "у")
        self.assertTrue(page.context["too_short"])
        self.assertEqual(page.context["groups"], [])

    def test_guest_redirected(self):
        response = self.client.get(reverse("search"), {"q": "плата"})
        self.assertEqual(response.status_code, 302)
