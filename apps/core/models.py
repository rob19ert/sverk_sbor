from datetime import timedelta

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.utils import timezone
from simple_history.models import HistoricalRecords


class BaseModel(models.Model):
    """Общая основа для моделей портала: кто и когда создал, когда изменил.

    Абстрактная — своей таблицы в базе не имеет, поля добавляются
    в каждую модель-наследника.
    """

    created_at = models.DateTimeField("Создано", auto_now_add=True)
    updated_at = models.DateTimeField("Изменено", auto_now=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Кто создал",
        # Пусто, если запись создана системой (например, при отмене проекта).
        null=True,
        blank=True,
        # Пользователей не удаляем (только блокируем), поэтому удаление
        # пользователя, у которого есть записи, запрещено.
        on_delete=models.PROTECT,
        related_name="+",
        editable=False,
    )

    class Meta:
        abstract = True


class PortalSettings(BaseModel):
    """Настройки портала. В базе всегда ровно одна запись (с id = 1)."""

    warehouse_manager = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Ответственный за склад",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )

    class Meta:
        verbose_name = "Настройки портала"
        verbose_name_plural = "Настройки портала"

    def __str__(self):
        return "Настройки портала"

    def save(self, *args, **kwargs):
        self.pk = 1  # вторая запись появиться не может
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


# --- Комментарии ---------------------------------------------------------------

# Сколько времени автор может править свой комментарий.
COMMENT_EDIT_WINDOW = timedelta(days=1)


class Comment(BaseModel):
    """Комментарий к чему угодно: проекту, этапу, а позже — к задаче.

    Не удаляется. Автор может поправить текст в течение суток,
    руководитель может скрыть любой комментарий (скрытый видят только руководители).
    Автор — поле created_by.
    """

    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, verbose_name="Тип записи")
    object_id = models.PositiveBigIntegerField("Номер записи")
    target = GenericForeignKey("content_type", "object_id")
    text = models.TextField("Текст")
    # Особая пометка, например «Возврат в работу».
    label = models.CharField("Пометка", max_length=50, blank=True)
    edited_at = models.DateTimeField("Исправлено", null=True, blank=True)
    is_hidden = models.BooleanField("Скрыт", default=False)
    hidden_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        verbose_name="Кто скрыл",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
    )
    hidden_at = models.DateTimeField("Когда скрыт", null=True, blank=True)

    history = HistoricalRecords()

    class Meta:
        verbose_name = "Комментарий"
        verbose_name_plural = "Комментарии"
        ordering = ["-created_at", "-id"]  # новые сверху
        indexes = [models.Index(fields=["content_type", "object_id"])]

    def __str__(self):
        return self.text[:50]

    def can_edit(self, user):
        return (
            user.is_authenticated
            and user.is_active
            and user.pk == self.created_by_id
            and not self.is_hidden
            and timezone.now() - self.created_at < COMMENT_EDIT_WINDOW
        )
