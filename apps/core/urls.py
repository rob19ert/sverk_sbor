from django.urls import path

from . import views
from .context_processors import MENU_ITEMS

urlpatterns = [
    path("", views.home, name="home"),
    path("settings/", views.portal_settings, name="portal_settings"),
]

# Разделы, у которых уже есть настоящие страницы (адреса — в своих приложениях).
READY = {"home", "catalog"}

# Заглушки для остальных разделов меню: /tasks/, /projects/ и т.д.
# По мере готовности разделов заменим на настоящие страницы.
urlpatterns += [
    path(f"{name}/", views.stub, {"title": title}, name=name)
    for name, title in MENU_ITEMS
    if name not in READY
]
