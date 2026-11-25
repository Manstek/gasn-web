import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from django.core.management.base import CommandError
from django.test import SimpleTestCase

from .backup import copy_assets, create_backup, digest, restored_database, safe_file, verify_files


class BackupSafetyTests(SimpleTestCase):
    def test_manifest_paths_cannot_escape_backup(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            for bad in ["../secret", "C:/secret", "/absolute", "photo_store/../../secret", "photo_store\\secret"]:
                with self.subTest(bad=bad), self.assertRaises(CommandError):safe_file(root,bad)
            self.assertEqual(safe_file(root,"photo_store/aa/file.jpg"),root/"photo_store/aa/file.jpg")

    def test_copy_and_hash_detect_corruption_and_missing_files(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/"source";source.mkdir();(source/"фото.jpg").write_bytes(b"original photo")
            dest=root/"backup";files={};copy_assets(source,dest/"photo_store",files,"photo_store")
            manifest={"files":files};verify_files(dest,manifest)
            p=dest/"photo_store/фото.jpg"
            self.assertEqual(digest(p),hashlib.sha256(b"original photo").hexdigest())
            p.write_bytes(b"corrupt photo!")
            with self.assertRaises(CommandError):verify_files(dest,manifest)
            p.unlink()
            with self.assertRaises(CommandError):verify_files(dest,manifest)

    def test_existing_destination_is_never_overwritten(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp);(root/"keep.txt").write_text("keep")
            with self.assertRaises(FileExistsError):create_backup(root)
            self.assertEqual((root/"keep.txt").read_text(),"keep")

    def test_backup_inside_source_is_rejected(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            with self.assertRaises(CommandError):copy_assets(root,root/"backup",{},"photos")

    def test_restore_database_has_generated_name_and_is_dropped_on_error(self):
        owner=MagicMock()
        with patch("core.backup.db_connect") as connect:
            connect.return_value.__enter__.return_value=owner
            with self.assertRaisesRegex(RuntimeError,"failed"):
                with restored_database("container") as name:
                    self.assertTrue(name.startswith("gasn_restore_check_"))
                    raise RuntimeError("failed")
        self.assertEqual(owner.execute.call_count,2)
        self.assertIn("CREATE DATABASE",str(owner.execute.call_args_list[0]))
        self.assertIn("DROP DATABASE",str(owner.execute.call_args_list[1]))

    def test_project_destination_is_rejected_before_creation(self):
        with TemporaryDirectory() as tmp, patch("core.backup.settings.BASE_DIR",Path(tmp)):
            target=Path(tmp)/"private-backup"
            with self.assertRaises(CommandError):create_backup(target)
            self.assertFalse(target.exists())
