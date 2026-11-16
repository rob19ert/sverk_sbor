import uuid

from django import forms

from .images import process_photo
from .models import Category, Item, category_paths


class PathChoiceField(forms.ModelChoiceField):
    """Выбор категории, где в списке показан полный путь «Резисторы › SMD»."""

    paths = {}

    def label_from_instance(self, obj):
        return self.paths.get(obj.pk, obj.name)


def _setup_category_field(field, section, exclude_ids=(), empty_label="— прямо в разделе —"):
    paths = category_paths(section)
    allowed = Category.objects.filter(section=section, is_archived=False).exclude(pk__in=exclude_ids)
    # Сортируем по пути, чтобы подкатегории шли сразу за родителем.
    ordered = sorted(allowed, key=lambda c: paths.get(c.pk, c.name).lower())
    field.queryset = allowed
    field.paths = paths
    field.empty_label = empty_label
    field.choices = [("", empty_label)] + [(c.pk, paths.get(c.pk, c.name)) for c in ordered]


class CategoryForm(forms.ModelForm):
    parent = PathChoiceField(queryset=Category.objects.none(), required=False, label="Родительская категория")

    class Meta:
        model = Category
        fields = ["name", "parent"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Нельзя выбрать саму категорию и её подкатегории — это был бы цикл.
        exclude = set()
        if self.instance.pk:
            exclude = {self.instance.pk} | self.instance.descendant_ids()
        _setup_category_field(self.fields["parent"], self.instance.section, exclude, "— верхний уровень —")

    def clean_name(self):
        return self.cleaned_data["name"].strip()


class ItemForm(forms.ModelForm):
    category = PathChoiceField(queryset=Category.objects.none(), required=False, label="Категория")
    # Замена выбирается поиском; само поле скрыто, его заполняет скрипт.
    replacement = forms.ModelChoiceField(
        queryset=Item.objects.none(), required=False, widget=forms.HiddenInput, label="Замена"
    )

    class Meta:
        model = Item
        fields = ["name", "category", "photo", "note", "is_discontinued", "replacement", "min_stock"]
        widgets = {
            # image/* — на телефоне можно сразу сделать снимок камерой.
            "photo": forms.ClearableFileInput(attrs={"accept": "image/*"}),
            "note": forms.Textarea(attrs={"rows": 3}),
        }
        help_texts = {"photo": "JPG, PNG или WEBP, до 5 МБ."}

    def __init__(self, *args, with_category=True, **kwargs):
        super().__init__(*args, **kwargs)
        self._processed_photo = None
        section = self.instance.section
        if with_category:
            _setup_category_field(self.fields["category"], section)
        else:
            # При изменении позиции категорию меняют кнопкой «Переместить».
            del self.fields["category"]
        replacements = Item.objects.filter(section=section, is_archived=False)
        if self.instance.pk:
            replacements = replacements.exclude(pk=self.instance.pk)
        self.fields["replacement"].queryset = replacements

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def replacement_label(self):
        """Наименование выбранной замены — для показа рядом с поиском."""
        value = self["replacement"].value()
        if not value:
            return ""
        item = Item.objects.filter(pk=value).first() if str(value).isdigit() else None
        return item.name if item else ""

    def clean_photo(self):
        photo = self.cleaned_data.get("photo")
        # Новый файл пришёл только если он есть в запросе (а не старое фото).
        if photo and "photo" in self.files:
            self._processed_photo = process_photo(photo)
        return photo

    def clean(self):
        cleaned = super().clean()
        # Сняли пометку «Снят с производства» — замена больше не нужна.
        if not cleaned.get("is_discontinued"):
            cleaned["replacement"] = None
        return cleaned

    def save(self, commit=True):
        item = super().save(commit=False)
        if self._processed_photo:
            full, thumb = self._processed_photo
            name = f"{uuid.uuid4().hex}.jpg"
            item.photo.save(name, full, save=False)
            item.photo_thumb.save(name, thumb, save=False)
        elif not item.photo:
            # Фото убрали галочкой «Очистить» — миниатюру тоже убираем.
            # Файлы на диске остаются: на них ссылается история изменений.
            item.photo_thumb = None
        if commit:
            item.save()
        return item


class ItemMoveForm(forms.ModelForm):
    category = PathChoiceField(queryset=Category.objects.none(), required=False, label="Новая категория")

    class Meta:
        model = Item
        fields = ["category"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _setup_category_field(self.fields["category"], self.instance.section)
