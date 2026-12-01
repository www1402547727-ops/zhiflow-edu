from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import cloud_store
import teacher_registry
from sqlite_factory import sqlite_connection
from tools.local_backup import (
    _table_counts,
    cleanup_expired_backups,
    create_backup,
)


def _test_root() -> Path:
    requested = Path(
        os.environ.get("SCORE_TRACKER_TEST_ROOT", os.path.join(tempfile.gettempdir(), "zhiflow-test-cache"))
    )
    requested.mkdir(parents=True, exist_ok=True)
    return requested


class LocalPrimaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = _test_root()

    def setUp(self):
        self.case_tmp = tempfile.TemporaryDirectory(dir=str(self.root))
        self.base = Path(self.case_tmp.name)
        self.env = patch.dict(
            os.environ,
            {
                "SCORE_TRACKER_STORAGE_MODE": "local",
                "SCORE_TRACKER_DATA_ROOT": str(self.base / "local-data"),
            },
        )
        self.env.start()
        cloud_store.configure("", "")

    def tearDown(self):
        cloud_store.configure("", "")
        teacher_registry.configure(self.base / "reset")
        self.env.stop()
        self.case_tmp.cleanup()

    def _make_db(self, path: Path) -> None:
        conn = sqlite_connection(path)
        try:
            conn.executescript(
                """
                CREATE TABLE students(id INTEGER PRIMARY KEY, name TEXT);
                INSERT INTO students(name) VALUES('假学生');
                CREATE TABLE scores(id INTEGER PRIMARY KEY, score REAL);
                INSERT INTO scores(score) VALUES(88);
                """
            )
            conn.commit()
        finally:
            conn.close()

    def test_local_primary_mode_disables_cloud_database_upload(self):
        db = self.base / "scores.db"
        self._make_db(db)
        cloud_store.configure("https://example.supabase.co", "fake-key")
        with patch.object(cloud_store, "upload_object") as upload:
            cloud_store.save_database(db, "database/scores.db")
        upload.assert_not_called()
        self.assertFalse(cloud_store.is_cloud())

    def test_local_primary_mode_uses_local_data_directory(self):
        path = cloud_store.get_data_dir(self.base / "fallback", "review")
        self.assertEqual(path, self.base / "local-data" / "teachers" / "review")
        self.assertTrue(path.is_dir())

    def test_local_primary_mode_does_not_upload_roster(self):
        teacher_registry.configure(self.base / "local-data")
        roster = {
            "version": 1,
            "teachers": [{"username": "review_teacher", "slug": "review"}],
            "usernames": {"review_teacher": "review"},
            "settings": {},
        }
        with patch.object(cloud_store, "upload_text") as upload:
            teacher_registry.save(roster, strict=True)
        upload.assert_not_called()
        self.assertTrue((self.base / "local-data" / "teachers.json").is_file())

    def test_sqlite_connection_sets_wal(self):
        db = self.base / "wal.db"
        conn = sqlite_connection(db)
        try:
            self.assertEqual(
                str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower(),
                "wal",
            )
        finally:
            conn.close()

    def test_sqlite_connection_sets_busy_timeout(self):
        db = self.base / "timeout.db"
        conn = sqlite_connection(db, busy_timeout_ms=5000)
        try:
            self.assertEqual(
                int(conn.execute("PRAGMA busy_timeout").fetchone()[0]),
                5000,
            )
        finally:
            conn.close()

    def test_sqlite_connection_sets_foreign_keys(self):
        db = self.base / "foreign.db"
        conn = sqlite_connection(db)
        try:
            self.assertEqual(
                int(conn.execute("PRAGMA foreign_keys").fetchone()[0]),
                1,
            )
        finally:
            conn.close()

    def test_sqlite_read_only_connection_does_not_write(self):
        db = self.base / "readonly.db"
        self._make_db(db)
        conn = sqlite_connection(db, read_only=True, row_factory=None)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("INSERT INTO students(name) VALUES('不应写入')")
        finally:
            conn.close()

    def test_backup_uses_sqlite_backup_api_not_file_copy(self):
        source = self.base / "source"
        source.mkdir()
        self._make_db(source / "scores.db")
        (source / "teachers.json").write_text(
            '{"teachers": [], "usernames": {}, "settings": {}}',
            encoding="utf-8",
        )
        conn = sqlite_connection(source / "platform.db")
        try:
            conn.execute("CREATE TABLE audit_logs(id INTEGER PRIMARY KEY)")
            conn.commit()
        finally:
            conn.close()

        backup = create_backup(
            source,
            self.base / "server-backups",
            label="test",
            confirm_local_data=True,
        )
        self.assertEqual(_table_counts(backup / "scores.db")["students"], 1)
        self.assertTrue((backup / "manifest.json").is_file())

    def test_restore_from_backup_preserves_table_counts(self):
        source = self.base / "source"
        source.mkdir()
        self._make_db(source / "scores.db")
        (source / "teachers.json").write_text(
            '{"teachers": [], "usernames": {}, "settings": {}}',
            encoding="utf-8",
        )
        conn = sqlite_connection(source / "platform.db")
        try:
            conn.execute("CREATE TABLE audit_logs(id INTEGER PRIMARY KEY)")
            conn.commit()
        finally:
            conn.close()

        before = _table_counts(source / "scores.db")
        backup = create_backup(
            source,
            self.base / "server-backups",
            label="restore-test",
            confirm_local_data=True,
        )
        self.assertEqual(_table_counts(backup / "scores.db"), before)

    def test_backup_includes_each_teacher_database_and_photos(self):
        source = self.base / "source"
        source.mkdir()
        self._make_db(source / "scores.db")
        teacher_dir = source / "teachers" / "teacher_a"
        teacher_photos = teacher_dir / "photos"
        teacher_photos.mkdir(parents=True)
        self._make_db(teacher_dir / "scores.db")
        (teacher_photos / "fake-sheet.jpg").write_bytes(b"fake-sheet")
        (source / "teachers.json").write_text(
            '{"teachers": [], "usernames": {}, "settings": {}}',
            encoding="utf-8",
        )
        conn = sqlite_connection(source / "platform.db")
        try:
            conn.execute("CREATE TABLE audit_logs(id INTEGER PRIMARY KEY)")
            conn.commit()
        finally:
            conn.close()

        backup = create_backup(
            source,
            self.base / "server-backups",
            label="multi-teacher",
            confirm_local_data=True,
        )
        self.assertTrue(
            (backup / "teachers" / "teacher_a" / "scores.db").is_file()
        )
        self.assertTrue(
            (
                backup
                / "teachers"
                / "teacher_a"
                / "photos"
                / "fake-sheet.jpg"
            ).is_file()
        )

    def test_review_mode_isolated_from_real_teacher_database(self):
        real = cloud_store.get_data_dir(self.base / "fallback", "default") / "scores.db"
        review = cloud_store.get_data_dir(self.base / "fallback", "review") / "scores.db"
        self.assertNotEqual(real, review)
        self.assertNotEqual(real.parent, review.parent)

    def test_backup_cleanup_keeps_29_days_deletes_40_and_keeps_manual(self):
        root = self.base / "server-backups"
        root.mkdir()
        (root / "2026-10-13_030000").mkdir()
        (root / "2026-10-02_030000").mkdir()
        (root / "manual_20260101_pre_split").mkdir()
        (root / "not-an-automatic-backup").mkdir()
        removed = cleanup_expired_backups(
            root,
            retention_days=30,
            now=datetime(2026, 11, 11, 3, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(
            [path.name for path in removed],
            ["2026-10-02_030000"],
        )
        self.assertTrue((root / "2026-10-13_030000").is_dir())
        self.assertTrue((root / "manual_20260101_pre_split").is_dir())
        self.assertTrue((root / "not-an-automatic-backup").is_dir())


if __name__ == "__main__":
    unittest.main()
