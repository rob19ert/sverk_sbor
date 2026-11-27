from django.urls import path

from . import bom_views, views

editor = "projects/stages/<str:kind>/<int:owner>/"
# BOM: kind = template / project, owner = id шаблона или проекта. Всё — только руководителям.
bom = "projects/bom/<str:kind>/<int:owner>/"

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
    path("projects/<int:pk>/handover/<int:user>/", views.project_handover, name="project_handover"),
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
    path(bom, bom_views.bom_page, name="bom_page"),
    path(bom + "picker/", bom_views.bom_picker, name="bom_picker"),
    path(bom + "picker/<int:item>/", bom_views.bom_pick_item, name="bom_pick_item"),
    path(bom + "add/", bom_views.bom_add, name="bom_add"),
    path(bom + "line/<int:line>/edit/", bom_views.bom_line_edit, name="bom_line_edit"),
    path(bom + "line/<int:line>/move/", bom_views.bom_line_move, name="bom_line_move"),
    path(bom + "line/<int:line>/replace/", bom_views.bom_line_replace, name="bom_line_replace"),
    path(bom + "line/<int:line>/delete/", bom_views.bom_line_delete, name="bom_line_delete"),
    path(bom + "folder/add/", bom_views.bom_folder_add, name="bom_folder_add"),
    path(bom + "folder/<int:folder>/rename/", bom_views.bom_folder_rename, name="bom_folder_rename"),
    path(bom + "folder/<int:folder>/delete/", bom_views.bom_folder_delete, name="bom_folder_delete"),
]
