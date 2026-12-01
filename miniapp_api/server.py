from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlite_factory import sqlite_connection


STATUS_PENDING = "待上课"
STATUS_DONE = "已上课"
STATUS_LEAVE = "请假"
STATUS_CANCEL = "取消"
STATUS_MOVED = "调课"
VALID_STATUSES = {STATUS_PENDING, STATUS_DONE, STATUS_LEAVE, STATUS_CANCEL}
TARGET_CLASS = "班级"
TARGET_ONE = "一对一"
VALID_TARGETS = {TARGET_CLASS, TARGET_ONE}
SCORE_STATUSES = {"未录入", "已录入", "缺考"}
WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
TOKEN_TTL_SECONDS = 7 * 24 * 60 * 60
WECHAT_BIND_TTL_SECONDS = 10 * 60
WECHAT_SELECT_TTL_SECONDS = 10 * 60
GUARDIAN_INVITE_TTL_HOURS = 72
GUARDIAN_BIND_WINDOW_SECONDS = 15 * 60
GUARDIAN_BIND_MAX_FAILURES = 10
DEMO_RATE_WINDOW_SECONDS = 10 * 60
DEMO_RATE_MAX_REQUESTS = 10
DEMO_RATE_MAX_TRACKED_CLIENTS = 2048
TEACHER_REGISTER_RATE_WINDOW_SECONDS = 60 * 60
TEACHER_REGISTER_RATE_MAX_REQUESTS = 5
TEACHER_REGISTER_RATE_MAX_TRACKED_CLIENTS = 2048
MAX_BODY_BYTES = 1024 * 1024
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


def _positive_env_int(name: str, default: int) -> int:
    try:
        value = int(str(os.environ.get(name) or "").strip())
    except (TypeError, ValueError):
        return int(default)
    return value if value > 0 else int(default)


MAX_TEACHER_STORAGE_BYTES = _positive_env_int(
    "TEACHER_STORAGE_LIMIT_BYTES",
    250 * 1024 * 1024,
)
UPLOAD_QUOTA_LOCK = threading.Lock()
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_LOCK_SECONDS = 10 * 60
LOGIN_MAX_FAILURES = 5
RESERVED_USERNAMES = frozenset({"admin", "root", "platform", "administrator"})
UPLOAD_SUFFIXES = {".jpg", ".jpeg", ".png", ".pdf"}
GUARDIAN_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class APIError(Exception):
    def __init__(self, status: int, message: str, code: str = "request_error"):
        super().__init__(message)
        self.status = int(status)
        self.message = str(message)
        self.code = str(code)


@dataclass(frozen=True)
class APIContext:
    db_path: Path
    token_secret: bytes
    data_root: Path | None = None
    platform_db_path: Path | None = None
    roster_path: Path | None = None
    wechat_appid: str | None = None
    wechat_appsecret: str | None = None


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(password: str, iterations: int = 260000) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", str(password).encode("utf-8"), salt, int(iterations)
    )
    return f"pbkdf2_sha256${int(iterations)}${_b64encode(salt)}${_b64encode(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt_text, digest_text = str(encoded).split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            str(password).encode("utf-8"),
            _b64decode(salt_text),
            int(iterations),
        )
        return hmac.compare_digest(digest, _b64decode(digest_text))
    except Exception:
        return False


def issue_token(user: dict[str, Any], secret: bytes) -> str:
    payload = {
        "sub": int(user["id"]),
        "username": str(user["username"]),
        "role": str(user["role"]),
        "student_id": user.get("student_id"),
        "exp": int(time.time()) + TOKEN_TTL_SECONDS,
    }
    if user.get("login_method"):
        payload["login_method"] = str(user["login_method"])
    if user.get("demo_mode"):
        payload["demo_mode"] = True
    body = _b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    signature = _b64encode(
        hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest()
    )
    return f"{body}.{signature}"


def read_token(token: str, secret: bytes) -> dict[str, Any]:
    try:
        body, signature = str(token).split(".", 1)
        expected = _b64encode(
            hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(signature, expected):
            raise ValueError("bad signature")
        payload = json.loads(_b64decode(body).decode("utf-8"))
        if int(payload.get("exp") or 0) < int(time.time()):
            raise ValueError("expired")
        return payload
    except Exception as exc:
        raise APIError(HTTPStatus.UNAUTHORIZED, "登录已失效，请重新登录", "unauthorized") from exc


def issue_wechat_bind_ticket(openid: str, secret: bytes) -> str:
    payload = {
        "kind": "wechat_bind",
        "openid": str(openid),
        "exp": int(time.time()) + WECHAT_BIND_TTL_SECONDS,
    }
    body = _b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    signature = _b64encode(
        hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest()
    )
    return f"{body}.{signature}"


def read_wechat_bind_ticket(ticket: str, secret: bytes) -> str:
    try:
        body, signature = str(ticket).split(".", 1)
        expected = _b64encode(
            hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(signature, expected):
            raise ValueError("bad signature")
        payload = json.loads(_b64decode(body).decode("utf-8"))
        if payload.get("kind") != "wechat_bind":
            raise ValueError("wrong ticket kind")
        if int(payload.get("exp") or 0) < int(time.time()):
            raise ValueError("expired")
        openid = str(payload.get("openid") or "").strip()
        if not openid:
            raise ValueError("missing openid")
        return openid
    except Exception as exc:
        raise APIError(
            HTTPStatus.UNAUTHORIZED,
            "微信绑定已失效，请重新发起微信登录",
            "wechat_bind_expired",
        ) from exc


def issue_wechat_select_ticket(openid: str, secret: bytes) -> str:
    payload = {
        "kind": "wechat_select",
        "openid": str(openid),
        "exp": int(time.time()) + WECHAT_SELECT_TTL_SECONDS,
    }
    body = _b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    )
    signature = _b64encode(
        hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest()
    )
    return f"{body}.{signature}"


def read_wechat_select_ticket(ticket: str, secret: bytes) -> str:
    try:
        body, signature = str(ticket).split(".", 1)
        expected = _b64encode(
            hmac.new(secret, body.encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(signature, expected):
            raise ValueError("bad signature")
        payload = json.loads(_b64decode(body).decode("utf-8"))
        if payload.get("kind") != "wechat_select":
            raise ValueError("wrong ticket kind")
        if int(payload.get("exp") or 0) < int(time.time()):
            raise ValueError("expired")
        openid = str(payload.get("openid") or "").strip()
        if not openid:
            raise ValueError("missing openid")
        return openid
    except Exception as exc:
        raise APIError(
            HTTPStatus.UNAUTHORIZED,
            "账号选择已失效，请重新发起微信登录",
            "wechat_select_expired",
        ) from exc


def _new_guardian_code() -> str:
    value = "".join(secrets.choice(GUARDIAN_CODE_ALPHABET) for _ in range(10))
    return f"{value[:5]}-{value[5:]}"


def _normalize_guardian_code(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _guardian_code_hash(value: str) -> str:
    normalized = _normalize_guardian_code(value)
    return hashlib.sha256(normalized.encode("ascii")).hexdigest()


def _safe_media_name(filename: str) -> str:
    name = str(filename or "").strip()
    if (
        not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or "|" in name
        or "\x00" in name
        or Path(name).name != name
    ):
        raise APIError(HTTPStatus.BAD_REQUEST, "文件名称不合法", "invalid_media_name")
    return name


def _normalize_slug(slug: str | None) -> str:
    """只允许安全的老师库标识，避免名册内容拼出目录穿越路径。"""
    value = re.sub(r"[^0-9a-zA-Z_]+", "_", str(slug or "").strip().lower())
    return value.strip("_")[:40] or "default"


class _ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc, traceback):
        try:
            return super().__exit__(exc_type, exc, traceback)
        finally:
            self.close()


@contextmanager
def _connect(db_path: Path):
    if not db_path.exists():
        raise APIError(
            HTTPStatus.SERVICE_UNAVAILABLE,
            "数据库暂时不可用",
            "database_unavailable",
        )
    conn = sqlite_connection(
        db_path,
        timeout=15,
        row_factory=sqlite3.Row,
        factory=_ClosingConnection,
    )
    try:
        yield conn
    finally:
        conn.close()


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(str(row[1]) == column for row in conn.execute(f"PRAGMA table_info({table})"))


def _user_select_columns(
    conn: sqlite3.Connection, *, include_password: bool = False
) -> str:
    columns = ["id", "username"]
    if include_password:
        columns.append("password_hash")
    columns.extend(["role", "student_id", "active"])
    if _column_exists(conn, "users", "org_id"):
        columns.append("COALESCE(org_id, NULL) AS org_id")
    else:
        columns.append("NULL AS org_id")
    return ", ".join(columns)


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
            (str(table),),
        ).fetchone()
        is not None
    )


def _ensure_course_feedback_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS course_feedback(
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL UNIQUE,
            teacher_user_id INTEGER NOT NULL,
            content TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft'
                CHECK(status IN ('draft','published')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            published_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS course_feedback_recipients(
            id INTEGER PRIMARY KEY,
            feedback_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            target_type TEXT NOT NULL,
            target_id INTEGER,
            UNIQUE(feedback_id, student_id),
            FOREIGN KEY(feedback_id)
                REFERENCES course_feedback(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_course_feedback_plan_status
            ON course_feedback(plan_id, status);
        CREATE INDEX IF NOT EXISTS idx_course_feedback_recipient_student
            ON course_feedback_recipients(student_id, feedback_id);
        """
    )


def _course_feedback_schema_exists(conn: sqlite3.Connection) -> bool:
    return _table_exists(conn, "course_feedback") and _table_exists(
        conn, "course_feedback_recipients"
    )


DEFAULT_FEEDBACK_TEMPLATES: tuple[tuple[str, str, int], ...] = (
    (
        "日常课后点评",
        "请以亲切、专业的口吻生成{{学生姓名}}第{{课次}}次{{科目}}课后反馈，控制在250字左右，包含：【本节核心内容】【课堂亮点与薄弱项】【课后巩固建议】三个板块。",
        1,
    ),
    (
        "一对一突破",
        "请针对{{学生姓名}}第{{课次}}次{{科目}}一对一课程生成反馈，包含：【今日突破专题】【掌握情况诊断】【下阶段提分计划】三个板块，语言简洁具体。",
        0,
    ),
    (
        "考前复习总结",
        "请生成{{学生姓名}}第{{课次}}次{{科目}}考前复习总结，包含：【高频考点梳理】【易错题型提醒】【考前应试建议】三个板块。",
        0,
    ),
)


def _ensure_writer_assist_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS teacher_writer_settings(
            id INTEGER PRIMARY KEY,
            teacher_user_id INTEGER NOT NULL UNIQUE,
            base_url TEXT NOT NULL DEFAULT '',
            api_key TEXT NOT NULL DEFAULT '',
            model_name TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS feedback_templates(
            id INTEGER PRIMARY KEY,
            teacher_user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            prompt_body TEXT NOT NULL,
            is_default INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_feedback_templates_teacher
            ON feedback_templates(teacher_user_id, is_default DESC, sort_order, id);
        """
    )


def _mask_api_key(secret: str) -> str:
    text = str(secret or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "****"
    return f"{text[:3]}••••{text[-4:]}"


def _normalize_chat_endpoint(base_url: str) -> str:
    cleaned = str(base_url or "").strip().rstrip("/")
    if not cleaned:
        return ""
    if cleaned.endswith("/chat/completions"):
        return cleaned
    return f"{cleaned}/chat/completions"


def _call_openai_compatible_chat(
    *,
    base_url: str,
    api_key: str,
    model_name: str,
    messages: list[dict[str, Any]],
    max_tokens: int = 1200,
    timeout: int = 45,
) -> tuple[str, int]:
    endpoint = _normalize_chat_endpoint(base_url)
    if not re.match(r"^https?://", endpoint, re.IGNORECASE):
        raise APIError(
            HTTPStatus.BAD_REQUEST,
            "接口地址必须以 http:// 或 https:// 开头",
            "invalid_writer_base_url",
        )
    body = json.dumps(
        {
            "model": model_name,
            "messages": messages,
            "temperature": 0.6,
            "max_tokens": max_tokens,
        }
    ).encode("utf-8")
    req = Request(
        endpoint,
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "ZhiFlow-MiniApp/1.5",
        },
    )
    started = time.monotonic()
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            err_body = ""
        detail = err_body or str(exc.reason or exc.code)
        raise APIError(
            HTTPStatus.BAD_GATEWAY,
            f"外部接口返回错误 ({exc.code})：{detail}",
            "writer_upstream_error",
        ) from exc
    except URLError as exc:
        raise APIError(
            HTTPStatus.BAD_GATEWAY,
            f"无法连接到外部接口：{exc.reason}",
            "writer_connection_error",
        ) from exc
    except Exception as exc:
        raise APIError(
            HTTPStatus.BAD_GATEWAY,
            f"请求外部接口失败：{exc}",
            "writer_request_failed",
        ) from exc
    latency_ms = int((time.monotonic() - started) * 1000)
    try:
        parsed = json.loads(raw)
    except Exception as exc:
        raise APIError(
            HTTPStatus.BAD_GATEWAY,
            "外部接口返回了非 JSON 内容",
            "writer_invalid_json",
        ) from exc
    choices = parsed.get("choices") or []
    if not choices or not isinstance(choices, list):
        raise APIError(
            HTTPStatus.BAD_GATEWAY,
            "外部接口未返回有效文本内容",
            "writer_empty_choices",
        )
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        text_parts = [
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        text = "".join(text_parts).strip()
    else:
        text = str(content or "").strip()
    if not text:
        raise APIError(
            HTTPStatus.BAD_GATEWAY,
            "外部接口返回内容为空",
            "writer_empty_content",
        )
    return text, latency_ms


def _ensure_lesson_charge_schema(conn: sqlite3.Connection) -> None:
    if _table_exists(conn, "one_to_one_students") and not _column_exists(
        conn, "one_to_one_students", "default_lesson_fee"
    ):
        conn.execute(
            """ALTER TABLE one_to_one_students
               ADD COLUMN default_lesson_fee REAL NOT NULL DEFAULT 0"""
        )
    if _table_exists(conn, "one_to_one_students") and not _column_exists(
        conn, "one_to_one_students", "billing_mode"
    ):
        conn.execute(
            """ALTER TABLE one_to_one_students
               ADD COLUMN billing_mode TEXT NOT NULL DEFAULT '课时包'"""
        )
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS lesson_charges(
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL UNIQUE,
            one_to_one_id INTEGER NOT NULL,
            student_id INTEGER NOT NULL,
            subject TEXT NOT NULL DEFAULT '',
            lesson_date TEXT NOT NULL DEFAULT '',
            start TEXT NOT NULL DEFAULT '',
            amount REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT '未收'
                CHECK(status IN ('未收','已收','免收')),
            paid_at TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            created_by INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_lesson_charges_student_status
            ON lesson_charges(student_id, status);
        CREATE INDEX IF NOT EXISTS idx_lesson_charges_one_to_one
            ON lesson_charges(one_to_one_id, lesson_date);
        """
    )
    conn.commit()


def _lesson_charge_schema_exists(conn: sqlite3.Connection) -> bool:
    return _table_exists(conn, "lesson_charges") and _column_exists(
        conn, "one_to_one_students", "default_lesson_fee"
    ) and _column_exists(
        conn, "one_to_one_students", "billing_mode"
    )


COMPULSORY_GRADE_LADDER: tuple[str, ...] = (
    "一年级",
    "二年级",
    "三年级",
    "四年级",
    "五年级",
    "六年级",
    "初一",
    "初二",
    "初三",
)

HIGH_SCHOOL_GRADE_LADDER: tuple[str, ...] = (
    "高一",
    "高二",
    "高三",
)

GRADE_LADDERS: tuple[tuple[str, ...], ...] = (
    COMPULSORY_GRADE_LADDER,
    HIGH_SCHOOL_GRADE_LADDER,
)

GRADE_LADDER: tuple[str, ...] = (
    *COMPULSORY_GRADE_LADDER,
    *HIGH_SCHOOL_GRADE_LADDER,
)

GRADE_ALIASES: dict[str, str] = {
    "小一": "一年级",
    "小二": "二年级",
    "小三": "三年级",
    "小四": "四年级",
    "小五": "五年级",
    "小六": "六年级",
    "小学一年级": "一年级",
    "小学二年级": "二年级",
    "小学三年级": "三年级",
    "小学四年级": "四年级",
    "小学五年级": "五年级",
    "小学六年级": "六年级",
    "七年级": "初一",
    "八年级": "初二",
    "九年级": "初三",
    "初中一年级": "初一",
    "初中二年级": "初二",
    "初中三年级": "初三",
    "高中一年级": "高一",
    "高中二年级": "高二",
    "高中三年级": "高三",
    "十年级": "高一",
    "十一年级": "高二",
    "十二年级": "高三",
}


def _current_academic_year(today: date | None = None) -> int:
    current = today or date.today()
    return current.year if current.month >= 9 else current.year - 1


def _academic_year_for_date(value: Any) -> int | None:
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        parsed = datetime.strptime(text, "%Y-%m-%d").date()
    except Exception:
        return None
    return _current_academic_year(parsed)


def _academic_year_label(start_year: int | None) -> str:
    if start_year is None:
        return ""
    year = int(start_year)
    return f"{year}-{year + 1}学年"


def _is_exam_archived(
    exam: dict[str, Any], current_year: int | None = None
) -> bool:
    exam_year = _academic_year_for_date(exam.get("exam_date"))
    if exam_year is None:
        return False
    now_year = (
        _current_academic_year()
        if current_year is None
        else int(current_year)
    )
    return exam_year < now_year


def _normalize_grade_label(grade: Any) -> str:
    raw = str(grade or "").strip()
    return GRADE_ALIASES.get(raw, raw)


def _promote_grade_label(grade: Any, years_delta: int = 1) -> str:
    normalized = _normalize_grade_label(grade)
    if not normalized or years_delta <= 0:
        return normalized
    for ladder in GRADE_LADDERS:
        if normalized in ladder:
            idx = ladder.index(normalized)
            next_idx = min(len(ladder) - 1, idx + int(years_delta))
            return ladder[next_idx]
    return normalized


def _clear_pending_one_to_one_plans(
    conn: sqlite3.Connection, one_to_one_ids: list[int]
) -> int:
    """学生或一对一设为停课时，清理名下未上的「待上课」一对一排课（保留已上课历史与班课）。"""
    ids = [int(x) for x in one_to_one_ids if x is not None]
    if not ids or not _table_exists(conn, "plans"):
        return 0
    placeholders = ",".join("?" for _ in ids)
    pending_rows = conn.execute(
        f"""SELECT id FROM plans
            WHERE target_type='一对一'
              AND status='待上课'
              AND student_id IN ({placeholders})""",
        ids,
    ).fetchall()
    if not pending_rows:
        return 0
    plan_ids = [int(r["id"]) for r in pending_rows]
    plan_ph = ",".join("?" for _ in plan_ids)
    if _table_exists(conn, "lesson_charges"):
        conn.execute(
            f"DELETE FROM lesson_charges WHERE plan_id IN ({plan_ph}) AND status='未收'",
            plan_ids,
        )
    cur = conn.execute(
        f"DELETE FROM plans WHERE id IN ({plan_ph})",
        plan_ids,
    )
    return int(cur.rowcount or 0)


def _sync_academic_year_grades(
    conn: sqlite3.Connection, *, demo_mode: bool = False
) -> int:
    if demo_mode or not _table_exists(conn, "students"):
        return 0
    current_year = _current_academic_year()
    if not _column_exists(conn, "students", "grade_academic_year"):
        conn.execute(
            """ALTER TABLE students
               ADD COLUMN grade_academic_year INTEGER NOT NULL DEFAULT 0"""
        )
        conn.execute(
            "UPDATE students SET grade_academic_year=? WHERE COALESCE(grade_academic_year, 0) <= 0",
            (current_year,),
        )
        conn.commit()
        return 0

    rows = conn.execute(
        """SELECT id, COALESCE(grade, '') AS grade,
                  COALESCE(status, '在读') AS status,
                  COALESCE(grade_academic_year, 0) AS grade_academic_year
           FROM students
           WHERE COALESCE(grade_academic_year, 0) < ?""",
        (current_year,),
    ).fetchall()
    if not rows:
        return 0

    promoted = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        for row in rows:
            student_id = int(row["id"])
            saved_year = int(row["grade_academic_year"] or 0)
            if saved_year <= 0 or saved_year >= current_year:
                conn.execute(
                    "UPDATE students SET grade_academic_year=? WHERE id=?",
                    (current_year, student_id),
                )
                continue
            status_val = str(row["status"] or "在读").strip()
            current_grade = str(row["grade"] or "").strip()
            if status_val == "停课" or not current_grade:
                conn.execute(
                    "UPDATE students SET grade_academic_year=? WHERE id=?",
                    (current_year, student_id),
                )
                continue
            delta = min(
                current_year - saved_year,
                max(len(ladder) for ladder in GRADE_LADDERS),
            )
            next_grade = _promote_grade_label(current_grade, delta)
            if next_grade and next_grade != current_grade:
                conn.execute(
                    "UPDATE students SET grade=?, grade_academic_year=? WHERE id=?",
                    (next_grade, current_year, student_id),
                )
                promoted += 1
            else:
                conn.execute(
                    "UPDATE students SET grade_academic_year=? WHERE id=?",
                    (current_year, student_id),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return promoted


def _clean_text(value: Any, limit: int = 500) -> str:
    return str(value or "").strip()[:limit]


def _number(value: Any, default: float | None = None) -> float | None:
    if value in (None, ""):
        return default
    try:
        return round(float(value), 2)
    except Exception as exc:
        raise APIError(HTTPStatus.BAD_REQUEST, "数字格式不正确", "invalid_number") from exc


def _integer(value: Any, label: str = "编号") -> int:
    try:
        return int(value)
    except Exception as exc:
        raise APIError(
            HTTPStatus.BAD_REQUEST,
            f"{label}无效",
            "invalid_integer",
        ) from exc


def _month(value: Any) -> str:
    text = str(value or date.today().strftime("%Y-%m")).strip()
    try:
        parsed = datetime.strptime(text, "%Y-%m")
    except Exception as exc:
        raise APIError(
            HTTPStatus.BAD_REQUEST,
            "月份格式应为 YYYY-MM",
            "invalid_month",
        ) from exc
    return parsed.strftime("%Y-%m")


def _json_value(value: Any) -> Any:
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _row_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return None if row is None else {k: _json_value(row[k]) for k in row.keys()}


def _minutes(value: str) -> int:
    try:
        hour, minute = str(value).strip().split(":", 1)
        h, m = int(hour), int(minute)
        if h < 0 or h > 23 or m < 0 or m > 59:
            raise ValueError
        return h * 60 + m
    except Exception as exc:
        raise APIError(HTTPStatus.BAD_REQUEST, "时间格式应为 HH:MM", "invalid_time") from exc


def _normalize_hm(value: str) -> str:
    mins = _minutes(value)
    return f"{mins // 60:02d}:{mins % 60:02d}"


def _parse_date(value: Any, default: date | None = None) -> date:
    text = str(value or "").strip()
    if not text:
        if default is not None:
            return default
        raise APIError(HTTPStatus.BAD_REQUEST, "日期不能为空", "invalid_date")
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except Exception as exc:
        raise APIError(HTTPStatus.BAD_REQUEST, "日期格式应为 YYYY-MM-DD", "invalid_date") from exc


def _scope_range(scope: str, anchor: date) -> tuple[date, date]:
    if scope == "today":
        return anchor, anchor
    if scope == "week":
        start = anchor - timedelta(days=anchor.weekday())
        return start, start + timedelta(days=6)
    if scope == "month":
        start = anchor.replace(day=1)
        if start.month == 12:
            next_month = start.replace(year=start.year + 1, month=1)
        else:
            next_month = start.replace(month=start.month + 1)
        return start, next_month - timedelta(days=1)
    raise APIError(HTTPStatus.BAD_REQUEST, "查看范围无效", "invalid_scope")


def _date_label(value: date) -> str:
    return f"{value.month}月{value.day}日 {WEEKDAYS[value.weekday()]}"


class AppService:
    def __init__(self, context: APIContext):
        self.context = context
        self._demo_rate_lock = threading.Lock()
        self._demo_rate_requests: dict[str, list[float]] = {}
        self._register_rate_lock = threading.Lock()
        self._register_rate_requests: dict[str, list[float]] = {}

    def _check_sliding_rate_limit(
        self,
        lock: threading.Lock,
        buckets: dict[str, list[float]],
        *,
        client_ip: str,
        window_seconds: int,
        max_requests: int,
        max_tracked: int,
        message: str,
        error_code: str,
    ) -> None:
        key = str(client_ip or "unknown").strip()[:80] or "unknown"
        now = time.monotonic()
        cutoff = now - window_seconds
        with lock:
            timestamps = buckets.setdefault(key, [])
            timestamps[:] = [value for value in timestamps if value > cutoff]
            if len(timestamps) >= max_requests:
                raise APIError(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    message,
                    error_code,
                )
            timestamps.append(now)
            if len(buckets) > max_tracked:
                oldest_key = min(
                    buckets,
                    key=lambda item: (buckets[item][-1] if buckets[item] else 0),
                )
                buckets.pop(oldest_key, None)

    def _check_demo_rate_limit(self, client_ip: str) -> None:
        self._check_sliding_rate_limit(
            self._demo_rate_lock,
            self._demo_rate_requests,
            client_ip=client_ip,
            window_seconds=DEMO_RATE_WINDOW_SECONDS,
            max_requests=DEMO_RATE_MAX_REQUESTS,
            max_tracked=DEMO_RATE_MAX_TRACKED_CLIENTS,
            message="体验请求过于频繁，请稍后再试",
            error_code="demo_rate_limited",
        )

    def _check_teacher_register_rate_limit(self, client_ip: str) -> None:
        self._check_sliding_rate_limit(
            self._register_rate_lock,
            self._register_rate_requests,
            client_ip=client_ip,
            window_seconds=TEACHER_REGISTER_RATE_WINDOW_SECONDS,
            max_requests=TEACHER_REGISTER_RATE_MAX_REQUESTS,
            max_tracked=TEACHER_REGISTER_RATE_MAX_TRACKED_CLIENTS,
            message="开通操作过于频繁，请稍后再试",
            error_code="register_rate_limited",
        )

    def _db_path_for_slug(self, slug: str | None) -> Path:
        normalized = _normalize_slug(slug)
        root = self.context.data_root or self.context.db_path.parent
        if normalized == "default":
            return root / "scores.db"
        return root / "teachers" / normalized / "scores.db"

    def _db_path_for_username(self, username: str) -> Path:
        if self.context.roster_path is None:
            return self.context.db_path
        _, slug = self._roster_account(username)
        return self._db_path_for_slug(slug)

    def _user_db_path(self, user: dict[str, Any]) -> Path:
        slug = str(user.get("db_slug") or "").strip()
        if slug:
            return self._db_path_for_slug(slug)
        return self._db_path_for_username(str(user.get("username") or ""))

    def _load_roster(self) -> dict[str, Any]:
        path = self.context.roster_path
        if path is None:
            return {}
        if not path.is_file():
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "老师名册暂时不可用",
                "roster_unavailable",
            )
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "老师名册暂时不可用",
                "roster_unavailable",
            ) from exc
        return data if isinstance(data, dict) else {}

    def _roster_account(self, username: str) -> tuple[dict[str, Any], str | None]:
        roster = self._load_roster()
        name = str(username or "").strip().lower()
        if not name:
            return {}, None
        teachers = [
            item
            for item in roster.get("teachers", [])
            if isinstance(item, dict)
        ]
        mapping = roster.get("usernames", {})
        slug = None
        if isinstance(mapping, dict):
            for key, value in mapping.items():
                if str(key).strip().lower() == name:
                    slug = str(value or "").strip() or None
                    break
        for item in teachers:
            if str(item.get("username") or "").strip().lower() == name:
                slug = str(item.get("slug") or slug or "").strip() or None
                break
        entry = None
        if slug:
            entry = next(
                (
                    item
                    for item in teachers
                    if str(item.get("slug") or "").strip() == slug
                ),
                None,
            )
        return (entry or {}), slug

    def _is_platform_admin(self, user: dict[str, Any]) -> bool:
        if user.get("role") != "teacher":
            return False
        entry, _ = self._roster_account(str(user.get("username") or ""))
        return bool(entry.get("is_admin"))

    def _roster_account_active(self, username: str) -> bool:
        entry, _ = self._roster_account(username)
        return bool(entry.get("active", True)) if entry else True

    def _platform_audit(
        self,
        action: str,
        *,
        actor_user_id: int | None = None,
        actor_role: str = "",
        org_id: int | None = None,
        target_type: str = "",
        target_id: str | int = "",
        detail: str = "",
    ) -> None:
        path = self.context.platform_db_path
        if path is None or not path.is_file():
            return
        try:
            conn = sqlite_connection(
                path,
                timeout=10,
                row_factory=sqlite3.Row,
            )
            try:
                if not _table_exists(conn, "audit_logs"):
                    return
                conn.execute(
                    """INSERT INTO audit_logs(
                           at, actor_user_id, actor_role, org_id, action,
                           target_type, target_id, detail, reason
                       ) VALUES(?,?,?,?,?,?,?,?,?)""",
                    (
                        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        int(actor_user_id) if actor_user_id is not None else None,
                        str(actor_role or ""),
                        int(org_id) if org_id is not None else None,
                        str(action or ""),
                        str(target_type or ""),
                        str(target_id or ""),
                        str(detail or ""),
                        "",
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception as exc:
            print(f"[miniapp_api] 写平台审计失败：{exc}", file=sys.stderr)

    def _login_lock_remaining(self, username: str, db_path: Path) -> int:
        now = time.time()
        with _connect(db_path) as conn:
            if not _table_exists(conn, "user_login_attempts"):
                return 0
            row = conn.execute(
                """SELECT COUNT(*) n, COALESCE(MAX(attempted_at),0) last_at
                   FROM user_login_attempts
                   WHERE username=? COLLATE NOCASE
                     AND success=0 AND attempted_at>=?""",
                (str(username or "").strip(), now - LOGIN_WINDOW_SECONDS),
            ).fetchone()
        count, last_at = int(row["n"]), float(row["last_at"])
        if count >= LOGIN_MAX_FAILURES:
            return max(0, int(last_at + LOGIN_LOCK_SECONDS - now))
        return 0

    def _record_login_attempt(
        self, username: str, success: bool, db_path: Path
    ) -> None:
        with _connect(db_path) as conn:
            if not _table_exists(conn, "user_login_attempts"):
                return
            conn.execute(
                """INSERT INTO user_login_attempts(
                       username, attempted_at, success
                   ) VALUES(?,?,?)""",
                (
                    str(username or "").strip(),
                    time.time(),
                    1 if success else 0,
                ),
            )
            conn.execute(
                "DELETE FROM user_login_attempts WHERE attempted_at<?",
                (time.time() - LOGIN_WINDOW_SECONDS * 3,),
            )
            conn.commit()

    def _clear_login_failures(self, username: str, db_path: Path) -> None:
        with _connect(db_path) as conn:
            if not _table_exists(conn, "user_login_attempts"):
                return
            conn.execute(
                """DELETE FROM user_login_attempts
                   WHERE username=? COLLATE NOCASE AND success=0""",
                (str(username or "").strip(),),
            )
            conn.commit()

    def _require_content_access(self, user: dict[str, Any]) -> None:
        if self._is_platform_admin(user):
            raise APIError(
                HTTPStatus.FORBIDDEN,
                "平台管理员不能直接通过小程序读取教学内容",
                "platform_admin_forbidden",
            )

    def _require_platform_admin(self, user: dict[str, Any]) -> None:
        if not self._is_platform_admin(user):
            raise APIError(
                HTTPStatus.FORBIDDEN,
                "只有平台管理员可以操作老师账号",
                "platform_admin_required",
            )

    @staticmethod
    def _init_new_teacher_schema(db_path: Path, _object_path: str | None = None) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite_connection(db_path, timeout=15)
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS students(id INTEGER PRIMARY KEY, name TEXT NOT NULL, class_name TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS classes(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, grade TEXT DEFAULT '',
                    subject TEXT DEFAULT '数学', total_hours REAL DEFAULT 0, note TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS class_members(class_id INTEGER, student_id INTEGER, UNIQUE(class_id, student_id));
                CREATE TABLE IF NOT EXISTS schedule(id INTEGER PRIMARY KEY, class_id INTEGER, weekday INTEGER, start TEXT, end TEXT);
                CREATE TABLE IF NOT EXISTS lessons(id INTEGER PRIMARY KEY, class_id INTEGER, lesson_date TEXT, start TEXT DEFAULT '',
                    end TEXT DEFAULT '', hours REAL DEFAULT 0, content TEXT DEFAULT '', mastery TEXT DEFAULT '',
                    homework TEXT DEFAULT '', note TEXT DEFAULT '', UNIQUE(class_id, lesson_date, start));
                CREATE TABLE IF NOT EXISTS exams(id INTEGER PRIMARY KEY, name TEXT NOT NULL, exam_date TEXT, subject TEXT,
                    full_score REAL DEFAULT 100);
                CREATE TABLE IF NOT EXISTS exam_categories(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, sort INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS scores(id INTEGER PRIMARY KEY, student_id INTEGER, exam_id INTEGER, score REAL,
                    wrong_qs TEXT DEFAULT '', reasons TEXT DEFAULT '', knowledge TEXT DEFAULT '', paper TEXT DEFAULT '',
                    sheet TEXT DEFAULT '', note TEXT DEFAULT '');
                CREATE TABLE IF NOT EXISTS plans(id INTEGER PRIMARY KEY, class_id INTEGER, plan_date TEXT, start TEXT, end TEXT,
                    location TEXT DEFAULT '', status TEXT DEFAULT '待上课', note TEXT DEFAULT '', moved_from INTEGER);
                CREATE TABLE IF NOT EXISTS app_migrations(name TEXT PRIMARY KEY, done_at TEXT DEFAULT CURRENT_TIMESTAMP);
                """
            )
            add_cols = {
                "students": {
                    "grade": "TEXT DEFAULT ''",
                    "contact": "TEXT DEFAULT ''",
                    "status": "TEXT DEFAULT '在读'",
                    "note": "TEXT DEFAULT ''",
                    "school": "TEXT DEFAULT ''",
                },
                "exams": {
                    "class_id": "INTEGER",
                    "category": "TEXT DEFAULT ''",
                    "school": "TEXT DEFAULT ''",
                    "grade": "TEXT DEFAULT ''",
                    "paper": "TEXT DEFAULT ''",
                },
                "classes": {"kind": "TEXT DEFAULT '班课'"},
                "lessons": {"plan_id": "INTEGER"},
                "scores": {"status": "TEXT DEFAULT ''"},
            }
            for table, cols in add_cols.items():
                have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
                for col, typ in cols.items():
                    if col not in have:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_scores_exam_student ON scores(exam_id, student_id)"
            )
            if conn.execute("SELECT COUNT(*) FROM exam_categories").fetchone()[0] == 0:
                for i, nm in enumerate(["月考", "期中", "期末", "模拟考", "随堂测", "其他"]):
                    conn.execute(
                        "INSERT OR IGNORE INTO exam_categories(name, sort) VALUES(?,?)",
                        (nm, i),
                    )
            conn.commit()
        finally:
            conn.close()

    def _with_teacher_provisioning(
        self,
        fn: Any,
        *,
        actor_role: str = "system",
        actor_user_id: int = 0,
        db_slug: str = "",
        org_id: Any = None,
    ) -> Any:
        root = (
            self.context.data_root
            or (
                self.context.roster_path.parent
                if self.context.roster_path is not None
                else self.context.db_path.parent
            )
        )
        import streamlit as st
        import admin_console
        import platform_store
        import teacher_registry

        lock = getattr(self, "_admin_console_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._admin_console_lock = lock
        with lock:
            teacher_registry.configure(root)
            platform_store.configure(root)
            admin_console.configure(self._init_new_teacher_schema)
            orig_state = getattr(st, "session_state", None)
            admin_state = {
                "auth_actor_role": actor_role,
                "auth_user_id": int(actor_user_id or 0),
                "db_slug": str(db_slug or ""),
                "auth_org_id": org_id,
            }
            st.session_state = admin_state
            try:
                return fn(admin_console, teacher_registry, platform_store)
            finally:
                if orig_state is not None:
                    st.session_state = orig_state

    def _with_admin_console(self, user: dict[str, Any], fn: Any) -> Any:
        self._require_platform_admin(user)
        return self._with_teacher_provisioning(
            fn,
            actor_role="platform_admin",
            actor_user_id=int(user["id"]),
            db_slug=str(user.get("db_slug") or ""),
            org_id=user.get("org_id"),
        )

    def _teacher_usage_stats(
        self,
        slug: str,
        *,
        is_admin: bool,
        bound_guardians: int,
        last_external_login: str,
    ) -> dict[str, Any]:
        empty = {
            "student_count": 0,
            "total_student_count": 0,
            "class_count": 0,
            "one_to_one_count": 0,
            "bound_guardians": int(bound_guardians or 0),
            "today_lessons": 0,
            "week_lessons": 0,
            "month_lessons": 0,
            "total_lessons": 0,
            "feedback_count": 0,
            "exam_count": 0,
            "last_active_at": "",
            "last_active_label": "未活跃",
            "stage_tag": "管理员" if is_admin else "未录学生",
        }
        if is_admin:
            return empty
        db_path = self._db_path_for_slug(slug)
        if not db_path.is_file():
            return empty
        today = date.today()
        today_str = str(today)
        week_since = str(today - timedelta(days=6))
        month_prefix = today_str[:7]
        timestamps: list[str] = []
        if last_external_login:
            timestamps.append(str(last_external_login)[:19])
        try:
            with _connect(db_path) as conn:
                student_count = 0
                total_student_count = 0
                if _table_exists(conn, "students"):
                    total_student_count = int(
                        conn.execute("SELECT COUNT(*) FROM students").fetchone()[0]
                    )
                    if _column_exists(conn, "students", "status"):
                        student_count = int(
                            conn.execute(
                                "SELECT COUNT(*) FROM students WHERE COALESCE(status,'在读')!='停课'"
                            ).fetchone()[0]
                        )
                    else:
                        student_count = total_student_count
                class_count = (
                    int(conn.execute("SELECT COUNT(*) FROM classes").fetchone()[0])
                    if _table_exists(conn, "classes")
                    else 0
                )
                one_to_one_count = 0
                if _table_exists(conn, "one_to_one_students"):
                    if _column_exists(conn, "one_to_one_students", "status"):
                        one_to_one_count = int(
                            conn.execute(
                                "SELECT COUNT(*) FROM one_to_one_students WHERE COALESCE(status,'在读')!='停课'"
                            ).fetchone()[0]
                        )
                    else:
                        one_to_one_count = int(
                            conn.execute(
                                "SELECT COUNT(*) FROM one_to_one_students"
                            ).fetchone()[0]
                        )
                today_lessons = 0
                week_lessons = 0
                month_lessons = 0
                total_lessons = 0
                if _table_exists(conn, "plans"):
                    row = conn.execute(
                        """SELECT
                               SUM(CASE WHEN plan_date=? THEN 1 ELSE 0 END) today_n,
                               SUM(CASE WHEN plan_date>=? AND plan_date<=? THEN 1 ELSE 0 END) week_n,
                               SUM(CASE WHEN substr(plan_date,1,7)=? THEN 1 ELSE 0 END) month_n,
                               COUNT(*) total_n,
                               MAX(plan_date) max_plan_date
                           FROM plans
                           WHERE status=?""",
                        (today_str, week_since, today_str, month_prefix, STATUS_DONE),
                    ).fetchone()
                    if row is not None:
                        today_lessons = int(row["today_n"] or 0)
                        week_lessons = int(row["week_n"] or 0)
                        month_lessons = int(row["month_n"] or 0)
                        total_lessons = int(row["total_n"] or 0)
                        if row["max_plan_date"] and str(row["max_plan_date"]) <= today_str:
                            timestamps.append(str(row["max_plan_date"]))
                    if _column_exists(conn, "plans", "completed_at"):
                        max_comp = conn.execute(
                            "SELECT MAX(completed_at) FROM plans WHERE COALESCE(completed_at,'')!=''"
                        ).fetchone()[0]
                        if max_comp:
                            timestamps.append(str(max_comp)[:19])
                feedback_count = 0
                if _table_exists(conn, "course_feedback"):
                    fb_row = conn.execute(
                        """SELECT COUNT(*) n, MAX(updated_at) max_up
                           FROM course_feedback WHERE status='published'"""
                    ).fetchone()
                    if fb_row is not None:
                        feedback_count = int(fb_row["n"] or 0)
                        if fb_row["max_up"]:
                            timestamps.append(str(fb_row["max_up"])[:19])
                exam_count = (
                    int(conn.execute("SELECT COUNT(*) FROM exams").fetchone()[0])
                    if _table_exists(conn, "exams")
                    else 0
                )
                if _table_exists(conn, "users") and _column_exists(
                    conn, "users", "last_login"
                ):
                    max_login = conn.execute(
                        "SELECT MAX(last_login) FROM users WHERE role='teacher' AND COALESCE(last_login,'')!=''"
                    ).fetchone()[0]
                    if max_login:
                        timestamps.append(str(max_login)[:19])
        except Exception:
            return empty

        valid_ts = [t for t in timestamps if t]
        last_active_at = max(valid_ts) if valid_ts else ""
        last_active_label = "未活跃"
        active_in_7d = week_lessons > 0
        if last_active_at:
            day_part = last_active_at[:10]
            try:
                dt = date.fromisoformat(day_part)
                delta = (today - dt).days
                if delta <= 6:
                    active_in_7d = True
                if delta <= 0:
                    last_active_label = "今天"
                elif delta == 1:
                    last_active_label = "昨天"
                elif delta <= 30:
                    last_active_label = f"{delta}天前"
                else:
                    last_active_label = day_part
            except Exception:
                last_active_label = day_part

        if month_lessons >= 10 or (
            week_lessons >= 3
            and (feedback_count > 0 or exam_count > 0 or bound_guardians > 0)
        ):
            stage_tag = "重度使用"
        elif active_in_7d or month_lessons > 0:
            stage_tag = "活跃中"
        elif student_count == 0 and class_count == 0 and one_to_one_count == 0:
            stage_tag = "未录学生"
        elif total_lessons == 0:
            stage_tag = "未排消课"
        else:
            stage_tag = "近期未活跃"

        return {
            "student_count": student_count,
            "total_student_count": total_student_count,
            "class_count": class_count,
            "one_to_one_count": one_to_one_count,
            "bound_guardians": int(bound_guardians or 0),
            "today_lessons": today_lessons,
            "week_lessons": week_lessons,
            "month_lessons": month_lessons,
            "total_lessons": total_lessons,
            "feedback_count": feedback_count,
            "exam_count": exam_count,
            "last_active_at": last_active_at,
            "last_active_label": last_active_label,
            "active_in_7d": active_in_7d,
            "stage_tag": stage_tag,
        }

    def admin_teachers(self, user: dict[str, Any]) -> dict[str, Any]:
        self._require_platform_admin(user)
        roster = self._load_roster() if self.context.roster_path else {}
        bound_by_slug: dict[str, int] = {}
        login_by_slug: dict[str, str] = {}
        try:
            with self._wechat_bindings_connection() as bconn:
                if _table_exists(bconn, "guardian_wechat_links"):
                    for row in bconn.execute(
                        """SELECT db_slug, COUNT(DISTINCT local_student_id) n
                           FROM guardian_wechat_links
                           WHERE active=1
                           GROUP BY db_slug"""
                    ).fetchall():
                        slug_key = _normalize_slug(str(row["db_slug"] or ""))
                        bound_by_slug[slug_key] = int(row["n"] or 0)
                if _table_exists(bconn, "wechat_bindings"):
                    for row in bconn.execute(
                        """SELECT db_slug, MAX(last_login) max_login
                           FROM wechat_bindings
                           WHERE COALESCE(last_login,'')!=''
                           GROUP BY db_slug"""
                    ).fetchall():
                        slug_key = _normalize_slug(str(row["db_slug"] or ""))
                        login_by_slug[slug_key] = str(row["max_login"] or "")
        except Exception:
            pass

        items = []
        summary = {
            "total_teachers": 0,
            "active_7d_teachers": 0,
            "heavy_teachers": 0,
            "total_students": 0,
            "total_bound_guardians": 0,
            "today_lessons": 0,
            "week_lessons": 0,
            "month_lessons": 0,
            "total_feedbacks": 0,
            "total_exams": 0,
        }
        for item in roster.get("teachers", []):
            if not isinstance(item, dict):
                continue
            slug = str(item.get("slug") or "")
            norm_slug = _normalize_slug(slug)
            is_admin = bool(item.get("is_admin"))
            stats = self._teacher_usage_stats(
                norm_slug,
                is_admin=is_admin,
                bound_guardians=bound_by_slug.get(norm_slug, 0),
                last_external_login=login_by_slug.get(norm_slug, ""),
            )
            if not is_admin:
                summary["total_teachers"] += 1
                if stats.get("active_in_7d"):
                    summary["active_7d_teachers"] += 1
                if stats.get("stage_tag") == "重度使用":
                    summary["heavy_teachers"] += 1
                summary["total_students"] += int(stats["student_count"])
                summary["total_bound_guardians"] += int(stats["bound_guardians"])
                summary["today_lessons"] += int(stats["today_lessons"])
                summary["week_lessons"] += int(stats["week_lessons"])
                summary["month_lessons"] += int(stats["month_lessons"])
                summary["total_feedbacks"] += int(stats["feedback_count"])
                summary["total_exams"] += int(stats["exam_count"])
            items.append(
                {
                    "slug": slug,
                    "display_name": str(
                        item.get("display_name") or item.get("username") or ""
                    ),
                    "username": str(item.get("username") or ""),
                    "active": bool(item.get("active", True)),
                    "personal": bool(item.get("personal")),
                    "is_admin": is_admin,
                    "created_at": str(item.get("created_at") or ""),
                    "stats": stats,
                }
            )
        return {"items": items, "summary": summary}

    def admin_create_teacher(
        self, user: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        display_name = _clean_text(payload.get("display_name"), 60)
        username = _clean_text(payload.get("username"), 40)
        password = str(payload.get("password") or "").strip()
        note = _clean_text(payload.get("note") or "由小程序平台管理员开通", 120)
        personal = bool(payload.get("personal"))

        def _run(admin_console: Any, teacher_registry: Any, platform_store: Any) -> Any:
            if not personal:
                platform_store.ensure_ready([])
            ok, err = admin_console.create_teacher(
                display_name,
                username,
                password,
                note=note,
                personal=personal,
            )
            if not ok:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    err or "开通老师失败",
                    "create_teacher_failed",
                )
            slug = teacher_registry.unique_slug(username)
            entry = teacher_registry.teacher_entry(slug) or {}
            return {
                "teacher": {
                    "slug": str(entry.get("slug") or slug),
                    "display_name": str(
                        entry.get("display_name") or display_name or username
                    ),
                    "username": str(entry.get("username") or username),
                    "active": bool(entry.get("active", True)),
                    "personal": bool(entry.get("personal", personal)),
                    "is_admin": bool(entry.get("is_admin")),
                    "created_at": str(entry.get("created_at") or ""),
                }
            }

        return self._with_admin_console(user, _run)

    def admin_toggle_teacher(
        self, user: dict[str, Any], slug: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        clean_slug = _normalize_slug(slug)
        active = bool(payload.get("active"))

        def _run(admin_console: Any, teacher_registry: Any, _ps: Any) -> Any:
            entry = teacher_registry.teacher_entry(clean_slug)
            if not entry:
                raise APIError(
                    HTTPStatus.NOT_FOUND, "找不到这位老师", "teacher_not_found"
                )
            if entry.get("is_admin") and not active:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "不能停用平台管理员账号",
                    "cannot_disable_admin",
                )
            ok, err = admin_console.set_teacher_active(clean_slug, active)
            if not ok:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    err or "更新老师状态失败",
                    "toggle_teacher_failed",
                )
            return {"slug": clean_slug, "active": active}

        return self._with_admin_console(user, _run)

    def _issue_login_result(
        self,
        user: dict[str, Any],
        db_path: Path,
        *,
        detail: str,
        demo_mode: bool = False,
    ) -> dict[str, Any]:
        user = dict(user)
        _, db_slug = self._roster_account(str(user["username"]))
        user["db_slug"] = _normalize_slug(db_slug)
        if detail == "wechat_guardian":
            user["login_method"] = "wechat_guardian"
        if demo_mode:
            user["demo_mode"] = True
        else:
            with _connect(db_path) as conn:
                if _column_exists(conn, "users", "last_login"):
                    conn.execute(
                        "UPDATE users SET last_login=? WHERE id=?",
                        (
                            datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                            int(user["id"]),
                        ),
                    )
                    conn.commit()
        self._platform_audit(
            "demo_login" if demo_mode else "login_success",
            actor_user_id=int(user["id"]),
            actor_role=str(user["role"]),
            org_id=(
                int(user["org_id"])
                if user.get("org_id") is not None
                else None
            ),
            target_type="account",
            target_id=str(user["username"]),
            detail=str(detail or ""),
        )
        public_user = self.public_user(user)
        if detail == "wechat_guardian":
            public_user["must_change_password"] = False
            public_user["login_method"] = "wechat_guardian"
        return {
            "token": issue_token(user, self.context.token_secret),
            "user": public_user,
        }

    @contextmanager
    def _wechat_bindings_connection(self):
        path = self.context.platform_db_path
        if path is None or not path.is_file():
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "微信登录暂不可用，请稍后重试",
                "wechat_storage_unavailable",
            )
        conn = sqlite_connection(
            path,
            timeout=10,
            row_factory=sqlite3.Row,
        )
        try:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS wechat_bindings(
                       openid TEXT PRIMARY KEY,
                       unionid TEXT NOT NULL DEFAULT '',
                       user_id INTEGER NOT NULL,
                       username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                       db_slug TEXT NOT NULL DEFAULT 'default',
                       created_at TEXT NOT NULL,
                       last_login TEXT NOT NULL DEFAULT ''
                   )"""
            )
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS student_profiles(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    display_name TEXT NOT NULL,
                    grade TEXT NOT NULL DEFAULT '',
                    school TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS guardian_wechat_links(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    openid TEXT NOT NULL,
                    unionid TEXT NOT NULL DEFAULT '',
                    profile_id INTEGER NOT NULL,
                    db_slug TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    username TEXT NOT NULL COLLATE NOCASE,
                    local_student_id INTEGER NOT NULL,
                    teacher_username TEXT NOT NULL DEFAULT '',
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    last_login TEXT NOT NULL DEFAULT '',
                    UNIQUE(openid, db_slug, user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_guardian_links_openid
                    ON guardian_wechat_links(openid, active);
                CREATE INDEX IF NOT EXISTS idx_guardian_links_profile
                    ON guardian_wechat_links(profile_id, active);
                CREATE INDEX IF NOT EXISTS idx_guardian_links_local
                    ON guardian_wechat_links(db_slug, user_id);
                CREATE TABLE IF NOT EXISTS student_bind_invites(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code_hash TEXT NOT NULL UNIQUE,
                    db_slug TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    username TEXT NOT NULL COLLATE NOCASE,
                    local_student_id INTEGER NOT NULL,
                    teacher_username TEXT NOT NULL DEFAULT '',
                    display_name TEXT NOT NULL,
                    grade TEXT NOT NULL DEFAULT '',
                    school TEXT NOT NULL DEFAULT '',
                    profile_id INTEGER,
                    expires_at TEXT NOT NULL,
                    used_at TEXT NOT NULL DEFAULT '',
                    used_by_openid TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_student_invites_local
                    ON student_bind_invites(db_slug, user_id, created_at);
                CREATE TABLE IF NOT EXISTS guardian_bind_attempts(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    openid TEXT NOT NULL,
                    attempted_at REAL NOT NULL,
                    success INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_guardian_attempts_openid
                    ON guardian_bind_attempts(openid, attempted_at);
                """
            )
            conn.commit()
            yield conn
        finally:
            conn.close()

    def _guardian_bind_locked(self, openid: str) -> bool:
        cutoff = time.time() - GUARDIAN_BIND_WINDOW_SECONDS
        with self._wechat_bindings_connection() as conn:
            row = conn.execute(
                """SELECT COUNT(*) n FROM guardian_bind_attempts
                   WHERE openid=? AND success=0 AND attempted_at>=?""",
                (str(openid), cutoff),
            ).fetchone()
        return int(row["n"] if row else 0) >= GUARDIAN_BIND_MAX_FAILURES

    def _record_guardian_attempt(self, openid: str, success: bool) -> None:
        now = time.time()
        with self._wechat_bindings_connection() as conn:
            conn.execute(
                """INSERT INTO guardian_bind_attempts(
                       openid, attempted_at, success
                   ) VALUES(?,?,?)""",
                (str(openid), now, 1 if success else 0),
            )
            conn.execute(
                "DELETE FROM guardian_bind_attempts WHERE attempted_at<?",
                (now - GUARDIAN_BIND_WINDOW_SECONDS * 3,),
            )
            if success:
                conn.execute(
                    """DELETE FROM guardian_bind_attempts
                       WHERE openid=? AND success=0""",
                    (str(openid),),
                )
            conn.commit()

    def _guardian_profiles_for_openid(self, openid: str) -> list[dict[str, Any]]:
        with self._wechat_bindings_connection() as conn:
            rows = conn.execute(
                """SELECT DISTINCT p.id, p.display_name, p.grade, p.school
                   FROM student_profiles p
                   JOIN guardian_wechat_links l ON l.profile_id=p.id
                   WHERE l.openid=? AND l.active=1
                   ORDER BY p.display_name, p.grade, p.id""",
                (str(openid),),
            ).fetchall()
        return [dict(row) for row in rows]

    def _guardian_links_for_openid(self, openid: str) -> list[dict[str, Any]]:
        with self._wechat_bindings_connection() as conn:
            rows = conn.execute(
                """SELECT l.id, l.openid, l.unionid, l.profile_id, l.db_slug,
                          l.user_id, l.username, l.local_student_id,
                          l.teacher_username, l.active, l.created_at,
                          l.last_login, p.display_name, p.grade, p.school
                   FROM guardian_wechat_links l
                   JOIN student_profiles p ON p.id=l.profile_id
                   WHERE l.openid=? AND l.active=1
                   ORDER BY p.display_name, l.teacher_username, l.id""",
                (str(openid),),
            ).fetchall()
        return [dict(row) for row in rows]

    def _wechat_binding(self, openid: str) -> sqlite3.Row | None:
        with self._wechat_bindings_connection() as conn:
            return conn.execute(
                """SELECT openid, unionid, user_id, username, db_slug,
                          created_at, last_login
                   FROM wechat_bindings WHERE openid=? LIMIT 1""",
                (str(openid),),
            ).fetchone()

    def _wechat_code_to_session(self, code: str) -> dict[str, str]:
        appid = str(self.context.wechat_appid or "").strip()
        secret = str(self.context.wechat_appsecret or "").strip()
        if not appid or not secret:
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "微信登录暂未开通，请使用账号密码登录",
                "wechat_not_configured",
            )
        query = urlencode(
            {
                "appid": appid,
                "secret": secret,
                "js_code": str(code),
                "grant_type": "authorization_code",
            }
        )
        try:
            with urlopen(
                "https://api.weixin.qq.com/sns/jscode2session?" + query,
                timeout=8,
            ) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("wechat response is not an object")
        except (HTTPError, URLError, TimeoutError, ValueError) as exc:
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "微信登录暂时无法连接，请稍后重试",
                "wechat_unavailable",
            ) from exc
        errcode = int(payload.get("errcode") or 0)
        if errcode:
            if errcode in {40029, 40163}:
                message = "微信登录凭证已失效，请重试"
                code_name = "wechat_code_invalid"
            elif errcode == 45011:
                message = "微信登录请求过于频繁，请稍后重试"
                code_name = "wechat_rate_limited"
            else:
                message = "微信登录暂时不可用，请稍后重试"
                code_name = "wechat_login_failed"
            raise APIError(HTTPStatus.UNAUTHORIZED, message, code_name)
        openid = str(payload.get("openid") or "").strip()
        if not openid:
            raise APIError(
                HTTPStatus.UNAUTHORIZED,
                "微信登录失败，请重试",
                "wechat_login_failed",
            )
        return {
            "openid": openid,
            "unionid": str(payload.get("unionid") or "").strip(),
        }

    def _local_user_for_guardian_link(
        self, link: dict[str, Any] | sqlite3.Row
    ) -> tuple[dict[str, Any], Path]:
        db_path = self._db_path_for_slug(str(link["db_slug"] or "default"))
        with _connect(db_path) as conn:
            columns = _user_select_columns(conn)
            row = conn.execute(
                f"""SELECT {columns} FROM users
                    WHERE id=? AND username=? COLLATE NOCASE LIMIT 1""",
                (int(link["user_id"]), str(link["username"])),
            ).fetchone()
        if (
            row is None
            or str(row["role"]) != "student"
            or int(row["student_id"] or 0) != int(link["local_student_id"])
        ):
            raise APIError(
                HTTPStatus.UNAUTHORIZED,
                "绑定的学生账号已不存在，请联系老师",
                "inactive_user",
            )
        if (
            not int(row["active"] or 0)
            or not self._roster_account_active(str(row["username"]))
        ):
            raise APIError(
                HTTPStatus.UNAUTHORIZED,
                "绑定的学生账号已停用，请联系老师",
                "inactive_user",
            )
        user = {
            "id": int(row["id"]),
            "username": str(row["username"]),
            "role": str(row["role"]),
            "student_id": row["student_id"],
            "org_id": row["org_id"],
            "db_slug": _normalize_slug(str(link["db_slug"] or "default")),
            "profile_id": (
                int(link["profile_id"])
                if link["profile_id"] is not None
                else None
            ),
        }
        return user, db_path

    def _user_from_guardian_link(
        self, link: dict[str, Any] | sqlite3.Row
    ) -> dict[str, Any]:
        user, db_path = self._local_user_for_guardian_link(link)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._wechat_bindings_connection() as conn:
            conn.execute(
                """UPDATE guardian_wechat_links SET last_login=?
                   WHERE id=? AND openid=?""",
                (now, int(link["id"]), str(link["openid"])),
            )
            conn.commit()
        return self._issue_login_result(user, db_path, detail="wechat_guardian")

    def _user_from_wechat_binding(self, binding: sqlite3.Row) -> dict[str, Any]:
        db_path = self._db_path_for_slug(str(binding["db_slug"] or "default"))
        with _connect(db_path) as conn:
            columns = _user_select_columns(conn)
            row = conn.execute(
                f"""SELECT {columns} FROM users
                    WHERE id=? AND username=? COLLATE NOCASE LIMIT 1""",
                (int(binding["user_id"]), str(binding["username"])),
            ).fetchone()
        if (
            row is None
            or not int(row["active"] or 0)
            or not self._roster_account_active(str(row["username"]))
        ):
            raise APIError(
                HTTPStatus.UNAUTHORIZED,
                "绑定的账号已停用，请联系老师",
                "inactive_user",
            )
        user = {
            "id": int(row["id"]),
            "username": str(row["username"]),
            "role": str(row["role"]),
            "student_id": row["student_id"],
            "org_id": row["org_id"],
        }
        if self._is_platform_admin(user):
            raise APIError(
                HTTPStatus.FORBIDDEN,
                "平台管理员请使用网页版管理后台",
                "platform_admin_forbidden",
            )
        with self._wechat_bindings_connection() as conn:
            conn.execute(
                """UPDATE wechat_bindings SET last_login=?
                   WHERE openid=?""",
                (
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    str(binding["openid"]),
                ),
            )
            conn.commit()
        return self._issue_login_result(user, db_path, detail="wechat")

    def wechat_login(self, code: str) -> dict[str, Any]:
        code = _clean_text(code, 512)
        if not code:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "缺少微信登录凭证",
                "wechat_code_missing",
            )
        session = self._wechat_code_to_session(code)
        openid = str(session["openid"])
        binding = self._wechat_binding(openid)
        guardian_links = self._guardian_links_for_openid(openid)
        valid_guardian_links: list[dict[str, Any]] = []
        invalid_guardian_error: APIError | None = None
        for link in guardian_links:
            try:
                self._local_user_for_guardian_link(link)
            except APIError as exc:
                invalid_guardian_error = exc
                continue
            valid_guardian_links.append(link)
        choices: list[dict[str, Any]] = []
        for link in valid_guardian_links:
            grade = str(link.get("grade") or "")
            teacher = str(link.get("teacher_username") or "老师")
            subtitle = " · ".join(item for item in (grade, teacher) if item)
            choices.append(
                {
                    "id": f"guardian:{int(link['id'])}",
                    "title": str(link.get("display_name") or "学生"),
                    "subtitle": subtitle,
                    "kind": "guardian",
                    "profile_id": int(link["profile_id"]),
                }
            )
        if binding is not None:
            entry, _ = self._roster_account(str(binding["username"]))
            account_title = (
                str(entry.get("display_name") or "").strip() or "账号登录"
            )
            choices.append(
                {
                    "id": "account",
                    "title": account_title,
                    "subtitle": str(binding["username"]),
                    "kind": "account",
                }
            )
        if len(choices) == 1:
            if choices[0]["id"] == "account":
                return self._user_from_wechat_binding(binding)
            return self._user_from_guardian_link(valid_guardian_links[0])
        if len(choices) > 1:
            return {
                "select_required": True,
                "select_ticket": issue_wechat_select_ticket(
                    openid, self.context.token_secret
                ),
                "choices": choices,
            }
        if invalid_guardian_error is not None:
            raise invalid_guardian_error
        return {
            "bind_required": True,
            "bind_ticket": issue_wechat_bind_ticket(
                openid, self.context.token_secret
            ),
        }

    def select_wechat_account(
        self, select_ticket: str, choice_id: str
    ) -> dict[str, Any]:
        openid = read_wechat_select_ticket(
            str(select_ticket or ""), self.context.token_secret
        )
        choice = str(choice_id or "").strip()
        if choice == "account":
            binding = self._wechat_binding(openid)
            if binding is None:
                raise APIError(
                    HTTPStatus.UNAUTHORIZED,
                    "账号绑定已失效，请重新发起微信登录",
                    "wechat_select_expired",
                )
            return self._user_from_wechat_binding(binding)
        if choice.startswith("guardian:"):
            try:
                link_id = int(choice.split(":", 1)[1])
            except Exception as exc:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "请选择要查看的孩子",
                    "invalid_account_choice",
                ) from exc
            with self._wechat_bindings_connection() as conn:
                link = conn.execute(
                    """SELECT l.id, l.openid, l.unionid, l.profile_id,
                              l.db_slug, l.user_id, l.username,
                              l.local_student_id, l.teacher_username,
                              l.active, l.created_at, l.last_login,
                              p.display_name, p.grade, p.school
                       FROM guardian_wechat_links l
                       JOIN student_profiles p ON p.id=l.profile_id
                       WHERE l.id=? AND l.openid=? AND l.active=1
                       LIMIT 1""",
                    (link_id, openid),
                ).fetchone()
            if link is None:
                raise APIError(
                    HTTPStatus.UNAUTHORIZED,
                    "账号绑定已失效，请重新发起微信登录",
                    "wechat_select_expired",
                )
            return self._user_from_guardian_link(link)
        raise APIError(
            HTTPStatus.BAD_REQUEST,
            "请选择要查看的孩子",
            "invalid_account_choice",
        )

    def bind_wechat(
        self, bind_ticket: str, username: str, password: str
    ) -> dict[str, Any]:
        openid = read_wechat_bind_ticket(
            str(bind_ticket or ""), self.context.token_secret
        )
        username = _clean_text(username, 80)
        password = str(password or "")
        if not username or not password:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "请输入现有账号和密码",
                "missing_credentials",
            )
        with self._wechat_bindings_connection() as conn:
            by_openid = conn.execute(
                """SELECT openid, username FROM wechat_bindings
                   WHERE openid=? LIMIT 1""",
                (openid,),
            ).fetchone()
            by_username = conn.execute(
                """SELECT openid, username FROM wechat_bindings
                   WHERE username=? COLLATE NOCASE LIMIT 1""",
                (username,),
            ).fetchone()
        if by_openid is not None and str(by_openid["username"]).lower() != username.lower():
            raise APIError(
                HTTPStatus.CONFLICT,
                "这个微信已经绑定了其他账号",
                "wechat_already_bound",
            )
        if by_username is not None and str(by_username["openid"]) != openid:
            raise APIError(
                HTTPStatus.CONFLICT,
                "这个账号已经绑定了其他微信",
                "account_already_bound",
            )
        result = self.login(username, password)
        user = result["user"]
        if user.get("is_platform_admin"):
            raise APIError(
                HTTPStatus.FORBIDDEN,
                "平台管理员请使用网页版管理后台",
                "platform_admin_forbidden",
            )
        _, db_slug = self._roster_account(username)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._wechat_bindings_connection() as conn:
            if by_openid is not None:
                conn.execute(
                    """UPDATE wechat_bindings
                       SET username=?, user_id=?, db_slug=?, last_login=?
                       WHERE openid=?""",
                    (
                        str(user["username"]),
                        int(user["id"]),
                        _normalize_slug(db_slug),
                        now,
                        openid,
                    ),
                )
            else:
                conn.execute(
                    """INSERT INTO wechat_bindings(
                           openid, unionid, user_id, username, db_slug,
                           created_at, last_login
                       ) VALUES(?,?,?,?,?,?,?)""",
                    (
                        openid,
                        "",
                        int(user["id"]),
                        str(user["username"]),
                        _normalize_slug(db_slug),
                        now,
                        now,
                    ),
                )
            conn.commit()
        self._platform_audit(
            "wechat_bind_success",
            actor_user_id=int(user["id"]),
            actor_role=str(user["role"]),
            target_type="account",
            target_id=str(user["username"]),
            detail="wechat",
        )
        return result

    def register_wechat_teacher(
        self,
        bind_ticket: str,
        display_name: str = "",
        client_ip: str = "",
    ) -> dict[str, Any]:
        openid = read_wechat_bind_ticket(
            str(bind_ticket or ""), self.context.token_secret
        )
        clean_display = _clean_text(display_name, 20) or "知序老师"
        roster_data = self._load_roster()
        if (
            not isinstance(roster_data.get("teachers"), list)
            or not roster_data.get("teachers")
        ):
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "系统名册暂不可用，请稍后重试",
                "roster_unavailable",
            )
        settings = roster_data.get("settings")
        if (
            isinstance(settings, dict)
            and settings.get("allow_teacher_self_register") is False
        ):
            raise APIError(
                HTTPStatus.FORBIDDEN,
                "当前暂未开放自主开通，请联系管理员",
                "self_register_disabled",
            )

        def _run(admin_console: Any, teacher_registry: Any, _ps: Any) -> dict[str, Any]:
            existing = self._wechat_binding(openid)
            if existing is not None:
                bound_db = self._db_path_for_slug(
                    str(existing["db_slug"] or "default")
                )
                with _connect(bound_db) as conn:
                    user_columns = _user_select_columns(conn)
                    bound_row = conn.execute(
                        f"""SELECT {user_columns} FROM users
                            WHERE id=? AND username=? COLLATE NOCASE LIMIT 1""",
                        (int(existing["user_id"]), str(existing["username"])),
                    ).fetchone()
                if (
                    bound_row is not None
                    and str(bound_row["role"] or "") == "teacher"
                ):
                    bound_entry, _ = self._roster_account(
                        str(bound_row["username"])
                    )
                    if not bool(bound_entry.get("is_admin")):
                        return self._user_from_wechat_binding(existing)
                raise APIError(
                    HTTPStatus.CONFLICT,
                    "这个微信已经绑定了其他账号",
                    "wechat_already_bound",
                )

            self._check_teacher_register_rate_limit(client_ip)

            roster = teacher_registry.load(force=True)
            if not roster.get("teachers"):
                raise APIError(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    "系统名册暂不可用，请稍后重试",
                    "roster_unavailable",
                )

            username = ""
            with self._wechat_bindings_connection() as conn:
                for _ in range(10):
                    candidate = f"wx_{secrets.token_hex(4)}"
                    valid, _ = teacher_registry.validate_new_username(candidate)
                    if not valid:
                        continue
                    taken = conn.execute(
                        """SELECT 1 FROM wechat_bindings
                           WHERE username=? COLLATE NOCASE LIMIT 1""",
                        (candidate,),
                    ).fetchone()
                    if taken is None:
                        username = candidate
                        break
            if not username:
                raise APIError(
                    HTTPStatus.SERVICE_UNAVAILABLE,
                    "暂未能分配账号，请稍后重试",
                    "username_generation_failed",
                )

            random_password = secrets.token_urlsafe(18)
            ok, err = admin_console.create_teacher(
                clean_display,
                username,
                random_password,
                note="微信一键开通",
                personal=True,
            )
            if not ok:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    err or "开通老师账号失败",
                    "register_teacher_failed",
                )

            slug = teacher_registry.find_slug(username)
            if not slug:
                raise APIError(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "老师空间创建未完成，请重试",
                    "teacher_slug_missing",
                )
            teacher_registry.update_teacher(slug, note="微信一键开通")

            db_path = self._db_path_for_slug(slug)
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with _connect(db_path) as conn:
                if _column_exists(conn, "users", "must_change_password"):
                    conn.execute(
                        """UPDATE users SET must_change_password=0
                           WHERE role='teacher' AND username=? COLLATE NOCASE""",
                        (username,),
                    )
                    conn.commit()
                user_columns = _user_select_columns(conn)
                row = conn.execute(
                    f"""SELECT {user_columns} FROM users
                        WHERE role='teacher' AND username=? COLLATE NOCASE
                        LIMIT 1""",
                    (username,),
                ).fetchone()
            if row is None:
                raise APIError(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    "老师账号创建失败，请重试",
                    "teacher_user_missing",
                )

            with self._wechat_bindings_connection() as conn:
                conn.execute(
                    """INSERT INTO wechat_bindings(
                           openid, unionid, user_id, username, db_slug,
                           created_at, last_login
                       ) VALUES(?,?,?,?,?,?,?)""",
                    (
                        openid,
                        "",
                        int(row["id"]),
                        str(row["username"]),
                        _normalize_slug(slug),
                        now,
                        now,
                    ),
                )
                conn.commit()

            user = {
                "id": int(row["id"]),
                "username": str(row["username"]),
                "role": str(row["role"]),
                "student_id": row["student_id"],
                "org_id": row["org_id"],
            }
            self._platform_audit(
                "wechat_teacher_register",
                actor_user_id=int(user["id"]),
                actor_role="teacher",
                target_type="teacher_account",
                target_id=slug,
                detail=f"username={user['username']}",
            )
            return self._issue_login_result(
                user, db_path, detail="wechat_teacher_register"
            )

        return self._with_teacher_provisioning(
            _run, actor_role="wechat_self_register"
        )

    def _local_user_for_guardian_invite(
        self,
        *,
        db_slug: str,
        user_id: int,
        username: str,
        local_student_id: int,
    ) -> tuple[dict[str, Any], Path]:
        db_path = self._db_path_for_slug(db_slug)
        with _connect(db_path) as conn:
            columns = _user_select_columns(conn)
            row = conn.execute(
                f"""SELECT {columns} FROM users
                    WHERE id=? AND username=? COLLATE NOCASE LIMIT 1""",
                (int(user_id), str(username)),
            ).fetchone()
        if (
            row is None
            or str(row["role"]) != "student"
            or int(row["student_id"] or 0) != int(local_student_id)
        ):
            raise APIError(
                HTTPStatus.CONFLICT,
                "学生账号已不存在，请老师重新生成绑定码",
                "student_account_not_found",
            )
        if (
            not int(row["active"] or 0)
            or not self._roster_account_active(str(row["username"]))
        ):
            raise APIError(
                HTTPStatus.CONFLICT,
                "学生账号已停用，请联系老师",
                "inactive_user",
            )
        user = {
            "id": int(row["id"]),
            "username": str(row["username"]),
            "role": str(row["role"]),
            "student_id": row["student_id"],
            "org_id": row["org_id"],
            "db_slug": _normalize_slug(db_slug),
        }
        return user, db_path

    def create_guardian_invite(
        self,
        user: dict[str, Any],
        student_id: int,
        *,
        auto_create_account: bool = False,
    ) -> dict[str, Any]:
        self._require_teacher(user)
        now = datetime.now()
        now_text = now.strftime("%Y-%m-%d %H:%M:%S")
        with _connect(self._user_db_path(user)) as conn:
            row = conn.execute(
                """SELECT s.id, s.name, COALESCE(s.grade,'') grade,
                          COALESCE(s.school,'') school,
                          COALESCE(s.status,'在读') status,
                          u.id user_id, u.username, u.active
                   FROM students s
                   LEFT JOIN users u ON u.student_id=s.id AND u.role='student'
                   WHERE s.id=?
                   ORDER BY u.id LIMIT 1""",
                (int(student_id),),
            ).fetchone()
            if row is not None and row["user_id"] is None and auto_create_account:
                if str(row["status"] or "在读") != "在读":
                    raise APIError(
                        HTTPStatus.CONFLICT,
                        "只有在读学生可以生成家长绑定码",
                        "student_not_active",
                    )
                conn.execute("BEGIN IMMEDIATE")
                try:
                    existing_user = conn.execute(
                        """SELECT id, username, active FROM users
                           WHERE student_id=? AND role='student'
                           ORDER BY id LIMIT 1""",
                        (int(student_id),),
                    ).fetchone()
                    if existing_user is None:
                        auto_username = ""
                        for _ in range(10):
                            candidate = f"stu_{int(student_id)}_{secrets.token_hex(2)}"
                            if (
                                conn.execute(
                                    "SELECT 1 FROM users WHERE username=? COLLATE NOCASE LIMIT 1",
                                    (candidate,),
                                ).fetchone()
                                is None
                            ):
                                auto_username = candidate
                                break
                        if not auto_username:
                            auto_username = f"stu_{int(student_id)}_{int(time.time())}"
                        insert_columns = [
                            "username",
                            "password_hash",
                            "role",
                            "student_id",
                            "active",
                            "must_change_password",
                            "created_at",
                            "note",
                        ]
                        insert_values: list[Any] = [
                            auto_username,
                            hash_password(secrets.token_urlsafe(12)),
                            "student",
                            int(student_id),
                            1,
                            1,
                            now_text,
                            "家长绑定自动开户",
                        ]
                        if _column_exists(conn, "users", "org_id"):
                            insert_columns.insert(3, "org_id")
                            insert_values.insert(
                                3,
                                int(user["org_id"])
                                if user.get("org_id") is not None
                                else None,
                            )
                        placeholders = ", ".join("?" for _ in insert_columns)
                        conn.execute(
                            f"""INSERT INTO users({", ".join(insert_columns)})
                                VALUES({placeholders})""",
                            insert_values,
                        )
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                row = conn.execute(
                    """SELECT s.id, s.name, COALESCE(s.grade,'') grade,
                              COALESCE(s.school,'') school,
                              COALESCE(s.status,'在读') status,
                              u.id user_id, u.username, u.active
                       FROM students s
                       LEFT JOIN users u ON u.student_id=s.id AND u.role='student'
                       WHERE s.id=?
                       ORDER BY u.id LIMIT 1""",
                    (int(student_id),),
                ).fetchone()
        if row is None or row["user_id"] is None:
            raise APIError(
                HTTPStatus.CONFLICT,
                "请先在账号管理中为这个学生创建账号",
                "student_account_required",
            )
        if not int(row["active"] or 0):
            raise APIError(
                HTTPStatus.CONFLICT,
                "学生账号已停用，请先启用账号",
                "inactive_user",
            )
        db_slug = _normalize_slug(
            str(user.get("db_slug") or "default")
        )
        code = _new_guardian_code()
        expires_text = (now + timedelta(hours=GUARDIAN_INVITE_TTL_HOURS)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        with self._wechat_bindings_connection() as conn:
            existing = conn.execute(
                """SELECT profile_id FROM guardian_wechat_links
                   WHERE db_slug=? AND user_id=? AND active=1
                   ORDER BY id LIMIT 1""",
                (db_slug, int(row["user_id"])),
            ).fetchone()
            conn.execute(
                """UPDATE student_bind_invites SET expires_at=?
                   WHERE db_slug=? AND user_id=?
                     AND used_at='' AND expires_at>?""",
                (now_text, db_slug, int(row["user_id"]), now_text),
            )
            conn.execute(
                """INSERT INTO student_bind_invites(
                       code_hash, db_slug, user_id, username,
                       local_student_id, teacher_username, display_name,
                       grade, school, profile_id, expires_at, created_at
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    _guardian_code_hash(code),
                    db_slug,
                    int(row["user_id"]),
                    str(row["username"]),
                    int(row["id"]),
                    str(user["username"]),
                    str(row["name"]),
                    str(row["grade"] or ""),
                    str(row["school"] or ""),
                    int(existing["profile_id"]) if existing else None,
                    expires_text,
                    now_text,
                ),
            )
            conn.commit()
        self._platform_audit(
            "guardian_invite_created",
            actor_user_id=int(user["id"]),
            actor_role="teacher",
            org_id=int(user["org_id"]) if user.get("org_id") is not None else None,
            target_type="student",
            target_id=int(student_id),
            detail=f"username={row['username']}",
        )
        return {
            "code": code,
            "expires_at": expires_text,
            "student_name": str(row["name"]),
            "grade": str(row["grade"] or ""),
            "school": str(row["school"] or ""),
            "teacher_name": str(user["username"]),
        }

    def preview_guardian_invite(
        self, bind_ticket: str, code: str
    ) -> dict[str, Any]:
        openid = read_wechat_bind_ticket(
            str(bind_ticket or ""), self.context.token_secret
        )
        if self._guardian_bind_locked(openid):
            raise APIError(
                HTTPStatus.TOO_MANY_REQUESTS,
                "绑定码尝试次数过多，请稍后再试",
                "guardian_bind_locked",
            )
        normalized = _normalize_guardian_code(code)
        if len(normalized) != 10:
            self._record_guardian_attempt(openid, False)
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "请输入老师发给您的 10 位绑定码",
                "invalid_guardian_code",
            )
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._wechat_bindings_connection() as conn:
            row = conn.execute(
                """SELECT * FROM student_bind_invites
                   WHERE code_hash=? LIMIT 1""",
                (_guardian_code_hash(normalized),),
            ).fetchone()
        if (
            row is None
            or str(row["used_at"] or "")
            or str(row["expires_at"] or "") < now_text
        ):
            self._record_guardian_attempt(openid, False)
            raise APIError(
                HTTPStatus.GONE,
                "绑定码无效或已过期，请老师重新生成",
                "guardian_invite_expired",
            )
        self._record_guardian_attempt(openid, True)
        profiles = self._guardian_profiles_for_openid(openid)
        return {
            "student_name": str(row["display_name"]),
            "grade": str(row["grade"] or ""),
            "school": str(row["school"] or ""),
            "teacher_name": str(row["teacher_username"] or ""),
            "expires_at": str(row["expires_at"]),
            "profiles": profiles,
            "suggested_profile_id": (
                int(row["profile_id"]) if row["profile_id"] is not None else None
            ),
            "requires_profile_choice": (
                row["profile_id"] is None and bool(profiles)
            ),
            "can_create_new": row["profile_id"] is None,
        }

    def accept_guardian_invite(
        self,
        bind_ticket: str,
        code: str,
        profile_id: int | None = None,
        create_new: bool = False,
    ) -> dict[str, Any]:
        openid = read_wechat_bind_ticket(
            str(bind_ticket or ""), self.context.token_secret
        )
        if self._guardian_bind_locked(openid):
            raise APIError(
                HTTPStatus.TOO_MANY_REQUESTS,
                "绑定码尝试次数过多，请稍后再试",
                "guardian_bind_locked",
            )
        normalized = _normalize_guardian_code(code)
        if len(normalized) != 10:
            self._record_guardian_attempt(openid, False)
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "请输入老师发给您的 10 位绑定码",
                "invalid_guardian_code",
            )
        now = datetime.now()
        now_text = now.strftime("%Y-%m-%d %H:%M:%S")
        invite: dict[str, Any] | None = None
        selected_profile_id: int | None = None
        reused_link_id: int | None = None
        try:
            with self._wechat_bindings_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    """SELECT * FROM student_bind_invites
                       WHERE code_hash=? LIMIT 1""",
                    (_guardian_code_hash(normalized),),
                ).fetchone()
                if row is None:
                    raise APIError(
                        HTTPStatus.GONE,
                        "绑定码无效或已过期，请老师重新生成",
                        "guardian_invite_expired",
                    )
                invite = dict(row)
                if str(row["used_at"] or ""):
                    raise APIError(
                        HTTPStatus.GONE,
                        "绑定码已经被使用，请老师重新生成",
                        "guardian_invite_used",
                    )
                if str(row["expires_at"] or "") < now_text:
                    raise APIError(
                        HTTPStatus.GONE,
                        "绑定码已过期，请老师重新生成",
                        "guardian_invite_expired",
                    )

                self._local_user_for_guardian_invite(
                    db_slug=str(row["db_slug"]),
                    user_id=int(row["user_id"]),
                    username=str(row["username"]),
                    local_student_id=int(row["local_student_id"]),
                )

                if reused_link_id is None:
                    invite_profile_id = (
                        int(row["profile_id"])
                        if row["profile_id"] is not None
                        else None
                    )
                    if invite_profile_id is not None:
                        profile = conn.execute(
                            "SELECT id FROM student_profiles WHERE id=?",
                            (invite_profile_id,),
                        ).fetchone()
                        if profile is None:
                            raise APIError(
                                HTTPStatus.CONFLICT,
                                "孩子档案已不存在，请老师重新生成绑定码",
                                "student_profile_not_found",
                            )
                        selected_profile_id = invite_profile_id
                    elif profile_id is not None:
                        owned = conn.execute(
                            """SELECT 1 FROM student_profiles p
                               JOIN guardian_wechat_links l
                                 ON l.profile_id=p.id
                               WHERE p.id=? AND l.openid=? AND l.active=1
                               LIMIT 1""",
                            (int(profile_id), openid),
                        ).fetchone()
                        if owned is None:
                            raise APIError(
                                HTTPStatus.FORBIDDEN,
                                "不能绑定到不属于您的孩子",
                                "student_profile_forbidden",
                            )
                        selected_profile_id = int(profile_id)
                    else:
                        existing_profiles = conn.execute(
                            """SELECT 1 FROM guardian_wechat_links
                               WHERE openid=? AND active=1 LIMIT 1""",
                            (openid,),
                        ).fetchone()
                        if existing_profiles is not None and not create_new:
                            raise APIError(
                                HTTPStatus.CONFLICT,
                                "请选择要绑定到哪个孩子",
                                "profile_choice_required",
                            )
                        cur = conn.execute(
                            """INSERT INTO student_profiles(
                                   display_name, grade, school, status,
                                   created_at, updated_at
                               ) VALUES(?,?,?,?,?,?)""",
                            (
                                str(row["display_name"]),
                                str(row["grade"] or ""),
                                str(row["school"] or ""),
                                "active",
                                now_text,
                                now_text,
                            ),
                        )
                        selected_profile_id = int(cur.lastrowid)

                    other_link = conn.execute(
                        """SELECT id, profile_id FROM guardian_wechat_links
                           WHERE db_slug=? AND user_id=? LIMIT 1""",
                        (row["db_slug"], int(row["user_id"])),
                    ).fetchone()
                    if (
                        other_link is not None
                        and int(other_link["profile_id"]) != int(selected_profile_id)
                    ):
                        raise APIError(
                            HTTPStatus.CONFLICT,
                            "这个学生账号已经绑定到另一个孩子，请联系老师处理",
                            "student_already_linked",
                        )
                    current = conn.execute(
                        """SELECT id FROM guardian_wechat_links
                           WHERE db_slug=? AND user_id=? AND openid=?
                           LIMIT 1""",
                        (row["db_slug"], int(row["user_id"]), openid),
                    ).fetchone()
                    if current is None:
                        conn.execute(
                            """INSERT INTO guardian_wechat_links(
                                   openid, unionid, profile_id, db_slug,
                                   user_id, username, local_student_id,
                                   teacher_username, active, created_at,
                                   last_login
                               ) VALUES(?,?,?,?,?,?,?,?,1,?,'')""",
                            (
                                openid,
                                "",
                                int(selected_profile_id),
                                str(row["db_slug"]),
                                int(row["user_id"]),
                                str(row["username"]),
                                int(row["local_student_id"]),
                                str(row["teacher_username"] or ""),
                                now_text,
                            ),
                        )
                    else:
                        conn.execute(
                            """UPDATE guardian_wechat_links
                               SET profile_id=?, active=1, teacher_username=?
                               WHERE id=?""",
                            (
                                int(selected_profile_id),
                                str(row["teacher_username"] or ""),
                                int(current["id"]),
                            ),
                        )
                    conn.execute(
                        """UPDATE student_profiles
                           SET display_name=CASE
                                   WHEN TRIM(COALESCE(display_name,''))=''
                                   THEN ? ELSE display_name END,
                               grade=CASE WHEN TRIM(COALESCE(grade,''))=''
                                          THEN ? ELSE grade END,
                               school=CASE WHEN TRIM(COALESCE(school,''))=''
                                           THEN ? ELSE school END,
                               updated_at=?
                           WHERE id=?""",
                        (
                            str(row["display_name"]),
                            str(row["grade"] or ""),
                            str(row["school"] or ""),
                            now_text,
                            int(selected_profile_id),
                        ),
                    )
                    conn.execute(
                        """UPDATE student_bind_invites
                           SET used_at=?, used_by_openid=?
                           WHERE id=?""",
                        (now_text, openid, int(row["id"])),
                    )
                conn.commit()
        except APIError:
            self._record_guardian_attempt(openid, False)
            raise
        except Exception:
            self._record_guardian_attempt(openid, False)
            raise

        self._record_guardian_attempt(openid, True)
        if invite is None or selected_profile_id is None:
            raise APIError(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "绑定失败，请稍后重试",
                "guardian_bind_failed",
            )
        with self._wechat_bindings_connection() as conn:
            link = conn.execute(
                """SELECT l.id, l.openid, l.unionid, l.profile_id,
                          l.db_slug, l.user_id, l.username,
                          l.local_student_id, l.teacher_username,
                          l.active, l.created_at, l.last_login,
                          p.display_name, p.grade, p.school
                   FROM guardian_wechat_links l
                   JOIN student_profiles p ON p.id=l.profile_id
                   WHERE l.db_slug=? AND l.user_id=? AND l.openid=?
                   LIMIT 1""",
                (str(invite["db_slug"]), int(invite["user_id"]), openid),
            ).fetchone()
        if link is None:
            raise APIError(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                "绑定失败，请稍后重试",
                "guardian_bind_failed",
            )
        self._platform_audit(
            "guardian_bind_success",
            actor_user_id=int(invite["user_id"]),
            actor_role="student",
            target_type="student",
            target_id=int(invite["local_student_id"]),
            detail=f"teacher={invite['teacher_username']}",
        )
        return self._user_from_guardian_link(link)

    def login(self, username: str, password: str) -> dict[str, Any]:
        username = _clean_text(username, 80)
        password = str(password or "")
        if not username or not password:
            raise APIError(HTTPStatus.BAD_REQUEST, "请输入账号和密码", "missing_credentials")
        db_path = self._db_path_for_username(username)
        remaining = self._login_lock_remaining(username, db_path)
        if remaining:
            self._platform_audit(
                "login_failed",
                actor_role="anonymous",
                target_type="account",
                target_id=username,
                detail="locked",
            )
            raise APIError(
                HTTPStatus.TOO_MANY_REQUESTS,
                f"登录失败次数过多，请在 {max(1, (remaining + 59) // 60)} 分钟后重试",
                "login_locked",
            )
        with _connect(db_path) as conn:
            user_columns = _user_select_columns(conn, include_password=True)
            row = conn.execute(
                f"""SELECT {user_columns}
                    FROM users WHERE username=? COLLATE NOCASE LIMIT 1""",
                (username,),
            ).fetchone()
        valid_password = row is not None and verify_password(password, row["password_hash"])
        if row is None or not valid_password:
            self._record_login_attempt(username, False, db_path)
            remaining = self._login_lock_remaining(username, db_path)
            self._platform_audit(
                "login_failed",
                actor_role="anonymous",
                org_id=(
                    int(row["org_id"])
                    if row is not None and row["org_id"] is not None
                    else None
                ),
                target_type="account",
                target_id=username,
                detail="locked" if remaining else "invalid_credentials",
            )
            time.sleep(0.2)
            if remaining:
                raise APIError(
                    HTTPStatus.TOO_MANY_REQUESTS,
                    f"账号或密码错误。登录已暂时锁定 {max(1, (remaining + 59) // 60)} 分钟",
                    "login_locked",
                )
            raise APIError(HTTPStatus.UNAUTHORIZED, "账号或密码错误", "invalid_credentials")
        if not int(row["active"] or 0) or not self._roster_account_active(
            str(row["username"])
        ):
            self._platform_audit(
                "login_failed",
                actor_user_id=int(row["id"]),
                actor_role=str(row["role"]),
                org_id=int(row["org_id"]) if row["org_id"] is not None else None,
                target_type="account",
                target_id=username,
                detail="inactive",
            )
            raise APIError(HTTPStatus.UNAUTHORIZED, "账号已停用，请联系老师", "inactive_user")
        user = {
            "id": int(row["id"]),
            "username": str(row["username"]),
            "role": str(row["role"]),
            "student_id": row["student_id"],
            "org_id": row["org_id"],
        }
        self._record_login_attempt(str(row["username"]), True, db_path)
        self._clear_login_failures(str(row["username"]), db_path)
        with _connect(db_path) as conn:
            if _column_exists(conn, "users", "last_login"):
                conn.execute(
                    "UPDATE users SET last_login=? WHERE id=?",
                    (
                        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        int(row["id"]),
                    ),
                )
                conn.commit()
        return self._issue_login_result(user, db_path, detail="password")

    def demo_login(self, role: str, client_ip: str = "") -> dict[str, Any]:
        self._check_demo_rate_limit(client_ip)
        requested_role = str(role or "").strip().lower()
        if requested_role not in {"teacher", "parent"}:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "体验身份无效",
                "invalid_demo_role",
            )
        roster = self._load_roster()
        review_entry = next(
            (
                item
                for item in roster.get("teachers", [])
                if isinstance(item, dict)
                and bool(item.get("review_mode"))
                and bool(item.get("active", True))
            ),
            None,
        )
        if review_entry is None:
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "体验数据暂未准备好，请稍后再试",
                "demo_unavailable",
            )
        slug = _normalize_slug(str(review_entry.get("slug") or ""))
        if slug == "default":
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "体验数据配置不完整，请稍后再试",
                "demo_unavailable",
            )
        role_name = "teacher" if requested_role == "teacher" else "student"
        db_path = self._db_path_for_slug(slug)
        if not db_path.is_file():
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "体验数据暂未准备好，请稍后再试",
                "demo_unavailable",
            )
        with _connect(db_path) as conn:
            columns = _user_select_columns(conn)
            row = conn.execute(
                f"""SELECT {columns} FROM users
                    WHERE role=? AND active=1
                    ORDER BY CASE WHEN student_id IS NULL THEN 1 ELSE 0 END, id
                    LIMIT 1""",
                (role_name,),
            ).fetchone()
        if row is None:
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "体验账号暂不可用，请稍后再试",
                "demo_unavailable",
            )
        _, mapped_slug = self._roster_account(str(row["username"]))
        if _normalize_slug(mapped_slug) != slug:
            raise APIError(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "体验账号配置不完整，请稍后再试",
                "demo_unavailable",
            )
        user = {
            "id": int(row["id"]),
            "username": str(row["username"]),
            "role": str(row["role"]),
            "student_id": row["student_id"],
            "org_id": row["org_id"],
            "login_method": (
                "wechat_guardian" if requested_role == "parent" else "demo"
            ),
        }
        return self._issue_login_result(
            user,
            db_path,
            detail=f"demo_{requested_role}",
            demo_mode=True,
        )

    def public_user(self, user: dict[str, Any]) -> dict[str, Any]:
        is_platform_admin = self._is_platform_admin(user)
        is_guardian = (
            user["role"] == "student"
            and user.get("login_method") == "wechat_guardian"
        )
        result = {
            "id": int(user["id"]),
            "username": str(user["username"]),
            "role": str(user["role"]),
            "student_id": user.get("student_id"),
            "display_name": str(user["username"]),
            "role_label": (
                "平台管理员"
                if is_platform_admin
                else (
                    "老师"
                    if user["role"] == "teacher"
                    else ("家长" if is_guardian else "学生")
                )
            ),
            "is_platform_admin": is_platform_admin,
            "demo_mode": bool(user.get("demo_mode")),
        }
        if user.get("login_method"):
            result["login_method"] = str(user["login_method"])
        if user.get("profile_id"):
            result["profile_id"] = int(user["profile_id"])
        with _connect(self._user_db_path(user)) as conn:
            account = conn.execute(
                """SELECT COALESCE(must_change_password,0) must_change_password,
                          COALESCE(last_login,'') last_login
                   FROM users WHERE id=?""",
                (int(user["id"]),),
            ).fetchone()
        if account:
            result["must_change_password"] = bool(account["must_change_password"])
            result["last_login"] = str(account["last_login"] or "")
        if user["role"] == "teacher":
            entry, _ = self._roster_account(str(user["username"]))
            roster_display = str(entry.get("display_name") or "").strip()
            if roster_display:
                result["display_name"] = roster_display
        if user.get("student_id"):
            with _connect(self._user_db_path(user)) as conn:
                student = conn.execute(
                    "SELECT name, grade, school FROM students WHERE id=?",
                    (int(user["student_id"]),),
                ).fetchone()
            if student:
                result["display_name"] = str(student["name"])
                result["grade"] = str(student["grade"] or "")
                result["school"] = str(student["school"] or "")
        if user["role"] == "student":
            _, db_slug = self._roster_account(str(user["username"]))
            normalized_slug = _normalize_slug(db_slug)
            roster = self._load_roster()
            for entry in roster.get("teachers", []):
                if (
                    isinstance(entry, dict)
                    and _normalize_slug(str(entry.get("slug") or ""))
                    == normalized_slug
                ):
                    result["teacher_username"] = str(
                        entry.get("username") or ""
                    )
                    break
        return result

    def authenticate(self, payload: dict[str, Any]) -> dict[str, Any]:
        token_username = str(payload.get("username") or "").strip()
        db_path = (
            self._db_path_for_username(token_username)
            if token_username
            else self.context.db_path
        )
        with _connect(db_path) as conn:
            user_columns = _user_select_columns(conn)
            row = conn.execute(
                f"SELECT {user_columns} FROM users WHERE id=? LIMIT 1",
                (int(payload["sub"]),),
            ).fetchone()
        if (
            row is None
            or not int(row["active"] or 0)
            or not self._roster_account_active(str(row["username"]))
        ):
            raise APIError(HTTPStatus.UNAUTHORIZED, "账号已停用，请重新登录", "inactive_user")
        user = {
            "id": int(row["id"]),
            "username": str(row["username"]),
            "role": str(row["role"]),
            "student_id": row["student_id"],
            "org_id": row["org_id"],
            "login_method": payload.get("login_method"),
            "demo_mode": bool(payload.get("demo_mode")),
        }
        if token_username and str(row["username"]).lower() != token_username.lower():
            raise APIError(HTTPStatus.UNAUTHORIZED, "登录已失效，请重新登录", "unauthorized")
        _, db_slug = self._roster_account(str(row["username"]))
        if user["demo_mode"]:
            entry, _ = self._roster_account(str(row["username"]))
            normalized_slug = _normalize_slug(db_slug)
            root = (self.context.data_root or self.context.db_path.parent).resolve()
            expected_db = (
                root / "teachers" / normalized_slug / "scores.db"
            ).resolve()
            if (
                not entry.get("review_mode")
                or normalized_slug == "default"
                or db_path.resolve() != expected_db
            ):
                raise APIError(
                    HTTPStatus.UNAUTHORIZED,
                    "体验登录已失效，请重新进入",
                    "invalid_demo_session",
                )
        user["db_slug"] = _normalize_slug(db_slug)
        return user

    def _require_teacher(self, user: dict[str, Any]) -> None:
        if user["role"] != "teacher":
            raise APIError(HTTPStatus.FORBIDDEN, "只有老师可以执行这个操作", "teacher_required")
        self._require_content_access(user)

    def _course_select(self) -> str:
        return """
            SELECT p.id, p.class_id, p.student_id, p.target_type, p.plan_date,
                   p.start, p.end,
                   COALESCE(NULLIF(p.subject,''), c.subject, s.subject, '') AS subject,
                   COALESCE(p.location,'') AS location, p.location_id,
                   COALESCE(p.note,'') AS note, p.status, p.completed_at, p.updated_at,
                   CASE WHEN p.target_type='一对一'
                        THEN COALESCE(s.name, '(未指定学生)')
                        ELSE COALESCE(c.name, '(未指定班级)') END AS target_name,
                   CASE WHEN p.target_type='一对一'
                        THEN COALESCE(s.total_hours, 0) ELSE 0 END AS total_hours
            FROM plans p
            LEFT JOIN classes c ON p.target_type='班级' AND c.id=p.class_id
            LEFT JOIN one_to_one_students s
                   ON p.target_type='一对一' AND s.id=p.student_id
        """

    def _student_filter(self) -> str:
        return """
            (
                (p.target_type='班级' AND p.class_id IN
                    (SELECT class_id FROM class_members WHERE student_id=?))
                OR
                (p.target_type='一对一' AND p.student_id IN
                    (SELECT id FROM one_to_one_students WHERE student_id=?))
            )
        """

    def _decorate_course(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        for key in (
            "id",
            "class_id",
            "student_id",
            "location_id",
            "total_hours",
        ):
            if item.get(key) is not None:
                item[key] = int(item[key])
        item["target_type_label"] = "班级课" if item.get("target_type") == TARGET_CLASS else "一对一"
        item["is_done"] = item.get("status") == STATUS_DONE
        item["can_complete"] = item.get("status") in {STATUS_PENDING, STATUS_LEAVE}
        item["date_label"] = _date_label(_parse_date(item.get("plan_date")))
        item["time_label"] = f"{item.get('start') or ''}–{item.get('end') or ''}"
        item["lesson_charge"] = None
        return item

    def list_courses(
        self, user: dict[str, Any], scope: str, anchor_text: str | None
    ) -> dict[str, Any]:
        self._require_content_access(user)
        anchor = _parse_date(anchor_text, date.today())
        start, end = _scope_range(scope, anchor)
        sql = self._course_select() + """
            WHERE p.plan_date BETWEEN ? AND ? AND p.status!='调课'
        """
        params: list[Any] = [str(start), str(end)]
        if user["role"] == "student":
            if not user.get("student_id"):
                raise APIError(HTTPStatus.FORBIDDEN, "学生账号未绑定学生档案", "student_unbound")
            sql += " AND " + self._student_filter()
            params.extend([int(user["student_id"]), int(user["student_id"])])
        sql += " ORDER BY p.plan_date, p.start, p.id"
        with _connect(self._user_db_path(user)) as conn:
            rows = conn.execute(sql, params).fetchall()
            courses = [self._decorate_course(row) for row in rows]
            self._annotate_plan_attendance(conn, courses, user)
            self._annotate_feedback_summaries(conn, courses, user)
            self._annotate_lesson_charges(conn, courses, user)
        days = []
        for offset in range((end - start).days + 1):
            day = start + timedelta(days=offset)
            days.append(
                {
                    "date": str(day),
                    "weekday": WEEKDAYS[day.weekday()],
                    "day": day.day,
                    "is_today": day == date.today(),
                    "count": sum(1 for item in courses if item["plan_date"] == str(day)),
                }
            )
        labels = {"today": "今天", "week": "本周", "month": "本月"}
        return {
            "scope": scope,
            "range": {
                "start": str(start),
                "end": str(end),
                "label": f"{labels[scope]} · {_date_label(anchor)}",
                "days": days,
            },
            "courses": courses,
        }

    def get_course(self, user: dict[str, Any], course_id: int) -> dict[str, Any]:
        self._require_content_access(user)
        sql = self._course_select() + " WHERE p.id=?"
        params: list[Any] = [int(course_id)]
        if user["role"] == "student":
            if not user.get("student_id"):
                raise APIError(HTTPStatus.FORBIDDEN, "学生账号未绑定学生档案", "student_unbound")
            sql += " AND " + self._student_filter()
            params.extend([int(user["student_id"]), int(user["student_id"])])
        with _connect(self._user_db_path(user)) as conn:
            row = conn.execute(sql, params).fetchone()
            if row is not None:
                course = self._decorate_course(row)
                self._annotate_plan_attendance(conn, [course], user, include_members=True)
                self._annotate_feedback_summaries(conn, [course], user)
                self._annotate_lesson_charges(conn, [course], user)
        if row is None:
            raise APIError(HTTPStatus.NOT_FOUND, "课程不存在或无权查看", "course_not_found")
        return {"course": course}

    def _feedback_course_row(
        self,
        conn: sqlite3.Connection,
        user: dict[str, Any],
        course_id: int,
    ) -> sqlite3.Row | None:
        sql = self._course_select() + " WHERE p.id=?"
        params: list[Any] = [int(course_id)]
        if user["role"] == "student":
            student_id = int(user.get("student_id") or 0)
            if not student_id:
                raise APIError(
                    HTTPStatus.FORBIDDEN,
                    "学生账号未绑定学生档案",
                    "student_unbound",
                )
            sql += " AND " + self._student_filter()
            params.extend([student_id, student_id])
        return conn.execute(sql, params).fetchone()

    def _decorate_feedback(
        self,
        row: sqlite3.Row | dict[str, Any],
        *,
        can_edit: bool,
        recipient_count: int = 0,
    ) -> dict[str, Any]:
        result = dict(row)
        for key in ("id", "plan_id"):
            if result.get(key) is not None:
                result[key] = int(result[key])
        result.pop("teacher_user_id", None)
        status = str(result.get("status") or "draft")
        result["status"] = status
        result["status_label"] = "已发布" if status == "published" else "草稿"
        result["can_edit"] = bool(can_edit)
        result["recipient_count"] = int(recipient_count or 0)
        published_at = str(result.get("published_at") or "")
        updated_at = str(result.get("updated_at") or "")
        result["updated_after_publish"] = bool(
            published_at and updated_at and updated_at > published_at
        )
        return result

    @staticmethod
    def _ensure_plan_attendance_schema(conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS plan_attendance(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                plan_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT '出勤',
                note TEXT DEFAULT '',
                updated_at TEXT DEFAULT '',
                UNIQUE(plan_id, student_id)
            );
            CREATE INDEX IF NOT EXISTS idx_plan_attendance_student
                ON plan_attendance(student_id, status);
            """
        )

    def _annotate_plan_attendance(
        self,
        conn: sqlite3.Connection,
        courses: list[dict[str, Any]],
        user: dict[str, Any],
        *,
        include_members: bool = False,
    ) -> None:
        class_courses = [
            item for item in courses if item.get("target_type") == TARGET_CLASS
        ]
        if not class_courses:
            return
        has_table = _table_exists(conn, "plan_attendance")
        leave_map: dict[int, list[int]] = {}
        if has_table:
            placeholders = ",".join("?" for _ in class_courses)
            plan_ids = [int(item["id"]) for item in class_courses]
            rows = conn.execute(
                f"""SELECT plan_id, student_id
                    FROM plan_attendance
                    WHERE plan_id IN ({placeholders}) AND status='请假'""",
                plan_ids,
            ).fetchall()
            for row in rows:
                leave_map.setdefault(int(row["plan_id"]), []).append(
                    int(row["student_id"])
                )
        if user["role"] == "student":
            sid = int(user.get("student_id") or 0)
            for item in class_courses:
                is_leave = sid > 0 and sid in leave_map.get(int(item["id"]), [])
                item["is_leave"] = is_leave
                item["my_attendance_status"] = "请假" if is_leave else "出勤"
            return

        members_by_class: dict[int, list[dict[str, Any]]] = {}
        if include_members:
            class_ids = sorted(
                {
                    int(item["class_id"])
                    for item in class_courses
                    if item.get("class_id") is not None
                }
            )
            if class_ids:
                c_placeholders = ",".join("?" for _ in class_ids)
                for row in conn.execute(
                    f"""SELECT cm.class_id, s.id student_id, s.name
                        FROM class_members cm
                        JOIN students s ON s.id=cm.student_id
                        WHERE cm.class_id IN ({c_placeholders})
                        ORDER BY s.name, s.id""",
                    class_ids,
                ).fetchall():
                    members_by_class.setdefault(int(row["class_id"]), []).append(
                        {"student_id": int(row["student_id"]), "name": str(row["name"])}
                    )
        for item in class_courses:
            leave_ids = leave_map.get(int(item["id"]), [])
            item["leave_student_ids"] = leave_ids
            item["leave_count"] = len(leave_ids)
            if include_members and item.get("class_id") is not None:
                leave_set = set(leave_ids)
                item["attendance_members"] = [
                    {
                        "student_id": m["student_id"],
                        "name": m["name"],
                        "status": "请假" if m["student_id"] in leave_set else "出勤",
                    }
                    for m in members_by_class.get(int(item["class_id"]), [])
                ]

    def update_course_attendance(
        self, user: dict[str, Any], course_id: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        self._require_teacher(user)
        raw_ids = payload.get("leave_student_ids")
        if not isinstance(raw_ids, list):
            raise APIError(
                HTTPStatus.BAD_REQUEST, "请传入请假学生列表", "invalid_attendance"
            )
        requested_ids: list[int] = []
        for val in raw_ids:
            try:
                requested_ids.append(int(val))
            except Exception as exc:
                raise APIError(
                    HTTPStatus.BAD_REQUEST, "请假学生参数不合法", "invalid_attendance"
                ) from exc
        with _connect(self._user_db_path(user)) as conn:
            self._ensure_plan_attendance_schema(conn)
            row = conn.execute(
                "SELECT id, target_type, class_id FROM plans WHERE id=?",
                (int(course_id),),
            ).fetchone()
            if row is None:
                raise APIError(HTTPStatus.NOT_FOUND, "课程不存在", "course_not_found")
            if row["target_type"] != TARGET_CLASS or row["class_id"] is None:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "只有班课可以单独标记学生请假",
                    "not_class_course",
                )
            valid_members = {
                int(r["student_id"])
                for r in conn.execute(
                    "SELECT student_id FROM class_members WHERE class_id=?",
                    (int(row["class_id"]),),
                ).fetchall()
            }
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "DELETE FROM plan_attendance WHERE plan_id=?", (int(course_id),)
                )
                for sid in sorted(set(requested_ids)):
                    if sid in valid_members:
                        conn.execute(
                            """INSERT INTO plan_attendance(
                                   plan_id, student_id, status, note, updated_at
                               ) VALUES(?,?,'请假','',?)""",
                            (int(course_id), sid, now),
                        )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return self.get_course(user, int(course_id))

    def _annotate_feedback_summaries(
        self,
        conn: sqlite3.Connection,
        courses: list[dict[str, Any]],
        user: dict[str, Any],
    ) -> None:
        if not courses:
            return
        is_guardian = (
            user["role"] == "student"
            and user.get("login_method") == "wechat_guardian"
        )
        if user["role"] != "teacher" and not is_guardian:
            return
        if not _course_feedback_schema_exists(conn):
            for item in courses:
                if user["role"] == "teacher":
                    item["feedback_status"] = "none"
                    item["feedback_updated_at"] = ""
                    item["feedback_published_at"] = ""
                    item["has_feedback"] = False
                elif is_guardian and item.get("is_leave"):
                    item["feedback_status"] = "published"
                    item["has_feedback"] = True
            return
        placeholders = ",".join("?" for _ in courses)
        course_ids = [int(item["id"]) for item in courses]
        if user["role"] == "teacher":
            rows = conn.execute(
                f"""SELECT plan_id, status, updated_at, published_at
                    FROM course_feedback
                    WHERE plan_id IN ({placeholders})""",
                course_ids,
            ).fetchall()
        else:
            student_id = int(user.get("student_id") or 0)
            rows = conn.execute(
                f"""SELECT f.plan_id, f.status, f.updated_at, f.published_at
                    FROM course_feedback f
                    JOIN course_feedback_recipients r
                      ON r.feedback_id=f.id
                    WHERE f.status='published'
                      AND r.student_id=?
                      AND f.plan_id IN ({placeholders})""",
                [student_id, *course_ids],
            ).fetchall()
        summaries = {int(row["plan_id"]): dict(row) for row in rows}
        for item in courses:
            if is_guardian and item.get("is_leave"):
                item["feedback_status"] = "published"
                item["has_feedback"] = True
                continue
            summary = summaries.get(int(item["id"]))
            if summary:
                item["feedback_status"] = str(summary["status"])
                item["feedback_updated_at"] = str(
                    summary.get("updated_at") or ""
                )
                item["feedback_published_at"] = str(
                    summary.get("published_at") or ""
                )
                item["has_feedback"] = True
            elif user["role"] == "teacher":
                item["feedback_status"] = "none"
                item["feedback_updated_at"] = ""
                item["feedback_published_at"] = ""
                item["has_feedback"] = False

    def _annotate_lesson_charges(
        self,
        conn: sqlite3.Connection,
        courses: list[dict[str, Any]],
        user: dict[str, Any],
    ) -> None:
        if user["role"] != "teacher":
            for item in courses:
                item.pop("lesson_charge", None)
            return
        if not courses or not _table_exists(conn, "lesson_charges"):
            return
        placeholders = ",".join("?" for _ in courses)
        course_ids = [int(item["id"]) for item in courses]
        params: list[Any] = list(course_ids)
        rows = conn.execute(
            f"""SELECT id, plan_id, amount, status, paid_at
                FROM lesson_charges
                WHERE plan_id IN ({placeholders})""",
            params,
        ).fetchall()
        charges = {int(row["plan_id"]): dict(row) for row in rows}
        for item in courses:
            charge = charges.get(int(item["id"]))
            item["lesson_charge"] = (
                {
                    "id": int(charge["id"]),
                    "amount": float(charge["amount"] or 0),
                    "status": str(charge["status"] or "未收"),
                    "paid_at": str(charge["paid_at"] or ""),
                }
                if charge
                else None
            )

    def get_course_feedback(
        self, user: dict[str, Any], course_id: int
    ) -> dict[str, Any]:
        self._require_content_access(user)
        if user["role"] == "teacher":
            with _connect(self._user_db_path(user)) as conn:
                course = self._feedback_course_row(conn, user, course_id)
                if course is None:
                    raise APIError(
                        HTTPStatus.NOT_FOUND,
                        "课程不存在或无权查看",
                        "course_not_found",
                    )
                feedback = None
                if _course_feedback_schema_exists(conn):
                    feedback = conn.execute(
                        "SELECT * FROM course_feedback WHERE plan_id=? LIMIT 1",
                        (int(course_id),),
                    ).fetchone()
                recipient_count = 0
                if feedback is not None:
                    recipient_count = int(
                        conn.execute(
                            """SELECT COUNT(*)
                               FROM course_feedback_recipients
                               WHERE feedback_id=?""",
                            (int(feedback["id"]),),
                        ).fetchone()[0]
                    )
                lesson_number = self._course_lesson_sequence(conn, course)
            return {
                "course": {
                    **self._decorate_course(course),
                    "lesson_number": lesson_number,
                },
                "feedback": (
                    self._decorate_feedback(
                        feedback,
                        can_edit=True,
                        recipient_count=recipient_count,
                    )
                    if feedback is not None
                    else None
                ),
            }

        if (
            user["role"] != "student"
            or user.get("login_method") != "wechat_guardian"
        ):
            raise APIError(
                HTTPStatus.FORBIDDEN,
                "请使用微信家长身份查看课堂反馈",
                "guardian_login_required",
            )
        student_id = int(user.get("student_id") or 0)
        if not student_id:
            raise APIError(
                HTTPStatus.FORBIDDEN,
                "学生账号未绑定学生档案",
                "student_unbound",
            )
        with _connect(self._user_db_path(user)) as conn:
            if _table_exists(conn, "plan_attendance"):
                leave_row = conn.execute(
                    """SELECT 1 FROM plan_attendance
                       WHERE plan_id=? AND student_id=? AND status='请假'
                       LIMIT 1""",
                    (int(course_id), student_id),
                ).fetchone()
                if leave_row is not None:
                    course = self._feedback_course_row(conn, user, course_id)
                    if course is not None:
                        return {
                            "course": self._decorate_course(course),
                            "feedback": {
                                "id": 0,
                                "plan_id": int(course_id),
                                "content": "本节课已请假",
                                "homework": "",
                                "next_focus": "",
                                "status": "published",
                                "status_label": "已发布",
                                "can_edit": False,
                                "recipient_count": 0,
                                "updated_after_publish": False,
                                "is_leave": True,
                            },
                        }
            if not _course_feedback_schema_exists(conn):
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "课堂反馈不存在或尚未发布",
                    "feedback_not_found",
                )
            feedback = conn.execute(
                """SELECT f.*
                   FROM course_feedback f
                   JOIN course_feedback_recipients r
                     ON r.feedback_id=f.id
                   WHERE f.plan_id=?
                     AND f.status='published'
                     AND r.student_id=?
                   LIMIT 1""",
                (int(course_id), student_id),
            ).fetchone()
            if feedback is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "课堂反馈不存在或尚未发布",
                    "feedback_not_found",
                )
            course = self._feedback_course_row(conn, user, course_id)
            if course is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "课堂反馈不存在或尚未发布",
                    "feedback_not_found",
                )
        return {
            "course": self._decorate_course(course),
            "feedback": self._decorate_feedback(
                feedback,
                can_edit=False,
            ),
        }

    def save_course_feedback(
        self,
        user: dict[str, Any],
        course_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            course = self._feedback_course_row(conn, user, course_id)
            if course is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "课程不存在或无权操作",
                    "course_not_found",
                )
            if str(course["status"]) != STATUS_DONE:
                raise APIError(
                    HTTPStatus.CONFLICT,
                    "课程确认已上课后才能填写课堂反馈",
                    "course_not_completed",
                )
            _ensure_course_feedback_schema(conn)
            existing = conn.execute(
                "SELECT * FROM course_feedback WHERE plan_id=? LIMIT 1",
                (int(course_id),),
            ).fetchone()
            status = str(
                payload.get("status")
                or (existing["status"] if existing is not None else "draft")
            ).strip()
            if status not in {"draft", "published"}:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "课堂反馈状态无效",
                    "invalid_feedback_status",
                )
            if (
                existing is not None
                and str(existing["status"]) == "published"
                and status != "published"
            ):
                raise APIError(
                    HTTPStatus.CONFLICT,
                    "已发布的课堂反馈不能撤回为草稿",
                    "published_feedback_cannot_unpublish",
                )
            raw_content = payload.get(
                "content",
                existing["content"] if existing is not None else "",
            )
            if len(str(raw_content or "")) > 4000:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "课堂反馈最多 4000 个字",
                    "feedback_too_long",
                )
            content = str(raw_content or "").strip()
            if status == "published" and not content:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "请先填写课堂反馈再发布",
                    "feedback_content_required",
                )
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            feedback_id: int
            if existing is None:
                cursor = conn.execute(
                    """INSERT INTO course_feedback(
                           plan_id, teacher_user_id, content, status,
                           created_at, updated_at, published_at
                       ) VALUES(?,?,?,?,?,?,?)""",
                    (
                        int(course_id),
                        int(user["id"]),
                        content,
                        status,
                        now,
                        now,
                        now if status == "published" else "",
                    ),
                )
                feedback_id = int(cursor.lastrowid)
                was_published = False
            else:
                feedback_id = int(existing["id"])
                was_published = str(existing["status"]) == "published"
                published_at = (
                    str(existing["published_at"] or "")
                    if was_published
                    else (now if status == "published" else "")
                )
                conn.execute(
                    """UPDATE course_feedback
                       SET content=?, status=?, updated_at=?, published_at=?
                       WHERE id=?""",
                    (content, status, now, published_at, feedback_id),
                )
            if status == "published" and not was_published:
                target_type = str(course["target_type"])
                target_id = (
                    int(course["class_id"])
                    if target_type == TARGET_CLASS
                    else int(course["student_id"])
                )
                if target_type == TARGET_CLASS:
                    recipients = [
                        int(row["student_id"])
                        for row in conn.execute(
                            """SELECT student_id FROM class_members
                               WHERE class_id=? ORDER BY student_id""",
                            (target_id,),
                        ).fetchall()
                    ]
                else:
                    one_row = conn.execute(
                        """SELECT student_id FROM one_to_one_students
                           WHERE id=?""",
                        (target_id,),
                    ).fetchone()
                    recipients = (
                        [int(one_row["student_id"])]
                        if one_row is not None
                        and one_row["student_id"] is not None
                        else []
                    )
                if not recipients:
                    raise APIError(
                        HTTPStatus.CONFLICT,
                        "这节课还没有可接收反馈的学生",
                        "feedback_recipients_required",
                    )
                for student_id in recipients:
                    conn.execute(
                        """INSERT OR IGNORE INTO course_feedback_recipients(
                               feedback_id, student_id, target_type, target_id
                           ) VALUES(?,?,?,?)""",
                        (
                            feedback_id,
                            student_id,
                            target_type,
                            target_id,
                        ),
                    )
            conn.commit()
        return self.get_course_feedback(user, course_id)

    def _course_lesson_sequence(
        self, conn: sqlite3.Connection, course: sqlite3.Row | dict[str, Any]
    ) -> int:
        course_id = int(course["id"])
        target_type = str(course["target_type"] or "")
        plan_date = str(course["plan_date"] or "")
        start = str(course["start"] or "")
        if target_type == TARGET_CLASS and course["class_id"] is not None:
            row = conn.execute(
                """SELECT COUNT(*) FROM plans
                   WHERE target_type=? AND class_id=? AND status!='调课'
                     AND (
                       plan_date < ?
                       OR (plan_date = ? AND (start < ? OR (start = ? AND id <= ?)))
                     )""",
                (
                    TARGET_CLASS,
                    int(course["class_id"]),
                    plan_date,
                    plan_date,
                    start,
                    start,
                    course_id,
                ),
            ).fetchone()
            return max(1, int(row[0] or 1))
        if course["student_id"] is not None:
            row = conn.execute(
                """SELECT COUNT(*) FROM plans
                   WHERE target_type=? AND student_id=? AND status!='调课'
                     AND (
                       plan_date < ?
                       OR (plan_date = ? AND (start < ? OR (start = ? AND id <= ?)))
                     )""",
                (
                    target_type,
                    int(course["student_id"]),
                    plan_date,
                    plan_date,
                    start,
                    start,
                    course_id,
                ),
            ).fetchone()
            return max(1, int(row[0] or 1))
        return 1

    def _writer_settings_row(
        self, conn: sqlite3.Connection, teacher_user_id: int
    ) -> sqlite3.Row | None:
        _ensure_writer_assist_schema(conn)
        return conn.execute(
            "SELECT * FROM teacher_writer_settings WHERE teacher_user_id=? LIMIT 1",
            (int(teacher_user_id),),
        ).fetchone()

    @staticmethod
    def _decorate_writer_settings(row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {
                "base_url": "",
                "model_name": "",
                "has_api_key": False,
                "api_key_masked": "",
                "updated_at": "",
            }
        raw_key = str(row["api_key"] or "")
        return {
            "base_url": str(row["base_url"] or ""),
            "model_name": str(row["model_name"] or ""),
            "has_api_key": bool(raw_key.strip()),
            "api_key_masked": _mask_api_key(raw_key),
            "updated_at": str(row["updated_at"] or ""),
        }

    def get_writer_settings(self, user: dict[str, Any]) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            row = self._writer_settings_row(conn, int(user["id"]))
        return {"settings": self._decorate_writer_settings(row)}

    def save_writer_settings(
        self, user: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        self._require_teacher(user)
        base_url = str(payload.get("base_url") or "").strip().rstrip("/")
        model_name = str(payload.get("model_name") or "").strip()
        incoming_key = str(payload.get("api_key") or "").strip()
        if base_url and not re.match(r"^https?://", base_url, re.IGNORECASE):
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "接口地址必须以 http:// 或 https:// 开头",
                "invalid_writer_base_url",
            )
        if len(base_url) > 300 or len(model_name) > 120:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "接口地址或模型名称过长",
                "writer_settings_too_long",
            )
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with _connect(self._user_db_path(user)) as conn:
            existing = self._writer_settings_row(conn, int(user["id"]))
            final_key = incoming_key or (
                str(existing["api_key"] or "") if existing is not None else ""
            )
            if existing is None:
                conn.execute(
                    """INSERT INTO teacher_writer_settings(
                           teacher_user_id, base_url, api_key, model_name, updated_at
                       ) VALUES(?,?,?,?,?)""",
                    (int(user["id"]), base_url, final_key, model_name, now),
                )
            else:
                conn.execute(
                    """UPDATE teacher_writer_settings
                       SET base_url=?, api_key=?, model_name=?, updated_at=?
                       WHERE teacher_user_id=?""",
                    (base_url, final_key, model_name, now, int(user["id"])),
                )
            conn.commit()
            row = self._writer_settings_row(conn, int(user["id"]))
        return {"settings": self._decorate_writer_settings(row)}

    def test_writer_settings(
        self, user: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            existing = self._writer_settings_row(conn, int(user["id"]))
        base_url = str(
            payload.get("base_url")
            or (existing["base_url"] if existing is not None else "")
            or ""
        ).strip()
        api_key = str(
            payload.get("api_key")
            or (existing["api_key"] if existing is not None else "")
            or ""
        ).strip()
        model_name = str(
            payload.get("model_name")
            or (existing["model_name"] if existing is not None else "")
            or ""
        ).strip()
        if not base_url or not api_key or not model_name:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "请先填写接口地址、API Key 和模型名称",
                "writer_settings_incomplete",
            )
        _, latency_ms = _call_openai_compatible_chat(
            base_url=base_url,
            api_key=api_key,
            model_name=model_name,
            messages=[{"role": "user", "content": "回复OK"}],
            max_tokens=16,
            timeout=20,
        )
        return {"ok": True, "latency_ms": latency_ms, "model": model_name}

    def _seed_default_templates(
        self, conn: sqlite3.Connection, teacher_user_id: int
    ) -> None:
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for idx, (name, prompt_body, is_default) in enumerate(DEFAULT_FEEDBACK_TEMPLATES):
            conn.execute(
                """INSERT INTO feedback_templates(
                       teacher_user_id, name, prompt_body, is_default, sort_order,
                       created_at, updated_at
                   ) VALUES(?,?,?,?,?,?,?)""",
                (int(teacher_user_id), name, prompt_body, is_default, idx, now, now),
            )
        conn.commit()

    def _load_teacher_templates(
        self, conn: sqlite3.Connection, teacher_user_id: int
    ) -> list[dict[str, Any]]:
        _ensure_writer_assist_schema(conn)
        rows = conn.execute(
            """SELECT * FROM feedback_templates
               WHERE teacher_user_id=?
               ORDER BY is_default DESC, sort_order, id""",
            (int(teacher_user_id),),
        ).fetchall()
        if not rows:
            self._seed_default_templates(conn, teacher_user_id)
            rows = conn.execute(
                """SELECT * FROM feedback_templates
                   WHERE teacher_user_id=?
                   ORDER BY is_default DESC, sort_order, id""",
                (int(teacher_user_id),),
            ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "name": str(r["name"]),
                "prompt_body": str(r["prompt_body"]),
                "is_default": bool(r["is_default"]),
                "updated_at": str(r["updated_at"] or ""),
            }
            for r in rows
        ]

    def list_feedback_templates(self, user: dict[str, Any]) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            templates = self._load_teacher_templates(conn, int(user["id"]))
        return {"templates": templates}

    def save_feedback_template(
        self,
        user: dict[str, Any],
        template_id: int | None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        name = str(payload.get("name") or "").strip()
        prompt_body = str(payload.get("prompt_body") or "").strip()
        is_default = 1 if payload.get("is_default") else 0
        if not name or not prompt_body:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "请填写模板名称和模板内容",
                "template_fields_required",
            )
        if len(name) > 40 or len(prompt_body) > 2000:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "模板名称最多 40 字，内容最多 2000 字",
                "template_too_long",
            )
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        teacher_id = int(user["id"])
        with _connect(self._user_db_path(user)) as conn:
            _ensure_writer_assist_schema(conn)
            if is_default:
                conn.execute(
                    "UPDATE feedback_templates SET is_default=0 WHERE teacher_user_id=?",
                    (teacher_id,),
                )
            if template_id is None:
                cursor = conn.execute(
                    """INSERT INTO feedback_templates(
                           teacher_user_id, name, prompt_body, is_default,
                           sort_order, created_at, updated_at
                       ) VALUES(?,?,?,?,?,?,?)""",
                    (teacher_id, name, prompt_body, is_default, 100, now, now),
                )
                saved_id = int(cursor.lastrowid)
            else:
                existing = conn.execute(
                    "SELECT id FROM feedback_templates WHERE id=? AND teacher_user_id=?",
                    (int(template_id), teacher_id),
                ).fetchone()
                if existing is None:
                    raise APIError(
                        HTTPStatus.NOT_FOUND,
                        "模板不存在",
                        "template_not_found",
                    )
                conn.execute(
                    """UPDATE feedback_templates
                       SET name=?, prompt_body=?, is_default=?, updated_at=?
                       WHERE id=? AND teacher_user_id=?""",
                    (name, prompt_body, is_default, now, int(template_id), teacher_id),
                )
                saved_id = int(template_id)
            conn.commit()
            templates = self._load_teacher_templates(conn, teacher_id)
        saved = next((t for t in templates if t["id"] == saved_id), None)
        return {"template": saved, "templates": templates}

    def delete_feedback_template(
        self, user: dict[str, Any], template_id: int
    ) -> dict[str, Any]:
        self._require_teacher(user)
        teacher_id = int(user["id"])
        with _connect(self._user_db_path(user)) as conn:
            _ensure_writer_assist_schema(conn)
            cur = conn.execute(
                "DELETE FROM feedback_templates WHERE id=? AND teacher_user_id=?",
                (int(template_id), teacher_id),
            )
            if cur.rowcount == 0:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "模板不存在",
                    "template_not_found",
                )
            conn.commit()
            templates = self._load_teacher_templates(conn, teacher_id)
        return {"templates": templates}

    def generate_course_feedback(
        self,
        user: dict[str, Any],
        course_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        teacher_id = int(user["id"])
        notes = str(payload.get("notes") or "").strip()
        raw_images = payload.get("images") or []
        if not isinstance(raw_images, list):
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "图片格式无效",
                "invalid_images_payload",
            )
        images = [
            str(item).strip()
            for item in raw_images[:3]
            if isinstance(item, str) and str(item).strip().startswith("data:image/")
        ]
        if not notes and not images:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "请先上传课堂照片或填写几句课堂要点",
                "feedback_input_required",
            )
        template_id = payload.get("template_id")
        with _connect(self._user_db_path(user)) as conn:
            course = self._feedback_course_row(conn, user, course_id)
            if course is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "课程不存在或无权操作",
                    "course_not_found",
                )
            if str(course["status"]) != STATUS_DONE:
                raise APIError(
                    HTTPStatus.CONFLICT,
                    "课程确认已上课后才能生成课堂反馈",
                    "course_not_completed",
                )
            settings_row = self._writer_settings_row(conn, teacher_id)
            if settings_row is None or not (
                str(settings_row["base_url"] or "").strip()
                and str(settings_row["api_key"] or "").strip()
                and str(settings_row["model_name"] or "").strip()
            ):
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "请先在「我的 → 接口与模板配置」中填写接口地址、API Key 和模型名称",
                    "writer_settings_missing",
                )
            templates = self._load_teacher_templates(conn, teacher_id)
            selected_tpl = None
            if template_id is not None:
                selected_tpl = next(
                    (t for t in templates if t["id"] == int(template_id)),
                    None,
                )
            if selected_tpl is None and templates:
                selected_tpl = templates[0]
            lesson_number = self._course_lesson_sequence(conn, course)
            decorated = self._decorate_course(course)
        template_text = str(
            payload.get("template_prompt")
            or (selected_tpl["prompt_body"] if selected_tpl else "")
            or DEFAULT_FEEDBACK_TEMPLATES[0][1]
        )
        subject_name = str(decorated.get("subject") or "本科目")
        target_name = str(decorated.get("target_name") or "学生")
        date_label = str(decorated.get("date_label") or decorated.get("plan_date") or "")
        rendered_tpl = (
            template_text.replace("{{课次}}", str(lesson_number))
            .replace("{{学生姓名}}", target_name)
            .replace("{{科目}}", subject_name)
            .replace("{{日期}}", date_label)
        )
        system_prompt = (
            "你是一位认真负责的教培老师助手，负责把老师提供的课堂照片（板书、练习题、笔记等）"
            "和课堂要点整理成发给家长的课后反馈。"
            "请严格按照老师给定的模板要求与板块结构输出纯文本（不要使用 Markdown 星号加粗符号），"
            "语气真诚具体，不要编造照片或要点里没有出现过的具体分数。"
        )
        user_text = (
            f"课程信息：{target_name} · {subject_name} · 第{lesson_number}次课 · {date_label}\n"
            f"老师预设模板要求：\n{rendered_tpl}\n\n"
            f"老师补充的课堂要点：\n{notes or '（无额外文字补充，请重点结合照片内容整理）'}"
        )
        if images:
            content_parts: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
            for img_url in images:
                content_parts.append(
                    {"type": "image_url", "image_url": {"url": img_url}}
                )
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content_parts},
            ]
        else:
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_text},
            ]
        generated, latency_ms = _call_openai_compatible_chat(
            base_url=str(settings_row["base_url"]),
            api_key=str(settings_row["api_key"]),
            model_name=str(settings_row["model_name"]),
            messages=messages,
            max_tokens=1400,
            timeout=50,
        )
        return {
            "content": generated[:4000],
            "lesson_number": lesson_number,
            "model": str(settings_row["model_name"]),
            "latency_ms": latency_ms,
        }

    def latest_guardian_feedback(
        self, user: dict[str, Any]
    ) -> dict[str, Any] | None:
        if (
            user["role"] != "student"
            or user.get("login_method") != "wechat_guardian"
            or not user.get("student_id")
        ):
            return None
        with _connect(self._user_db_path(user)) as conn:
            if _table_exists(conn, "plan_attendance"):
                leave_row = conn.execute(
                    """SELECT 1 FROM plan_attendance
                       WHERE plan_id=? AND student_id=? AND status='请假'
                       LIMIT 1""",
                    (int(course_id), student_id),
                ).fetchone()
                if leave_row is not None:
                    course = self._feedback_course_row(conn, user, course_id)
                    if course is not None:
                        return {
                            "course": self._decorate_course(course),
                            "feedback": {
                                "id": 0,
                                "plan_id": int(course_id),
                                "content": "本节课已请假",
                                "homework": "",
                                "next_focus": "",
                                "status": "published",
                                "status_label": "已发布",
                                "can_edit": False,
                                "recipient_count": 0,
                                "updated_after_publish": False,
                                "is_leave": True,
                            },
                        }
            if not _course_feedback_schema_exists(conn):
                return None
            row = conn.execute(
                """SELECT f.plan_id
                   FROM course_feedback f
                   JOIN course_feedback_recipients r
                     ON r.feedback_id=f.id
                   WHERE f.status='published' AND r.student_id=?
                   ORDER BY f.published_at DESC, f.id DESC
                   LIMIT 1""",
                (int(user["student_id"]),),
            ).fetchone()
        if row is None:
            return None
        data = self.get_course_feedback(user, int(row["plan_id"]))
        item = dict(data["feedback"] or {})
        item["course"] = data["course"]
        item["plan_id"] = int(data["course"]["id"])
        return item

    def options(self, user: dict[str, Any]) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            classes = [
                dict(row)
                for row in conn.execute(
                    """SELECT id, name, grade, subject FROM classes
                       WHERE COALESCE(kind,'班课')!='一对一' ORDER BY name"""
                ).fetchall()
            ]
            ones = [
                dict(row)
                for row in conn.execute(
                    """SELECT id, name, grade, subject, total_hours
                       FROM one_to_one_students
                       WHERE COALESCE(status,'在读')!='停用' ORDER BY name"""
                ).fetchall()
            ]
            locations = [
                dict(row)
                for row in conn.execute(
                    "SELECT id, name FROM teaching_locations WHERE active=1 ORDER BY name"
                ).fetchall()
            ]
        for item in classes + ones:
            item["label"] = " · ".join(
                str(item[key]) for key in ("name", "grade", "subject") if item.get(key)
            )
        subjects = sorted(
            {
                str(item.get("subject") or "").strip()
                for item in classes + ones
                if str(item.get("subject") or "").strip()
            }
        )
        return {
            "classes": classes,
            "one_to_one_students": ones,
            "locations": locations,
            "subjects": subjects,
            "statuses": [STATUS_PENDING, STATUS_DONE, STATUS_LEAVE, STATUS_CANCEL],
        }

    def _normalize_course_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        target_type = str(payload.get("target_type") or "").strip()
        if target_type in {"class", "班级课"}:
            target_type = TARGET_CLASS
        if target_type in {"one", "one_to_one", "一对一课程"}:
            target_type = TARGET_ONE
        if target_type not in VALID_TARGETS:
            raise APIError(HTTPStatus.BAD_REQUEST, "请选择班级课或一对一", "invalid_target_type")
        try:
            target_id = int(payload.get("target_id"))
        except Exception as exc:
            raise APIError(HTTPStatus.BAD_REQUEST, "请选择上课对象", "invalid_target") from exc
        plan_date = _parse_date(payload.get("plan_date"))
        start = _normalize_hm(payload.get("start"))
        end = _normalize_hm(payload.get("end"))
        if _minutes(start) >= _minutes(end):
            raise APIError(HTTPStatus.BAD_REQUEST, "结束时间必须晚于开始时间", "invalid_time_range")
        status = _clean_text(payload.get("status") or STATUS_PENDING, 20)
        if status not in VALID_STATUSES:
            raise APIError(HTTPStatus.BAD_REQUEST, "课程状态无效", "invalid_status")
        location_id = payload.get("location_id")
        try:
            location_id = int(location_id) if location_id not in (None, "", 0, "0") else None
        except Exception as exc:
            raise APIError(HTTPStatus.BAD_REQUEST, "授课地点无效", "invalid_location") from exc
        return {
            "target_type": target_type,
            "target_id": target_id,
            "plan_date": str(plan_date),
            "start": start,
            "end": end,
            "subject": _clean_text(payload.get("subject"), 80),
            "location": _clean_text(payload.get("location"), 120),
            "location_id": location_id,
            "note": _clean_text(payload.get("note"), 1200),
            "status": status,
        }

    def _validate_course(
        self,
        conn: sqlite3.Connection,
        course_id: int | None,
        values: dict[str, Any],
    ) -> None:
        table = "classes" if values["target_type"] == TARGET_CLASS else "one_to_one_students"
        if conn.execute(f"SELECT 1 FROM {table} WHERE id=?", (values["target_id"],)).fetchone() is None:
            raise APIError(HTTPStatus.BAD_REQUEST, "班级或一对一学生不存在", "invalid_target")
        overlap = conn.execute(
            """SELECT start, end FROM plans
               WHERE plan_date=? AND status!='调课'
                 AND status NOT IN ('请假','取消')
                 AND id<>? AND start<? AND end>?""",
            (
                values["plan_date"],
                int(course_id or -1),
                values["end"],
                values["start"],
            ),
        ).fetchone()
        if overlap is not None:
            raise APIError(
                HTTPStatus.CONFLICT,
                f"这个时间与已有课程重叠：{overlap['start']}–{overlap['end']}",
                "course_overlap",
            )

    def _sync_attendance(self, conn: sqlite3.Connection, course_id: int) -> None:
        row = conn.execute(
            """SELECT id, class_id, student_id, target_type, plan_date, start, end,
                      subject, location, location_id, note, status
               FROM plans WHERE id=?""",
            (int(course_id),),
        ).fetchone()
        if row is None:
            return
        if row["status"] != STATUS_DONE:
            conn.execute("DELETE FROM lessons WHERE plan_id=?", (int(course_id),))
            return
        if row["target_type"] == TARGET_CLASS:
            lesson = conn.execute(
                """SELECT id FROM lessons
                   WHERE plan_id=?
                      OR (class_id=? AND lesson_date=? AND start=?)
                   ORDER BY CASE WHEN plan_id=? THEN 0 ELSE 1 END, id
                   LIMIT 1""",
                (
                    int(course_id),
                    row["class_id"],
                    row["plan_date"],
                    row["start"],
                    int(course_id),
                ),
            ).fetchone()
        else:
            lesson = conn.execute(
                """SELECT id FROM lessons
                   WHERE plan_id=?
                      OR (target_type='一对一' AND student_id=?
                          AND lesson_date=? AND start=?)
                   ORDER BY CASE WHEN plan_id=? THEN 0 ELSE 1 END, id
                   LIMIT 1""",
                (
                    int(course_id),
                    row["student_id"],
                    row["plan_date"],
                    row["start"],
                    int(course_id),
                ),
            ).fetchone()
        params = (
            row["class_id"],
            row["student_id"],
            row["plan_date"],
            row["start"],
            row["end"],
            row["target_type"],
            row["subject"] or "",
            row["location"] or "",
            row["location_id"],
            row["note"] or "",
        )
        if lesson is not None:
            conn.execute(
                """UPDATE lessons SET class_id=?, student_id=?, lesson_date=?, start=?,
                       end=?, target_type=?, subject=?, location=?, location_id=?,
                       note=? WHERE id=?""",
                params + (int(lesson["id"]),),
            )
            return
        conn.execute(
            """INSERT INTO lessons
               (class_id, student_id, lesson_date, start, end, hours, target_type,
                subject, location, location_id, note, plan_id)
               VALUES(?,?,?,?,?,1,?,?,?,?,?,?)""",
            (
                row["class_id"],
                row["student_id"],
                row["plan_date"],
                row["start"],
                row["end"],
                row["target_type"],
                row["subject"] or "",
                row["location"] or "",
                row["location_id"],
                row["note"] or "",
                int(course_id),
            ),
        )

    def save_course(
        self,
        user: dict[str, Any],
        course_id: int | None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        values = self._normalize_course_payload(payload)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with _connect(self._user_db_path(user)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._validate_course(conn, course_id, values)
                if values["location_id"]:
                    location = conn.execute(
                        "SELECT name FROM teaching_locations WHERE id=? AND active=1",
                        (values["location_id"],),
                    ).fetchone()
                    if location is None:
                        raise APIError(
                            HTTPStatus.BAD_REQUEST,
                            "授课地点无效或已经停用",
                            "invalid_location",
                        )
                    values["location"] = str(location["name"])
                if values["target_type"] == TARGET_CLASS:
                    class_id, student_id = values["target_id"], None
                    target = conn.execute(
                        "SELECT COALESCE(subject,'') subject FROM classes WHERE id=?",
                        (class_id,),
                    ).fetchone()
                else:
                    class_id, student_id = None, values["target_id"]
                    target = conn.execute(
                        "SELECT COALESCE(subject,'') subject FROM one_to_one_students WHERE id=?",
                        (student_id,),
                    ).fetchone()
                if not values["subject"] and target is not None:
                    values["subject"] = str(target["subject"] or "")
                if course_id is None:
                    cur = conn.execute(
                        """INSERT INTO plans
                           (class_id, student_id, target_type, plan_date, start, end,
                            subject, location, location_id, status, note, updated_at,
                            completed_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            class_id,
                            student_id,
                            values["target_type"],
                            values["plan_date"],
                            values["start"],
                            values["end"],
                            values["subject"],
                            values["location"],
                            values["location_id"],
                            values["status"],
                            values["note"],
                            now,
                            now if values["status"] == STATUS_DONE else "",
                        ),
                    )
                    course_id = int(cur.lastrowid)
                else:
                    old = conn.execute(
                        "SELECT status, completed_at FROM plans WHERE id=?",
                        (int(course_id),),
                    ).fetchone()
                    if old is None:
                        raise APIError(
                            HTTPStatus.NOT_FOUND, "课程不存在或已经删除", "course_not_found"
                        )
                    completed_at = str(old["completed_at"] or "")
                    if values["status"] == STATUS_DONE and old["status"] != STATUS_DONE:
                        completed_at = now
                    elif values["status"] != STATUS_DONE:
                        completed_at = ""
                    conn.execute(
                        """UPDATE plans SET class_id=?, student_id=?, target_type=?,
                               plan_date=?, start=?, end=?, subject=?, location=?,
                               location_id=?, status=?, note=?, updated_at=?,
                               completed_at=? WHERE id=?""",
                        (
                            class_id,
                            student_id,
                            values["target_type"],
                            values["plan_date"],
                            values["start"],
                            values["end"],
                            values["subject"],
                            values["location"],
                            values["location_id"],
                            values["status"],
                            values["note"],
                            now,
                            completed_at,
                            int(course_id),
                        ),
                    )
                self._sync_attendance(conn, int(course_id))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return self.get_course(user, int(course_id))

    def complete_course(self, user: dict[str, Any], course_id: int) -> dict[str, Any]:
        self._require_teacher(user)
        changed = False
        with _connect(self._user_db_path(user)) as conn:
            _ensure_lesson_charge_schema(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    """SELECT p.status, p.target_type, p.student_id,
                              p.plan_date, p.start,
                              COALESCE(NULLIF(p.subject,''), NULLIF(s.subject,''), '')
                                  subject,
                              s.student_id local_student_id,
                              COALESCE(s.default_lesson_fee,0) default_lesson_fee,
                              COALESCE(NULLIF(s.billing_mode,''),'课时包')
                                  billing_mode
                       FROM plans p
                       LEFT JOIN one_to_one_students s
                         ON p.target_type='一对一' AND s.id=p.student_id
                       WHERE p.id=?""",
                    (int(course_id),),
                ).fetchone()
                if row is None:
                    raise APIError(HTTPStatus.NOT_FOUND, "课程不存在", "course_not_found")
                if row["status"] != STATUS_DONE:
                    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    conn.execute(
                        """UPDATE plans SET status=?, completed_at=?, updated_at=?
                           WHERE id=?""",
                        (STATUS_DONE, now, now, int(course_id)),
                    )
                    changed = True
                    if (
                        row["target_type"] == TARGET_ONE
                        and row["local_student_id"] is not None
                        and row["billing_mode"] == "按次"
                    ):
                        conn.execute(
                            """INSERT OR IGNORE INTO lesson_charges(
                                   plan_id, one_to_one_id, student_id, subject,
                                   lesson_date, start, amount, status, paid_at,
                                   note, created_by, created_at, updated_at
                               ) VALUES(?,?,?,?,?,?,?,'未收','','',?,?,?)""",
                            (
                                int(course_id),
                                int(row["student_id"]),
                                int(row["local_student_id"]),
                                str(row["subject"] or ""),
                                str(row["plan_date"] or ""),
                                str(row["start"] or ""),
                                float(row["default_lesson_fee"] or 0),
                                int(user["id"]),
                                now,
                                now,
                            ),
                        )
                self._sync_attendance(conn, int(course_id))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        result = self.get_course(user, int(course_id))
        result["changed"] = changed
        result["already_completed"] = not changed
        return result

    def delete_course(self, user: dict[str, Any], course_id: int) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT id FROM plans WHERE id=?", (int(course_id),)).fetchone()
                if row is None:
                    raise APIError(HTTPStatus.NOT_FOUND, "课程不存在", "course_not_found")
                if _table_exists(conn, "lesson_charges") and conn.execute(
                    "SELECT 1 FROM lesson_charges WHERE plan_id=? LIMIT 1",
                    (int(course_id),),
                ).fetchone():
                    raise APIError(
                        HTTPStatus.CONFLICT,
                        "这节课已经生成收款记录，不能直接删除",
                        "lesson_charge_exists",
                    )
                conn.execute("DELETE FROM lessons WHERE plan_id=?", (int(course_id),))
                conn.execute("DELETE FROM plans WHERE id=?", (int(course_id),))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {"deleted": True, "id": int(course_id)}

    def dashboard(self, user: dict[str, Any]) -> dict[str, Any]:
        self._require_content_access(user)
        today = date.today()
        month = today.strftime("%Y-%m")
        with _connect(self._user_db_path(user)) as conn:
            if user["role"] == "student":
                student_id = int(user.get("student_id") or 0)
                if not student_id:
                    raise APIError(
                        HTTPStatus.FORBIDDEN,
                        "学生账号未绑定学生档案",
                        "student_unbound",
                    )
                overdue = conn.execute(
                    """SELECT COUNT(*) n FROM plans p
                       WHERE p.status=? AND p.plan_date<? AND p.plan_date>=?
                         AND (
                           (p.target_type='班级' AND p.class_id IN
                             (SELECT class_id FROM class_members WHERE student_id=?))
                           OR
                           (p.target_type='一对一' AND p.student_id IN
                             (SELECT id FROM one_to_one_students WHERE student_id=?))
                         )""",
                    (
                        STATUS_PENDING,
                        str(today),
                        str(today - timedelta(days=30)),
                        student_id,
                        student_id,
                    ),
                ).fetchone()["n"]
                low_hours = [
                    {
                        "id": item["id"],
                        "name": item["name"],
                        "subject": item["subject"],
                        "remain": item["remain"],
                    }
                    for item in self._one_to_one_rows(conn)
                    if item.get("student_id") is not None
                    and int(item["student_id"]) == student_id
                    and item.get("billing_mode") == "课时包"
                    and item.get("status") != "停课"
                    and float(item["remain"]) <= 3
                ]
                return {
                    "overdue_count": int(overdue or 0),
                    "low_hours": low_hours,
                    "month": {
                        "label": month,
                        "total_lessons": 0,
                        "class_lessons": 0,
                        "one_lessons": 0,
                    },
                }
            overdue = conn.execute(
                """SELECT COUNT(*) n FROM plans
                   WHERE status=? AND plan_date<? AND plan_date>=?""",
                (
                    STATUS_PENDING,
                    str(today),
                    str(today - timedelta(days=30)),
                ),
            ).fetchone()["n"]
            lesson_rows = conn.execute(
                """SELECT target_type, COUNT(*) n FROM lessons
                   WHERE substr(lesson_date,1,7)=?
                   GROUP BY target_type""",
                (month,),
            ).fetchall()
        low_hours = [
            item
            for item in self._one_to_one_summary(user)
            if item.get("billing_mode") == "课时包"
            and item.get("status") != "停课"
            and float(item["remain"]) <= 3
        ]
        class_lessons = sum(
            int(row["n"]) for row in lesson_rows if row["target_type"] == TARGET_CLASS
        )
        one_lessons = sum(
            int(row["n"]) for row in lesson_rows if row["target_type"] == TARGET_ONE
        )
        return {
            "overdue_count": int(overdue or 0),
            "low_hours": low_hours,
            "month": {
                "label": month,
                "total_lessons": class_lessons + one_lessons,
                "class_lessons": class_lessons,
                "one_lessons": one_lessons,
            },
        }

    def _one_to_one_summary(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        with _connect(self._user_db_path(user)) as conn:
            return self._one_to_one_rows(conn)

    def targets(self, user: dict[str, Any]) -> dict[str, Any]:
        self._require_teacher(user)
        month = date.today().strftime("%Y-%m")
        with _connect(self._user_db_path(user)) as conn:
            _ensure_lesson_charge_schema(conn)
            classes = [
                dict(row)
                for row in conn.execute(
                    """SELECT c.id, c.name, c.grade, COALESCE(c.subject,'') subject,
                              COALESCE(c.note,'') note,
                              SUM(CASE WHEN substr(l.lesson_date,1,7)=?
                                       AND COALESCE(l.target_type,'班级')='班级'
                                       THEN 1 ELSE 0 END) completed
                       FROM classes c
                       LEFT JOIN lessons l ON l.class_id=c.id
                       WHERE COALESCE(c.kind,'班课')!='一对一'
                       GROUP BY c.id, c.name, c.grade, c.subject, c.note
                       ORDER BY c.name""",
                    (month,),
                ).fetchall()
            ]
            ones = self._one_to_one_rows(conn)
            locations = [
                dict(row)
                for row in conn.execute(
                    """SELECT tl.id, tl.name, tl.active, COALESCE(tl.note,'') note,
                              COUNT(l.id) total_lessons,
                              SUM(CASE WHEN l.target_type='班级' THEN 1 ELSE 0 END)
                                  class_count,
                              SUM(CASE WHEN l.target_type='一对一' THEN 1 ELSE 0 END)
                                  one_count
                       FROM teaching_locations tl
                       LEFT JOIN lessons l ON l.location_id=tl.id
                       GROUP BY tl.id, tl.name, tl.active, tl.note
                       ORDER BY tl.active DESC, tl.name"""
                ).fetchall()
            ]
            members = {
                int(row["id"]): []
                for row in classes
            }
            for row in conn.execute(
                """SELECT cm.class_id, s.id, s.name,
                          COALESCE(s.school,'') school,
                          COALESCE(s.grade,'') grade
                   FROM class_members cm
                   JOIN students s ON s.id=cm.student_id
                   ORDER BY s.name"""
            ).fetchall():
                members.setdefault(int(row["class_id"]), []).append(dict(row))
        for item in classes:
            item["id"] = int(item["id"])
            item["completed"] = int(item["completed"] or 0)
            item["members"] = members.get(item["id"], [])
        return {
            "month": month,
            "classes": classes,
            "one_to_one_students": ones,
            "locations": locations,
        }

    def _one_to_one_rows(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        has_transactions = _table_exists(conn, "hour_transactions")
        default_fee_sql = (
            "COALESCE(s.default_lesson_fee,0)"
            if _column_exists(conn, "one_to_one_students", "default_lesson_fee")
            else "0"
        )
        billing_mode_sql = (
            "COALESCE(NULLIF(s.billing_mode,''),'课时包')"
            if _column_exists(conn, "one_to_one_students", "billing_mode")
            else "'课时包'"
        )
        lesson_usage_sql = (
            """SELECT l.student_id, COUNT(*) used,
                      SUM(CASE WHEN lc.id IS NULL THEN 1 ELSE 0 END)
                          package_used
               FROM lessons l
               LEFT JOIN lesson_charges lc ON lc.plan_id=l.plan_id
               WHERE l.target_type='一对一' AND l.student_id IS NOT NULL
               GROUP BY l.student_id"""
            if _table_exists(conn, "lesson_charges")
            else """SELECT student_id, COUNT(*) used, COUNT(*) package_used
                    FROM lessons
                    WHERE target_type='一对一' AND student_id IS NOT NULL
                    GROUP BY student_id"""
        )
        transaction_sql = (
            """LEFT JOIN (
                   SELECT student_id,
                          SUM(CASE WHEN transaction_type='renewal'
                                   THEN hours_delta ELSE 0 END) renewed_hours,
                          SUM(CASE WHEN transaction_type='adjustment'
                                   THEN hours_delta ELSE 0 END) adjusted_hours
                   FROM hour_transactions GROUP BY student_id
               ) t ON t.student_id=s.id"""
            if has_transactions
            else """LEFT JOIN (
                   SELECT NULL student_id, 0 renewed_hours, 0 adjusted_hours
               ) t ON t.student_id=s.id"""
        )
        rows = conn.execute(
            f"""SELECT s.id, s.name, s.grade, COALESCE(s.subject,'') subject,
                       COALESCE(st.school,'') school,
                       COALESCE(s.total_hours,0) initial_hours,
                       COALESCE(t.renewed_hours,0) renewed_hours,
                       COALESCE(t.adjusted_hours,0) adjusted_hours,
                       COALESCE(s.total_hours,0)+COALESCE(t.renewed_hours,0)
                           +COALESCE(t.adjusted_hours,0) total_hours,
                       COALESCE(u.used,0) used,
                       COALESCE(u.package_used,0) package_used,
                       CASE WHEN {billing_mode_sql}='按次' THEN 0
                            ELSE (
                                COALESCE(s.total_hours,0)
                                    +COALESCE(t.renewed_hours,0)
                                    +COALESCE(t.adjusted_hours,0)
                                    -COALESCE(u.package_used,0)
                            )
                       END remain,
                       CASE WHEN COALESCE(st.status,'在读')='停课'
                              OR COALESCE(s.status,'在读')='停课'
                            THEN '停课'
                            ELSE COALESCE(s.status,'在读')
                       END status,
                       COALESCE(s.contact,'') contact,
                       COALESCE(s.note,'') note,
                       s.student_id,
                       {default_fee_sql} default_lesson_fee,
                       {billing_mode_sql} billing_mode
                FROM one_to_one_students s
                LEFT JOIN students st ON st.id=s.student_id
                {transaction_sql}
                LEFT JOIN ({lesson_usage_sql}) u ON u.student_id=s.id
                ORDER BY status, s.name"""
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            for key in (
                "id",
                "student_id",
                "renewed_hours",
                "adjusted_hours",
                "used",
                "package_used",
            ):
                if item.get(key) is not None:
                    item[key] = _json_value(item[key])
            for key in (
                "initial_hours",
                "total_hours",
                "remain",
                "default_lesson_fee",
            ):
                item[key] = float(item.get(key) or 0)
            item["billing_mode"] = str(item.get("billing_mode") or "课时包")
            result.append(item)
        return result

    def save_class(
        self,
        user: dict[str, Any],
        class_id: int | None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        name = _clean_text(payload.get("name"), 120)
        if not name:
            raise APIError(HTTPStatus.BAD_REQUEST, "请填写班级名称", "missing_class_name")
        values = (
            name,
            _clean_text(payload.get("grade"), 40),
            _clean_text(payload.get("subject"), 80),
            _clean_text(payload.get("note"), 800),
        )
        with _connect(self._user_db_path(user)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if class_id is None:
                    cur = conn.execute(
                        """INSERT INTO classes(name, grade, subject, kind, note)
                           VALUES(?,?,?,?,?)""",
                        values[:3] + ("班课", values[3]),
                    )
                    class_id = int(cur.lastrowid)
                else:
                    exists = conn.execute(
                        "SELECT 1 FROM classes WHERE id=?", (int(class_id),)
                    ).fetchone()
                    if exists is None:
                        raise APIError(
                            HTTPStatus.NOT_FOUND,
                            "班级不存在",
                            "class_not_found",
                        )
                    conn.execute(
                        """UPDATE classes SET name=?, grade=?, subject=?, note=?
                           WHERE id=?""",
                        values + (int(class_id),),
                    )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                conn.rollback()
                raise APIError(
                    HTTPStatus.CONFLICT,
                    "这个班级名称已经存在",
                    "class_name_exists",
                ) from exc
            except Exception:
                conn.rollback()
                raise
        data = self.targets(user)
        item = next(
            (row for row in data["classes"] if int(row["id"]) == int(class_id)),
            None,
        )
        return {"class": item}

    def delete_class(self, user: dict[str, Any], class_id: int) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            used = int(
                conn.execute(
                    "SELECT COUNT(*) n FROM plans WHERE class_id=?",
                    (int(class_id),),
                ).fetchone()["n"]
            ) + int(
                conn.execute(
                    "SELECT COUNT(*) n FROM lessons WHERE class_id=?",
                    (int(class_id),),
                ).fetchone()["n"]
            )
            if used:
                raise APIError(
                    HTTPStatus.CONFLICT,
                    f"这个班级还有 {used} 节课程，请先处理这些课程",
                    "class_in_use",
                )
            conn.execute(
                "DELETE FROM class_members WHERE class_id=?", (int(class_id),)
            )
            cur = conn.execute("DELETE FROM classes WHERE id=?", (int(class_id),))
            conn.commit()
        if not cur.rowcount:
            raise APIError(HTTPStatus.NOT_FOUND, "班级不存在", "class_not_found")
        return {"deleted": True, "id": int(class_id)}

    def save_one_to_one(
        self,
        user: dict[str, Any],
        one_id: int | None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        raw_student_id = payload.get("student_id")
        requested_student_id = (
            _integer(raw_student_id, "学生")
            if raw_student_id not in (None, "", 0, "0")
            else None
        )
        name = _clean_text(payload.get("name"), 120)
        grade = _clean_text(payload.get("grade"), 40)
        school = _clean_text(payload.get("school"), 120)
        has_school_field = "school" in payload
        subject = _clean_text(payload.get("subject"), 80)
        status = _clean_text(payload.get("status") or "在读", 20)
        if status not in {"在读", "停课", "停用"}:
            raise APIError(HTTPStatus.BAD_REQUEST, "学生状态无效", "invalid_status")
        total_hours = _number(payload.get("total_hours"), 0.0) or 0.0
        if total_hours < 0:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "初始购买课时不能小于 0",
                "invalid_hours",
            )
        contact = _clean_text(payload.get("contact"), 120)
        note = _clean_text(payload.get("note"), 1200)
        billing_mode = _clean_text(payload.get("billing_mode") or "课时包", 20)
        if billing_mode not in {"课时包", "按次"}:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "一对一计费方式只能是课时包或按次",
                "invalid_billing_mode",
            )
        with _connect(self._user_db_path(user)) as conn:
            _ensure_lesson_charge_schema(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                linked_student = None
                if requested_student_id is not None:
                    linked_student = conn.execute(
                        """SELECT id, name, COALESCE(grade,'') grade,
                                  COALESCE(school,'') school,
                                  COALESCE(contact,'') contact
                           FROM students WHERE id=? LIMIT 1""",
                        (int(requested_student_id),),
                    ).fetchone()
                    if linked_student is None:
                        raise APIError(
                            HTTPStatus.NOT_FOUND,
                            "所选学生档案不存在，请先在学生名册建档",
                            "student_not_found",
                        )
                    if not name:
                        name = _clean_text(linked_student["name"], 120)
                    if not grade:
                        grade = _clean_text(linked_student["grade"], 40)
                    if not contact:
                        contact = _clean_text(linked_student["contact"], 120)
                if not name:
                    raise APIError(
                        HTTPStatus.BAD_REQUEST,
                        "请选择或填写学生姓名",
                        "missing_student_name",
                    )
                if one_id is None:
                    default_lesson_fee = _number(
                        payload.get("default_lesson_fee"), 0.0
                    ) or 0.0
                    if default_lesson_fee < 0:
                        raise APIError(
                            HTTPStatus.BAD_REQUEST,
                            "单节价格不能小于 0",
                            "invalid_lesson_fee",
                        )
                    if linked_student is not None:
                        student_id = int(linked_student["id"])
                        next_school = (
                            school
                            if has_school_field and school
                            else (school or str(linked_student["school"] or ""))
                        )
                        conn.execute(
                            """UPDATE students
                               SET name=?, grade=?, school=?,
                                   contact=CASE WHEN ? != '' THEN ? ELSE contact END
                               WHERE id=?""",
                            (
                                name,
                                grade,
                                next_school,
                                contact,
                                contact,
                                student_id,
                            ),
                        )
                    else:
                        if school:
                            student = conn.execute(
                                """SELECT id, COALESCE(school,'') school
                                   FROM students
                                   WHERE TRIM(name)=?
                                     AND (COALESCE(TRIM(school),'')=? OR COALESCE(TRIM(school),'')='')
                                   ORDER BY CASE WHEN COALESCE(TRIM(school),'')=? THEN 0 ELSE 1 END, id
                                   LIMIT 1""",
                                (name, school, school),
                            ).fetchone()
                        else:
                            student = conn.execute(
                                """SELECT id, COALESCE(school,'') school
                                   FROM students
                                   WHERE TRIM(name)=? ORDER BY id LIMIT 1""",
                                (name,),
                            ).fetchone()
                        if student is None:
                            cur_student = conn.execute(
                                """INSERT INTO students(name, grade, school, contact)
                                   VALUES(?,?,?,?)""",
                                (name, grade, school, contact),
                            )
                            student_id = int(cur_student.lastrowid)
                        else:
                            student_id = int(student["id"])
                            if school or grade:
                                conn.execute(
                                    """UPDATE students
                                       SET grade=CASE WHEN ? != '' THEN ? ELSE grade END,
                                           school=CASE WHEN ? != '' THEN ? ELSE school END
                                       WHERE id=?""",
                                    (grade, grade, school, school, student_id),
                                )
                    cur = conn.execute(
                        """INSERT INTO one_to_one_students(
                               name, grade, subject, total_hours, status,
                               contact, note, student_id, default_lesson_fee,
                               billing_mode
                           ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (
                            name,
                            grade,
                            subject,
                            total_hours,
                            status,
                            contact,
                            note,
                            student_id,
                            default_lesson_fee,
                            billing_mode,
                        ),
                    )
                    one_id = int(cur.lastrowid)
                else:
                    old = conn.execute(
                        """SELECT student_id, COALESCE(default_lesson_fee,0)
                                  default_lesson_fee,
                                  COALESCE(NULLIF(billing_mode,''),'课时包')
                                      billing_mode
                           FROM one_to_one_students WHERE id=?""",
                        (int(one_id),),
                    ).fetchone()
                    if old is None:
                        raise APIError(
                            HTTPStatus.NOT_FOUND,
                            "一对一学生不存在",
                            "one_to_one_not_found",
                        )
                    default_lesson_fee = (
                        _number(payload.get("default_lesson_fee"), None)
                        if "default_lesson_fee" in payload
                        else float(old["default_lesson_fee"] or 0)
                    )
                    if default_lesson_fee is None or default_lesson_fee < 0:
                        raise APIError(
                            HTTPStatus.BAD_REQUEST,
                            "单节价格不能小于 0",
                            "invalid_lesson_fee",
                        )
                    if "billing_mode" not in payload:
                        billing_mode = str(old["billing_mode"] or "课时包")
                    target_student_id = (
                        int(linked_student["id"])
                        if linked_student is not None
                        else (int(old["student_id"]) if old["student_id"] else None)
                    )
                    if target_student_id is None and (school or name):
                        cur_student = conn.execute(
                            """INSERT INTO students(name, grade, school, contact)
                               VALUES(?,?,?,?)""",
                            (name, grade, school, contact),
                        )
                        target_student_id = int(cur_student.lastrowid)
                    conn.execute(
                        """UPDATE one_to_one_students
                           SET name=?, grade=?, subject=?, total_hours=?,
                               status=?, contact=?, note=?, default_lesson_fee=?,
                               billing_mode=?, student_id=COALESCE(?, student_id)
                           WHERE id=?""",
                        (
                            name,
                            grade,
                            subject,
                            total_hours,
                            status,
                            contact,
                            note,
                            default_lesson_fee,
                            billing_mode,
                            target_student_id,
                            int(one_id),
                        ),
                    )
                    if target_student_id:
                        if has_school_field:
                            conn.execute(
                                """UPDATE students SET name=?, grade=?, school=?
                                   WHERE id=?""",
                                (name, grade, school, int(target_student_id)),
                            )
                        else:
                            conn.execute(
                                """UPDATE students SET name=?, grade=?
                                   WHERE id=?""",
                                (name, grade, int(target_student_id)),
                            )
                    if status in {"停课", "停用"}:
                        _clear_pending_one_to_one_plans(conn, [int(one_id)])
                conn.commit()
            except sqlite3.IntegrityError as exc:
                conn.rollback()
                raise APIError(
                    HTTPStatus.CONFLICT,
                    "这个一对一学生名称已经存在",
                    "one_to_one_exists",
                ) from exc
            except Exception:
                conn.rollback()
                raise
        data = self.targets(user)
        item = next(
            (
                row
                for row in data["one_to_one_students"]
                if int(row["id"]) == int(one_id)
            ),
            None,
        )
        return {"one_to_one_student": item}

    def delete_one_to_one(
        self, user: dict[str, Any], one_id: int
    ) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            used = int(
                conn.execute(
                    "SELECT COUNT(*) n FROM plans WHERE student_id=?",
                    (int(one_id),),
                ).fetchone()["n"]
            ) + int(
                conn.execute(
                    "SELECT COUNT(*) n FROM lessons WHERE student_id=?",
                    (int(one_id),),
                ).fetchone()["n"]
            )
            if _table_exists(conn, "hour_transactions"):
                used += int(
                    conn.execute(
                        "SELECT COUNT(*) n FROM hour_transactions WHERE student_id=?",
                        (int(one_id),),
                    ).fetchone()["n"]
                )
            if used:
                raise APIError(
                    HTTPStatus.CONFLICT,
                    f"这个学生还有 {used} 条课程或课时记录，不能删除",
                    "one_to_one_in_use",
                )
            cur = conn.execute(
                "DELETE FROM one_to_one_students WHERE id=?", (int(one_id),)
            )
            conn.commit()
        if not cur.rowcount:
            raise APIError(
                HTTPStatus.NOT_FOUND,
                "一对一学生不存在",
                "one_to_one_not_found",
            )
        return {"deleted": True, "id": int(one_id)}

    def save_location(
        self,
        user: dict[str, Any],
        location_id: int | None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        name = _clean_text(payload.get("name"), 120)
        if not name:
            raise APIError(HTTPStatus.BAD_REQUEST, "请填写地点名称", "missing_location_name")
        note = _clean_text(payload.get("note"), 500)
        active = 0 if str(payload.get("active", "1")).lower() in {"0", "false"} else 1
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with _connect(self._user_db_path(user)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                if location_id is None:
                    cur = conn.execute(
                        """INSERT INTO teaching_locations(name, active, note, created_at)
                           VALUES(?,?,?,?)""",
                        (name, active, note, now),
                    )
                    location_id = int(cur.lastrowid)
                else:
                    exists = conn.execute(
                        "SELECT 1 FROM teaching_locations WHERE id=?",
                        (int(location_id),),
                    ).fetchone()
                    if exists is None:
                        raise APIError(
                            HTTPStatus.NOT_FOUND,
                            "授课地点不存在",
                            "location_not_found",
                        )
                    conn.execute(
                        """UPDATE teaching_locations
                           SET name=?, active=?, note=? WHERE id=?""",
                        (name, active, note, int(location_id)),
                    )
                    conn.execute(
                        "UPDATE plans SET location=? WHERE location_id=?",
                        (name, int(location_id)),
                    )
                    conn.execute(
                        "UPDATE lessons SET location=? WHERE location_id=?",
                        (name, int(location_id)),
                    )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                conn.rollback()
                raise APIError(
                    HTTPStatus.CONFLICT,
                    "这个地点已经存在",
                    "location_exists",
                ) from exc
            except Exception:
                conn.rollback()
                raise
        data = self.targets(user)
        item = next(
            (
                row
                for row in data["locations"]
                if int(row["id"]) == int(location_id)
            ),
            None,
        )
        return {"location": item}

    def delete_location(
        self, user: dict[str, Any], location_id: int
    ) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            used = int(
                conn.execute(
                    "SELECT COUNT(*) n FROM plans WHERE location_id=?",
                    (int(location_id),),
                ).fetchone()["n"]
            ) + int(
                conn.execute(
                    "SELECT COUNT(*) n FROM lessons WHERE location_id=?",
                    (int(location_id),),
                ).fetchone()["n"]
            )
            if _table_exists(conn, "location_settlements"):
                used += int(
                    conn.execute(
                        """SELECT COUNT(*) n FROM location_settlements
                           WHERE location_id=?""",
                        (int(location_id),),
                    ).fetchone()["n"]
                )
            if used:
                raise APIError(
                    HTTPStatus.CONFLICT,
                    f"这个地点还有 {used} 条关联记录，可以改为停用",
                    "location_in_use",
                )
            cur = conn.execute(
                "DELETE FROM teaching_locations WHERE id=?", (int(location_id),)
            )
            conn.commit()
        if not cur.rowcount:
            raise APIError(
                HTTPStatus.NOT_FOUND,
                "授课地点不存在",
                "location_not_found",
            )
        return {"deleted": True, "id": int(location_id)}

    def change_hours(
        self,
        user: dict[str, Any],
        one_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        kind = _clean_text(payload.get("transaction_type"), 30)
        if kind == "initial":
            hours = _number(payload.get("hours"), None)
            if hours is None or hours < 0:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "初始购买课时不能小于 0",
                    "invalid_hours",
                )
            with _connect(self._user_db_path(user)) as conn:
                cur = conn.execute(
                    "UPDATE one_to_one_students SET total_hours=? WHERE id=?",
                    (hours, int(one_id)),
                )
                conn.commit()
            if not cur.rowcount:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "一对一学生不存在",
                    "one_to_one_not_found",
                )
        else:
            if kind not in {"renewal", "adjustment"}:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "课时变动类型无效",
                    "invalid_hour_transaction",
                )
            delta = _number(payload.get("hours_delta"), None)
            if delta is None or (kind == "renewal" and delta <= 0) or (
                kind == "adjustment" and delta == 0
            ):
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "课时变化数量不正确",
                    "invalid_hours",
                )
            occurred_at = _parse_date(
                payload.get("occurred_at"),
                date.today(),
            )
            note = _clean_text(payload.get("note"), 500)
            if kind == "adjustment" and not note:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "请填写调整原因",
                    "missing_hour_note",
                )
            with _connect(self._user_db_path(user)) as conn:
                if not _table_exists(conn, "hour_transactions"):
                    raise APIError(
                        HTTPStatus.CONFLICT,
                        "当前数据库缺少课时记录表，请先在网页端打开一次课时管理",
                        "hour_transactions_unavailable",
                    )
                exists = conn.execute(
                    "SELECT 1 FROM one_to_one_students WHERE id=?",
                    (int(one_id),),
                ).fetchone()
                if exists is None:
                    raise APIError(
                        HTTPStatus.NOT_FOUND,
                        "一对一学生不存在",
                        "one_to_one_not_found",
                    )
                conn.execute(
                    """INSERT INTO hour_transactions(
                           student_id, transaction_type, hours_delta, occurred_at,
                           note, created_at, created_by
                       ) VALUES(?,?,?,?,?,?,?)""",
                    (
                        int(one_id),
                        kind,
                        delta,
                        str(occurred_at),
                        note,
                        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        int(user["id"]),
                    ),
                )
                conn.commit()
        data = self.targets(user)
        item = next(
            (
                row
                for row in data["one_to_one_students"]
                if int(row["id"]) == int(one_id)
            ),
            None,
        )
        return {"one_to_one_student": item}

    def hour_ledger(
        self, user: dict[str, Any], one_id: int
    ) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            student = conn.execute(
                """SELECT id, name, COALESCE(total_hours,0) total_hours
                   FROM one_to_one_students WHERE id=?""",
                (int(one_id),),
            ).fetchone()
            if student is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "一对一学生不存在",
                    "one_to_one_not_found",
                )
            items = [
                {
                    "date": "",
                    "type": "初始购买",
                    "hours": float(student["total_hours"] or 0),
                    "note": "初始购买课时",
                }
            ]
            if _table_exists(conn, "hour_transactions"):
                rows = conn.execute(
                    """SELECT occurred_at, transaction_type, hours_delta, note
                       FROM hour_transactions WHERE student_id=?
                       ORDER BY occurred_at DESC, id DESC""",
                    (int(one_id),),
                ).fetchall()
                for row in rows:
                    items.append(
                        {
                            "date": str(row["occurred_at"] or ""),
                            "type": (
                                "续费"
                                if row["transaction_type"] == "renewal"
                                else "课时调整"
                            ),
                            "hours": float(row["hours_delta"] or 0),
                            "note": str(row["note"] or ""),
                        }
                    )
            rows = conn.execute(
                """SELECT lesson_date, start, COALESCE(subject,'') subject
                   FROM lessons
                   WHERE target_type='一对一' AND student_id=?
                   ORDER BY lesson_date DESC, start DESC""",
                (int(one_id),),
            ).fetchall()
            for row in rows:
                items.append(
                    {
                        "date": str(row["lesson_date"] or ""),
                        "type": "已上课",
                        "hours": -1,
                        "note": " ".join(
                            item
                            for item in (
                                str(row["subject"] or "课程"),
                                str(row["start"] or ""),
                            )
                            if item
                        ),
                    }
                )
        return {"student": dict(student), "items": items}

    def set_default_lesson_fee(
        self,
        user: dict[str, Any],
        one_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        amount = _number(payload.get("default_lesson_fee"), None)
        if amount is None or amount < 0 or amount > 1000000:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "单节价格应为 0 到 1000000 元",
                "invalid_lesson_fee",
            )
        with _connect(self._user_db_path(user)) as conn:
            _ensure_lesson_charge_schema(conn)
            cur = conn.execute(
                """UPDATE one_to_one_students
                   SET default_lesson_fee=? WHERE id=?""",
                (amount, int(one_id)),
            )
            conn.commit()
        if not cur.rowcount:
            raise APIError(
                HTTPStatus.NOT_FOUND,
                "一对一学生不存在",
                "one_to_one_not_found",
            )
        return {
            "one_to_one_id": int(one_id),
            "default_lesson_fee": float(amount),
        }

    def lesson_charges(
        self, user: dict[str, Any], student_id: int
    ) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            _ensure_lesson_charge_schema(conn)
            student = conn.execute(
                "SELECT id, name FROM students WHERE id=?",
                (int(student_id),),
            ).fetchone()
            if student is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "学生不存在",
                    "student_not_found",
                )
            one_rows = [
                {
                    "id": int(row["id"]),
                    "subject": str(row["subject"] or ""),
                    "default_lesson_fee": float(row["default_lesson_fee"] or 0),
                }
                for row in conn.execute(
                    """SELECT id, COALESCE(subject,'') subject,
                              COALESCE(default_lesson_fee,0) default_lesson_fee
                       FROM one_to_one_students
                       WHERE student_id=?
                       ORDER BY status, subject, id""",
                    (int(student_id),),
                ).fetchall()
            ]
            items = [
                {
                    "id": int(row["id"]),
                    "plan_id": int(row["plan_id"]),
                    "one_to_one_id": int(row["one_to_one_id"]),
                    "subject": str(row["subject"] or "一对一"),
                    "lesson_date": str(row["lesson_date"] or ""),
                    "start": str(row["start"] or ""),
                    "amount": float(row["amount"] or 0),
                    "status": str(row["status"] or "未收"),
                    "paid_at": str(row["paid_at"] or ""),
                    "note": str(row["note"] or ""),
                }
                for row in conn.execute(
                    """SELECT id, plan_id, one_to_one_id, subject, lesson_date,
                              start, amount, status, paid_at, note
                       FROM lesson_charges
                       WHERE student_id=?
                       ORDER BY lesson_date DESC, start DESC, id DESC""",
                    (int(student_id),),
                ).fetchall()
            ]
        by_one_to_one: dict[int, list[dict[str, Any]]] = {}
        for item in items:
            by_one_to_one.setdefault(item["one_to_one_id"], []).append(item)
        for one in one_rows:
            related = by_one_to_one.get(one["id"], [])
            one["unpaid_count"] = sum(
                1 for item in related if item["status"] == "未收"
            )
            one["unpaid_amount"] = round(
                sum(
                    item["amount"]
                    for item in related
                    if item["status"] == "未收"
                ),
                2,
            )
            one["paid_count"] = sum(
                1 for item in related if item["status"] == "已收"
            )
        unpaid = [item for item in items if item["status"] == "未收"]
        paid = [item for item in items if item["status"] == "已收"]
        return {
            "student": dict(student),
            "one_to_one_students": one_rows,
            "items": items,
            "summary": {
                "unpaid_count": len(unpaid),
                "unpaid_amount": round(
                    sum(item["amount"] for item in unpaid), 2
                ),
                "paid_count": len(paid),
                "paid_amount": round(
                    sum(item["amount"] for item in paid), 2
                ),
                "waived_count": sum(
                    1 for item in items if item["status"] == "免收"
                ),
            },
        }

    def update_lesson_charge(
        self,
        user: dict[str, Any],
        charge_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        status = _clean_text(payload.get("status"), 10)
        if status not in {"未收", "已收", "免收"}:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "收款状态无效",
                "invalid_lesson_charge_status",
            )
        with _connect(self._user_db_path(user)) as conn:
            _ensure_lesson_charge_schema(conn)
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT amount, note FROM lesson_charges WHERE id=?",
                    (int(charge_id),),
                ).fetchone()
                if row is None:
                    raise APIError(
                        HTTPStatus.NOT_FOUND,
                        "收款记录不存在",
                        "lesson_charge_not_found",
                    )
                amount = (
                    _number(payload.get("amount"), None)
                    if "amount" in payload
                    else float(row["amount"] or 0)
                )
                if amount is None or amount < 0 or amount > 1000000:
                    raise APIError(
                        HTTPStatus.BAD_REQUEST,
                        "收款金额应为 0 到 1000000 元",
                        "invalid_lesson_amount",
                    )
                if status == "已收" and amount <= 0:
                    raise APIError(
                        HTTPStatus.BAD_REQUEST,
                        "标记已收时金额必须大于 0",
                        "invalid_lesson_amount",
                    )
                note = (
                    _clean_text(payload.get("note"), 500)
                    if "note" in payload
                    else str(row["note"] or "")
                )
                now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                paid_at = "" if status == "未收" else now
                conn.execute(
                    """UPDATE lesson_charges
                       SET amount=?, status=?, paid_at=?, note=?, updated_at=?
                       WHERE id=?""",
                    (
                        amount,
                        status,
                        paid_at,
                        note,
                        now,
                        int(charge_id),
                    ),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {
            "id": int(charge_id),
            "amount": float(amount),
            "status": status,
            "paid_at": paid_at,
            "note": note,
        }

    def students(self, user: dict[str, Any], status: str = "全部") -> dict[str, Any]:
        self._require_teacher(user)
        sql = """SELECT s.id, s.name, COALESCE(s.school,'') school,
                        COALESCE(s.grade,'') grade, COALESCE(s.status,'在读') status,
                        COALESCE(s.contact,'') contact, COALESCE(s.note,'') note,
                        COALESCE(GROUP_CONCAT(DISTINCT c.name),'') classes,
                        EXISTS(
                            SELECT 1 FROM one_to_one_students o
                            WHERE o.student_id=s.id
                        ) has_one_to_one
                 FROM students s
                 LEFT JOIN class_members cm ON cm.student_id=s.id
                 LEFT JOIN classes c ON c.id=cm.class_id"""
        params: list[Any] = []
        if status and status != "全部":
            sql += " WHERE COALESCE(s.status,'在读')=?"
            params.append(status)
        sql += " GROUP BY s.id ORDER BY s.name"
        with _connect(self._user_db_path(user)) as conn:
            promoted_count = _sync_academic_year_grades(
                conn, demo_mode=bool(user.get("demo_mode"))
            )
            rows = [dict(row) for row in conn.execute(sql, params).fetchall()]
            classes = [
                dict(row)
                for row in conn.execute(
                    """SELECT id, name, grade, subject FROM classes
                       WHERE COALESCE(kind,'班课')!='一对一' ORDER BY name"""
                ).fetchall()
            ]
        for row in rows:
            row["has_one_to_one"] = bool(row["has_one_to_one"])
            row["kind"] = "·".join(
                item
                for item in (
                    "班课" if row["classes"] else "",
                    "一对一" if row["has_one_to_one"] else "",
                )
                if item
            ) or "—"
        return {
            "items": rows,
            "classes": classes,
            "promoted_count": promoted_count,
        }

    def save_students(
        self,
        user: dict[str, Any],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        names = [
            _clean_text(item, 120)
            for item in str(payload.get("names") or "").splitlines()
            if _clean_text(item, 120)
        ]
        if not names:
            raise APIError(HTTPStatus.BAD_REQUEST, "请填写学生姓名", "missing_student_names")
        school = _clean_text(payload.get("school"), 120)
        grade = _clean_text(payload.get("grade"), 40)
        contact = _clean_text(payload.get("contact"), 120)
        class_ids = []
        for value in payload.get("class_ids") or []:
            class_ids.append(_integer(value, "班级"))

        one_to_one_cfg = payload.get("one_to_one")
        enable_one_to_one = bool(payload.get("enable_one_to_one")) or (
            isinstance(one_to_one_cfg, dict)
            and bool(one_to_one_cfg.get("enabled", True))
        )
        o2o_subject = ""
        o2o_billing_mode = "课时包"
        o2o_total_hours = 0.0
        o2o_fee = 0.0
        if enable_one_to_one:
            cfg = one_to_one_cfg if isinstance(one_to_one_cfg, dict) else payload
            o2o_subject = _clean_text(
                cfg.get("subject") or payload.get("one_to_one_subject"), 80
            )
            o2o_billing_mode = _clean_text(
                cfg.get("billing_mode")
                or payload.get("one_to_one_billing_mode")
                or "课时包",
                20,
            )
            if o2o_billing_mode not in {"课时包", "按次"}:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "一对一计费方式只能是课时包或按次",
                    "invalid_billing_mode",
                )
            o2o_total_hours = (
                _number(
                    cfg.get("total_hours")
                    if "total_hours" in cfg
                    else payload.get("one_to_one_total_hours"),
                    0.0,
                )
                or 0.0
            )
            if o2o_total_hours < 0:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "初始购买课时不能小于 0",
                    "invalid_hours",
                )
            o2o_fee = (
                _number(
                    cfg.get("default_lesson_fee")
                    if "default_lesson_fee" in cfg
                    else payload.get("one_to_one_fee"),
                    0.0,
                )
                or 0.0
            )
            if o2o_fee < 0:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "单节价格不能小于 0",
                    "invalid_lesson_fee",
                )

        added = reused = 0
        student_ids: list[int] = []
        one_to_one_ids: list[int] = []
        current_year = _current_academic_year()
        with _connect(self._user_db_path(user)) as conn:
            _sync_academic_year_grades(
                conn, demo_mode=bool(user.get("demo_mode"))
            )
            if enable_one_to_one:
                _ensure_lesson_charge_schema(conn)
            has_year_col = _column_exists(conn, "students", "grade_academic_year")
            conn.execute("BEGIN IMMEDIATE")
            try:
                for name in names:
                    if school:
                        row = conn.execute(
                            """SELECT id FROM students
                               WHERE TRIM(name)=?
                                 AND COALESCE(TRIM(school),'')=?
                                 AND (COALESCE(TRIM(grade),'')=? OR ?='')
                               ORDER BY id LIMIT 1""",
                            (name, school, grade, grade),
                        ).fetchone()
                    elif grade:
                        row = conn.execute(
                            """SELECT id FROM students
                               WHERE TRIM(name)=?
                                 AND (COALESCE(TRIM(grade),'')=? OR COALESCE(TRIM(grade),'')='')
                               ORDER BY id LIMIT 1""",
                            (name, grade),
                        ).fetchone()
                    else:
                        row = conn.execute(
                            """SELECT id FROM students
                               WHERE TRIM(name)=? ORDER BY id LIMIT 1""",
                            (name,),
                        ).fetchone()
                    if row is None:
                        if has_year_col:
                            cur = conn.execute(
                                """INSERT INTO students(
                                       name, grade, contact, school, status, grade_academic_year
                                   ) VALUES(?,?,?,?,?,?)""",
                                (name, grade, contact, school, "在读", current_year),
                            )
                        else:
                            cur = conn.execute(
                                """INSERT INTO students(
                                       name, grade, contact, school, status
                                   ) VALUES(?,?,?,?,?)""",
                                (name, grade, contact, school, "在读"),
                            )
                        student_id = int(cur.lastrowid)
                        added += 1
                    else:
                        student_id = int(row["id"])
                        reused += 1
                        if school or grade or contact:
                            conn.execute(
                                """UPDATE students
                                   SET school=CASE WHEN ? != '' THEN ? ELSE school END,
                                       grade=CASE WHEN ? != '' THEN ? ELSE grade END,
                                       contact=CASE WHEN ? != '' THEN ? ELSE contact END
                                   WHERE id=?""",
                                (school, school, grade, grade, contact, contact, student_id),
                            )
                    if student_id not in student_ids:
                        student_ids.append(student_id)
                    for class_id in class_ids:
                        if conn.execute(
                            "SELECT 1 FROM classes WHERE id=?",
                            (int(class_id),),
                        ).fetchone():
                            conn.execute(
                                """INSERT OR IGNORE INTO class_members(
                                       class_id, student_id
                                   ) VALUES(?,?)""",
                                (int(class_id), student_id),
                            )
                    if enable_one_to_one and _table_exists(conn, "one_to_one_students"):
                        existing_o2o = conn.execute(
                            """SELECT id FROM one_to_one_students
                               WHERE student_id=?
                                  OR (student_id IS NULL AND TRIM(name)=?)
                               ORDER BY id LIMIT 1""",
                            (student_id, name),
                        ).fetchone()
                        if existing_o2o is None:
                            cur_o2o = conn.execute(
                                """INSERT INTO one_to_one_students(
                                       name, grade, subject, total_hours, status,
                                       contact, note, student_id, default_lesson_fee,
                                       billing_mode
                                   ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                                (
                                    name,
                                    grade,
                                    o2o_subject,
                                    o2o_total_hours if o2o_billing_mode == "课时包" else 0.0,
                                    "在读",
                                    contact,
                                    "",
                                    student_id,
                                    o2o_fee,
                                    o2o_billing_mode,
                                ),
                            )
                            one_to_one_ids.append(int(cur_o2o.lastrowid))
                        else:
                            o2o_id = int(existing_o2o["id"])
                            conn.execute(
                                """UPDATE one_to_one_students
                                   SET student_id=?,
                                       grade=CASE WHEN ? != '' THEN ? ELSE grade END,
                                       subject=CASE WHEN ? != '' THEN ? ELSE subject END,
                                       contact=CASE WHEN ? != '' THEN ? ELSE contact END,
                                       billing_mode=?
                                   WHERE id=?""",
                                (
                                    student_id,
                                    grade,
                                    grade,
                                    o2o_subject,
                                    o2o_subject,
                                    contact,
                                    contact,
                                    o2o_billing_mode,
                                    o2o_id,
                                ),
                            )
                            one_to_one_ids.append(o2o_id)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {
            "added": added,
            "reused": reused,
            "student_ids": student_ids,
            "one_to_one_ids": one_to_one_ids,
        }

    def update_student(
        self,
        user: dict[str, Any],
        student_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        name = _clean_text(payload.get("name"), 120)
        if not name:
            raise APIError(HTTPStatus.BAD_REQUEST, "请填写学生姓名", "missing_student_name")
        status = _clean_text(payload.get("status") or "在读", 20)
        if status not in {"在读", "停课"}:
            raise APIError(HTTPStatus.BAD_REQUEST, "学生状态无效", "invalid_status")
        with _connect(self._user_db_path(user)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                old = conn.execute(
                    "SELECT status FROM students WHERE id=? LIMIT 1",
                    (int(student_id),),
                ).fetchone()
                if old is None:
                    raise APIError(
                        HTTPStatus.NOT_FOUND,
                        "学生不存在",
                        "student_not_found",
                    )
                cur = conn.execute(
                    """UPDATE students
                       SET name=?, grade=?, status=?, contact=?, note=?, school=?
                       WHERE id=?""",
                    (
                        name,
                        _clean_text(payload.get("grade"), 40),
                        status,
                        _clean_text(payload.get("contact"), 120),
                        _clean_text(payload.get("note"), 1200),
                        _clean_text(payload.get("school"), 120),
                        int(student_id),
                    ),
                )
                if _table_exists(conn, "one_to_one_students"):
                    conn.execute(
                        """UPDATE one_to_one_students
                           SET name=?, grade=?, status=?
                           WHERE student_id=?""",
                        (
                            name,
                            _clean_text(payload.get("grade"), 40),
                            status,
                            int(student_id),
                        ),
                    )
                    if status == "停课":
                        o2o_rows = conn.execute(
                            "SELECT id FROM one_to_one_students WHERE student_id=?",
                            (int(student_id),),
                        ).fetchall()
                        _clear_pending_one_to_one_plans(
                            conn, [int(r["id"]) for r in o2o_rows]
                        )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        if not cur.rowcount:
            raise APIError(
                HTTPStatus.NOT_FOUND,
                "学生不存在",
                "student_not_found",
            )
        return self.student_detail(user, student_id)

    def _guardian_status_for_student(
        self, user: dict[str, Any], student_id: int
    ) -> dict[str, Any]:
        with _connect(self._user_db_path(user)) as conn:
            account = conn.execute(
                """SELECT id, username, active FROM users
                   WHERE student_id=? AND role='student'
                   ORDER BY id LIMIT 1""",
                (int(student_id),),
            ).fetchone()
        if account is None:
            return {
                "has_account": False,
                "account_username": "",
                "account_active": False,
                "bound": False,
                "guardian_count": 0,
                "available": True,
            }
        result = {
            "has_account": True,
            "account_username": str(account["username"]),
            "account_active": bool(account["active"]),
            "bound": False,
            "guardian_count": 0,
            "available": True,
        }
        path = self.context.platform_db_path
        if path is None or not path.is_file():
            result["available"] = False
            return result
        try:
            db_slug = _normalize_slug(str(user.get("db_slug") or "default"))
            with self._wechat_bindings_connection() as conn:
                row = conn.execute(
                    """SELECT COUNT(DISTINCT openid) guardian_count
                       FROM guardian_wechat_links
                       WHERE db_slug=? AND user_id=? AND active=1""",
                    (db_slug, int(account["id"])),
                ).fetchone()
            count = int(row["guardian_count"] or 0) if row else 0
            result["guardian_count"] = count
            result["bound"] = count > 0
        except Exception:
            result["available"] = False
        return result

    def set_class_members(
        self,
        user: dict[str, Any],
        class_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        ids = [_integer(value, "学生") for value in payload.get("student_ids") or []]
        with _connect(self._user_db_path(user)) as conn:
            if conn.execute(
                "SELECT 1 FROM classes WHERE id=?", (int(class_id),)
            ).fetchone() is None:
                raise APIError(HTTPStatus.NOT_FOUND, "班级不存在", "class_not_found")
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    "DELETE FROM class_members WHERE class_id=?", (int(class_id),)
                )
                for student_id in ids:
                    if conn.execute(
                        "SELECT 1 FROM students WHERE id=?",
                        (int(student_id),),
                    ).fetchone():
                        conn.execute(
                            """INSERT OR IGNORE INTO class_members(
                                   class_id, student_id
                               ) VALUES(?,?)""",
                            (int(class_id), int(student_id)),
                        )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        data = self.targets(user)
        item = next(
            (row for row in data["classes"] if int(row["id"]) == int(class_id)),
            None,
        )
        return {"class": item}

    def student_detail(
        self, user: dict[str, Any], student_id: int
    ) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            _ensure_lesson_charge_schema(conn)
            row = conn.execute(
                """SELECT id, name, COALESCE(class_name,'') class_name,
                          COALESCE(grade,'') grade, COALESCE(school,'') school,
                          COALESCE(contact,'') contact,
                          COALESCE(status,'在读') status,
                          COALESCE(note,'') note
                   FROM students WHERE id=?""",
                (int(student_id),),
            ).fetchone()
            if row is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "学生不存在",
                    "student_not_found",
                )
            student = dict(row)
            student["classes"] = self._student_class_names(conn, int(student_id))
            lessons = [
                dict(item)
                for item in conn.execute(
                    """SELECT id, plan_date, start, end, COALESCE(subject,'') subject,
                              COALESCE(location,'') location,
                              COALESCE(status,'') status,
                              COALESCE(note,'') note
                       FROM plans
                       WHERE (
                           target_type='班级' AND class_id IN
                             (SELECT class_id FROM class_members WHERE student_id=?)
                       ) OR (
                           target_type='一对一' AND student_id IN
                             (SELECT id FROM one_to_one_students WHERE student_id=?)
                       )
                       ORDER BY plan_date DESC, start DESC LIMIT 50""",
                    (int(student_id), int(student_id)),
                ).fetchall()
            ]
            has_att = _table_exists(conn, "plan_attendance")
            leave_plan_ids = (
                {
                    int(r["plan_id"])
                    for r in conn.execute(
                        "SELECT plan_id FROM plan_attendance WHERE student_id=? AND status='请假'",
                        (int(student_id),),
                    ).fetchall()
                }
                if has_att
                else set()
            )
            class_rows = conn.execute(
                """SELECT c.id, c.name, COALESCE(c.subject,'') subject
                   FROM class_members cm
                   JOIN classes c ON c.id=cm.class_id
                   WHERE cm.student_id=?
                   ORDER BY c.name, c.id""",
                (int(student_id),),
            ).fetchall()
            by_class: list[dict[str, Any]] = []
            total_class_done = 0
            total_class_leave = 0
            for cr in class_rows:
                cid = int(cr["id"])
                done_ids = [
                    int(p["id"])
                    for p in conn.execute(
                        """SELECT id FROM plans
                           WHERE target_type='班级' AND class_id=? AND status=?""",
                        (cid, STATUS_DONE),
                    ).fetchall()
                ]
                leave_cnt = sum(1 for pid in done_ids if pid in leave_plan_ids)
                total_cnt = len(done_ids)
                attended_cnt = max(0, total_cnt - leave_cnt)
                total_class_done += total_cnt
                total_class_leave += leave_cnt
                by_class.append(
                    {
                        "class_id": cid,
                        "class_name": str(cr["name"]),
                        "subject": str(cr["subject"]),
                        "total_lessons": total_cnt,
                        "attended_lessons": attended_cnt,
                        "leave_lessons": leave_cnt,
                    }
                )
            for item in lessons:
                if int(item["id"]) in leave_plan_ids:
                    item["attendance_status"] = "请假"
                else:
                    item["attendance_status"] = "出勤"
            class_hours_summary = {
                "total_lessons": total_class_done,
                "attended_lessons": max(0, total_class_done - total_class_leave),
                "leave_lessons": total_class_leave,
                "by_class": by_class,
            }
        report = self.student_report(user, int(student_id))
        return {
            "student": student,
            "lessons": lessons,
            "class_hours_summary": class_hours_summary,
            "grades": report["items"],
            "weak_knowledge": report["weak_knowledge"],
            "reasons": report["reasons"],
            "guardian": self._guardian_status_for_student(user, int(student_id)),
            "lesson_charge": (
                self.lesson_charges(user, int(student_id))
                if user["role"] == "teacher"
                else None
            ),
        }

    def student_report(
        self, user: dict[str, Any], student_id: int
    ) -> dict[str, Any]:
        self._require_content_access(user)
        if user["role"] == "student" and int(user.get("student_id") or 0) != int(student_id):
            raise APIError(HTTPStatus.FORBIDDEN, "无权查看其他学生", "student_forbidden")
        with _connect(self._user_db_path(user)) as conn:
            student = self._student_row(conn, int(student_id))
            if student is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "学生档案不存在",
                    "student_not_found",
                )
            exams = self._exam_rows(conn)
            scores = self._scores_for_student(conn, int(student_id))
            ctx = self._eligibility_context(conn)
            items = []
            for exam in exams:
                if not self._student_eligible(conn, student, exam, ctx=ctx):
                    continue
                items.append(self._grade_summary(exam, scores.get(int(exam["id"]))))
        reason_counts: dict[str, int] = {}
        knowledge_counts: dict[str, int] = {}
        for item in items:
            for reason in re.split(r"[,，、;\s]+", str(item.get("reasons") or "")):
                reason = reason.strip()
                if reason:
                    reason_counts[reason] = reason_counts.get(reason, 0) + 1
            for knowledge in re.split(
                r"[,，、;；\s]+",
                str(item.get("knowledge") or ""),
            ):
                knowledge = knowledge.strip()
                if knowledge:
                    knowledge_counts[knowledge] = knowledge_counts.get(knowledge, 0) + 1
        return {
            "student": student,
            "items": items,
            "reasons": [
                {"name": key, "count": value}
                for key, value in sorted(
                    reason_counts.items(),
                    key=lambda pair: (-pair[1], pair[0]),
                )
            ],
            "weak_knowledge": [
                {"name": key, "count": value}
                for key, value in sorted(
                    knowledge_counts.items(),
                    key=lambda pair: (-pair[1], pair[0]),
                )
            ],
        }

    def semester_report(
        self,
        user: dict[str, Any],
        student_id: int,
        start_text: str | None = None,
        end_text: str | None = None,
    ) -> dict[str, Any]:
        self._require_content_access(user)
        if user["role"] == "student" and int(user.get("student_id") or 0) != int(student_id):
            raise APIError(HTTPStatus.FORBIDDEN, "无权查看其他学生", "student_forbidden")
        today = date.today()
        end = _parse_date(end_text, today)
        default_start = (
            date(end.year, 2, 1)
            if end.month >= 8
            else date(end.year, 1, 1)
        )
        start = _parse_date(start_text, default_start)
        if start > end:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "报告开始日期不能晚于结束日期",
                "invalid_report_range",
            )
        report = self.student_report(user, int(student_id))
        grades = [
            item
            for item in report["items"]
            if str(item.get("exam_date") or "") >= str(start)
            and str(item.get("exam_date") or "") <= str(end)
        ]
        scored = [
            item
            for item in grades
            if item.get("score") is not None
            and float(item.get("full_score") or 0) > 0
        ]
        rates = [
            float(item["score"]) / float(item["full_score"]) * 100
            for item in scored
        ]
        with _connect(self._user_db_path(user)) as conn:
            lesson_rows = conn.execute(
                """SELECT COALESCE(target_type,'') target_type,
                          COALESCE(subject,'') subject,
                          COUNT(*) lesson_count,
                          COALESCE(SUM(hours),0) total_hours
                   FROM lessons
                   WHERE lesson_date BETWEEN ? AND ?
                     AND (
                       (target_type='班级' AND class_id IN
                         (SELECT class_id FROM class_members WHERE student_id=?))
                       OR
                       (target_type='一对一' AND student_id IN
                         (SELECT id FROM one_to_one_students WHERE student_id=?))
                     )
                   GROUP BY target_type, subject
                   ORDER BY target_type, subject""",
                (
                    str(start),
                    str(end),
                    int(student_id),
                    int(student_id),
                ),
            ).fetchall()
            feedback: list[dict[str, Any]] = []
            if _course_feedback_schema_exists(conn):
                feedback = [
                    dict(row)
                    for row in conn.execute(
                        """SELECT f.content, f.published_at, p.plan_date,
                                  COALESCE(p.subject,'') subject,
                                  p.target_type
                           FROM course_feedback f
                           JOIN plans p ON p.id=f.plan_id
                           JOIN course_feedback_recipients r
                             ON r.feedback_id=f.id
                           WHERE r.student_id=?
                             AND f.status='published'
                             AND p.plan_date BETWEEN ? AND ?
                           ORDER BY p.plan_date DESC, f.id DESC
                           LIMIT 50""",
                        (int(student_id), str(start), str(end)),
                    ).fetchall()
                ]
        lesson_total = sum(int(row["lesson_count"] or 0) for row in lesson_rows)
        hours_total = sum(float(row["total_hours"] or 0) for row in lesson_rows)
        subject_counts: dict[str, int] = {}
        for row in lesson_rows:
            subject = str(row["subject"] or "未填科目")
            subject_counts[subject] = subject_counts.get(subject, 0) + int(
                row["lesson_count"] or 0
            )
        return {
            "student": report["student"],
            "period": {
                "start": str(start),
                "end": str(end),
                "label": f"{start} 至 {end}",
            },
            "summary": {
                "exam_count": len(grades),
                "scored_count": len(scored),
                "average_rate": round(sum(rates) / len(rates), 1) if rates else None,
                "lesson_count": lesson_total,
                "class_lesson_count": sum(
                    int(row["lesson_count"] or 0)
                    for row in lesson_rows
                    if row["target_type"] == TARGET_CLASS
                ),
                "one_to_one_lesson_count": sum(
                    int(row["lesson_count"] or 0)
                    for row in lesson_rows
                    if row["target_type"] == TARGET_ONE
                ),
                "hours": round(hours_total, 2),
            },
            "grades": grades,
            "subjects": [
                {"name": name, "lesson_count": count}
                for name, count in sorted(
                    subject_counts.items(),
                    key=lambda item: (-item[1], item[0]),
                )
            ],
            "weak_knowledge": report["weak_knowledge"][:8],
            "reasons": report["reasons"][:8],
            "feedback": feedback,
        }

    def class_report(
        self, user: dict[str, Any], class_id: int
    ) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            class_row = conn.execute(
                """SELECT id, name, grade, subject
                   FROM classes
                   WHERE id=? AND COALESCE(kind,'班课')!='一对一'""",
                (int(class_id),),
            ).fetchone()
            if class_row is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "班级不存在",
                    "class_not_found",
                )
            members = [
                dict(row)
                for row in conn.execute(
                    """SELECT s.id, s.name, s.grade,
                              COALESCE(s.school,'') school,
                              COALESCE(s.status,'在读') status
                       FROM students s
                       JOIN class_members cm ON cm.student_id=s.id
                       WHERE cm.class_id=?
                       ORDER BY s.name, s.id""",
                    (int(class_id),),
                ).fetchall()
            ]
            exams = self._exam_rows(conn)
            ctx = self._eligibility_context(conn)
            status_expr = (
                "COALESCE(sc.status,'')"
                if _column_exists(conn, "scores", "status")
                else "''"
            )
            items = []
            for exam in exams:
                eligible = [
                    student
                    for student in members
                    if self._student_eligible(conn, student, exam, ctx=ctx)
                ]
                if not eligible:
                    continue
                score_rows = conn.execute(
                    f"""SELECT sc.student_id, sc.score, {status_expr} status
                        FROM scores sc
                        WHERE sc.exam_id=?""",
                    (int(exam["id"]),),
                ).fetchall()
                by_student = {
                    int(row["student_id"]): dict(row) for row in score_rows
                }
                recorded_scores = []
                absent_count = 0
                for student in eligible:
                    score = by_student.get(int(student["id"]))
                    if score and score.get("score") is not None:
                        recorded_scores.append(float(score["score"]))
                    elif score and self._score_status(score) == "缺考":
                        absent_count += 1
                full_score = float(exam.get("full_score") or 0)
                average_score = (
                    round(sum(recorded_scores) / len(recorded_scores), 1)
                    if recorded_scores
                    else None
                )
                average_rate = (
                    round(
                        sum(
                            score / full_score * 100
                            for score in recorded_scores
                        )
                        / len(recorded_scores),
                        1,
                    )
                    if recorded_scores and full_score > 0
                    else None
                )
                item = dict(exam)
                item["exam_id"] = int(exam["id"])
                item.update(
                    {
                        "expected_count": len(eligible),
                        "recorded_count": len(recorded_scores),
                        "absent_count": absent_count,
                        "average_score": average_score,
                        "average_rate": average_rate,
                        "status": (
                            "已录入"
                            if len(recorded_scores) == len(eligible)
                            else (
                                "部分录入"
                                if recorded_scores
                                else "未录入"
                            )
                        ),
                    }
                )
                items.append(item)
        class_data = dict(class_row)
        class_data["member_count"] = len(members)
        return {"class": class_data, "items": items}

    def stats(self, user: dict[str, Any], month_text: Any) -> dict[str, Any]:
        self._require_teacher(user)
        month = _month(month_text)
        with _connect(self._user_db_path(user)) as conn:
            class_rows = [
                dict(row)
                for row in conn.execute(
                    """SELECT c.id, c.name, c.grade, COALESCE(c.subject,'') subject,
                              SUM(CASE WHEN substr(l.lesson_date,1,7)=?
                                       THEN 1 ELSE 0 END) completed
                       FROM classes c
                       LEFT JOIN lessons l ON l.class_id=c.id
                         AND COALESCE(l.target_type,'班级')='班级'
                       WHERE COALESCE(c.kind,'班课')!='一对一'
                       GROUP BY c.id, c.name, c.grade, c.subject
                       ORDER BY c.name""",
                    (month,),
                ).fetchall()
            ]
            location_rows = [
                dict(row)
                for row in conn.execute(
                    """SELECT tl.id location_id, tl.name location_name,
                              COALESCE(SUM(CASE WHEN l.target_type='班级'
                                                THEN 1 ELSE 0 END),0) class_count,
                              COALESCE(SUM(CASE WHEN l.target_type='一对一'
                                                THEN 1 ELSE 0 END),0) one_count
                       FROM teaching_locations tl
                       LEFT JOIN lessons l ON l.location_id=tl.id
                         AND substr(l.lesson_date,1,7)=?
                       GROUP BY tl.id, tl.name
                       ORDER BY tl.name""",
                    (month,),
                ).fetchall()
            ]
            unassigned = conn.execute(
                """SELECT COALESCE(SUM(CASE WHEN target_type='班级' THEN 1 ELSE 0 END),0)
                          class_count,
                          COALESCE(SUM(CASE WHEN target_type='一对一' THEN 1 ELSE 0 END),0)
                          one_count
                   FROM lessons
                   WHERE location_id IS NULL AND substr(lesson_date,1,7)=?""",
                (month,),
            ).fetchone()
            if unassigned and (
                int(unassigned["class_count"] or 0)
                + int(unassigned["one_count"] or 0)
            ):
                location_rows.append(
                    {
                        "location_id": 0,
                        "location_name": "未填写地点",
                        "class_count": int(unassigned["class_count"] or 0),
                        "one_count": int(unassigned["one_count"] or 0),
                    }
                )
            settlements = {}
            if _table_exists(conn, "location_settlements"):
                for row in conn.execute(
                    """SELECT location_id, class_count, one_count, settled_at, note
                       FROM location_settlements WHERE settlement_month=?""",
                    (month,),
                ).fetchall():
                    settlements[int(row["location_id"])] = dict(row)
            for item in location_rows:
                item["total_count"] = int(item["class_count"]) + int(item["one_count"])
                settled = settlements.get(int(item["location_id"]))
                item["settled_at"] = str(settled["settled_at"] or "") if settled else ""
                item["settlement_note"] = str(settled["note"] or "") if settled else ""
                if not settled:
                    item["settlement_status"] = "未结算"
                    item["class_delta"] = 0
                    item["one_delta"] = 0
                else:
                    item["class_delta"] = int(item["class_count"]) - int(
                        settled["class_count"] or 0
                    )
                    item["one_delta"] = int(item["one_count"]) - int(
                        settled["one_count"] or 0
                    )
                    item["settlement_status"] = (
                        "已结算"
                        if item["class_delta"] == 0 and item["one_delta"] == 0
                        else "结算后有变动"
                    )
            detail_rows = [
                dict(row)
                for row in conn.execute(
                    """SELECT COALESCE(tl.name,'未填写地点') location_name,
                              CASE WHEN l.target_type='一对一'
                                   THEN '一对一' ELSE '班级课' END kind,
                              CASE WHEN l.target_type='一对一'
                                   THEN COALESCE(s.name,'（未指定学生）')
                                   ELSE COALESCE(c.name,'（未指定班级）') END target_name,
                              COALESCE(NULLIF(l.subject,''), NULLIF(s.subject,''),
                                       NULLIF(c.subject,''), '') subject,
                              COUNT(*) lessons
                       FROM lessons l
                       LEFT JOIN teaching_locations tl ON tl.id=l.location_id
                       LEFT JOIN classes c ON c.id=l.class_id
                       LEFT JOIN one_to_one_students s ON s.id=l.student_id
                       WHERE substr(l.lesson_date,1,7)=?
                       GROUP BY location_name, kind, target_name
                       ORDER BY location_name, kind, lessons DESC, target_name""",
                    (month,),
                ).fetchall()
            ]
            one_rows = self._one_to_one_rows(conn)
        class_total = sum(int(row["completed"] or 0) for row in class_rows)
        one_used = sum(float(row["used"] or 0) for row in one_rows)
        remaining = sum(float(row["remain"] or 0) for row in one_rows)
        return {
            "month": month,
            "metrics": {
                "class_completed": class_total,
                "one_used": one_used,
                "total_lessons": sum(
                    int(row["total_count"]) for row in location_rows
                ),
                "remaining_hours": remaining,
            },
            "classes": class_rows,
            "locations": location_rows,
            "location_details": detail_rows,
            "one_to_one_students": one_rows,
        }

    def settle_location(
        self,
        user: dict[str, Any],
        payload: dict[str, Any],
        *,
        undo: bool = False,
    ) -> dict[str, Any]:
        self._require_teacher(user)
        month = _month(payload.get("month"))
        location_id = _integer(payload.get("location_id"), "授课地点")
        if location_id <= 0:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "请先为课程填写授课地点",
                "invalid_location",
            )
        data = self.stats(user, month)
        row = next(
            (
                item
                for item in data["locations"]
                if int(item["location_id"]) == location_id
            ),
            None,
        )
        if row is None:
            raise APIError(
                HTTPStatus.NOT_FOUND,
                "没有找到该地点的授课记录",
                "location_stats_not_found",
            )
        with _connect(self._user_db_path(user)) as conn:
            if not _table_exists(conn, "location_settlements"):
                raise APIError(
                    HTTPStatus.CONFLICT,
                    "当前数据库缺少结算表，请先在网页端打开一次授课统计",
                    "settlements_unavailable",
                )
            if undo:
                conn.execute(
                    """DELETE FROM location_settlements
                       WHERE settlement_month=? AND location_id=?""",
                    (month, location_id),
                )
            else:
                conn.execute(
                    """INSERT INTO location_settlements(
                           settlement_month, location_id, class_count,
                           one_count, settled_at, note
                       ) VALUES(?,?,?,?,?,?)
                       ON CONFLICT(settlement_month, location_id) DO UPDATE SET
                         class_count=excluded.class_count,
                         one_count=excluded.one_count,
                         settled_at=excluded.settled_at,
                         note=excluded.note""",
                    (
                        month,
                        location_id,
                        int(row["class_count"]),
                        int(row["one_count"]),
                        datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        _clean_text(payload.get("note"), 500),
                    ),
                )
            conn.commit()
        return self.stats(user, month)

    def exams(self, user: dict[str, Any]) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            rows = self._exam_rows(conn)
            categories = [
                dict(row)
                for row in conn.execute(
                    """SELECT id, name, COALESCE(sort,0) sort
                       FROM exam_categories ORDER BY sort, id"""
                ).fetchall()
            ]
            ctx = self._eligibility_context(conn)
            for item in rows:
                item["score_count"] = int(
                    conn.execute(
                        "SELECT COUNT(*) n FROM scores WHERE exam_id=?",
                        (int(item["id"]),),
                    ).fetchone()["n"]
                )
                item["eligible_count"] = len(self._eligible_students(conn, item, ctx=ctx))
        return {"items": rows, "categories": categories}

    def _normalize_exam_payload(
        self, payload: dict[str, Any]
    ) -> dict[str, Any]:
        name = _clean_text(payload.get("name"), 160)
        if not name:
            raise APIError(HTTPStatus.BAD_REQUEST, "请填写考试名称", "missing_exam_name")
        full_score = _number(payload.get("full_score"), 100.0) or 0.0
        if full_score <= 0 or full_score > 300:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "满分应在 0 到 300 之间",
                "invalid_full_score",
            )
        class_id = payload.get("class_id")
        class_id = (
            None
            if class_id in (None, "", 0, "0")
            else _integer(class_id, "班级")
        )
        return {
            "name": name,
            "exam_date": str(_parse_date(payload.get("exam_date"))),
            "subject": _clean_text(payload.get("subject"), 80),
            "full_score": full_score,
            "class_id": class_id,
            "category": _clean_text(payload.get("category"), 80),
            "school": _clean_text(payload.get("school"), 120),
            "grade": _clean_text(payload.get("grade"), 40),
        }

    def save_exam(
        self,
        user: dict[str, Any],
        exam_id: int | None,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        values = self._normalize_exam_payload(payload)
        with _connect(self._user_db_path(user)) as conn:
            if values["class_id"] is not None and conn.execute(
                "SELECT 1 FROM classes WHERE id=?",
                (int(values["class_id"]),),
            ).fetchone() is None:
                raise APIError(HTTPStatus.BAD_REQUEST, "班级不存在", "class_not_found")
            conn.execute("BEGIN IMMEDIATE")
            try:
                if exam_id is None:
                    cur = conn.execute(
                        """INSERT INTO exams(
                               name, exam_date, subject, full_score, class_id,
                               category, school, grade
                           ) VALUES(?,?,?,?,?,?,?,?)""",
                        (
                            values["name"],
                            values["exam_date"],
                            values["subject"],
                            values["full_score"],
                            values["class_id"],
                            values["category"],
                            values["school"],
                            values["grade"],
                        ),
                    )
                    exam_id = int(cur.lastrowid)
                else:
                    if conn.execute(
                        "SELECT 1 FROM exams WHERE id=?", (int(exam_id),)
                    ).fetchone() is None:
                        raise APIError(
                            HTTPStatus.NOT_FOUND,
                            "考试不存在",
                            "exam_not_found",
                        )
                    conn.execute(
                        """UPDATE exams SET name=?, exam_date=?, subject=?,
                               full_score=?, class_id=?, category=?, school=?,
                               grade=? WHERE id=?""",
                        (
                            values["name"],
                            values["exam_date"],
                            values["subject"],
                            values["full_score"],
                            values["class_id"],
                            values["category"],
                            values["school"],
                            values["grade"],
                            int(exam_id),
                        ),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        data = self.exams(user)
        item = next(
            (row for row in data["items"] if int(row["id"]) == int(exam_id)),
            None,
        )
        return {"exam": item}

    def delete_exam(self, user: dict[str, Any], exam_id: int) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            count = int(
                conn.execute(
                    "SELECT COUNT(*) n FROM scores WHERE exam_id=?",
                    (int(exam_id),),
                ).fetchone()["n"]
            )
            if count:
                raise APIError(
                    HTTPStatus.CONFLICT,
                    f"这场考试已经有 {count} 条成绩，请先清掉成绩再删除",
                    "exam_has_scores",
                )
            cur = conn.execute("DELETE FROM exams WHERE id=?", (int(exam_id),))
            conn.commit()
        if not cur.rowcount:
            raise APIError(HTTPStatus.NOT_FOUND, "考试不存在", "exam_not_found")
        return {"deleted": True, "id": int(exam_id)}

    def save_exam_category(
        self,
        user: dict[str, Any],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        name = _clean_text(payload.get("name"), 80)
        if not name:
            raise APIError(HTTPStatus.BAD_REQUEST, "请填写分类名称", "missing_category")
        with _connect(self._user_db_path(user)) as conn:
            try:
                next_sort = int(
                    conn.execute(
                        "SELECT COALESCE(MAX(sort),0)+1 n FROM exam_categories"
                    ).fetchone()["n"]
                )
                cur = conn.execute(
                    "INSERT INTO exam_categories(name, sort) VALUES(?,?)",
                    (name, next_sort),
                )
                conn.commit()
            except sqlite3.IntegrityError as exc:
                conn.rollback()
                raise APIError(
                    HTTPStatus.CONFLICT,
                    "这个分类已经存在",
                    "category_exists",
                ) from exc
        return {"category": {"id": int(cur.lastrowid), "name": name, "sort": next_sort}}

    def delete_exam_category(
        self, user: dict[str, Any], category_id: int
    ) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            row = conn.execute(
                "SELECT name FROM exam_categories WHERE id=?", (int(category_id),)
            ).fetchone()
            if row is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "分类不存在",
                    "category_not_found",
                )
            used = int(
                conn.execute(
                    "SELECT COUNT(*) n FROM exams WHERE COALESCE(category,'')=?",
                    (str(row["name"]),),
                ).fetchone()["n"]
            )
            if used:
                raise APIError(
                    HTTPStatus.CONFLICT,
                    f"还有 {used} 场考试属于这个分类",
                    "category_in_use",
                )
            conn.execute("DELETE FROM exam_categories WHERE id=?", (int(category_id),))
            conn.commit()
        return {"deleted": True, "id": int(category_id)}

    def _exam_by_id(
        self, conn: sqlite3.Connection, exam_id: int
    ) -> dict[str, Any]:
        exam = next(
            (item for item in self._exam_rows(conn) if int(item["id"]) == int(exam_id)),
            None,
        )
        if exam is None:
            raise APIError(HTTPStatus.NOT_FOUND, "考试不存在", "exam_not_found")
        return exam

    def save_grade_batch(
        self,
        user: dict[str, Any],
        exam_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        changes = payload.get("changes")
        if not isinstance(changes, list):
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "成绩列表格式不正确",
                "invalid_changes",
            )
        saved = absent = cleared = skipped = 0
        with _connect(self._user_db_path(user)) as conn:
            exam = self._exam_by_id(conn, exam_id)
            full_score = float(exam.get("full_score") or 0)
            eligible = {
                int(item["id"]): item
                for item in self._eligible_students(conn, exam)
            }
            conn.execute("BEGIN IMMEDIATE")
            try:
                for change in changes:
                    if not isinstance(change, dict):
                        continue
                    student_id = _integer(change.get("student_id"), "学生")
                    if student_id not in eligible:
                        raise APIError(
                            HTTPStatus.FORBIDDEN,
                            "有学生不在本场考试名单中",
                            "student_not_eligible",
                        )
                    status = _clean_text(change.get("status") or "未录入", 20)
                    if status not in SCORE_STATUSES:
                        raise APIError(
                            HTTPStatus.BAD_REQUEST,
                            "成绩状态无效",
                            "invalid_score_status",
                        )
                    score = change.get("score")
                    score = None if score in (None, "") else _number(score)
                    if score is not None and (score < 0 or score > full_score):
                        raise APIError(
                            HTTPStatus.BAD_REQUEST,
                            f"成绩应在 0 到 {full_score:g} 之间",
                            "invalid_score",
                        )
                    old = conn.execute(
                        """SELECT id, score, status FROM scores
                           WHERE exam_id=? AND student_id=?""",
                        (int(exam_id), student_id),
                    ).fetchone()
                    if status == "缺考":
                        if old is None:
                            conn.execute(
                                """INSERT INTO scores(
                                       student_id, exam_id, score, status
                                   ) VALUES(?,?,NULL,'缺考')""",
                                (student_id, int(exam_id)),
                            )
                        else:
                            conn.execute(
                                """UPDATE scores SET score=NULL, status='缺考'
                                   WHERE id=?""",
                                (int(old["id"]),),
                            )
                        absent += 1
                    elif status == "已录入" or score is not None:
                        if score is None:
                            skipped += 1
                            continue
                        if old is None:
                            conn.execute(
                                """INSERT INTO scores(
                                       student_id, exam_id, score, status
                                   ) VALUES(?,?,?,'已录入')""",
                                (student_id, int(exam_id), score),
                            )
                        else:
                            conn.execute(
                                """UPDATE scores SET score=?, status='已录入'
                                   WHERE id=?""",
                                (score, int(old["id"])),
                            )
                        saved += 1
                    elif old is not None:
                        conn.execute("DELETE FROM scores WHERE id=?", (int(old["id"]),))
                        cleared += 1
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {
            "saved": saved,
            "absent": absent,
            "cleared": cleared,
            "skipped": skipped,
            "detail": self.get_grade(user, exam_id),
        }

    def save_grade_detail(
        self,
        user: dict[str, Any],
        exam_id: int,
        student_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        status = _clean_text(payload.get("status") or "已录入", 20)
        if status not in SCORE_STATUSES:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "成绩状态无效",
                "invalid_score_status",
            )
        with _connect(self._user_db_path(user)) as conn:
            exam = self._exam_by_id(conn, exam_id)
            student = self._student_row(conn, int(student_id))
            if student is None or not self._student_eligible(conn, student, exam):
                raise APIError(
                    HTTPStatus.FORBIDDEN,
                    "学生不在本场考试名单中",
                    "student_not_eligible",
                )
            full_score = float(exam.get("full_score") or 0)
            score = payload.get("score")
            score = None if score in (None, "") else _number(score)
            if score is not None and (score < 0 or score > full_score):
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    f"成绩应在 0 到 {full_score:g} 之间",
                    "invalid_score",
                )
            if status == "已录入" and score is None:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "状态为已录入时必须填写分数",
                    "missing_score",
                )
            if status == "缺考":
                score = None
            values = (
                score,
                status,
                _clean_text(payload.get("wrong_qs"), 500),
                _clean_text(payload.get("reasons"), 500),
                _clean_text(payload.get("knowledge"), 500),
                _clean_text(payload.get("note"), 5000),
            )
            old = conn.execute(
                """SELECT id FROM scores WHERE exam_id=? AND student_id=?""",
                (int(exam_id), int(student_id)),
            ).fetchone()
            if status == "未录入":
                if old is not None:
                    conn.execute("DELETE FROM scores WHERE id=?", (int(old["id"]),))
            elif old is None:
                conn.execute(
                    """INSERT INTO scores(
                           student_id, exam_id, score, status, wrong_qs,
                           reasons, knowledge, note
                       ) VALUES(?,?,?,?,?,?,?,?)""",
                    (int(student_id), int(exam_id)) + values,
                )
            else:
                conn.execute(
                    """UPDATE scores SET score=?, status=?, wrong_qs=?,
                           reasons=?, knowledge=?, note=? WHERE id=?""",
                    values + (int(old["id"]),),
                )
            conn.commit()
        return self.get_grade(user, exam_id)

    def parse_grade_text(
        self, user: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        self._require_teacher(user)
        raw = str(payload.get("text") or "")
        result: dict[str, Any] = {
            "wrong_qs": "",
            "reasons": "",
            "knowledge": "",
            "score": None,
            "note": "",
        }
        labels = {
            "wrong_qs": r"(错题题号|错题号|错题|题号|错的题)",
            "reasons": r"(错因|错误原因|失分原因|原因)",
            "knowledge": r"(涉及知识点|薄弱知识点|知识点|考点)",
            "score": r"(得分|分数|成绩)",
            "note": r"(试卷分析|整体分析|分析|点评|备注|总结|讲评)",
        }
        current = ""
        note_lines: list[str] = []
        for line in raw.splitlines():
            stripped = line.strip()
            matched = False
            for key, label_pattern in labels.items():
                match = re.match(
                    rf"^\s*{label_pattern}\s*[:：]\s*(.*)$",
                    stripped,
                )
                if not match:
                    continue
                current = key
                value = match.group(2).strip()
                if key == "note":
                    note_lines = [value] if value else []
                elif key == "score":
                    numbers = re.findall(r"\d+(?:\.\d+)?", value)
                    result["score"] = float(numbers[0]) if numbers else None
                else:
                    result[key] = value
                matched = True
                break
            if not matched and current == "note" and stripped:
                note_lines.append(stripped)
        result["note"] = "\n".join(item for item in note_lines if item).strip()
        result["wrong_qs"] = ",".join(
            re.findall(r"\d+", str(result["wrong_qs"]))
        )
        return result

    def accounts(self, user: dict[str, Any]) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            rows = [
                dict(row)
                for row in conn.execute(
                    """SELECT u.id, u.username, u.role, u.active,
                              COALESCE(u.must_change_password,0)
                                  must_change_password,
                              COALESCE(u.created_at,'') created_at,
                              COALESCE(u.last_login,'') last_login,
                              COALESCE(s.name,'') student_name,
                              u.student_id
                       FROM users u
                       LEFT JOIN students s ON s.id=u.student_id
                       ORDER BY CASE u.role WHEN 'teacher' THEN 0 ELSE 1 END,
                                u.username"""
                ).fetchall()
            ]
            students = [
                dict(row)
                for row in conn.execute(
                    """SELECT s.id, s.name, COALESCE(s.grade,'') grade
                       FROM students s
                       LEFT JOIN users u ON u.student_id=s.id
                       WHERE u.id IS NULL AND COALESCE(s.status,'在读')='在读'
                       ORDER BY s.name"""
                ).fetchall()
            ]
        for row in rows:
            row["role_label"] = "老师" if row["role"] == "teacher" else "学生"
            row["active"] = bool(row["active"])
            row["must_change_password"] = bool(row["must_change_password"])
        return {"items": rows, "available_students": students}

    def reset_student_password(
        self, user: dict[str, Any], user_id: int
    ) -> dict[str, Any]:
        self._require_teacher(user)
        password = secrets.token_urlsafe(9)
        with _connect(self._user_db_path(user)) as conn:
            row = conn.execute(
                "SELECT username, role FROM users WHERE id=?", (int(user_id),)
            ).fetchone()
            if row is None or row["role"] != "student":
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "学生账号不存在",
                    "student_account_not_found",
                )
            conn.execute(
                """UPDATE users SET password_hash=?, must_change_password=1
                   WHERE id=?""",
                (hash_password(password), int(user_id)),
            )
            conn.commit()
        return {"username": str(row["username"]), "password": password}

    def set_student_account_active(
        self,
        user: dict[str, Any],
        user_id: int,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        active = 1 if bool(payload.get("active")) else 0
        with _connect(self._user_db_path(user)) as conn:
            row = conn.execute(
                "SELECT username, role FROM users WHERE id=?", (int(user_id),)
            ).fetchone()
            if row is None or row["role"] != "student":
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "学生账号不存在",
                    "student_account_not_found",
                )
            conn.execute("UPDATE users SET active=? WHERE id=?", (active, int(user_id)))
            conn.commit()
        return {"id": int(user_id), "active": bool(active)}

    def delete_student_account(
        self, user: dict[str, Any], user_id: int
    ) -> dict[str, Any]:
        self._require_teacher(user)
        with _connect(self._user_db_path(user)) as conn:
            row = conn.execute(
                "SELECT username, role FROM users WHERE id=?", (int(user_id),)
            ).fetchone()
            if row is None or row["role"] != "student":
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "学生账号不存在",
                    "student_account_not_found",
                )
            username = str(row["username"])
            conn.execute("DELETE FROM users WHERE id=?", (int(user_id),))
            conn.execute(
                "DELETE FROM user_login_attempts WHERE username=? COLLATE NOCASE",
                (username,),
            )
            conn.commit()
        self._platform_audit(
            "delete_student_account",
            actor_user_id=int(user["id"]),
            actor_role="teacher",
            org_id=int(user["org_id"]) if user.get("org_id") is not None else None,
            target_type="account",
            target_id=username,
            detail=f"user_id={int(user_id)}",
        )
        return {
            "deleted": True,
            "id": int(user_id),
            "username": username,
            "student_data_kept": True,
        }

    def change_password(
        self, user: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        current_password = str(payload.get("current_password") or "")
        new_password = str(payload.get("new_password") or "")
        if len(new_password) < 8:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "新密码至少需要 8 位",
                "weak_password",
            )
        if current_password == new_password:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "新密码不能与当前密码相同",
                "same_password",
            )
        with _connect(self._user_db_path(user)) as conn:
            row = conn.execute(
                "SELECT password_hash FROM users WHERE id=?", (int(user["id"]),)
            ).fetchone()
            if row is None or not verify_password(
                current_password,
                str(row["password_hash"]),
            ):
                raise APIError(
                    HTTPStatus.UNAUTHORIZED,
                    "当前密码不正确",
                    "invalid_current_password",
                )
            conn.execute(
                """UPDATE users SET password_hash=?, must_change_password=0
                   WHERE id=?""",
                (hash_password(new_password), int(user["id"])),
            )
            conn.commit()
        self._platform_audit(
            "change_password",
            actor_user_id=int(user["id"]),
            actor_role=str(user["role"]),
            org_id=int(user["org_id"]) if user.get("org_id") is not None else None,
            target_type="account",
            target_id=str(user["username"]),
        )
        return {"changed": True}

    def update_display_name(
        self, user: dict[str, Any], payload: dict[str, Any]
    ) -> dict[str, Any]:
        if user.get("role") != "teacher":
            raise APIError(
                HTTPStatus.FORBIDDEN,
                "只有老师账号可以修改显示称呼",
                "teacher_required",
            )
        if user.get("demo_mode"):
            raise APIError(
                HTTPStatus.FORBIDDEN,
                "体验模式不能修改显示称呼",
                "demo_read_only",
            )
        display_name = _clean_text(payload.get("display_name"), 20)
        if not display_name:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "请填写显示姓名",
                "missing_display_name",
            )
        _, slug = self._roster_account(str(user.get("username") or ""))
        clean_slug = _normalize_slug(slug) if slug else ""
        if not clean_slug:
            raise APIError(
                HTTPStatus.NOT_FOUND,
                "找不到对应的老师账号",
                "teacher_not_found",
            )

        def _run(_admin_console: Any, teacher_registry: Any, _ps: Any) -> str:
            if teacher_registry.teacher_entry(clean_slug) is None:
                raise APIError(
                    HTTPStatus.NOT_FOUND,
                    "找不到对应的老师账号",
                    "teacher_not_found",
                )
            teacher_registry.update_teacher(
                clean_slug, display_name=display_name
            )
            return display_name

        updated = self._with_teacher_provisioning(
            _run,
            actor_role="teacher",
            actor_user_id=int(user["id"]),
            db_slug=clean_slug,
            org_id=user.get("org_id"),
        )
        self._platform_audit(
            "update_display_name",
            actor_user_id=int(user["id"]),
            actor_role=str(user["role"]),
            org_id=(
                int(user["org_id"]) if user.get("org_id") is not None else None
            ),
            target_type="teacher_account",
            target_id=clean_slug,
            detail=f"display_name={updated}",
        )
        return {"display_name": updated}

    def home(self, user: dict[str, Any]) -> dict[str, Any]:
        self._require_content_access(user)
        today = date.today()
        today_data = self.list_courses(user, "today", str(today))
        courses = today_data["courses"]
        month_start = today.replace(day=1)
        if month_start.month == 12:
            next_month = month_start.replace(year=month_start.year + 1, month=1)
        else:
            next_month = month_start.replace(month=month_start.month + 1)
        month_end = next_month - timedelta(days=1)
        with _connect(self._user_db_path(user)) as conn:
            if user["role"] == "student" and user.get("student_id"):
                counts = conn.execute(
                    """SELECT l.target_type, COUNT(*) n FROM lessons l
                       WHERE l.lesson_date BETWEEN ? AND ?
                         AND (
                           (l.target_type='班级' AND l.class_id IN
                             (SELECT class_id FROM class_members WHERE student_id=?))
                           OR
                           (l.target_type='一对一' AND l.student_id IN
                             (SELECT id FROM one_to_one_students WHERE student_id=?))
                         )
                       GROUP BY l.target_type""",
                    (
                        str(month_start),
                        str(month_end),
                        int(user["student_id"]),
                        int(user["student_id"]),
                    ),
                ).fetchall()
            else:
                counts = conn.execute(
                    """SELECT target_type, COUNT(*) n FROM lessons
                       WHERE lesson_date BETWEEN ? AND ?
                       GROUP BY target_type""",
                    (str(month_start), str(month_end)),
                ).fetchall()
            class_count = sum(
                int(row["n"]) for row in counts if row["target_type"] == TARGET_CLASS
            )
            one_count = sum(
                int(row["n"]) for row in counts if row["target_type"] == TARGET_ONE
            )
        result: dict[str, Any] = {
            "date": str(today),
            "date_label": _date_label(today),
            "courses": courses,
            "summary": {
                "today_total": len(courses),
                "today_pending": sum(1 for item in courses if item["status"] == STATUS_PENDING),
                "month_class_lessons": class_count,
                "month_one_lessons": one_count,
            },
        }
        if user["role"] == "student":
            grades = self.list_grades(user)
            result["recent_grades"] = grades["items"][:3]
            result["latest_feedback"] = self.latest_guardian_feedback(user)
        result["low_hours"] = self.dashboard(user)["low_hours"]
        return result

    def _exam_paper_expr(self, conn: sqlite3.Connection) -> str:
        return "COALESCE(e.paper,'')" if _column_exists(conn, "exams", "paper") else "''"

    def _score_status(self, row: dict[str, Any]) -> str:
        if row.get("score_id") is None:
            return "未录入"
        if str(row.get("status") or "").strip():
            return str(row["status"])
        return "已录入" if row.get("score") is not None else "未录入"

    def _exam_rows(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        paper_expr = self._exam_paper_expr(conn)
        current_year = _current_academic_year()
        rows = conn.execute(
            f"""SELECT e.id, e.name, e.exam_date, e.subject, e.full_score,
                       COALESCE(e.class_id, NULL) class_id, COALESCE(e.category,'') category,
                       COALESCE(e.school,'') school, COALESCE(e.grade,'') grade,
                       {paper_expr} paper
                FROM exams e ORDER BY e.exam_date DESC, e.id DESC"""
        ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            exam_year = _academic_year_for_date(item.get("exam_date"))
            item["academic_year"] = exam_year
            item["academic_year_label"] = _academic_year_label(exam_year)
            item["roster_frozen"] = bool(
                exam_year is not None and exam_year < current_year
            )
            items.append(item)
        return items

    def _student_row(self, conn: sqlite3.Connection, student_id: int) -> dict[str, Any] | None:
        status_expr = (
            "COALESCE(status,'在读') status"
            if _column_exists(conn, "students", "status")
            else "'在读' status"
        )
        row = conn.execute(
            f"""SELECT id, name, grade, COALESCE(school,'') school,
                       COALESCE(class_name,'') class_name,
                       {status_expr}
                FROM students WHERE id=?""",
            (int(student_id),),
        ).fetchone()
        return None if row is None else dict(row)

    def _student_class_names(self, conn: sqlite3.Connection, student_id: int) -> list[str]:
        rows = conn.execute(
            """SELECT c.name FROM classes c
               JOIN class_members cm ON cm.class_id=c.id
               WHERE cm.student_id=? ORDER BY c.name""",
            (int(student_id),),
        ).fetchall()
        return [str(row["name"]) for row in rows]

    @staticmethod
    def _subject_tokens(value: Any) -> set[str]:
        cleaned = str(value or "").strip()
        if not cleaned:
            return set()
        tokens = {cleaned}
        for part in re.split(r"[,，、/／;；\s]+", cleaned):
            part = part.strip()
            if part:
                tokens.add(part)
        return tokens

    def _eligibility_context(self, conn: sqlite3.Connection) -> dict[str, Any]:
        scored_pairs: set[tuple[int, int]] = set()
        if _table_exists(conn, "scores"):
            for row in conn.execute(
                "SELECT exam_id, student_id FROM scores"
            ).fetchall():
                if row["exam_id"] is not None and row["student_id"] is not None:
                    scored_pairs.add((int(row["exam_id"]), int(row["student_id"])))

        class_members: dict[int, set[int]] = {}
        student_subjects: dict[int, set[str]] = {}
        if _table_exists(conn, "class_members") and _table_exists(conn, "classes"):
            for row in conn.execute(
                """SELECT cm.class_id, cm.student_id, COALESCE(c.subject,'') subject
                   FROM class_members cm
                   JOIN classes c ON c.id=cm.class_id"""
            ).fetchall():
                cid = int(row["class_id"])
                sid = int(row["student_id"])
                class_members.setdefault(cid, set()).add(sid)
                tokens = self._subject_tokens(row["subject"])
                if tokens:
                    student_subjects.setdefault(sid, set()).update(tokens)

        legacy_o2o_subjects: dict[tuple[str, str], set[str]] = {}
        if _table_exists(conn, "one_to_one_students"):
            has_student_id = _column_exists(conn, "one_to_one_students", "student_id")
            has_status = _column_exists(conn, "one_to_one_students", "status")
            sid_expr = "student_id" if has_student_id else "NULL AS student_id"
            status_expr = "COALESCE(status,'在读') status" if has_status else "'在读' status"
            for row in conn.execute(
                f"""SELECT {sid_expr}, name, COALESCE(grade,'') grade,
                           COALESCE(subject,'') subject, {status_expr}
                    FROM one_to_one_students"""
            ).fetchall():
                if str(row["status"] or "在读").strip() in {"停课", "停用"}:
                    continue
                tokens = self._subject_tokens(row["subject"])
                if not tokens:
                    continue
                if row["student_id"] is not None:
                    student_subjects.setdefault(int(row["student_id"]), set()).update(
                        tokens
                    )
                else:
                    key = (
                        str(row["name"] or "").strip(),
                        str(row["grade"] or "").strip(),
                    )
                    legacy_o2o_subjects.setdefault(key, set()).update(tokens)

        return {
            "scored_pairs": scored_pairs,
            "class_members": class_members,
            "student_subjects": student_subjects,
            "legacy_o2o_subjects": legacy_o2o_subjects,
            "current_academic_year": _current_academic_year(),
        }

    def _student_eligible(
        self,
        conn: sqlite3.Connection,
        student: dict[str, Any],
        exam: dict[str, Any],
        *,
        ctx: dict[str, Any] | None = None,
    ) -> bool:
        if ctx is None:
            ctx = self._eligibility_context(conn)
        student_id = int(student["id"])
        exam_id = exam.get("id")
        if exam_id is not None and (int(exam_id), student_id) in ctx["scored_pairs"]:
            return True
        if _is_exam_archived(exam, ctx["current_academic_year"]):
            return False
        status = str(student.get("status") or "在读").strip()
        if status in {"停课", "停用"}:
            return False
        class_id = exam.get("class_id")
        if class_id not in (None, "", 0, "0"):
            return student_id in ctx["class_members"].get(int(class_id), set())
        school = str(exam.get("school") or "").strip()
        grade = str(exam.get("grade") or "").strip()
        subject = str(exam.get("subject") or "").strip()
        if school and str(student.get("school") or "").strip() != school:
            return False
        if grade and str(student.get("grade") or "").strip() != grade:
            return False
        if subject:
            enrolled = set(ctx["student_subjects"].get(student_id, set()))
            legacy_key = (
                str(student.get("name") or "").strip(),
                str(student.get("grade") or "").strip(),
            )
            enrolled.update(ctx["legacy_o2o_subjects"].get(legacy_key, set()))
            if subject not in enrolled:
                return False
        return True

    def _scores_for_student(
        self, conn: sqlite3.Connection, student_id: int
    ) -> dict[int, dict[str, Any]]:
        status_expr = "COALESCE(sc.status,'')" if _column_exists(conn, "scores", "status") else "''"
        rows = conn.execute(
            f"""SELECT sc.id score_id, sc.exam_id, sc.student_id, sc.score,
                       COALESCE(sc.wrong_qs,'') wrong_qs,
                       COALESCE(sc.reasons,'') reasons,
                       COALESCE(sc.knowledge,'') knowledge,
                       COALESCE(sc.paper,'') paper,
                       COALESCE(sc.sheet,'') sheet,
                       COALESCE(sc.note,'') note,
                       {status_expr} status
                FROM scores sc WHERE sc.student_id=?""",
            (int(student_id),),
        ).fetchall()
        return {int(row["exam_id"]): dict(row) for row in rows}

    def list_grades(self, user: dict[str, Any]) -> dict[str, Any]:
        self._require_content_access(user)
        with _connect(self._user_db_path(user)) as conn:
            exams = self._exam_rows(conn)
            ctx = self._eligibility_context(conn)
            if user["role"] == "student":
                if not user.get("student_id"):
                    raise APIError(
                        HTTPStatus.FORBIDDEN, "学生账号未绑定学生档案", "student_unbound"
                    )
                student = self._student_row(conn, int(user["student_id"]))
                if student is None:
                    raise APIError(HTTPStatus.NOT_FOUND, "学生档案不存在", "student_not_found")
                scores = self._scores_for_student(conn, int(student["id"]))
                items = []
                for exam in exams:
                    score = scores.get(int(exam["id"]))
                    if not self._student_eligible(conn, student, exam, ctx=ctx):
                        continue
                    items.append(self._grade_summary(exam, score))
                return {"items": items}
            items = []
            for exam in exams:
                students = self._eligible_students(conn, exam, ctx=ctx)
                exam_scores = conn.execute(
                    "SELECT score FROM scores WHERE exam_id=? AND score IS NOT NULL",
                    (int(exam["id"]),),
                ).fetchall()
                values = [float(row["score"]) for row in exam_scores]
                item = dict(exam)
                item.update(
                    {
                        "expected_count": len(students),
                        "recorded_count": len(values),
                        "average": round(sum(values) / len(values), 1) if values else None,
                        "full_score": _json_value(exam.get("full_score")),
                    }
                )
                items.append(item)
            return {"items": items}

    def _grade_summary(
        self, exam: dict[str, Any], score: dict[str, Any] | None
    ) -> dict[str, Any]:
        item = dict(exam)
        item.update(score or {})
        item["exam_id"] = int(exam["id"])
        item["status"] = self._score_status(item)
        item["has_score"] = item.get("score") is not None
        item["score_text"] = (
            f"{float(item['score']):g}/{float(item.get('full_score') or 0):g}"
            if item.get("score") is not None
            else item["status"]
        )
        return item

    def _eligible_students(
        self,
        conn: sqlite3.Connection,
        exam: dict[str, Any],
        *,
        ctx: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        if ctx is None:
            ctx = self._eligibility_context(conn)
        status_expr = (
            "COALESCE(status,'在读') status"
            if _column_exists(conn, "students", "status")
            else "'在读' status"
        )
        rows = conn.execute(
            f"""SELECT id, name, grade, COALESCE(school,'') school,
                       COALESCE(class_name,'') class_name,
                       {status_expr}
                FROM students ORDER BY name, id"""
        ).fetchall()
        return [
            dict(row)
            for row in rows
            if self._student_eligible(conn, dict(row), exam, ctx=ctx)
        ]

    def get_grade(
        self, user: dict[str, Any], exam_id: int
    ) -> dict[str, Any]:
        self._require_content_access(user)
        with _connect(self._user_db_path(user)) as conn:
            exam = next(
                (item for item in self._exam_rows(conn) if int(item["id"]) == int(exam_id)),
                None,
            )
            if exam is None:
                raise APIError(HTTPStatus.NOT_FOUND, "考试不存在", "exam_not_found")
            if user["role"] == "student":
                if not user.get("student_id"):
                    raise APIError(
                        HTTPStatus.FORBIDDEN, "学生账号未绑定学生档案", "student_unbound"
                    )
                student = self._student_row(conn, int(user["student_id"]))
                if student is None or not self._student_eligible(conn, student, exam):
                    raise APIError(HTTPStatus.FORBIDDEN, "无权查看这场考试", "grade_forbidden")
                scores = self._scores_for_student(conn, int(student["id"]))
                detail = self._grade_summary(exam, scores.get(int(exam_id)))
                detail["student"] = student
                detail["classes"] = self._student_class_names(conn, int(student["id"]))
                detail["media"] = self._media_entries(
                    exam,
                    scores.get(int(exam_id)),
                    student_id=int(student["id"]),
                )
                return {"exam": detail}
            students = self._eligible_students(conn, exam)
            status_expr = (
                "COALESCE(sc.status,'')"
                if _column_exists(conn, "scores", "status")
                else "''"
            )
            score_rows = conn.execute(
                f"""SELECT sc.id score_id, sc.student_id, sc.score,
                           COALESCE(sc.wrong_qs,'') wrong_qs,
                           COALESCE(sc.reasons,'') reasons,
                           COALESCE(sc.knowledge,'') knowledge,
                           COALESCE(sc.paper,'') paper,
                           COALESCE(sc.sheet,'') sheet,
                           COALESCE(sc.note,'') note,
                           {status_expr} status
                    FROM scores sc WHERE sc.exam_id=?""",
                (int(exam_id),),
            ).fetchall()
            by_student = {int(row["student_id"]): dict(row) for row in score_rows}
            rows = []
            for student in students:
                score = by_student.get(int(student["id"]))
                row = dict(student)
                row["classes"] = self._student_class_names(conn, int(student["id"]))
                row["score"] = score.get("score") if score else None
                row["status"] = self._score_status(score or {})
                row["score_text"] = (
                    f"{float(row['score']):g}" if row["score"] is not None else row["status"]
                )
                row["has_sheet"] = bool(score and str(score.get("sheet") or "").strip())
                row["media"] = self._media_entries(
                    exam,
                    score,
                    student_id=int(student["id"]),
                )
                rows.append(row)
            return {
                "exam": exam,
                "students": rows,
                "summary": {
                    "expected_count": len(rows),
                    "recorded_count": sum(1 for row in rows if row["score"] is not None),
                    "absent_count": sum(1 for row in rows if row["status"] == "缺考"),
                },
                "media": self._media_entries(exam, None, student_id=None),
            }

    def _split_media(self, value: Any) -> list[str]:
        return [item.strip() for item in str(value or "").split("|") if item.strip()]

    def _media_entries(
        self,
        exam: dict[str, Any],
        score: dict[str, Any] | None,
        *,
        student_id: int | None,
    ) -> list[dict[str, Any]]:
        result = []
        shared_paper = self._split_media(exam.get("paper"))
        personal_paper = self._split_media(score.get("paper") if score else "")
        sheet = self._split_media(score.get("sheet") if score else "")
        paper_names = shared_paper or personal_paper
        for name in paper_names:
            result.append(
                {
                    "name": name,
                    "kind": "paper",
                    "label": "考试试卷",
                    "exam_id": int(exam["id"]),
                    "student_id": student_id,
                    "shared": bool(shared_paper),
                }
            )
        for name in sheet:
            result.append(
                {
                    "name": name,
                    "kind": "sheet",
                    "label": "答题卡",
                    "exam_id": int(exam["id"]),
                    "student_id": student_id,
                    "shared": False,
                }
            )
        return result

    def media_path(
        self,
        user: dict[str, Any],
        exam_id: int,
        student_id: int | None,
        kind: str,
        filename: str,
    ) -> tuple[Path, str]:
        self._require_content_access(user)
        name = _safe_media_name(filename)
        if kind not in {"paper", "sheet"}:
            raise APIError(HTTPStatus.BAD_REQUEST, "文件类型无效", "invalid_media_kind")
        db_path = self._user_db_path(user)
        with _connect(db_path) as conn:
            paper_expr = self._exam_paper_expr(conn)
            exam_row = conn.execute(
                f"""SELECT e.id, {paper_expr} paper,
                           COALESCE(e.class_id, NULL) class_id,
                           COALESCE(e.school,'') school,
                           COALESCE(e.grade,'') grade
                    FROM exams e WHERE e.id=?""",
                (int(exam_id),),
            ).fetchone()
            if exam_row is None:
                raise APIError(HTTPStatus.NOT_FOUND, "考试不存在", "exam_not_found")
            exam = dict(exam_row)
            if user["role"] == "student":
                own_id = int(user.get("student_id") or 0)
                if not own_id or student_id is None or int(student_id) != own_id:
                    raise APIError(HTTPStatus.FORBIDDEN, "无权查看这个文件", "media_forbidden")
                student = self._student_row(conn, own_id)
                if student is None or not self._student_eligible(conn, student, exam):
                    raise APIError(HTTPStatus.FORBIDDEN, "无权查看这个文件", "media_forbidden")
                if kind == "paper":
                    allowed = name in self._split_media(exam.get("paper"))
                    if not allowed:
                        allowed = conn.execute(
                            """SELECT 1 FROM scores
                               WHERE student_id=? AND exam_id=?
                                 AND instr('|'||COALESCE(paper,'')||'|','|'||?||'|')>0""",
                            (own_id, int(exam_id), name),
                        ).fetchone() is not None
                else:
                    allowed = conn.execute(
                        """SELECT 1 FROM scores
                           WHERE student_id=? AND exam_id=?
                             AND instr('|'||COALESCE(sheet,'')||'|','|'||?||'|')>0""",
                        (own_id, int(exam_id), name),
                    ).fetchone() is not None
                if not allowed:
                    raise APIError(HTTPStatus.FORBIDDEN, "无权查看这个文件", "media_forbidden")
            else:
                if kind == "paper":
                    allowed = name in self._split_media(exam.get("paper"))
                    if not allowed:
                        allowed = conn.execute(
                            """SELECT 1 FROM scores
                               WHERE exam_id=?
                                 AND instr('|'||COALESCE(paper,'')||'|','|'||?||'|')>0""",
                            (int(exam_id), name),
                        ).fetchone() is not None
                else:
                    allowed = conn.execute(
                        """SELECT 1 FROM scores
                           WHERE exam_id=? AND (? IS NULL OR student_id=?)
                             AND instr('|'||COALESCE(sheet,'')||'|','|'||?||'|')>0""",
                        (int(exam_id), student_id, student_id, name),
                    ).fetchone() is not None
                if not allowed:
                    raise APIError(HTTPStatus.FORBIDDEN, "无权查看这个文件", "media_forbidden")
        photos_dir = db_path.parent / "photos"
        path = (photos_dir / name).resolve()
        if path.parent != photos_dir.resolve() or not path.is_file():
            raise APIError(HTTPStatus.NOT_FOUND, "文件暂时找不到", "media_not_found")
        content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
        return path, content_type

    def save_upload(
        self,
        user: dict[str, Any],
        *,
        kind: str,
        exam_id: int,
        student_id: int | None,
        filename: str,
        content: bytes,
    ) -> dict[str, Any]:
        with UPLOAD_QUOTA_LOCK:
            return self._save_upload_locked(
                user,
                kind=kind,
                exam_id=exam_id,
                student_id=student_id,
                filename=filename,
                content=content,
            )

    def _save_upload_locked(
        self,
        user: dict[str, Any],
        *,
        kind: str,
        exam_id: int,
        student_id: int | None,
        filename: str,
        content: bytes,
    ) -> dict[str, Any]:
        self._require_teacher(user)
        if kind not in {"paper", "sheet"}:
            raise APIError(HTTPStatus.BAD_REQUEST, "文件类型无效", "invalid_media_kind")
        suffix = Path(str(filename or "")).suffix.lower()
        if suffix not in UPLOAD_SUFFIXES:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "只支持 JPG、PNG 或 PDF 文件",
                "invalid_file_type",
            )
        if not content:
            raise APIError(HTTPStatus.BAD_REQUEST, "文件内容为空", "empty_file")
        if len(content) > MAX_UPLOAD_BYTES:
            raise APIError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "单个文件不能超过 20MB",
                "file_too_large",
            )
        db_path = self._user_db_path(user)
        photos_dir = db_path.parent / "photos"
        photos_dir.mkdir(parents=True, exist_ok=True)
        used_bytes = sum(
            item.stat().st_size
            for item in photos_dir.rglob("*")
            if item.is_file() and not item.is_symlink()
        )
        if used_bytes + len(content) > MAX_TEACHER_STORAGE_BYTES:
            raise APIError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                "存储空间已满，请先删除不再需要的试卷或答题卡文件",
                "storage_quota_exceeded",
            )
        saved_name = (
            f"e{int(exam_id)}_{kind}_"
            f"{datetime.now().strftime('%Y%m%d%H%M%S')}_"
            f"{secrets.token_hex(4)}{suffix}"
        )
        target = photos_dir / saved_name
        with _connect(db_path) as conn:
            exam = self._exam_by_id(conn, int(exam_id))
            if kind == "paper" and not _column_exists(conn, "exams", "paper"):
                raise APIError(
                    HTTPStatus.CONFLICT,
                    "当前数据库还不支持共用试卷，请先在网页端打开一次考试成绩",
                    "exam_paper_unavailable",
                )
            if kind == "sheet":
                if student_id is None:
                    raise APIError(
                        HTTPStatus.BAD_REQUEST,
                        "请选择学生",
                        "missing_student",
                    )
                student = self._student_row(conn, int(student_id))
                if student is None or not self._student_eligible(
                    conn, student, exam
                ):
                    raise APIError(
                        HTTPStatus.FORBIDDEN,
                        "学生不在本场考试名单中",
                        "student_not_eligible",
                    )
            conn.execute("BEGIN IMMEDIATE")
            try:
                target.write_bytes(content)
                if kind == "paper":
                    current = str(exam.get("paper") or "").strip()
                    updated = "|".join(
                        item for item in (current, saved_name) if item
                    )
                    conn.execute(
                        "UPDATE exams SET paper=? WHERE id=?",
                        (updated, int(exam_id)),
                    )
                else:
                    row = conn.execute(
                        """SELECT id, COALESCE(sheet,'') sheet
                           FROM scores WHERE exam_id=? AND student_id=?""",
                        (int(exam_id), int(student_id)),
                    ).fetchone()
                    if row is None:
                        conn.execute(
                            """INSERT INTO scores(
                                   student_id, exam_id, score, status, sheet
                               ) VALUES(?,?,NULL,'未录入',?)""",
                            (int(student_id), int(exam_id), saved_name),
                        )
                    else:
                        updated = "|".join(
                            item
                            for item in (
                                str(row["sheet"] or "").strip(),
                                saved_name,
                            )
                            if item
                        )
                        conn.execute(
                            "UPDATE scores SET sheet=? WHERE id=?",
                            (updated, int(row["id"])),
                        )
                conn.commit()
            except Exception:
                conn.rollback()
                target.unlink(missing_ok=True)
                raise
        return {
            "name": saved_name,
            "kind": kind,
            "exam_id": int(exam_id),
            "student_id": student_id,
            "storage": {
                "used_bytes": used_bytes + len(content),
                "limit_bytes": MAX_TEACHER_STORAGE_BYTES,
                "remaining_bytes": max(
                    0,
                    MAX_TEACHER_STORAGE_BYTES - used_bytes - len(content),
                ),
            },
            "url": (
                f"/api/media?exam_id={int(exam_id)}&kind={kind}"
                f"&name={saved_name}"
                + (
                    f"&student_id={int(student_id)}"
                    if student_id is not None
                    else ""
                )
            ),
        }

    def delete_upload(
        self,
        user: dict[str, Any],
        *,
        kind: str,
        exam_id: int,
        student_id: int | None,
        filename: str,
    ) -> dict[str, Any]:
        self._require_teacher(user)
        name = _safe_media_name(filename)
        if kind not in {"paper", "sheet"}:
            raise APIError(HTTPStatus.BAD_REQUEST, "文件类型无效", "invalid_media_kind")
        db_path = self._user_db_path(user)
        with _connect(db_path) as conn:
            exam = self._exam_by_id(conn, int(exam_id))
            if kind == "paper":
                current = self._split_media(exam.get("paper"))
                if name not in current:
                    raise APIError(
                        HTTPStatus.NOT_FOUND,
                        "文件不存在",
                        "media_not_found",
                    )
                updated = "|".join(item for item in current if item != name)
                conn.execute(
                    "UPDATE exams SET paper=? WHERE id=?",
                    (updated, int(exam_id)),
                )
            else:
                if student_id is None:
                    raise APIError(
                        HTTPStatus.BAD_REQUEST,
                        "请选择学生",
                        "missing_student",
                    )
                row = conn.execute(
                    """SELECT id, COALESCE(sheet,'') sheet FROM scores
                       WHERE exam_id=? AND student_id=?""",
                    (int(exam_id), int(student_id)),
                ).fetchone()
                current = self._split_media(row["sheet"] if row else "")
                if row is None or name not in current:
                    raise APIError(
                        HTTPStatus.NOT_FOUND,
                        "文件不存在",
                        "media_not_found",
                    )
                updated = "|".join(item for item in current if item != name)
                conn.execute(
                    "UPDATE scores SET sheet=? WHERE id=?",
                    (updated, int(row["id"])),
                )
            conn.commit()
        path = db_path.parent / "photos" / name
        path.unlink(missing_ok=True)
        return {"deleted": True, "name": name}

    def create_student_account(
        self,
        user: dict[str, Any],
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        self._require_teacher(user)
        roster = self._load_roster()
        if roster:
            settings = roster.get("settings", {})
            if not isinstance(settings, dict) or not bool(
                settings.get("teachers_can_create_students", True)
            ):
                raise APIError(
                    HTTPStatus.FORBIDDEN,
                    "老师创建学生账号的权限尚未开启",
                    "student_account_creation_disabled",
                )
        try:
            student_id = int(payload.get("student_id"))
        except Exception as exc:
            raise APIError(HTTPStatus.BAD_REQUEST, "请选择学生", "invalid_student") from exc
        username = _clean_text(payload.get("username"), 80)
        password = str(payload.get("password") or "")
        if (
            len(username) < 3
            or not username.isascii()
            or any(ch.isspace() for ch in username)
        ):
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "账号至少 3 位，请使用英文字母或数字且不要有空格",
                "invalid_username",
            )
        if username.lower() in RESERVED_USERNAMES:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "这个账号是系统保留名称",
                "reserved_username",
            )
        if len(password) < 8:
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "初始密码至少需要 8 位",
                "weak_password",
            )
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with _connect(self._user_db_path(user)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                student_row = conn.execute(
                    "SELECT status FROM students WHERE id=? LIMIT 1",
                    (student_id,),
                ).fetchone()
                if student_row is None:
                    raise APIError(HTTPStatus.NOT_FOUND, "学生不存在", "student_not_found")
                if str(student_row["status"] or "在读") != "在读":
                    raise APIError(
                        HTTPStatus.CONFLICT,
                        "只有在读学生可以创建账号",
                        "student_not_active",
                    )
                if conn.execute(
                    "SELECT 1 FROM users WHERE student_id=? LIMIT 1",
                    (student_id,),
                ).fetchone() is not None:
                    raise APIError(
                        HTTPStatus.CONFLICT,
                        "这位学生已经有账号",
                        "student_account_exists",
                    )
                if conn.execute(
                    "SELECT 1 FROM users WHERE username=? COLLATE NOCASE LIMIT 1",
                    (username,),
                ).fetchone() is not None:
                    raise APIError(
                        HTTPStatus.CONFLICT,
                        "这个账号已经存在",
                        "username_exists",
                    )
                insert_columns = [
                    "username",
                    "password_hash",
                    "role",
                    "student_id",
                    "active",
                    "must_change_password",
                    "created_at",
                    "note",
                ]
                insert_values: list[Any] = [
                    username,
                    hash_password(password),
                    "student",
                    student_id,
                    1,
                    1,
                    now,
                    "小程序老师创建",
                ]
                if _column_exists(conn, "users", "org_id"):
                    insert_columns.insert(3, "org_id")
                    insert_values.insert(
                        3,
                        int(user["org_id"]) if user.get("org_id") is not None else None,
                    )
                placeholders = ", ".join("?" for _ in insert_columns)
                cur = conn.execute(
                    f"""INSERT INTO users({", ".join(insert_columns)})
                        VALUES({placeholders})""",
                    insert_values,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        self._platform_audit(
            "create_student_account",
            actor_user_id=int(user["id"]),
            actor_role="teacher",
            org_id=int(user["org_id"]) if user.get("org_id") is not None else None,
            target_type="account",
            target_id=username,
            detail=f"student_id={student_id}",
        )
        return {
            "account": {
                "username": username,
                "student_id": student_id,
                "must_change_password": True,
            }
        }


def make_handler(context: APIContext):
    service = AppService(context)

    class Handler(BaseHTTPRequestHandler):
        server_version = "JiaowuMiniApp/1.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(
                "%s - - [%s] %s\n"
                % (self.client_address[0], self.log_date_time_string(), fmt % args)
            )

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            )
            self.send_response(int(status))
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.end_headers()
            self.wfile.write(body)

        def _send_error_json(self, exc: APIError) -> None:
            self._send_json(
                exc.status,
                {"ok": False, "error": {"code": exc.code, "message": exc.message}},
            )

        def _read_json(self) -> dict[str, Any]:
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except Exception as exc:
                raise APIError(HTTPStatus.BAD_REQUEST, "请求长度无效", "invalid_body") from exc
            if length <= 0 or length > MAX_BODY_BYTES:
                raise APIError(HTTPStatus.BAD_REQUEST, "请求内容为空或过大", "invalid_body")
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except Exception as exc:
                raise APIError(HTTPStatus.BAD_REQUEST, "请求内容不是有效 JSON", "invalid_json") from exc
            if not isinstance(payload, dict):
                raise APIError(HTTPStatus.BAD_REQUEST, "请求内容格式错误", "invalid_json")
            return payload

        def _read_multipart_file(self) -> tuple[str, bytes]:
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except Exception as exc:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "上传内容长度无效",
                    "invalid_upload",
                ) from exc
            if length <= 0 or length > MAX_UPLOAD_BYTES + 1024 * 1024:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "上传内容为空或过大",
                    "invalid_upload",
                )
            content_type = str(self.headers.get("Content-Type", "") or "")
            match = re.search(r"boundary=([^;]+)", content_type, flags=re.I)
            if not match:
                raise APIError(
                    HTTPStatus.BAD_REQUEST,
                    "上传格式不正确",
                    "invalid_upload",
                )
            boundary = match.group(1).strip().strip('"').encode("ascii", "ignore")
            body = self.rfile.read(length)
            for part in body.split(b"--" + boundary):
                if b'name="file"' not in part or b"\r\n\r\n" not in part:
                    continue
                headers, content = part.split(b"\r\n\r\n", 1)
                filename_match = re.search(
                    rb'filename="([^"]*)"',
                    headers,
                    flags=re.I,
                )
                if not filename_match:
                    continue
                filename = filename_match.group(1).decode("utf-8", "replace")
                content = content.rstrip(b"\r\n-")
                return filename, content
            raise APIError(
                HTTPStatus.BAD_REQUEST,
                "上传内容中缺少文件",
                "invalid_upload",
            )

        def _auth_user(self) -> dict[str, Any]:
            header = str(self.headers.get("Authorization", "") or "")
            if not header.lower().startswith("bearer "):
                raise APIError(HTTPStatus.UNAUTHORIZED, "请先登录", "missing_token")
            payload = read_token(header[7:].strip(), context.token_secret)
            return service.authenticate(payload)

        def _client_ip(self) -> str:
            # The API must listen on localhost behind Nginx. Nginx overwrites
            # X-Real-IP, so a client cannot change the rate-limit bucket.
            real_ip = str(self.headers.get("X-Real-IP", "") or "").strip()
            if real_ip:
                return real_ip[:80]
            return str(self.client_address[0] or "unknown")[:80]

        def do_OPTIONS(self) -> None:
            self.send_response(HTTPStatus.NO_CONTENT)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.end_headers()

        def do_GET(self) -> None:
            self._dispatch("GET")

        def do_POST(self) -> None:
            self._dispatch("POST")

        def do_PUT(self) -> None:
            self._dispatch("PUT")

        def do_DELETE(self) -> None:
            self._dispatch("DELETE")

        def _dispatch(self, method: str) -> None:
            try:
                parsed = urlsplit(self.path)
                path = parsed.path.rstrip("/") or "/"
                query = parse_qs(parsed.query)
                if method == "GET" and path == "/api/health":
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "data": {
                                "status": "ok",
                                "service": "jiaowu-miniapp-api",
                                "date": str(date.today()),
                            },
                        },
                    )
                    return
                if method == "POST" and path == "/api/auth/login":
                    payload = self._read_json()
                    data = service.login(
                        str(payload.get("username") or ""),
                        str(payload.get("password") or ""),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": data})
                    return
                if method == "POST" and path == "/api/auth/demo":
                    payload = self._read_json()
                    data = service.demo_login(
                        str(payload.get("role") or ""),
                        self._client_ip(),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": data})
                    return
                if method == "POST" and path == "/api/auth/wechat":
                    payload = self._read_json()
                    data = service.wechat_login(str(payload.get("code") or ""))
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": data})
                    return
                if method == "POST" and path == "/api/auth/wechat/bind":
                    payload = self._read_json()
                    data = service.bind_wechat(
                        str(payload.get("bind_ticket") or ""),
                        str(payload.get("username") or ""),
                        str(payload.get("password") or ""),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": data})
                    return
                if method == "POST" and path == "/api/auth/wechat/register-teacher":
                    payload = self._read_json()
                    data = service.register_wechat_teacher(
                        str(payload.get("bind_ticket") or ""),
                        str(payload.get("display_name") or ""),
                        self._client_ip(),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": data})
                    return
                if method == "POST" and path == "/api/auth/wechat/select":
                    payload = self._read_json()
                    data = service.select_wechat_account(
                        str(payload.get("select_ticket") or ""),
                        str(payload.get("choice_id") or ""),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": data})
                    return
                if method == "POST" and path == "/api/auth/wechat/invite/preview":
                    payload = self._read_json()
                    data = service.preview_guardian_invite(
                        str(payload.get("bind_ticket") or ""),
                        str(payload.get("code") or ""),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": data})
                    return
                if method == "POST" and path == "/api/auth/wechat/invite/accept":
                    payload = self._read_json()
                    raw_profile_id = payload.get("profile_id")
                    try:
                        profile_id = (
                            int(raw_profile_id)
                            if raw_profile_id not in (None, "")
                            else None
                        )
                    except Exception as exc:
                        raise APIError(
                            HTTPStatus.BAD_REQUEST,
                            "请选择要绑定的孩子",
                            "invalid_profile_choice",
                        ) from exc
                    data = service.accept_guardian_invite(
                        str(payload.get("bind_ticket") or ""),
                        str(payload.get("code") or ""),
                        profile_id,
                        bool(payload.get("create_new")),
                    )
                    self._send_json(HTTPStatus.OK, {"ok": True, "data": data})
                    return
                user = self._auth_user()
                if user.get("demo_mode") and method != "GET":
                    raise APIError(
                        HTTPStatus.FORBIDDEN,
                        "体验模式只能查看，不能修改数据",
                        "demo_read_only",
                    )
                if method == "GET" and path == "/api/me":
                    data = service.public_user(user)
                elif method == "GET" and path == "/api/admin/teachers":
                    data = service.admin_teachers(user)
                elif method == "POST" and path == "/api/admin/teachers":
                    data = service.admin_create_teacher(user, self._read_json())
                elif method == "POST" and re.fullmatch(
                    r"/api/admin/teachers/[a-zA-Z0-9_-]+/toggle", path
                ):
                    slug = path.split("/")[-2]
                    data = service.admin_toggle_teacher(
                        user, slug, self._read_json()
                    )
                elif method == "GET" and path == "/api/home":
                    data = service.home(user)
                elif method == "GET" and path == "/api/options":
                    data = service.options(user)
                elif method == "GET" and path == "/api/courses":
                    scope = str((query.get("scope") or ["today"])[0])
                    anchor = (query.get("date") or [None])[0]
                    data = service.list_courses(user, scope, anchor)
                elif method == "GET" and re.fullmatch(r"/api/courses/\d+", path):
                    course_id = int(path.rsplit("/", 1)[1])
                    data = service.get_course(user, course_id)
                elif method == "GET" and re.fullmatch(
                    r"/api/courses/\d+/feedback", path
                ):
                    course_id = int(path.split("/")[-2])
                    data = service.get_course_feedback(user, course_id)
                elif method == "PUT" and re.fullmatch(
                    r"/api/courses/\d+/feedback", path
                ):
                    course_id = int(path.split("/")[-2])
                    data = service.save_course_feedback(
                        user, course_id, self._read_json()
                    )
                elif method == "PUT" and re.fullmatch(
                    r"/api/courses/\d+/attendance", path
                ):
                    course_id = int(path.split("/")[-2])
                    data = service.update_course_attendance(
                        user, course_id, self._read_json()
                    )
                elif method == "POST" and path == "/api/courses":
                    data = service.save_course(user, None, self._read_json())
                elif method == "PUT" and re.fullmatch(r"/api/courses/\d+", path):
                    course_id = int(path.rsplit("/", 1)[1])
                    data = service.save_course(user, course_id, self._read_json())
                elif method == "DELETE" and re.fullmatch(r"/api/courses/\d+", path):
                    course_id = int(path.rsplit("/", 1)[1])
                    data = service.delete_course(user, course_id)
                elif method == "POST" and re.fullmatch(
                    r"/api/courses/\d+/complete", path
                ):
                    course_id = int(path.split("/")[-2])
                    data = service.complete_course(user, course_id)
                elif method == "POST" and path == "/api/students/account":
                    data = service.create_student_account(user, self._read_json())
                elif method == "POST" and re.fullmatch(
                    r"/api/students/\d+/guardian-invite", path
                ):
                    student_id = int(path.split("/")[-2])
                    content_len = int(
                        self.headers.get("Content-Length", "0") or 0
                    )
                    payload = self._read_json() if content_len > 0 else {}
                    data = service.create_guardian_invite(
                        user,
                        student_id,
                        auto_create_account=bool(
                            isinstance(payload, dict)
                            and payload.get("auto_create_account")
                        ),
                    )
                elif method == "GET" and path == "/api/dashboard":
                    data = service.dashboard(user)
                elif method == "GET" and path == "/api/targets":
                    data = service.targets(user)
                elif method == "POST" and path == "/api/classes":
                    data = service.save_class(user, None, self._read_json())
                elif method == "PUT" and re.fullmatch(r"/api/classes/\d+", path):
                    class_id = int(path.rsplit("/", 1)[1])
                    data = service.save_class(user, class_id, self._read_json())
                elif method == "DELETE" and re.fullmatch(r"/api/classes/\d+", path):
                    class_id = int(path.rsplit("/", 1)[1])
                    data = service.delete_class(user, class_id)
                elif method == "PUT" and re.fullmatch(
                    r"/api/classes/\d+/members", path
                ):
                    class_id = int(path.split("/")[-2])
                    data = service.set_class_members(
                        user, class_id, self._read_json()
                    )
                elif method == "POST" and path == "/api/one-to-one":
                    data = service.save_one_to_one(user, None, self._read_json())
                elif method == "PUT" and re.fullmatch(r"/api/one-to-one/\d+", path):
                    one_id = int(path.rsplit("/", 1)[1])
                    data = service.save_one_to_one(
                        user, one_id, self._read_json()
                    )
                elif method == "DELETE" and re.fullmatch(
                    r"/api/one-to-one/\d+", path
                ):
                    one_id = int(path.rsplit("/", 1)[1])
                    data = service.delete_one_to_one(user, one_id)
                elif method == "POST" and re.fullmatch(
                    r"/api/one-to-one/\d+/hours", path
                ):
                    one_id = int(path.split("/")[-2])
                    data = service.change_hours(user, one_id, self._read_json())
                elif method == "PUT" and re.fullmatch(
                    r"/api/one-to-one/\d+/lesson-fee", path
                ):
                    one_id = int(path.split("/")[-2])
                    data = service.set_default_lesson_fee(
                        user, one_id, self._read_json()
                    )
                elif method == "GET" and re.fullmatch(
                    r"/api/one-to-one/\d+/hours", path
                ):
                    one_id = int(path.split("/")[-2])
                    data = service.hour_ledger(user, one_id)
                elif method == "PUT" and re.fullmatch(
                    r"/api/lesson-charges/\d+", path
                ):
                    charge_id = int(path.rsplit("/", 1)[1])
                    data = service.update_lesson_charge(
                        user, charge_id, self._read_json()
                    )
                elif method == "POST" and path == "/api/locations":
                    data = service.save_location(user, None, self._read_json())
                elif method == "PUT" and re.fullmatch(r"/api/locations/\d+", path):
                    location_id = int(path.rsplit("/", 1)[1])
                    data = service.save_location(
                        user, location_id, self._read_json()
                    )
                elif method == "DELETE" and re.fullmatch(
                    r"/api/locations/\d+", path
                ):
                    location_id = int(path.rsplit("/", 1)[1])
                    data = service.delete_location(user, location_id)
                elif method == "GET" and path == "/api/students":
                    status = str((query.get("status") or ["全部"])[0])
                    data = service.students(user, status)
                elif method == "POST" and path == "/api/students":
                    data = service.save_students(user, self._read_json())
                elif method == "GET" and re.fullmatch(
                    r"/api/students/\d+/semester-report", path
                ):
                    student_id = int(path.split("/")[-2])
                    data = service.semester_report(
                        user,
                        student_id,
                        (query.get("start") or [None])[0],
                        (query.get("end") or [None])[0],
                    )
                elif method == "GET" and re.fullmatch(
                    r"/api/students/\d+/lesson-charges", path
                ):
                    student_id = int(path.split("/")[-2])
                    data = service.lesson_charges(user, student_id)
                elif method == "GET" and re.fullmatch(r"/api/students/\d+", path):
                    student_id = int(path.rsplit("/", 1)[1])
                    data = service.student_detail(user, student_id)
                elif method == "PUT" and re.fullmatch(r"/api/students/\d+", path):
                    student_id = int(path.rsplit("/", 1)[1])
                    data = service.update_student(
                        user, student_id, self._read_json()
                    )
                elif method == "GET" and path == "/api/stats":
                    data = service.stats(user, (query.get("month") or [None])[0])
                elif method == "POST" and path == "/api/stats/settle":
                    data = service.settle_location(user, self._read_json())
                elif method == "DELETE" and path == "/api/stats/settle":
                    payload = {
                        "month": (query.get("month") or [""])[0],
                        "location_id": (query.get("location_id") or [""])[0],
                    }
                    data = service.settle_location(user, payload, undo=True)
                elif method == "GET" and path == "/api/exams":
                    data = service.exams(user)
                elif method == "POST" and path == "/api/exams":
                    data = service.save_exam(user, None, self._read_json())
                elif method == "PUT" and re.fullmatch(r"/api/exams/\d+", path):
                    exam_id = int(path.rsplit("/", 1)[1])
                    data = service.save_exam(user, exam_id, self._read_json())
                elif method == "DELETE" and re.fullmatch(r"/api/exams/\d+", path):
                    exam_id = int(path.rsplit("/", 1)[1])
                    data = service.delete_exam(user, exam_id)
                elif method == "POST" and path == "/api/exam-categories":
                    data = service.save_exam_category(user, self._read_json())
                elif method == "DELETE" and re.fullmatch(
                    r"/api/exam-categories/\d+", path
                ):
                    category_id = int(path.rsplit("/", 1)[1])
                    data = service.delete_exam_category(user, category_id)
                elif method == "POST" and path == "/api/parse-grade-text":
                    data = service.parse_grade_text(user, self._read_json())
                elif method == "POST" and re.fullmatch(
                    r"/api/grades/\d+/batch", path
                ):
                    exam_id = int(path.split("/")[-2])
                    data = service.save_grade_batch(
                        user, exam_id, self._read_json()
                    )
                elif method == "PUT" and re.fullmatch(
                    r"/api/grades/\d+/students/\d+", path
                ):
                    parts = path.split("/")
                    exam_id, student_id = int(parts[3]), int(parts[5])
                    data = service.save_grade_detail(
                        user, exam_id, student_id, self._read_json()
                    )
                elif method == "GET" and re.fullmatch(
                    r"/api/student-report/\d+", path
                ):
                    student_id = int(path.rsplit("/", 1)[1])
                    data = service.student_report(user, student_id)
                elif method == "GET" and re.fullmatch(
                    r"/api/class-report/\d+", path
                ):
                    class_id = int(path.rsplit("/", 1)[1])
                    data = service.class_report(user, class_id)
                elif method == "GET" and path == "/api/accounts":
                    data = service.accounts(user)
                elif method == "POST" and re.fullmatch(
                    r"/api/accounts/\d+/reset", path
                ):
                    user_id = int(path.split("/")[-2])
                    data = service.reset_student_password(user, user_id)
                elif method == "PUT" and re.fullmatch(
                    r"/api/accounts/\d+/active", path
                ):
                    user_id = int(path.split("/")[-2])
                    data = service.set_student_account_active(
                        user, user_id, self._read_json()
                    )
                elif method == "DELETE" and re.fullmatch(
                    r"/api/accounts/\d+", path
                ):
                    user_id = int(path.rsplit("/", 1)[1])
                    data = service.delete_student_account(user, user_id)
                elif method == "POST" and path == "/api/account/password":
                    data = service.change_password(user, self._read_json())
                elif method == "PUT" and path == "/api/account/display-name":
                    data = service.update_display_name(user, self._read_json())
                elif method == "GET" and path == "/api/teacher/writer-settings":
                    data = service.get_writer_settings(user)
                elif method == "PUT" and path == "/api/teacher/writer-settings":
                    data = service.save_writer_settings(user, self._read_json())
                elif method == "POST" and path == "/api/teacher/writer-settings/test":
                    data = service.test_writer_settings(user, self._read_json())
                elif method == "GET" and path == "/api/feedback/templates":
                    data = service.list_feedback_templates(user)
                elif method == "POST" and path == "/api/feedback/templates":
                    data = service.save_feedback_template(user, None, self._read_json())
                elif method == "PUT" and re.fullmatch(
                    r"/api/feedback/templates/\d+", path
                ):
                    template_id = int(path.rsplit("/", 1)[1])
                    data = service.save_feedback_template(
                        user, template_id, self._read_json()
                    )
                elif method == "DELETE" and re.fullmatch(
                    r"/api/feedback/templates/\d+", path
                ):
                    template_id = int(path.rsplit("/", 1)[1])
                    data = service.delete_feedback_template(user, template_id)
                elif method == "POST" and re.fullmatch(
                    r"/api/courses/\d+/feedback/generate", path
                ):
                    course_id = int(path.split("/")[3])
                    data = service.generate_course_feedback(
                        user, course_id, self._read_json()
                    )
                elif method == "POST" and path == "/api/uploads":
                    try:
                        exam_id = int((query.get("exam_id") or [""])[0])
                        student_text = (query.get("student_id") or [None])[0]
                        student_id = int(student_text) if student_text else None
                    except Exception as exc:
                        raise APIError(
                            HTTPStatus.BAD_REQUEST,
                            "上传参数无效",
                            "invalid_upload_query",
                        ) from exc
                    kind = str((query.get("kind") or [""])[0])
                    filename, content = self._read_multipart_file()
                    data = service.save_upload(
                        user,
                        kind=kind,
                        exam_id=exam_id,
                        student_id=student_id,
                        filename=filename,
                        content=content,
                    )
                elif method == "DELETE" and path == "/api/uploads":
                    try:
                        exam_id = int((query.get("exam_id") or [""])[0])
                        student_text = (query.get("student_id") or [None])[0]
                        student_id = int(student_text) if student_text else None
                    except Exception as exc:
                        raise APIError(
                            HTTPStatus.BAD_REQUEST,
                            "上传参数无效",
                            "invalid_upload_query",
                        ) from exc
                    data = service.delete_upload(
                        user,
                        kind=str((query.get("kind") or [""])[0]),
                        exam_id=exam_id,
                        student_id=student_id,
                        filename=str((query.get("name") or [""])[0]),
                    )
                elif method == "GET" and path == "/api/grades":
                    data = service.list_grades(user)
                elif method == "GET" and re.fullmatch(r"/api/grades/\d+", path):
                    exam_id = int(path.rsplit("/", 1)[1])
                    data = service.get_grade(user, exam_id)
                elif method == "GET" and path == "/api/media":
                    try:
                        exam_id = int((query.get("exam_id") or [""])[0])
                        student_text = (query.get("student_id") or [None])[0]
                        student_id = int(student_text) if student_text else None
                    except Exception as exc:
                        raise APIError(
                            HTTPStatus.BAD_REQUEST, "媒体参数无效", "invalid_media_query"
                        ) from exc
                    kind = str((query.get("kind") or [""])[0])
                    filename = str((query.get("name") or [""])[0])
                    file_path, content_type = service.media_path(
                        user, exam_id, student_id, kind, filename
                    )
                    size = file_path.stat().st_size
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Length", str(size))
                    self.send_header("Cache-Control", "private, max-age=300")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.end_headers()
                    with file_path.open("rb") as handle:
                        while True:
                            chunk = handle.read(64 * 1024)
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                    return
                else:
                    raise APIError(HTTPStatus.NOT_FOUND, "接口不存在", "not_found")
                self._send_json(HTTPStatus.OK, {"ok": True, "data": data})
            except APIError as exc:
                self._send_error_json(exc)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:
                print(
                    f"[miniapp_api] request failed: {type(exc).__name__}: {exc}",
                    file=sys.stderr,
                )
                self._send_json(
                    HTTPStatus.INTERNAL_SERVER_ERROR,
                    {
                        "ok": False,
                        "error": {
                            "code": "internal_error",
                            "message": "服务器暂时出错，请稍后重试",
                        },
                    },
                )

    return Handler


def create_server(
    db_path: str | Path,
    host: str,
    port: int,
    token_secret: bytes,
    *,
    data_root: str | Path | None = None,
    platform_db_path: str | Path | None = None,
    roster_path: str | Path | None = None,
    wechat_appid: str | None = None,
    wechat_appsecret: str | None = None,
) -> ThreadingHTTPServer:
    resolved_db_path = Path(db_path).resolve()
    context = APIContext(
        db_path=resolved_db_path,
        token_secret=token_secret,
        data_root=(
            Path(data_root).resolve()
            if data_root is not None
            else resolved_db_path.parent
        ),
        platform_db_path=(
            Path(platform_db_path).resolve() if platform_db_path is not None else None
        ),
        roster_path=Path(roster_path).resolve() if roster_path is not None else None,
        wechat_appid=(str(wechat_appid or "").strip() or None),
        wechat_appsecret=(str(wechat_appsecret or "").strip() or None),
    )
    return ThreadingHTTPServer((host, int(port)), make_handler(context))


def _default_secret() -> bytes:
    env_value = os.environ.get("MINIAPP_TOKEN_SECRET", "")
    if env_value:
        return env_value.encode("utf-8")
    # 本地开发时每次启动随机生成；正式部署必须通过环境变量固定。
    return secrets.token_bytes(32)


def main() -> int:
    parser = argparse.ArgumentParser(description="教务工作台微信小程序 API")
    parser.add_argument(
        "--db",
        default=str(Path(__file__).resolve().parents[1] / "data" / "scores.db"),
        help="SQLite 数据库路径；开发时请使用数据库副本",
    )
    parser.add_argument(
        "--platform-db",
        default=str(Path(__file__).resolve().parents[1] / "data" / "platform.db"),
        help="平台库路径，用于登录审计",
    )
    parser.add_argument(
        "--data-root",
        default="",
        help="多老师数据根目录；默认取 --db 所在目录",
    )
    parser.add_argument(
        "--roster",
        default=str(Path(__file__).resolve().parents[1] / "data" / "teachers.json"),
        help="老师名册路径，用于识别平台管理员和账号状态",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", default=8787, type=int)
    parser.add_argument(
        "--token-secret",
        default="",
        help="令牌签名密钥；优先使用 MINIAPP_TOKEN_SECRET 环境变量",
    )
    args = parser.parse_args()
    secret = (
        args.token_secret.encode("utf-8")
        if args.token_secret
        else _default_secret()
    )
    db_path = Path(args.db).resolve()
    if not db_path.is_file():
        print(f"数据库不存在：{db_path}", file=sys.stderr)
        return 2
    platform_db_path = Path(args.platform_db).resolve()
    roster_path = Path(args.roster).resolve()
    if not platform_db_path.is_file():
        print(f"平台库不存在：{platform_db_path}", file=sys.stderr)
        return 2
    if not roster_path.is_file():
        print(f"老师名册不存在：{roster_path}", file=sys.stderr)
        return 2
    wechat_appid = os.environ.get("WECHAT_APPID", "").strip()
    wechat_appsecret = os.environ.get("WECHAT_APPSECRET", "").strip()
    server = create_server(
        db_path,
        args.host,
        args.port,
        secret,
        data_root=Path(args.data_root).resolve() if args.data_root else db_path.parent,
        platform_db_path=platform_db_path,
        roster_path=roster_path,
        wechat_appid=wechat_appid,
        wechat_appsecret=wechat_appsecret,
    )
    print(f"小程序 API 已启动：http://{args.host}:{args.port}")
    print(f"数据库：{db_path}")
    print(f"平台库：{platform_db_path}")
    print(f"老师名册：{roster_path}")
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
