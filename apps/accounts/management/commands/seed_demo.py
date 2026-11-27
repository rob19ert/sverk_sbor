"""Тестовые пользователи, демо-каталог, проекты, задачи и склад для проверки на своём компьютере.

    docker compose exec web python manage.py seed_demo

На боевом сервере (DEBUG=False) команда отказывается работать.
Повторный запуск безопасен: пользователи обновляются, а не дублируются.
"""
import secrets

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand, CommandError

from apps.accounts.models import User
from apps.catalog.demo import seed_catalog
from apps.projects.demo import seed_projects
from apps.stock.demo import seed_stock
from apps.tasks.demo import seed_tasks
from apps.core.permissions import ADMIN, ASSEMBLER, MANAGER

DEMO_USERS = [
    ("admin_demo", "Демо", "Администратор", [ADMIN]),
    ("manager_demo", "Демо", "Руководитель", [MANAGER]),
    ("assembler_demo", "Демо", "Сборщик", [ASSEMBLER]),
    ("manager_assembler_demo", "Демо", "Руководитель-Сборщик", [MANAGER, ASSEMBLER]),
]


class Command(BaseCommand):
    help = "Создаёт тестовых пользователей с разными ролями, демо-каталог, проекты, задачи и склад (только при DEBUG=True)."

    def add_arguments(self, parser):
        parser.add_argument("--password", help="Пароль для всех тестовых пользователей (иначе — случайный).")

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("Команда работает только при DEBUG=True. На боевом сервере запуск запрещён.")

        password = options["password"] or secrets.token_urlsafe(9)
        for username, last_name, first_name, roles in DEMO_USERS:
            user, created = User.objects.get_or_create(username=username)
            user.last_name = last_name
            user.first_name = first_name
            user.is_active = True
            user.set_password(password)
            user.save()
            user.groups.set(Group.objects.filter(name__in=roles))
            action = "создан" if created else "обновлён"
            self.stdout.write(f"{username} ({', '.join(roles)}) — {action}")

        manager = User.objects.get(username="manager_demo")
        cats, items = seed_catalog(manager)
        self.stdout.write(f"Каталог: новых категорий {cats}, новых позиций {items}")
        templates, projects = seed_projects(manager)
        self.stdout.write(f"Проекты: новых шаблонов {templates}, новых проектов {projects}")
        self.stdout.write(f"Задачи: новых {seed_tasks(manager)}")
        self.stdout.write(f"Склад: новых коробок {seed_stock(manager)}")

        self.stdout.write(self.style.SUCCESS(f"Пароль для всех тестовых пользователей: {password}"))
