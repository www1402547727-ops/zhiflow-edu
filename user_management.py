from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import html
import sqlite3
import string
import sys
import time
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import streamlit as st

import cloud_store
import impersonation
import platform_store
import teacher_registry
import ui_theme
from sqlite_factory import sqlite_connection


DB_PATH = Path(__file__).parent / "data" / "scores.db"
ROLE_TEACHER = "teacher"
ROLE_STUDENT = "student"
ROLE_LABELS = {ROLE_TEACHER: "老师", ROLE_STUDENT: "学生"}
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_LOCK_SECONDS = 10 * 60
LOGIN_MAX_FAILURES = 5
PASSWORD_ITERATIONS = 310_000
PASSWORD_CHARS = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789"
PLATFORM_NAME = "智学教务平台"
NOTICE_VERSION = "v3"

NOTICE_MARKDOWN_TEMPLATE = """
### __PLATFORM_NAME__ 体验版说明

#### 1. 这是什么
教务工作台是供校外教学机构和老师管理课程、学生、成绩和课时的在线工具。目前是体验版，功能还在完善，可能出现故障、短时间无法访问或功能调整。

#### 2. 数据归谁
您录入的学生、课程、成绩、试卷等数据归您（个人老师）或您所在的机构所有。平台方只是按您的使用需要替您存储和处理这些数据，不会把它们用于其他目的，也不会提供给第三方（法律法规要求或有权机关依法要求的除外）。

#### 3. 平台方能看到什么
- 日常只能看到运营数据：机构和账号数量、学生和课程的数量、最近登录时间、存储占用。看不到学生姓名、成绩、试卷。
- 只有在排查问题且经您同意时，平台方才会临时只读查看您的数据。每次查看都会记录（谁、何时、为什么），您可以在“平台方访问记录”里看到。
- 不会用您的真实数据做宣传或展示。

#### 4. 关于学生个人信息
学生信息，尤其是未满 14 周岁学生的信息，受法律特别保护。请只录入教学必需的信息，不要录入身份证号、住址等与教学无关的内容。学生账号登录时不会要求学生本人同意本说明。

#### 5. 您的账号
请妥善保管密码，不要与他人共用账号。发现异常登录，请立即联系我们。请确保您开展的教学活动符合当地有关规定。

#### 6. 数据导出和删除
您可以随时申请导出全部数据，也可以申请删除。删除后线上数据会清除，历史备份最长保留 30 天，到期自动清除。

#### 7. 备份与风险
系统每日自动备份，但体验版不保证数据永不丢失。请自行保留重要资料的原件。

#### 8. 安全事件
如发生可能影响您数据的安全事件，我们会及时通知您。

#### 9. 联系我们
__PLATFORM_NAME__ · __CONTACT_INFO__
"""


def notice_markdown(contact_info: str | None = None) -> str:
    """生成实时说明正文；联系方式变化不会改变说明版本号。"""
    contact = (
        str(contact_info).strip()
        if contact_info is not None
        else platform_store.get_contact_info().strip()
    )
    if not contact:
        contact = "联系方式暂未设置"
    return (
        NOTICE_MARKDOWN_TEMPLATE.replace("__PLATFORM_NAME__", PLATFORM_NAME)
        .replace("__CONTACT_INFO__", safe_contact_text(contact))
    )


def safe_contact_text(value: str) -> str:
    """把联系方式限制为单行纯文本，并转义 Markdown/HTML 展示字符。"""
    text = str(value or "").replace("\r", " ").replace("\n", " ").strip()
    text = text[: platform_store.CONTACT_MAX_LENGTH]
    text = html.escape(text, quote=False)
    for char in ("\\", "`", "*", "_", "{", "}", "[", "]", "|"):
        text = text.replace(char, "\\" + char)
    return text


def configure(db_path: str | Path) -> None:
    global DB_PATH
    DB_PATH = Path(db_path)


def _db_path() -> Path:
    """当前会话该用哪份库。

    以前这里直接读模块全局 DB_PATH，多老师同时在线时会互相覆盖(串号)。
    现在优先读 st.session_state —— 它是按会话隔离的，各用各的。
    """
    try:
        path = st.session_state.get("db_path")
        if path:
            return Path(path)
    except Exception:
        pass
    return Path(DB_PATH)


def _auth_db_path() -> Path:
    """账号身份所在的库；代入查看时仍指向管理员自己的库。"""
    try:
        path = st.session_state.get("auth_db_path")
        if path:
            return Path(path)
    except Exception:
        pass
    return _db_path()


def _connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    """默认连当前会话的库；显式传路径时连那个库（总后台操作别人的库时用）。"""
    target = Path(db_path) if db_path is not None else _db_path()
    conn = sqlite_connection(target, timeout=15, row_factory=sqlite3.Row)
    return platform_store.guard_connection(conn)


def _has_table(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
        (str(table),),
    ).fetchone()
    return row is not None


def _clean(params):
    return [p.item() if hasattr(p, "item") else p for p in params]


def run(sql: str, params=()) -> int:
    conn = _connect()
    try:
        cur = conn.execute(sql, _clean(params))
        conn.commit()
        cloud_store.save_database(_db_path())
        return int(cur.lastrowid or 0)
    finally:
        conn.close()


def query(sql: str, params=()) -> pd.DataFrame:
    conn = _connect()
    try:
        return pd.read_sql_query(sql, conn, params=_clean(params))
    finally:
        conn.close()


def _photos_dir() -> Path:
    try:
        return Path(_db_path()).parent / "photos"
    except Exception:
        return Path("data") / "photos"


def _media_names(joined) -> list[str]:
    return [x.strip() for x in str(joined or "").split("|") if x.strip()]


def _student_media_allowed(
    student_id: int,
    exam_id: int,
    filename: str,
    *,
    shared: bool = False,
    column: str = "sheet",
) -> bool:
    """确认文件名属于当前学生，或属于当前考试允许查看的共用试卷。"""
    try:
        name = cloud_store.safe_media_name(filename)
    except ValueError:
        return False
    if not student_id or exam_id is None:
        return False
    if shared:
        allowed = query(
            """SELECT 1 FROM exams
               WHERE id=?
                 AND instr('|'||COALESCE(paper,'')||'|','|'||?||'|')>0
               LIMIT 1""",
            (int(exam_id), name),
        )
    else:
        if column == "paper":
            allowed = query(
                """SELECT 1 FROM scores
                   WHERE student_id=? AND exam_id=?
                     AND instr('|'||COALESCE(paper,'')||'|','|'||?||'|')>0
                   LIMIT 1""",
                (int(student_id), int(exam_id), name),
            )
        else:
            allowed = query(
                """SELECT 1 FROM scores
                   WHERE student_id=? AND exam_id=?
                     AND instr('|'||COALESCE(sheet,'')||'|','|'||?||'|')>0
                   LIMIT 1""",
                (int(student_id), int(exam_id), name),
            )
    return not allowed.empty


def _show_media(
    joined,
    caption: str = "",
    *,
    student_id: int | None = None,
    exam_id: int | None = None,
    shared: bool = False,
    column: str = "sheet",
) -> None:
    """显示试卷 / 答题卡：图片直接显示（自动适配手机宽度），PDF 给下载按钮。"""
    names = _media_names(joined)
    if not names:
        return
    if student_id is not None or exam_id is not None:
        if student_id is None or exam_id is None:
            st.warning(f"{caption}无权查看。")
            return
        for n in names:
            if not _student_media_allowed(
                int(student_id), int(exam_id), n, shared=shared, column=column
            ):
                st.warning(f"{caption}无权查看。")
                return
    for n in names:
        try:
            path = cloud_store.ensure_local_photo(n, _photos_dir())
        except Exception as exc:
            st.warning(f"{caption}暂时加载失败，请刷新页面重试。")
            print(f"[student_media] 加载{caption}失败：{n}：{exc}", file=sys.stderr)
            continue
        if not path.exists():
            st.warning(f"{caption}文件暂时找不到，请联系老师重新上传。")
            continue
        if path.suffix.lower() == ".pdf":
            st.download_button(
                f"下载{caption}：{n}", data=path.read_bytes(), file_name=n,
                mime="application/pdf", key=f"dl_{caption}_{n}", use_container_width=True,
            )
        else:
            st.image(str(path), caption=caption, use_container_width=True)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", str(password).encode("utf-8"), salt, PASSWORD_ITERATIONS
    )
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt_text, digest_text = str(encoded).split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            str(password).encode("utf-8"),
            _unb64(salt_text),
            int(iterations),
        )
        return hmac.compare_digest(digest, _unb64(digest_text))
    except Exception:
        return False


def generate_password(length: int = 10) -> str:
    raw = "".join(secrets.choice(PASSWORD_CHARS) for _ in range(length))
    return f"{raw[:5]}-{raw[5:]}"


def init_user_db(
    db_path: str | Path | None = None,
    default_teacher_password: str | None = None,
    object_path: str | None = None,
    org_id: int | None = None,
    save_cloud: bool = True,
) -> None:
    """建账号相关表并（首次）创建老师账号。

    object_path 显式指定云端保存路径；不传则按当前会话的库走。
    总后台操作别人的库时必须传，否则会把别人的库上传到你自己的云端路径上。
    """
    target = Path(db_path) if db_path is not None else _db_path()
    conn = _connect(target)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users(
                id INTEGER PRIMARY KEY,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('teacher','student')),
                org_id INTEGER,
                student_id INTEGER,
                active INTEGER NOT NULL DEFAULT 1,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT '',
                last_login TEXT DEFAULT '',
                note TEXT DEFAULT ''
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_users_student_unique
                ON users(student_id) WHERE student_id IS NOT NULL;
            CREATE INDEX IF NOT EXISTS idx_users_role ON users(role, active);
            CREATE TABLE IF NOT EXISTS user_login_attempts(
                id INTEGER PRIMARY KEY,
                username TEXT COLLATE NOCASE NOT NULL,
                attempted_at REAL NOT NULL,
                success INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_login_attempt_user_time
                ON user_login_attempts(username, attempted_at);
            CREATE TABLE IF NOT EXISTS user_audit_log(
                id INTEGER PRIMARY KEY,
                username TEXT DEFAULT '',
                action TEXT NOT NULL,
                detail TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS guardian_consent_records(
                id INTEGER PRIMARY KEY,
                student_user_id INTEGER NOT NULL,
                student_username TEXT NOT NULL DEFAULT '',
                student_id INTEGER NOT NULL,
                teacher_user_id INTEGER,
                teacher_username TEXT NOT NULL DEFAULT '',
                org_id INTEGER,
                version TEXT NOT NULL,
                accepted_at TEXT NOT NULL,
                UNIQUE(student_user_id, version)
            );
            CREATE INDEX IF NOT EXISTS idx_guardian_consent_student
                ON guardian_consent_records(student_user_id, accepted_at);
            """
        )

        user_columns = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
        if "org_id" not in user_columns:
            conn.execute("ALTER TABLE users ADD COLUMN org_id INTEGER")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_users_org ON users(org_id, role)"
        )

        # 平台管理员使用独立的轻量账号库，不需要课程/学生业务表。
        # 只有业务库确实存在这两张表时，才执行一对一学生关联迁移。
        if _has_table(conn, "one_to_one_students") and _has_table(conn, "students"):
            columns = {
                row[1]
                for row in conn.execute("PRAGMA table_info(one_to_one_students)")
            }
            if "student_id" not in columns:
                conn.execute(
                    "ALTER TABLE one_to_one_students ADD COLUMN student_id INTEGER"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_one_to_one_student_link "
                "ON one_to_one_students(student_id)"
            )

            # Link existing one-to-one students to the general student table.
            rows = conn.execute(
                """SELECT id, name, grade FROM one_to_one_students
                   WHERE student_id IS NULL ORDER BY id"""
            ).fetchall()
            for row in rows:
                student = conn.execute(
                    "SELECT id FROM students WHERE name=? ORDER BY id LIMIT 1",
                    (row["name"],),
                ).fetchone()
                if student:
                    student_id = int(student["id"])
                else:
                    cur = conn.execute(
                        "INSERT INTO students(name, grade, status) VALUES(?,?,?)",
                        (row["name"], row["grade"] or "", "在读"),
                    )
                    student_id = int(cur.lastrowid)
                conn.execute(
                    "UPDATE one_to_one_students SET student_id=? WHERE id=?",
                    (student_id, int(row["id"])),
                )

        teacher_count = int(
            conn.execute("SELECT COUNT(*) FROM users WHERE role=?", (ROLE_TEACHER,)).fetchone()[0]
        )
        if teacher_count == 0:
            initial_password = default_teacher_password or os.environ.get("SCORE_TRACKER_PASSWORD")
            if not initial_password:
                raise RuntimeError("首次初始化老师账号时必须设置 SCORE_TRACKER_PASSWORD")
            conn.execute(
                """INSERT INTO users
                   (username, password_hash, role, org_id, active, must_change_password, created_at, note)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (
                    "teacher",
                    hash_password(initial_password),
                    ROLE_TEACHER,
                    int(org_id) if org_id is not None else None,
                    1,
                    0,
                    _now(),
                    "首次启动自动创建",
                ),
            )
        elif org_id is not None:
            conn.execute(
                "UPDATE users SET org_id=? WHERE org_id IS NULL",
                (int(org_id),),
            )
        conn.commit()
        if save_cloud:
            cloud_store.save_database(target, object_path)
    finally:
        conn.close()


def reconcile_teacher_username(
    expected_username: str,
    db_path: str | Path | None = None,
) -> tuple[bool, bool, str]:
    """让单老师库里的老师登录名与云端名册保持一致。

    返回 ``(是否成功, 是否有改动, 错误信息)``。只修复唯一老师账号的登录名，
    不改密码、不启用已停用账号；账号数量异常时拒绝自动处理。
    """
    expected = str(expected_username or "").strip()
    if not expected:
        return True, False, ""
    conn = _connect(db_path)
    try:
        teachers = conn.execute(
            "SELECT id, username FROM users WHERE role=? ORDER BY id",
            (ROLE_TEACHER,),
        ).fetchall()
        if len(teachers) != 1:
            return False, False, "老师账号数量异常，无法同步登录名"
        current = str(teachers[0]["username"] or "").strip()
        if current == expected:
            return True, False, ""
        try:
            conn.execute(
                "UPDATE users SET username=? WHERE id=? AND role=?",
                (expected, int(teachers[0]["id"]), ROLE_TEACHER),
            )
            if _has_table(conn, "user_login_attempts"):
                conn.execute(
                    "DELETE FROM user_login_attempts "
                    "WHERE lower(username) IN (lower(?), lower(?))",
                    (current, expected),
                )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            return False, False, f"登录名「{expected}」已经被占用"
        return True, True, ""
    finally:
        conn.close()


def create_account_in(
    db_path: str | Path,
    username: str,
    password: str,
    role: str,
    student_id: int | None = None,
    must_change_password: bool = True,
    note: str = "",
    org_id: int | None = None,
    actor_user_id: int | None = None,
    actor_username: str = "",
) -> tuple[bool, str]:
    """在**指定**数据库里创建账号（总后台替某位老师开账号时用）。

    不依赖当前会话的库，所以不会影响操作者自己的数据。
    """
    target = Path(db_path)
    name = str(username or "").strip()
    valid, error = teacher_registry.validate_new_username(name)
    if not valid:
        return False, error
    if len(str(password or "")) < 6:
        return False, "初始密码至少 6 位"
    if role not in (ROLE_TEACHER, ROLE_STUDENT):
        return False, "身份不合法"
    if role == ROLE_STUDENT and student_id is None:
        return False, "请选择要绑定账号的学生"
    conn = _connect(target)
    try:
        if conn.execute("SELECT 1 FROM users WHERE username=? COLLATE NOCASE", (name,)).fetchone():
            return False, "这个账号已经存在了"
        if student_id is not None:
            bound = conn.execute(
                "SELECT username FROM users WHERE student_id=?", (int(student_id),)
            ).fetchone()
            if bound:
                return False, f"这位学生已经有账号了（{bound['username']}）"
        cur = conn.execute(
            """INSERT INTO users(username, password_hash, role, org_id, student_id, active,
                                 must_change_password, created_at, note)
               VALUES(?,?,?,?,?,1,?,?,?)""",
            (
                name,
                hash_password(str(password)),
                role,
                int(org_id) if org_id is not None else None,
                int(student_id) if student_id is not None else None,
                1 if must_change_password else 0,
                _now(),
                note,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return True, ""


def _audit(username: str, action: str, detail: str = "") -> None:
    run(
        "INSERT INTO user_audit_log(username, action, detail, created_at) VALUES(?,?,?,?)",
        (username or "", action, detail, _now()),
    )


def _platform_audit(
    action: str,
    *,
    actor_user_id: int | None = None,
    actor_role: str = "",
    org_id: int | None = None,
    target_type: str = "",
    target_id: str | int = "",
    detail: str = "",
    reason: str = "",
) -> None:
    """写平台审计，但不让审计故障影响登录或账号操作。"""
    try:
        import platform_store

        platform_store.record_audit(
            action,
            actor_user_id=actor_user_id,
            actor_role=actor_role,
            org_id=org_id,
            target_type=target_type,
            target_id=target_id,
            detail=detail,
            reason=reason,
        )
    except Exception as exc:
        print(f"[user_management] 写平台审计失败：{exc}", file=sys.stderr)


def _record_login_attempt(username: str, success: bool) -> None:
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO user_login_attempts(username, attempted_at, success) VALUES(?,?,?)",
            (username or "", time.time(), 1 if success else 0),
        )
        conn.execute(
            "DELETE FROM user_login_attempts WHERE attempted_at<?",
            (time.time() - LOGIN_WINDOW_SECONDS * 3,),
        )
        conn.commit()
    finally:
        conn.close()


def login_lock_remaining(username: str) -> int:
    now = time.time()
    conn = _connect()
    try:
        row = conn.execute(
            """SELECT COUNT(*) n, COALESCE(MAX(attempted_at),0) last_at
               FROM user_login_attempts
               WHERE username=? AND success=0 AND attempted_at>=?""",
            (str(username or "").strip(), now - LOGIN_WINDOW_SECONDS),
        ).fetchone()
        count, last_at = int(row["n"]), float(row["last_at"])
        if count >= LOGIN_MAX_FAILURES:
            return max(0, int(last_at + LOGIN_LOCK_SECONDS - now))
        return 0
    finally:
        conn.close()


def _clear_login_failures(username: str) -> None:
    run(
        "DELETE FROM user_login_attempts WHERE username=? AND success=0",
        (str(username or "").strip(),),
    )


def _get_user_by_username(username: str):
    conn = _connect()
    try:
        if _has_table(conn, "students"):
            sql = """SELECT u.*, s.name AS student_name
                     FROM users u LEFT JOIN students s ON s.id=u.student_id
                     WHERE u.username=? LIMIT 1"""
        else:
            sql = """SELECT u.*, '' AS student_name
                     FROM users u WHERE u.username=? LIMIT 1"""
        df = pd.read_sql_query(
            sql,
            conn,
            params=(str(username or "").strip(),),
        )
    finally:
        conn.close()
    return None if df.empty else df.iloc[0]


def _get_user(user_id: int):
    conn = _connect(_auth_db_path())
    try:
        if _has_table(conn, "students"):
            sql = """SELECT u.*, s.name AS student_name
                     FROM users u LEFT JOIN students s ON s.id=u.student_id
                     WHERE u.id=? LIMIT 1"""
        else:
            sql = """SELECT u.*, '' AS student_name
                     FROM users u WHERE u.id=? LIMIT 1"""
        df = pd.read_sql_query(
            sql,
            conn,
            params=(int(user_id),),
        )
    finally:
        conn.close()
    return None if df.empty else df.iloc[0]


def authenticate(username: str, password: str) -> tuple[dict | None, str]:
    username = str(username or "").strip()
    if not username or not password:
        return None, "请输入账号和密码"
    remaining = login_lock_remaining(username)
    if remaining:
        _platform_audit(
            "login_failed",
            actor_role="anonymous",
            target_type="account",
            target_id=username,
            detail="locked",
        )
        return None, f"登录失败次数过多，请在 {max(1, (remaining + 59) // 60)} 分钟后重试"

    row = _get_user_by_username(username)
    if row is None or not verify_password(str(password), str(row["password_hash"])):
        _record_login_attempt(username, False)
        _audit(username, "login_failed")
        failed_org_id = None
        if row is not None and pd.notna(row.get("org_id")):
            failed_org_id = int(row["org_id"])
        _platform_audit(
            "login_failed",
            actor_role="anonymous",
            org_id=failed_org_id,
            target_type="account",
            target_id=username,
            detail="invalid_credentials",
        )
        time.sleep(0.5)
        remaining = login_lock_remaining(username)
        if remaining:
            return None, f"账号或密码错误。登录已暂时锁定 {max(1, (remaining + 59) // 60)} 分钟"
        return None, "账号或密码错误"
    if int(row["active"] or 0) != 1:
        _audit(username, "login_blocked_inactive")
        _platform_audit(
            "login_failed",
            actor_user_id=int(row["id"]),
            actor_role=str(row["role"]),
            org_id=int(row["org_id"]) if pd.notna(row.get("org_id")) else None,
            target_type="account",
            target_id=username,
            detail="inactive",
        )
        return None, "该账号已停用，请联系老师"

    _record_login_attempt(username, True)
    _clear_login_failures(username)
    run("UPDATE users SET last_login=? WHERE id=?", (_now(), int(row["id"])))
    _audit(username, "login_success")
    return _get_user(int(row["id"])).to_dict(), ""


def current_user():
    user_id = st.session_state.get("auth_user_id")
    if not user_id:
        return None
    row = _get_user(int(user_id))
    if row is None or int(row["active"] or 0) != 1:
        logout()
        return None
    return row.to_dict()


def has_accepted_notice(
    user_id: int,
    *,
    db_path: str | Path | None = None,
    version: str = NOTICE_VERSION,
    username: str | None = None,
) -> bool:
    """检查账号是否同意过当前版本的说明；只读指定库，不跨会话猜路径。"""
    name = str(username or "").strip()
    if not name:
        target = Path(db_path) if db_path is not None else _auth_db_path()
        conn = _connect(target)
        try:
            row = conn.execute(
                "SELECT username FROM users WHERE id=? LIMIT 1",
                (int(user_id),),
            ).fetchone()
            name = str(row["username"] or "").strip() if row is not None else ""
        finally:
            conn.close()
    if not name:
        return False
    return platform_store.has_accepted_teacher_notice(
        name,
        version=str(version),
    )


def is_platform_admin_account(
    user: dict | None = None,
    *,
    db_slug: str | None = None,
) -> bool:
    """平台管理员不参与体验版说明确认。"""
    current = user or current_user()
    if not current or current.get("role") != ROLE_TEACHER:
        return False
    try:
        slug = (
            db_slug
            or st.session_state.get("db_slug")
            or st.session_state.get("auth_db_slug")
            or teacher_registry.session_slug()
        )
    except Exception:
        slug = db_slug
    if not slug:
        return False
    try:
        return bool((teacher_registry.teacher_entry(slug) or {}).get("is_admin"))
    except Exception:
        return False


def notice_required(
    user: dict | None = None,
    *,
    db_path: str | Path | None = None,
) -> bool:
    """体验版说明仅供查看；保留此函数用于兼容旧调用。"""
    return False


def server_side_notice_allows_page(
    user: dict | None = None,
    *,
    db_path: str | Path | None = None,
) -> bool:
    """说明不再作为页面访问条件；保留此函数用于兼容旧调用。"""
    return True


def accept_notice(
    user: dict,
    *,
    db_path: str | Path | None = None,
    object_path: str | None = None,
    version: str = NOTICE_VERSION,
) -> tuple[bool, str]:
    """记录同意版本和时间，并写平台审计。重复提交保持幂等。"""
    if not user or user.get("role") != ROLE_TEACHER:
        return False, "当前账号不需要确认这份说明"
    if platform_store.is_impersonating():
        return False, "代入查看期间不能修改任何数据"

    accepted_at = _now()
    inserted = platform_store.accept_teacher_notice(
        str(user.get("username") or ""),
        version=str(version),
        accepted_at=accepted_at,
    )
    if inserted:
        try:
            actor_role = str(
                st.session_state.get("auth_actor_role")
                or ROLE_TEACHER
            )
            org_id = user.get("org_id")
            if pd.isna(org_id):
                org_id = None
            platform_store.record_audit(
                "consent_accepted",
                actor_user_id=int(user["id"]),
                actor_role=actor_role,
                org_id=int(org_id) if org_id is not None else None,
                target_type="account",
                target_id=int(user["id"]),
                detail=f"version={str(version)}",
            )
        except Exception as exc:
            print(f"[user_management] 写同意审计失败：{exc}", file=sys.stderr)
    return True, ""


def page_notice(
    show_back: bool = False,
) -> None:
    """体验版说明页；仅供查看，不要求老师确认。"""
    user = current_user()
    if user is None:
        st.stop()
    if user.get("role") != ROLE_TEACHER:
        st.error("学生账号不需要确认这份说明")
        st.stop()

    st.title("体验版说明")
    st.markdown(notice_markdown())
    st.caption(f"版本 {NOTICE_VERSION}")
    st.info("本说明仅供查看，无需勾选确认。")

    if show_back and st.button("返回账号", use_container_width=True):
        st.session_state.pop("view_notice", None)
        st.session_state["page"] = "账号"
        st.rerun()


def logout() -> None:
    for key in (
        "auth_user_id", "auth_username", "auth_role", "auth_student_id",
        "auth_actor_role", "auth_org_id", "_platform_login_audited", "page",
        # 退出后必须一并清掉「当前用哪份库」，否则换账号登录可能残留上一位老师的数据
        "db_path", "db_slug", "auth_db_path", "auth_db_slug",
        platform_store.IMPERSONATION_KEY, impersonation.PENDING_PAGE_KEY,
    ):
        st.session_state.pop(key, None)
    st.rerun()


_login_router = None


def set_login_router(router) -> None:
    """登录前先定位这个账号属于哪份数据库。

    多老师之后，光有账号密码还不够——得先知道该去哪一份库里验证。
    app.py 通过这里挂一个路由函数进来，定位好库再继续验证密码。
    """
    global _login_router
    _login_router = router


def render_login() -> None:
    st.markdown(
        """
        <style>
        .block-container {max-width: 980px; padding-top: 8vh;}
        div[data-testid="stForm"] {
            border: 1px solid #E4EAE6;
            border-radius: 16px;
            padding: 28px 28px 24px;
            background: #FFFFFF;
            box-shadow: 0 4px 20px rgba(16, 36, 29, 0.05);
        }
        </style>
        """,
        unsafe_allow_html=True,
    )
    left_col, right_col = st.columns([1.18, 1.0], gap="large", vertical_alignment="center")
    with left_col:
        st.markdown(
            """
            <div class="zf-login-showcase">
              <div class="zf-login-badge">
                <span class="zf-login-pulse"></span>
                <span>ZhiFlow 知序教务与伴学平台</span>
              </div>
              <h1 class="zf-login-headline">把排课、课消与学情档案，<br>收进一张清透的桌面工作台。</h1>
              <p class="zf-login-desc">老师在电脑端从容排课、批量录分、撰写课后点评；家长在微信小程序实时同步课表与成绩单，各司其职、数据隔离。</p>
              <div class="zf-login-preview">
                <div class="zf-login-preview__row">
                  <span>今天 · 初三数学 1 班（14:00 – 15:30）</span>
                  <span class="zf-login-preview__pill">已上课 · 已发点评</span>
                </div>
                <div class="zf-login-preview__row">
                  <span>一对一 · 课时账本与月度地点结算</span>
                  <span class="zf-login-preview__pill">自动扣减同步</span>
                </div>
                <div class="zf-login-preview__row">
                  <span>阶段统考 · 错题归因与原卷答题卡</span>
                  <span class="zf-login-preview__pill">双端实时可见</span>
                </div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with right_col:
        st.markdown(
            """
            <div class="zf-login-panel-head">
              <h2>欢迎回来</h2>
              <p>请使用老师、机构或学生账号登录工作台</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        with st.form("login_form"):
            username = st.text_input("登录账号", placeholder="请输入老师或学生账号")
            password = st.text_input("登录密码", type="password", placeholder="请输入密码")
            ok = st.form_submit_button("进入工作台 →", type="primary", use_container_width=True)
        st.caption("家长无需在此输入账号密码，请在微信小程序搜索「ZhiFlow 知序」，用老师发的绑定码一键登录。")
    if ok:
        if _login_router is not None:
            route_error = _login_router(username)
            if route_error:
                st.error(route_error)
                return
        user, error = authenticate(username, password)
        if user:
            st.session_state["auth_user_id"] = int(user["id"])
            st.session_state["auth_username"] = str(user["username"])
            st.session_state["auth_role"] = str(user["role"])
            st.session_state["auth_actor_role"] = str(user["role"])
            st.session_state["auth_org_id"] = (
                int(user["org_id"]) if pd.notna(user.get("org_id")) else None
            )
            st.session_state.pop("page", None)
            st.session_state["auth_student_id"] = (
                int(user["student_id"]) if pd.notna(user.get("student_id")) else None
            )
            st.rerun()
        st.error(error)

def _require_teacher():
    user = current_user()
    if user is None:
        st.stop()
    if user["role"] != ROLE_TEACHER:
        st.error("没有权限访问老师功能")
        st.stop()
    return user


def render_sidebar_identity() -> None:
    user = current_user()
    if user is None:
        st.stop()
    display_title = (
        str(user.get("student_name") or user["username"])
        if user["role"] == ROLE_STUDENT
        else str(user["username"])
    )
    with st.sidebar:
        st.markdown(
            f"""
            <div class="zf-sidebar-brand">
              <div class="zf-sidebar-brand__left">
                <span class="zf-sidebar-brand__mark">知</span>
                <span class="zf-sidebar-brand__name">知序</span>
              </div>
              <span class="zf-sidebar-brand__user">{html.escape(display_title)}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )


def render_sidebar_footer() -> None:
    user = current_user()
    if user is None:
        return
    with st.sidebar:
        st.divider()
        if st.button("退出登录", use_container_width=True, key="sidebar_logout_btn"):
            logout()


def page_account(force_change: bool = False) -> None:
    user = current_user()
    if user is None:
        st.stop()
    role_label = ROLE_LABELS.get(user["role"], user["role"])
    ui_theme.page_hero(
        "ZHIFLOW · ACCOUNT & SECURITY",
        "账号与安全设置",
        f"当前登录身份：{role_label}（{user['username']}）· 支持修改登录密码与查看平台说明",
        badge=f"最近登录：{user.get('last_login') or '首次登录'}",
    )
    c1, c2 = st.columns(2)
    c1.text_input("账号", value=str(user["username"]), disabled=True)
    c2.text_input("身份", value=role_label, disabled=True)
    st.caption(f"最近登录：{user.get('last_login') or '—'}")

    if force_change or int(user.get("must_change_password") or 0) == 1:
        st.warning("这是初始密码，为了账号安全，请先修改密码。")

    with st.form("change_password"):
        current = st.text_input("当前密码", type="password")
        new1 = st.text_input("新密码", type="password")
        new2 = st.text_input("确认新密码", type="password")
        ok = st.form_submit_button("修改密码", type="primary", use_container_width=True)
    if ok:
        if not verify_password(current, str(user["password_hash"])):
            st.error("当前密码不正确")
        elif len(new1) < 8:
            st.error("新密码至少需要 8 位")
        elif new1 != new2:
            st.error("两次输入的新密码不一致")
        elif verify_password(new1, str(user["password_hash"])):
            st.error("新密码不能与当前密码相同")
        else:
            run(
                "UPDATE users SET password_hash=?, must_change_password=0 WHERE id=?",
                (hash_password(new1), int(user["id"])),
            )
            _audit(str(user["username"]), "change_password")
            try:
                import platform_store

                platform_store.record_current_audit(
                    "change_password",
                    target_type="account",
                    target_id=str(user["username"]),
                )
            except Exception as exc:
                print(f"[user_management] 写平台审计失败：{exc}", file=sys.stderr)
            st.success("密码已修改，请使用新密码重新登录")
            logout()

    st.divider()
    if (
        user["role"] == ROLE_TEACHER
        and not is_platform_admin_account(user)
    ):
        if st.button("查看使用说明", use_container_width=True):
            st.session_state["view_notice"] = True
            st.rerun()
        st.divider()
    st.subheader("关于数据权限")
    if user["role"] == ROLE_TEACHER:
        st.write("老师账号可以管理全部课程、学生、成绩和账号。")
    else:
        st.write("学生账号只能查看自己的课程与成绩，不能查看其他学生资料。")


def _create_student_account(
    student_id: int,
    username: str,
    password: str,
    org_id: int | None = None,
    *,
    actor_user_id: int | None = None,
    actor_username: str = "",
) -> tuple[bool, str]:
    username = username.strip()
    valid, error = teacher_registry.validate_new_username(username)
    if not valid:
        return False, error
    if len(username) < 3:
        return False, "账号至少需要 3 位"
    if len(password) < 8:
        return False, "密码至少需要 8 位"
    if query("SELECT id FROM students WHERE id=?", (int(student_id),)).empty:
        return False, "学生不存在"
    if not query("SELECT id FROM users WHERE student_id=?", (int(student_id),)).empty:
        return False, "这个学生已经有账号"
    if not query("SELECT id FROM users WHERE username=? COLLATE NOCASE", (username,)).empty:
        return False, "这个账号名已经存在"
    ok, error = create_account_in(
        _db_path(),
        username,
        password,
        ROLE_STUDENT,
        student_id=int(student_id),
        must_change_password=True,
        org_id=org_id,
        actor_user_id=actor_user_id,
        actor_username=actor_username,
    )
    if not ok:
        return False, error
    cloud_store.save_database(_db_path())
    _audit(username, "student_account_created", f"student_id={int(student_id)}")
    try:
        import platform_store

        platform_store.record_current_audit(
            "create_student_account",
            target_type="account",
            target_id=username,
            detail=f"student_id={int(student_id)}",
        )
    except Exception as exc:
        print(f"[user_management] 写平台审计失败：{exc}", file=sys.stderr)
    return True, ""


def _delete_student_account(user_id: int, actor: str) -> str:
    """删除学生登录账号（只删账号，学生资料/课程/成绩/课时都保留）。返回被删账号名，失败返回空串。"""
    row = query("SELECT username, role FROM users WHERE id=?", (int(user_id),))
    if row.empty:
        return ""
    if str(row["role"].iloc[0]) == ROLE_TEACHER:
        return ""  # 老师账号不允许删
    username = str(row["username"].iloc[0])
    run("DELETE FROM users WHERE id=?", (int(user_id),))
    run("DELETE FROM user_login_attempts WHERE username=?", (username,))
    _audit(str(actor), "student_account_deleted", f"username={username}")
    try:
        import platform_store

        platform_store.record_current_audit(
            "delete_student_account",
            target_type="account",
            target_id=username,
            detail=f"user_id={int(user_id)}",
        )
    except Exception as exc:
        print(f"[user_management] 写平台审计失败：{exc}", file=sys.stderr)
    return username


def page_user_admin(allow_delete: bool = True) -> None:
    """账号管理。

    allow_delete=False 时只允许给学生开账号 / 重置密码 / 停用启用，不给删除入口
    （老师端在总后台开关打开时走这个模式；删除账号这种不可逆操作留给总管理员）。
    """
    user = _require_teacher()
    subtitle = (
        "学生账号只能由老师创建；学生不能自行注册或查看其他学生数据。"
        if allow_delete
        else "你可以给自己的学生开账号、重置密码、停用或启用账号。删除账号请联系总管理员。"
    )
    ui_theme.page_hero(
        "ZHIFLOW · STUDENT ACCOUNTS",
        "账号管理",
        subtitle,
    )

    created = st.session_state.pop("account_created", None)
    reset = st.session_state.pop("account_reset", None)
    if created:
        st.success(f"学生账号已创建：{created['username']}　初始密码：{created['password']}")
        st.warning("请把初始密码发给学生，学生首次登录后必须修改密码。")
    if reset:
        st.success(f"账号 {reset['username']} 的新密码：{reset['password']}")
    deleted = st.session_state.pop("account_deleted", None)
    if deleted:
        st.success(f"账号「{deleted}」已删除。该学生的资料、课程、成绩和课时都还在。")

    students = query(
        """SELECT s.id, s.name, s.grade, s.status
           FROM students s LEFT JOIN users u ON u.student_id=s.id
           WHERE u.id IS NULL AND COALESCE(s.status,'在读')='在读'
           ORDER BY s.name"""
    )
    with st.expander("＋ 创建学生账号", expanded=False):
        if students.empty:
            st.info("没有尚未开户的在读学生。请先到「学生」页面创建学生。")
        else:
            labels = {
                int(r["id"]): f"{r['name']}" + (f" · {r['grade']}" if r["grade"] else "")
                for _, r in students.iterrows()
            }
            with st.form("create_student_user"):
                student_id = st.selectbox("绑定学生", list(labels), format_func=labels.get)
                username = st.text_input("账号", placeholder="例如：wx01 或学号")
                password = st.text_input("初始密码", placeholder="留空自动生成")
                submitted = st.form_submit_button("创建账号", type="primary")
            if submitted:
                initial = password.strip() or generate_password()
                org_id = user.get("org_id")
                if pd.isna(org_id):
                    org_id = None
                ok, error = _create_student_account(
                    int(student_id),
                    username,
                    initial,
                    int(org_id) if org_id is not None else None,
                    actor_user_id=int(user["id"]),
                    actor_username=str(user["username"]),
                )
                if ok:
                    st.session_state["account_created"] = {
                        "username": username.strip(),
                        "password": initial,
                    }
                    st.rerun()
                else:
                    st.error(error)

    st.subheader("账号列表")
    users = query(
        """SELECT u.id, u.username, u.role, u.active, u.must_change_password,
                  u.created_at, u.last_login, s.name AS student_name
           FROM users u LEFT JOIN students s ON s.id=u.student_id
           ORDER BY CASE u.role WHEN 'teacher' THEN 0 ELSE 1 END, u.username"""
    )
    if users.empty:
        st.info("还没有账号")
        return
    show = users.copy()
    show["角色"] = show["role"].map(ROLE_LABELS).fillna(show["role"])
    show["状态"] = show["active"].map({1: "启用", 0: "停用"})
    show["绑定学生"] = show["student_name"].fillna("—")
    show["首次登录改密"] = show["must_change_password"].map({1: "需要", 0: "不需要"})
    st.dataframe(
        show[["username", "角色", "绑定学生", "状态", "首次登录改密", "last_login", "created_at"]].rename(
            columns={
                "username": "账号",
                "last_login": "最后登录",
                "created_at": "创建时间",
            }
        ),
        hide_index=True,
        use_container_width=True,
    )

    student_users = users[users["role"] == ROLE_STUDENT].copy()
    if student_users.empty:
        return
    st.subheader("管理学生账号")
    labels = {
        int(r["id"]): f"{r['username']} · {r['student_name'] or '未绑定'}"
        for _, r in student_users.iterrows()
    }
    selected = st.selectbox("选择学生账号", list(labels), format_func=labels.get, key="admin_user_id")
    row = student_users[student_users["id"] == selected].iloc[0]
    target_active = 0 if int(row["active"] or 0) == 1 else 1
    button_text = "停用账号" if target_active == 0 else "启用账号"
    confirm_stu_op = st.checkbox(
        f"我已确认要对「{row['username']}（{row['student_name'] or '未绑定'}）」执行重置密码或{button_text}",
        key=f"confirm_stu_op_{selected}",
    )
    c1, c2 = st.columns(2)
    if c1.button("重置密码", disabled=not confirm_stu_op, use_container_width=True):
        new_password = generate_password()
        run(
            "UPDATE users SET password_hash=?, must_change_password=1 WHERE id=?",
            (hash_password(new_password), int(selected)),
        )
        _audit(str(user["username"]), "reset_student_password", f"user_id={int(selected)}")
        try:
            import platform_store

            platform_store.record_current_audit(
                "reset_student_password",
                target_type="account",
                target_id=str(row["username"]),
                detail=f"user_id={int(selected)}",
            )
        except Exception as exc:
            print(f"[user_management] 写平台审计失败：{exc}", file=sys.stderr)
        st.session_state["account_reset"] = {
            "username": str(row["username"]),
            "password": new_password,
        }
        st.rerun()
    if c2.button(button_text, disabled=not confirm_stu_op, use_container_width=True):
        run("UPDATE users SET active=? WHERE id=?", (target_active, int(selected)))
        _audit(
            str(user["username"]),
            "enable_student_account" if target_active else "disable_student_account",
            f"user_id={int(selected)}",
        )
        try:
            import platform_store

            platform_store.record_current_audit(
                "enable_student_account" if target_active else "disable_student_account",
                target_type="account",
                target_id=str(row["username"]),
                detail=f"user_id={int(selected)}",
            )
        except Exception as exc:
            print(f"[user_management] 写平台审计失败：{exc}", file=sys.stderr)
        st.rerun()

    if allow_delete:
        st.divider()
        if st.session_state.get("confirm_del_user") == int(selected):
            st.error(f"确认要删除账号「{row['username']}」吗？删除后这个学生就登不进来了（不可撤销）。")
            d1, d2 = st.columns(2)
            if d1.button("✓ 确认删除", type="primary", use_container_width=True, key="del_user_yes"):
                removed = _delete_student_account(int(selected), str(user["username"]))
                st.session_state.pop("confirm_del_user", None)
                if removed:
                    st.session_state["account_deleted"] = removed
                st.rerun()
            if d2.button("取消", use_container_width=True, key="del_user_no"):
                st.session_state.pop("confirm_del_user", None)
                st.rerun()
        else:
            st.caption("删除账号只会让学生无法登录；他的资料、课程、成绩、课时都会保留。以后想恢复，重新创建一个账号即可。")
            if st.button("🗑 删除这个账号", use_container_width=True, key="del_user_ask"):
                st.session_state["confirm_del_user"] = int(selected)
                st.rerun()

STATUS_ICON = {
    "待上课": "🔵",
    "已上课": "✅",
    "请假": "🟡",
    "取消": "⚫",
    "调课": "↪️",
}


def _student_courses(student_id: int) -> pd.DataFrame:
    return query(
        """SELECT p.id, p.plan_date, p.start, p.end, p.target_type, p.status,
                  COALESCE(NULLIF(p.subject,''), c.subject, os.subject, '') AS subject,
                  COALESCE(p.location,'') AS location,
                  CASE WHEN p.target_type='一对一' THEN '一对一'
                       ELSE COALESCE(c.name, '班级课') END AS target_name
           FROM plans p
           LEFT JOIN classes c ON p.target_type='班级' AND c.id=p.class_id
           LEFT JOIN one_to_one_students os ON p.target_type='一对一' AND os.id=p.student_id
           WHERE p.status!='调课'
             AND (
                 (p.target_type='班级' AND p.class_id IN (
                     SELECT class_id FROM class_members WHERE student_id=?
                 ))
                 OR
                 (p.target_type='一对一' AND p.student_id IN (
                     SELECT id FROM one_to_one_students WHERE student_id=?
                 ))
             )
           ORDER BY p.plan_date, p.start""",
        (int(student_id), int(student_id)),
    )


def _published_feedback_map(student_id: int) -> dict[int, str]:
    conn = _connect()
    try:
        if not _has_table(conn, "course_feedback"):
            return {}
        rows = conn.execute(
            """SELECT plan_id, COALESCE(content, '') AS content
               FROM course_feedback
               WHERE status='published' AND TRIM(COALESCE(content, ''))<>''"""
        ).fetchall()
        return {int(r["plan_id"]): str(r["content"]).strip() for r in rows}
    except Exception:
        return {}
    finally:
        conn.close()


def create_web_guardian_invite(student_id: int) -> tuple[dict | None, str]:
    """在网页端为指定学生一键生成 10 位家长微信绑定码（未开户时自动完成内部开户）。"""
    if platform_store.is_impersonating():
        return None, "只读代入查看期间不能生成家长绑定码"
    user = _require_teacher()
    from datetime import timedelta

    now = datetime.now()
    now_text = now.strftime("%Y-%m-%d %H:%M:%S")
    expires_text = (now + timedelta(hours=72)).strftime("%Y-%m-%d %H:%M:%S")
    db_slug = cloud_store.normalize_slug(
        st.session_state.get("db_slug") or teacher_registry.session_slug() or cloud_store.DEFAULT_SLUG
    ) or cloud_store.DEFAULT_SLUG

    conn = _connect()
    try:
        stu = conn.execute(
            """SELECT s.id, s.name, COALESCE(s.grade,'') AS grade,
                      COALESCE(s.school,'') AS school, COALESCE(s.status,'在读') AS status,
                      u.id AS user_id, u.username, u.active
               FROM students s
               LEFT JOIN users u ON u.student_id=s.id AND u.role='student'
               WHERE s.id=? ORDER BY u.id LIMIT 1""",
            (int(student_id),),
        ).fetchone()
        if stu is None:
            return None, "没有找到该学生档案"
        if str(stu["status"] or "在读") != "在读":
            return None, "只有在读学生可以生成家长微信绑定码"
        if stu["user_id"] is None:
            auto_username = ""
            for _ in range(10):
                cand = f"stu_{int(student_id)}_{secrets.token_hex(2)}"
                if conn.execute("SELECT 1 FROM users WHERE username=? COLLATE NOCASE LIMIT 1", (cand,)).fetchone() is None:
                    auto_username = cand
                    break
            if not auto_username:
                auto_username = f"stu_{int(student_id)}_{int(time.time())}"
            org_id = user.get("org_id")
            org_val = int(org_id) if org_id is not None and pd.notna(org_id) else None
            conn.execute(
                """INSERT INTO users(username, password_hash, role, org_id, student_id, active,
                                     must_change_password, created_at, note)
                   VALUES(?,?,?,?,?,1,1,?,?)""",
                (
                    auto_username,
                    hash_password(secrets.token_urlsafe(12)),
                    ROLE_STUDENT,
                    org_val,
                    int(student_id),
                    now_text,
                    "网页端家长绑定自动开户",
                ),
            )
            conn.commit()
            cloud_store.save_database(_db_path())
            teacher_registry.note_usernames(db_slug, _db_path())
            stu = conn.execute(
                """SELECT s.id, s.name, COALESCE(s.grade,'') AS grade,
                          COALESCE(s.school,'') AS school, COALESCE(s.status,'在读') AS status,
                          u.id AS user_id, u.username, u.active
                   FROM students s
                   LEFT JOIN users u ON u.student_id=s.id AND u.role='student'
                   WHERE s.id=? ORDER BY u.id LIMIT 1""",
                (int(student_id),),
            ).fetchone()
        if not int(stu["active"] or 0):
            return None, "该学生的关联账号已停用，请先启用账号"
    finally:
        conn.close()

    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    raw_code = "".join(secrets.choice(alphabet) for _ in range(10))
    code = f"{raw_code[:5]}-{raw_code[5:]}"
    code_hash = hashlib.sha256(raw_code.encode("ascii")).hexdigest()
    platform_db = Path(_db_path()).parent
    if platform_db.name != "data" and platform_db.parent.name == "teachers":
        platform_db = platform_db.parent.parent / "platform.db"
    else:
        platform_db = platform_db / "platform.db"

    pconn = sqlite_connection(platform_db, timeout=10, row_factory=sqlite3.Row)
    try:
        pconn.executescript(
            """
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
            """
        )
        existing = pconn.execute(
            """SELECT profile_id FROM guardian_wechat_links
               WHERE db_slug=? AND user_id=? AND active=1 ORDER BY id LIMIT 1""",
            (db_slug, int(stu["user_id"])),
        ).fetchone()
        pconn.execute(
            """UPDATE student_bind_invites SET expires_at=?
               WHERE db_slug=? AND user_id=? AND used_at='' AND expires_at>?""",
            (now_text, db_slug, int(stu["user_id"]), now_text),
        )
        pconn.execute(
            """INSERT INTO student_bind_invites(
                   code_hash, db_slug, user_id, username, local_student_id,
                   teacher_username, display_name, grade, school, profile_id,
                   expires_at, created_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                code_hash,
                db_slug,
                int(stu["user_id"]),
                str(stu["username"]),
                int(stu["id"]),
                str(user["username"]),
                str(stu["name"]),
                str(stu["grade"] or ""),
                str(stu["school"] or ""),
                int(existing["profile_id"]) if existing else None,
                expires_text,
                now_text,
            ),
        )
        pconn.commit()
    finally:
        pconn.close()

    return {
        "code": code,
        "expires_at": expires_text,
        "student_name": str(stu["name"]),
        "grade": str(stu["grade"] or ""),
        "school": str(stu["school"] or ""),
    }, ""


def _render_student_course_card(row, feedback_text: str = "") -> None:
    status = str(row["status"])
    state = "done" if status == "已上课" else "off" if status in ("请假", "取消", "调课") else "pending"
    tag = "一对一" if row["target_type"] == "一对一" else "班级课"
    chips = [f"<span class='chip'>{html.escape(tag)}</span>", f"<span class='chip {state}'>{html.escape(status)}</span>"]
    if row["subject"]:
        chips.append(f"<span class='chip'>{html.escape(str(row['subject']))}</span>")
    if row["location"]:
        chips.append(f"<span class='chip'>📍 {html.escape(str(row['location']))}</span>")
    if feedback_text:
        chips.append("<span class='chip done'>📝 已有课后点评</span>")
    with st.container(key=f"card_{state}_stu_{int(row['id'])}"):
        st.markdown(
            f"<div class='srow'><div class='stime'><b>{html.escape(str(row['start']))}</b>"
            f"<span>{html.escape(str(row['end']))}</span></div>"
            f"<div><div class='sname'>{html.escape(str(row['target_name']))}</div>"
            f"<div class='chips'>{''.join(chips)}</div></div></div>",
            unsafe_allow_html=True,
        )
        if feedback_text:
            st.caption(f"📝 **老师课后点评**：{feedback_text}")

def page_student_courses() -> None:
    user = current_user()
    if user is None or user["role"] != ROLE_STUDENT or not user.get("student_id"):
        st.error("学生账号未正确绑定，请联系老师")
        st.stop()
    df = _student_courses(int(user["student_id"]))
    today = str(date.today())
    upcoming_n = int((df["plan_date"] >= today).sum()) if not df.empty else 0
    done_n = int((df["status"] == "已上课").sum()) if not df.empty else 0
    ui_theme.page_hero(
        "ZHIFLOW · MY SCHEDULE",
        "我的课程",
        f"欢迎你，{user.get('student_name') or user['username']} · 课表安排与上课状态实时同步",
        badge=f"待上 {upcoming_n} 节 · 已完成 {done_n} 节",
    )
    if df.empty:
        st.info("暂时没有课程记录。")
        return
    m = st.columns(3)
    m[0].metric("即将上课", upcoming_n)
    m[1].metric("累计已上课", done_n)
    m[2].metric("全部课程记录", len(df))
    scope = st.segmented_control(
        "查看范围",
        ["即将上课", "历史课程", "全部"],
        default="即将上课",
        key="student_course_scope",
    )
    if scope == "即将上课":
        df = df[df["plan_date"] >= today]
    elif scope == "历史课程":
        df = df[df["plan_date"] < today]
    if df.empty:
        st.info("这个范围内没有课程。")
        return
    if scope == "历史课程":
        df = df.sort_values(["plan_date", "start"], ascending=False)
    fb_map = _published_feedback_map(int(user["student_id"]))
    last_day = None
    for _, row in df.iterrows():
        if row["plan_date"] != last_day:
            last_day = row["plan_date"]
            st.markdown(f"<div class='sdate'>{html.escape(str(last_day))}</div>", unsafe_allow_html=True)
        _render_student_course_card(row, fb_map.get(int(row["id"]), ""))

def _student_score_rows(student_id: int) -> pd.DataFrame:
    return query(
        """SELECT e.id AS exam_id, e.name AS exam_name, e.exam_date, e.subject, e.full_score,
                  COALESCE(e.school,'') AS school, COALESCE(e.grade,'') AS grade,
                  sc.id AS score_id, sc.score, sc.wrong_qs, sc.knowledge, sc.note,
                  COALESCE(sc.status,'') AS status,
                  sc.paper, sc.sheet, COALESCE(e.paper,'') AS exam_paper,
                  CASE
                      WHEN sc.id IS NULL THEN '未录入'
                      WHEN COALESCE(sc.status,'')<>'' THEN sc.status
                      WHEN sc.score IS NOT NULL THEN '已录入'
                      ELSE '未录入'
                  END AS display_status
           FROM exams e
           JOIN students s ON s.id=?
           LEFT JOIN scores sc ON sc.exam_id=e.id AND sc.student_id=s.id
           WHERE (
               (COALESCE(TRIM(e.school),'')<>'' OR COALESCE(TRIM(e.grade),'')<>'')
               AND (COALESCE(TRIM(e.school),'')='' OR TRIM(e.school)=TRIM(COALESCE(s.school,'')))
               AND (COALESCE(TRIM(e.grade),'')='' OR TRIM(e.grade)=TRIM(COALESCE(s.grade,'')))
           )
           OR (
               COALESCE(TRIM(e.school),'')='' AND COALESCE(TRIM(e.grade),'')=''
               AND (
                   (e.class_id IS NOT NULL AND e.class_id IN (
                       SELECT class_id FROM class_members WHERE student_id=?
                   ))
                   OR (e.class_id IS NULL AND sc.id IS NOT NULL)
               )
           )
           ORDER BY e.exam_date DESC, e.id DESC""",
        (int(student_id), int(student_id)),
    )


def page_student_scores() -> None:
    user = current_user()
    if user is None or user["role"] != ROLE_STUDENT or not user.get("student_id"):
        st.error("学生账号未正确绑定，请联系老师")
        st.stop()
    sid = int(user["student_id"])
    df = _student_score_rows(sid)
    ui_theme.page_hero(
        "ZHIFLOW · MY GRADES & PAPERS",
        "我的成绩与试卷档案",
        "自动汇总历次考试得分率、错题归因、薄弱知识点及原卷答题卡",
        badge=f"共 {len(df)} 场考试",
    )
    if df.empty:
        st.info("暂时没有可查看的考试记录。")
        return

    df["得分率%"] = (pd.to_numeric(df["score"], errors="coerce") / pd.to_numeric(df["full_score"], errors="coerce") * 100).round(1)
    valid_rates = df["得分率%"].dropna()
    if not valid_rates.empty:
        m = st.columns(3)
        m[0].metric("已出分考试", f"{len(valid_rates)} 场")
        m[1].metric("平均得分率", f"{valid_rates.mean():.1f}%")
        m[2].metric("最高得分率", f"{valid_rates.max():.1f}%")
    st.dataframe(
        df[["exam_date", "exam_name", "subject", "score", "full_score", "得分率%", "display_status"]].rename(
            columns={
                "exam_date": "日期",
                "exam_name": "考试名称",
                "subject": "科目",
                "score": "分数",
                "full_score": "满分",
                "display_status": "状态",
            }
        ),
        hide_index=True,
        use_container_width=True,
    )
    chart = df.dropna(subset=["得分率%"]).sort_values("exam_date")
    if len(chart) >= 2:
        st.line_chart(chart.set_index("exam_date")["得分率%"])

    st.subheader("考试详情")
    for _, row in df.iterrows():
        has_score = pd.notna(row["score"])
        score_text = f"{float(row['score']):g}" if has_score else "—"
        full_text = "—" if pd.isna(row["full_score"]) else f"{float(row['full_score']):g}"
        status_text = str(row["display_status"])
        summary = f"{score_text}/{full_text}" if has_score or status_text == "缺考" else status_text
        with st.expander(f"{row['exam_date']}　{row['exam_name']}　{summary}"):
            st.write(f"**科目：** {row['subject'] or '—'}")
            st.write(f"**状态：** {status_text}")
            if has_score:
                st.write(f"**分数：** {score_text}/{full_text}")
            if pd.notna(row["score_id"]):
                st.write(f"**错题：** {row['wrong_qs'] or '—'}")
                st.write(f"**薄弱知识点：** {row['knowledge'] or '—'}")
            else:
                st.caption("成绩和试卷分析还没有录入，老师录入后刷新页面就能看到。")
            note = str(row.get("note") or "").strip()
            if note:
                st.markdown("**试卷分析**")
                st.markdown(note)
            # 优先显示这场考试的共用（学校）试卷；老数据没有共用试卷时才回退到个人试卷
            paper = str(row.get("exam_paper") or "").strip() or str(row.get("paper") or "").strip()
            if paper:
                st.markdown("**试卷**")
                _show_media(
                    paper,
                    "试卷",
                    student_id=sid,
                    exam_id=int(row["exam_id"]),
                    shared=bool(str(row.get("exam_paper") or "").strip()),
                    column="paper",
                )
            if str(row.get("sheet") or "").strip():
                st.markdown("**我的答题卡**")
                _show_media(
                    row.get("sheet"),
                    "答题卡",
                    student_id=sid,
                    exam_id=int(row["exam_id"]),
                    column="sheet",
                )
