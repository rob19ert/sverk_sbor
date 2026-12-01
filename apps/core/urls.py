from django.urls import path

from . import views
from .context_processors import MENU_ITEMS

urlpatterns = [
    path("", views.home, name="home"),
    path("settings/", views.portal_settings, name="portal_settings"),
    path("styleguide/", views.styleguide, name="styleguide"),
    path("comments/add/<str:target>/<int:pk>/", views.comment_add, name="comment_add"),
    path("comments/<int:pk>/edit/", views.comment_edit, name="comment_edit"),
    path("comments/<int:pk>/hide/", views.comment_hide, name="comment_hide"),
    path("comments/<int:pk>/unhide/", views.comment_unhide, name="comment_unhide"),
]

# Разделы, у которых уже есть настоящие страницы (адреса — в своих приложениях).
READY = {"home", "tasks", "catalog", "projects", "warehouse", "knowledge"}

# Заглушки для остальных разделов меню: /tasks/, /projects/ и т.д.
# По мере готовности разделов заменим на настоящие страницы.
urlpatterns += [
    path(f"{name}/", views.stub, {"title": title}, name=name)
    for name, title in MENU_ITEMS
    if name not in READY
]
