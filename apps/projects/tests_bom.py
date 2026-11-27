from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Item, Section
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER
from apps.stock import services as stock_services

from . import bom, services
from .bom import BomOwner
from .history import project_history
from .models import BomFolder, BomLine, Project, ProductTemplate

PASSWORD = "Test-pass-2026!"


def make_user(username, roles=()):
    user = User.objects.create_user(username, password=PASSWORD)
    user.groups.set(Group.objects.filter(name__in=roles))
    return user


class BomTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.manager = make_user("manager", [MANAGER])
        cls.assembler = make_user("assembler", [ASSEMBLER])
        cls.product = Item.objects.create(section=Section.PRODUCTS, name="Квадрокоптер К-1")
        cls.template = services.create_template(ProductTemplate(item=cls.product), cls.manager)
        cls.resistor = Item.objects.create(section=Section.COMPONENTS, name="Резистор 10 кОм")
        cls.capacitor = Item.objects.create(section=Section.COMPONENTS, name="Конденсатор 100 нФ")
        cls.board = Item.objects.create(section=Section.BOARDS, name="Плата ПК-1")
        cls.new_mcu = Item.objects.create(section=Section.COMPONENTS, name="МК новый")
        cls.old_mcu = Item.objects.create(
            section=Section.COMPONENTS, name="МК старый", is_discontinued=True, replacement=cls.new_mcu
        )
        cls.archived = Item.objects.create(section=Section.COMPONENTS, name="Архивный", is_archived=True)

    def setUp(self):
        self.towner = BomOwner("template", self.template)

    def new_project(self, template=None):
        project = Project(
            name="Проект", deadline=timezone.localdate() + timedelta(days=5), manager=self.manager,
            template=template if template is not None else self.template,
        )
        return services.create_project(project, self.manager)

    def fill_template(self):
        folder = bom.create_folder(self.towner, self.manager, "Электроника")
        bom.add_line(self.towner, self.manager, self.resistor, 40, "", folder)
        bom.add_line(self.towner, self.manager, self.board, 10, "главная", None)
        return folder


class CopyTests(BomTestCase):
    def test_bom_copied_with_folders(self):
        self.fill_template()
        project = self.new_project()
        folders = list(project.bom_folders.all())
        self.assertEqual([f.name for f in folders], ["Электроника"])
        lines = {ln.item.name: ln for ln in project.bom_lines.select_related("folder")}
        self.assertEqual(lines["Резистор 10 кОм"].quantity, 40)
        self.assertEqual(lines["Резистор 10 кОм"].folder, folders[0])  # папка проекта, не шаблона
        self.assertIsNone(lines["Плата ПК-1"].folder)
        self.assertEqual(lines["Плата ПК-1"].note, "главная")

    def test_project_independent_from_template(self):
        folder = self.fill_template()
        project = self.new_project()
        # Меняем BOM шаблона после создания проекта.
        line = self.template.bom_lines.get(item=self.resistor)
        bom.update_line(self.towner, self.manager, line, 999, "изменено")
        bom.add_line(self.towner, self.manager, self.capacitor, 5, "", folder)
        bom.rename_folder(self.towner, self.manager, folder, "Другое")
        self.assertEqual(project.bom_lines.get(item=self.resistor).quantity, 40)
        self.assertFalse(project.bom_lines.filter(item=self.capacitor).exists())
        self.assertEqual(project.bom_folders.get().name, "Электроника")

    def test_template_independent_from_project(self):
        self.fill_template()
        project = self.new_project()
        powner = BomOwner("project", project)
        bom.delete_line(powner, self.manager, project.bom_lines.get(item=self.resistor))
        self.assertTrue(self.template.bom_lines.filter(item=self.resistor).exists())

    def test_copy_in_same_transaction(self):
        self.fill_template()
        with mock.patch.object(BomLine.objects, "bulk_create", side_effect=RuntimeError("сбой")):
            with self.assertRaises(RuntimeError):
                self.new_project()
        self.assertFalse(Project.objects.exists())

    def test_project_without_template_has_empty_bom(self):
        self.fill_template()
        project = services.create_project(
            Project(name="Прототип", deadline=timezone.localdate(), manager=self.manager), self.manager
        )
        self.assertFalse(project.bom_lines.exists())

    def test_discontinued_copied_and_warned(self):
        BomLine.objects.create(template=self.template, item=self.old_mcu, quantity=3)
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("project_create"),
            {"template": self.template.pk, "name": "Партия", "kind": "serial", "quantity": 1,
             "deadline": "2026-12-31", "manager": self.manager.pk},
            follow=True,
        )
        project = Project.objects.get(name="Партия")
        self.assertTrue(project.bom_lines.filter(item=self.old_mcu).exists())
        self.assertContains(response, "снято с производства")


class AssemblerAccessTests(BomTestCase):
    """Сборщик не видит BOM нигде и получает 403 на каждый адрес BOM."""

    def all_urls(self, kind, oid, line, folder, item):
        args = {"kind": kind, "owner": oid}
        return [
            ("get", reverse("bom_page", kwargs=args)),
            ("get", reverse("bom_picker", kwargs=args)),
            ("get", reverse("bom_picker", kwargs=args) + "?q=Рез"),
            ("get", reverse("bom_pick_item", kwargs={**args, "item": item})),
            ("post", reverse("bom_add", kwargs=args)),
            ("get", reverse("bom_line_edit", kwargs={**args, "line": line})),
            ("post", reverse("bom_line_edit", kwargs={**args, "line": line})),
            ("get", reverse("bom_line_move", kwargs={**args, "line": line})),
            ("post", reverse("bom_line_move", kwargs={**args, "line": line})),
            ("post", reverse("bom_line_replace", kwargs={**args, "line": line})),
            ("post", reverse("bom_line_delete", kwargs={**args, "line": line})),
            ("post", reverse("bom_folder_add", kwargs=args)),
            ("post", reverse("bom_folder_rename", kwargs={**args, "folder": folder})),
            ("post", reverse("bom_folder_delete", kwargs={**args, "folder": folder})),
        ]

    def test_403_on_every_url_plain_and_htmx(self):
        folder = self.fill_template()
        project = self.new_project()
        self.client.force_login(self.assembler)
        targets = [
            ("template", self.template.pk, self.template.bom_lines.first().pk, folder.pk),
            ("project", project.pk, project.bom_lines.first().pk, project.bom_folders.first().pk),
        ]
        for kind, oid, line, fid in targets:
            for method, url in self.all_urls(kind, oid, line, fid, self.resistor.pk):
                for htmx in (False, True):
                    with self.subTest(url=url, method=method, htmx=htmx):
                        headers = {"HTTP_HX_REQUEST": "true"} if htmx else {}
                        data = {"item": self.capacitor.pk, "quantity": 1, "name": "x"}
                        response = getattr(self.client, method)(url, data, **headers)
                        self.assertEqual(response.status_code, 403)
        # Ничего не поменялось.
        self.assertEqual(BomLine.objects.count(), 4)
        self.assertEqual(BomFolder.objects.count(), 2)

    def test_no_bom_data_on_pages(self):
        self.fill_template()
        project = self.new_project()
        bom.update_line(BomOwner("project", project), self.manager, project.bom_lines.get(item=self.resistor), 41, "")
        self.client.force_login(self.assembler)
        for url in (
            project.get_absolute_url(),
            reverse("project_history", args=[project.pk]),
            reverse("template_detail", args=[self.template.pk]),
            reverse("projects"),
            reverse("templates_list"),
            reverse("item_detail", args=[self.resistor.pk]),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                content = response.content.decode()
                self.assertNotIn("/bom/", content)
                self.assertNotIn(">BOM<", content)
                self.assertNotIn("Электроника", content)
        # Даже в истории проекта у сборщика нет записей о BOM.
        self.assertFalse(any(e["subject"].startswith("BOM") for e in project_history(project, include_bom=False)))

    def test_manager_sees_tab_and_data(self):
        self.fill_template()
        project = self.new_project()
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(project.get_absolute_url()), ">BOM<")
        page = self.client.get(reverse("bom_page", kwargs={"kind": "project", "owner": project.pk}))
        self.assertContains(page, "Электроника")
        self.assertContains(page, "Резистор 10 кОм")

    def test_service_rejects_assembler(self):
        with self.assertRaises(PermissionDenied):
            bom.add_line(self.towner, self.assembler, self.resistor, 1)


class ItemRuleTests(BomTestCase):
    def test_discontinued_and_archived_not_offered(self):
        self.client.force_login(self.manager)
        url = reverse("bom_picker", kwargs={"kind": "template", "owner": self.template.pk})
        for q in ("МК", "Архив"):
            response = self.client.get(url + f"?q={q}", HTTP_HX_REQUEST="true")
            self.assertNotContains(response, "МК старый")
            self.assertNotContains(response, "Архивный")
        self.assertContains(self.client.get(url + "?q=МК"), "МК новый")

    def test_server_rejects_forbidden_items(self):
        self.client.force_login(self.manager)
        url = reverse("bom_add", kwargs={"kind": "template", "owner": self.template.pk})
        for item in (self.old_mcu, self.archived, self.product):
            with self.subTest(item=item.name):
                response = self.client.post(url, {"item": item.pk, "quantity": 1}, HTTP_HX_REQUEST="true")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["HX-Retarget"], "#bom-modal-body")
                self.assertFalse(BomLine.objects.filter(item=item).exists())

    def test_quantity_must_be_positive_integer(self):
        for bad in (0, -5, "abc", "1.5", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(bom.BomError):
                    bom.add_line(self.towner, self.manager, self.resistor, bad)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BomLine.objects.create(template=self.template, item=self.resistor, quantity=0)

    def test_one_owner_constraint(self):
        project = self.new_project()
        with self.assertRaises(IntegrityError), transaction.atomic():
            BomLine.objects.create(template=self.template, project=project, item=self.resistor, quantity=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BomFolder.objects.create(name="Ничья")

    def test_duplicate_offers_merge(self):
        bom.add_line(self.towner, self.manager, self.resistor, 10)
        with self.assertRaises(bom.DuplicateLine) as ctx:
            bom.add_line(self.towner, self.manager, self.resistor, 5)
        self.assertEqual(ctx.exception.existing.quantity, 10)
        bom.add_line(self.towner, self.manager, self.resistor, 5, merge=True)
        line = self.template.bom_lines.get()
        self.assertEqual(line.quantity, 15)
        # В другой папке та же позиция — можно.
        folder = bom.create_folder(self.towner, self.manager, "Запас")
        bom.add_line(self.towner, self.manager, self.resistor, 2, "", folder)
        self.assertEqual(self.template.bom_lines.count(), 2)

    def test_duplicate_via_page_shows_prompt(self):
        bom.add_line(self.towner, self.manager, self.resistor, 10)
        self.client.force_login(self.manager)
        url = reverse("bom_add", kwargs={"kind": "template", "owner": self.template.pk})
        response = self.client.post(url, {"item": self.resistor.pk, "quantity": 5}, HTTP_HX_REQUEST="true")
        self.assertContains(response, "Прибавить")
        self.assertContains(response, "Получится 15")
        response = self.client.post(url, {"item": self.resistor.pk, "quantity": 5, "merge": "1"}, HTTP_HX_REQUEST="true")
        self.assertIn("bomChanged", response["HX-Trigger"])
        self.assertEqual(self.template.bom_lines.get().quantity, 15)

    def test_db_blocks_duplicate_without_folder(self):
        BomLine.objects.create(template=self.template, item=self.resistor, quantity=1)
        with self.assertRaises(IntegrityError), transaction.atomic():
            BomLine.objects.create(template=self.template, item=self.resistor, quantity=2)

    def test_replace_with_analog(self):
        line = BomLine.objects.create(template=self.template, item=self.old_mcu, quantity=7, note="важно")
        self.client.force_login(self.manager)
        self.client.post(reverse("bom_line_replace", kwargs={"kind": "template", "owner": self.template.pk, "line": line.pk}))
        line.refresh_from_db()
        self.assertEqual((line.item, line.quantity, line.note), (self.new_mcu, 7, "важно"))

    def test_replace_refused_when_replacement_bad(self):
        Item.objects.filter(pk=self.new_mcu.pk).update(is_discontinued=True)
        line = BomLine.objects.create(template=self.template, item=self.old_mcu, quantity=7)
        with self.assertRaises(bom.BomError):
            bom.replace_with_analog(self.towner, self.manager, BomLine.objects.select_related("item__replacement").get(pk=line.pk))

    def test_highlight_discontinued(self):
        BomLine.objects.create(template=self.template, item=self.old_mcu, quantity=7)
        self.client.force_login(self.manager)
        response = self.client.get(reverse("bom_page", kwargs={"kind": "template", "owner": self.template.pk}))
        self.assertContains(response, "list-group-item-warning")
        self.assertContains(response, "Снят с производства")
        self.assertContains(response, "Заменить на аналог")

    def test_stock_shown_red_when_short(self):
        bom.add_line(self.towner, self.manager, self.resistor, 10)
        self.client.force_login(self.manager)
        url = reverse("bom_page", kwargs={"kind": "template", "owner": self.template.pk})
        self.assertContains(self.client.get(url), "text-danger fw-semibold")
        # Настоящий приход на склад: 100 шт. — больше, чем нужно по BOM.
        rack = stock_services.create_location(self.manager, "Стеллаж 1")
        stock_services.receive_new_box(self.manager, self.resistor, rack, 100)
        self.assertNotContains(self.client.get(url), "text-danger fw-semibold")


class FolderTests(BomTestCase):
    def test_delete_only_empty_folder(self):
        folder = bom.create_folder(self.towner, self.manager, "Крепёж")
        bom.add_line(self.towner, self.manager, self.resistor, 1, "", folder)
        with self.assertRaises(bom.BomError):
            bom.delete_folder(self.towner, self.manager, folder)
        line = self.template.bom_lines.get()
        bom.move_line(self.towner, self.manager, line, None)
        bom.delete_folder(self.towner, self.manager, folder)
        self.assertFalse(BomFolder.objects.filter(pk=folder.pk).exists())

    def test_duplicate_folder_name(self):
        bom.create_folder(self.towner, self.manager, "Крепёж")
        with self.assertRaises(bom.BomError):
            bom.create_folder(self.towner, self.manager, "крепёж")

    def test_move_merges_duplicates(self):
        folder = bom.create_folder(self.towner, self.manager, "Запас")
        loose = bom.add_line(self.towner, self.manager, self.resistor, 3)
        bom.add_line(self.towner, self.manager, self.resistor, 4, "", folder)
        with self.assertRaises(bom.DuplicateLine):
            bom.move_line(self.towner, self.manager, loose, folder)
        bom.move_line(self.towner, self.manager, loose, folder, merge=True)
        self.assertEqual(self.template.bom_lines.get().quantity, 7)

    def test_cannot_use_foreign_folder(self):
        other = ProductTemplate.objects.create(item=Item.objects.create(section=Section.PRODUCTS, name="Другое"))
        foreign = bom.create_folder(BomOwner("template", other), self.manager, "Чужая")
        line = bom.add_line(self.towner, self.manager, self.resistor, 1)
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("bom_line_move", kwargs={"kind": "template", "owner": self.template.pk, "line": line.pk}),
            {"folder": foreign.pk},
        )
        self.assertEqual(response.status_code, 404)
        line.refresh_from_db()
        self.assertIsNone(line.folder)

    def test_closed_project_read_only(self):
        project = self.new_project()
        Project.objects.filter(pk=project.pk).update(status=Project.Status.DONE)
        project.refresh_from_db()
        with self.assertRaises(bom.BomError):
            bom.add_line(BomOwner("project", project), self.admin, self.resistor, 1)
        self.client.force_login(self.manager)
        page = self.client.get(reverse("bom_page", kwargs={"kind": "project", "owner": project.pk}))
        self.assertContains(page, "только для чтения")
        self.assertNotContains(page, "+ Компонент")


class HistoryTests(BomTestCase):
    def test_add_change_delete_in_project_history(self):
        project = self.new_project()
        self.client.force_login(self.manager)
        args = {"kind": "project", "owner": project.pk}
        self.client.post(reverse("bom_add", kwargs=args), {"item": self.resistor.pk, "quantity": 5})
        line = project.bom_lines.get()
        self.client.post(reverse("bom_line_edit", kwargs={**args, "line": line.pk}), {"quantity": 8, "note": ""})
        self.client.post(reverse("bom_line_delete", kwargs={**args, "line": line.pk}))
        self.assertFalse(project.bom_lines.exists())
        entries = [e for e in project_history(project, include_bom=True) if e["subject"] == "BOM: «Резистор 10 кОм»"]
        texts = " | ".join("; ".join(e["lines"]) for e in entries)
        self.assertIn("добавлена, 5 шт.", texts)
        self.assertIn("Количество: 5 → 8", texts)
        self.assertIn("удалена (8 шт.)", texts)
        self.assertTrue(all(e["user"] == self.manager for e in entries))
        response = self.client.get(reverse("project_history", args=[project.pk]))
        self.assertContains(response, "удалена (8 шт.)")
