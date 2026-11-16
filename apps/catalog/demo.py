"""Демо-каталог для manage.py seed_demo. Повторный запуск не создаёт дубликатов."""
from .models import Category, Item, Section

# (раздел, путь категорий, [позиции]). Позиция: наименование или (наименование, параметры).
DEMO_CATALOG = [
    (Section.COMPONENTS, ["Резисторы", "SMD 0603"], ["Резистор 10 кОм 0603", "Резистор 1 кОм 0603"]),
    (Section.COMPONENTS, ["Конденсаторы"], ["Конденсатор 100 нФ 0603", "Конденсатор 10 мкФ 0805"]),
    (
        Section.COMPONENTS,
        ["Микросхемы", "Микроконтроллеры"],
        [
            "STM32F405RGT6",
            ("STM32F405RGT6 (старая ревизия)", {"is_discontinued": True, "replacement": "STM32F405RGT6"}),
        ],
    ),
    (Section.BOARDS, ["Полётные контроллеры"], ["Плата ПК-1 ревизия B", "Плата ПК-2 ревизия A"]),
    (Section.PRODUCTS, ["Квадрокоптеры"], ["Квадрокоптер учебный К-1"]),
]


def seed_catalog(user):
    """Создаёт демо-категории и позиции. Возвращает (сколько категорий, сколько позиций)."""
    cat_count = item_count = 0
    for section, path, items in DEMO_CATALOG:
        parent = None
        for name in path:
            parent, created = Category.objects.get_or_create(
                section=section, parent=parent, name=name, defaults={"created_by": user}
            )
            cat_count += created
        for entry in items:
            name, extra = (entry, {}) if isinstance(entry, str) else entry
            extra = dict(extra)
            replacement_name = extra.pop("replacement", None)
            if replacement_name:
                extra["replacement"] = Item.objects.get(section=section, name=replacement_name)
            _, created = Item.objects.get_or_create(
                section=section, name=name, defaults={"category": parent, "created_by": user, **extra}
            )
            item_count += created
    return cat_count, item_count
