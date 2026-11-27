"""Сверка остатков: box.quantity должен совпадать с суммой операций коробки.

    docker compose exec web python manage.py check_stock

Если всё сходится — пишет «Расхождений нет». Если нет — печатает коробки
с расхождениями и завершается с ошибкой (код 1), чтобы это заметил скрипт проверки.
"""
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Sum
from django.db.models.functions import Coalesce

from apps.stock.models import Box


class Command(BaseCommand):
    help = "Сверяет остаток каждой коробки с суммой операций в журнале."

    def handle(self, *args, **options):
        boxes = Box.objects.select_related("item").annotate(ops_total=Coalesce(Sum("operations__quantity_change"), 0))
        problems = [b for b in boxes if b.quantity != b.ops_total]
        for box in problems:
            self.stdout.write(
                f"{box.code} ({box.item.name}): в коробке {box.quantity}, по журналу {box.ops_total}"
            )
        if problems:
            raise CommandError(f"Расхождений: {len(problems)}.")
        self.stdout.write(self.style.SUCCESS(f"Расхождений нет. Проверено коробок: {len(boxes)}."))
