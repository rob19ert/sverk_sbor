import io
import shutil
import tempfile
from unittest import mock

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.accounts.models import User
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER

from .demo import seed_catalog
from .forms import ItemForm
from .images import MAX_UPLOAD_BYTES
from .models import Category, Item, Section

PASSWORD = "Test-pass-2026!"
TEMP_MEDIA = tempfile.mkdtemp(prefix="test-media-")


def make_user(username, roles=()):
    user = User.objects.create_user(username, password=PASSWORD)
    user.groups.set(Group.objects.filter(name__in=roles))
    return user


def image_file(fmt="JPEG", size=(100, 80), name=None, mode="RGB"):
    buffer = io.BytesIO()
    Image.new(mode, size, "red").save(buffer, format=fmt)
    ext = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif"}[fmt]
    return SimpleUploadedFile(name or f"photo.{ext}", buffer.getvalue(), content_type=f"image/{ext}")


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class CatalogTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.manager = make_user("manager", [MANAGER])
        cls.assembler = make_user("assembler", [ASSEMBLER])
        cls.root = Category.objects.create(section=Section.COMPONENTS, name="Резисторы")
        cls.child = Category.objects.create(section=Section.COMPONENTS, name="SMD", parent=cls.root)
        cls.grandchild = Category.objects.create(section=Section.COMPONENTS, name="0603", parent=cls.child)
        cls.item = Item.objects.create(section=Section.COMPONENTS, category=cls.child, name="Резистор 10 кОм")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)


class PermissionTests(CatalogTestCase):
    """Сборщик только смотрит: все изменения — 403. Руководитель и администратор — можно."""

    def change_requests(self):
        c, i = self.child.pk, self.item.pk
        return [
            ("get", reverse("category_create") + "?section=components", {}),
            ("post", reverse("category_create") + "?section=components", {"name": "Новая"}),
            ("get", reverse("category_edit", args=[c]), {}),
            ("post", reverse("category_edit", args=[c]), {"name": "Другое"}),
            ("post", reverse("category_archive", args=[self.grandchild.pk]), {}),
            ("post", reverse("category_restore", args=[c]), {}),
            ("get", reverse("item_create") + "?section=components", {}),
            ("post", reverse("item_create") + "?section=components", {"name": "Новая", "min_stock": 0}),
            ("get", reverse("item_edit", args=[i]), {}),
            ("post", reverse("item_edit", args=[i]), {"name": "Другое", "min_stock": 0}),
            ("get", reverse("item_move", args=[i]), {}),
            ("post", reverse("item_move", args=[i]), {"category": self.root.pk}),
            ("post", reverse("item_archive", args=[i]), {}),
            ("post", reverse("item_restore", args=[i]), {}),
            ("get", reverse("item_pick") + "?section=components&pick_q=рез", {}),
        ]

    def test_assembler_gets_403_on_every_change(self):
        self.client.force_login(self.assembler)
        for method, url, data in self.change_requests():
            with self.subTest(url=url, method=method):
                response = getattr(self.client, method)(url, data)
                self.assertEqual(response.status_code, 403)
        # Ничего не поменялось.
        self.item.refresh_from_db()
        self.assertEqual(self.item.name, "Резистор 10 кОм")
        self.assertEqual(Category.objects.count(), 3)
        self.assertEqual(Item.objects.count(), 1)

    def test_manager_and_admin_pass(self):
        for user in (self.manager, self.admin):
            self.client.force_login(user)
            for method, url, _ in self.change_requests():
                if method == "get":
                    with self.subTest(user=user.username, url=url):
                        self.assertEqual(self.client.get(url).status_code, 200)

    def test_manager_creates_category_and_item(self):
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("category_create") + "?section=boards", {"name": "Полётные контроллеры"}
        )
        category = Category.objects.get(name="Полётные контроллеры")
        self.assertRedirects(response, category.get_absolute_url())
        self.assertEqual(category.section, Section.BOARDS)
        self.assertEqual(category.created_by, self.manager)

        self.client.post(
            reverse("item_create") + "?section=boards",
            {"name": "Плата ПК-1", "category": category.pk, "min_stock": 2},
        )
        item = Item.objects.get(name="Плата ПК-1")
        self.assertEqual((item.section, item.category, item.created_by), (Section.BOARDS, category, self.manager))
        # История запомнила, кто создал.
        self.assertEqual(item.history.first().history_user, self.manager)

    def test_everyone_can_view(self):
        self.client.force_login(self.assembler)
        for url in (
            reverse("catalog"),
            reverse("catalog_section", args=["boards"]),
            reverse("catalog_category", args=[self.child.pk]),
            reverse("catalog_category", args=[self.child.pk]) + "?q=10&discontinued=1&archived=1",
            reverse("item_detail", args=[self.item.pk]),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                # Кнопок изменения сборщик не видит.
                self.assertNotContains(response, "+ Позиция")
                self.assertNotContains(response, "В архив")

    def test_manager_sees_buttons(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("catalog_category", args=[self.child.pk]))
        self.assertContains(response, "+ Позиция")
        self.assertContains(response, "+ Категория")

    def test_guest_redirected_to_login(self):
        response = self.client.get(reverse("catalog"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_unknown_section_404(self):
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get("/catalog/nonsense/").status_code, 404)


class CategoryRuleTests(CatalogTestCase):
    def test_cannot_be_own_parent(self):
        self.root.parent = self.root
        with self.assertRaises(ValidationError) as ctx:
            self.root.full_clean()
        self.assertIn("parent", ctx.exception.message_dict)

    def test_cannot_move_into_child_or_grandchild(self):
        for target in (self.child, self.grandchild):
            with self.subTest(target=target.name):
                self.root.parent = target
                with self.assertRaises(ValidationError) as ctx:
                    self.root.full_clean()
                self.assertIn("parent", ctx.exception.message_dict)

    def test_cycle_blocked_through_form(self):
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("category_edit", args=[self.root.pk]), {"name": "Резисторы", "parent": self.grandchild.pk}
        )
        self.assertEqual(response.status_code, 200)  # форма с ошибкой
        self.root.refresh_from_db()
        self.assertIsNone(self.root.parent)

    def test_move_to_other_branch_allowed(self):
        other = Category.objects.create(section=Section.COMPONENTS, name="Пассивные")
        self.child.parent = other
        self.child.full_clean()  # ошибок нет

    def test_parent_from_other_section_rejected(self):
        board = Category.objects.create(section=Section.BOARDS, name="Платы")
        self.child.parent = board
        with self.assertRaises(ValidationError):
            self.child.full_clean()

    def test_duplicate_name_in_same_parent_rejected(self):
        duplicate = Category(section=Section.COMPONENTS, name="smd", parent=self.root)
        with self.assertRaises(ValidationError):
            duplicate.full_clean()
        # А в другой ветке — можно.
        Category(section=Section.COMPONENTS, name="SMD", parent=None).full_clean()

    def test_archive_blocked_with_active_item(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("category_archive", args=[self.child.pk]))
        self.child.refresh_from_db()
        self.assertFalse(self.child.is_archived)
        self.assertIsNotNone(self.child.archive_blocker())

    def test_archive_blocked_with_active_subcategory(self):
        Item.objects.filter(pk=self.item.pk).update(is_archived=True)
        self.client.force_login(self.manager)
        # В «SMD» позиция в архиве, но есть активная подкатегория «0603».
        self.client.post(reverse("category_archive", args=[self.child.pk]))
        self.child.refresh_from_db()
        self.assertFalse(self.child.is_archived)

    def test_archive_empty_category(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("category_archive", args=[self.grandchild.pk]))
        self.grandchild.refresh_from_db()
        self.assertTrue(self.grandchild.is_archived)

    def test_archive_ignores_archived_content(self):
        Item.objects.filter(pk=self.item.pk).update(is_archived=True)
        Category.objects.filter(pk=self.grandchild.pk).update(is_archived=True)
        self.assertIsNone(Category.objects.get(pk=self.child.pk).archive_blocker())

    def test_restore_blocked_when_parent_archived(self):
        Category.objects.filter(pk__in=[self.child.pk, self.grandchild.pk]).update(is_archived=True)
        self.client.force_login(self.manager)
        self.client.post(reverse("category_restore", args=[self.grandchild.pk]))
        self.grandchild.refresh_from_db()
        self.assertTrue(self.grandchild.is_archived)

    def test_archive_requires_post(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("category_archive", args=[self.grandchild.pk]))
        self.assertEqual(response.status_code, 405)


class ItemRuleTests(CatalogTestCase):
    def test_archive_allowed_with_zero_stock(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("item_archive", args=[self.item.pk]))
        self.item.refresh_from_db()
        self.assertTrue(self.item.is_archived)

    def test_archive_blocked_when_stock_not_zero(self):
        self.client.force_login(self.manager)
        with mock.patch.object(Item, "stock_total", return_value=5):
            self.client.post(reverse("item_archive", args=[self.item.pk]))
        self.item.refresh_from_db()
        self.assertFalse(self.item.is_archived)

    def test_stock_stubs(self):
        self.assertEqual(self.item.stock_total(), 0)
        self.assertEqual(self.item.stock_locations(), [])

    def test_replacement_cannot_be_self(self):
        self.item.is_discontinued = True
        self.item.replacement = self.item
        with self.assertRaises(ValidationError) as ctx:
            self.item.full_clean()
        self.assertIn("replacement", ctx.exception.message_dict)

    def test_replacement_from_other_section_rejected(self):
        board = Item.objects.create(section=Section.BOARDS, name="Плата")
        self.item.is_discontinued = True
        self.item.replacement = board
        with self.assertRaises(ValidationError):
            self.item.full_clean()

    def test_replacement_only_for_discontinued(self):
        other = Item.objects.create(section=Section.COMPONENTS, name="Резистор 10 кОм новый")
        self.item.replacement = other
        with self.assertRaises(ValidationError):
            self.item.full_clean()
        self.item.is_discontinued = True
        self.item.full_clean()  # теперь можно

    def test_replacement_via_form(self):
        other = Item.objects.create(section=Section.COMPONENTS, name="Резистор 10 кОм новый")
        self.client.force_login(self.manager)
        url = reverse("item_edit", args=[self.item.pk])
        # Себя выбрать нельзя: форма не принимает.
        response = self.client.post(
            url, {"name": self.item.name, "min_stock": 0, "is_discontinued": "on", "replacement": self.item.pk}
        )
        self.assertEqual(response.status_code, 200)
        self.client.post(
            url, {"name": self.item.name, "min_stock": 0, "is_discontinued": "on", "replacement": other.pk}
        )
        self.item.refresh_from_db()
        self.assertEqual(self.item.replacement, other)
        # Карточка показывает предупреждение с заменой.
        response = self.client.get(reverse("item_detail", args=[self.item.pk]))
        self.assertContains(response, "Снят с производства")
        self.assertContains(response, other.name)

    def test_category_must_match_section(self):
        item = Item(section=Section.BOARDS, category=self.child, name="Плата")
        with self.assertRaises(ValidationError):
            item.full_clean()

    def test_move_item(self):
        self.client.force_login(self.manager)
        self.client.post(reverse("item_move", args=[self.item.pk]), {"category": self.grandchild.pk})
        self.item.refresh_from_db()
        self.assertEqual(self.item.category, self.grandchild)

    def test_search_whole_section(self):
        self.client.force_login(self.assembler)
        # Ищем, находясь в другой категории, — позиция всё равно находится.
        response = self.client.get(reverse("catalog_category", args=[self.grandchild.pk]) + "?q=10 кОм")
        self.assertContains(response, "Резистор 10 кОм")

    def test_htmx_search_returns_only_list(self):
        self.client.force_login(self.assembler)
        response = self.client.get(
            reverse("catalog") + "?q=10", HTTP_HX_REQUEST="true", HTTP_HX_TARGET="catalog-items"
        )
        self.assertContains(response, "Резистор 10 кОм")
        self.assertNotContains(response, "<html")

    def test_pick_list_excludes_self_and_other_sections(self):
        Item.objects.create(section=Section.BOARDS, name="Резистор-плата")
        self.client.force_login(self.manager)
        url = reverse("item_pick") + f"?section=components&pick_q=Резистор&exclude={self.item.pk}"
        response = self.client.get(url)
        self.assertNotContains(response, "Резистор 10 кОм")
        self.assertNotContains(response, "Резистор-плата")

    def test_discontinued_hidden_by_default(self):
        Item.objects.filter(pk=self.item.pk).update(is_discontinued=True)
        self.client.force_login(self.assembler)
        url = reverse("catalog_category", args=[self.child.pk])
        self.assertNotContains(self.client.get(url), "Резистор 10 кОм")
        self.assertContains(self.client.get(url + "?discontinued=1"), "Резистор 10 кОм")


class PhotoTests(CatalogTestCase):
    def form(self, photo):
        item = Item(section=Section.COMPONENTS)
        return ItemForm({"name": "Тест", "min_stock": 0}, {"photo": photo}, instance=item)

    def test_allowed_formats_accepted(self):
        for fmt in ("JPEG", "PNG", "WEBP"):
            with self.subTest(fmt=fmt):
                self.assertTrue(self.form(image_file(fmt)).is_valid())

    def test_gif_rejected(self):
        form = self.form(image_file("GIF", mode="P"))
        self.assertFalse(form.is_valid())
        self.assertIn("photo", form.errors)

    def test_text_disguised_as_jpg_rejected(self):
        fake = SimpleUploadedFile("photo.jpg", b"this is not an image", content_type="image/jpeg")
        form = self.form(fake)
        self.assertFalse(form.is_valid())
        self.assertIn("photo", form.errors)

    def test_too_big_file_rejected(self):
        photo = image_file("PNG")
        photo.size = MAX_UPLOAD_BYTES + 1
        form = self.form(photo)
        self.assertFalse(form.is_valid())
        self.assertIn("5 МБ", str(form.errors["photo"]))

    def test_big_photo_resized_and_thumbnail_made(self):
        form = self.form(image_file("PNG", size=(3200, 1000), mode="RGBA"))
        self.assertTrue(form.is_valid(), form.errors)
        item = form.save()
        with Image.open(item.photo.path) as full:
            self.assertEqual(full.format, "JPEG")
            self.assertEqual(max(full.size), 1600)
            self.assertEqual(full.size, (1600, 500))
        with Image.open(item.photo_thumb.path) as thumb:
            self.assertLessEqual(max(thumb.size), 400)
        self.assertTrue(item.photo.name.startswith("catalog/photos/"))

    def test_upload_via_page_and_photo_needs_login(self):
        self.client.force_login(self.manager)
        self.client.post(
            reverse("item_edit", args=[self.item.pk]),
            {"name": self.item.name, "min_stock": 0, "photo": image_file("JPEG")},
        )
        self.item.refresh_from_db()
        self.assertTrue(self.item.photo)
        self.assertEqual(self.client.get(self.item.photo.url).status_code, 200)
        self.client.logout()
        response = self.client.get(self.item.photo.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_file_input_allows_camera(self):
        self.client.force_login(self.manager)
        response = self.client.get(reverse("item_create") + "?section=components")
        self.assertContains(response, 'accept="image/*"')


class SeedTests(TestCase):
    def test_seed_is_repeatable(self):
        user = make_user("m", [MANAGER])
        first = seed_catalog(user)
        self.assertGreater(first[1], 0)
        self.assertEqual(seed_catalog(user), (0, 0))
        old = Item.objects.get(name="STM32F405RGT6 (старая ревизия)")
        self.assertTrue(old.is_discontinued)
        self.assertEqual(old.replacement.name, "STM32F405RGT6")
