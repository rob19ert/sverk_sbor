import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth.models import AbstractUser, Group, UserManager
from django.db import models
from django.utils import timezone

from apps.core.models import BaseModel

INVITATION_DAYS = 3  # срок приглашения по умолчанию
RESET_LINK_HOURS = 24  # срок ссылки на сброс пароля


def make_token():
    """Новая секретная ссылка: (сам токен, его отпечаток для базы).

    В базе хранится только отпечаток (SHA-256). По отпечатку нельзя
    восстановить ссылку, поэтому копия базы не даёт доступа к порталу.
    """
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token):
    return hashlib.sha256(token.encode()).hexdigest()


class PortalUserManager(UserManager):
    def assignable(self):
        """Кого можно выбирать в списках назначения: только не заблокированных."""
        return self.filter(is_active=True)


class User(AbstractUser):
    """Пользователь портала.

    Роли — группы Django (см. apps/core/permissions.py).
    Блокировка (увольнение) — is_active=False; пользователей не удаляем.
    Дата создания — стандартное поле date_joined.
    """

    middle_name = models.CharField("Отчество", max_length=150, blank=True)
    updated_at = models.DateTimeField("Изменено", auto_now=True)
    created_by = models.ForeignKey(
        "self",
        verbose_name="Кто создал",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        editable=False,
    )

    objects = PortalUserManager()

    class Meta:
        verbose_name = "Пользователь"
        verbose_name_plural = "Пользователи"
        ordering = ["last_name", "first_name", "middle_name", "username"]

    def get_full_name(self):
        parts = [self.last_name, self.first_name, self.middle_name]
        return " ".join(p for p in parts if p).strip()

    @property
    def display_name(self):
        """Имя для показа: ФИО (или логин), у заблокированных — с пометкой."""
        name = self.get_full_name() or self.username
        if not self.is_active:
            name += " (уволен)"
        return name

    def __str__(self):
        return self.display_name


class OneTimeLink(BaseModel):
    """Общая часть приглашения и ссылки на сброс пароля."""

    token_hash = models.CharField(max_length=64, unique=True, editable=False)
    expires_at = models.DateTimeField("Действует до")
    is_used = models.BooleanField("Использовано", default=False)
    is_cancelled = models.BooleanField("Отменено", default=False)

    class Meta:
        abstract = True
        ordering = ["-created_at"]

    @property
    def is_expired(self):
        return self.expires_at <= timezone.now()

    @property
    def is_valid(self):
        return not self.is_used and not self.is_cancelled and not self.is_expired

    @property
    def status(self):
        if self.is_used:
            return "Использовано"
        if self.is_cancelled:
            return "Отменено"
        if self.is_expired:
            return "Истекло"
        return "Действует"

    @classmethod
    def find_valid(cls, token):
        """Действующая ссылка по токену или None."""
        link = cls.objects.filter(token_hash=hash_token(token)).first()
        if link is None or not link.is_valid:
            return None
        return link


class Invitation(OneTimeLink):
    last_name = models.CharField("Фамилия", max_length=150)
    first_name = models.CharField("Имя", max_length=150)
    middle_name = models.CharField("Отчество", max_length=150, blank=True)
    roles = models.ManyToManyField(Group, verbose_name="Роли", related_name="+")
    user = models.ForeignKey(
        User,
        verbose_name="Созданный пользователь",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="+",
        editable=False,
    )

    class Meta(OneTimeLink.Meta):
        verbose_name = "Приглашение"
        verbose_name_plural = "Приглашения"

    def __str__(self):
        return f"Приглашение: {self.full_name}"

    @property
    def full_name(self):
        parts = [self.last_name, self.first_name, self.middle_name]
        return " ".join(p for p in parts if p)

    @classmethod
    def unused_by(cls, user):
        """Действующие приглашения, созданные этим человеком."""
        return cls.objects.filter(
            created_by=user,
            is_used=False,
            is_cancelled=False,
            expires_at__gt=timezone.now(),
        )

    def save_new(self, created_by, roles, days=INVITATION_DAYS):
        """Сохраняет новое приглашение и возвращает секретный токен."""
        token, self.token_hash = make_token()
        self.expires_at = timezone.now() + timedelta(days=days)
        self.created_by = created_by
        self.save()
        self.roles.set(roles)
        return token


class PasswordResetLink(OneTimeLink):
    user = models.ForeignKey(
        User,
        verbose_name="Сотрудник",
        on_delete=models.PROTECT,
        related_name="reset_links",
    )

    class Meta(OneTimeLink.Meta):
        verbose_name = "Ссылка на сброс пароля"
        verbose_name_plural = "Ссылки на сброс пароля"

    def __str__(self):
        return f"Сброс пароля: {self.user}"

    @classmethod
    def create_for(cls, user, created_by):
        """Создаёт ссылку (старые ссылки этого человека отменяются). Возвращает токен."""
        cls.objects.filter(user=user, is_used=False, is_cancelled=False).update(
            is_cancelled=True, updated_at=timezone.now()
        )
        token, token_hash = make_token()
        cls.objects.create(
            user=user,
            token_hash=token_hash,
            expires_at=timezone.now() + timedelta(hours=RESET_LINK_HOURS),
            created_by=created_by,
        )
        return token
