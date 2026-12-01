from django import forms
from django.contrib.auth import get_user_model

from .models import PortalSettings


class PortalSettingsForm(forms.ModelForm):
    class Meta:
        model = PortalSettings
        fields = ["warehouse_manager"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Заблокированных в списке выбора нет.
        self.fields["warehouse_manager"].queryset = get_user_model().objects.assignable()
        self.fields["warehouse_manager"].empty_label = "Не выбран"
