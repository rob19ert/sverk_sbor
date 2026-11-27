"""Каталог электроники: разделы, категории и позиции.

Раздел — фиксированный выбор (три варианта), категории вкладываются
друг в друга на любую глубину, позиции лежат в категории или прямо в разделе.
Ничего не удаляется: и категории, и позиции уходят в архив.
"""
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.functions import Lower
from django.urls import reverse
from simple_history.models import HistoricalRecords

from apps.core.models import BaseModel

# Разделитель в пути категории: «Компоненты › Резисторы › SMD».
PATH_SEPARATOR = " › "


class Section(models.TextChoices):
    COMPONENTS = "components", "Компоненты"
    BOARDS = "boards", "Платы"
    PRODUCTS = "products", "Готовые изделия"


class Category(BaseModel):
    section = models.CharField("Раздел", max_length=20, choices=Section.choices)
    name = models.CharField("Название", max_length=150)
    parent = models.ForeignKey(
        "self",
        verbose_name="Родительская категория",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="children",
    )
    is_archived = models.BooleanField("В архиве", default=False)

    history = HistoricalRecords()

    class Meta:
        verbose_name = "Категория"
        verbose_name_plural = "Категории"
        ordering = ["name"]
        constraints = [
            # Страховка на уровне базы: у одного родителя нет двух категорий
            # с одинаковым названием (без учёта регистра букв).
            models.UniqueConstraint(
                Lower("name"),
                "section",
                "parent",
                nulls_distinct=False,
                name="catalog_category_unique_name_in_parent",
                violation_error_message="Категория с таким названием здесь уже есть.",
            ),
        ]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("catalog_category", args=[self.pk])

    # --- Дерево -------------------------------------------------------------

    def ancestors(self, include_self=True):
        """Цепочка от верхней категории до этой (для «хлебных крошек»)."""
        chain = [self] if include_self else []
        node, seen = self.parent, {self.pk}
        while node is not None and node.pk not in seen:
            seen.add(node.pk)
            chain.append(node)
            node = node.parent
        return list(reversed(chain))

    @property
    def path(self):
        return PATH_SEPARATOR.join(c.name for c in self.ancestors())

    def descendant_ids(self):
        """id всех вложенных категорий на любой глубине (без самой категории)."""
        result, frontier = set(), {self.pk}
        while frontier:
            frontier = set(
                Category.objects.filter(parent_id__in=frontier).values_list("pk", flat=True)
            ) - result
            result |= frontier
        return result

    # --- Проверки -----------------------------------------------------------

    def clean(self):
        errors = {}
        if self.parent_id:
            parent = self.parent
            if parent.section != self.section:
                errors["parent"] = "Родительская категория должна быть из того же раздела."
            elif parent.is_archived and not self.is_archived:
                errors["parent"] = "Родительская категория в архиве."
            else:
                # Запрет циклов: идём вверх по родителям; если встретили
                # саму категорию — её пытаются вложить в себя или в потомка.
                node, seen = parent, set()
                while node is not None and node.pk not in seen:
                    if self.pk and node.pk == self.pk:
                        errors["parent"] = (
                            "Нельзя вложить категорию в саму себя или в свою подкатегорию."
                        )
                        break
                    seen.add(node.pk)
                    node = node.parent

        if self.name and self.section:
            siblings = Category.objects.filter(
                section=self.section, parent_id=self.parent_id, name__iexact=self.name.strip()
            ).exclude(pk=self.pk)
            if siblings.exists():
                errors["name"] = "Категория с таким названием здесь уже есть."
        if errors:
            raise ValidationError(errors)

    def archive_blocker(self):
        """Почему категорию нельзя убрать в архив (None — можно)."""
        if self.items.filter(is_archived=False).exists():
            return "В категории есть позиции не в архиве. Сначала перенесите их или уберите в архив."
        if self.children.filter(is_archived=False).exists():
            return "В категории есть подкатегории не в архиве. Сначала уберите в архив их."
        return None

    def restore_blocker(self):
        if self.parent_id and self.parent.is_archived:
            return f"Родительская категория «{self.parent.name}» в архиве. Сначала верните её."
        return None


def category_paths(section):
    """Словарь {id категории: «Путь › к › категории»} для всего раздела одним запросом."""
    cats = {c.pk: c for c in Category.objects.filter(section=section).only("pk", "name", "parent_id")}
    paths = {}

    def build(pk, depth=0):
        if pk in paths:
            return paths[pk]
        cat = cats[pk]
        if cat.parent_id in cats and depth < 100:
            result = build(cat.parent_id, depth + 1) + PATH_SEPARATOR + cat.name
        else:
            result = cat.name
        paths[pk] = result
        return result

    for pk in cats:
        build(pk)
    return paths


def photo_upload_to(instance, filename):
    return f"catalog/photos/{filename}"


def thumb_upload_to(instance, filename):
    return f"catalog/thumbs/{filename}"


class Item(BaseModel):
    section = models.CharField("Раздел", max_length=20, choices=Section.choices)
    category = models.ForeignKey(
        Category,
        verbose_name="Категория",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="items",
        help_text="Пусто — позиция лежит прямо в разделе.",
    )
    name = models.CharField("Наименование", max_length=255)
    photo = models.ImageField("Фото", upload_to=photo_upload_to, blank=True)
    photo_thumb = models.ImageField("Миниатюра", upload_to=thumb_upload_to, blank=True, editable=False)
    note = models.TextField("Примечание", blank=True)
    is_discontinued = models.BooleanField("Снят с производства", default=False)
    replacement = models.ForeignKey(
        "self",
        verbose_name="Замена",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="replaces",
        help_text="Аналог из того же раздела.",
    )
    min_stock = models.PositiveIntegerField("Минимальный остаток", default=0)
    is_archived = models.BooleanField("В архиве", default=False)

    history = HistoricalRecords()

    class Meta:
        verbose_name = "Позиция каталога"
        verbose_name_plural = "Позиции каталога"
        ordering = ["name"]

    def __str__(self):
        return self.name

    def get_absolute_url(self):
        return reverse("item_detail", args=[self.pk])

    # --- Склад ---------------------------------------------------------------

    def stock_total(self):
        """Сколько всего на складе (по неархивным коробкам).

        В списках используйте apps.stock.queries.with_stock(qs) — тогда сумма уже
        посчитана одним запросом (поле stock_sum) и отдельного запроса не будет.
        """
        cached = self.__dict__.get("stock_sum")
        if cached is not None:
            return cached
        from apps.stock.queries import item_stock_total

        return item_stock_total(self)

    def stock_locations(self):
        """Где лежит: непустые коробки с местами хранения."""
        from apps.stock.queries import item_boxes

        return item_boxes(self)

    # --- Проверки -----------------------------------------------------------

    def clean(self):
        errors = {}
        if self.category_id:
            if self.category.section != self.section:
                errors["category"] = "Категория должна быть из того же раздела."
            elif self.category.is_archived and not self.is_archived:
                errors["category"] = "Категория в архиве."

        if self.replacement_id:
            rep = self.replacement
            if self.pk and rep.pk == self.pk:
                errors["replacement"] = "Позиция не может быть заменой самой себе."
            elif rep.section != self.section:
                errors["replacement"] = "Замена должна быть из того же раздела."
            elif rep.is_archived:
                errors["replacement"] = "Замена в архиве — выберите другую позицию."
            elif not self.is_discontinued:
                errors["replacement"] = "Замену указывают только у позиции, снятой с производства."
        if errors:
            raise ValidationError(errors)

    def archive_blocker(self):
        total = self.stock_total()
        if total:
            return f"На складе ещё {total} шт. В архив можно убрать только позицию с нулевым остатком."
        return None

    def restore_blocker(self):
        if self.category_id and self.category.is_archived:
            return f"Категория «{self.category.name}» в архиве. Сначала верните её или перенесите позицию."
        return None
