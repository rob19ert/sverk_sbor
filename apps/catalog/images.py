"""Обработка фото позиций каталога (Pillow).

Принимаем только JPG, PNG и WEBP до 5 МБ. Тип проверяется по содержимому
файла, а не по расширению. При сохранении:
  * фото поворачивается правильно (снимки с телефона часто лежат «на боку»);
  * уменьшается до 1600 px по длинной стороне, миниатюра — до 400 px;
  * сохраняется как JPEG — при этом пропадают скрытые данные снимка
    (EXIF, в том числе GPS-координаты с телефона).
"""
import io
import warnings

from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
FULL_SIZE = 1600
THUMB_SIZE = 400
# Защита от «бомб»: крошечный файл, который распаковывается в гигантскую картинку.
MAX_PIXELS = 50_000_000

ERROR_FORMAT = "Можно загрузить только фото в формате JPG, PNG или WEBP."
ERROR_SIZE = "Файл больше 5 МБ. Уменьшите фото и попробуйте снова."


def _to_jpeg(img, quality=85):
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=quality, optimize=True)
    return ContentFile(buffer.getvalue())


def process_photo(uploaded, max_bytes=MAX_UPLOAD_BYTES, full_size=FULL_SIZE, quality=85):
    """Проверяет файл и возвращает (фото, миниатюра) как готовые JPEG-файлы.

    При неподходящем файле выбрасывает ValidationError с понятным текстом.
    Параметры меняет база знаний (10 МБ, до 4000 px — чтобы читались мелкие надписи).
    """
    if uploaded.size > max_bytes:
        mb = max_bytes // (1024 * 1024)
        raise ValidationError(ERROR_SIZE if max_bytes == MAX_UPLOAD_BYTES else f"Файл больше {mb} МБ.")
    uploaded.seek(0)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            Image.MAX_IMAGE_PIXELS = MAX_PIXELS
            img = Image.open(uploaded)
            if img.format not in ALLOWED_FORMATS:
                raise ValidationError(ERROR_FORMAT)
            img.load()
            img = ImageOps.exif_transpose(img)
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ValidationError(ERROR_FORMAT)
    finally:
        uploaded.seek(0)

    # Прозрачный фон (PNG/WEBP) заливаем белым — в JPEG прозрачности нет.
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        background = Image.new("RGB", img.size, "white")
        background.paste(img, mask=img.getchannel("A"))
        img = background
    else:
        img = img.convert("RGB")

    full = img.copy()
    full.thumbnail((full_size, full_size), Image.Resampling.LANCZOS)
    thumb = img.copy()
    thumb.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.Resampling.LANCZOS)
    return _to_jpeg(full, quality), _to_jpeg(thumb)
