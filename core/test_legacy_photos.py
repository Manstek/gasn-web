import hashlib
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from django.urls import reverse

from core.models import LegacyRecord, LegacySkip
from core.test_legacy_correspondence import CorrespondenceDump
from photos.models import Photo, PhotoLink


class PhotoDump(CorrespondenceDump):
    COLUMNS = {
        **CorrespondenceDump.COLUMNS,
        "Фотографии1": ["КодФото", "Примечание"],
        "Фотографии2009": ["КодФото", "Примечание"],
        "ФотографииПлрщадок": ["КодФото", "КодОбъекта", "Район"],
    }
    JPEG = b"\xff\xd8\xff\xd9"
    BMP = b"BMphoto"

    def __init__(self, root):
        super().__init__(root)
        self.rows["Фотографии1"] = [{"КодФото": code} for code in ("100", "101", "102")]
        self.rows["Фотографии2009"] = [{"КодФото": "100"}]
        self.rows["ФотографииПлрщадок"] = [{"КодФото": "103", "КодОбъекта": "15", "Район": "г.Елец"}]
        self.rows["Объекты"][0]["КодФотоОбщийВид"] = "101"
        self.rows["Акты"][0]["КодФотоОбщВид"] = "101"
        self.rows["Акты"][1]["КодФотоОбщВид"] = "100"
        self.rows["ТаблНаруш"][0]["КодФото"] = "101"
        self.rows["ТаблНаруш"][1]["КодФото"] = "102"

    def write(self):
        super().write()
        for table, files in {
            "Фотографии1": {"000001_100_Фото.bin": self.JPEG, "000002_101_Фото.bin": self.BMP},
            "Фотографии2009": {"000001_100_Фото.bin": self.JPEG},
            "ФотографииПлрщадок": {"000001_103_Фото.bin": self.BMP},
        }.items():
            tag = self.paths[table].stem.rsplit("_", 1)[0]
            folder = self.root / "data" / "blobs" / tag
            folder.mkdir(parents=True, exist_ok=True)
            for name, data in files.items():
                (folder / name).write_bytes(data)


class PhotoImportTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.fixture = PhotoDump(self.root / "dump")
        self.fixture.write()
        self.store = self.root / "storage"
        settings = self.settings(PHOTO_ROOT=self.store)
        settings.enable()
        self.addCleanup(settings.disable)
        self.sequence = 0

    def import_photos(self, **options):
        self.sequence += 1
        report = self.root / f"report-{self.sequence}.json"
        call_command("import_legacy", stage="photos", dump_dir=self.fixture.root, report=report,
                     verbosity=0, stdout=StringIO(), **options)
        return json.loads(report.read_text(encoding="utf-8"))

    def test_deduplication_and_all_three_link_types(self):
        result = self.import_photos()
        self.assertEqual(Photo.objects.count(), 2)
        self.assertEqual(LegacyRecord.objects.filter(table__startswith="Фотографии").count(), 4)
        self.assertTrue(LegacySkip.objects.filter(table="Фотографии1", key='["102"]').exists())
        self.assertEqual(PhotoLink.objects.count(), 4)
        self.assertEqual(result["photo_links"]["object"]["created"], 2)
        self.assertEqual(result["event_summary"]["photo_code_ambiguous"], 1)
        self.assertEqual(result["event_summary"]["photo_reference_without_file"], 1)
        self.assertFalse(Photo.objects.get(format="jpg").links.exists())
        self.assertEqual(len(list(self.store.rglob("*.*"))), 2)

    def test_dry_run_and_repeat(self):
        result = self.import_photos(dry_run=True)
        self.assertEqual(result["status"], "rolled_back")
        self.assertFalse(Photo.objects.exists())
        self.assertFalse(self.store.exists())
        first = self.import_photos()
        again = self.import_photos()
        self.assertEqual(first["model_counts"], again["model_counts"])
        self.assertTrue(all(result["created"] == 0 for result in again["photo_links"].values()))
        self.assertEqual(len(list(self.store.rglob("*.*"))), 2)

    def test_archive_file_count_prevents_partial_import(self):
        tag = self.fixture.paths["Фотографии1"].stem.rsplit("_", 1)[0]
        (self.fixture.root / "export_data.log").write_text(f"{tag} blobs Фото: 3 of 3", encoding="utf-8")
        with self.assertRaisesMessage(CommandError, "ожидалось 3 файлов"):
            self.import_photos()
        self.assertFalse(Photo.objects.exists())

    def test_changed_original_and_corrupt_storage_are_detected(self):
        self.import_photos()
        digest = hashlib.sha256(self.fixture.JPEG).hexdigest()
        stored = self.store / digest[:2] / f"{digest}.jpg"
        stored.write_bytes(b"corrupt")
        with self.assertRaisesMessage(CommandError, "Контрольная сумма"):
            self.import_photos()
        stored.write_bytes(self.fixture.JPEG)
        path = next((self.fixture.root / "data" / "blobs").glob("*/000002_101_Фото.bin"))
        path.write_bytes(b"BMchanged")
        with self.assertRaisesMessage(CommandError, "исходная строка изменилась"):
            self.import_photos()
        self.assertEqual(Photo.objects.count(), 2)

    def test_admin_photo_serving_requires_permission(self):
        self.import_photos()
        photo = Photo.objects.get(format="jpg")
        url = reverse("admin:photos_photo_file", args=[photo.pk])
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(get_user_model().objects.create_user("staff", is_staff=True))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(get_user_model().objects.create_superuser("admin"))
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertEqual(b"".join(response.streaming_content), self.fixture.JPEG)
        detail = self.client.get(reverse("admin:photos_photo_change", args=[photo.pk]))
        self.assertContains(detail, "Открыть соответствия")
