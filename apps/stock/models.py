"""Склад: места хранения, коробки и журнал операций.

Журнал операций (StockOperation) — источник правды. Box.quantity — текущий
остаток для быстрого показа; он меняется только в services.py вместе с записью
операции, в одной транзакции. Команда manage.py check_stock сверяет одно с другим.
"""
import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.urls import reverse
from simple_history.models import HistoricalRecords

from apps.catalog.models import Item
from apps.core.models import BaseModel

# Алфавит кода коробки: без похожих символов (0/O, 1/I/L), чтобы код легко читался с этикетки.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8


def new_box_code():
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


class StorageLocation(BaseModel):
    """Место хранения: стеллаж → полка → ячейка."""

    class Level(models.IntegerChoices):
        RACK = 1, "Стеллаж"
        SHELF = 2, "Полка"
        CELL = 3, "Ячейка"

    level = models.PositiveSmallIntegerField("Уровень", choices=Level.choices)
    parent = models.ForeignKey(
        "self", verbose_name="Входит в", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    name = models.CharField("Название", max_length=100)
    is_archived = models.BooleanField("В архиве", default=False)

    history = HistoricalRecords()

    class Meta:
        verbose_name = "Место хранения"
        verbose_name_plural = "Места хранения"
        ordering = ["name"]
        constraints = [
            # У стеллажа нет родителя, у полки и ячейки — есть.
            models.CheckConstraint(
                condition=Q(level=1, parent__isnull=True) | Q(level__in=[2, 3], parent__isnull=False),
                name="location_parent_by_level",
            ),
            models.UniqueConstraint(
                Lower("name"), "parent", nulls_distinct=False,
                name="location_unique_name",
                violation_error_message="Место с таким названием здесь уже есть.",
            ),
        ]

    def __str__(self):
        return self.full_name

    @property
    def full_name(self):
        """«Стеллаж 3 / Полка 2 / Ячейка B». Для списков подгружайте parent__parent заранее."""
        parts, node = [], self
        while node is not None:
            parts.append(node.name)
            node = node.parent
        return " / ".join(reversed(parts))

    @property
    def child_level(self):
        """Какой уровень можно добавить внутрь (None — ячейка, глубже нельзя)."""
        return self.level + 1 if self.level < self.Level.CELL else None

    def clean(self):
        if self.parent_id and self.parent.level != self.level - 1:
            raise ValidationError("Полка ставится в стеллаж, ячейка — в полку.")


class BoxQuerySet(models.QuerySet):
    def with_location(self):
        return self.select_related("item", "location__parent__parent")


class Box(BaseModel):
    code = models.CharField("Код коробки", max_length=CODE_LENGTH, unique=True, default=new_box_code, editable=False)
    item = models.ForeignKey(Item, verbose_name="Позиция", on_delete=models.PROTECT, related_name="boxes")
    location = models.ForeignKey(
        StorageLocation, verbose_name="Место хранения", on_delete=models.PROTECT, related_name="boxes"
    )
    # Меняется только в services.py вместе с записью в журнал.
    quantity = models.PositiveIntegerField("Остаток", default=0, editable=False)
    is_archived = models.BooleanField("В архиве", default=False)

    objects = BoxQuerySet.as_manager()

    class Meta:
        verbose_name = "Коробка"
        verbose_name_plural = "Коробки"
        ordering = ["item__name", "code"]
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gte=0), name="box_quantity_not_negative"),
        ]

    def __str__(self):
        return f"{self.code} — {self.item.name}"

    def get_absolute_url(self):
        return reverse("box_detail", args=[self.code])

    @property
    def qr_url(self):
        """Ссылка, зашитая в QR-код: открывается обычной камерой телефона."""
        return settings.PORTAL_URL + self.get_absolute_url()


class StockOperation(BaseModel):
    """Строка журнала. Не меняется и не удаляется."""

    class Kind(models.TextChoices):
        RECEIPT = "receipt", "Приход"
        ISSUE = "issue", "Списание под задачу"
        RETURN = "return", "Возврат на склад"
        MOVE = "move", "Перемещение"
        ADJUST = "adjust", "Корректировка"
        WRITEOFF = "writeoff", "Списание брака/потерь"
        REJECT = "reject", "Отклонение списания"

    class Confirmation(models.TextChoices):
        PENDING = "pending", "Ждёт подтверждения"
        CONFIRMED = "confirmed", "Подтверждено"
        REJECTED = "rejected", "Отклонено"

    kind = models.CharField("Тип", max_length=20, choices=Kind.choices)
    box = models.ForeignKey(Box, verbose_name="Коробка", on_delete=models.PROTECT, related_name="operations")
    # Насколько изменился остаток: + приход/возврат, − списание, разница при корректировке, 0 при перемещении.
    quantity_change = models.IntegerField("Изменение")
    quantity_after = models.PositiveIntegerField("Остаток после")
    from_location = models.ForeignKey(
        StorageLocation, verbose_name="Откуда", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    to_location = models.ForeignKey(
        StorageLocation, verbose_name="Куда", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    task = models.ForeignKey(
        "tasks.Task", verbose_name="Задача", null=True, blank=True, on_delete=models.PROTECT, related_name="stock_operations"
    )
    reason = models.TextField("Причина", blank=True)
    # Только для списания под задачу: ждёт / подтверждено / отклонено.
    confirmation = models.CharField("Подтверждение", max_length=20, choices=Confirmation.choices, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="Кто подтвердил или отклонил",
        null=True, blank=True, on_delete=models.PROTECT, related_name="+",
    )
    confirmed_at = models.DateTimeField("Когда подтвердили или отклонили", null=True, blank=True)
    # У возврата и у отклонения — исходное списание. По нему считается, сколько ещё можно вернуть.
    source_operation = models.ForeignKey(
        "self", verbose_name="Исходное списание", null=True, blank=True, on_delete=models.PROTECT,
        related_name="followups",
    )
    # Одноразовый номер формы: повторная отправка той же формы не создаёт вторую операцию.
    client_token = models.UUIDField("Номер формы", null=True, blank=True, unique=True, editable=False)

    class Meta:
        verbose_name = "Операция по складу"
        verbose_name_plural = "Операции по складу"
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["-created_at"])]

    def __str__(self):
        return f"{self.get_kind_display()} {self.signed_change} — {self.box.code}"

    @property
    def signed_change(self):
        return f"+{self.quantity_change}" if self.quantity_change > 0 else str(self.quantity_change)

    # Единственное, что можно поменять у готовой записи, — отметку о подтверждении (services.py).
    CONFIRMATION_FIELDS = frozenset({"confirmation", "confirmed_by", "confirmed_at", "updated_at"})

    def save(self, *args, **kwargs):
        if self.pk is not None:
            fields = set(kwargs.get("update_fields") or ())
            if not fields or not fields <= self.CONFIRMATION_FIELDS:
                raise ValidationError("Операции склада не изменяются.")
        super().save(*args, **kwargs)

    @property
    def taken(self):
        """Сколько взято этим списанием (положительное число)."""
        return -self.quantity_change

    def delete(self, *args, **kwargs):
        raise ValidationError("Операции склада не удаляются.")


class Discrepancy(BaseModel):
    """Сообщение «в коробке на самом деле другое количество». Остаток само не меняет."""

    class Status(models.TextChoices):
        OPEN = "open", "Открыто"
        FIXED = "fixed", "Остаток исправлен"
        CLOSED = "closed", "Закрыто без изменений"

    box = models.ForeignKey(Box, verbose_name="Коробка", on_delete=models.PROTECT, related_name="discrepancies")
    recorded_quantity = models.PositiveIntegerField("Было в базе")
    actual_quantity = models.PositiveIntegerField("Лежит на самом деле")
    comment = models.TextField("Комментарий", blank=True)
    status = models.CharField("Статус", max_length=20, choices=Status.choices, default=Status.OPEN)
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="Кто закрыл", null=True, blank=True,
        on_delete=models.PROTECT, related_name="+",
    )
    resolved_at = models.DateTimeField("Когда закрыли", null=True, blank=True)
    adjust_operation = models.ForeignKey(
        StockOperation, verbose_name="Корректировка", null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    client_token = models.UUIDField("Номер формы", null=True, blank=True, unique=True, editable=False)

    class Meta:
        verbose_name = "Расхождение"
        verbose_name_plural = "Расхождения"
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.box.code}: в базе {self.recorded_quantity}, на деле {self.actual_quantity}"

    @property
    def is_open(self):
        return self.status == self.Status.OPEN
