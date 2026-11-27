"""Проверки для базы знаний: схема ссылки, тип и размер файла.

Тип файла определяется по содержимому, а не по расширению: переименованный
.exe в .pdf не пройдёт, как и «картинка», которая на деле не картинка.
"""
import os
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

from apps.catalog.images import process_photo

MAX_BYTES = 10 * 1024 * 1024
IMAGE_MAX_SIDE = 4000  # px: на распиновках должны читаться мелкие надписи
IMAGE_QUALITY = 90

ERROR_SIZE = "Файл больше 10 МБ."
ERROR_PDF = "Можно загрузить только PDF. Этот файл не похож на PDF."
ERROR_URL = "Введите полный адрес, который начинается с http:// или https://"

_url_validator = URLValidator(schemes=["http", "https"], message=ERROR_URL)


def clean_link(value):
    """Только http и https: javascript:, data:, file: и прочие схемы запрещены."""
    value = (value or "").strip()
    if not value:
        raise ValidationError("Введите адрес ссылки.")
    if urlsplit(value).scheme.lower() not in ("http", "https"):
        raise ValidationError(ERROR_URL)
    _url_validator(value)
    return value


def _check_size(uploaded):
    if uploaded.size > MAX_BYTES:
        raise ValidationError(ERROR_SIZE)


def check_pdf(uploaded):
    """PDF: файл начинается с «%PDF-» и в конце есть «%%EOF»."""
    _check_size(uploaded)
    uploaded.seek(0)
    head = uploaded.read(5)
    uploaded.seek(max(0, uploaded.size - 2048))
    tail = uploaded.read()
    uploaded.seek(0)
    if head != b"%PDF-" or b"%%EOF" not in tail:
        raise ValidationError(ERROR_PDF)
    return uploaded


def process_image(uploaded):
    """Изображение JPG/PNG/WEBP: пересохраняется в JPEG (без скрытых данных, в т. ч. GPS) + миниатюра."""
    _check_size(uploaded)
    return process_photo(uploaded, max_bytes=MAX_BYTES, full_size=IMAGE_MAX_SIDE, quality=IMAGE_QUALITY)


def original_name(uploaded):
    """Имя файла для показа и скачивания: без пути, не длиннее 255 знаков."""
    name = os.path.basename((uploaded.name or "").replace("\\", "/")).strip() or "file"
    stem, ext = os.path.splitext(name)
    return stem[: 255 - len(ext)] + ext
