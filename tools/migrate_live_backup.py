"""Read-only Supabase export for moving the live site to local primary storage.

The exporter never uploads or deletes cloud objects. It writes the complete
current dataset into a new directory and emits a manifest that contains only
counts and hashes, not student content or media filenames.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import cloud_store
from sqlite_factory import sqlite_connection


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_name(value: str) -> str:
    return cloud_store.safe_media_name(value)


def _table_counts(path: Path) -> dict[str, int]:
    conn = sqlite_connection(path, read_only=True, row_factory=None)
    try:
        tables = [
            str(row[0])
            for row in conn.execute(
                """SELECT name FROM sqlite_master
                   WHERE type='table' AND name NOT LIKE 'sqlite_%'
                   ORDER BY name"""
            )
        ]
        counts: dict[str, int] = {}
        for table in tables:
            escaped = '"' + table.replace('"', '""') + '"'
            counts[table] = int(
                conn.execute(f"SELECT COUNT(*) FROM {escaped}").fetchone()[0]
            )
        integrity = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
        if integrity != "ok":
            raise RuntimeError(f"数据库完整性检查失败：{path.name}")
        return counts
    finally:
        conn.close()


def _download(remote_path: str, local_path: Path) -> None:
    data = cloud_store.download_object(remote_path)
    if data is None:
        raise RuntimeError(f"云端对象不存在：{remote_path}")
    local_path.parent.mkdir(parents=True, exist_ok=True)
    temp = local_path.with_suffix(local_path.suffix + ".download")
    temp.write_bytes(data)
    temp.replace(local_path)


def _list_tree(prefix: str) -> list[dict[str, Any]]:
    pending = [prefix.strip("/")]
    seen_dirs: set[str] = set()
    files: list[dict[str, Any]] = []
    while pending:
        current = pending.pop(0)
        if not current or current in seen_dirs:
            continue
        seen_dirs.add(current)
        for item in cloud_store.list_storage_objects(current):
            name = str(item.get("name") or "").strip()
            if not name:
                continue
            path = str(item.get("object_path") or "").strip().strip("/")
            if item.get("is_file"):
                files.append(item)
            elif path:
                pending.append(path)
    return files


def _load_secrets() -> dict[str, str]:
    env_values = {
        "SUPABASE_URL": os.environ.get("SUPABASE_URL", "").strip(),
        "SUPABASE_SERVICE_ROLE_KEY": (
            os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
            or os.environ.get("SUPABASE_KEY", "").strip()
        ),
        "SUPABASE_BUCKET": os.environ.get("SUPABASE_BUCKET", "").strip()
        or "student-files",
    }
    if env_values["SUPABASE_URL"] and env_values["SUPABASE_SERVICE_ROLE_KEY"]:
        return env_values
    path = PROJECT_ROOT / ".streamlit" / "secrets.toml"
    if not path.is_file():
        raise FileNotFoundError("缺少 Supabase 环境变量或 .streamlit/secrets.toml")
    with path.open("rb") as handle:
        raw = tomllib.load(handle)
    return {str(key): str(value) for key, value in raw.items()}


def _teacher_slugs(roster: dict[str, Any]) -> set[str]:
    slugs = {"default"}
    for item in roster.get("teachers", []):
        if not isinstance(item, dict):
            continue
        slug = cloud_store.normalize_slug(item.get("slug"))
        if slug:
            slugs.add(slug)
    return slugs


def _local_db_path(root: Path, slug: str) -> Path:
    if slug == "default":
        return root / "scores.db"
    return root / "teachers" / slug / "scores.db"


def _local_photos_dir(root: Path, slug: str) -> Path:
    if slug == "default":
        return root / "photos"
    return root / "teachers" / slug / "photos"


def main() -> int:
    parser = argparse.ArgumentParser(description="只读导出 Supabase 当前正式数据")
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--confirm-read-only-cloud", action="store_true")
    args = parser.parse_args()
    if not args.confirm_read_only_cloud:
        parser.error("必须显式确认只读云端导出")

    destination = args.destination.resolve()
    report_path = args.report.resolve()
    if destination.exists() and any(destination.iterdir()):
        raise RuntimeError(f"目标目录不是空的，拒绝覆盖：{destination}")
    destination.mkdir(parents=True, exist_ok=True)

    secrets = _load_secrets()
    cloud_store.configure(
        secrets.get("SUPABASE_URL", ""),
        secrets.get("SUPABASE_SERVICE_ROLE_KEY", "")
        or secrets.get("SUPABASE_KEY", ""),
        secrets.get("SUPABASE_BUCKET", "student-files"),
    )
    if not cloud_store.is_cloud():
        raise RuntimeError("Supabase 配置不完整")

    _download("database/teachers.json", destination / "teachers.json")
    _download("database/platform.db", destination / "platform.db")
    roster = json.loads((destination / "teachers.json").read_text(encoding="utf-8"))
    slugs = _teacher_slugs(roster)

    manifest: dict[str, Any] = {
        "mode": "supabase_read_only",
        "destination": str(destination),
        "teachers_json": {"sha256": _sha256(destination / "teachers.json")},
        "platform_db": {
            "sha256": _sha256(destination / "platform.db"),
            "tables": _table_counts(destination / "platform.db"),
        },
        "teacher_databases": {},
        "photos": {},
    }

    for slug in sorted(slugs):
        remote_path = (
            "database/scores.db"
            if slug == "default"
            else f"database/{slug}/scores.db"
        )
        local_path = _local_db_path(destination, slug)
        _download(remote_path, local_path)
        manifest["teacher_databases"][slug] = {
            "sha256": _sha256(local_path),
            "tables": _table_counts(local_path),
        }

    all_photos = _list_tree("photos")
    for item in all_photos:
        remote_path = str(item.get("object_path") or "").strip().strip("/")
        relative = remote_path[len("photos/") :] if remote_path.startswith("photos/") else remote_path
        parts = relative.split("/")
        if len(parts) == 1:
            slug = "default"
            name = parts[0]
        else:
            slug = cloud_store.normalize_slug(parts[0])
            name = parts[-1]
            if not slug:
                raise RuntimeError("照片目录标识不合法")
        safe = _safe_name(name)
        target = _local_photos_dir(destination, slug) / safe
        _download(remote_path, target)

    for slug in sorted(slugs):
        photos_dir = _local_photos_dir(destination, slug)
        files = sorted(path for path in photos_dir.rglob("*") if path.is_file()) if photos_dir.is_dir() else []
        digest = hashlib.sha256()
        for path in files:
            digest.update(path.relative_to(photos_dir).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(_sha256(path).encode("ascii"))
            digest.update(b"\n")
        manifest["photos"][slug] = {
            "file_count": len(files),
            "bytes": sum(path.stat().st_size for path in files),
            "aggregate_sha256": digest.hexdigest(),
        }

    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    summary = {
        "status": "PASS",
        "teacher_database_count": len(manifest["teacher_databases"]),
        "photo_file_count": sum(v["file_count"] for v in manifest["photos"].values()),
        "photo_bytes": sum(v["bytes"] for v in manifest["photos"].values()),
        "destination": str(destination),
        "report": str(report_path),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
