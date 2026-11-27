from django.urls import path

from . import views

urlpatterns = [
    path("tasks/", views.task_list, name="tasks"),
    path("tasks/new/", views.task_create, name="task_create"),
    path("tasks/stage-options/", views.stage_options, name="task_stage_options"),
    path("tasks/<int:pk>/", views.task_detail, name="task_detail"),
    path("tasks/<int:pk>/edit/", views.task_edit, name="task_edit"),
    path("tasks/<int:pk>/status/", views.task_status, name="task_status"),
    path("tasks/<int:pk>/return/", views.task_return, name="task_return"),
    path("tasks/<int:pk>/handover/<int:user>/remove/", views.handover_remove, name="task_handover_remove"),
    path("tasks/<int:pk>/handover/<int:user>/assignee/", views.handover_assignee, name="task_handover_assignee"),
    path("tasks/<int:pk>/handover/<int:user>/manager/", views.handover_manager, name="task_handover_manager"),
]
