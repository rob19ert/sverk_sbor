from django import forms
from django.core.exceptions import ValidationError

from .models import Entry
from .services import KbError, split_tags
from .validation import check_pdf, clean_link, original_name, process_image

K = Entry.Kind


class EntryForm(forms.Form):
    """Одна форма на три типа. Поле, которое не нужно выбранному типу, браузер прячет и не отправляет,
    а сервер проверяет, что заполнено ровно нужное."""

    kind = forms.ChoiceField(label="Тип", choices=K.choices, widget=forms.RadioSelect, initial=K.LINK)
    title = forms.CharField(label="Название", max_length=200)
    url = forms.CharField(
        label="Адрес ссылки", required=False, max_length=2000,
        widget=forms.URLInput(attrs={"placeholder": "https://…", "inputmode": "url"}),
    )
    upload = forms.FileField(label="Файл", required=False)
    description = forms.CharField(label="Описание", required=False, max_length=5000, widget=forms.Textarea(attrs={"rows": 4}))
    tags_text = forms.CharField(
        label="Теги", required=False, max_length=1000,
        help_text="Через запятую. Начните вводить — портал подскажет уже существующие теги.",
        widget=forms.TextInput(attrs={"autocomplete": "off", "data-tag-input": ""}),
    )

    def __init__(self, *args, entry=None, **kwargs):
        self.entry = entry
        if entry is not None:
            kwargs.setdefault("initial", {
                "kind": entry.kind, "title": entry.title, "url": entry.url, "description": entry.description,
                "tags_text": ", ".join(t.name for t in entry.tags.all()),
            })
        super().__init__(*args, **kwargs)
        self.upload_result = None  # проверенный файл: {"name", "image": (фото, миниатюра)} или {"name", "file"}

    def _has_file_of_kind(self, kind):
        return self.entry is not None and bool(self.entry.file) and self.entry.kind == kind

    def clean_tags_text(self):
        try:
            split_tags(self.cleaned_data["tags_text"])
        except KbError as e:
            raise ValidationError(str(e)) from None
        return self.cleaned_data["tags_text"]

    def clean(self):
        data = super().clean()
        kind = data.get("kind")
        url = (data.get("url") or "").strip()
        upload = data.get("upload")
        if kind == K.LINK:
            if upload:
                self.add_error("upload", "У ссылки не бывает файла. Выберите тип «Изображение» или «Файл».")
            try:
                data["url"] = clean_link(url)
            except ValidationError as e:
                self.add_error("url", e)
        elif kind in (K.IMAGE, K.FILE):
            if url:
                self.add_error("url", "У файла не бывает адреса ссылки. Выберите тип «Ссылка».")
            data["url"] = ""
            if upload:
                try:
                    if kind == K.IMAGE:
                        self.upload_result = {"name": original_name(upload), "image": process_image(upload)}
                    else:
                        self.upload_result = {"name": original_name(upload), "file": check_pdf(upload)}
                except ValidationError as e:
                    self.add_error("upload", e)
            elif not self._has_file_of_kind(kind):
                self.add_error("upload", "Загрузите файл.")
        return data


class SearchForm(forms.Form):
    q = forms.CharField(required=False, max_length=100)
