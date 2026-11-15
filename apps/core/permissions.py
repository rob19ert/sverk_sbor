"""Роли портала и проверки прав.

Роль — это группа Django. У человека может быть несколько ролей,
права складываются. Все проверки выполняются на сервере: если прав нет,
страница отвечает ошибкой 403 («доступ запрещён»).

Использование во view:
    @admin_required            — для функций
    class X(AdminRequiredMixin, View)  — для классов
"""
from functools import wraps

from django.core.exceptions import PermissionDenied

# Названия групп. Сами группы создаёт миграция accounts.0003_create_roles.
ADMIN = "Администратор"
MANAGER = "Руководитель"
ASSEMBLER = "Сборщик"
ROLE_NAMES = [ADMIN, MANAGER, ASSEMBLER]


def role_names(user):
    """Названия ролей пользователя. У гостя и заблокированного ролей нет."""
    if not user.is_authenticated or not user.is_active:
        return set()
    # Запоминаем на время одного запроса, чтобы не ходить в базу много раз.
    cached = getattr(user, "_role_names_cache", None)
    if cached is None:
        cached = set(user.groups.values_list("name", flat=True))
        user._role_names_cache = cached
    return cached


def is_admin(user):
    """Администратор. Суперпользователь тоже считается администратором."""
    if not user.is_authenticated or not user.is_active:
        return False
    return user.is_superuser or ADMIN in role_names(user)


def is_manager(user):
    """Руководитель. Администратор проходит любую проверку руководителя."""
    return is_admin(user) or MANAGER in role_names(user)


def is_assembler(user):
    """Сборщик."""
    return ASSEMBLER in role_names(user)


def role_required(check):
    """Декоратор для функции-view: пускает, только если check(user) истинно."""

    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            if not check(request.user):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapper

    return decorator


admin_required = role_required(is_admin)
manager_required = role_required(is_manager)


class RoleRequiredMixin:
    """Миксин для view-классов. В наследнике задайте role_check."""

    role_check = staticmethod(lambda user: False)

    def dispatch(self, request, *args, **kwargs):
        if not self.role_check(request.user):
            raise PermissionDenied
        return super().dispatch(request, *args, **kwargs)


class AdminRequiredMixin(RoleRequiredMixin):
    role_check = staticmethod(is_admin)


class ManagerRequiredMixin(RoleRequiredMixin):
    role_check = staticmethod(is_manager)
