"""Темы оформления портала: какой раздел в какой «сцене».

Цвета и картинки тем — в static/css/src/app.css (блоки [data-theme="..."]).
Чтобы дать разделу свою сцену:
  1. положить картинку static/img/scenes/<тема>-wide.webp (и <тема>-tall.webp, если сцена во весь экран телефона);
  2. добавить блок [data-theme="<тема>"] в app.css;
  3. добавить тему в THEMES и приложение в APP_THEMES (или адрес в URL_THEMES) ниже.
"""

# Название темы → подпись (для витрины /styleguide/).
THEMES = {
    "workshop": "Мастерская у окна",
    "home": "Главная",
    "mail": "Почта смены",
    "night": "Ночная смена",
    "projects": "Проекты",
    "kb": "База знаний",
    "staff": "Сотрудники",
    "settings": "Настройки",
}

DEFAULT_THEME = "workshop"

# Темы 2-го набора макетов: на телефоне окно страницы начинается ниже, чтобы сверху была видна сцена
# (у тем 1-го набора то же делает промежуток px-scene-gap в шаблонах списков).
# Сцена у всех тем одинаково: на телефоне — вертикальная картинка *-tall, неподвижно во весь экран.
BANNER_THEMES = {"projects", "kb", "staff", "settings"}

# Приложение (модуль, где лежит view страницы) → тема.
# Всё, чего здесь нет, — в теме по умолчанию.
APP_THEMES = {
    "apps.catalog": "mail",
    "apps.stock": "night",  # склад, сканер, страница коробки /b/<код>
    "apps.projects": "projects",
    "apps.kb": "kb",
    "apps.accounts": "staff",
}

# Отдельные адреса (имя url) → тема. Главнее APP_THEMES.
URL_THEMES = {
    "portal_settings": "settings",
    "home": "home",
}


def theme_for(request):
    """Тема для текущей страницы — по адресу или по приложению, к которому он относится."""
    match = getattr(request, "resolver_match", None)
    if match is None:
        return DEFAULT_THEME
    if match.url_name in URL_THEMES:
        return URL_THEMES[match.url_name]
    # Этапы по умолчанию правятся из «Настроек» — и выглядят как настройки.
    if match.url_name == "stage_editor" and match.kwargs.get("kind") == "default":
        return "settings"
    module = getattr(match.func, "__module__", "") or ""
    for app, theme in APP_THEMES.items():
        if module == app or module.startswith(app + "."):
            return theme
    return DEFAULT_THEME


def theme_context(theme):
    """Переменные шаблона для темы: theme и theme_banner (сцена полосой на телефоне)."""
    return {"theme": theme, "theme_banner": theme in BANNER_THEMES}
