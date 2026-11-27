import uuid

from django import forms

from apps.accounts.models import User
from apps.catalog.models import Item

from .models import StockOperation, StorageLocation
from .services import MAX_QUANTITY, STOCK_SECTIONS


def location_choices(exclude=None):
    """Активные места хранения с полными именами, по алфавиту полного имени."""
    locations = StorageLocation.objects.filter(is_archived=False).select_related("parent__parent")
    choices = sorted(((loc.pk, loc.full_name) for loc in locations if loc.pk != exclude), key=lambda c: c[1].lower())
    return [("", "— выберите место —")] + choices


class LocationField(forms.TypedChoiceField):
    def __init__(self, **kwargs):
        super().__init__(coerce=int, label="Место хранения", **kwargs)

    def clean(self, value):
        pk = super().clean(value)
        location = StorageLocation.objects.filter(pk=pk, is_archived=False).first()
        if location is None:
            raise forms.ValidationError("Выберите место хранения из списка.")
        return location


def quantity_field(label="Количество", min_value=1):
    return forms.IntegerField(
        label=label, min_value=min_value, max_value=MAX_QUANTITY,
        widget=forms.NumberInput(attrs={"inputmode": "numeric"}),
    )


def reason_field():
    return forms.CharField(label="Причина", max_length=500, widget=forms.Textarea(attrs={"rows": 2}))


class ReceiveForm(forms.Form):
    """Приход в новую коробку. Позиция выбирается поиском и пишется в скрытое поле."""

    item = forms.ModelChoiceField(
        label="Позиция", queryset=Item.objects.none(), widget=forms.HiddenInput,
        error_messages={"required": "Выберите позицию каталога.", "invalid_choice": "Эту позицию нельзя положить на склад."},
    )
    location = LocationField()
    quantity = quantity_field()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["item"].queryset = Item.objects.filter(is_archived=False, section__in=STOCK_SECTIONS)
        self.fields["location"].choices = location_choices()

    def item_label(self):
        value = self["item"].value()
        if str(value or "").isdigit():
            item = self.fields["item"].queryset.filter(pk=value).first()
            return item.name if item else ""
        return ""


class RefillForm(forms.Form):
    quantity = quantity_field()


class MoveForm(forms.Form):
    location = LocationField()

    def __init__(self, *args, box=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["location"].label = "Новое место"
        self.fields["location"].choices = location_choices(exclude=box.location_id if box else None)


class AdjustForm(forms.Form):
    actual = quantity_field("Фактическое количество", min_value=0)
    reason = reason_field()


class WriteOffForm(forms.Form):
    quantity = quantity_field("Сколько списать")
    reason = reason_field()


class JournalFilterForm(forms.Form):
    kind = forms.ChoiceField(label="Тип", required=False, choices=[("", "Все типы")] + StockOperation.Kind.choices)
    item = forms.CharField(label="Позиция", required=False, max_length=100)
    user = forms.ChoiceField(label="Кто", required=False)
    date_from = forms.DateField(label="С", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    date_to = forms.DateField(label="По", required=False, widget=forms.DateInput(attrs={"type": "date"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        users = User.objects.filter(pk__in=StockOperation.objects.values("created_by")).distinct()
        self.fields["user"].choices = [("", "Все")] + [(str(u.pk), u.display_name) for u in users]


# --- Шаг 8: формы для телефона ---------------------------------------------------


class OnceForm(forms.Form):
    """Форма с одноразовым номером: повторная отправка не создаёт вторую операцию."""

    token = forms.UUIDField(widget=forms.HiddenInput, error_messages={"required": "Обновите страницу и попробуйте снова."})

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.is_bound:
            self.initial.setdefault("token", uuid.uuid4())


def stepper_field(label, min_value=1, max_value=MAX_QUANTITY):
    """Количество с крупными кнопками −/+ (их рисует шаблон stock/_stepper.html)."""
    return forms.IntegerField(
        label=label, min_value=min_value, max_value=max_value,
        widget=forms.NumberInput(attrs={"inputmode": "numeric", "class": "form-control form-control-lg text-center"}),
    )


class TaskChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, task):
        where = f" · {task.project.name}" if task.project_id else ""
        return f"{task.title}{where} (до {task.deadline:%d.%m.%Y})"


class IssueForm(OnceForm):
    task = TaskChoiceField(
        label="Задача", queryset=None, empty_label="— выберите задачу —",
        widget=forms.Select(attrs={"class": "form-select form-select-lg"}),
        error_messages={"invalid_choice": "Выберите задачу из списка."},
    )
    quantity = stepper_field("Сколько взять")

    def __init__(self, *args, tasks, box, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["task"].queryset = tasks
        # Подсказка браузеру; настоящая проверка «не больше, чем в коробке» — в services.py.
        self.fields["quantity"].widget.attrs["max"] = box.quantity
        if not self.is_bound:
            self.initial.setdefault("quantity", 1)
            if len(tasks) == 1:
                self.initial.setdefault("task", tasks[0].pk)


class ReturnForm(OnceForm):
    quantity = stepper_field("Сколько вернуть")

    def __init__(self, *args, left, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["quantity"].widget.attrs["max"] = left
        if not self.is_bound:
            self.initial.setdefault("quantity", left)


class DiscrepancyForm(OnceForm):
    actual = stepper_field("Сколько лежит на самом деле", min_value=0)
    comment = forms.CharField(
        label="Комментарий", required=False, max_length=500,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Например: коробка вскрыта, часть рассыпана"}),
    )
