from django.urls import path

from . import views
from .context_processors import MENU_ITEMS

urlpatterns = [
    path("", views.home, name="home"),
    path("settings/", views.portal_settings, name="portal_settings"),
]

# Заглушки для всех разделов меню, кроме главной: /tasks/, /projects/ и т.д.
# По мере готовности разделов заменим на настоящие страницы.
urlpatterns += [
    path(f"{name}/", views.stub, {"title": title}, name=name)
    for name, title in MENU_ITEMS
    if name != "home"
]
