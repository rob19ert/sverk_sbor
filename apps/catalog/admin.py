from django.contrib import admin
from simple_history.admin import SimpleHistoryAdmin

from .models import Category, Item

# Админка — только для суперпользователя (см. apps/accounts/admin.py).
# Удаления нет: записи уходят в архив через страницы портала.


class NoDeleteMixin:
    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Category)
class CategoryAdmin(NoDeleteMixin, SimpleHistoryAdmin):
    list_display = ("name", "section", "parent", "is_archived")
    list_filter = ("section", "is_archived")
    search_fields = ("name",)


@admin.register(Item)
class ItemAdmin(NoDeleteMixin, SimpleHistoryAdmin):
    list_display = ("name", "section", "category", "is_discontinued", "is_archived")
    list_filter = ("section", "is_discontinued", "is_archived")
    search_fields = ("name",)
    raw_id_fields = ("category", "replacement")
