from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User

# Стандартная админка Django (/admin/) — только для суперпользователя.
# Она не заменяет страницы портала: сотрудниками управляют на /staff/.
admin.site.has_permission = lambda request: request.user.is_active and request.user.is_superuser


@admin.register(User)
class PortalUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (("Дополнительно", {"fields": ("middle_name",)}),)
