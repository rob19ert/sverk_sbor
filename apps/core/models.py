from django.conf import settings
from django.db import models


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
