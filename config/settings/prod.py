"""Настройки для сервера. Заготовка — окончательно настроим на этапе 10."""
from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401,F403

DEBUG = False

# Не даём запустить сервер с ключом из образца или слишком коротким ключом:
# с известным ключом можно подделать вход под любым пользователем.
if SECRET_KEY.startswith("change-me") or len(SECRET_KEY) < 50:  # noqa: F405
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY в .env не задан или слишком короткий (нужно 50+ символов). "
        "Сгенерируйте новый ключ, см. README."
    )

if not ALLOWED_HOSTS:  # noqa: F405
    raise ImproperlyConfigured("Укажите адрес сервера в DJANGO_ALLOWED_HOSTS в .env.")

# Сайт работает за Caddy, который принимает HTTPS и передаёт запрос дальше.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "WARNING"},
}
