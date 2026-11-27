from django import forms
from django.urls import reverse

from apps.accounts.models import User
from apps.projects.forms import manager_choices
from apps.projects.models import Project, ProjectStage

from .models import Task


class PersonChoiceField(forms.ModelMultipleChoiceField):
    def label_from_instance(self, obj):
        return obj.display_name


class TaskForm(forms.ModelForm):
    assignees = PersonChoiceField(
        label="Исполнители",
        queryset=User.objects.none(),
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Выберите хотя бы одного исполнителя."},
    )

    class Meta:
        model = Task
        fields = ["title", "description", "project", "stage", "manager", "assignees", "deadline"]
        widgets = {
            "deadline": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "description": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {"manager": "Только для задачи без проекта. У задачи с проектом — руководитель проекта."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instance = self.instance
        self.fields["assignees"].queryset = User.objects.assignable()
        self.fields["manager"].queryset = manager_choices()
        self.fields["manager"].label_from_instance = lambda u: u.display_name

        # Проект: только открытые (и текущий проект задачи, если она уже в нём).
        projects = Project.objects.exclude(status__in=Project.CLOSED_STATUSES)
        if instance.project_id:
            projects = projects | Project.objects.filter(pk=instance.project_id)
        self.fields["project"].queryset = projects.distinct()
        self.fields["project"].empty_label = "— без проекта —"
        # При смене проекта список этапов подгружается с сервера (HTMX).
        self.fields["project"].widget.attrs.update(
            {"hx-get": reverse("task_stage_options"), "hx-target": "#id_stage", "hx-trigger": "change"}
        )

        # Этап: только этапы выбранного проекта. Этап из другого проекта
        # форма отклонит как «недопустимый вариант».
        project_id = self.data.get(self.add_prefix("project")) if self.is_bound else self.initial.get("project", instance.project_id)
        self.fields["stage"].queryset = stages_for(project_id)
        self.fields["stage"].empty_label = "— без этапа —"

    def clean(self):
        data = super().clean()
        if data.get("project"):
            data["manager"] = None
        elif not data.get("manager"):
            self.add_error("manager", "Для задачи без проекта укажите ответственного руководителя.")
        return data


def stages_for(project_id):
    if not str(project_id or "").isdigit():
        return ProjectStage.objects.none()
    return ProjectStage.objects.filter(project_id=project_id, is_removed=False)


class TaskFilterForm(forms.Form):
    """Фильтры списка задач (все необязательные)."""

    scope = forms.ChoiceField(choices=[("mine", "Мои"), ("all", "Все")], required=False)
    status = forms.ChoiceField(label="Статус", required=False, choices=[("", "Открытые")] + Task.Status.choices)
    project = forms.ChoiceField(label="Проект", required=False)
    assignee = forms.ChoiceField(label="Исполнитель", required=False)
    overdue = forms.BooleanField(label="Только просроченные", required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        projects = Project.objects.filter(tasks__isnull=False).distinct().order_by("name")
        self.fields["project"].choices = (
            [("", "Все проекты"), ("none", "Без проекта")] + [(str(p.pk), p.name) for p in projects]
        )
        users = User.objects.filter(tasks__isnull=False).distinct()
        self.fields["assignee"].choices = [("", "Все исполнители")] + [(str(u.pk), u.display_name) for u in users]
