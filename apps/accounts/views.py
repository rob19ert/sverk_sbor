from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.forms import SetPasswordForm
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from apps.core.offboarding import get_tails
from apps.core.permissions import ROLE_NAMES, admin_required, is_admin

from .forms import InvitationForm, InviteAcceptForm, RolesForm
from .models import Invitation, PasswordResetLink, User
from .services import block_user, end_user_sessions, is_last_admin, unblock_user

# Ключ в сессии, через который только что созданная ссылка передаётся
# на страницу показа. Ссылка показывается один раз.
LINK_SESSION_KEY = "one_time_link"


def _show_link(request, title, url, note):
    request.session[LINK_SESSION_KEY] = {"title": title, "url": url, "note": note}
    return redirect("staff_link")


# --- Страницы администратора -------------------------------------------------


@admin_required
def staff_list(request):
    users = User.objects.prefetch_related("groups")
    invitations = Invitation.objects.select_related("created_by", "user").prefetch_related("roles")[:50]
    return render(
        request,
        "accounts/staff_list.html",
        {"users": users, "invitations": invitations, "role_names": ROLE_NAMES},
    )


@admin_required
def staff_invite(request):
    form = InvitationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        invitation = form.save(commit=False)
        token = invitation.save_new(
            created_by=request.user,
            roles=form.cleaned_data["roles"],
            days=form.cleaned_data["days"],
        )
        url = request.build_absolute_uri(reverse("invite_accept", args=[token]))
        return _show_link(
            request,
            f"Приглашение для: {invitation.full_name}",
            url,
            f"Ссылка действует {form.cleaned_data['days']} дн. и срабатывает один раз.",
        )
    return render(request, "accounts/invite_form.html", {"form": form})


@admin_required
def staff_link(request):
    data = request.session.pop(LINK_SESSION_KEY, None)
    if data is None:
        messages.info(request, "Ссылка показывается только один раз. Если её не сохранили — создайте новую.")
        return redirect("staff_list")
    return render(request, "accounts/link.html", data)


@admin_required
@require_POST
def invitation_cancel(request, pk):
    invitation = get_object_or_404(Invitation, pk=pk)
    if invitation.is_used:
        messages.error(request, "Приглашение уже использовано, отменить нельзя.")
    else:
        invitation.is_cancelled = True
        invitation.save(update_fields=["is_cancelled", "updated_at"])
        messages.success(request, f"Приглашение для «{invitation.full_name}» отменено.")
    return redirect(reverse("staff_list") + "#invitations")


@admin_required
def user_roles(request, pk):
    target = get_object_or_404(User, pk=pk)
    form = RolesForm(request.POST or None, target=target)
    if request.method == "POST" and form.is_valid():
        # Группы, не относящиеся к ролям портала, не трогаем.
        other_groups = list(target.groups.exclude(name__in=ROLE_NAMES))
        target.groups.set(other_groups + list(form.cleaned_data["roles"]))
        target.save(update_fields=["updated_at"])
        messages.success(request, f"Роли сотрудника «{target.display_name}» сохранены.")
        if target.pk == request.user.pk:
            # Свои роли поменялись — сбрасываем запомненные и проверяем заново.
            request.user._role_names_cache = None
            if not is_admin(request.user):
                return redirect("home")
        return redirect("staff_list")
    return render(request, "accounts/roles_form.html", {"form": form, "target": target})


@admin_required
def user_reset_link(request, pk):
    target = get_object_or_404(User, pk=pk)
    if not target.is_active:
        messages.error(request, "Сотрудник заблокирован. Сначала разблокируйте его.")
        return redirect("staff_list")
    if request.method == "POST":
        token = PasswordResetLink.create_for(target, created_by=request.user)
        url = request.build_absolute_uri(reverse("reset_password", args=[token]))
        return _show_link(
            request,
            f"Сброс пароля: {target.display_name}",
            url,
            "Ссылка действует 24 часа и срабатывает один раз. "
            "Прежние ссылки на сброс пароля этого сотрудника больше не работают.",
        )
    return render(request, "accounts/reset_link_confirm.html", {"target": target})


@admin_required
def user_block(request, pk):
    target = get_object_or_404(User, pk=pk)
    if not target.is_active:
        messages.info(request, f"«{target.display_name}» уже заблокирован.")
        return redirect("staff_list")

    errors = []
    if target == request.user:
        errors.append("Нельзя заблокировать самого себя.")
    elif is_admin(target) and is_last_admin(target):
        errors.append("Это последний администратор портала, его нельзя заблокировать.")
    tails = get_tails(target)

    if request.method == "POST" and not errors and not tails:
        block_user(target)
        messages.success(request, f"Сотрудник «{target.get_full_name() or target.username}» заблокирован.")
        return redirect("staff_list")
    return render(
        request,
        "accounts/block_confirm.html",
        {"target": target, "tails": tails, "errors": errors},
    )


@admin_required
@require_POST
def user_unblock(request, pk):
    target = get_object_or_404(User, pk=pk)
    unblock_user(target)
    messages.success(request, f"Сотрудник «{target.display_name}» разблокирован.")
    return redirect("staff_list")


# --- Страницы по одноразовым ссылкам (без входа) ----------------------------


def _invalid_link(request):
    return render(request, "accounts/link_invalid.html", status=404)


@login_not_required
def invite_accept(request, token):
    invitation = Invitation.find_valid(token)
    if invitation is None:
        return _invalid_link(request)

    new_user = User(
        last_name=invitation.last_name,
        first_name=invitation.first_name,
        middle_name=invitation.middle_name,
        created_by=invitation.created_by,
    )
    form = InviteAcceptForm(request.POST or None, instance=new_user)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            # Блокируем строку, чтобы два одновременных запроса не создали
            # двух пользователей по одной ссылке.
            invitation = Invitation.objects.select_for_update().get(pk=invitation.pk)
            if not invitation.is_valid:
                return _invalid_link(request)
            user = form.save()
            user.groups.set(invitation.roles.all())
            invitation.is_used = True
            invitation.user = user
            invitation.save(update_fields=["is_used", "user", "updated_at"])
        login(request, user)
        messages.success(request, "Добро пожаловать! Учётная запись создана.")
        return redirect("home")
    return render(request, "accounts/invite_accept.html", {"form": form, "invitation": invitation})


@login_not_required
def reset_password(request, token):
    link = PasswordResetLink.find_valid(token)
    if link is None or not link.user.is_active:
        return _invalid_link(request)

    form = SetPasswordForm(link.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            link = PasswordResetLink.objects.select_for_update().get(pk=link.pk)
            if not link.is_valid:
                return _invalid_link(request)
            form.save()
            link.is_used = True
            link.save(update_fields=["is_used", "updated_at"])
        # Все прежние входы этого сотрудника (телефон, другой компьютер) завершаются.
        end_user_sessions(link.user)
        messages.success(request, "Пароль изменён. Войдите с новым паролем.")
        return redirect("login")
    return render(request, "accounts/reset_password.html", {"form": form, "target": link.user})
