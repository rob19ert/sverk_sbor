from django.apps import AppConfig


class StockConfig(AppConfig):
    name = "apps.stock"
    verbose_name = "Склад"

    def ready(self):
        from . import tails  # noqa: F401 — регистрирует проверки «хвостов»
