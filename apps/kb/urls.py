from django.urls import path

from . import views

urlpatterns = [
    path("knowledge/", views.index, name="knowledge"),
    path("knowledge/new/", views.entry_create, name="kb_create"),
    path("knowledge/<int:pk>/", views.entry_detail, name="kb_entry"),
    path("knowledge/<int:pk>/edit/", views.entry_edit, name="kb_edit"),
    path("knowledge/<int:pk>/archive/", views.entry_archive, {"archived": True}, name="kb_archive"),
    path("knowledge/<int:pk>/restore/", views.entry_archive, {"archived": False}, name="kb_restore"),
    # Файлы — только через проверку входа и прав, прямой ссылки на диск нет.
    path("knowledge/<int:pk>/file/", views.entry_file, name="kb_file"),
    path("knowledge/<int:pk>/thumb/", views.entry_thumb, name="kb_thumb"),
    path("knowledge/<int:pk>/history/<int:history_id>/file/", views.history_file, name="kb_history_file"),
]
