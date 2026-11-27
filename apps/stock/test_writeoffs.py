"""Шаг 8: списание под задачу, подтверждение, возврат, расхождения, сканер."""
import threading
import uuid
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import connection
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.catalog.models import Item, Section
from apps.core.offboarding import get_tails
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER
from apps.projects import services as project_services
from apps.projects.models import Project
from apps.tasks import services as task_services
from apps.tasks.models import Task

from . import services
from .models import Box, Discrepancy, StockOperation
from .services import StockError
from .signals import discrepancy_reported, writeoff_needs_confirmation
from .tests import RolesExistMixin, StockTestCase, check_stock_ok, make_user

K = StockOperation.Kind
C = StockOperation.Confirmation
T = Task.Status


class WriteoffTestCase(StockTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.manager2 = make_user("manager2", [MANAGER])
        cls.other = make_user("other", [ASSEMBLER])
        cls.boss = make_user("boss", [MANAGER, ASSEMBLER])  # руководитель и сборщик сразу
        project = Project(name="Проект А", deadline=timezone.localdate() + timedelta(days=30), manager=cls.manager)
        cls.project = project_services.create_project(project, cls.manager)

    def new_task(self, assignees=None, status=T.NEW, project="default", **fields):
        project = self.project if project == "default" else project
        data = {"title": "Пайка", "deadline": timezone.localdate() + timedelta(days=5), "project": project}
        if project is None:
            data["manager"] = self.manager2
        data.update(fields)
        task = task_services.create_task(self.manager, Task(**data), assignees or [self.assembler])
        if status != T.NEW:
            Task.objects.filter(pk=task.pk).update(status=status)
            task.refresh_from_db()
        return task

    def setUp(self):
        self.box = self.new_box(250)
        self.task = self.new_task()

    def take(self, quantity=10, user=None, task=None, box=None, token=None):
        return services.issue_to_task(user or self.assembler, box or self.box, task or self.task, quantity, token)

    def quantity(self, box=None):
        (box or self.box).refresh_from_db()
        return (box or self.box).quantity


# --- Списание ---------------------------------------------------------------------


class IssueTests(WriteoffTestCase):
    def test_assembler_takes_for_own_task(self):
        calls = self.catch(writeoff_needs_confirmation)
        op = self.take(10)
        self.assertEqual(self.quantity(), 240)  # остаток уменьшился сразу
        self.assertEqual((op.kind, op.quantity_change, op.quantity_after), (K.ISSUE, -10, 240))
        self.assertEqual(op.confirmation, C.PENDING)
        self.assertEqual(op.task, self.task)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["operation"], op)

    def test_assembler_cannot_take_for_foreign_task(self):
        foreign = self.new_task(assignees=[self.other])
        with self.assertRaises(PermissionDenied):
            self.take(user=self.assembler, task=foreign)
        self.assertEqual(self.quantity(), 250)

    def test_task_choice_lists(self):
        mine = self.task
        foreign = self.new_task(assignees=[self.other])
        done = self.new_task(status=T.DONE)
        self.assertEqual(set(services.issue_tasks(self.assembler)), {mine})
        manager_tasks = set(services.issue_tasks(self.manager))
        self.assertTrue({mine, foreign} <= manager_tasks)
        self.assertNotIn(done, manager_tasks)

    def test_not_into_closed_or_cancelled_task(self):
        for status in (T.DONE, T.CANCELLED):
            task = self.new_task(status=status)
            with self.assertRaises(StockError):
                self.take(task=task)
            with self.assertRaises(StockError):
                self.take(user=self.manager, task=task)
        self.assertEqual(self.quantity(), 250)

    def test_cannot_take_more_than_in_box(self):
        with self.assertRaises(StockError):
            self.take(251)
        self.take(250)
        self.assertEqual(self.quantity(), 0)
        with self.assertRaises(StockError):
            self.take(1)

    def test_bad_quantity(self):
        for bad in (0, -5, "abc", ""):
            with self.assertRaises(StockError):
                self.take(bad)

    def test_manager_confirmed_at_once(self):
        calls = self.catch(writeoff_needs_confirmation)
        op = self.take(5, user=self.manager2, task=self.task)
        self.assertEqual(op.confirmation, C.CONFIRMED)
        self.assertEqual(op.confirmed_by, self.manager2)
        self.assertEqual(calls, [])

    def test_self_confirmation_for_manager_assembler(self):
        own = self.new_task(assignees=[self.boss])
        calls = self.catch(writeoff_needs_confirmation)
        op = self.take(5, user=self.boss, task=own)
        self.assertEqual(op.confirmation, C.CONFIRMED)
        self.assertEqual(op.confirmed_by, self.boss)
        self.assertEqual(calls, [])
        self.assertFalse(services.pending_for(self.manager).exists())

    def test_admin_confirmed_at_once(self):
        admin = make_user("admin2", [ADMIN])
        self.assertEqual(self.take(5, user=admin).confirmation, C.CONFIRMED)


# --- Подтверждение и отклонение -------------------------------------------------


class ConfirmationTests(WriteoffTestCase):
    def test_responsible_manager_confirms(self):
        op = self.take(10)
        self.assertEqual(list(services.pending_for(self.manager)), [op])
        services.confirm_issue(self.manager, op)
        op.refresh_from_db()
        self.assertEqual((op.confirmation, op.confirmed_by), (C.CONFIRMED, self.manager))
        self.assertEqual(self.quantity(), 240)
        self.assertFalse(services.pending_for(self.manager).exists())

    def test_task_without_project_uses_task_manager(self):
        task = self.new_task(project=None)  # руководитель задачи — manager2
        op = self.take(3, task=task)
        self.assertEqual(list(services.pending_for(self.manager2)), [op])
        self.assertFalse(services.pending_for(self.manager).exists())
        with self.assertRaises(PermissionDenied):
            services.confirm_issue(self.manager, op)
        services.confirm_issue(self.manager2, op)

    def test_other_manager_and_assembler_cannot_confirm(self):
        op = self.take(10)
        for user in (self.manager2, self.assembler, self.other):
            with self.assertRaises(PermissionDenied):
                services.confirm_issue(user, op)
            with self.assertRaises(PermissionDenied):
                services.reject_issue(user, op)
        self.assertFalse(services.pending_for(self.manager2).exists())
        self.assertFalse(services.pending_for(self.assembler).exists())

    def test_admin_confirms_any(self):
        op = self.take(10)
        self.assertIn(op, services.pending_for(self.admin))
        services.confirm_issue(self.admin, op)

    def test_reject_returns_quantity(self):
        op = self.take(10)
        services.reject_issue(self.manager, op)
        self.assertEqual(self.quantity(), 250)
        op.refresh_from_db()
        self.assertEqual(op.confirmation, C.REJECTED)
        back = StockOperation.objects.get(kind=K.REJECT)
        self.assertEqual((back.quantity_change, back.source_operation, back.reason), (10, op, ""))
        self.assertIn("Расхождений нет", check_stock_ok())

    def test_reject_after_partial_return_returns_only_rest(self):
        op = self.take(10)
        services.return_to_box(self.assembler, op, 4)
        services.reject_issue(self.manager, op)
        self.assertEqual(self.quantity(), 250)  # не 254
        self.assertEqual(StockOperation.objects.get(kind=K.REJECT).quantity_change, 6)
        self.assertIn("Расхождений нет", check_stock_ok())

    def test_cannot_process_twice(self):
        op = self.take(10)
        services.confirm_issue(self.manager, op)
        with self.assertRaises(StockError):
            services.confirm_issue(self.manager, op)
        with self.assertRaises(StockError):
            services.reject_issue(self.manager, op)
        self.assertEqual(self.quantity(), 240)

    def test_confirm_many(self):
        ops = [self.take(1), self.take(2), self.take(3)]
        services.confirm_issue(self.manager, ops[0])
        self.assertEqual(services.confirm_many(self.manager, ops), 2)  # первое уже было подтверждено
        self.assertFalse(services.pending_for(self.manager).exists())

    def test_confirm_many_refuses_foreign_before_changes(self):
        mine = self.take(1)
        foreign = self.take(1, task=self.new_task(project=None))  # ответственный — manager2
        with self.assertRaises(PermissionDenied):
            services.confirm_many(self.manager, [mine, foreign])
        mine.refresh_from_db()
        self.assertEqual(mine.confirmation, C.PENDING)

    def test_only_confirmation_fields_may_change(self):
        op = self.take(10)
        op.quantity_change = -1
        with self.assertRaises(ValidationError):
            op.save()
        with self.assertRaises(ValidationError):
            op.save(update_fields=["quantity_change"])
        with self.assertRaises(ValidationError):
            op.delete()


# --- Возврат --------------------------------------------------------------------


class ReturnTests(WriteoffTestCase):
    def test_return_into_same_box_without_confirmation(self):
        op = self.take(10)
        back = services.return_to_box(self.assembler, op, 3)
        self.assertEqual((back.kind, back.quantity_change, back.box, back.task), (K.RETURN, 3, self.box, self.task))
        self.assertEqual(back.confirmation, "")
        self.assertEqual(self.quantity(), 243)
        self.assertEqual(services.returnable(op), 7)

    def test_not_more_than_taken(self):
        op = self.take(10)
        with self.assertRaises(StockError):
            services.return_to_box(self.assembler, op, 11)
        services.return_to_box(self.assembler, op, 6)
        with self.assertRaises(StockError):
            services.return_to_box(self.assembler, op, 5)
        services.return_to_box(self.assembler, op, 4)
        with self.assertRaises(StockError):
            services.return_to_box(self.assembler, op, 1)
        self.assertEqual(self.quantity(), 250)

    def test_limit_is_per_issue(self):
        first, second = self.take(5), self.take(5)
        with self.assertRaises(StockError):
            services.return_to_box(self.assembler, first, 6)
        services.return_to_box(self.assembler, first, 5)
        services.return_to_box(self.assembler, second, 5)
        self.assertEqual(self.quantity(), 250)

    def test_not_after_rejection(self):
        op = self.take(10)
        services.reject_issue(self.manager, op)
        with self.assertRaises(StockError):
            services.return_to_box(self.assembler, op, 1)
        self.assertEqual(self.quantity(), 250)

    def test_allowed_after_task_done(self):
        op = self.take(10)
        Task.objects.filter(pk=self.task.pk).update(status=T.DONE)
        services.return_to_box(self.assembler, op, 2)
        self.assertEqual(self.quantity(), 242)

    def test_stranger_cannot_return(self):
        op = self.take(10)
        with self.assertRaises(PermissionDenied):
            services.return_to_box(self.other, op, 1)
        services.return_to_box(self.manager2, op, 1)  # руководитель может

    def test_only_issue_can_be_returned(self):
        op = self.take(10)
        back = services.return_to_box(self.assembler, op, 1)
        with self.assertRaises(StockError):
            services.return_to_box(self.assembler, back, 1)


# --- Двойная отправка -------------------------------------------------------------


class DoubleSubmitTests(WriteoffTestCase):
    def test_service_same_token_once(self):
        token = uuid.uuid4()
        first = self.take(10, token=token)
        second = self.take(10, token=token)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(self.quantity(), 240)
        self.assertEqual(StockOperation.objects.filter(kind=K.ISSUE).count(), 1)

    def test_issue_form_posted_twice(self):
        self.client.force_login(self.assembler)
        url = reverse("box_issue", args=[self.box.code])
        data = {"task": self.task.pk, "quantity": 10, "token": str(uuid.uuid4())}
        r1 = self.client.post(url, data)
        r2 = self.client.post(url, data)
        self.assertEqual(StockOperation.objects.filter(kind=K.ISSUE).count(), 1)
        self.assertEqual(self.quantity(), 240)
        self.assertEqual(r1.url, r2.url)  # обе ведут на одно и то же подтверждение
        page = self.client.get(r1.url)
        self.assertContains(page, "Списано 10 шт.")
        self.assertContains(page, "осталось 240")
        self.assertContains(page, "Сканировать следующую")

    def test_return_form_posted_twice(self):
        op = self.take(10)
        self.client.force_login(self.assembler)
        url = reverse("stock_op_return", args=[op.pk])
        data = {"quantity": 3, "token": str(uuid.uuid4())}
        self.client.post(url, data)
        self.client.post(url, data)
        self.assertEqual(StockOperation.objects.filter(kind=K.RETURN).count(), 1)
        self.assertEqual(self.quantity(), 243)

    def test_discrepancy_form_posted_twice(self):
        self.client.force_login(self.assembler)
        url = reverse("box_discrepancy", args=[self.box.code])
        data = {"actual": 200, "comment": "", "token": str(uuid.uuid4())}
        self.client.post(url, data)
        self.client.post(url, data)
        self.assertEqual(Discrepancy.objects.count(), 1)

    def test_form_without_token_rejected(self):
        self.client.force_login(self.assembler)
        r = self.client.post(reverse("box_issue", args=[self.box.code]), {"task": self.task.pk, "quantity": 1})
        self.assertEqual(r.status_code, 200)
        self.assertFalse(StockOperation.objects.filter(kind=K.ISSUE).exists())


# --- Расхождения ------------------------------------------------------------------


class DiscrepancyTests(WriteoffTestCase):
    def test_report_does_not_change_quantity(self):
        calls = self.catch(discrepancy_reported)
        d = services.report_discrepancy(self.assembler, self.box, 200, " коробка вскрыта ")
        self.assertEqual(self.quantity(), 250)
        self.assertEqual(StockOperation.objects.filter(box=self.box).count(), 1)  # только приход
        self.assertEqual((d.status, d.recorded_quantity, d.actual_quantity, d.comment), ("open", 250, 200, "коробка вскрыта"))
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["discrepancy"], d)

    def test_same_number_is_not_discrepancy(self):
        with self.assertRaises(StockError):
            services.report_discrepancy(self.assembler, self.box, 250)

    def test_admin_fixes(self):
        d = services.report_discrepancy(self.assembler, self.box, 200)
        services.fix_discrepancy(self.admin, d, 200, "Пересчитали")
        d.refresh_from_db()
        self.assertEqual(self.quantity(), 200)
        self.assertEqual(d.status, Discrepancy.Status.FIXED)
        self.assertEqual(d.adjust_operation.quantity_change, -50)
        with self.assertRaises(StockError):
            services.close_discrepancy(self.admin, d)

    def test_admin_closes_without_changes(self):
        d = services.report_discrepancy(self.assembler, self.box, 200)
        services.close_discrepancy(self.admin, d)
        d.refresh_from_db()
        self.assertEqual(d.status, Discrepancy.Status.CLOSED)
        self.assertEqual(self.quantity(), 250)

    def test_only_admin_resolves(self):
        d = services.report_discrepancy(self.assembler, self.box, 200)
        for user in (self.manager, self.assembler):
            with self.assertRaises(PermissionDenied):
                services.fix_discrepancy(user, d, 200, "x")
            with self.assertRaises(PermissionDenied):
                services.close_discrepancy(user, d)
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("stock_discrepancies")).status_code, 403)
        self.assertEqual(self.client.get(reverse("stock_discrepancy_fix", args=[d.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse("stock_discrepancy_close", args=[d.pk])).status_code, 403)

    def test_fix_page_prefilled(self):
        d = services.report_discrepancy(self.assembler, self.box, 200, "рассыпали")
        self.client.force_login(self.admin)
        page = self.client.get(reverse("stock_discrepancy_fix", args=[d.pk]))
        self.assertContains(page, 'value="200"')
        self.assertContains(page, "рассыпали")
        self.client.post(reverse("stock_discrepancy_fix", args=[d.pk]), {"actual": 200, "reason": "Пересчитали"})
        self.assertEqual(self.quantity(), 200)

    def test_everyone_can_report_on_page(self):
        self.client.force_login(self.other)
        page = self.client.get(self.box.get_absolute_url())
        self.assertContains(page, reverse("box_discrepancy", args=[self.box.code]))


# --- Сверка после всех сценариев ------------------------------------------------


class CheckStockAfterAllTests(WriteoffTestCase):
    def test_everything_adds_up(self):
        board_box = self.new_box(40, item=self.board)
        a = self.take(30)
        b = self.take(20, box=board_box)
        c = self.take(5, user=self.manager)
        services.return_to_box(self.assembler, a, 10)
        services.reject_issue(self.manager, a)          # вернётся ещё 20
        services.confirm_issue(self.manager, b)
        services.return_to_box(self.assembler, b, 5)
        services.return_to_box(self.manager, c, 5)
        d = services.report_discrepancy(self.other, board_box, 1)
        services.fix_discrepancy(self.admin, d, 24, "Пересчитали")
        self.take(5, token=(token := uuid.uuid4()))
        self.take(5, token=token)  # повтор
        self.assertEqual(self.quantity(), 245)
        self.assertEqual(self.quantity(board_box), 24)
        self.assertIn("Расхождений нет", check_stock_ok())


# --- Хвосты при блокировке ------------------------------------------------------


class TailTests(WriteoffTestCase):
    def test_unconfirmed_writeoffs_are_tails_of_responsible_manager(self):
        self.take(10)
        titles = [t.title for t in get_tails(self.manager)]
        self.assertIn("Неподтверждённые списания со склада", titles)
        self.assertNotIn("Неподтверждённые списания со склада", [t.title for t in get_tails(self.manager2)])
        services.confirm_many(self.manager, services.pending_for(self.manager))
        self.assertNotIn("Неподтверждённые списания со склада", [t.title for t in get_tails(self.manager)])


# --- Страницы ----------------------------------------------------------------------


@override_settings(PORTAL_URL="https://portal.example")
class PageTests(WriteoffTestCase):
    def test_scan_page(self):
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("scan"))
        self.assertContains(page, "html5-qrcode.min.js")
        self.assertContains(page, 'data-portal-url="https://portal.example"')
        self.assertNotContains(page, "unpkg")

    def test_scan_manual_code_and_search(self):
        self.client.force_login(self.assembler)
        r = self.client.get(reverse("scan"), {"q": self.box.code.lower()})
        self.assertRedirects(r, self.box.get_absolute_url())
        page = self.client.get(reverse("scan"), {"q": "резистор"})
        self.assertContains(page, self.box.get_absolute_url())
        page = self.client.get(reverse("scan"), {"q": "нет такого"})
        self.assertContains(page, "Ничего не найдено")

    def test_bottom_bar_scan_button(self):
        self.client.force_login(self.assembler)
        self.assertContains(self.client.get(reverse("tasks")), f'href="{reverse("scan")}"')

    def test_box_page_issue_button(self):
        self.client.force_login(self.assembler)
        self.assertContains(self.client.get(self.box.get_absolute_url()), reverse("box_issue", args=[self.box.code]))
        self.client.force_login(self.other)  # своих задач нет
        page = self.client.get(self.box.get_absolute_url())
        self.assertNotContains(page, reverse("box_issue", args=[self.box.code]))
        self.assertContains(page, "нет открытых задач")

    def test_issue_page_lists_only_own_tasks(self):
        foreign = self.new_task(assignees=[self.other], title="Чужая задача")
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("box_issue", args=[self.box.code]))
        self.assertContains(page, "Пайка")
        self.assertNotContains(page, "Чужая задача")
        r = self.client.post(
            reverse("box_issue", args=[self.box.code]), {"task": foreign.pk, "quantity": 1, "token": str(uuid.uuid4())}
        )
        self.assertEqual(r.status_code, 200)  # не из списка — ошибка формы
        self.assertEqual(self.quantity(), 250)

    def test_issue_too_much_shows_error(self):
        self.client.force_login(self.assembler)
        r = self.client.post(
            reverse("box_issue", args=[self.box.code]), {"task": self.task.pk, "quantity": 999, "token": str(uuid.uuid4())}
        )
        self.assertContains(r, "В коробке только 250 шт.")

    def test_confirmations_page(self):
        op = self.take(10)
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get(reverse("stock_confirmations")).status_code, 403)
        self.assertEqual(self.client.post(reverse("stock_confirmations_action"), {"confirm": op.pk}).status_code, 403)
        self.client.force_login(self.manager2)
        self.assertEqual(self.client.post(reverse("stock_confirmations_action"), {"confirm": op.pk}).status_code, 403)
        self.assertNotContains(self.client.get(reverse("stock_confirmations")), self.box.item.name)
        self.client.force_login(self.manager)
        page = self.client.get(reverse("stock_confirmations"))
        self.assertContains(page, "Подтвердить всё выбранное")
        self.assertContains(page, self.box.item.name)
        self.client.post(reverse("stock_confirmations_action"), {"bulk": "1", "op": [op.pk]})
        op.refresh_from_db()
        self.assertEqual(op.confirmation, C.CONFIRMED)

    def test_reject_from_page(self):
        op = self.take(10)
        self.client.force_login(self.manager)
        self.client.post(reverse("stock_confirmations_action"), {"reject": op.pk})
        self.assertEqual(self.quantity(), 250)

    def test_menu_counter(self):
        self.take(10)
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("tasks")).context["stock_badge"], 1)
        self.client.force_login(self.manager2)
        self.assertEqual(self.client.get(reverse("tasks")).context["stock_badge"], 0)

    def test_task_page_block(self):
        op = self.take(10)
        self.client.force_login(self.assembler)
        page = self.client.get(self.task.get_absolute_url())
        self.assertContains(page, "Взято со склада")
        self.assertContains(page, "Ждёт подтверждения")
        self.assertContains(page, reverse("stock_op_return", args=[op.pk]))
        self.client.force_login(self.other)
        page = self.client.get(self.task.get_absolute_url())
        self.assertNotContains(page, reverse("stock_op_return", args=[op.pk]))
        self.assertEqual(self.client.get(reverse("stock_op_return", args=[op.pk])).status_code, 403)

    def test_done_page_only_for_author_or_manager(self):
        op = self.take(10)
        self.client.force_login(self.other)
        self.assertEqual(self.client.get(reverse("stock_op_done", args=[op.pk])).status_code, 403)
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("stock_op_done", args=[op.pk])).status_code, 200)

    def test_assembler_sees_no_manager_tabs(self):
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("warehouse"))
        self.assertNotContains(page, reverse("stock_confirmations"))
        self.assertNotContains(page, reverse("stock_discrepancies"))


class ConcurrentDoubleSubmitTests(RolesExistMixin, TransactionTestCase):
    """Одна и та же форма отправлена дважды одновременно (двойное нажатие): операция одна."""

    def test_same_token_at_once(self):
        manager = make_user("manager", [MANAGER])
        item = Item.objects.create(section=Section.COMPONENTS, name="Резистор")
        rack = services.create_location(manager, "Стеллаж 1")
        box = services.receive_new_box(manager, item, rack, 10)
        task = task_services.create_task(
            manager, Task(title="Пайка", deadline=timezone.localdate() + timedelta(days=3), manager=manager), [manager]
        )
        token = uuid.uuid4()
        barrier = threading.Barrier(2)
        results = []

        def worker():
            try:
                barrier.wait()
                op = services.issue_to_task(manager, Box.objects.get(pk=box.pk), task, 3, token)
                results.append(op.pk)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0], results[1])
        box.refresh_from_db()
        self.assertEqual(box.quantity, 7)
        self.assertIn("Расхождений нет", check_stock_ok())


class SmokePageTests(WriteoffTestCase):
    """Все новые страницы открываются (без ошибок шаблонов)."""

    def test_pages_render(self):
        op = self.take(10)
        services.return_to_box(self.assembler, op, 2)
        services.report_discrepancy(self.assembler, self.box, 1, "коммент")
        other = self.take(3)
        services.reject_issue(self.manager, other)
        self.client.force_login(self.assembler)
        for url in (
            reverse("stock_op_return", args=[op.pk]),
            reverse("box_discrepancy", args=[self.box.code]),
            reverse("box_issue", args=[self.box.code]),
            reverse("stock_op_done", args=[op.pk]),
        ):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.client.force_login(self.admin)
        for url in (
            reverse("stock_discrepancies"),
            reverse("stock_discrepancies") + "?all=on",
            reverse("stock_confirmations"),
            reverse("stock_journal"),
            self.box.get_absolute_url(),
            self.task.get_absolute_url(),
        ):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        journal = self.client.get(reverse("stock_journal")).content.decode()
        self.assertIn("Отклонение списания", journal)
        self.assertIn("По списанию от", journal)
