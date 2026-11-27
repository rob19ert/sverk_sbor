from django.contrib import admin
from simple_history.admin import SimpleHistoryAdmin

from .models import Task

# Админка — только для суперпользователя. Удаления нет: задачи закрываются статусом.


@admin.register(Task)
class TaskAdmin(SimpleHistoryAdmin):
    list_display = ("title", "project", "status", "deadline")
    list_filter = ("status",)
    search_fields = ("title",)
    filter_horizontal = ("assignees",)

    def has_delete_permission(self, request, obj=None):
        return False
