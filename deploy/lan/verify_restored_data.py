"""Read manifest from stdin and verify a restored database using LAN settings."""
import hashlib
import json
from pathlib import Path
import secrets
import sys

import django
django.setup()
from django.apps import apps
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.admin.models import LogEntry
from django.contrib.contenttypes.models import ContentType
from django.contrib.sessions.models import Session
from django.db import connection, transaction
from django.test import Client
from core.models import LegacyRecord, LegacySkip
from photos.models import Photo
from photos.storage import photo_path


def main():
    expected = json.load(sys.stdin)
    counts = {}
    for label, amount in expected["model_counts"].items():
        counts[label] = apps.get_model(label).objects.count()
        assert counts[label] == amount, (label, counts[label], amount)
    assert get_user_model().objects.count() == Session.objects.count() == LogEntry.objects.count() == 0
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_constraint WHERE contype='f' AND NOT convalidated")
        assert cursor.fetchone()[0] == 0
    for type_id in LegacyRecord.objects.values_list("content_type_id", flat=True).distinct():
        model = ContentType.objects.get(pk=type_id).model_class()
        assert model is not None
        ids = sorted(set(LegacyRecord.objects.filter(content_type_id=type_id).values_list("object_id", flat=True)))
        found = set()
        for start in range(0, len(ids), 5000):
            found.update(model.objects.filter(pk__in=ids[start:start+5000]).values_list("pk", flat=True))
        assert len(found) == len(ids), model._meta.label
    skipped = set(LegacySkip.objects.values_list("table", "key"))
    assert not skipped.intersection(LegacyRecord.objects.values_list("table", "key"))
    total_bytes = 0
    for photo in Photo.objects.iterator():
        path = photo_path(photo.sha256, photo.format)
        assert path.is_file() and path.stat().st_size == photo.size
        with path.open("rb") as handle:
            assert hashlib.file_digest(handle, "sha256").hexdigest() == photo.sha256
        total_bytes += photo.size
    files = [p for p in Path(settings.PHOTO_ROOT).rglob("*") if p.is_file()]
    assert len(files) == expected["photos"]["files"] and total_bytes == expected["photos"]["bytes"]
    for folder, attribute in [("media", "MEDIA_ROOT"), ("import_reports", None)]:
        root = Path(getattr(settings, attribute)) if attribute else settings.BASE_DIR / "import_reports"
        actual = {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in root.rglob("*") if p.is_file()}
        assert actual == expected[folder]["sha256"], folder
    # Verify views with a user inside a rolled-back transaction. Never ship this account.
    with transaction.atomic():
        user = get_user_model().objects.create_superuser("__restore_check__", password=secrets.token_urlsafe(32))
        browser = Client(HTTP_HOST="localhost")
        assert browser.get(expected["sample_urls"]["object"]).status_code == 302
        browser.force_login(user)
        for label, url in expected["sample_urls"].items():
            response = browser.get(url)
            assert response.status_code == 200, (label, response.status_code)
            if label == "act":
                assert response.content.startswith(b"%PDF-")
        photo = Photo.objects.filter(links__isnull=False).first()
        response = browser.get(f"/photos/{photo.pk}/")
        assert response.status_code == 200
        digest = hashlib.sha256()
        for chunk in response.streaming_content:
            digest.update(chunk)
        assert digest.hexdigest() == photo.sha256
        transaction.set_rollback(True)
    assert get_user_model().objects.count() == Session.objects.count() == LogEntry.objects.count() == 0
    print(json.dumps({"status": "passed", "models": counts, "photos": len(files),
                      "photo_bytes": total_bytes, "test_accounts": 0,
                      "legacy_targets_valid": True, "views_pdf_photo_valid": True}))


if __name__ == "__main__":
    main()
