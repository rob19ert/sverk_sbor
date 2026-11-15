"""Пункты верхнего меню — доступны во всех шаблонах как `menu_items`."""
from .permissions import is_admin

MENU_ITEMS = [
    ("home", "Главная"),
    ("tasks", "Задачи"),
    ("projects", "Проекты"),
    ("catalog", "Каталог"),
    ("warehouse", "Склад"),
    ("knowledge", "База знаний"),
]

# Видны только администратору (доступ всё равно проверяется на сервере).
ADMIN_MENU_ITEMS = [
    ("staff_list", "Сотрудники"),
    ("portal_settings", "Настройки"),
]


def menu(request):
    items = list(MENU_ITEMS)
    user = getattr(request, "user", None)
    if user is not None and is_admin(user):
        items += ADMIN_MENU_ITEMS
    return {"menu_items": items}
