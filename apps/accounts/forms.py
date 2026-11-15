from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import Group

from apps.core.permissions import ADMIN, ROLE_NAMES

from .models import INVITATION_DAYS, Invitation, User
from .services import is_last_admin


def roles_field():
    return forms.ModelMultipleChoiceField(
        label="Роли",
        queryset=Group.objects.filter(name__in=ROLE_NAMES).order_by("id"),
        widget=forms.CheckboxSelectMultiple,
        error_messages={"required": "Выберите хотя бы одну роль."},
    )


class InvitationForm(forms.ModelForm):
    roles = roles_field()
    days = forms.IntegerField(
        label="Срок действия ссылки, дней",
        min_value=1,
        max_value=30,
        initial=INVITATION_DAYS,
    )

    class Meta:
        model = Invitation
        fields = ["last_name", "first_name", "middle_name", "roles"]


class RolesForm(forms.Form):
    roles = roles_field()

    def __init__(self, *args, target, **kwargs):
        self.target = target
        kwargs.setdefault("initial", {"roles": list(target.groups.filter(name__in=ROLE_NAMES))})
        super().__init__(*args, **kwargs)

    def clean_roles(self):
        roles = self.cleaned_data["roles"]
        removes_admin = (
            self.target.groups.filter(name=ADMIN).exists()
            and not roles.filter(name=ADMIN).exists()
        )
        # Суперпользователь остаётся администратором и без группы.
        if removes_admin and not self.target.is_superuser and is_last_admin(self.target):
            raise forms.ValidationError(
                "Это последний администратор портала. Сначала назначьте администратором "
                "кого-то другого."
            )
        return roles


class InviteAcceptForm(UserCreationForm):
    """Сотрудник по приглашению выбирает логин и пароль."""

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username",)
