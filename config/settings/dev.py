"""Настройки для разработки на своём компьютере."""
from .base import *  # noqa: F401,F403

DEBUG = True

# Подробные логи в консоль: их видно командой `.\manage.ps1 logs`.
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
