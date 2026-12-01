"""Темы оформления портала: какой раздел в какой «сцене».

Цвета и картинки тем — в static/css/src/app.css (блоки [data-theme="..."]).
Чтобы дать разделу свою сцену:
  1. положить картинки static/img/scenes/<тема>-wide.webp (ноутбук) и <тема>-tall.webp (телефон);
  2. добавить блок [data-theme="<тема>"] в app.css;
  3. добавить тему в THEMES и приложение в APP_THEMES ниже.
"""

# Название темы → подпись (для витрины /styleguide/).
THEMES = {
    "workshop": "Мастерская у окна",
    "mail": "Почта смены",
    "night": "Ночная смена",
}

DEFAULT_THEME = "workshop"

# Приложение (модуль, где лежит view страницы) → тема.
# Всё, чего здесь нет, — в теме по умолчанию.
APP_THEMES = {
    "apps.catalog": "mail",
    "apps.stock": "night",  # склад, сканер, страница коробки /b/<код>
}


def theme_for(request):
    """Тема для текущей страницы — по приложению, к которому относится её адрес."""
    match = getattr(request, "resolver_match", None)
    if match is None:
        return DEFAULT_THEME
    module = getattr(match.func, "__module__", "") or ""
    for app, theme in APP_THEMES.items():
        if module == app or module.startswith(app + "."):
            return theme
    return DEFAULT_THEME
