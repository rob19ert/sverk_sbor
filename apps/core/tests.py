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

    def test_stub_text(self):
        user = get_user_model().objects.create_user("tester", password="pass-12345")
        self.client.force_login(user)
        response = self.client.get(reverse("knowledge"))
        self.assertContains(response, "Раздел в разработке")


class ProjectSetupTests(TestCase):
    def test_custom_user_model(self):
        self.assertEqual(get_user_model()._meta.label, "accounts.User")

    def test_no_missing_migrations(self):
        """Все изменения моделей оформлены миграциями."""
        call_command("makemigrations", "--check", "--dry-run", stdout=StringIO())
