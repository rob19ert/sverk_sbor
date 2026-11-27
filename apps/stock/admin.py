from django.contrib import admin
from simple_history.admin import SimpleHistoryAdmin

from .models import Box, Discrepancy, StockOperation, StorageLocation

# Админка — только для суперпользователя и только для просмотра:
# остатки меняются исключительно операциями (apps/stock/services.py).


class ReadOnlyMixin:
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(StorageLocation)
class StorageLocationAdmin(ReadOnlyMixin, SimpleHistoryAdmin):
    list_display = ("name", "level", "parent", "is_archived")


@admin.register(Box)
class BoxAdmin(ReadOnlyMixin, admin.ModelAdmin):
    list_display = ("code", "item", "location", "quantity", "is_archived")
    search_fields = ("code", "item__name")


@admin.register(StockOperation)
class StockOperationAdmin(ReadOnlyMixin, admin.ModelAdmin):
    list_display = ("created_at", "kind", "box", "quantity_change", "quantity_after", "confirmation", "created_by")
    list_filter = ("kind",)


@admin.register(Discrepancy)
class DiscrepancyAdmin(ReadOnlyMixin, admin.ModelAdmin):
    list_display = ("created_at", "box", "recorded_quantity", "actual_quantity", "status", "created_by")
    list_filter = ("status",)
