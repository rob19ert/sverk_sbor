"""Страницы уведомлений. Каждый видит и отмечает только свои (чужое — 404)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from . import services
from .models import Notification

PAGE_SIZE = 30


def notification_list(request):
    qs = Notification.objects.filter(recipient=request.user).select_related("created_by")
    page = Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))
    return render(request, "notifications/list.html", {"page": page, "notifications": page.object_list})


def notification_open(request, pk):
    """Открыть уведомление: отметить прочитанным и перейти туда, о чём оно."""
    notification = get_object_or_404(Notification, pk=pk, recipient=request.user)
    services.mark_read(notification)
    # Ссылки создаёт сам портал, но на всякий случай пускаем только внутрь портала.
    if url_has_allowed_host_and_scheme(notification.url, allowed_hosts={request.get_host()}):
        return redirect(notification.url)
    return redirect("notifications")


@require_POST
def read_all(request):
    count = services.mark_all_read(request.user)
    if count:
        messages.success(request, "Все уведомления отмечены прочитанными.")
    return redirect("notifications")


@login_not_required
def bell(request):
    """HTMX: колокольчик обновляется раз в минуту.

    Если вход уже истёк, отвечаем «нет содержимого» (204) — HTMX ничего не меняет,
    вместо того чтобы вставить страницу входа в шапку.
    """
    if not request.user.is_authenticated:
        return HttpResponse(status=204)
    return render(request, "notifications/_bell.html", {"unread_notifications": services.unread_count(request.user)})
