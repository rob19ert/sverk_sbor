from django.contrib import admin
from simple_history.admin import SimpleHistoryAdmin

from .models import Entry, Tag

# Админка — только для суперпользователя. Удаления нет: записи уходят в архив через портал.


class NoDeleteMixin:
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Tag)
class TagAdmin(NoDeleteMixin, admin.ModelAdmin):
    list_display = ("name", "key", "created_by", "created_at")
    search_fields = ("name",)


@admin.register(Entry)
class EntryAdmin(NoDeleteMixin, SimpleHistoryAdmin):
    list_display = ("title", "kind", "is_archived", "updated_at", "created_by")
    list_filter = ("kind", "is_archived")
    search_fields = ("title", "description")
