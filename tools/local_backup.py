"""服务器本地主库备份。

数据库必须用 SQLite backup() 在线快照，不能直接复制正在写入的 .db 文件。
备份只写目标目录，不删除源目录，也不访问 Supabase。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlite_factory import sqlite_connection


REQUIRED_DATABASES = ("scores.db", "platform.db")
AUTO_BACKUP_FORMAT = "%Y-%m-%d_%H%M%S"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _quote(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def database_relpaths(source_root: str | Path) -> list[str]:
    """列出 default 库、平台库和每位老师自己的 scores.db。"""
    root = Path(source_root)
    paths: list[str] = []
    for name in REQUIRED_DATABASES:
        candidate = root / name
        if candidate.is_symlink():
            raise RuntimeError(f"数据库不能是符号链接：{name}")
        if candidate.is_file():
            paths.append(name)

    teachers = root / "teachers"
    if teachers.is_symlink():
        raise RuntimeError("teachers 目录不能是符号链接")
    if teachers.is_dir():
        for teacher_dir in sorted(teachers.iterdir(), key=lambda item: item.name):
            if teacher_dir.is_symlink():
                raise RuntimeError(f"老师目录不能是符号链接：{teacher_dir.name}")
            if not teacher_dir.is_dir():
                continue
            candidate = teacher_dir / "scores.db"
            if candidate.is_symlink():
                raise RuntimeError(
                    f"老师数据库不能是符号链接：{teacher_dir.name}/scores.db"
                )
            if candidate.is_file():
                paths.append(f"teachers/{teacher_dir.name}/scores.db")
    return paths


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
        return {
            table: int(
                conn.execute(
                    f"SELECT COUNT(*) FROM {_quote(table)}"
                ).fetchone()[0]
            )
            for table in tables
        }
    finally:
        conn.close()


def _snapshot_database(source: Path, target: Path) -> None:
    """使用 SQLite 在线备份 API，确保 WAL 中的数据也进入快照。"""
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite_connection(source, read_only=True, timeout=15, row_factory=None)
    try:
        dst = sqlite_connection(target, timeout=15, row_factory=None)
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()


def _photo_roots(root: Path) -> list[Path]:
    roots: list[Path] = []
    default_photos = root / "photos"
    if default_photos.is_symlink():
        raise RuntimeError("photos 目录不能是符号链接")
    if default_photos.is_dir():
        roots.append(default_photos)

    teachers = root / "teachers"
    if teachers.is_symlink():
        raise RuntimeError("teachers 目录不能是符号链接")
    if teachers.is_dir():
        for teacher_dir in sorted(teachers.iterdir(), key=lambda item: item.name):
            if teacher_dir.is_symlink():
                raise RuntimeError(f"老师目录不能是符号链接：{teacher_dir.name}")
            photos = teacher_dir / "photos"
            if photos.is_symlink():
                raise RuntimeError(
                    f"老师照片目录不能是符号链接：{teacher_dir.name}/photos"
                )
            if photos.is_dir():
                roots.append(photos)
    return roots


def photos_summary(root: Path) -> dict[str, Any]:
    root = Path(root)
    files: list[Path] = []
    for photos in _photo_roots(root):
        for path in sorted(photos.rglob("*")):
            if path.is_symlink():
                raise RuntimeError(
                    f"照片目录包含符号链接：{path.relative_to(root).as_posix()}"
                )
            if path.is_file():
                files.append(path)
    aggregate = hashlib.sha256()
    for path in files:
        aggregate.update(path.relative_to(root).as_posix().encode("utf-8"))
        aggregate.update(b"\0")
        aggregate.update(_sha256(path).encode("ascii"))
        aggregate.update(b"\n")
    return {
        "file_count": len(files),
        "bytes": sum(path.stat().st_size for path in files),
        "aggregate_sha256": aggregate.hexdigest(),
    }


def _copy_photos(source: Path, destination: Path) -> None:
    for source_photos in _photo_roots(source):
        target_photos = destination.joinpath(
            *source_photos.relative_to(source).parts
        )
        target_photos.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source_photos, target_photos)


def create_backup(
    source_root: str | Path,
    backup_root: str | Path,
    *,
    label: str | None = None,
    confirm_local_data: bool = False,
) -> Path:
    source = Path(source_root).resolve()
    if not source.is_dir():
        raise FileNotFoundError(f"源目录不存在：{source}")
    if not confirm_local_data:
        raise PermissionError("必须显式确认这是本地正式数据目录")

    databases = database_relpaths(source)
    missing = [
        name for name in REQUIRED_DATABASES if name not in databases
    ]
    if not (source / "teachers.json").is_file():
        missing.append("teachers.json")
    if missing:
        raise FileNotFoundError("缺少备份必需文件：" + "、".join(missing))

    stamp = label or datetime.now().strftime("%Y-%m-%d_%H%M%S")
    destination = Path(backup_root).resolve() / stamp
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError(f"备份目录不是空的，拒绝覆盖：{destination}")
    destination.mkdir(parents=True, exist_ok=True)

    database_manifest: dict[str, Any] = {}
    for relative_path in databases:
        target = destination.joinpath(*relative_path.split("/"))
        _snapshot_database(
            source.joinpath(*relative_path.split("/")),
            target,
        )
        database_manifest[relative_path] = {
            "sha256": _sha256(target),
            "tables": _table_counts(target),
        }

    shutil.copy2(source / "teachers.json", destination / "teachers.json")
    _copy_photos(source, destination)

    manifest = {
        "format_version": 2,
        "created_at": datetime.now().replace(microsecond=0).isoformat(),
        "source_root": str(source),
        "databases": database_manifest,
        "teachers_json": {
            "sha256": _sha256(destination / "teachers.json"),
        },
        "photos": photos_summary(destination),
    }
    (destination / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return destination


def _is_automatic_backup_name(name: str) -> bool:
    try:
        parsed = datetime.strptime(str(name), AUTO_BACKUP_FORMAT)
    except ValueError:
        return False
    return parsed.strftime(AUTO_BACKUP_FORMAT) == str(name)


def cleanup_expired_backups(
    backup_root: str | Path,
    *,
    retention_days: int = 30,
    now: datetime | None = None,
) -> list[Path]:
    """只删除按程序时间戳命名的旧备份，永不删除 manual_* 等人工目录。"""
    days = int(retention_days)
    if days < 1:
        raise ValueError("保留天数必须至少为 1")
    root = Path(backup_root).resolve()
    if not root.is_dir():
        return []
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    cutoff = reference - timedelta(days=days)
    removed: list[Path] = []
    for child in sorted(root.iterdir(), key=lambda item: item.name):
        if (
            not child.is_dir()
            or child.is_symlink()
            or not _is_automatic_backup_name(child.name)
        ):
            continue
        created = datetime.strptime(child.name, AUTO_BACKUP_FORMAT).replace(
            tzinfo=timezone.utc
        )
        if created >= cutoff:
            continue
        resolved = child.resolve()
        if resolved.parent != root:
            continue
        shutil.rmtree(resolved)
        removed.append(resolved)
    return removed


def main() -> int:
    parser = argparse.ArgumentParser(description="用 SQLite backup API 备份本地主库")
    parser.add_argument("--source-root", type=Path, default=Path("data"))
    parser.add_argument("--backup-root", type=Path, default=Path("server-backups"))
    parser.add_argument("--label", default="")
    parser.add_argument("--retention-days", type=int, default=30)
    parser.add_argument(
        "--cleanup",
        action="store_true",
        help="备份成功后清理超过保留期的自动备份；manual_* 永不清理",
    )
    parser.add_argument(
        "--confirm-local-data",
        action="store_true",
        help="确认源目录是正式本地数据目录，避免误备份到错误位置",
    )
    args = parser.parse_args()
    destination = create_backup(
        args.source_root,
        args.backup_root,
        label=args.label.strip() or None,
        confirm_local_data=args.confirm_local_data,
    )
    print(f"备份完成：{destination}")
    if args.cleanup:
        removed = cleanup_expired_backups(
            args.backup_root,
            retention_days=args.retention_days,
        )
        print(f"已清理过期自动备份：{len(removed)} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
