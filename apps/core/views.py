from django.contrib import messages
from django.shortcuts import redirect, render

from .context_processors import MENU_ITEMS
from .forms import PortalSettingsForm
from .models import PortalSettings
from .permissions import admin_required


def home(request):
    sections = [item for item in MENU_ITEMS if item[0] != "home"]
    return render(request, "core/home.html", {"sections": sections})


def stub(request, title):
    """Заглушка для разделов, которые ещё не сделаны."""
    return render(request, "core/stub.html", {"title": title})


@admin_required
def portal_settings(request):
    settings_obj = PortalSettings.load()
    form = PortalSettingsForm(request.POST or None, instance=settings_obj)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if obj.created_by is None:
            obj.created_by = request.user
        obj.save()
        messages.success(request, "Настройки сохранены.")
        return redirect("portal_settings")
    return render(request, "core/settings.html", {"form": form})
