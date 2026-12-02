from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path, re_path
from apps.core.views import media

urlpatterns = [
    path("admin/", admin.site.urls),
    path("login/", auth_views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("", include("apps.accounts.urls")),
    path("", include("apps.catalog.urls")),
    path("", include("apps.projects.urls")),
    path("", include("apps.tasks.urls")),
    path("", include("apps.stock.urls")),
    path("", include("apps.kb.urls")),
    path("", include("apps.notifications.urls")),
    path("", include("apps.home.urls")),
    path("", include("apps.core.urls")),
    # Загруженные файлы (фото каталога): без входа не открыть.
    re_path(r"^media/(?P<path>.*)$", media, name="media"),
]
