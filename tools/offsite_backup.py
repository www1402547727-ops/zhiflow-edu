"""上传服务器备份到 S3 兼容对象存储，并立即回读校验 SHA256。

凭据只从环境变量读取，不写入文件、日志或命令行：
  OFFSITE_S3_ENDPOINT / OFFSITE_S3_BUCKET / OFFSITE_S3_REGION
  OFFSITE_S3_ACCESS_KEY / OFFSITE_S3_SECRET_KEY / OFFSITE_S3_PREFIX
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit

import requests

from tools.local_backup import database_relpaths, photos_summary

MAX_ARCHIVE_BYTES = 2 * 1024 * 1024 * 1024
MAX_EXTRACTED_BYTES = 5 * 1024 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 200_000


def _env(name: str, *, required: bool = True) -> str:
    value = str(os.environ.get(name) or "").strip()
    if required and not value:
        raise RuntimeError(f"缺少环境变量 {name}")
    return value


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _signing_key(secret: str, day: str, region: str) -> bytes:
    key_date = hmac.new(
        ("AWS4" + secret).encode("utf-8"),
        day.encode("ascii"),
        hashlib.sha256,
    ).digest()
    key_region = hmac.new(
        key_date,
        region.encode("ascii"),
        hashlib.sha256,
    ).digest()
    key_service = hmac.new(
        key_region,
        b"s3",
        hashlib.sha256,
    ).digest()
    return hmac.new(key_service, b"aws4_request", hashlib.sha256).digest()


def _request(
    method: str,
    object_key: str,
    *,
    body: bytes = b"",
) -> requests.Response:
    endpoint = _env("OFFSITE_S3_ENDPOINT").rstrip("/")
    bucket = _env("OFFSITE_S3_BUCKET").strip("/")
    region = _env("OFFSITE_S3_REGION", required=False) or "us-east-1"
    access_key = _env("OFFSITE_S3_ACCESS_KEY")
    secret_key = _env("OFFSITE_S3_SECRET_KEY")
    parsed = urlsplit(endpoint)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise RuntimeError("OFFSITE_S3_ENDPOINT 必须是 http(s) 地址")
    base_path = parsed.path.rstrip("/")
    encoded_bucket = quote(bucket, safe="")
    encoded_key = "/".join(
        quote(part, safe="") for part in object_key.strip("/").split("/")
    )
    canonical_uri = f"{base_path}/{encoded_bucket}/{encoded_key}" or "/"
    url = f"{parsed.scheme}://{parsed.netloc}{canonical_uri}"
    now = datetime.now(timezone.utc)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = now.strftime("%Y%m%d")
    payload_hash = _sha256_bytes(body)
    headers = {
        "host": parsed.netloc,
        "x-amz-content-sha256": payload_hash,
        "x-amz-date": amz_date,
    }
    signed_headers = ";".join(sorted(headers))
    canonical_headers = "".join(
        f"{name}:{headers[name].strip()}\n" for name in sorted(headers)
    )
    canonical_request = "\n".join(
        [
            method,
            canonical_uri,
            "",
            canonical_headers,
            signed_headers,
            payload_hash,
        ]
    )
    scope = f"{day}/{region}/s3/aws4_request"
    string_to_sign = "\n".join(
        [
            "AWS4-HMAC-SHA256",
            amz_date,
            scope,
            _sha256_bytes(canonical_request.encode("utf-8")),
        ]
    )
    signature = hmac.new(
        _signing_key(secret_key, day, region),
        string_to_sign.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    headers["Authorization"] = (
        "AWS4-HMAC-SHA256 "
        f"Credential={access_key}/{scope}, "
        f"SignedHeaders={signed_headers}, Signature={signature}"
    )
    response = requests.request(
        method,
        url,
        data=body if body else None,
        headers=headers,
        timeout=120,
    )
    if response.status_code >= 300:
        raise RuntimeError(
            f"对象存储请求失败：HTTP {response.status_code}"
        )
    return response


def _newest_backup(root: Path) -> Path:
    candidates = [
        item
        for item in root.iterdir()
        if item.is_dir()
        and not item.is_symlink()
        and (item / "manifest.json").is_file()
    ]
    if not candidates:
        raise FileNotFoundError("没有找到含 manifest.json 的备份目录")
    return max(candidates, key=lambda item: item.stat().st_mtime)


def _build_archive(backup: Path, target: Path) -> None:
    with tarfile.open(target, "w:gz") as archive:
        archive.add(backup, arcname=backup.name)


def _quote_identifier(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def _table_counts(path: Path) -> dict[str, int]:
    uri = f"file:{path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=15)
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


def _safe_database_relpath(value: str) -> str:
    text = str(value or "")
    parts = text.split("/")
    if (
        not text
        or text.startswith("/")
        or "\\" in text
        or "\x00" in text
        or any(part in {"", ".", ".."} for part in parts)
        or text == "platform.db"
    ):
        if text == "platform.db":
            return text
        raise RuntimeError("备份 manifest 包含非法数据库路径")
    if text == "scores.db":
        return text
    if len(parts) == 3 and parts[0] == "teachers" and parts[2] == "scores.db":
        return text
    raise RuntimeError("备份 manifest 包含不支持的数据库路径")


def _verify_backup(root: Path) -> dict[str, object]:
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise RuntimeError("备份缺少 manifest.json")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError("备份 manifest.json 无法解析") from exc
    if not isinstance(manifest, dict):
        raise RuntimeError("备份 manifest.json 格式不正确")
    databases = manifest.get("databases")
    if not isinstance(databases, dict) or not databases:
        raise RuntimeError("备份 manifest 没有数据库校验信息")
    counts: dict[str, dict[str, int]] = {}
    expected_names = {
        _safe_database_relpath(str(name)) for name in databases.keys()
    }
    actual_names = set(database_relpaths(root))
    if actual_names != expected_names:
        raise RuntimeError("备份 manifest 的数据库清单与实际文件不一致")
    for name in sorted(expected_names):
        expected = databases[name]
        path = root.joinpath(*name.split("/"))
        if not path.is_file() or path.is_symlink():
            raise RuntimeError(f"备份缺少数据库：{name}")
        if not isinstance(expected, dict):
            raise RuntimeError(f"数据库校验信息不完整：{name}")
        if not hmac.compare_digest(
            _sha256_file(path),
            str(expected.get("sha256") or ""),
        ):
            raise RuntimeError(f"数据库 SHA256 不一致：{name}")
        uri = f"file:{path.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=15)
        try:
            integrity = conn.execute("PRAGMA quick_check").fetchone()
        finally:
            conn.close()
        if not integrity or str(integrity[0]).lower() != "ok":
            raise RuntimeError(f"数据库完整性检查失败：{name}")
        actual_tables = _table_counts(path)
        expected_tables = expected.get("tables")
        if not isinstance(expected_tables, dict):
            raise RuntimeError(f"数据库表数量校验缺失：{name}")
        expected_counts = {
            str(key): int(value) for key, value in expected_tables.items()
        }
        if actual_tables != expected_counts:
            raise RuntimeError(f"数据库逐表数量不一致：{name}")
        counts[name] = actual_tables
    teachers_expected = manifest.get("teachers_json")
    if not isinstance(teachers_expected, dict):
        raise RuntimeError("备份 manifest 缺少 teachers.json 校验信息")
    teachers_path = root / "teachers.json"
    if (
        not teachers_path.is_file()
        or teachers_path.is_symlink()
        or not hmac.compare_digest(
            _sha256_file(teachers_path),
            str(teachers_expected.get("sha256") or ""),
        )
    ):
        raise RuntimeError("teachers.json 校验失败")
    photos_expected = manifest.get("photos")
    if not isinstance(photos_expected, dict):
        raise RuntimeError("备份 manifest 缺少照片目录校验信息")
    try:
        actual_photos = photos_summary(root)
    except Exception as exc:
        raise RuntimeError(f"照片目录校验失败：{exc}") from exc
    for key in ("file_count", "bytes", "aggregate_sha256"):
        if actual_photos.get(key) != photos_expected.get(key):
            raise RuntimeError(f"照片目录校验失败：{key}")
    return {
        "created_at": str(manifest.get("created_at") or ""),
        "databases": counts,
        "photos": actual_photos,
        "teachers_json_sha256": str(teachers_expected.get("sha256") or ""),
    }


def _safe_extract(archive_path: Path, output: Path) -> Path:
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError(f"输出目录不是空的，拒绝覆盖：{output}")
    extracted_bytes = 0
    with tarfile.open(archive_path, "r:gz") as archive:
        members = archive.getmembers()
        if len(members) > MAX_ARCHIVE_MEMBERS:
            raise RuntimeError("备份压缩包文件数量异常")
        for member in members:
            name = str(member.name or "")
            if (
                not name
                or name.startswith(("/", "\\"))
                or "\\" in name
                or "\x00" in name
                or (len(name) > 1 and name[1] == ":")
            ):
                raise RuntimeError("备份压缩包包含非法路径")
            parts = Path(name).parts
            if any(part in {"", ".", ".."} for part in parts):
                raise RuntimeError("备份压缩包包含目录穿越路径")
            if member.issym() or member.islnk():
                raise RuntimeError("备份压缩包包含链接文件")
            if not (member.isfile() or member.isdir()):
                raise RuntimeError("备份压缩包包含不支持的文件类型")
            target = (output / name).resolve()
            if target != output and output not in target.parents:
                raise RuntimeError("备份压缩包路径越界")
            extracted_bytes += int(member.size)
            if extracted_bytes > MAX_EXTRACTED_BYTES:
                raise RuntimeError("备份解压后体积异常")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise RuntimeError("备份压缩包文件无法读取")
            with source, target.open("wb") as handle:
                shutil.copyfileobj(source, handle)
    if (output / "manifest.json").is_file():
        return output
    candidates = [
        child
        for child in output.iterdir()
        if child.is_dir()
        and not child.is_symlink()
        and (child / "manifest.json").is_file()
    ]
    if len(candidates) != 1:
        raise RuntimeError("备份压缩包中没有唯一可识别的备份目录")
    return candidates[0]


def upload(backup_root: Path) -> str:
    response = None
    backup = _newest_backup(backup_root)
    verification = _verify_backup(backup)
    prefix = _env("OFFSITE_S3_PREFIX", required=False).strip("/")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive_name = f"{backup.name}_{stamp}.tar.gz"
    key = "/".join(item for item in (prefix, archive_name) if item)
    with tempfile.TemporaryDirectory(prefix="zhipu-offsite-") as temporary:
        archive_path = Path(temporary) / archive_name
        _build_archive(backup, archive_path)
        payload = archive_path.read_bytes()
        local_hash = _sha256_bytes(payload)
        _request("PUT", key, body=payload)
        response = _request("GET", key)
        remote_hash = _sha256_bytes(response.content)
        if not hmac.compare_digest(local_hash, remote_hash):
            raise RuntimeError("对象存储回读校验失败：SHA256 不一致")
    print(f"异地上传并回读校验通过：{key}")
    print(f"大小：{len(payload)} bytes")
    print(f"SHA256：{local_hash}")
    print(
        "备份内容："
        + "，".join(
            f"{name} {sum(tables.values())} 行"
            for name, tables in verification["databases"].items()
        )
    )
    return key


def download(key: str, output: Path) -> Path:
    response = _request("GET", key)
    if len(response.content) > MAX_ARCHIVE_BYTES:
        raise RuntimeError("备份压缩包超过允许大小")
    target = output.resolve()
    if target.exists() and any(target.iterdir()):
        raise FileExistsError(f"输出目录不是空的，拒绝覆盖：{target}")
    target.mkdir(parents=True, exist_ok=True)
    archive = target / "backup.tar.gz"
    archive.write_bytes(response.content)
    try:
        backup_root = _safe_extract(archive, target / "restored")
        verification = _verify_backup(backup_root)
    except Exception:
        shutil.rmtree(target, ignore_errors=True)
        raise
    print(f"下载完成：{archive}")
    print(f"大小：{len(response.content)} bytes")
    print(f"SHA256：{_sha256_bytes(response.content)}")
    print(f"安全解压目录：{backup_root}")
    print(
        "恢复校验通过："
        + "，".join(
            f"{name} {sum(tables.values())} 行"
            for name, tables in verification["databases"].items()
        )
        + f"，照片 {verification['photos']['file_count']} 个"
    )
    return archive


def main() -> int:
    parser = argparse.ArgumentParser(description="S3 兼容异地备份")
    subparsers = parser.add_subparsers(dest="command", required=True)
    upload_parser = subparsers.add_parser("upload")
    upload_parser.add_argument("--backup-root", type=Path, required=True)
    download_parser = subparsers.add_parser("download")
    download_parser.add_argument("--key", required=True)
    download_parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "upload":
        upload(args.backup_root.resolve())
    else:
        download(args.key, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
