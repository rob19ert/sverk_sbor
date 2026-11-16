from django.urls import path

from . import views

editor = "projects/stages/<str:kind>/<int:owner>/"

urlpatterns = [
    path("projects/", views.projects_list, name="projects"),
    path("projects/archive/", views.projects_archive, name="projects_archive"),
    path("projects/new/", views.project_create, name="project_create"),
    path("projects/<int:pk>/", views.project_detail, name="project_detail"),
    path("projects/<int:pk>/edit/", views.project_edit, name="project_edit"),
    path("projects/<int:pk>/history/", views.project_history_view, name="project_history"),
    path("projects/<int:pk>/status/", views.project_status, name="project_status"),
    path("projects/<int:pk>/cancel/", views.project_cancel, name="project_cancel"),
    path("projects/<int:pk>/verify/", views.project_verify, name="project_verify"),
    path("projects/<int:pk>/return/", views.project_return, name="project_return"),
    path("projects/stage/<int:pk>/", views.stage_detail, name="stage_detail"),
    path("projects/stage/<int:pk>/status/", views.stage_status, name="stage_status"),
    path("projects/templates/", views.templates_list, name="templates_list"),
    path("projects/templates/new/", views.template_create, name="template_create"),
    path("projects/templates/<int:pk>/", views.template_detail, name="template_detail"),
    path("projects/templates/<int:pk>/edit/", views.template_edit, name="template_edit"),
    # Редактор этапов: kind = default / template / project, owner = id шаблона или проекта (0 для default).
    path(editor, views.stage_editor, name="stage_editor"),
    path(editor + "add/", views.stage_add, name="stage_add"),
    path(editor + "<int:stage>/rename/", views.stage_rename, name="stage_rename"),
    path(editor + "<int:stage>/move/<str:direction>/", views.stage_move, name="stage_move"),
    path(editor + "<int:stage>/remove/", views.stage_remove, name="stage_remove"),
]
