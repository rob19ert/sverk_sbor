from django.contrib import admin
from simple_history.admin import SimpleHistoryAdmin

from .models import DefaultStage, Project, ProductTemplate, ProjectStage

# Админка — только для суперпользователя. Удаления нет: проекты закрываются статусом.


class NoDeleteMixin:
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(DefaultStage)
class DefaultStageAdmin(admin.ModelAdmin):
    list_display = ("order", "name")


@admin.register(ProductTemplate)
class ProductTemplateAdmin(NoDeleteMixin, SimpleHistoryAdmin):
    list_display = ("item",)


@admin.register(Project)
class ProjectAdmin(NoDeleteMixin, SimpleHistoryAdmin):
    list_display = ("name", "status", "deadline", "manager", "is_verified")
    list_filter = ("status", "kind")


@admin.register(ProjectStage)
class ProjectStageAdmin(NoDeleteMixin, SimpleHistoryAdmin):
    list_display = ("name", "project", "order", "status", "is_removed")
    list_filter = ("status", "is_removed")
