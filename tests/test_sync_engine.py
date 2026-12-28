import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import sync_engine
from sync_engine import SyncError, sync_folders


class SyncFoldersTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.source = self.root / "source"
        self.destination = self.root / "destination"
        self.source.mkdir()
        self.destination.mkdir()

    def tearDown(self) -> None:
        self.temporary_directory.cleanup()

    def test_copies_new_and_changed_files_and_skips_unchanged_files(self) -> None:
        (self.source / "new.txt").write_text("new", encoding="utf-8")
        (self.source / "nested").mkdir()
        source_changed = self.source / "nested" / "changed.txt"
        source_changed.write_text("updated", encoding="utf-8")
        target_changed = self.destination / "nested" / "changed.txt"
        target_changed.parent.mkdir()
        target_changed.write_text("older", encoding="utf-8")
        os.utime(target_changed, ns=(1_000_000_000, 1_000_000_000))
        unchanged_source = self.source / "same.txt"
        unchanged_target = self.destination / "same.txt"
        unchanged_source.write_text("same", encoding="utf-8")
        unchanged_target.write_text("same", encoding="utf-8")
        os.utime(unchanged_target, ns=(unchanged_source.stat().st_atime_ns, unchanged_source.stat().st_mtime_ns))

        result = sync_folders(self.source, self.destination)

        self.assertEqual((self.destination / "new.txt").read_text(encoding="utf-8"), "new")
        self.assertEqual(target_changed.read_text(encoding="utf-8"), "updated")
        self.assertEqual(source_changed.stat().st_mtime_ns, target_changed.stat().st_mtime_ns)
        self.assertEqual(result.copied, 2)
        self.assertEqual(result.unchanged, 1)

    def test_reports_file_count_and_percentage_as_sync_progress(self) -> None:
        (self.source / "first.txt").write_text("first", encoding="utf-8")
        (self.source / "second.txt").write_text("second", encoding="utf-8")
        messages: list[str] = []

        sync_folders(self.source, self.destination, progress=messages.append)

        self.assertTrue(any("Pliki: 0/2 (0%)" in message for message in messages))
        self.assertTrue(any("Pliki: 1/2 (50%)" in message for message in messages))
        self.assertTrue(any("Pliki: 2/2 (100%)" in message for message in messages))

    def test_copy_error_reports_source_and_destination_paths(self) -> None:
        source_file = self.source / "missing-at-copy.txt"
        source_file.write_text("data", encoding="utf-8")
        destination_file = self.destination / source_file.name
        failure = FileNotFoundError(2, "The system cannot find the file specified", str(source_file))

        with patch.object(sync_engine.shutil, "copy2", side_effect=failure):
            with self.assertRaisesRegex(SyncError, "Nie można skopiować pliku") as error:
                sync_folders(self.source, self.destination)

        self.assertIn(str(source_file), str(error.exception))
        self.assertIn(str(destination_file), str(error.exception))

    def test_deletes_destination_only_files_and_empty_folders_by_default(self) -> None:
        (self.source / "keep.txt").write_text("keep", encoding="utf-8")
        (self.destination / "stale-folder").mkdir()
        (self.destination / "stale-folder" / "stale.txt").write_text("remove", encoding="utf-8")
        (self.destination / "stale.txt").write_text("remove", encoding="utf-8")

        result = sync_folders(self.source, self.destination)

        self.assertTrue((self.destination / "keep.txt").exists())
        self.assertFalse((self.destination / "stale-folder").exists())
        self.assertFalse((self.destination / "stale.txt").exists())
        self.assertEqual(result.deleted_files, 2)
        self.assertEqual(result.deleted_directories, 1)

    def test_preserves_destination_only_entries_when_deletion_is_disabled(self) -> None:
        (self.source / "keep.txt").write_text("keep", encoding="utf-8")
        (self.destination / "extra.txt").write_text("extra", encoding="utf-8")

        sync_folders(self.source, self.destination, delete_extras=False)

        self.assertTrue((self.destination / "extra.txt").exists())
        self.assertTrue((self.destination / "keep.txt").exists())

    def test_rejects_type_conflict_when_deletion_is_disabled(self) -> None:
        (self.source / "entry").mkdir()
        (self.destination / "entry").write_text("keep", encoding="utf-8")

        with self.assertRaises(SyncError):
            sync_folders(self.source, self.destination, delete_extras=False)

        self.assertTrue((self.destination / "entry").is_file())

    def test_replaces_file_directory_conflicts_when_deletion_is_enabled(self) -> None:
        (self.source / "entry").write_text("source", encoding="utf-8")
        (self.destination / "entry" / "child.txt").parent.mkdir()
        (self.destination / "entry" / "child.txt").write_text("extra", encoding="utf-8")

        result = sync_folders(self.source, self.destination)

        self.assertTrue((self.destination / "entry").is_file())
        self.assertEqual((self.destination / "entry").read_text(encoding="utf-8"), "source")
        self.assertEqual(result.deleted_files, 1)
        self.assertEqual(result.deleted_directories, 1)

    def test_skips_inaccessible_source_folder_without_deleting_its_destination_contents(self) -> None:
        inaccessible_source = self.source / "Moje wideo"
        inaccessible_source.mkdir()
        (inaccessible_source / "private.txt").write_text("private", encoding="utf-8")
        inaccessible_destination = self.destination / "Moje wideo"
        inaccessible_destination.mkdir()
        (inaccessible_destination / "keep.txt").write_text("keep", encoding="utf-8")
        (self.destination / "stale.txt").write_text("remove", encoding="utf-8")
        (self.source / "available.txt").write_text("copy", encoding="utf-8")

        original_scandir = os.scandir

        def scandir(path: str | os.PathLike[str]):
            if Path(path) == inaccessible_source:
                raise PermissionError(5, "Access is denied", str(path))
            return original_scandir(path)

        with patch.object(sync_engine.os, "scandir", side_effect=scandir):
            result = sync_folders(self.source, self.destination)

        self.assertEqual((self.destination / "available.txt").read_text(encoding="utf-8"), "copy")
        self.assertTrue((inaccessible_destination / "keep.txt").exists())
        self.assertFalse((self.destination / "stale.txt").exists())
        self.assertEqual(result.skipped_access_denied, ("A: Moje wideo",))

    def test_skips_inaccessible_destination_folder_and_reports_it(self) -> None:
        inaccessible_destination = self.destination / "Moje wideo"
        inaccessible_destination.mkdir()
        (inaccessible_destination / "keep.txt").write_text("keep", encoding="utf-8")
        (self.source / "Moje wideo").mkdir()
        (self.source / "Moje wideo" / "new.txt").write_text("new", encoding="utf-8")
        (self.source / "available.txt").write_text("copy", encoding="utf-8")

        original_scandir = os.scandir

        def scandir(path: str | os.PathLike[str]):
            if Path(path) == inaccessible_destination:
                raise PermissionError(5, "Access is denied", str(path))
            return original_scandir(path)

        with patch.object(sync_engine.os, "scandir", side_effect=scandir):
            result = sync_folders(self.source, self.destination)

        self.assertEqual((self.destination / "available.txt").read_text(encoding="utf-8"), "copy")
        self.assertFalse((inaccessible_destination / "new.txt").exists())
        self.assertEqual(result.skipped_access_denied, ("B: Moje wideo",))

    def test_rejects_equal_or_nested_folders(self) -> None:
        with self.assertRaises(SyncError):
            sync_folders(self.source, self.source)
        with self.assertRaises(SyncError):
            sync_folders(self.source, self.source / "inside")


if __name__ == "__main__":
    unittest.main()
