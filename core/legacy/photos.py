"""Импорт фотографий из распакованного архива двоичных файлов."""
from collections import Counter, defaultdict
import hashlib
from pathlib import Path
import re

from django.conf import settings

from photos.models import Photo, PhotoLink
from photos.storage import store_photo
from core.models import LegacyRecord, LegacySkip
from .correspondence import CorrespondenceImporter
from .reader import LegacyError, json_key, text


PHOTO_REFERENCES = {
    "Объекты": ("КодФотоОбщийВид", "object"),
    "ОбъектыЖС": ("КодФотоОбщийВид", "object"),
    "Акты": ("КодФотоОбщВид", "inspection"),
    "АктыЖС": ("КодФотоОбщВид", "inspection"),
    "ТаблНаруш": ("КодФото", "violation"),
    "ТаблНарушЖС": ("КодФото", "violation"),
}
SITE_TABLE = "ФотографииПлрщадок"
FILE_NAME = re.compile(r"(\d+)_(\d+)_Фото\.bin")


class PhotoImporter(CorrespondenceImporter):
    def __init__(self, *args, dry_run=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.dry_run = dry_run

    def run(self):
        root = Path(settings.PHOTO_ROOT).resolve()
        if root.is_relative_to(self.dump.root) or root.is_relative_to(Path(settings.MEDIA_ROOT).resolve()):
            raise LegacyError("Хранилище фото должно быть вне дампа и каталога общедоступных медиа")
        sources = self.read_photo_sources()
        report = super().run()
        self.load_register_targets(sources, (Photo,))
        self.skips.update({(row.table, row.key): row for row in LegacySkip.objects.filter(table__in=sources)})
        if self.skips.keys() & self.records.keys():
            raise LegacyError("Строка фотографии одновременно перенесена и пропущена")
        by_digest = Photo.objects.in_bulk(field_name="sha256")
        by_code = {}
        code_tables = defaultdict(set)
        verified = set()
        site_links = set()
        self.progress("Фотографии")
        for table, rows in sources.items():
            for code, raw, path in rows:
                code_tables[code].add(table)
                key = json_key(code)
                data = path.read_bytes() if path else None
                digest = hashlib.sha256(data).hexdigest() if data is not None else None
                row = {**raw, "file_sha256": digest, "file_name": path.name if path else None}
                done, photo = self.previous_outcome(table, key, row, Photo)
                if path is None:
                    if not done:
                        self.skip(table, key, row, "photo_without_file")
                    continue
                extension = self.image_format(data, path)
                if done and (photo is None or photo.sha256 != digest or photo.format != extension or photo.size != len(data)):
                    raise LegacyError(f"{table} {key}: соответствие фотографии повреждено")
                if digest not in verified:
                    store_photo(digest, extension, data, dry_run=self.dry_run)
                    verified.add(digest)
                if not done:
                    photo = by_digest.get(digest)
                    merged = photo is not None
                    if photo is None:
                        photo = self.save(Photo(), {"sha256": digest, "format": extension, "size": len(data)})
                        by_digest[digest] = photo
                    self.link(table, key, row, photo, merged=merged)
                by_code[table, code] = photo.pk
                if table == SITE_TABLE:
                    obj = self.object_by_key(raw, "main", "КодОбъекта")
                    if obj:
                        site_links.add((photo.pk, "object", obj.pk))
                    else:
                        self.event("photo_site_object_unresolved", "КодОбъекта", raw.get("КодОбъекта"))
            self.progress(f"{table}: {len(rows)} строк")

        links = self.resolve_photo_links(code_tables, by_code) | site_links
        link_counts = self.save_links(links)
        report["stage"] = "photos"
        report["tables"].update({table: {"read": len(rows), **self.counts[table]}
                                 for table, rows in sources.items()})
        report["model_counts"].update({model._meta.label: model.objects.count()
                                       for model in (Photo, PhotoLink, LegacyRecord, LegacySkip)})
        report["skipped_reasons"] = {table: dict(counts) for table, counts in self.skip_reasons.items()}
        report["photo_links"] = link_counts
        report["event_summary"] = dict(Counter(event["reason"] for event in self.events))
        return report

    def read_photo_sources(self):
        result = {}
        blob_root = self.dump.root / "data" / "blobs"
        if not blob_root.is_dir():
            raise LegacyError(f"Распакуйте архив фотографий в {blob_root}")
        # Журнал экспорта позволяет отличить пустую строку от недостающего файла.
        log = self.dump.root / "export_data.log"
        expected = {}
        if log.exists():
            expected = dict((tag, int(count)) for tag, count in re.findall(
                r"(T\d+) blobs Фото: (\d+) of \d+", log.read_text(encoding="utf-8-sig", errors="replace")))
        for table, (descriptor, columns) in self.dump.tables.items():
            if not table.startswith("Фотографии"):
                continue
            if "КодФото" not in columns:
                raise LegacyError(f"{table}: отсутствует КодФото")
            tag = descriptor.stem
            folder = blob_root / tag
            files = {}
            for path in folder.glob("*.bin"):
                match = FILE_NAME.fullmatch(path.name)
                if not match or path.is_symlink() or not path.resolve().is_relative_to(blob_root.resolve()):
                    raise LegacyError(f"Некорректный файл архива фотографий: {path}")
                ordinal, code = int(match[1]), match[2]
                if code in files:
                    raise LegacyError(f"{table}: несколько файлов с кодом {code}")
                files[code] = (ordinal, path)
            if tag in expected and len(files) != expected[tag]:
                raise LegacyError(f"{table}: ожидалось {expected[tag]} файлов, найдено {len(files)}")
            if not folder.exists() and tag not in expected:
                raise LegacyError(f"Отсутствует каталог фотографий: {folder}")
            result[table] = []
            seen = set()
            for ordinal, row in enumerate(self.dump.rows(table), 1):
                code = text(row.get("КодФото"))
                if not code.isascii() or not code.isdecimal() or code in seen:
                    raise LegacyError(f"{table}: пустой, некорректный или повторный КодФото {code}")
                seen.add(code)
                file_ordinal, path = files.pop(code, (ordinal, None))
                if file_ordinal != ordinal:
                    raise LegacyError(f"{table}: номер строки не совпал для фотографии {code}")
                result[table].append((code, row, path))
            if files:
                raise LegacyError(f"{table}: найдены фотографии без исходных строк")
        if not any(path for rows in result.values() for _, _, path in rows):
            raise LegacyError("В архиве не найдено файлов фотографий")
        return result

    @staticmethod
    def image_format(data, path):
        if data.startswith(b"\xff\xd8\xff"):
            return Photo.Format.JPEG
        if data.startswith(b"BM"):
            return Photo.Format.BMP
        raise LegacyError(f"Неизвестный формат фотографии: {path}")

    def resolve_photo_links(self, code_tables, by_code):
        links = set()
        for (table, key), record in self.records.items():
            reference = PHOTO_REFERENCES.get(table)
            if not reference:
                continue
            column, target = reference
            code = text(record.source_data.get(column))
            if not code or code == "0":
                continue
            self.context = (table, key)
            tables = code_tables.get(code, set())
            if len(tables) != 1:
                reason = "photo_code_ambiguous" if tables else "photo_code_unresolved"
                self.event(reason, column, code)
                continue
            pk = by_code.get((next(iter(tables)), code))
            if pk is None:
                self.event("photo_reference_without_file", column, code)
                continue
            links.add((pk, target, record.object_id))
        return links

    def save_links(self, links):
        counts = {}
        for target in ("object", "inspection", "violation"):
            field = f"{target}_id"
            wanted = {(photo_id, target_id) for photo_id, kind, target_id in links if kind == target}
            existing = set(PhotoLink.objects.filter(**{f"{target}__isnull": False}).values_list("photo_id", field))
            new = wanted - existing
            PhotoLink.objects.bulk_create([PhotoLink(photo_id=photo_id, **{field: target_id})
                                           for photo_id, target_id in sorted(new)])
            counts[target] = {"created": len(new), "reused": len(wanted & existing)}
        return counts
