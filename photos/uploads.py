"""Проверка оригинальных изображений и добавление связей без дублей."""
import hashlib
from io import BytesIO
import warnings

from django.core.exceptions import ValidationError
from django.db import transaction
from PIL import Image, UnidentifiedImageError

from .models import Photo, PhotoLink
from .storage import store_photo

MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_TOTAL_SIZE = 100 * 1024 * 1024
MAX_FILES = 20
MAX_PIXELS = 40_000_000
FORMATS = {"JPEG": "jpg", "BMP": "bmp", "PNG": "png"}


def validate_image(upload):
    if upload.size > MAX_FILE_SIZE:
        raise ValidationError("Каждый файл должен быть не больше 20 МБ.")
    data = upload.read(MAX_FILE_SIZE + 1)
    if len(data) > MAX_FILE_SIZE:
        raise ValidationError("Каждый файл должен быть не больше 20 МБ.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                extension = FORMATS.get(image.format)
                if extension is None:
                    raise ValidationError("Поддерживаются только JPEG, PNG и BMP.")
                if image.width * image.height > MAX_PIXELS:
                    raise ValidationError("Изображение должно содержать не больше 40 миллионов пикселей.")
                image.verify()
            # verify() не декодирует все пиксели JPEG: повреждённые данные
            # должны быть отвергнуты до записи файла и связей.
            with Image.open(BytesIO(data)) as image:
                image.load()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError,
            Image.DecompressionBombWarning, Image.DecompressionBombError) as exc:
        raise ValidationError("Не удалось прочитать изображение. Выберите исправный JPEG, PNG или BMP.") from exc
    return {"data": data, "sha256": hashlib.sha256(data).hexdigest(), "format": extension}


def save_images(images, targets):
    added = reused = links = 0
    with transaction.atomic():
        for image in images:
            # Файл публикуется до БД: при сбое не останется записи с отсутствующим
            # файлом. После отката возможен файл без записи; повтор его использует.
            store_photo(image["sha256"], image["format"], image["data"], dry_run=False)
            photo, created = Photo.objects.get_or_create(sha256=image["sha256"], defaults={
                "format": image["format"], "size": len(image["data"])})
            if photo.format != image["format"] or photo.size != len(image["data"]):
                raise OSError("Реквизиты сохранённой фотографии не совпали с файлом.")
            added += created
            reused += not created
            for field, target in targets.items():
                _, created_link = PhotoLink.objects.get_or_create(photo=photo, **{field: target})
                links += created_link
    return added, reused, links
