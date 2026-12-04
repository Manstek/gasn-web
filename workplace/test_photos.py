import hashlib
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from django.urls import reverse

from core.models import ConstructionObject, District
from inspections.models import Inspection, Violation
from photos.models import Photo, PhotoLink
from photos.storage import photo_path


def image_file(fmt="PNG", color="red", name="photo.png"):
    data = BytesIO()
    Image.new("RGB", (12, 8), color).save(data, format=fmt)
    # Не доверять клиентскому MIME и расширению: реальный формат в байтах.
    return SimpleUploadedFile(name, data.getvalue(), content_type="application/octet-stream")


class PhotoUploadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user("photo-editor")
        cls.user.user_permissions.set(Permission.objects.filter(
            codename__in=["view_photo", "add_photo", "add_photolink", "view_constructionobject",
                          "change_constructionobject", "view_inspection", "change_inspection",
                          "view_violation", "change_violation"]))
        cls.district = District.objects.create(name="Район")
        cls.obj = ConstructionObject.objects.create(name="Объект", district=cls.district)
        cls.check = Inspection.objects.create(object=cls.obj)
        cls.issue = Violation.objects.create(inspection=cls.check, text="Нарушение", seq_no=1)
        cls.other_check = Inspection.objects.create(object=cls.obj)
        cls.other_issue = Violation.objects.create(inspection=cls.other_check, text="Чужое", seq_no=1)

    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        override = self.settings(PHOTO_ROOT=self.directory.name)
        override.enable()
        self.addCleanup(override.disable)
        self.client.force_login(self.user)

    def url(self, kind="object", pk=None):
        return reverse(f"workplace:{kind}_photo_upload", args=[pk or (self.obj.pk if kind == "object" else self.check.pk)])

    def test_multiple_formats_original_bytes_gallery_and_serving(self):
        files = [image_file(fmt, name="not-an-image.txt") for fmt in ("PNG", "JPEG", "BMP")]
        originals = [f.read() for f in files]
        for f in files:
            f.seek(0)
        response = self.client.post(self.url(), {"files": files})
        self.assertRedirects(response, reverse("workplace:object", args=[self.obj.pk]))
        self.assertEqual(Photo.objects.count(), 3)
        self.assertEqual(PhotoLink.objects.filter(object=self.obj).count(), 3)
        for data in originals:
            photo = Photo.objects.get(sha256=hashlib.sha256(data).hexdigest())
            self.assertEqual(photo_path(photo.sha256, photo.format).read_bytes(), data)
            response = self.client.get(reverse("workplace:photo", args=[photo.pk]))
            self.assertEqual(response["Content-Type"], photo.content_type)
            self.assertEqual(response["X-Content-Type-Options"], "nosniff")
            self.assertEqual(b"".join(response.streaming_content), data)
        self.assertContains(self.client.get(reverse("workplace:object", args=[self.obj.pk])), "Открыть фотографию 3")

    def test_duplicate_adds_only_missing_links_including_existing_import(self):
        uploaded = image_file()
        data = uploaded.read()
        photo = Photo.objects.create(sha256=hashlib.sha256(data).hexdigest(), format="png", size=len(data))
        path = photo_path(photo.sha256, photo.format)
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
        PhotoLink.objects.create(photo=photo, object=self.obj)
        for _ in range(2):
            response = self.client.post(self.url("inspection"), {"files": [image_file(), image_file()], "violation": self.issue.pk})
            self.assertEqual(response.status_code, 302)
        self.assertEqual(Photo.objects.count(), 1)
        self.assertEqual(PhotoLink.objects.count(), 3)
        self.assertContains(self.client.get(reverse("workplace:inspection", args=[self.check.pk])), "Открыть фотографию 1")

    def test_bad_batch_is_not_partially_saved(self):
        for bad in (b"not an image", image_file("JPEG").read()[:-20]):
            response = self.client.post(self.url(), {"files": [image_file(), SimpleUploadedFile("bad.jpg", bad)]})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["form"].errors)
            self.assertEqual(Photo.objects.count(), 0)
            self.assertFalse(list(Path(self.directory.name).rglob("*")))

    def test_unsupported_format_empty_count_size_and_pixels(self):
        cases = [{}, {"files": [image_file("GIF")]}, {"files": [image_file() for _ in range(21)]},
                 {"files": [SimpleUploadedFile("empty.jpg", b"")]}]
        for data in cases:
            self.assertEqual(self.client.post(self.url(), data).status_code, 200)
            self.assertEqual(Photo.objects.count(), 0)
        for limit in ("photos.uploads.MAX_FILE_SIZE", "photos.uploads.MAX_PIXELS", "workplace.photo_views.MAX_TOTAL_SIZE"):
            with patch(limit, 1):
                response = self.client.post(self.url(), {"files": [image_file()]})
                self.assertTrue(response.context["form"].errors)
                self.assertEqual(Photo.objects.count(), 0)

    def test_foreign_violation_rejected_and_links_remain_unchanged(self):
        response = self.client.post(self.url("inspection"), {"files": [image_file()], "violation": self.other_issue.pk})
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(Photo.objects.count(), 0)

    def test_permission_checks_button_visibility_get_post_and_file_access(self):
        for code in ("change_constructionobject", "view_photo", "add_photo", "add_photolink"):
            permission = Permission.objects.get(codename=code)
            self.user.user_permissions.remove(permission)
            self.assertEqual(self.client.get(self.url()).status_code, 403)
            self.assertEqual(self.client.post(self.url(), {"files": [image_file()]}).status_code, 403)
            self.assertNotContains(self.client.get(reverse("workplace:object", args=[self.obj.pk])), "+ Добавить фотографии")
            self.user.user_permissions.add(permission)
        self.assertEqual(Photo.objects.count(), 0)
        self.client.logout()
        self.assertEqual(self.client.get(self.url()).status_code, 302)

    def test_read_only_violation_cannot_be_chosen(self):
        self.user.user_permissions.remove(Permission.objects.get(codename="change_violation"))
        response = self.client.post(self.url("inspection"), {"files": [image_file()], "violation": self.issue.pk})
        self.assertEqual(response.status_code, 302)
        self.assertFalse(PhotoLink.objects.filter(violation=self.issue).exists())
        self.assertTrue(PhotoLink.objects.filter(inspection=self.check).exists())

    def test_no_get_writes_missing_target_and_csrf(self):
        self.assertContains(self.client.get(self.url()), 'enctype="multipart/form-data"')
        self.assertEqual(Photo.objects.count(), 0)
        self.assertEqual(self.client.get(self.url(pk=99999)).status_code, 404)
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.user)
        self.assertEqual(strict.post(self.url(), {"files": [image_file()]}).status_code, 403)

    def test_storage_failure_is_reported_without_db_records(self):
        with patch("photos.uploads.store_photo", side_effect=OSError("disk")):
            response = self.client.post(self.url(), {"files": [image_file()]})
        self.assertContains(response, "Не удалось сохранить фотографии")
        self.assertEqual(Photo.objects.count(), 0)
        self.assertEqual(PhotoLink.objects.count(), 0)

    def test_corrupt_existing_file_is_not_overwritten(self):
        data = image_file().read()
        digest = hashlib.sha256(data).hexdigest()
        path = photo_path(digest, "png")
        path.parent.mkdir(parents=True)
        path.write_bytes(b"corrupt")
        response = self.client.post(self.url(), {"files": [image_file()]})
        self.assertContains(response, "Не удалось сохранить фотографии")
        self.assertEqual(path.read_bytes(), b"corrupt")
        self.assertEqual(Photo.objects.count(), 0)
