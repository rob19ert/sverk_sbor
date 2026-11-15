from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import AnonymousUser, Group
from django.core.management import CommandError, call_command
from django.template import Context, Template
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.core.forms import PortalSettingsForm
from apps.core.models import PortalSettings
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER, is_admin, is_assembler, is_manager

from .models import Invitation, PasswordResetLink, User, hash_token
from .services import is_last_admin

PASSWORD = "Test-pass-2026!"
NEW_PASSWORD = "Novyi-parol-2026!"


def make_user(username, roles=(), **extra):
    user = User.objects.create_user(username, password=PASSWORD, **extra)
    user.groups.set(Group.objects.filter(name__in=roles))
    return user


def make_invitation(created_by, roles=(ASSEMBLER,), **extra):
    invitation = Invitation(last_name="Петров", first_name="Пётр", **extra)
    token = invitation.save_new(created_by=created_by, roles=Group.objects.filter(name__in=roles))
    return invitation, token


def is_logged_in(client):
    """Сессия клиента всё ещё действует (главная открывается без перехода на вход)."""
    return client.get(reverse("home")).status_code == 200


class RolesSetupTests(TestCase):
    def test_roles_created_by_migration(self):
        for name in (ADMIN, MANAGER, ASSEMBLER):
            self.assertTrue(Group.objects.filter(name=name).exists(), name)


class PermissionFunctionTests(TestCase):
    def test_admin_passes_manager_check(self):
        admin = make_user("a", [ADMIN])
        self.assertTrue(is_admin(admin))
        self.assertTrue(is_manager(admin))
        self.assertFalse(is_assembler(admin))

    def test_two_roles_add_up(self):
        both = make_user("ma", [MANAGER, ASSEMBLER])
        self.assertTrue(is_manager(both))
        self.assertTrue(is_assembler(both))
        self.assertFalse(is_admin(both))

    def test_assembler_is_not_manager(self):
        assembler = make_user("s", [ASSEMBLER])
        self.assertTrue(is_assembler(assembler))
        self.assertFalse(is_manager(assembler))

    def test_superuser_is_admin(self):
        su = User.objects.create_superuser("su", password=PASSWORD)
        self.assertTrue(is_admin(su))
        self.assertTrue(is_manager(su))

    def test_blocked_user_has_no_rights(self):
        admin = make_user("a", [ADMIN, MANAGER, ASSEMBLER], is_active=False)
        self.assertFalse(is_admin(admin))
        self.assertFalse(is_manager(admin))
        self.assertFalse(is_assembler(admin))

    def test_anonymous_has_no_rights(self):
        self.assertFalse(is_admin(AnonymousUser()))
        self.assertFalse(is_manager(AnonymousUser()))


class PageAccessTests(TestCase):
    """Каждая страница шага: администратор — пускаем, остальные — 403, гость — на вход."""

    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.manager = make_user("manager", [MANAGER])
        cls.assembler = make_user("assembler", [ASSEMBLER])
        cls.both = make_user("both", [MANAGER, ASSEMBLER])
        cls.target = make_user("target", [ASSEMBLER])
        cls.blocked = make_user("blocked", [ASSEMBLER], is_active=False)
        cls.invitation, _ = make_invitation(cls.admin)

    def get_pages(self):
        t = self.target.pk
        return [
            reverse("staff_list"),
            reverse("staff_invite"),
            reverse("user_roles", args=[t]),
            reverse("user_reset_link", args=[t]),
            reverse("user_block", args=[t]),
            reverse("portal_settings"),
        ]

    def post_pages(self):
        return [
            reverse("user_unblock", args=[self.blocked.pk]),
            reverse("invitation_cancel", args=[self.invitation.pk]),
        ]

    def test_admin_opens_pages(self):
        self.client.force_login(self.admin)
        for url in self.get_pages():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_other_roles_get_403(self):
        for user in (self.manager, self.assembler, self.both):
            self.client.force_login(user)
            for url in self.get_pages() + [reverse("staff_link")]:
                with self.subTest(user=user.username, url=url):
                    self.assertEqual(self.client.get(url).status_code, 403)
            for url in self.post_pages():
                with self.subTest(user=user.username, url=url, method="POST"):
                    self.assertEqual(self.client.post(url).status_code, 403)
        # Ничего не изменилось.
        self.blocked.refresh_from_db()
        self.invitation.refresh_from_db()
        self.assertFalse(self.blocked.is_active)
        self.assertFalse(self.invitation.is_cancelled)

    def test_anonymous_redirected_to_login(self):
        for url in self.get_pages() + self.post_pages():
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 302)
                self.assertIn(reverse("login"), response["Location"])

    def test_post_only_pages_reject_get(self):
        self.client.force_login(self.admin)
        for url in self.post_pages():
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 405)

    def test_admin_menu_only_for_admin(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("home")), reverse("staff_list"))
        self.client.force_login(self.manager)
        self.assertNotContains(self.client.get(reverse("home")), reverse("staff_list"))

    def test_django_admin_only_for_superuser(self):
        portal_admin = make_user("padmin", [ADMIN], is_staff=True)
        self.client.force_login(portal_admin)
        response = self.client.get("/admin/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login/", response["Location"])

        su = User.objects.create_superuser("su", password=PASSWORD)
        self.client.force_login(su)
        self.assertEqual(self.client.get("/admin/").status_code, 200)


class InvitationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])

    def accept(self, token, username="petrov", password=NEW_PASSWORD, client=None):
        client = client or self.client
        return client.post(
            reverse("invite_accept", args=[token]),
            {"username": username, "password1": password, "password2": password},
        )

    def test_admin_creates_invitation_and_sees_link_once(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("staff_invite"),
            {
                "last_name": "Иванов",
                "first_name": "Иван",
                "middle_name": "Иванович",
                "roles": [Group.objects.get(name=MANAGER).pk, Group.objects.get(name=ASSEMBLER).pk],
                "days": 3,
            },
        )
        # fetch_redirect_response=False: не открывать страницу заранее, иначе
        # единственный показ ссылки «израсходуется» внутри проверки.
        self.assertRedirects(response, reverse("staff_link"), fetch_redirect_response=False)
        invitation = Invitation.objects.get()
        self.assertEqual(invitation.created_by, self.admin)
        self.assertEqual(set(invitation.roles.values_list("name", flat=True)), {MANAGER, ASSEMBLER})
        self.assertAlmostEqual(
            invitation.expires_at - timezone.now(), timedelta(days=3), delta=timedelta(minutes=1)
        )

        page = self.client.get(reverse("staff_link"))
        self.assertContains(page, "Скопировать")
        url = page.context["url"]
        token = url.rstrip("/").rsplit("/", 1)[-1]
        # В базе хранится только отпечаток, не сама ссылка.
        self.assertEqual(invitation.token_hash, hash_token(token))
        self.assertNotEqual(invitation.token_hash, token)
        # Второй раз ссылка не показывается.
        self.assertRedirects(self.client.get(reverse("staff_link")), reverse("staff_list"))

    def test_invitation_requires_role(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("staff_invite"), {"last_name": "Иванов", "first_name": "Иван", "days": 3}
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Invitation.objects.exists())

    def test_accept_creates_user_with_roles(self):
        invitation, token = make_invitation(self.admin, roles=(MANAGER, ASSEMBLER), middle_name="Петрович")
        guest = Client()
        self.assertEqual(guest.get(reverse("invite_accept", args=[token])).status_code, 200)
        response = self.accept(token, client=guest)
        self.assertRedirects(response, reverse("home"))

        user = User.objects.get(username="petrov")
        self.assertEqual(user.get_full_name(), "Петров Пётр Петрович")
        self.assertEqual(user.created_by, self.admin)
        self.assertTrue(is_manager(user) and is_assembler(user))
        self.assertTrue(user.check_password(NEW_PASSWORD))
        invitation.refresh_from_db()
        self.assertTrue(invitation.is_used)
        self.assertEqual(invitation.user, user)
        self.assertTrue(is_logged_in(guest))

    def test_link_works_only_once(self):
        _, token = make_invitation(self.admin)
        self.accept(token, client=Client())
        self.assertEqual(self.client.get(reverse("invite_accept", args=[token])).status_code, 404)
        response = self.accept(token, username="second")
        self.assertEqual(response.status_code, 404)
        self.assertFalse(User.objects.filter(username="second").exists())

    def test_expired_link_does_not_work(self):
        invitation, token = make_invitation(self.admin)
        invitation.expires_at = timezone.now() - timedelta(seconds=1)
        invitation.save()
        self.assertEqual(self.client.get(reverse("invite_accept", args=[token])).status_code, 404)
        self.assertEqual(self.accept(token).status_code, 404)
        self.assertFalse(User.objects.filter(username="petrov").exists())

    def test_cancelled_link_does_not_work(self):
        invitation, token = make_invitation(self.admin)
        self.client.force_login(self.admin)
        self.client.post(reverse("invitation_cancel", args=[invitation.pk]))
        invitation.refresh_from_db()
        self.assertTrue(invitation.is_cancelled)
        self.client.logout()
        self.assertEqual(self.accept(token).status_code, 404)
        self.assertFalse(User.objects.filter(username="petrov").exists())

    def test_wrong_token_does_not_work(self):
        make_invitation(self.admin)
        self.assertEqual(self.client.get(reverse("invite_accept", args=["wrong"])).status_code, 404)

    def test_weak_password_rejected(self):
        _, token = make_invitation(self.admin)
        response = self.accept(token, password="12345")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="petrov").exists())

    def test_used_invitation_cannot_be_cancelled(self):
        invitation, token = make_invitation(self.admin)
        self.accept(token, client=Client())
        self.client.force_login(self.admin)
        self.client.post(reverse("invitation_cancel", args=[invitation.pk]))
        invitation.refresh_from_db()
        self.assertFalse(invitation.is_cancelled)


class PasswordResetTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.target = make_user("target", [ASSEMBLER])

    def reset(self, token, client=None):
        client = client or self.client
        return client.post(
            reverse("reset_password", args=[token]),
            {"new_password1": NEW_PASSWORD, "new_password2": NEW_PASSWORD},
        )

    def test_admin_creates_link(self):
        self.client.force_login(self.admin)
        response = self.client.post(reverse("user_reset_link", args=[self.target.pk]))
        self.assertRedirects(response, reverse("staff_link"), fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse("staff_link")), "/reset/")
        link = PasswordResetLink.objects.get()
        self.assertEqual(link.user, self.target)
        self.assertAlmostEqual(
            link.expires_at - timezone.now(), timedelta(hours=24), delta=timedelta(minutes=1)
        )

    def test_reset_changes_password_and_ends_old_sessions(self):
        phone = Client()
        phone.force_login(self.target)
        self.assertTrue(is_logged_in(phone))

        token = PasswordResetLink.create_for(self.target, created_by=self.admin)
        response = self.reset(token)
        self.assertRedirects(response, reverse("login"))
        self.target.refresh_from_db()
        self.assertTrue(self.target.check_password(NEW_PASSWORD))
        self.assertFalse(is_logged_in(phone))

    def test_link_works_only_once(self):
        token = PasswordResetLink.create_for(self.target, created_by=self.admin)
        self.reset(token)
        self.assertEqual(self.client.get(reverse("reset_password", args=[token])).status_code, 404)

    def test_expired_link_does_not_work(self):
        token = PasswordResetLink.create_for(self.target, created_by=self.admin)
        PasswordResetLink.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.reset(token).status_code, 404)
        self.target.refresh_from_db()
        self.assertTrue(self.target.check_password(PASSWORD))

    def test_new_link_cancels_old(self):
        old = PasswordResetLink.create_for(self.target, created_by=self.admin)
        new = PasswordResetLink.create_for(self.target, created_by=self.admin)
        self.assertEqual(self.client.get(reverse("reset_password", args=[old])).status_code, 404)
        self.assertEqual(self.client.get(reverse("reset_password", args=[new])).status_code, 200)

    def test_blocked_user_link_does_not_work(self):
        token = PasswordResetLink.create_for(self.target, created_by=self.admin)
        User.objects.filter(pk=self.target.pk).update(is_active=False)
        self.assertEqual(self.reset(token).status_code, 404)


class BlockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.target = make_user("target", [MANAGER], last_name="Сидоров", first_name="Сидор")

    def setUp(self):
        self.client.force_login(self.admin)

    def block(self, user=None):
        return self.client.post(reverse("user_block", args=[(user or self.target).pk]))

    def test_block_without_tails(self):
        target_client = Client()
        target_client.force_login(self.target)

        self.assertRedirects(self.block(), reverse("staff_list"))
        self.target.refresh_from_db()
        self.assertFalse(self.target.is_active)
        # Открытый вход завершён, войти заново нельзя.
        self.assertFalse(is_logged_in(target_client))
        self.assertFalse(Client().login(username="target", password=PASSWORD))
        response = Client().post(reverse("login"), {"username": "target", "password": PASSWORD})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)

    def test_unused_invitation_prevents_block(self):
        make_invitation(self.target)
        page = self.client.get(reverse("user_block", args=[self.target.pk]))
        self.assertContains(page, "Неиспользованные приглашения")
        self.assertContains(page, "Петров Пётр")
        self.block()
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_active)

    def test_expired_invitation_is_not_a_tail(self):
        invitation, _ = make_invitation(self.target)
        invitation.expires_at = timezone.now() - timedelta(seconds=1)
        invitation.save()
        self.block()
        self.target.refresh_from_db()
        self.assertFalse(self.target.is_active)

    def test_warehouse_manager_prevents_block(self):
        settings_obj = PortalSettings.load()
        settings_obj.warehouse_manager = self.target
        settings_obj.save()
        self.assertContains(self.client.get(reverse("user_block", args=[self.target.pk])), "Ответственный за склад")
        self.block()
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_active)

    def test_cannot_block_self(self):
        self.block(self.admin)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.is_active)

    def test_unblock(self):
        User.objects.filter(pk=self.target.pk).update(is_active=False)
        self.client.post(reverse("user_unblock", args=[self.target.pk]))
        self.target.refresh_from_db()
        self.assertTrue(self.target.is_active)

    def test_blocked_user_marked_and_not_assignable(self):
        User.objects.filter(pk=self.target.pk).update(is_active=False)
        self.target.refresh_from_db()
        rendered = Template("{% load people %}{{ u|person }}").render(Context({"u": self.target}))
        self.assertEqual(rendered, "Сидоров Сидор (уволен)")
        self.assertNotIn(self.target, User.objects.assignable())
        self.assertNotIn(self.target, PortalSettingsForm().fields["warehouse_manager"].queryset)


class RolesEditTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.target = make_user("target", [ASSEMBLER])

    def setUp(self):
        self.client.force_login(self.admin)

    def set_roles(self, user, names):
        ids = list(Group.objects.filter(name__in=names).values_list("pk", flat=True))
        return self.client.post(reverse("user_roles", args=[user.pk]), {"roles": ids})

    def test_change_roles(self):
        self.assertRedirects(self.set_roles(self.target, [MANAGER, ASSEMBLER]), reverse("staff_list"))
        self.assertEqual(set(self.target.groups.values_list("name", flat=True)), {MANAGER, ASSEMBLER})

    def test_at_least_one_role(self):
        self.assertEqual(self.set_roles(self.target, []).status_code, 200)
        self.assertTrue(self.target.groups.filter(name=ASSEMBLER).exists())

    def test_cannot_remove_last_admin(self):
        self.assertTrue(is_last_admin(self.admin))
        response = self.set_roles(self.admin, [MANAGER])
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "последний администратор")
        self.assertTrue(self.admin.groups.filter(name=ADMIN).exists())

    def test_can_remove_admin_when_another_exists(self):
        make_user("admin2", [ADMIN])
        # Сам себе снял администратора — страница «Сотрудники» ему больше недоступна,
        # поэтому отправляем на главную, а не на 403.
        self.assertRedirects(self.set_roles(self.admin, [MANAGER]), reverse("home"))
        self.assertFalse(self.admin.groups.filter(name=ADMIN).exists())


class SeedDemoTests(TestCase):
    @override_settings(DEBUG=False)
    def test_refuses_on_production(self):
        with self.assertRaises(CommandError):
            call_command("seed_demo", stdout=StringIO())
        self.assertFalse(User.objects.filter(username="admin_demo").exists())

    @override_settings(DEBUG=True)
    def test_creates_demo_users(self):
        call_command("seed_demo", "--password", PASSWORD, stdout=StringIO())
        call_command("seed_demo", "--password", PASSWORD, stdout=StringIO())  # повторно — без ошибок
        both = User.objects.get(username="manager_assembler_demo")
        self.assertTrue(is_manager(both) and is_assembler(both))
        self.assertTrue(is_admin(User.objects.get(username="admin_demo")))
        self.assertEqual(User.objects.filter(username__endswith="_demo").count(), 4)
