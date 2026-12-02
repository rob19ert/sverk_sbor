"""Главная страница и общий поиск.

Своих данных у раздела нет — он собирает их из задач, проектов, склада и уведомлений.
Права: каждый видит только то, что ему разрешено в самом разделе (проверка здесь, на сервере).
"""
from django.db.models import F, Q
from django.db.models.functions import Coalesce
from django.shortcuts import render
from django.urls import reverse
from django.utils.http import urlencode

from apps.catalog.models import Item, Section
from apps.core.models import PortalSettings
from apps.core.permissions import is_admin, is_manager
from apps.kb.models import Entry
from apps.notifications.models import Notification
from apps.projects.models import Project
from apps.stock.models import Box, Discrepancy
from apps.stock.queries import stock_subquery
from apps.stock.services import pending_for
from apps.stock.views import box_search
from apps.tasks.models import Task
from apps.tasks.views import with_overdue_first

T = Task.Status
HOME_LIMIT = 10
SEARCH_LIMIT = 10
QUERY_MAX = 100
QUERY_MIN = 2


# --- Главная -------------------------------------------------------------------------


def responsible_tasks(user):
    """Задачи, за которые человек отвечает как руководитель (администратор — за все)."""
    qs = Task.objects.all()
    if is_admin(user):
        return qs
    return qs.filter(Q(project__manager=user) | Q(project__isnull=True, manager=user))


def is_stock_keeper(user):
    """Ответственный за склад; если он не назначен — администраторы (как и для уведомлений)."""
    keeper_id = PortalSettings.load().warehouse_manager_id
    if keeper_id:
        return user.pk == keeper_id
    return is_admin(user)


def low_stock_items():
    """Позиции, которых не больше минимального остатка (минимум задан)."""
    return (
        Item.objects.filter(is_archived=False, min_stock__gt=0)
        .annotate(total=Coalesce(stock_subquery("pk"), 0))
        .filter(total__lte=F("min_stock"))
        .order_by("name")
    )


def home(request):
    user = request.user
    my_tasks = Task.objects.open().filter(assignees=user).select_related("project", "stage")
    context = {
        "my_tasks": list(with_overdue_first(my_tasks)[:HOME_LIMIT]),
        "my_tasks_count": my_tasks.count(),
        "notifications": list(Notification.objects.filter(recipient=user).select_related("created_by")[:5]),
        "is_manager": is_manager(user),
        "is_admin": is_admin(user),
        "is_stock_keeper": is_stock_keeper(user),
    }
    if context["is_manager"]:
        review = responsible_tasks(user).filter(status=T.REVIEW).select_related("project")
        context["review_tasks"] = list(review.order_by("deadline", "id")[:HOME_LIMIT])
        context["review_count"] = review.count()
        context["pending_count"] = pending_for(user).count()
        context["my_projects"] = list(
            Project.objects.filter(manager=user).exclude(status__in=Project.CLOSED_STATUSES).order_by("deadline", "id")
        )
    if context["is_stock_keeper"]:
        low = low_stock_items()
        context["low_items"] = list(low[:HOME_LIMIT])
        context["low_count"] = low.count()
    if context["is_admin"]:
        context["discrepancy_count"] = Discrepancy.objects.filter(status=Discrepancy.Status.OPEN).count()
    return render(request, "home/home.html", context)


# --- Поиск ---------------------------------------------------------------------------


def all_words(qs, query, fields):
    """Каждое слово запроса должно найтись хотя бы в одном из полей."""
    for term in query.split():
        cond = Q()
        for field in fields:
            cond |= Q(**{f"{field}__icontains": term})
        qs = qs.filter(cond)
    return qs


def _group(title, qs, more_url=""):
    total = qs.count()
    return {"title": title, "results": list(qs[:SEARCH_LIMIT]), "total": total, "more_url": more_url}


def search(request):
    query = " ".join(request.GET.get("q", "").split())[:QUERY_MAX]
    groups = []
    too_short = bool(query) and len(query) < QUERY_MIN
    if query and not too_short:
        q = urlencode({"q": query})
        groups = [
            _group(
                "Задачи",
                with_overdue_first(all_words(Task.objects.select_related("project"), query, ["title"])),
            ),
            _group(
                "Проекты",
                all_words(Project.objects.all(), query, ["name"]).order_by("-updated_at", "-id"),
            ),
            _group(
                "Каталог",
                all_words(Item.objects.filter(is_archived=False), query, ["name"]).order_by("section", "name"),
            ),
            _group(
                "Склад",
                box_search(Box.objects.with_location().filter(is_archived=False), query).order_by("item__name", "code"),
                f"{reverse('warehouse')}?{q}",
            ),
            _group(
                "База знаний",
                all_words(Entry.objects.filter(is_archived=False), query, ["title", "description"]).order_by("-updated_at"),
                f"{reverse('knowledge')}?{q}",
            ),
        ]
        # «Показать все» в каталоге — в разделе, где нашлась первая позиция.
        catalog = groups[2]
        if catalog["results"]:
            section = catalog["results"][0].section
            catalog["more_url"] = f"{reverse('catalog_section', args=[section])}?{q}"
    return render(
        request,
        "home/search.html",
        {
            "query": query,
            "too_short": too_short,
            "groups": groups,
            "found": sum(g["total"] for g in groups),
            "sections": dict(Section.choices),
            "limit": SEARCH_LIMIT,
        },
    )
