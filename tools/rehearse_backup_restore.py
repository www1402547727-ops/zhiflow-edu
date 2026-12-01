from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlite_factory import sqlite_connection
from tools.local_backup import _copy_photos, database_relpaths, photos_summary


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _open_ro(path: Path) -> sqlite3.Connection:
    return sqlite_connection(path, read_only=True, timeout=15)


def _quote(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def _db_summary(path: Path) -> dict[str, Any]:
    conn = _open_ro(path)
    try:
        tables = [
            str(row[0])
            for row in conn.execute(
                """SELECT name FROM sqlite_master
                   WHERE type='table' AND name NOT LIKE 'sqlite_%'
                   ORDER BY name"""
            )
        ]
        counts = {
            table: int(
                conn.execute(
                    f"SELECT COUNT(*) FROM {_quote(table)}"
                ).fetchone()[0]
            )
            for table in tables
        }
        integrity = str(
            conn.execute("PRAGMA integrity_check").fetchone()[0]
        )
        return {
            "sha256": _sha256(path),
            "integrity_check": integrity,
            "tables": counts,
        }
    finally:
        conn.close()


def _json_summary(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("teachers.json 不是对象")
    return {
        "sha256": _sha256(path),
        "teachers_count": len(payload.get("teachers") or []),
        "usernames_count": len(payload.get("usernames") or {}),
        "settings_count": len(payload.get("settings") or {}),
    }


def _photos_summary(root: Path) -> dict[str, Any]:
    return photos_summary(root)


def _snapshot_database(source: Path, target: Path) -> None:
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


def _inventory(root: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "root": str(root),
        "databases": {},
        "teachers_json": _json_summary(root / "teachers.json"),
        "photos": _photos_summary(root),
        "missing": [],
    }
    for name in database_relpaths(root):
        path = root.joinpath(*name.split("/"))
        if path.is_file():
            result["databases"][name] = _db_summary(path)
        else:
            result["missing"].append(name)
    for required in ("scores.db", "platform.db"):
        if required not in result["databases"]:
            result["missing"].append(required)
    if not (root / "teachers.json").is_file():
        result["missing"].append("teachers.json")
    result["status"] = (
        "PASS"
        if not result["missing"]
        and all(
            item["integrity_check"] == "ok"
            for item in result["databases"].values()
        )
        else "FAIL"
    )
    return result


def _make_backup(source: Path, backup: Path) -> None:
    if backup.exists() and any(backup.iterdir()):
        raise RuntimeError(f"备份目录不是空的，拒绝覆盖：{backup}")
    backup.mkdir(parents=True, exist_ok=True)
    for name in database_relpaths(source):
        _snapshot_database(
            source.joinpath(*name.split("/")),
            backup.joinpath(*name.split("/")),
        )
    shutil.copy2(source / "teachers.json", backup / "teachers.json")
    _copy_photos(source, backup)


def _make_restore(backup: Path, restore: Path) -> None:
    if restore.exists() and any(restore.iterdir()):
        raise RuntimeError(f"恢复目录不是空的，拒绝覆盖：{restore}")
    restore.mkdir(parents=True, exist_ok=True)
    for name in database_relpaths(backup):
        target = restore.joinpath(*name.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backup.joinpath(*name.split("/")), target)
    shutil.copy2(backup / "teachers.json", restore / "teachers.json")
    _copy_photos(backup, restore)


def _counts_equal(left: dict[str, Any], right: dict[str, Any]) -> bool:
    database_names = set(left["databases"]) | set(right["databases"])
    for name in database_names:
        if left["databases"].get(name, {}).get("tables") != right["databases"].get(
            name, {}
        ).get("tables"):
            return False
    for key in ("teachers_count", "usernames_count", "settings_count"):
        if left["teachers_json"].get(key) != right["teachers_json"].get(key):
            return False
    return left["photos"].get("aggregate_sha256") == right["photos"].get(
        "aggregate_sha256"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="用假数据演练 SQLite 备份和恢复")
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--backup-root", type=Path, required=True)
    parser.add_argument("--restore-root", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    parser.add_argument(
        "--confirm-fake-data",
        action="store_true",
        help="确认源目录是假数据，防止误备份正式数据",
    )
    args = parser.parse_args()

    source = args.source_root.resolve()
    if not (source / "rehearsal.marker").is_file() and not args.confirm_fake_data:
        parser.error("源目录不是演练标记目录；如确认是假数据，请加 --confirm-fake-data")

    source_inventory = _inventory(source)
    if source_inventory["status"] != "PASS":
        print(json.dumps({"status": "FAIL", "stage": "source", "source": source_inventory}, ensure_ascii=False, indent=2))
        return 1

    backup = args.backup_root.resolve()
    restore = args.restore_root.resolve()
    _make_backup(source, backup)
    _make_restore(backup, restore)
    backup_inventory = _inventory(backup)
    restore_inventory = _inventory(restore)

    problems: list[str] = []
    if backup_inventory["status"] != "PASS":
        problems.append("备份完整性检查失败")
    if restore_inventory["status"] != "PASS":
        problems.append("恢复完整性检查失败")
    if not _counts_equal(source_inventory, backup_inventory):
        problems.append("源数据与备份的数量或照片哈希不一致")
    if not _counts_equal(source_inventory, restore_inventory):
        problems.append("源数据与恢复目录的数量或照片哈希不一致")

    report = {
        "status": "PASS" if not problems else "FAIL",
        "source": source_inventory,
        "backup": backup_inventory,
        "restore": restore_inventory,
        "problems": problems,
        "backup_policy": {
            "database_method": "sqlite3.Connection.backup（不是直接复制 db 文件）",
            "includes": [
                "scores.db",
                "teachers/<slug>/scores.db",
                "platform.db",
                "teachers.json",
                "photos/",
                "teachers/<slug>/photos/",
            ],
            "sensitive_output": "只输出数量、哈希和完整性结果，不输出学生内容",
        },
    }
    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + "\n", encoding="utf-8")
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
