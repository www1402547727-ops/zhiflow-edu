from __future__ import annotations

import io
import os
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools import offsite_backup
from tools.local_backup import create_backup


class OffsiteBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "data"
        self.source.mkdir()
        self.photos = self.source / "photos"
        self.photos.mkdir()
        self._make_database(self.source / "scores.db", "students", 2)
        self._make_database(self.source / "platform.db", "audit_logs", 1)
        teacher_root = self.source / "teachers" / "teacher_a"
        teacher_photos = teacher_root / "photos"
        teacher_photos.mkdir(parents=True)
        self._make_database(teacher_root / "scores.db", "scores", 3)
        (self.source / "teachers.json").write_text(
            '{"teachers": [], "usernames": {}, "settings": {}}',
            encoding="utf-8",
        )
        (self.photos / "fake-paper.jpg").write_bytes(b"fake-image")
        (teacher_photos / "fake-sheet.jpg").write_bytes(b"fake-sheet")
        self.backup = create_backup(
            self.source,
            self.root / "server-backups",
            label="2026-11-11_030000",
            confirm_local_data=True,
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _make_database(self, path: Path, table: str, rows: int) -> None:
        conn = sqlite3.connect(path)
        try:
            conn.execute(
                f"CREATE TABLE {table}(id INTEGER PRIMARY KEY, value TEXT)"
            )
            conn.executemany(
                f"INSERT INTO {table}(value) VALUES(?)",
                [(f"row-{index}",) for index in range(rows)],
            )
            conn.commit()
        finally:
            conn.close()

    def test_extract_rejects_directory_traversal(self) -> None:
        archive = self.root / "unsafe.tar.gz"
        with tarfile.open(archive, "w:gz") as handle:
            payload = b"should-not-escape"
            info = tarfile.TarInfo("../outside.txt")
            info.size = len(payload)
            handle.addfile(info, io.BytesIO(payload))
        with self.assertRaises(RuntimeError):
            offsite_backup._safe_extract(archive, self.root / "extract")
        self.assertFalse((self.root / "outside.txt").exists())

    def test_extract_rejects_symbolic_link(self) -> None:
        archive = self.root / "symlink.tar.gz"
        with tarfile.open(archive, "w:gz") as handle:
            info = tarfile.TarInfo("backup/link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            handle.addfile(info)
        with self.assertRaises(RuntimeError):
            offsite_backup._safe_extract(archive, self.root / "extract-link")

    def test_verify_backup_rejects_tampered_database(self) -> None:
        conn = sqlite3.connect(self.backup / "scores.db")
        try:
            conn.execute("INSERT INTO students(value) VALUES('tampered')")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(RuntimeError):
            offsite_backup._verify_backup(self.backup)

    def test_upload_reads_back_and_compares_sha256(self) -> None:
        stored: dict[str, bytes] = {}

        def fake_request(
            method: str,
            object_key: str,
            *,
            body: bytes = b"",
        ):
            if method == "PUT":
                stored[object_key] = body
                return SimpleNamespace(content=b"")
            if method == "GET":
                return SimpleNamespace(content=stored[object_key])
            raise AssertionError(method)

        env = {
            "OFFSITE_S3_ENDPOINT": "https://example.invalid",
            "OFFSITE_S3_BUCKET": "backup-bucket",
            "OFFSITE_S3_REGION": "test-region",
            "OFFSITE_S3_ACCESS_KEY": "fake-access",
            "OFFSITE_S3_SECRET_KEY": "fake-secret",
            "OFFSITE_S3_PREFIX": "zhipu",
        }
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(offsite_backup, "_request", side_effect=fake_request),
        ):
            key = offsite_backup.upload(self.root / "server-backups")
        self.assertTrue(key.startswith("zhipu/2026-11-11_030000_"))
        self.assertEqual(len(stored), 1)
        self.assertTrue(next(iter(stored.values())).startswith(b"\x1f\x8b"))

    def test_upload_fails_when_readback_sha256_differs(self) -> None:
        def fake_request(
            method: str,
            object_key: str,
            *,
            body: bytes = b"",
        ):
            if method == "PUT":
                return SimpleNamespace(content=b"")
            return SimpleNamespace(content=b"different-content")

        env = {
            "OFFSITE_S3_ENDPOINT": "https://example.invalid",
            "OFFSITE_S3_BUCKET": "backup-bucket",
            "OFFSITE_S3_REGION": "test-region",
            "OFFSITE_S3_ACCESS_KEY": "fake-access",
            "OFFSITE_S3_SECRET_KEY": "fake-secret",
        }
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(offsite_backup, "_request", side_effect=fake_request),
        ):
            with self.assertRaises(RuntimeError):
                offsite_backup.upload(self.root / "server-backups")

    def test_download_safely_extracts_and_verifies_counts(self) -> None:
        archive = self.root / "manual-backup.tar.gz"
        offsite_backup._build_archive(self.backup, archive)
        payload = archive.read_bytes()
        output = self.root / "restore-download"
        with patch.object(
            offsite_backup,
            "_request",
            return_value=SimpleNamespace(content=payload),
        ):
            downloaded = offsite_backup.download("fake-key", output)
        self.assertEqual(downloaded, output.resolve() / "backup.tar.gz")
        restored = output / "restored" / self.backup.name
        self.assertTrue((restored / "manifest.json").is_file())
        verification = offsite_backup._verify_backup(restored)
        self.assertEqual(verification["databases"]["scores.db"]["students"], 2)
        self.assertEqual(
            verification["databases"]["platform.db"]["audit_logs"], 1
        )
        self.assertEqual(
            verification["databases"]["teachers/teacher_a/scores.db"]["scores"],
            3,
        )
        self.assertEqual(verification["photos"]["file_count"], 2)


if __name__ == "__main__":
    unittest.main()
