"""База знаний: записи (ссылка, изображение или PDF) и общий список тегов."""
import os
import re
import uuid

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.db import models
from django.db.models import Q
from django.urls import reverse
from django.utils.deconstruct import deconstructible
from simple_history.models import HistoricalRecords

from apps.core.models import BaseModel


@deconstructible
class KbStorage(FileSystemStorage):
    """Хранилище файлов базы знаний — вне /media/, путь берётся из настроек при каждом обращении
    (так тесты могут подменить папку через override_settings)."""

    def __init__(self):
        super().__init__()

    @property
    def base_location(self):
        return str(settings.KB_FILES_ROOT)

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    @property
    def base_url(self):
        return None  # прямой ссылки на файл нет — только через страницу записи


kb_storage = KbStorage()


def file_upload_to(instance, filename):
    """Случайное имя на диске: по имени файла нельзя угадать адрес. Настоящее имя — в original_name."""
    ext = os.path.splitext(filename)[1].lower()
    return f"files/{uuid.uuid4().hex}{ext}"


def thumb_upload_to(instance, filename):
    return f"thumbs/{uuid.uuid4().hex}.jpg"


def tag_key(name):
    """Ключ для сравнения тегов: без учёта регистра и лишних пробелов («Прошивка » = «прошивка»)."""
    return re.sub(r"\s+", " ", (name or "").strip()).casefold()


def clean_tag_name(name):
    return re.sub(r"\s+", " ", (name or "").strip())


class Tag(BaseModel):
    name = models.CharField("Название", max_length=50)
    key = models.CharField("Ключ для сравнения", max_length=50, unique=True, editable=False)

    class Meta:
        verbose_name = "Тег"
        verbose_name_plural = "Теги"
        ordering = ["key"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        self.name = clean_tag_name(self.name)
        self.key = tag_key(self.name)
        super().save(*args, **kwargs)


class Entry(BaseModel):
    class Kind(models.TextChoices):
        LINK = "link", "Ссылка"
        IMAGE = "image", "Изображение"
        FILE = "file", "Файл (PDF)"

    title = models.CharField("Название", max_length=200)
    kind = models.CharField("Тип", max_length=10, choices=Kind.choices)
    url = models.URLField("Адрес ссылки", max_length=2000, blank=True)
    file = models.FileField("Файл", upload_to=file_upload_to, storage=kb_storage, max_length=200, blank=True)
    thumbnail = models.FileField(
        "Миниатюра", upload_to=thumb_upload_to, storage=kb_storage, max_length=200, blank=True, editable=False
    )
    original_name = models.CharField("Имя файла", max_length=255, blank=True, editable=False)
    file_size = models.PositiveIntegerField("Размер файла, байт", null=True, blank=True, editable=False)
    description = models.TextField("Описание", blank=True)
    tags = models.ManyToManyField(Tag, verbose_name="Теги", blank=True, related_name="entries")
    is_archived = models.BooleanField("В архиве", default=False)

    history = HistoricalRecords(m2m_fields=[tags])

    class Meta:
        verbose_name = "Запись базы знаний"
        verbose_name_plural = "Записи базы знаний"
        ordering = ["-updated_at", "-id"]
        constraints = [
            # Ровно одно: у ссылки — адрес, у изображения и файла — загруженный файл.
            models.CheckConstraint(
                condition=(Q(kind="link") & ~Q(url="") & Q(file=""))
                | (Q(kind__in=["image", "file"]) & Q(url="") & ~Q(file="")),
                name="kb_entry_one_source",
            ),
        ]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse("kb_entry", args=[self.pk])

    @property
    def is_link(self):
        return self.kind == self.Kind.LINK

    @property
    def is_image(self):
        return self.kind == self.Kind.IMAGE

    @property
    def download_name(self):
        if self.is_image:
            base = os.path.splitext(self.original_name or self.title)[0]
            return f"{base}.jpg"  # изображение пересохранено в JPEG
        return self.original_name or f"{self.title}.pdf"
