from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import secrets
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlite_factory import sqlite_connection
from tools.local_backup import (
    _copy_photos,
    _photo_roots,
    database_relpaths,
    photos_summary,
)

TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Wl2nXsAAAAASUVORK5CYII="
)
FILE_FIELDS = {
    "exams": ("paper",),
    "scores": ("paper", "sheet"),
}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _open_read_only(path: Path) -> sqlite3.Connection:
    if not path.is_file():
        raise FileNotFoundError(path)
    return sqlite_connection(path, read_only=True, timeout=15)


def _quote_identifier(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def _table_counts(path: Path) -> dict[str, int]:
    conn = _open_read_only(path)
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
                    f"SELECT COUNT(*) FROM {_quote_identifier(table)}"
                ).fetchone()[0]
            )
            for table in tables
        }
    finally:
        conn.close()


def _integrity_check(path: Path) -> str:
    conn = _open_read_only(path)
    try:
        row = conn.execute("PRAGMA integrity_check").fetchone()
        return str(row[0] if row else "unknown")
    finally:
        conn.close()


def _journal_mode(path: Path) -> str:
    conn = _open_read_only(path)
    try:
        row = conn.execute("PRAGMA journal_mode").fetchone()
        return str(row[0] if row else "unknown")
    finally:
        conn.close()


def _json_summary(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {"exists": False}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return {"exists": True, "valid": False, "error": type(exc).__name__}
    if not isinstance(payload, dict):
        return {"exists": True, "valid": False, "error": "not_object"}
    summary: dict[str, Any] = {
        "exists": True,
        "valid": True,
        "sha256": _sha256(path),
        "keys": sorted(str(key) for key in payload),
    }
    for key in ("teachers", "usernames", "settings"):
        value = payload.get(key)
        if isinstance(value, (list, dict)):
            summary[f"{key}_count"] = len(value)
    return summary


def _split_file_refs(value: Any) -> list[str]:
    return [part.strip() for part in str(value or "").split("|") if part.strip()]


def _safe_basename(value: str) -> str | None:
    name = str(value or "").strip()
    if (
        not name
        or name in (".", "..")
        or "\x00" in name
        or "/" in name
        or "\\" in name
        or Path(name).name != name
    ):
        return None
    return name


def _photo_aggregate(root: Path) -> dict[str, Any]:
    return photos_summary(root)


def _scan_file_refs(root: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "references": 0,
        "unique_references": 0,
        "invalid_references": 0,
        "missing_files": 0,
        "missing_hashes": [],
        "unreferenced_files": 0,
    }
    referenced: set[tuple[str, str]] = set()
    missing_hashes: set[str] = set()
    database_names = database_relpaths(root)
    for database_name in database_names:
        db_path = root.joinpath(*database_name.split("/"))
        photos_dir = db_path.parent / "photos"
        conn = _open_read_only(db_path)
        try:
            for table, fields in FILE_FIELDS.items():
                table_exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (table,),
                ).fetchone()
                if not table_exists:
                    continue
                columns = {
                    str(row[1])
                    for row in conn.execute(
                        f"PRAGMA table_info({_quote_identifier(table)})"
                    )
                }
                for field in fields:
                    if field not in columns:
                        continue
                    rows = conn.execute(
                        f"""SELECT {_quote_identifier(field)}
                            FROM {_quote_identifier(table)}
                            WHERE {_quote_identifier(field)} IS NOT NULL
                              AND TRIM({_quote_identifier(field)}) <> ''"""
                    )
                    for row in rows:
                        for raw_name in _split_file_refs(row[0]):
                            result["references"] += 1
                            name = _safe_basename(raw_name)
                            if name is None:
                                result["invalid_references"] += 1
                                continue
                            referenced.add((database_name, name))
                            if not (photos_dir / name).is_file():
                                result["missing_files"] += 1
                                missing_hashes.add(
                                    hashlib.sha256(name.encode("utf-8")).hexdigest()
                                )
        finally:
            conn.close()

    all_photo_names: set[tuple[str, str]] = set()
    for photos_dir in _photo_roots(root):
        teacher_dir = photos_dir.parent
        database_name = (
            "scores.db"
            if photos_dir == root / "photos"
            else f"teachers/{teacher_dir.name}/scores.db"
        )
        all_photo_names.update(
            (database_name, path.name)
            for path in photos_dir.rglob("*")
            if path.is_file()
        )
    result["unique_references"] = len(referenced)
    result["missing_hashes"] = sorted(missing_hashes)
    result["unreferenced_files"] = len(all_photo_names - referenced)
    return result


def _inventory(root: Path) -> dict[str, Any]:
    result: dict[str, Any] = {
        "root": str(root),
        "databases": {},
        "teachers_json": _json_summary(root / "teachers.json"),
        "photos": _photo_aggregate(root),
        "file_references": _scan_file_refs(root),
        "missing_required_files": [],
    }
    for name in database_relpaths(root):
        path = root.joinpath(*name.split("/"))
        if not path.is_file():
            result["missing_required_files"].append(name)
            continue
        result["databases"][name] = {
            "sha256": _sha256(path),
            "journal_mode": _journal_mode(path),
            "integrity_check": _integrity_check(path),
            "tables": _table_counts(path),
        }
    for required in ("scores.db", "platform.db"):
        if required not in result["databases"]:
            result["missing_required_files"].append(required)
    if not (root / "teachers.json").is_file():
        result["missing_required_files"].append("teachers.json")

    refs = result["file_references"]
    result["status"] = (
        "PASS"
        if not result["missing_required_files"]
        and refs["invalid_references"] == 0
        and refs["missing_files"] == 0
        and all(
            item["integrity_check"] == "ok"
            for item in result["databases"].values()
        )
        else "FAIL"
    )
    return result


def _seed_fake(root: Path) -> None:
    if root.exists() and any(root.iterdir()):
        raise RuntimeError(f"假数据目录不是空的，拒绝覆盖：{root}")
    root.mkdir(parents=True, exist_ok=True)
    from miniapp_api.demo_seed import seed

    seed(
        root,
        teacher_password=secrets.token_urlsafe(18),
        student_password=secrets.token_urlsafe(18),
    )
    photos = root / "photos"
    photos.mkdir(parents=True, exist_ok=True)
    (photos / "fake_exam_paper.png").write_bytes(TINY_PNG)
    (photos / "fake_sheet_a.png").write_bytes(TINY_PNG)
    (photos / "fake_sheet_b.png").write_bytes(TINY_PNG)

    db_path = root / "scores.db"
    conn = sqlite_connection(db_path, timeout=15)
    try:
        conn.execute(
            "UPDATE exams SET paper=? WHERE id=?",
            ("fake_exam_paper.png", 40),
        )
        conn.execute(
            "UPDATE scores SET paper=?, sheet=? WHERE id=?",
            ("fake_exam_paper.png", "fake_sheet_a.png", 50),
        )
        conn.execute(
            "UPDATE scores SET paper=?, sheet=? WHERE id=?",
            ("fake_exam_paper.png", "fake_sheet_b.png", 51),
        )
        conn.commit()
    finally:
        conn.close()
    (root / "rehearsal.marker").write_text("FAKE_DATA_ONLY\n", encoding="utf-8")


def _copy_database(source: Path, target: Path) -> None:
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


def _copy_root(source: Path, target: Path) -> None:
    if target.exists() and any(target.iterdir()):
        raise RuntimeError(f"目标目录不是空的，拒绝覆盖：{target}")
    target.mkdir(parents=True, exist_ok=True)
    for name in database_relpaths(source):
        path = source.joinpath(*name.split("/"))
        _copy_database(path, target.joinpath(*name.split("/")))
    teachers = source / "teachers.json"
    if teachers.is_file():
        shutil.copy2(teachers, target / "teachers.json")
    _copy_photos(source, target)
    marker = source / "rehearsal.marker"
    if marker.is_file():
        shutil.copy2(marker, target / "rehearsal.marker")


def _download_cloud(root: Path, slug: str) -> None:
    from cloud_store import (
        configure,
        download_object,
        list_storage_objects,
        normalize_slug,
    )

    url = os.environ.get("SUPABASE_URL", "").strip()
    key = (
        os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        or os.environ.get("SUPABASE_KEY", "").strip()
    )
    bucket = os.environ.get("SUPABASE_BUCKET", "student-files").strip()
    if not url or not key:
        raise RuntimeError("缺少 SUPABASE_URL 或服务端密钥环境变量")
    configure(url, key, bucket)

    root.mkdir(parents=True, exist_ok=True)
    safe_slug = normalize_slug(slug)
    db_object = (
        "database/scores.db"
        if safe_slug == "default"
        else f"database/{safe_slug}/scores.db"
    )
    photo_prefix = "photos" if safe_slug == "default" else f"photos/{safe_slug}"
    objects = {
        "scores.db": db_object,
        "teachers.json": "database/teachers.json",
        "platform.db": "database/platform.db",
    }
    for local_name, object_path in objects.items():
        data = download_object(object_path)
        if data is None:
            raise RuntimeError(f"云端对象不存在：{object_path}")
        (root / local_name).write_bytes(data)

    photo_root = root / "photos"
    photo_root.mkdir(parents=True, exist_ok=True)
    for item in list_storage_objects(photo_prefix):
        if not item.get("is_file"):
            continue
        object_path = str(item.get("object_path") or "").strip()
        name = _safe_basename(str(item.get("name") or ""))
        if not object_path or name is None:
            raise RuntimeError("云端照片对象名不合法")
        data = download_object(object_path)
        if data is None:
            raise RuntimeError(f"云端照片不存在：{object_path}")
        (photo_root / name).write_bytes(data)


def _same_counts(left: dict[str, int], right: dict[str, int]) -> bool:
    return left == right


def _compare_inventories(source: dict[str, Any], target: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    database_names = set(source["databases"]) | set(target["databases"])
    for name in database_names:
        left = source["databases"].get(name, {}).get("tables", {})
        right = target["databases"].get(name, {}).get("tables", {})
        if not _same_counts(left, right):
            problems.append(f"{name} 表数量不一致")
    left_json = source.get("teachers_json", {})
    right_json = target.get("teachers_json", {})
    for key in ("teachers_count", "usernames_count"):
        if left_json.get(key) != right_json.get(key):
            problems.append(f"teachers.json {key} 不一致")
    left_photos = source.get("photos", {}).get("aggregate_sha256")
    right_photos = target.get("photos", {}).get("aggregate_sha256")
    if left_photos != right_photos:
        problems.append("photos 聚合哈希不一致")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(
        description="只读检查 SQLite/teachers.json/photos，并做假数据复制彩排"
    )
    parser.add_argument("--seed-fake", type=Path, help="生成全新的假数据目录")
    parser.add_argument("--source-root", type=Path, help="已有只读数据目录")
    parser.add_argument(
        "--download-cloud",
        type=Path,
        help="从 Supabase 只读下载到指定目录；不要在当前阶段运行",
    )
    parser.add_argument("--slug", default="default", help="云端老师标识，默认 default")
    parser.add_argument("--copy-to", type=Path, help="复制到新目录并逐表核对")
    parser.add_argument("--report", type=Path, help="把 JSON 报告写到文件")
    parser.add_argument(
        "--confirm-fake-data",
        action="store_true",
        help="确认本地源目录是假数据，防止误扫正式数据",
    )
    parser.add_argument(
        "--confirm-read-only-cloud",
        action="store_true",
        help="确认只读下载云端对象，不写入、不上传、不删除",
    )
    args = parser.parse_args()

    modes = [
        bool(args.seed_fake),
        bool(args.source_root),
        bool(args.download_cloud),
    ]
    if sum(modes) != 1:
        parser.error("--seed-fake、--source-root、--download-cloud 只能选一个")

    if args.seed_fake:
        source = args.seed_fake.resolve()
        _seed_fake(source)
        source_kind = "fake_seed"
    elif args.download_cloud:
        if not args.confirm_read_only_cloud:
            parser.error("云端下载必须显式加 --confirm-read-only-cloud")
        source = args.download_cloud.resolve()
        _download_cloud(source, args.slug)
        source_kind = "supabase_read_only"
    else:
        source = args.source_root.resolve()
        source_kind = "local_read_only"
        if not args.confirm_fake_data and not (source / "rehearsal.marker").is_file():
            parser.error(
                "本地源目录没有 rehearsal.marker；如确认是假数据，请加 --confirm-fake-data"
            )

    source_inventory = _inventory(source)
    report: dict[str, Any] = {
        "mode": source_kind,
        "source": source_inventory,
        "copy_rehearsal": None,
        "status": source_inventory["status"],
        "notes": [
            "报告只输出表数量、文件数量、聚合哈希和缺失文件哈希。",
            "不输出学生姓名、分数、账号密码或原始文件名。",
        ],
    }

    if args.copy_to:
        target = args.copy_to.resolve()
        _copy_root(source, target)
        target_inventory = _inventory(target)
        problems = _compare_inventories(source_inventory, target_inventory)
        report["copy_rehearsal"] = {
            "target": str(target),
            "inventory": target_inventory,
            "problems": problems,
            "status": "PASS" if not problems and target_inventory["status"] == "PASS" else "FAIL",
        }
        if report["copy_rehearsal"]["status"] != "PASS":
            report["status"] = "FAIL"

    text = json.dumps(report, ensure_ascii=False, indent=2)
    print(text)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text + "\n", encoding="utf-8")
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
