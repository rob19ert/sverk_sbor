import io
import shutil
import tempfile

from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.accounts.models import User
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER

from . import services
from .models import Entry, Tag, kb_storage
from .services import KbError
from .validation import MAX_BYTES, check_pdf, clean_link

PASSWORD = "Test-pass-2026!"
K = Entry.Kind
TEMP_ROOT = tempfile.mkdtemp(prefix="test-kb-")

PDF_BYTES = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << /Root 1 0 R >>\n%%EOF\n"


def make_user(username, roles=()):
    user = User.objects.create_user(username, password=PASSWORD)
    user.groups.set(Group.objects.filter(name__in=roles))
    return user


def image_bytes(fmt="PNG", size=(60, 40)):
    buffer = io.BytesIO()
    Image.new("RGB", size, "red").save(buffer, format=fmt)
    return buffer.getvalue()


def pdf_upload(name="Распиновка.pdf", content=PDF_BYTES):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


def image_upload(name="pinout.png", fmt="PNG"):
    return SimpleUploadedFile(name, image_bytes(fmt), content_type="image/png")


@override_settings(KB_FILES_ROOT=TEMP_ROOT, KB_ACCEL_REDIRECT_PREFIX="")
class KbTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user("admin", [ADMIN])
        cls.manager = make_user("manager", [MANAGER])
        cls.assembler = make_user("assembler", [ASSEMBLER])
        cls.other = make_user("other", [ASSEMBLER])

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_ROOT, ignore_errors=True)

    def post_entry(self, user=None, target=None, **data):
        self.client.force_login(user or self.assembler)
        payload = {"kind": K.LINK, "title": "Запись", "url": "", "description": "", "tags_text": ""}
        payload.update(data)
        return self.client.post(target or reverse("kb_create"), payload)

    def new_link(self, title="Даташит", url="https://example.com/ds", tags="", user=None):
        data = {"kind": K.LINK, "title": title, "url": url, "description": "", "tags_text": tags}
        return services.save_entry(user or self.assembler, Entry(), data)

    def new_pdf(self, title="Схема", user=None):
        self.post_entry(user=user, kind=K.FILE, title=title, upload=pdf_upload())
        return Entry.objects.get(title=title)


# --- Ссылки ------------------------------------------------------------------------


class LinkValidationTests(KbTestCase):
    def test_only_http_and_https(self):
        self.assertEqual(clean_link(" https://example.com/a?b=1 "), "https://example.com/a?b=1")
        self.assertEqual(clean_link("http://192.168.1.10/wiki"), "http://192.168.1.10/wiki")
        for bad in (
            "javascript:alert(1)", "JAVASCRIPT:alert(1)", " javascript:alert(1)", "data:text/html,<b>x</b>",
            "file:///etc/passwd", "ftp://example.com/x", "vbscript:msgbox", "//example.com", "example.com", "",
        ):
            with self.subTest(url=bad), self.assertRaises(ValidationError):
                clean_link(bad)

    def test_form_rejects_javascript_link(self):
        r = self.post_entry(kind=K.LINK, title="Плохая", url="javascript:alert(1)")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Entry.objects.exists())

    def test_link_opens_in_new_tab_safely(self):
        entry = self.new_link()
        self.client.force_login(self.assembler)
        page = self.client.get(entry.get_absolute_url()).content.decode()
        self.assertIn('href="https://example.com/ds" target="_blank" rel="noopener noreferrer"', page)

    def test_database_requires_exactly_one_source(self):
        with transaction.atomic(), self.assertRaises(IntegrityError):
            Entry.objects.create(title="x", kind=K.LINK, url="")
        with transaction.atomic(), self.assertRaises(IntegrityError):
            Entry.objects.create(title="x", kind=K.FILE, url="https://example.com")
        with transaction.atomic(), self.assertRaises(IntegrityError):
            Entry.objects.create(title="x", kind=K.LINK, url="https://example.com", file="files/a.pdf")


# --- Тип записи и файлы -------------------------------------------------------------


class KindAndFileTests(KbTestCase):
    def test_link_with_file_rejected(self):
        r = self.post_entry(kind=K.LINK, url="https://example.com", upload=pdf_upload())
        self.assertContains(r, "У ссылки не бывает файла")
        self.assertFalse(Entry.objects.exists())

    def test_file_with_url_rejected(self):
        r = self.post_entry(kind=K.FILE, url="https://example.com", upload=pdf_upload())
        self.assertContains(r, "У файла не бывает адреса ссылки")
        self.assertFalse(Entry.objects.exists())

    def test_file_required_for_file_kinds(self):
        for kind in (K.FILE, K.IMAGE):
            r = self.post_entry(kind=kind)
            self.assertContains(r, "Загрузите файл.")
        self.assertFalse(Entry.objects.exists())

    def test_pdf_accepted(self):
        entry = self.new_pdf()
        self.assertEqual((entry.kind, entry.original_name, entry.url), (K.FILE, "Распиновка.pdf", ""))
        self.assertTrue(entry.file.name.startswith("files/"))
        self.assertNotIn("Распиновка", entry.file.name)  # на диске — случайное имя
        self.assertTrue(kb_storage.exists(entry.file.name))

    def test_pdf_checked_by_content_not_extension(self):
        fake = SimpleUploadedFile("virus.pdf", b"MZ\x90\x00 not a pdf at all", content_type="application/pdf")
        r = self.post_entry(kind=K.FILE, upload=fake)
        self.assertContains(r, "не похож на PDF")
        # Картинка, переименованная в .pdf, — тоже нет.
        r = self.post_entry(kind=K.FILE, upload=SimpleUploadedFile("pic.pdf", image_bytes()))
        self.assertContains(r, "не похож на PDF")
        self.assertFalse(Entry.objects.exists())

    def test_image_checked_by_content(self):
        r = self.post_entry(kind=K.IMAGE, upload=SimpleUploadedFile("pinout.png", PDF_BYTES))
        self.assertContains(r, "JPG, PNG или WEBP")
        r = self.post_entry(kind=K.IMAGE, upload=SimpleUploadedFile("anim.gif", image_bytes("GIF")))
        self.assertContains(r, "JPG, PNG или WEBP")
        self.assertFalse(Entry.objects.exists())

    def test_image_formats_accepted_and_thumbnail_made(self):
        for fmt in ("PNG", "JPEG", "WEBP"):
            self.post_entry(kind=K.IMAGE, title=fmt, upload=image_upload(f"p.{fmt.lower()}", fmt))
            entry = Entry.objects.get(title=fmt)
            self.assertTrue(entry.thumbnail)
            with kb_storage.open(entry.file.name) as f:
                self.assertEqual(Image.open(f).format, "JPEG")  # пересохранено без скрытых данных

    def test_size_limit(self):
        big = PDF_BYTES[:-6] + b" " * (MAX_BYTES + 1) + b"%%EOF\n"
        with self.assertRaises(ValidationError):
            check_pdf(SimpleUploadedFile("big.pdf", big))
        r = self.post_entry(kind=K.FILE, upload=SimpleUploadedFile("big.pdf", big))
        self.assertContains(r, "больше 10 МБ")
        r = self.post_entry(kind=K.IMAGE, upload=SimpleUploadedFile("big.png", b"\x89PNG" + b"0" * (MAX_BYTES + 1)))
        self.assertContains(r, "больше 10 МБ")
        self.assertFalse(Entry.objects.exists())

    def test_change_kind_from_file_to_link_keeps_old_file_on_disk(self):
        entry = self.new_pdf()
        old_name = entry.file.name
        self.post_entry(target=reverse("kb_edit", args=[entry.pk]), kind=K.LINK, title="Схема", url="https://example.com")
        entry.refresh_from_db()
        self.assertEqual((entry.kind, entry.file.name, entry.url), (K.LINK, "", "https://example.com"))
        self.assertTrue(kb_storage.exists(old_name))

    def test_edit_without_new_file_keeps_file(self):
        entry = self.new_pdf()
        name = entry.file.name
        self.post_entry(target=reverse("kb_edit", args=[entry.pk]), kind=K.FILE, title="Новое имя")
        entry.refresh_from_db()
        self.assertEqual((entry.title, entry.file.name), ("Новое имя", name))


# --- Отдача файлов --------------------------------------------------------------------


class FileAccessTests(KbTestCase):
    def test_anonymous_cannot_download(self):
        entry = self.new_pdf()
        self.client.logout()
        for url in (reverse("kb_file", args=[entry.pk]), reverse("kb_entry", args=[entry.pk])):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302)
            self.assertIn(reverse("login"), r["Location"])

    def test_no_direct_link_to_disk(self):
        entry = self.new_pdf()
        self.client.logout()
        # Файлы базы знаний лежат не в /media/ — по «прямому» пути их нет даже для вошедших.
        r = self.client.get("/media/" + entry.file.name)
        self.assertEqual(r.status_code, 302)
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get("/media/" + entry.file.name).status_code, 404)

    def test_pdf_opens_inline_with_safe_headers(self):
        entry = self.new_pdf()
        self.client.force_login(self.other)
        r = self.client.get(reverse("kb_file", args=[entry.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r["Content-Disposition"].startswith("inline"))
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertEqual(b"".join(r.streaming_content), PDF_BYTES)
        r = self.client.get(reverse("kb_file", args=[entry.pk]) + "?download=1")
        self.assertTrue(r["Content-Disposition"].startswith("attachment"))

    def test_image_shown_in_entry(self):
        self.post_entry(kind=K.IMAGE, title="Пины", upload=image_upload())
        entry = Entry.objects.get()
        page = self.client.get(entry.get_absolute_url())
        self.assertContains(page, f'<img src="{reverse("kb_file", args=[entry.pk])}"')
        r = self.client.get(reverse("kb_thumb", args=[entry.pk]))
        self.assertEqual((r.status_code, r["Content-Type"]), (200, "image/jpeg"))
        self.assertIn("sandbox", r["Content-Security-Policy"])

    @override_settings(KB_ACCEL_REDIRECT_PREFIX="/protected/kb/")
    def test_accel_redirect_on_server(self):
        entry = self.new_pdf()
        r = self.client.get(reverse("kb_file", args=[entry.pk]))
        self.assertEqual(r["X-Accel-Redirect"], "/protected/kb/" + entry.file.name)
        self.assertEqual(r.content, b"")  # сам файл отдаёт Caddy
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")

    def test_archived_file_only_for_manager(self):
        entry = self.new_pdf()
        services.set_archived(self.assembler, entry, True)
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get(reverse("kb_file", args=[entry.pk])).status_code, 404)
        self.client.force_login(self.manager)
        self.assertEqual(self.client.get(reverse("kb_file", args=[entry.pk])).status_code, 200)


# --- Теги -------------------------------------------------------------------------------


class TagTests(KbTestCase):
    def test_no_duplicates_by_case_and_spaces(self):
        self.new_link(title="a", tags="Прошивка, распиновки")
        self.new_link(title="b", tags="прошивка , ПРОШИВКА,  Прошивка  ")
        self.new_link(title="c", tags="  Распиновки")
        self.assertEqual(sorted(Tag.objects.values_list("name", flat=True)), ["Прошивка", "распиновки"])
        self.assertEqual(Entry.objects.get(title="b").tags.count(), 1)

    def test_inner_spaces_collapsed(self):
        self.new_link(title="a", tags="Ардуино   Нано")
        self.new_link(title="b", tags="ардуино нано")
        self.assertEqual(list(Tag.objects.values_list("name", flat=True)), ["Ардуино Нано"])

    def test_database_blocks_duplicate_key(self):
        Tag.objects.create(name="Поставщики")
        with transaction.atomic(), self.assertRaises(IntegrityError):
            Tag.objects.create(name=" поставщики ")

    def test_tag_limits(self):
        with self.assertRaises(KbError):
            services.split_tags("x" * 51)
        with self.assertRaises(KbError):
            services.split_tags(",".join(f"t{i}" for i in range(16)))

    def test_filter_by_tags(self):
        a = self.new_link(title="Прошивка платы", tags="Прошивка, ПК-1")
        b = self.new_link(title="Распиновка", tags="Распиновки, ПК-1")
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("knowledge"), {"tag": "пк-1"})
        self.assertEqual(set(page.context["entries"]), {a, b})
        page = self.client.get(reverse("knowledge"), {"tag": ["пк-1", "прошивка"]})
        self.assertEqual(list(page.context["entries"]), [a])
        page = self.client.get(reverse("knowledge"))
        self.assertContains(page, "Прошивка")  # облако тегов

    def test_suggestions_on_form(self):
        self.new_link(tags="Прошивка")
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("kb_create"))
        self.assertContains(page, 'id="kb-tag-names"')
        self.assertContains(page, "Прошивка")


# --- Поиск ----------------------------------------------------------------------------


class SearchTests(KbTestCase):
    def test_search_title_and_description(self):
        a = self.new_link(title="Даташит STM32")
        b = services.save_entry(self.assembler, Entry(), {
            "kind": K.LINK, "title": "Ссылка", "url": "https://example.com", "description": "про stm32 и пайку",
        })
        self.new_link(title="Другое")
        self.client.force_login(self.assembler)
        page = self.client.get(reverse("knowledge"), {"q": "stm32"})
        self.assertEqual(set(page.context["entries"]), {a, b})


# --- Права и архив ------------------------------------------------------------------


class PermissionTests(KbTestCase):
    def test_everyone_creates_edits_archives_any(self):
        entry = self.new_link(user=self.manager)
        r = self.post_entry(user=self.assembler, target=reverse("kb_edit", args=[entry.pk]),
                            kind=K.LINK, title="Исправил", url="https://example.com/new")
        self.assertEqual(r.status_code, 302)
        entry.refresh_from_db()
        self.assertEqual(entry.title, "Исправил")
        self.client.post(reverse("kb_archive", args=[entry.pk]))
        entry.refresh_from_db()
        self.assertTrue(entry.is_archived)

    def test_assembler_does_not_see_archive(self):
        entry = self.new_link(title="Старое")
        services.set_archived(self.assembler, entry, True)
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get(reverse("knowledge"), {"archived": "1"}).status_code, 403)
        self.assertNotContains(self.client.get(reverse("knowledge")), "Старое")
        self.assertNotContains(self.client.get(reverse("knowledge")), "?archived=1")
        self.assertEqual(self.client.get(entry.get_absolute_url()).status_code, 404)
        self.assertEqual(self.client.get(reverse("kb_edit", args=[entry.pk])).status_code, 404)

    def test_only_manager_restores(self):
        entry = self.new_link()
        services.set_archived(self.assembler, entry, True)
        with self.assertRaises(PermissionDenied):
            services.set_archived(self.assembler, entry, False)
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.post(reverse("kb_restore", args=[entry.pk])).status_code, 404)
        entry.refresh_from_db()
        self.assertTrue(entry.is_archived)
        for user in (self.manager, self.admin):
            self.client.force_login(user)
            page = self.client.get(reverse("knowledge"), {"archived": "1"})
            self.assertContains(page, entry.title)
            self.client.post(reverse("kb_restore", args=[entry.pk]))
            entry.refresh_from_db()
            self.assertFalse(entry.is_archived)
            services.set_archived(user, entry, True)

    def test_archived_entry_cannot_be_edited(self):
        entry = self.new_link()
        services.set_archived(self.assembler, entry, True)
        with self.assertRaises(KbError):
            services.save_entry(self.manager, entry, {"kind": K.LINK, "title": "x", "url": "https://e.com"})


# --- История --------------------------------------------------------------------------


class HistoryTests(KbTestCase):
    def test_manager_sees_who_changed_what(self):
        entry = self.new_link(title="Даташит", url="https://example.com/good")
        self.post_entry(user=self.other, target=reverse("kb_edit", args=[entry.pk]),
                        kind=K.LINK, title="Даташит", url="https://example.com/bad")
        self.client.force_login(self.manager)
        page = self.client.get(entry.get_absolute_url(), {"tab": "history"})
        self.assertContains(page, "https://example.com/good")
        self.assertContains(page, "https://example.com/bad")
        self.assertContains(page, "other")

    def test_history_only_for_manager(self):
        entry = self.new_link()
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get(entry.get_absolute_url(), {"tab": "history"}).status_code, 403)
        self.assertNotContains(self.client.get(entry.get_absolute_url()), "tab=history")

    def test_old_file_available_from_history(self):
        entry = self.new_pdf()
        new_pdf = PDF_BYTES.replace(b"Catalog", b"Catalog2")
        self.post_entry(target=reverse("kb_edit", args=[entry.pk]), kind=K.FILE, title="Схема",
                        upload=pdf_upload("новая.pdf", new_pdf))
        self.client.force_login(self.manager)
        page = self.client.get(entry.get_absolute_url(), {"tab": "history"})
        self.assertContains(page, "открыть старый файл")
        old = [r for r in entry.history.all() if r.original_name == "Распиновка.pdf"][0]
        r = self.client.get(reverse("kb_history_file", args=[entry.pk, old.history_id]))
        self.assertEqual(b"".join(r.streaming_content), PDF_BYTES)
        self.client.force_login(self.assembler)
        self.assertEqual(self.client.get(reverse("kb_history_file", args=[entry.pk, old.history_id])).status_code, 403)
