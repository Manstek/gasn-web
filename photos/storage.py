"""Локальное хранилище оригинальных байтов фотографий по SHA-256."""
import hashlib
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from django.conf import settings


def photo_path(digest, extension):
    if not re.fullmatch(r"[a-f0-9]{64}", digest) or extension not in {"jpg", "bmp", "png"}:
        raise ValueError("Некорректное имя файла фотографии")
    return Path(settings.PHOTO_ROOT) / digest[:2] / f"{digest}.{extension}"


def store_photo(digest, extension, data, *, dry_run):
    path = photo_path(digest, extension)
    if path.exists():
        with path.open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != digest:
                raise OSError(f"Контрольная сумма файла не совпала: {path}")
        return
    if dry_run:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    # Публикуем полностью записанный файл в той же файловой системе.
    with NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(data)
            handle.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
