import threading
from io import StringIO

from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, connection, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from apps.accounts.models import User
from apps.catalog.models import Item, Section
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER, ROLE_NAMES

from . import services
from .models import CODE_ALPHABET, CODE_LENGTH, Box, StockOperation, StorageLocation
from .queries import with_stock
from .services import StockError
from .signals import stock_low

PASSWORD = "Test-pass-2026!"
K = StockOperation.Kind


def make_user(username, roles=()):
    user = User.objects.create_user(username, password=PASSWORD)
    user.groups.set(Group.objects.filter(name__in=roles))
    return user


def check_stock_ok():
    out = StringIO()
    call_command("check_stock", stdout=out)
    return out.getvalue()


class StockTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.manager = make_user("manager", [MANAGER])
        cls.assembler = make_user("assembler", [ASSEMBLER])
        cls.resistor = Item.objects.create(section=Section.COMPONENTS, name="Резистор 10 кОм")
        cls.board = Item.objects.create(section=Section.BOARDS, name="Плата ПК-1")
        cls.rack = services.create_location(cls.manager, "Стеллаж 3")
        cls.shelf = services.create_location(cls.manager, "Полка 2", cls.rack)
        cls.cell = services.create_location(cls.manager, "Ячейка B", cls.shelf)

    def new_box(self, quantity=10, item=None, location=None):
        return services.receive_new_box(self.manager, item or self.resistor, location or self.cell, quantity)

    def catch(self, signal):
        calls = []

        def handler(sender, **kwargs):
            calls.append(kwargs)

        signal.connect(handler)
        self.addCleanup(signal.disconnect, handler)
        return calls


# --- Места хранения ---------------------------------------------------------------


class LocationTests(StockTestCase):
    def test_three_levels_and_full_name(self):
        self.assertEqual(self.rack.level, StorageLocation.Level.RACK)
        self.assertEqual(self.shelf.level, StorageLocation.Level.SHELF)
        self.assertEqual(self.cell.level, StorageLocation.Level.CELL)
        self.assertEqual(self.cell.full_name, "Стеллаж 3 / Полка 2 / Ячейка B")

    def test_nothing_inside_cell(self):
        with self.assertRaises(StockError):
            services.create_location(self.manager, "Ещё глубже", self.cell)

    def test_duplicate_name_rejected(self):
        with self.assertRaises(StockError):
            services.create_location(self.manager, "полка 2", self.rack)
        with self.assertRaises(StockError):
            services.create_location(self.manager, "стеллаж 3")
        services.create_location(self.manager, "Полка 2", services.create_location(self.manager, "Стеллаж 4"))

    def test_empty_name_rejected(self):
        with self.assertRaises(StockError):
            services.create_location(self.manager, "   ")

    def test_archive_only_empty(self):
        box = self.new_box(5)
        with self.assertRaises(StockError):
            services.set_location_archived(self.manager, self.cell, True)
        with self.assertRaises(StockError):
            services.set_location_archived(self.manager, self.shelf, True)  # внутри ячейка
        services.write_off(self.manager, box, 5, "брак")
        services.set_box_archived(self.manager, box, True)
        services.set_location_archived(self.manager, self.cell, True)
        with self.assertRaises(StockError):
            self.new_box(1, location=StorageLocation.objects.get(pk=self.cell.pk))

    def test_db_rejects_wrong_parent(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            StorageLocation.objects.create(name="Полка без стеллажа", level=StorageLocation.Level.SHELF)


# --- Приход и коробки ---------------------------------------------------------------


class ReceiptTests(StockTestCase):
    def test_new_box(self):
        box = self.new_box(25)
        self.assertEqual(len(box.code), CODE_LENGTH)
        self.assertTrue(set(box.code) <= set(CODE_ALPHABET))
        self.assertEqual(box.quantity, 25)
        op = box.operations.get()
        self.assertEqual((op.kind, op.quantity_change, op.quantity_after, op.created_by), (K.RECEIPT, 25, 25, self.manager))

    def test_codes_unique(self):
        codes = {self.new_box(1).code for _ in range(20)}
        self.assertEqual(len(codes), 20)

    def test_refill_non_empty_forbidden(self):
        box = self.new_box(3)
        with self.assertRaises(StockError):
            services.refill_box(self.manager, box, 10)
        box.refresh_from_db()
        self.assertEqual(box.quantity, 3)
        self.assertEqual(box.operations.count(), 1)

    def test_refill_empty_keeps_code(self):
        box = self.new_box(3)
        code = box.code
        services.write_off(self.manager, box, 3, "потеря")
        services.refill_box(self.manager, box, 50)
        box.refresh_from_db()
        self.assertEqual((box.code, box.quantity), (code, 50))

    def test_discontinued_allowed_archived_and_products_not(self):
        old = Item.objects.create(section=Section.COMPONENTS, name="Старый МК", is_discontinued=True)
        self.assertEqual(self.new_box(2, item=old).quantity, 2)
        archived = Item.objects.create(section=Section.COMPONENTS, name="Архивный", is_archived=True)
        product = Item.objects.create(section=Section.PRODUCTS, name="Квадрокоптер")
        for item in (archived, product):
            with self.subTest(item=item.name), self.assertRaises(StockError):
                self.new_box(1, item=item)
        self.assertFalse(Box.objects.filter(item__in=[archived, product]).exists())

    def test_quantity_must_be_positive_integer(self):
        for bad in (0, -5, "abc", "2.5", "", 10_000_001):
            with self.subTest(value=bad), self.assertRaises(StockError):
                self.new_box(bad)

    @override_settings(PORTAL_URL="https://portal.company.local")
    def test_qr_url(self):
        box = self.new_box(1)
        self.assertEqual(box.qr_url, f"https://portal.company.local/b/{box.code}")


# --- Операции -----------------------------------------------------------------------


class OperationTests(StockTestCase):
    def test_move_keeps_quantity(self):
        box = self.new_box(7)
        services.move_box(self.manager, box, self.rack)
        box.refresh_from_db()
        self.assertEqual((box.location, box.quantity), (self.rack, 7))
        op = box.operations.get(kind=K.MOVE)
        self.assertEqual((op.quantity_change, op.from_location, op.to_location), (0, self.cell, self.rack))
        with self.assertRaises(StockError):
            services.move_box(self.manager, box, self.rack)

    def test_adjust_writes_difference(self):
        box = self.new_box(10)
        services.adjust_box(self.manager, box, 7, "пересчитали")
        op = box.operations.get(kind=K.ADJUST)
        self.assertEqual((op.quantity_change, op.quantity_after, op.reason), (-3, 7, "пересчитали"))
        services.adjust_box(self.manager, box, 12, "нашли ещё")
        box.refresh_from_db()
        self.assertEqual(box.quantity, 12)

    def test_adjust_needs_reason_and_change(self):
        box = self.new_box(10)
        with self.assertRaises(StockError):
            services.adjust_box(self.manager, box, 7, "  ")
        with self.assertRaises(StockError):
            services.adjust_box(self.manager, box, 10, "проверка")
        with self.assertRaises(StockError):
            services.adjust_box(self.manager, box, -1, "минус")

    def test_writeoff_needs_reason(self):
        box = self.new_box(10)
        with self.assertRaises(StockError):
            services.write_off(self.manager, box, 2, "")
        box.refresh_from_db()
        self.assertEqual(box.quantity, 10)

    def test_stock_never_negative(self):
        box = self.new_box(5)
        with self.assertRaises(StockError):
            services.write_off(self.manager, box, 6, "брак")
        box.refresh_from_db()
        self.assertEqual(box.quantity, 5)
        services.write_off(self.manager, box, 5, "брак")
        box.refresh_from_db()
        self.assertEqual(box.quantity, 0)
        with self.assertRaises(StockError):
            services.write_off(self.manager, box, 1, "брак")

    def test_db_constraint_blocks_negative(self):
        box = self.new_box(5)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Box.objects.filter(pk=box.pk).update(quantity=-1)

    def test_operations_cannot_be_changed_or_deleted(self):
        op = self.new_box(5).operations.get()
        op.quantity_change = 500
        with self.assertRaises(ValidationError):
            op.save()
        with self.assertRaises(ValidationError):
            op.delete()
        op.refresh_from_db()
        self.assertEqual(op.quantity_change, 5)

    def test_archive_only_empty_box(self):
        box = self.new_box(2)
        with self.assertRaises(StockError):
            services.set_box_archived(self.manager, box, True)
        services.write_off(self.manager, box, 2, "брак")
        services.set_box_archived(self.manager, box, True)
        with self.assertRaises(StockError):
            services.refill_box(self.manager, box, 1)

    def test_assembler_cannot_call_services(self):
        box = self.new_box(5)
        calls = [
            lambda: services.receive_new_box(self.assembler, self.resistor, self.cell, 1),
            lambda: services.refill_box(self.assembler, box, 1),
            lambda: services.move_box(self.assembler, box, self.rack),
            lambda: services.adjust_box(self.assembler, box, 1, "x"),
            lambda: services.write_off(self.assembler, box, 1, "x"),
            lambda: services.set_box_archived(self.assembler, box, True),
            lambda: services.create_location(self.assembler, "Стеллаж 9"),
            lambda: services.rename_location(self.assembler, self.rack, "Новое"),
            lambda: services.set_location_archived(self.assembler, self.cell, True),
        ]
        for i, call in enumerate(calls):
            with self.subTest(call=i), self.assertRaises(PermissionDenied):
                call()
        box.refresh_from_db()
        self.assertEqual(box.quantity, 5)


class CheckStockTests(StockTestCase):
    def test_check_stock_matches_after_operations(self):
        a = self.new_box(10)
        b = self.new_box(4, item=self.board)
        services.write_off(self.manager, a, 3, "брак")
        services.adjust_box(self.manager, a, 9, "пересчёт")
        services.move_box(self.manager, b, self.shelf)
        services.write_off(self.manager, b, 4, "потеря")
        services.refill_box(self.manager, b, 8)
        self.assertIn("Расхождений нет", check_stock_ok())

    def test_check_stock_finds_mismatch(self):
        box = self.new_box(10)
        Box.objects.filter(pk=box.pk).update(quantity=99)
        out = StringIO()
        with self.assertRaises(CommandError):
            call_command("check_stock", stdout=out)
        self.assertIn(box.code, out.getvalue())


class StockLowTests(StockTestCase):
    def test_signal_once_on_crossing(self):
        Item.objects.filter(pk=self.resistor.pk).update(min_stock=10)
        calls = self.catch(stock_low)
        box = self.new_box(15)
        services.write_off(self.manager, box, 3, "брак")  # 12 — выше минимума
        self.assertEqual(calls, [])
        services.write_off(self.manager, box, 2, "брак")  # 10 — дошли до минимума
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["total"], 10)
        services.write_off(self.manager, box, 1, "брак")  # 9 — уже ниже, повтора нет
        services.adjust_box(self.manager, box, 8, "пересчёт")
        self.assertEqual(len(calls), 1)
        services.adjust_box(self.manager, box, 30, "нашли")  # снова выше минимума
        self.assertEqual(len(calls), 1)
        services.write_off(self.manager, box, 25, "брак")  # снова пересекли
        self.assertEqual(len(calls), 2)

    def test_total_counts_all_boxes(self):
        Item.objects.filter(pk=self.resistor.pk).update(min_stock=10)
        calls = self.catch(stock_low)
        a = self.new_box(8)
        self.new_box(8, location=self.rack)  # всего 16
        services.write_off(self.manager, a, 5, "брак")  # 11
        self.assertEqual(calls, [])
        services.write_off(self.manager, a, 1, "брак")  # 10
        self.assertEqual(len(calls), 1)

    def test_no_signal_without_minimum(self):
        calls = self.catch(stock_low)
        box = self.new_box(5)
        services.write_off(self.manager, box, 5, "брак")
        self.assertEqual(calls, [])


class RolesExistMixin:
    """TransactionTestCase очищает базу целиком, вместе с группами-ролями из миграции, —
    поэтому перед каждым таким тестом создаём роли заново."""

    def setUp(self):
        super().setUp()
        for name in ROLE_NAMES:
            Group.objects.get_or_create(name=name)


class ConcurrentWriteOffTests(RolesExistMixin, TransactionTestCase):
    """Два списания одновременно из разных подключений к базе: блокировка не даёт уйти в минус."""

    def test_two_writeoffs_at_once(self):
        manager = make_user("manager", [MANAGER])
        item = Item.objects.create(section=Section.COMPONENTS, name="Резистор")
        rack = services.create_location(manager, "Стеллаж 1")
        box = services.receive_new_box(manager, item, rack, 10)
        barrier = threading.Barrier(2)
        results = []

        def worker():
            try:
                barrier.wait()
                services.write_off(manager, Box.objects.get(pk=box.pk), 6, "брак")
                results.append("ok")
            except StockError:
                results.append("refused")
            finally:
                connection.close()

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), ["ok", "refused"])
        box.refresh_from_db()
        self.assertEqual(box.quantity, 4)
        self.assertIn("Расхождений нет", check_stock_ok())


# --- Остатки в каталоге и BOM -------------------------------------------------------


class StockTotalsTests(StockTestCase):
    def test_item_totals_and_locations(self):
        self.assertEqual(self.resistor.stock_total(), 0)
        self.assertEqual(self.resistor.stock_locations(), [])
        a = self.new_box(10)
        b = self.new_box(5, location=self.rack)
        empty = self.new_box(1)
        services.write_off(self.manager, empty, 1, "брак")
        self.assertEqual(self.resistor.stock_total(), 15)
        self.assertEqual({x.pk for x in self.resistor.stock_locations()}, {a.pk, b.pk})
        services.write_off(self.manager, b, 5, "брак")
        services.set_box_archived(self.manager, b, True)
        self.assertEqual(self.resistor.stock_total(), 10)

    def test_with_stock_one_query(self):
        self.new_box(10)
        self.new_box(3, item=self.board)
        with self.assertNumQueries(1):
            items = {i.name: i.stock_total() for i in with_stock(Item.objects.all())}
        self.assertEqual(items, {"Резистор 10 кОм": 10, "Плата ПК-1": 3})


# --- Страницы и права -------------------------------------------------------------


class PageTests(StockTestCase):
    def manager_urls(self, box):
        return [
            reverse("stock_receive"),
            reverse("stock_item_pick") + "?pick_q=Рез",
            reverse("location_add"),
            reverse("location_rename", args=[self.rack.pk]),
            reverse("location_archive", args=[self.cell.pk]),
            reverse("location_restore", args=[self.cell.pk]),
            reverse("box_refill", args=[box.code]),
            reverse("box_move", args=[box.code]),
            reverse("box_adjust", args=[box.code]),
            reverse("box_writeoff", args=[box.code]),
            reverse("box_archive", args=[box.code]),
            reverse("box_restore", args=[box.code]),
        ]

    def test_assembler_gets_403_on_manager_operations(self):
        box = self.new_box(5)
        self.client.force_login(self.assembler)
        data = {"name": "X", "quantity": 1, "actual": 1, "reason": "x", "location": self.rack.pk,
                "item": self.resistor.pk}
        for url in self.manager_urls(box):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.client.post(url, data).status_code, 403)
                self.assertEqual(self.client.post(url, data, HTTP_HX_REQUEST="true").status_code, 403)
        box.refresh_from_db()
        self.assertEqual((box.quantity, box.location), (5, self.cell))
        self.assertEqual(StockOperation.objects.count(), 1)
        self.assertEqual(StorageLocation.objects.count(), 3)

    def test_everyone_can_view(self):
        box = self.new_box(5)
        self.client.force_login(self.assembler)
        for url in [
            reverse("warehouse"),
            reverse("stock_journal"),
            reverse("stock_locations"),
            box.get_absolute_url(),
            reverse("stock_labels") + f"?box={box.code}",
        ]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)
        page = self.client.get(box.get_absolute_url()).content.decode()
        self.assertNotIn(reverse("box_move", args=[box.code]), page)
        self.assertIn("Печать этикетки", page)

    def test_box_page_for_manager_shows_buttons(self):
        box = self.new_box(5)
        self.client.force_login(self.manager)
        page = self.client.get(box.get_absolute_url()).content.decode()
        for name in ("box_move", "box_adjust", "box_writeoff"):
            self.assertIn(reverse(name, args=[box.code]), page)
        self.assertNotIn(reverse("box_refill", args=[box.code]), page)  # коробка не пустая

    def test_box_code_any_case(self):
        box = self.new_box(5)
        self.client.force_login(self.assembler)
        self.assertRedirects(self.client.get(f"/b/{box.code.lower()}"), box.get_absolute_url())
        self.assertEqual(self.client.get("/b/NOSUCH99").status_code, 404)

    def test_receive_form_then_print(self):
        self.client.force_login(self.manager)
        response = self.client.post(
            reverse("stock_receive"), {"item": self.resistor.pk, "location": self.cell.pk, "quantity": 40}
        )
        box = Box.objects.get()
        self.assertRedirects(response, box.get_absolute_url() + "?new=1", fetch_redirect_response=False)
        page = self.client.get(box.get_absolute_url() + "?new=1")
        self.assertContains(page, f"{reverse('stock_labels')}?box={box.code}")

    def test_receive_form_rejects_product(self):
        product = Item.objects.create(section=Section.PRODUCTS, name="Квадрокоптер")
        self.client.force_login(self.manager)
        page = self.client.post(reverse("stock_receive"), {"item": product.pk, "location": self.cell.pk, "quantity": 1})
        self.assertEqual(page.status_code, 200)
        self.assertFalse(Box.objects.exists())

    def test_writeoff_form_errors(self):
        box = self.new_box(5)
        self.client.force_login(self.manager)
        page = self.client.post(reverse("box_writeoff", args=[box.code]), {"quantity": 9, "reason": "брак"})
        self.assertContains(page, "В коробке только 5 шт.")
        self.client.post(reverse("box_writeoff", args=[box.code]), {"quantity": 2, "reason": "брак"})
        box.refresh_from_db()
        self.assertEqual(box.quantity, 3)

    def test_search(self):
        a = self.new_box(5)
        b = self.new_box(5, item=self.board, location=self.rack)
        self.client.force_login(self.assembler)

        def found(**params):
            return {x.pk for x in self.client.get(reverse("warehouse"), params).context["boxes"]}

        self.assertEqual(found(q="резист"), {a.pk})
        self.assertEqual(found(q=b.code.lower()), {b.pk})
        self.assertEqual(found(q="Ячейка B"), {a.pk})
        self.assertEqual(found(q="Стеллаж 3 / Полка 2"), {a.pk})
        self.assertEqual(found(q="Стеллаж 3"), {a.pk, b.pk})
        services.write_off(self.manager, b, 5, "брак")
        self.assertEqual(found(empty="on"), {b.pk})

    def test_journal_filters(self):
        box = self.new_box(5)
        services.write_off(self.manager, box, 1, "брак")
        services.move_box(self.admin, box, self.rack)
        self.client.force_login(self.assembler)

        def kinds(**params):
            return [op.kind for op in self.client.get(reverse("stock_journal"), params).context["operations"]]

        self.assertEqual(kinds(), [K.MOVE, K.WRITEOFF, K.RECEIPT])
        self.assertEqual(kinds(kind=K.WRITEOFF), [K.WRITEOFF])
        self.assertEqual(kinds(user=self.admin.pk), [K.MOVE])
        self.assertEqual(kinds(item="плата"), [])

    def test_labels_page(self):
        a, b = self.new_box(5), self.new_box(3, item=self.board)
        self.client.force_login(self.manager)
        page = self.client.get(reverse("stock_labels"), {"box": [a.code, b.code]}).content.decode()
        self.assertEqual(page.count('class="label"'), 2)
        self.assertEqual(page.count("<svg"), 2)
        self.assertIn("size: 40mm 60mm", page)
        self.assertIn(a.code, page)
        self.assertIn("Стеллаж 3 / Полка 2 / Ячейка B", page)

    def test_item_page_shows_boxes(self):
        box = self.new_box(5)
        self.client.force_login(self.assembler)
        page = self.client.get(self.resistor.get_absolute_url())
        self.assertContains(page, box.get_absolute_url())
        self.assertNotContains(page, reverse("stock_receive"))


class DemoTests(StockTestCase):
    def test_seed_stock_repeatable(self):
        from apps.catalog.demo import seed_catalog

        from .demo import seed_stock

        seed_catalog(self.manager)
        self.assertEqual(seed_stock(self.manager), 5)
        self.assertEqual(seed_stock(self.manager), 0)
        self.assertIn("Расхождений нет", check_stock_ok())
