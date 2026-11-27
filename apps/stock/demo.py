"""Демо-склад для manage.py seed_demo. Повторный запуск не создаёт дубликатов."""
from apps.catalog.models import Item

from . import services
from .models import Box, StorageLocation

# (позиция, место — путь из названий, количество)
DEMO_BOXES = [
    ("Резистор 10 кОм 0603", ("Стеллаж 1", "Полка 1", "Ячейка A"), 500),
    ("Резистор 1 кОм 0603", ("Стеллаж 1", "Полка 1", "Ячейка B"), 300),
    ("Конденсатор 100 нФ 0603", ("Стеллаж 1", "Полка 2"), 200),
    ("STM32F405RGT6 (старая ревизия)", ("Стеллаж 1", "Полка 2"), 4),
    ("Плата ПК-1 ревизия B", ("Стеллаж 2",), 6),
]


def _location(user, path):
    parent = None
    for name in path:
        loc = StorageLocation.objects.filter(parent=parent, name=name).first()
        parent = loc or services.create_location(user, name, parent)
    return parent


def seed_stock(manager):
    """Места хранения и коробки с приходом. Возвращает число новых коробок."""
    created = 0
    for item_name, path, quantity in DEMO_BOXES:
        item = Item.objects.filter(name=item_name).first()
        if item is None or Box.objects.filter(item=item).exists():
            continue
        services.receive_new_box(manager, item, _location(manager, path), quantity)
        created += 1
    return created
