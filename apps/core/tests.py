from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

SECTIONS = ["home", "tasks", "projects", "catalog", "warehouse", "knowledge"]


class AccessTests(TestCase):
    def test_login_page_open_for_everyone(self):
        response = self.client.get(reverse("login"))
        self.assertEqual(response.status_code, 200)

    def test_sections_require_login(self):
        for name in SECTIONS:
            with self.subTest(section=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("login"), response["Location"])

    def test_sections_open_after_login(self):
        user = get_user_model().objects.create_user("tester", password="pass-12345")
        self.client.force_login(user)
        for name in SECTIONS:
            with self.subTest(section=name):
                response = self.client.get(reverse(name))
                self.assertEqual(response.status_code, 200)

    def test_no_stub_sections_left(self):
        """С шага 9 (база знаний) у всех разделов меню настоящие страницы, заглушек нет."""
        user = get_user_model().objects.create_user("tester", password="pass-12345")
        self.client.force_login(user)
        for name in SECTIONS:
            with self.subTest(section=name):
                self.assertNotContains(self.client.get(reverse(name), follow=True), "Раздел в разработке")


class ProjectSetupTests(TestCase):
    def test_custom_user_model(self):
        self.assertEqual(get_user_model()._meta.label, "accounts.User")

    def test_no_missing_migrations(self):
        """Все изменения моделей оформлены миграциями."""
        call_command("makemigrations", "--check", "--dry-run", stdout=StringIO())


class ThemeTests(TestCase):
    """Тема оформления выбирается по разделу (apps/core/themes.py)."""

    def _theme(self, url):
        from django.test import RequestFactory
        from django.urls import resolve

        from .themes import theme_for

        request = RequestFactory().get(url)
        request.resolver_match = resolve(url)
        return theme_for(request)

    def test_catalog_is_mail(self):
        self.assertEqual(self._theme(reverse("catalog")), "mail")

    def test_stock_scan_and_box_are_night(self):
        self.assertEqual(self._theme(reverse("warehouse")), "night")
        self.assertEqual(self._theme(reverse("scan")), "night")
        self.assertEqual(self._theme(reverse("box_detail", args=["ABCDEFGH"])), "night")

    def test_second_set_sections(self):
        cases = {
            reverse("projects"): "projects",
            reverse("templates_list"): "projects",
            reverse("knowledge"): "kb",
            reverse("staff_list"): "staff",
            reverse("portal_settings"): "settings",
            reverse("stage_editor", args=["default", 0]): "settings",
            reverse("stage_editor", args=["project", 1]): "projects",
        }
        for url, theme in cases.items():
            with self.subTest(url=url):
                self.assertEqual(self._theme(url), theme)

    def test_other_sections_are_workshop(self):
        for name in ["tasks", "search", "notifications", "login"]:
            with self.subTest(section=name):
                self.assertEqual(self._theme(reverse(name)), "workshop")

    def test_home_has_own_theme(self):
        self.assertEqual(self._theme(reverse("home")), "home")

    def test_unknown_page_falls_back_to_default(self):
        from django.test import RequestFactory

        from .themes import DEFAULT_THEME, theme_for

        self.assertEqual(theme_for(RequestFactory().get("/nope/")), DEFAULT_THEME)


class StyleguideTests(TestCase):
    """Витрина оформления /styleguide/ — только администратору."""

    def _user(self, username, roles=()):
        from django.contrib.auth.models import Group

        user = get_user_model().objects.create_user(username, password="pass-12345")
        user.groups.set(Group.objects.filter(name__in=roles))
        return user

    def test_requires_login(self):
        response = self.client.get(reverse("styleguide"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_forbidden_for_assembler_and_manager(self):
        from .permissions import ASSEMBLER, MANAGER

        for role in (ASSEMBLER, MANAGER):
            with self.subTest(role=role):
                self.client.force_login(self._user(f"u-{role}", [role]))
                self.assertEqual(self.client.get(reverse("styleguide")).status_code, 403)

    def test_admin_sees_page_in_chosen_theme(self):
        from .permissions import ADMIN

        self.client.force_login(self._user("boss", [ADMIN]))
        response = self.client.get(reverse("styleguide"), {"theme": "night"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-theme="night"')
        self.assertContains(response, "css/app.css")
        self.assertNotContains(response, "bootstrap")

    def test_unknown_theme_falls_back_to_default(self):
        from .permissions import ADMIN

        self.client.force_login(self._user("boss", [ADMIN]))
        response = self.client.get(reverse("styleguide"), {"theme": "<script>"})
        self.assertContains(response, 'data-theme="workshop"')

    def test_demo_form_shows_errors_without_saving(self):
        from .permissions import ADMIN

        self.client.force_login(self._user("boss", [ADMIN]))
        response = self.client.post(reverse("styleguide"), {})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "px-field-invalid")


class NewFrameTests(TestCase):
    """Все разделы — в каркасе Tailwind; Bootstrap удалён из проекта."""

    def setUp(self):
        from django.contrib.auth.models import Group

        from .permissions import ADMIN

        user = get_user_model().objects.create_user("tester", password="pass-12345")
        user.groups.set(Group.objects.filter(name=ADMIN))
        self.client.force_login(user)

    def test_sections_use_new_frame(self):
        for name in ["tasks", "projects", "templates_list", "catalog", "warehouse", "scan",
                     "knowledge", "staff_list", "portal_settings"]:
            with self.subTest(section=name):
                response = self.client.get(reverse(name))
                self.assertContains(response, "css/app.css")
                self.assertNotContains(response, "bootstrap")

    def test_login_page_uses_new_frame(self):
        self.client.logout()
        response = self.client.get(reverse("login"))
        self.assertContains(response, "css/app.css")
        self.assertContains(response, 'data-theme="workshop"')

    def test_banner_themes_marked_for_phone(self):
        self.assertContains(self.client.get(reverse("projects")), 'data-theme="projects" data-banner')
        self.assertNotContains(self.client.get(reverse("tasks")), "data-banner")


class RuPluralTests(TestCase):
    def test_forms(self):
        from .templatetags.ui import ru_plural

        cases = {1: "задача", 2: "задачи", 4: "задачи", 5: "задач", 11: "задач", 12: "задач",
                 14: "задач", 21: "задача", 22: "задачи", 25: "задач", 101: "задача", 111: "задач"}
        for n, expected in cases.items():
            with self.subTest(n=n):
                self.assertEqual(ru_plural(n, "задача,задачи,задач"), expected)
