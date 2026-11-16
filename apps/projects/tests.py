from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.catalog.models import Item, Section
from apps.core.models import Comment
from apps.core.offboarding import get_tails
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER

from . import services
from .demo import seed_projects
from .history import project_history
from .models import DefaultStage, Project, ProductTemplate, ProjectStage, TemplateStage
from .signals import project_cancelled, project_returned
from .stages import ProjectStageSet, add_stage, move_stage, remove_stage

PASSWORD = "Test-pass-2026!"
S = Project.Status
ST = ProjectStage.Status
DEFAULT_NAMES = [
    "Подготовка компонентов и печать корпусных деталей",
    "Пайка основных узлов",
    "Установка на раму",
    "Прошивка",
    "Тестирование (проверка работы электроники в программе)",
    "Монтаж",
]


def make_user(username, roles=()):
    user = User.objects.create_user(username, password=PASSWORD)
    user.groups.set(Group.objects.filter(name__in=roles))
    return user


def names(qs):
    return [s.name for s in qs]


class ProjectsTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.manager = make_user("manager", [MANAGER])
        cls.assembler = make_user("assembler", [ASSEMBLER])
        cls.item = Item.objects.create(section=Section.PRODUCTS, name="Квадрокоптер К-1")
        cls.template = services.create_template(ProductTemplate(item=cls.item), cls.manager)

    def new_project(self, template=None, **fields):
        data = {"name": "Проект", "deadline": timezone.localdate() + timedelta(days=10), "manager": self.manager}
        data.update(fields)
        return services.create_project(Project(template=template, **data), self.manager)

    def project_in(self, status, verified=False):
        project = self.new_project(self.template)
        Project.objects.filter(pk=project.pk).update(status=status, is_verified=verified)
        project.refresh_from_db()
        return project


class StageCopyTests(ProjectsTestCase):
    def test_default_stages_created_by_migration(self):
        self.assertEqual(names(DefaultStage.objects.all()), DEFAULT_NAMES)

    def test_template_gets_default_stages(self):
        self.assertEqual(names(self.template.stages.all()), DEFAULT_NAMES)

    def test_project_copies_template_stages(self):
        add_stage_to_template = TemplateStage.objects.create(template=self.template, name="Упаковка", order=99)
        project = self.new_project(self.template)
        self.assertEqual(names(project.active_stages()), DEFAULT_NAMES + [add_stage_to_template.name])
        self.assertEqual([s.order for s in project.active_stages()], list(range(1, 8)))
        self.assertTrue(all(s.status == ST.NOT_STARTED for s in project.active_stages()))
        self.assertEqual(project.status, S.PLANNED)

    def test_project_independent_from_template(self):
        project = self.new_project(self.template)
        # Меняем шаблон: переименовываем, удаляем этап, добавляем новый.
        first = self.template.stages.first()
        first.name = "Новое название"
        first.save()
        self.template.stages.last().delete()
        TemplateStage.objects.create(template=self.template, name="Лишний", order=50)
        self.template.description = "Изменено"
        self.template.save()
        project.refresh_from_db()
        self.assertEqual(names(project.active_stages()), DEFAULT_NAMES)

    def test_template_independent_from_project(self):
        project = self.new_project(self.template)
        remove_stage(ProjectStageSet(project), project.active_stages().first().pk, self.manager)
        self.assertEqual(names(self.template.stages.all()), DEFAULT_NAMES)

    def test_project_without_template_uses_default_stages(self):
        project = self.new_project(None)
        self.assertIsNone(project.template)
        self.assertEqual(names(project.active_stages()), DEFAULT_NAMES)

    def test_changing_default_stages_does_not_touch_existing_template(self):
        DefaultStage.objects.all().delete()
        DefaultStage.objects.create(name="Один", order=1)
        self.assertEqual(names(self.template.stages.all()), DEFAULT_NAMES)

    def test_create_is_atomic(self):
        """Если копирование этапов упало — проекта тоже нет."""
        with mock.patch.object(ProjectStage.objects, "create", side_effect=RuntimeError("сбой")):
            with self.assertRaises(RuntimeError):
                self.new_project(self.template, name="Атомарный")
        self.assertFalse(Project.objects.filter(name="Атомарный").exists())

    def test_unavailable_template_rejected(self):
        Item.objects.filter(pk=self.item.pk).update(is_discontinued=True)
        self.template.item.refresh_from_db()
        with self.assertRaises(services.TransitionError):
            self.new_project(self.template)

    def test_create_project_via_page(self):
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("project_create"),
            {
                "template": self.template.pk,
                "name": "Партия 7",
                "kind": Project.Kind.PROTOTYPE,
                "quantity": 3,
                "deadline": "2026-12-31",
                "manager": self.manager.pk,
            },
        )
        project = Project.objects.get(name="Партия 7")
        self.assertRedirects(response, project.get_absolute_url())
        self.assertEqual(project.created_by, self.manager)
        self.assertEqual(project.active_stages().count(), 6)


class ProjectStatusMatrixTests(ProjectsTestCase):
    """Роль × переход статуса проекта (через сервис)."""

    def expected(self, user, current, new, verified):
        if user in (self.assembler,):
            return False
        if new not in services.PROJECT_TRANSITIONS[current]:
            return False
        if new == S.CANCELLED and user != self.admin:
            return False
        if new == S.DONE and not verified:
            return False
        return True

    def test_matrix(self):
        for user in (self.admin, self.manager, self.assembler):
            for current in S:
                for new in S:
                    if new == current:
                        continue
                    for verified in (False, True):
                        with self.subTest(user=user.username, current=current.value, new=new.value, verified=verified):
                            project = self.project_in(current, verified)
                            allowed = self.expected(user, current, new, verified)
                            if allowed:
                                services.change_project_status(user, project, new)
                                project.refresh_from_db()
                                self.assertEqual(project.status, new)
                            else:
                                with self.assertRaises((PermissionDenied, services.TransitionError)):
                                    services.change_project_status(user, project, new)
                                project.refresh_from_db()
                                self.assertEqual(project.status, current)

    def test_closed_projects_cannot_be_reopened(self):
        for closed in (S.DONE, S.CANCELLED):
            project = self.project_in(closed, verified=True)
            self.assertEqual(services.allowed_project_statuses(self.admin, project), [])

    def test_assembler_gets_403_on_status_page(self):
        project = self.project_in(S.PLANNED)
        self.client.force_login(self.assembler)
        response = self.client.post(reverse("project_status", args=[project.pk]), {"status": S.IN_PROGRESS})
        self.assertEqual(response.status_code, 403)

    def test_manager_changes_status_via_page(self):
        project = self.project_in(S.PLANNED)
        self.client.force_login(self.manager)
        self.client.post(reverse("project_status", args=[project.pk]), {"status": S.IN_PROGRESS})
        project.refresh_from_db()
        self.assertEqual(project.status, S.IN_PROGRESS)


class CancelTests(ProjectsTestCase):
    def test_only_admin_cancels(self):
        project = self.project_in(S.IN_PROGRESS)
        with self.assertRaises(PermissionDenied):
            services.change_project_status(self.manager, project, S.CANCELLED)
        services.change_project_status(self.admin, project, S.CANCELLED)
        project.refresh_from_db()
        self.assertEqual(project.status, S.CANCELLED)

    def test_cancel_page_forbidden_for_manager(self):
        project = self.project_in(S.IN_PROGRESS)
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("project_cancel", args=[project.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("project_cancel", args=[project.pk])).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("project_status", args=[project.pk]), {"status": S.CANCELLED, "confirm": "1"}).status_code,
            403,
        )
        project.refresh_from_db()
        self.assertEqual(project.status, S.IN_PROGRESS)

    def test_cancel_requires_confirmation(self):
        project = self.project_in(S.IN_PROGRESS)
        self.client.force_login(self.admin)
        response = self.client.post(reverse("project_status", args=[project.pk]), {"status": S.CANCELLED})
        self.assertRedirects(response, reverse("project_cancel", args=[project.pk]))
        project.refresh_from_db()
        self.assertEqual(project.status, S.IN_PROGRESS)
        self.assertContains(self.client.get(reverse("project_cancel", args=[project.pk])), "Вернуть его будет нельзя")
        self.client.post(reverse("project_cancel", args=[project.pk]))
        project.refresh_from_db()
        self.assertEqual(project.status, S.CANCELLED)

    def test_cancel_sends_signal(self):
        project = self.project_in(S.PLANNED)
        handler = mock.Mock()
        project_cancelled.connect(handler)
        try:
            services.change_project_status(self.admin, project, S.CANCELLED)
        finally:
            project_cancelled.disconnect(handler)
        handler.assert_called_once()
        self.assertEqual(handler.call_args.kwargs["project"].pk, project.pk)

    def test_cancelled_goes_to_archive(self):
        project = self.project_in(S.CANCELLED)
        self.client.force_login(self.assembler)
        self.assertNotContains(self.client.get(reverse("projects")), project.name + "<")
        self.assertContains(self.client.get(reverse("projects_archive")), project.name)


class VerifyAndReturnTests(ProjectsTestCase):
    def test_verify_then_done(self):
        project = self.project_in(S.IN_PROGRESS)
        with self.assertRaises(services.TransitionError):
            services.change_project_status(self.manager, project, S.DONE)
        services.verify_project(self.manager, project)
        project.refresh_from_db()
        self.assertTrue(project.is_verified)
        self.assertEqual(project.verified_by, self.manager)
        services.change_project_status(self.manager, project, S.DONE)

    def test_assembler_cannot_verify_or_return(self):
        project = self.project_in(S.IN_PROGRESS)
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.post(reverse("project_verify", args=[project.pk])).status_code, 403)
        self.assertEqual(
            self.client.post(reverse("project_return", args=[project.pk]), {"comment": "x"}).status_code, 403
        )

    def test_return_requires_comment(self):
        project = self.project_in(S.PAUSED, verified=True)
        for empty in ("", "   \n "):
            with self.assertRaises(services.TransitionError):
                services.return_project(self.manager, project, empty)
        project.refresh_from_db()
        self.assertTrue(project.is_verified)
        self.assertEqual(project.status, S.PAUSED)

    def test_return_via_page_without_comment_shows_error(self):
        project = self.project_in(S.IN_PROGRESS, verified=True)
        self.client.force_login(self.manager)
        response = self.client.post(reverse("project_return", args=[project.pk]), {"comment": ""})
        self.assertContains(response, "Напишите, что нужно исправить")
        project.refresh_from_db()
        self.assertTrue(project.is_verified)

    def test_return_resets_mark_and_status(self):
        project = self.project_in(S.PAUSED, verified=True)
        handler = mock.Mock()
        project_returned.connect(handler)
        try:
            services.return_project(self.admin, project, "Перепаять разъём питания")
        finally:
            project_returned.disconnect(handler)
        project.refresh_from_db()
        self.assertFalse(project.is_verified)
        self.assertIsNone(project.verified_by)
        self.assertEqual(project.status, S.IN_PROGRESS)
        comment = Comment.objects.get(object_id=project.pk, label=services.RETURN_LABEL)
        self.assertEqual(comment.text, "Перепаять разъём питания")
        self.assertEqual(comment.created_by, self.admin)
        handler.assert_called_once()

    def test_no_review_for_closed_or_planned(self):
        for status in (S.PLANNED, S.DONE, S.CANCELLED):
            project = self.project_in(status)
            with self.assertRaises(services.TransitionError):
                services.verify_project(self.manager, project)
            with self.assertRaises(services.TransitionError):
                services.return_project(self.manager, project, "Комментарий")


class StageStatusTests(ProjectsTestCase):
    def setUp(self):
        self.project = self.project_in(S.IN_PROGRESS)
        self.stage = self.project.active_stages().first()

    def test_matrix(self):
        cases = [
            (self.admin, False, True),
            (self.manager, False, True),
            (self.assembler, False, False),
            (self.assembler, True, True),  # сборщик с задачами в проекте
        ]
        for user, has_tasks, allowed in cases:
            for new in ST:
                with self.subTest(user=user.username, has_tasks=has_tasks, new=new.value):
                    ProjectStage.objects.filter(pk=self.stage.pk).update(status=ST.NOT_STARTED)
                    with mock.patch.object(services, "has_tasks_in_project", return_value=has_tasks):
                        if allowed:
                            services.change_stage_status(user, self.stage, new)
                            self.stage.refresh_from_db()
                            self.assertEqual(self.stage.status, new)
                        else:
                            with self.assertRaises(PermissionDenied):
                                services.change_stage_status(user, self.stage, new)

    def test_assembler_without_tasks_gets_403(self):
        self.client.force_login(self.assembler)
        response = self.client.post(reverse("stage_status", args=[self.stage.pk]), {"status": ST.DONE})
        self.assertEqual(response.status_code, 403)

    def test_assembler_with_tasks_via_page(self):
        self.client.force_login(self.assembler)
        with mock.patch.object(services, "has_tasks_in_project", return_value=True):
            self.client.post(reverse("stage_status", args=[self.stage.pk]), {"status": ST.IN_PROGRESS})
        self.stage.refresh_from_db()
        self.assertEqual(self.stage.status, ST.IN_PROGRESS)

    def test_closed_project_stages_frozen(self):
        Project.objects.filter(pk=self.project.pk).update(status=S.DONE)
        with self.assertRaises(services.TransitionError):
            services.change_stage_status(self.admin, self.stage, ST.DONE)

    def test_done_warns_about_open_tasks_but_allows(self):
        self.client.force_login(self.manager)
        url = reverse("stage_status", args=[self.stage.pk])
        with mock.patch.object(services, "open_tasks_for_stage", return_value=["Припаять моторы"]):
            response = self.client.post(url, {"status": ST.DONE})
            self.assertContains(response, "Припаять моторы")
            self.stage.refresh_from_db()
            self.assertEqual(self.stage.status, ST.NOT_STARTED)
            self.client.post(url, {"status": ST.DONE, "confirm": "1"})
        self.stage.refresh_from_db()
        self.assertEqual(self.stage.status, ST.DONE)

    def test_done_without_open_tasks_no_warning(self):
        self.client.force_login(self.manager)
        response = self.client.post(reverse("stage_status", args=[self.stage.pk]), {"status": ST.DONE})
        self.assertEqual(response.status_code, 302)


class StageEditorTests(ProjectsTestCase):
    def setUp(self):
        self.project = self.project_in(S.IN_PROGRESS)

    def url(self, name, kind="project", owner=None, **extra):
        kwargs = {"kind": kind, "owner": self.project.pk if owner is None else owner, **extra}
        return reverse(name, kwargs=kwargs)

    def test_add_insert_move(self):
        stage_set = ProjectStageSet(self.project)
        first = self.project.active_stages().first()
        add_stage(stage_set, self.manager, "В конец")
        add_stage(stage_set, self.manager, "Вставлен вторым", after_id=first.pk)
        result = names(self.project.active_stages())
        self.assertEqual(result[1], "Вставлен вторым")
        self.assertEqual(result[-1], "В конец")
        move_stage(stage_set, first.pk, "down")
        self.assertEqual(names(self.project.active_stages())[:2], ["Вставлен вторым", first.name])
        self.assertEqual([s.order for s in self.project.active_stages()], list(range(1, 9)))

    def test_remove_is_soft_and_in_history(self):
        stage = self.project.active_stages().last()
        self.client.force_login(self.manager)
        self.client.post(self.url("stage_remove", stage=stage.pk))
        stage.refresh_from_db()
        self.assertTrue(stage.is_removed)
        self.assertEqual(stage.removed_by, self.manager)
        self.assertEqual(self.project.active_stages().count(), 5)
        entries = project_history(self.project)
        removal = [e for e in entries if "удалён" in e["lines"]]
        self.assertEqual(len(removal), 1)
        self.assertEqual(removal[0]["user"], self.manager)
        self.assertIn(stage.name, removal[0]["subject"])
        response = self.client.get(reverse("project_history", args=[self.project.pk]))
        self.assertContains(response, "удалён")

    def test_htmx_returns_editor_only(self):
        self.client.force_login(self.manager)
        response = self.client.post(self.url("stage_add"), {"name": "Новый"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, 'id="stage-editor"')
        self.assertNotContains(response, "<html")

    def test_empty_name_rejected(self):
        self.client.force_login(self.manager)
        self.client.post(self.url("stage_add"), {"name": "   "})
        self.assertEqual(self.project.active_stages().count(), 6)

    def test_assembler_403(self):
        stage = self.project.active_stages().first()
        self.client.force_login(self.assembler)
        for url in (
            self.url("stage_editor"),
            self.url("stage_add"),
            self.url("stage_rename", stage=stage.pk),
            self.url("stage_move", stage=stage.pk, direction="up"),
            self.url("stage_remove", stage=stage.pk),
            self.url("stage_editor", kind="template", owner=self.template.pk),
            self.url("stage_add", kind="template", owner=self.template.pk),
        ):
            with self.subTest(url=url):
                method = self.client.get if url.endswith(f"/{self.project.pk}/") or url.endswith(f"/{self.template.pk}/") else self.client.post
                self.assertEqual(method(url, {"name": "x"}).status_code, 403)

    def test_default_stages_only_admin(self):
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(self.url("stage_editor", kind="default", owner=0)).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url("stage_editor", kind="default", owner=0)).status_code, 200)
        self.client.post(self.url("stage_add", kind="default", owner=0), {"name": "Упаковка"})
        self.assertEqual(DefaultStage.objects.last().name, "Упаковка")

    def test_closed_project_editor_forbidden(self):
        Project.objects.filter(pk=self.project.pk).update(status=S.CANCELLED)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(self.url("stage_editor")).status_code, 403)

    def test_template_editor_rename(self):
        stage = self.template.stages.first()
        self.client.force_login(self.manager)
        self.client.post(
            self.url("stage_rename", kind="template", owner=self.template.pk, stage=stage.pk),
            {"name": "Подготовка", "description": "Описание"},
        )
        stage.refresh_from_db()
        self.assertEqual((stage.name, stage.description), ("Подготовка", "Описание"))

    def test_foreign_stage_not_editable(self):
        """Этап другого проекта через чужой адрес не меняется."""
        other = self.new_project(self.template, name="Другой")
        stage = other.active_stages().first()
        self.client.force_login(self.manager)
        response = self.client.post(self.url("stage_remove", stage=stage.pk))
        self.assertEqual(response.status_code, 404)


class CommentTests(ProjectsTestCase):
    def setUp(self):
        self.project = self.project_in(S.IN_PROGRESS)
        self.add_url = reverse("comment_add", args=["projects.project", self.project.pk])

    def test_everyone_can_comment(self):
        for user in (self.assembler, self.manager):
            self.client.force_login(user)
            self.client.post(self.add_url, {"text": f"от {user.username}"})
        texts = [c.text for c in Comment.objects.all()]
        self.assertEqual(texts, ["от manager", "от assembler"])  # новые сверху

    def test_stage_comment(self):
        stage = self.project.active_stages().first()
        self.client.force_login(self.assembler)
        self.client.post(reverse("comment_add", args=["projects.projectstage", stage.pk]), {"text": "Готово наполовину"})
        self.assertContains(self.client.get(reverse("stage_detail", args=[stage.pk])), "Готово наполовину")

    def test_empty_rejected_and_unknown_target_404(self):
        self.client.force_login(self.assembler)
        self.client.post(self.add_url, {"text": "  "})
        self.assertFalse(Comment.objects.exists())
        response = self.client.post(reverse("comment_add", args=["accounts.user", self.admin.pk]), {"text": "x"})
        self.assertEqual(response.status_code, 404)

    def test_author_edits_within_day(self):
        self.client.force_login(self.assembler)
        self.client.post(self.add_url, {"text": "Опечатка"})
        comment = Comment.objects.get()
        self.client.post(reverse("comment_edit", args=[comment.pk]), {"text": "Исправлено"})
        comment.refresh_from_db()
        self.assertEqual(comment.text, "Исправлено")
        self.assertIsNotNone(comment.edited_at)

    def test_cannot_edit_after_day_or_others(self):
        self.client.force_login(self.assembler)
        self.client.post(self.add_url, {"text": "Старый"})
        comment = Comment.objects.get()
        # Чужой — даже руководитель — править не может.
        self.client.force_login(self.manager)
        self.assertEqual(self.client.post(reverse("comment_edit", args=[comment.pk]), {"text": "x"}).status_code, 403)
        # Через сутки — и автор не может.
        Comment.objects.filter(pk=comment.pk).update(created_at=timezone.now() - timedelta(days=1, minutes=1))
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.post(reverse("comment_edit", args=[comment.pk]), {"text": "x"}).status_code, 403)
        comment.refresh_from_db()
        self.assertEqual(comment.text, "Старый")

    def test_manager_hides_assembler_does_not_see(self):
        self.client.force_login(self.assembler)
        self.client.post(self.add_url, {"text": "Лишнее сообщение"})
        comment = Comment.objects.get()
        self.assertEqual(self.client.post(reverse("comment_hide", args=[comment.pk])).status_code, 403)
        self.client.force_login(self.manager)
        self.client.post(reverse("comment_hide", args=[comment.pk]))
        comment.refresh_from_db()
        self.assertTrue(comment.is_hidden)
        self.assertEqual(comment.hidden_by, self.manager)
        self.assertContains(self.client.get(self.project.get_absolute_url()), "Лишнее сообщение")
        self.client.force_login(self.assembler)
        self.assertNotContains(self.client.get(self.project.get_absolute_url()), "Лишнее сообщение")
        # Не удалён из базы.
        self.assertTrue(Comment.objects.filter(pk=comment.pk).exists())

    def test_htmx_add_returns_block(self):
        self.client.force_login(self.assembler)
        response = self.client.post(self.add_url, {"text": "Через HTMX"}, HTTP_HX_REQUEST="true")
        self.assertContains(response, 'id="comments"')
        self.assertContains(response, "Через HTMX")


class PagesTests(ProjectsTestCase):
    def test_assembler_views_everything_without_buttons(self):
        project = self.project_in(S.IN_PROGRESS)
        stage = project.active_stages().first()
        self.client.force_login(self.assembler)
        for url in (
            reverse("projects"),
            reverse("projects_archive"),
            reverse("templates_list"),
            reverse("template_detail", args=[self.template.pk]),
            project.get_absolute_url(),
            reverse("project_history", args=[project.pk]),
            stage.get_absolute_url(),
        ):
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "+ Проект")
                self.assertNotContains(response, "Отменить проект")
                self.assertNotContains(response, "→ ")

    def test_assembler_cannot_create_or_edit(self):
        project = self.project_in(S.PLANNED)
        self.client.force_login(self.assembler)
        for url in (
            reverse("project_create"),
            reverse("project_edit", args=[project.pk]),
            reverse("template_create"),
            reverse("template_edit", args=[self.template.pk]),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, {"name": "x"}).status_code, 403)

    def test_list_shows_progress(self):
        project = self.project_in(S.IN_PROGRESS)
        services.change_stage_status(self.manager, project.active_stages().first(), ST.DONE)
        self.client.force_login(self.manager)
        self.assertContains(self.client.get(reverse("projects")), "Выполнено 1 из 6 этапов")

    def test_manager_sees_admin_only_cancel_hidden(self):
        project = self.project_in(S.IN_PROGRESS)
        self.client.force_login(self.manager)
        response = self.client.get(project.get_absolute_url())
        self.assertContains(response, "Вернуть в работу")
        self.assertNotContains(response, "Отменить проект")
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(project.get_absolute_url()), "Отменить проект")

    def test_offboarding_tail(self):
        project = self.project_in(S.IN_PROGRESS)
        titles = [t.title for t in get_tails(self.manager)]
        self.assertIn("Проекты, где он ответственный руководитель", titles)
        Project.objects.filter(pk=project.pk).update(status=S.DONE)
        Project.objects.filter(manager=self.manager).update(status=S.DONE)
        self.assertNotIn("Проекты, где он ответственный руководитель", [t.title for t in get_tails(self.manager)])

    def test_seed_projects_repeatable(self):
        Item.objects.create(section=Section.PRODUCTS, name="Квадрокоптер учебный К-1")
        first = seed_projects(self.manager)
        self.assertEqual(first, (1, 2))
        self.assertEqual(seed_projects(self.manager), (0, 0))
        busy = Project.objects.get(name="К-1, партия 1 (10 шт.)")
        self.assertEqual(busy.status, S.IN_PROGRESS)
        self.assertEqual(busy.active_stages().filter(status=ST.DONE).count(), 2)
