"""Шаблоны изделий и проекты.

Шаблон изделия — дополнение к позиции каталога из раздела «Готовые изделия»:
описание и этапы сборки (BOM добавится на шаге 5).
Проект создаётся из шаблона (или без него — тогда из этапов по умолчанию),
этапы копируются, и дальше проект от шаблона не зависит.
"""
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.urls import reverse
from django.utils import timezone
from simple_history.models import HistoricalRecords

from apps.catalog.models import Item, Section
from apps.core.models import BaseModel


class StageBase(BaseModel):
    """Общее у этапа по умолчанию, этапа шаблона и этапа проекта."""

    name = models.CharField("Название", max_length=200)
    order = models.PositiveIntegerField("Порядок", default=0)
    description = models.TextField("Описание", blank=True)

    class Meta:
        abstract = True
        ordering = ["order", "id"]

    def __str__(self):
        return self.name


class DefaultStage(StageBase):
    """Этапы по умолчанию — копируются в каждый новый шаблон. Правит администратор."""

    class Meta(StageBase.Meta):
        verbose_name = "Этап по умолчанию"
        verbose_name_plural = "Этапы по умолчанию"


class ProductTemplate(BaseModel):
    item = models.OneToOneField(
        Item,
        verbose_name="Изделие из каталога",
        on_delete=models.PROTECT,
        related_name="product_template",
        limit_choices_to={"section": Section.PRODUCTS},
    )
    description = models.TextField("Описание", blank=True)

    history = HistoricalRecords()

    class Meta:
        verbose_name = "Шаблон изделия"
        verbose_name_plural = "Шаблоны изделий"
        ordering = ["item__name"]

    def __str__(self):
        return self.item.name

    @property
    def name(self):
        return self.item.name

    def get_absolute_url(self):
        return reverse("template_detail", args=[self.pk])

    @property
    def is_archived(self):
        return self.item.is_archived

    def unavailable_reason(self):
        """Почему из шаблона нельзя создать проект (None — можно)."""
        if self.item.is_archived:
            return "Изделие в архиве каталога."
        if self.item.is_discontinued:
            return "Изделие снято с производства."
        return None


class TemplateStage(StageBase):
    template = models.ForeignKey(
        ProductTemplate, verbose_name="Шаблон", on_delete=models.CASCADE, related_name="stages"
    )

    class Meta(StageBase.Meta):
        verbose_name = "Этап шаблона"
        verbose_name_plural = "Этапы шаблона"


class Project(BaseModel):
    class Kind(models.TextChoices):
        SERIAL = "serial", "Серийная сборка"
        PROTOTYPE = "prototype", "Прототип"

    class Status(models.TextChoices):
        PLANNED = "planned", "Планируется"
        IN_PROGRESS = "in_progress", "В работе"
        PAUSED = "paused", "На паузе"
        DONE = "done", "Завершён"
        CANCELLED = "cancelled", "Отменён"

    CLOSED_STATUSES = (Status.DONE, Status.CANCELLED)

    name = models.CharField("Название", max_length=200)
    kind = models.CharField("Тип", max_length=20, choices=Kind.choices, default=Kind.SERIAL)
    quantity = models.PositiveIntegerField("Количество изделий", default=1, validators=[MinValueValidator(1)])
    deadline = models.DateField("Дедлайн")
    manager = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Ответственный руководитель",
        on_delete=models.PROTECT,
        related_name="managed_projects",
    )
    status = models.CharField("Статус", max_length=20, choices=Status.choices, default=Status.PLANNED)
    is_verified = models.BooleanField("Проверено", default=False)
    verified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Кто проверил",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    verified_at = models.DateTimeField("Когда проверено", null=True, blank=True)
    # Только для информации: изменения шаблона на проект не влияют.
    template = models.ForeignKey(
        ProductTemplate,
        verbose_name="Создан из шаблона",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="projects",
    )

    history = HistoricalRecords()

    class Meta:
        verbose_name = "Проект"
        verbose_name_plural = "Проекты"
        ordering = ["deadline", "name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("project_detail", args=[self.pk])

    @property
    def is_closed(self):
        return self.status in self.CLOSED_STATUSES

    @property
    def is_overdue(self):
        return not self.is_closed and self.deadline < timezone.localdate()

    def active_stages(self):
        return self.stages.filter(is_removed=False)


class ProjectStage(StageBase):
    class Status(models.TextChoices):
        NOT_STARTED = "not_started", "Не начат"
        IN_PROGRESS = "in_progress", "В работе"
        DONE = "done", "Выполнен"

    project = models.ForeignKey(Project, verbose_name="Проект", on_delete=models.PROTECT, related_name="stages")
    status = models.CharField("Статус", max_length=20, choices=Status.choices, default=Status.NOT_STARTED)
    # Удалённый этап не стирается: так сохраняются его комментарии и история.
    is_removed = models.BooleanField("Удалён", default=False)
    removed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Кто удалил",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    removed_at = models.DateTimeField("Когда удалён", null=True, blank=True)

    history = HistoricalRecords()

    class Meta(StageBase.Meta):
        verbose_name = "Этап проекта"
        verbose_name_plural = "Этапы проекта"

    def get_absolute_url(self):
        return reverse("stage_detail", args=[self.pk])


# --- BOM (список компонентов) ---------------------------------------------------

# Ровно одно из двух: принадлежит шаблону ИЛИ проекту.
BOM_ONE_OWNER = Q(template__isnull=False, project__isnull=True) | Q(template__isnull=True, project__isnull=False)

# Из каких разделов каталога можно добавлять позиции в BOM.
BOM_SECTIONS = (Section.COMPONENTS, Section.BOARDS)


class BomFolder(BaseModel):
    template = models.ForeignKey(
        ProductTemplate, verbose_name="Шаблон", null=True, blank=True,
        on_delete=models.PROTECT, related_name="bom_folders",
    )
    project = models.ForeignKey(
        Project, verbose_name="Проект", null=True, blank=True,
        on_delete=models.PROTECT, related_name="bom_folders",
    )
    name = models.CharField("Название папки", max_length=100)

    history = HistoricalRecords()

    class Meta:
        verbose_name = "Папка BOM"
        verbose_name_plural = "Папки BOM"
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(condition=BOM_ONE_OWNER, name="bom_folder_one_owner"),
            models.UniqueConstraint(
                Lower("name"), "template", "project", nulls_distinct=False,
                name="bom_folder_unique_name",
                violation_error_message="Папка с таким названием уже есть.",
            ),
        ]

    def __str__(self):
        return self.name


class BomLine(BaseModel):
    template = models.ForeignKey(
        ProductTemplate, verbose_name="Шаблон", null=True, blank=True,
        on_delete=models.PROTECT, related_name="bom_lines",
    )
    project = models.ForeignKey(
        Project, verbose_name="Проект", null=True, blank=True,
        on_delete=models.PROTECT, related_name="bom_lines",
    )
    folder = models.ForeignKey(
        BomFolder, verbose_name="Папка", null=True, blank=True,
        on_delete=models.PROTECT, related_name="lines",
    )
    item = models.ForeignKey(Item, verbose_name="Позиция", on_delete=models.PROTECT, related_name="bom_lines")
    quantity = models.PositiveIntegerField("Количество")
    note = models.CharField("Примечание", max_length=255, blank=True)

    history = HistoricalRecords()

    class Meta:
        verbose_name = "Строка BOM"
        verbose_name_plural = "Строки BOM"
        ordering = ["item__name"]
        constraints = [
            models.CheckConstraint(condition=BOM_ONE_OWNER, name="bom_line_one_owner"),
            models.CheckConstraint(condition=Q(quantity__gt=0), name="bom_line_quantity_positive"),
            # Одна позиция в одной папке (и в блоке «Без папки») — один раз.
            models.UniqueConstraint(
                fields=["template", "project", "folder", "item"], nulls_distinct=False,
                name="bom_line_unique_item_in_folder",
            ),
        ]

    def __str__(self):
        return f"{self.item.name} — {self.quantity} шт."
