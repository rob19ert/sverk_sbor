"""Пункты верхнего меню — доступны во всех шаблонах как `menu_items`."""
from django.urls import NoReverseMatch, reverse

from .permissions import is_admin
from .themes import theme_context, theme_for

# «Главная» в меню не показываем: адрес / открывает «Задачи» (до шага 10).
MENU_ITEMS = [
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
    return {
        "menu_items": items,
        "menu_active": _active(request, items),
        # Тема оформления раздела (apps/core/themes.py). View может задать свою — она главнее.
        **theme_context(theme_for(request)),
    }


def _active(request, items):
    """Какой пункт меню подсветить: тот, с чьего адреса начинается текущая страница
    (например, «Каталог» — и на /catalog/, и на /catalog/item/5/)."""
    path = getattr(request, "path", "")
    if path == "/":
        return "tasks"  # стартовая страница — это список задач
    best, best_len = None, 0
    for name, _title in items:
        try:
            url = reverse(name)
        except NoReverseMatch:
            continue
        matches = path == url or (url != "/" and path.startswith(url))
        if matches and len(url) > best_len:
            best, best_len = name, len(url)
    return best
