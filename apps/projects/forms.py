from django import forms
from django.db.models import Q

from apps.accounts.models import User
from apps.catalog.models import Item, Section
from apps.core.permissions import ADMIN, MANAGER

from .models import Project, ProductTemplate


def manager_choices():
    """Кого можно назначить ответственным: активные руководители и администраторы."""
    return (
        User.objects.assignable()
        .filter(Q(is_superuser=True) | Q(groups__name__in=[ADMIN, MANAGER]))
        .distinct()
    )


class TemplateCreateForm(forms.ModelForm):
    class Meta:
        model = ProductTemplate
        fields = ["item", "description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}
        help_texts = {
            "item": "Позиция из раздела «Готовые изделия», у которой ещё нет шаблона. "
            "Название и фото берутся из каталога."
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["item"].queryset = Item.objects.filter(
            section=Section.PRODUCTS, is_archived=False, product_template__isnull=True
        ).order_by("name")
        self.fields["item"].empty_label = "— выберите изделие —"


class TemplateForm(forms.ModelForm):
    class Meta:
        model = ProductTemplate
        fields = ["description"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}


class ProjectForm(forms.ModelForm):
    class Meta:
        model = Project
        fields = ["template", "name", "kind", "quantity", "deadline", "manager"]
        widgets = {"deadline": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")}
        help_texts = {
            "template": "Этапы скопируются из шаблона. Без шаблона — из этапов по умолчанию. "
            "Дальше проект от шаблона не зависит.",
        }

    def __init__(self, *args, creating=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["manager"].queryset = manager_choices()
        if creating:
            available = [
                t.pk
                for t in ProductTemplate.objects.select_related("item")
                if t.unavailable_reason() is None
            ]
            self.fields["template"].queryset = ProductTemplate.objects.filter(pk__in=available).select_related("item")
            self.fields["template"].empty_label = "— без шаблона (этапы по умолчанию) —"
        else:
            # Шаблон после создания не меняется: он только для информации.
            del self.fields["template"]

    def clean_name(self):
        return self.cleaned_data["name"].strip()
