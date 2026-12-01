from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from unittest.mock import patch

from miniapp_api import server as miniapp_server
from miniapp_api.server import APIContext, AppService, create_server, hash_password


FEE_RELATED_KEYS = {
    "amount",
    "default_lesson_fee",
    "fee",
    "lesson_charge",
    "paid_amount",
    "price",
    "unpaid_amount",
}


def find_fee_related_key_paths(value, path="$"):
    matches = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if str(key).lower() in FEE_RELATED_KEYS:
                matches.append(child_path)
            matches.extend(find_fee_related_key_paths(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            matches.extend(find_fee_related_key_paths(child, f"{path}[{index}]"))
    return matches


class MiniAppAPITest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "scores.db"
        self.platform_db = self.root / "platform.db"
        self.platform_teacher_db = (
            self.root / "teachers" / "platform" / "scores.db"
        )
        self.roster_path = self.root / "teachers.json"
        self.photos = self.root / "photos"
        self.photos.mkdir()
        self._create_database()
        self._create_review_database()
        self._create_platform_teacher_database()
        self._create_platform_database()
        self._write_roster()
        self.server = create_server(
            self.db,
            "127.0.0.1",
            0,
            b"test-secret",
            platform_db_path=self.platform_db,
            roster_path=self.roster_path,
            data_root=self.root,
            wechat_appid="wx-test-appid",
            wechat_appsecret="test-appsecret",
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.temp.cleanup()

    def _create_database(self) -> None:
        today = str(date.today())
        conn = sqlite3.connect(self.db)
        conn.executescript(
            """
            CREATE TABLE users(
                id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL, role TEXT NOT NULL,
                org_id INTEGER, student_id INTEGER,
                active INTEGER NOT NULL DEFAULT 1,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT '', last_login TEXT DEFAULT '',
                note TEXT DEFAULT ''
            );
            CREATE TABLE students(
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, class_name TEXT DEFAULT '',
                grade TEXT DEFAULT '', school TEXT DEFAULT '', contact TEXT DEFAULT '',
                status TEXT DEFAULT '在读', note TEXT DEFAULT ''
            );
            CREATE TABLE classes(
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, grade TEXT DEFAULT '',
                subject TEXT DEFAULT '', total_hours REAL DEFAULT 0,
                note TEXT DEFAULT '', kind TEXT DEFAULT '班课'
            );
            CREATE TABLE class_members(
                class_id INTEGER NOT NULL, student_id INTEGER NOT NULL,
                UNIQUE(class_id, student_id)
            );
            CREATE TABLE one_to_one_students(
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, grade TEXT DEFAULT '',
                subject TEXT DEFAULT '', total_hours REAL DEFAULT 0,
                status TEXT DEFAULT '在读', contact TEXT DEFAULT '', note TEXT DEFAULT '',
                student_id INTEGER
            );
            CREATE TABLE teaching_locations(
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, active INTEGER DEFAULT 1,
                note TEXT DEFAULT '', created_at TEXT DEFAULT ''
            );
            CREATE TABLE plans(
                id INTEGER PRIMARY KEY, class_id INTEGER, student_id INTEGER,
                target_type TEXT DEFAULT '', plan_date TEXT, start TEXT, end TEXT,
                subject TEXT DEFAULT '', location TEXT DEFAULT '', location_id INTEGER,
                status TEXT DEFAULT '待上课', note TEXT DEFAULT '', moved_from INTEGER,
                completed_at TEXT DEFAULT '', updated_at TEXT DEFAULT ''
            );
            CREATE TABLE lessons(
                id INTEGER PRIMARY KEY, class_id INTEGER, student_id INTEGER,
                lesson_date TEXT, start TEXT DEFAULT '', end TEXT DEFAULT '',
                hours REAL DEFAULT 0, content TEXT DEFAULT '', mastery TEXT DEFAULT '',
                homework TEXT DEFAULT '', note TEXT DEFAULT '', plan_id INTEGER,
                target_type TEXT DEFAULT '', subject TEXT DEFAULT '',
                location TEXT DEFAULT '', location_id INTEGER
            );
            CREATE TABLE exams(
                id INTEGER PRIMARY KEY, name TEXT NOT NULL, exam_date TEXT,
                subject TEXT, full_score REAL DEFAULT 100, class_id INTEGER,
                category TEXT DEFAULT '', school TEXT DEFAULT '', grade TEXT DEFAULT '',
                paper TEXT DEFAULT ''
            );
            CREATE TABLE exam_categories(
                id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
                sort INTEGER DEFAULT 0
            );
            CREATE TABLE scores(
                id INTEGER PRIMARY KEY, student_id INTEGER, exam_id INTEGER,
                score REAL, wrong_qs TEXT DEFAULT '', reasons TEXT DEFAULT '',
                knowledge TEXT DEFAULT '', paper TEXT DEFAULT '', sheet TEXT DEFAULT '',
                note TEXT DEFAULT '', status TEXT DEFAULT ''
            );
            CREATE TABLE hour_transactions(
                id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL,
                transaction_type TEXT NOT NULL, hours_delta REAL NOT NULL,
                occurred_at TEXT NOT NULL, note TEXT DEFAULT '',
                created_at TEXT DEFAULT '', created_by INTEGER
            );
            CREATE TABLE location_settlements(
                id INTEGER PRIMARY KEY, settlement_month TEXT NOT NULL,
                location_id INTEGER NOT NULL, class_count INTEGER DEFAULT 0,
                one_count INTEGER DEFAULT 0, settled_at TEXT DEFAULT '',
                note TEXT DEFAULT '', UNIQUE(settlement_month, location_id)
            );
            CREATE TABLE user_login_attempts(
                id INTEGER PRIMARY KEY,
                username TEXT COLLATE NOCASE NOT NULL,
                attempted_at REAL NOT NULL,
                success INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE guardian_consent_records(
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
            """
        )
        conn.executemany(
            """INSERT INTO users(
                   id, username, password_hash, role, org_id, student_id,
                   active, must_change_password, created_at, last_login, note
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    1, "teacher", hash_password("teacher-pass"), "teacher",
                    1, None, 1, 0, "", "", "",
                ),
                (
                    2, "student_a", hash_password("student-pass"), "student",
                    1, 10, 1, 0, "", "", "",
                ),
                (
                    3, "student_b", hash_password("student-pass"), "student",
                    1, 11, 1, 0, "", "", "",
                ),
                (
                    4, "disabled", hash_password("disabled-pass"), "student",
                    1, 11, 0, 0, "", "", "",
                ),
                (
                    5, "platform_admin", hash_password("platform-pass"), "teacher",
                    None, None, 1, 0, "", "", "",
                ),
            ],
        )
        conn.executemany(
            "INSERT INTO students VALUES(?,?,?,?,?,?,?,?)",
            [
                (10, "甲同学", "", "初三", "第一中学", "", "在读", ""),
                (11, "乙同学", "", "初三", "第一中学", "", "在读", ""),
                (12, "丙同学", "", "初二", "第三中学", "", "在读", ""),
            ],
        )
        conn.execute(
            "INSERT INTO classes VALUES(?,?,?,?,?,?,?)",
            (20, "初三数学班", "初三", "数学", 0, "", "班课"),
        )
        conn.execute("INSERT INTO class_members VALUES(?,?)", (20, 10))
        conn.executemany(
            "INSERT INTO one_to_one_students VALUES(?,?,?,?,?,?,?,?,?)",
            [
                (30, "甲同学", "初三", "数学", 10, "在读", "", "", 10),
                (31, "乙同学", "初三", "英语", 8, "在读", "", "", 11),
            ],
        )
        conn.execute(
            "INSERT INTO teaching_locations VALUES(?,?,?,?,?)",
            (1, "高新", 1, "", ""),
        )
        conn.executemany(
            """INSERT INTO plans
               (id, class_id, student_id, target_type, plan_date, start, end,
                subject, location, location_id, status, note, completed_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (1, 20, None, "班级", today, "09:00", "10:30", "数学", "高新", 1, "待上课", "", "", ""),
                (2, None, 30, "一对一", today, "11:00", "12:00", "数学", "高新", 1, "待上课", "", "", ""),
                (3, None, 31, "一对一", today, "13:00", "14:00", "英语", "高新", 1, "待上课", "", "", ""),
            ],
        )
        conn.execute(
            """INSERT INTO exams
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (40, "十月月考", today, "数学", 120, None, "月考", "第一中学", "初三", "shared.jpg"),
        )
        conn.execute(
            """INSERT INTO exams
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (41, "外校月考", today, "数学", 120, None, "月考", "第二中学", "初三", "other-school.jpg"),
        )
        conn.executemany(
            "INSERT INTO exam_categories(id, name, sort) VALUES(?,?,?)",
            [(1, "月考", 1), (2, "期中", 2), (3, "期末", 3)],
        )
        conn.executemany(
            """INSERT INTO scores
               (id, student_id, exam_id, score, wrong_qs, reasons, knowledge,
                paper, sheet, note, status)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (50, 10, 40, 98, "8,12", "审题", "函数", "", "student-a.jpg", "分析甲", "已录入"),
                (51, 11, 40, 77, "3", "计算", "方程", "", "student-b.jpg", "分析乙", "已录入"),
            ],
        )
        conn.commit()
        conn.close()
        (self.photos / "shared.jpg").write_bytes(b"shared-paper")
        (self.photos / "other-school.jpg").write_bytes(b"other-school-paper")
        (self.photos / "student-a.jpg").write_bytes(b"student-a-sheet")
        (self.photos / "student-b.jpg").write_bytes(b"student-b-sheet")

    def _create_review_database(self) -> None:
        path = self.root / "teachers" / "review" / "scores.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.db, path)
        conn = sqlite3.connect(path)
        try:
            conn.execute("DELETE FROM users")
            conn.executemany(
                """INSERT INTO users(
                       id, username, password_hash, role, org_id, student_id,
                       active, must_change_password, created_at, last_login, note
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                [
                    (
                        101,
                        "review_teacher",
                        hash_password("review-teacher-pass"),
                        "teacher",
                        1,
                        None,
                        1,
                        0,
                        "",
                        "",
                        "",
                    ),
                    (
                        102,
                        "review_student",
                        hash_password("review-student-pass"),
                        "student",
                        1,
                        10,
                        1,
                        0,
                        "",
                        "",
                        "",
                    ),
                ],
            )
            conn.commit()
        finally:
            conn.close()

    def _create_platform_teacher_database(self) -> None:
        self.platform_teacher_db.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.platform_teacher_db)
        conn.executescript(
            """
            CREATE TABLE users(
                id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL, role TEXT NOT NULL,
                org_id INTEGER, student_id INTEGER,
                active INTEGER NOT NULL DEFAULT 1,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                created_at TEXT DEFAULT '', last_login TEXT DEFAULT '',
                note TEXT DEFAULT ''
            );
            """
        )
        conn.execute(
            """INSERT INTO users(
                   id, username, password_hash, role, org_id, student_id,
                   active, must_change_password, created_at, last_login, note
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (
                5,
                "platform_admin",
                hash_password("platform-pass"),
                "teacher",
                None,
                None,
                1,
                0,
                "",
                "",
                "",
            ),
        )
        conn.commit()
        conn.close()

    def _create_platform_database(self) -> None:
        conn = sqlite3.connect(self.platform_db)
        conn.executescript(
            """
            CREATE TABLE teacher_notice_consents(
                username TEXT NOT NULL COLLATE NOCASE,
                version TEXT NOT NULL,
                accepted_at TEXT NOT NULL,
                PRIMARY KEY(username, version)
            );
            CREATE TABLE audit_logs(
                id INTEGER PRIMARY KEY,
                at TEXT NOT NULL,
                actor_user_id INTEGER,
                actor_role TEXT NOT NULL DEFAULT '',
                org_id INTEGER,
                action TEXT NOT NULL,
                target_type TEXT NOT NULL DEFAULT '',
                target_id TEXT NOT NULL DEFAULT '',
                detail TEXT NOT NULL DEFAULT '',
                reason TEXT NOT NULL DEFAULT ''
            );
            CREATE TABLE student_profiles(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                display_name TEXT NOT NULL,
                grade TEXT NOT NULL DEFAULT '',
                school TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE guardian_wechat_links(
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
            """
        )
        conn.commit()
        conn.close()

    def _seed_demo_guardian_link(self) -> None:
        conn = sqlite3.connect(self.platform_db)
        conn.execute(
            """INSERT INTO student_profiles(
                   id, display_name, grade, school, status, created_at, updated_at
               ) VALUES(1,'甲同学','初三','第一中学','active','','')"""
        )
        conn.execute(
            """INSERT INTO guardian_wechat_links(
                   openid, unionid, profile_id, db_slug, user_id, username,
                   local_student_id, teacher_username, active, created_at,
                   last_login
               ) VALUES('demo-parent-openid','',1,'review',102,'review_student',10,
                        'review_teacher',1,'','')"""
        )
        conn.commit()
        conn.close()

    def _write_roster(self) -> None:
        roster = {
            "version": 1,
            "teachers": [
                {
                    "username": "teacher",
                    "slug": "default",
                    "active": True,
                    "is_admin": False,
                },
                {
                    "username": "platform_admin",
                    "slug": "platform",
                    "active": True,
                    "is_admin": True,
                },
                {
                    "username": "review_teacher",
                    "slug": "review",
                    "active": True,
                    "is_admin": False,
                    "review_mode": True,
                },
            ],
            "usernames": {
                "teacher": "default",
                "student_a": "default",
                "student_b": "default",
                "disabled": "default",
                "platform_admin": "platform",
                "review_teacher": "review",
                "review_student": "review",
            },
            "settings": {"teachers_can_create_students": True},
        }
        self.roster_path.write_text(
            json.dumps(roster, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _add_second_teacher(self) -> Path:
        db_path = self.root / "teachers" / "teacher_b" / "scores.db"
        db_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.db, db_path)
        conn = sqlite3.connect(db_path)
        try:
            conn.execute(
                """INSERT INTO users(
                       id, username, password_hash, role, org_id, student_id,
                       active, must_change_password, created_at, last_login, note
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    6,
                    "teacher_b",
                    hash_password("teacher-b-pass"),
                    "teacher",
                    1,
                    None,
                    1,
                    0,
                    "",
                    "",
                    "",
                ),
            )
            conn.execute(
                "UPDATE users SET username='student_a_b' WHERE id=2"
            )
            conn.commit()
        finally:
            conn.close()
        roster = json.loads(self.roster_path.read_text(encoding="utf-8"))
        roster["teachers"].append(
            {
                "username": "teacher_b",
                "slug": "teacher_b",
                "active": True,
                "is_admin": False,
            }
        )
        roster["usernames"]["teacher_b"] = "teacher_b"
        roster["usernames"]["student_a_b"] = "teacher_b"
        self.roster_path.write_text(
            json.dumps(roster, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return db_path

    def request(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        payload: dict | None = None,
        raw: bool = False,
    ):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if token:
            headers["Authorization"] = "Bearer " + token
        request = urllib.request.Request(
            self.base + path,
            data=data,
            headers=headers,
            method=method,
        )
        try:
            response = urllib.request.urlopen(request, timeout=5)
            body = response.read()
            if raw:
                return response.status, body, response.headers.get_content_type()
            return response.status, json.loads(body.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read()
            status = exc.code
            content_type = exc.headers.get_content_type()
            exc.close()
            if raw:
                return status, body, content_type
            return status, json.loads(body.decode("utf-8"))

    def login(self, username: str, password: str) -> str:
        status, body = self.request(
            "POST",
            "/api/auth/login",
            payload={"username": username, "password": password},
        )
        self.assertEqual(status, 200, body)
        return body["data"]["token"]

    def wechat_login(self, code: str = "test-code"):
        return self.request(
            "POST",
            "/api/auth/wechat",
            payload={"code": code},
        )

    def bind_wechat(
        self, bind_ticket: str, username: str, password: str
    ):
        return self.request(
            "POST",
            "/api/auth/wechat/bind",
            payload={
                "bind_ticket": bind_ticket,
                "username": username,
                "password": password,
            },
        )

    def create_guardian_invite(self, token: str, student_id: int):
        return self.request(
            "POST",
            f"/api/students/{int(student_id)}/guardian-invite",
            token=token,
        )

    def guardian_token(self, student_id: int, openid: str) -> str:
        teacher_token = self.login("teacher", "teacher-pass")
        status, invite = self.create_guardian_invite(teacher_token, student_id)
        self.assertEqual(status, 200, invite)
        bind_ticket = miniapp_server.issue_wechat_bind_ticket(
            openid, b"test-secret"
        )
        status, body = self.accept_guardian_invite(
            bind_ticket, invite["data"]["code"]
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(
            body["data"]["user"].get("login_method"), "wechat_guardian"
        )
        return body["data"]["token"]

    def complete_course(self, token: str, course_id: int) -> None:
        status, body = self.request(
            "POST", f"/api/courses/{int(course_id)}/complete", token=token
        )
        self.assertEqual(status, 200, body)

    def set_one_to_one_billing_mode(
        self, token: str, one_id: int, billing_mode: str
    ) -> dict:
        status, body = self.request("GET", "/api/targets", token=token)
        self.assertEqual(status, 200, body)
        item = next(
            row
            for row in body["data"]["one_to_one_students"]
            if int(row["id"]) == int(one_id)
        )
        status, body = self.request(
            "PUT",
            f"/api/one-to-one/{int(one_id)}",
            token=token,
            payload={
                "name": item["name"],
                "grade": item["grade"],
                "subject": item["subject"],
                "total_hours": item["initial_hours"],
                "billing_mode": billing_mode,
                "status": item["status"],
                "contact": item["contact"],
                "note": item["note"],
            },
        )
        self.assertEqual(status, 200, body)
        return body["data"]["one_to_one_student"]

    def preview_guardian_invite(self, bind_ticket: str, code: str):
        return self.request(
            "POST",
            "/api/auth/wechat/invite/preview",
            payload={"bind_ticket": bind_ticket, "code": code},
        )

    def accept_guardian_invite(
        self,
        bind_ticket: str,
        code: str,
        profile_id: int | None = None,
        create_new: bool = False,
    ):
        payload = {"bind_ticket": bind_ticket, "code": code}
        if profile_id is not None:
            payload["profile_id"] = int(profile_id)
        if create_new:
            payload["create_new"] = True
        return self.request(
            "POST",
            "/api/auth/wechat/invite/accept",
            payload=payload,
        )

    def select_wechat_account(self, select_ticket: str, choice_id: str):
        return self.request(
            "POST",
            "/api/auth/wechat/select",
            payload={
                "select_ticket": select_ticket,
                "choice_id": choice_id,
            },
        )

    def wechat_binding_count(self) -> int:
        conn = sqlite3.connect(self.platform_db)
        try:
            exists = conn.execute(
                """SELECT 1 FROM sqlite_master
                   WHERE type='table' AND name='wechat_bindings' LIMIT 1"""
            ).fetchone()
            if exists is None:
                return 0
            return int(
                conn.execute("SELECT COUNT(*) FROM wechat_bindings").fetchone()[0]
            )
        finally:
            conn.close()

    def upload(
        self,
        path: str,
        *,
        token: str,
        filename: str,
        content: bytes,
    ):
        boundary = "----MiniAppTestBoundary"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("ascii")
        request = urllib.request.Request(
            self.base + path,
            data=body,
            headers={
                "Authorization": "Bearer " + token,
                "Content-Type": f"multipart/form-data; boundary={boundary}",
            },
            method="POST",
        )
        try:
            response = urllib.request.urlopen(request, timeout=5)
            return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = json.loads(exc.read().decode("utf-8"))
            exc.close()
            return exc.code, body

    def test_health_and_login(self) -> None:
        status, body = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        token = self.login("teacher", "teacher-pass")
        self.assertTrue(token)
        status, body = self.request("GET", "/api/me", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["role"], "teacher")
        status, body = self.request(
            "POST",
            "/api/auth/login",
            payload={"username": "teacher", "password": "wrong"},
        )
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "invalid_credentials")
        status, body = self.request(
            "POST",
            "/api/auth/login",
            payload={"username": "disabled", "password": "disabled-pass"},
        )
        self.assertEqual(status, 401)

    def test_demo_login_uses_review_database_and_is_read_only(self) -> None:
        review_db = self.root / "teachers" / "review" / "scores.db"
        conn = sqlite3.connect(review_db)
        try:
            conn.execute(
                "UPDATE users SET last_login='' WHERE username='review_teacher'"
            )
            conn.commit()
        finally:
            conn.close()
        status, body = self.request(
            "POST",
            "/api/auth/demo",
            payload={"role": "teacher"},
        )
        self.assertEqual(status, 200, body)
        token = body["data"]["token"]
        user = body["data"]["user"]
        self.assertTrue(user["demo_mode"])
        self.assertEqual(user["username"], "review_teacher")
        status, body = self.request("GET", "/api/home", token=token)
        self.assertEqual(status, 200, body)
        status, body = self.request(
            "POST",
            "/api/courses",
            token=token,
            payload={
                "target_type": "班级",
                "target_id": 20,
                "plan_date": str(date.today()),
                "start": "18:00",
                "end": "19:00",
            },
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "demo_read_only")
        conn = sqlite3.connect(review_db)
        try:
            self.assertEqual(
                conn.execute(
                    "SELECT last_login FROM users WHERE username='review_teacher'"
                ).fetchone()[0],
                "",
            )
        finally:
            conn.close()
        conn = sqlite3.connect(self.platform_db)
        try:
            self.assertGreaterEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM audit_logs WHERE action='demo_login'"
                ).fetchone()[0],
                1,
            )
        finally:
            conn.close()

        self._seed_demo_guardian_link()
        status, body = self.request(
            "POST",
            "/api/auth/demo",
            payload={"role": "parent"},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["user"]["display_name"], "甲同学")
        self.assertTrue(body["data"]["user"]["demo_mode"])
        parent_token = body["data"]["token"]
        status, body = self.request("GET", "/api/home", token=parent_token)
        self.assertEqual(status, 200, body)
        self.assertGreater(len(body["data"]["courses"]), 0)
        self.assertGreater(len(body["data"]["recent_grades"]), 0)

    def test_demo_login_rate_limit_returns_429(self) -> None:
        with patch.object(miniapp_server, "DEMO_RATE_MAX_REQUESTS", 2):
            for _ in range(2):
                status, body = self.request(
                    "POST",
                    "/api/auth/demo",
                    payload={"role": "teacher"},
                )
                self.assertEqual(status, 200, body)
            status, body = self.request(
                "POST",
                "/api/auth/demo",
                payload={"role": "parent"},
            )
        self.assertEqual(status, 429, body)
        self.assertEqual(body["error"]["code"], "demo_rate_limited")

    def test_demo_token_cannot_be_repointed_to_real_teacher_database(self) -> None:
        forged = miniapp_server.issue_token(
            {
                "id": 1,
                "username": "teacher",
                "role": "teacher",
                "student_id": None,
                "demo_mode": True,
            },
            b"test-secret",
        )
        status, body = self.request("GET", "/api/home", token=forged)
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "invalid_demo_session")

    def test_low_hours_boundary_parent_isolation_and_class_not_counted(self) -> None:
        conn = sqlite3.connect(self.db)
        try:
            conn.executemany(
                "UPDATE one_to_one_students SET total_hours=? WHERE id=?",
                [(3, 30), (4, 31)],
            )
            conn.execute("INSERT OR IGNORE INTO class_members VALUES(20, 12)")
            conn.commit()
        finally:
            conn.close()
        teacher = self.login("teacher", "teacher-pass")
        status, body = self.request("GET", "/api/home", token=teacher)
        self.assertEqual(status, 200, body)
        self.assertEqual([item["id"] for item in body["data"]["low_hours"]], [30])

        parent_a = self.guardian_token(10, "openid-low-hours-a")
        status, body = self.request("GET", "/api/home", token=parent_a)
        self.assertEqual(status, 200, body)
        self.assertEqual([item["id"] for item in body["data"]["low_hours"]], [30])
        self.assertFalse(
            any(item.get("target_type") == "班级" for item in body["data"]["low_hours"])
        )

        conn = sqlite3.connect(self.db)
        try:
            conn.executemany(
                "UPDATE one_to_one_students SET total_hours=? WHERE id=?",
                [(4, 30), (3, 31)],
            )
            conn.commit()
        finally:
            conn.close()
        status, body = self.request("GET", "/api/home", token=parent_a)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["low_hours"], [])
        parent_b = self.guardian_token(11, "openid-low-hours-b")
        status, body = self.request("GET", "/api/home", token=parent_b)
        self.assertEqual(status, 200, body)
        self.assertEqual([item["id"] for item in body["data"]["low_hours"]], [31])

    def test_semester_report_is_student_scoped_and_platform_admin_forbidden(self) -> None:
        student_a = self.login("student_a", "student-pass")
        student_b = self.login("student_b", "student-pass")
        status, body = self.request(
            "GET", "/api/students/10/semester-report", token=student_a
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["student"]["id"], 10)
        status, body = self.request(
            "GET", "/api/students/11/semester-report", token=student_a
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "student_forbidden")
        status, body = self.request(
            "GET", "/api/students/11/semester-report", token=student_b
        )
        self.assertEqual(status, 200, body)
        platform_admin = self.login("platform_admin", "platform-pass")
        status, body = self.request(
            "GET", "/api/students/10/semester-report", token=platform_admin
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "platform_admin_forbidden")

    def test_semester_report_includes_published_teacher_feedback(self) -> None:
        teacher = self.login("teacher", "teacher-pass")
        self.complete_course(teacher, 1)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=teacher,
            payload={
                "content": "报告中的老师点评内容",
                "status": "published",
            },
        )
        self.assertEqual(status, 200, body)
        guardian = self.guardian_token(10, "openid-report-feedback")
        status, body = self.request(
            "GET",
            "/api/students/10/semester-report",
            token=guardian,
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(
            body["data"]["feedback"][0]["content"],
            "报告中的老师点评内容",
        )

    def test_storage_quota_boundary_and_teacher_isolation(self) -> None:
        teacher_b_db = self._add_second_teacher()
        teacher_b_photos = teacher_b_db.parent / "photos"
        teacher_b = self.login("teacher_b", "teacher-b-pass")
        with patch.object(miniapp_server, "MAX_TEACHER_STORAGE_BYTES", 10):
            status, body = self.upload(
                "/api/uploads?kind=paper&exam_id=40",
                token=teacher_b,
                filename="ten.pdf",
                content=b"0123456789",
            )
            self.assertEqual(status, 200, body)
            self.assertEqual(body["data"]["storage"]["used_bytes"], 10)
            self.assertEqual(body["data"]["storage"]["remaining_bytes"], 0)
            status, body = self.upload(
                "/api/uploads?kind=paper&exam_id=40",
                token=teacher_b,
                filename="one.pdf",
                content=b"x",
            )
            self.assertEqual(status, 413, body)
            self.assertEqual(body["error"]["code"], "storage_quota_exceeded")
        self.assertEqual(
            len([path for path in teacher_b_photos.iterdir() if path.is_file()]),
            1,
        )
        self.assertEqual(
            len([path for path in self.photos.iterdir() if path.is_file()]),
            4,
        )

    def test_wechat_login_requires_server_configuration(self) -> None:
        service = AppService(
            APIContext(
                db_path=self.db,
                token_secret=b"test-secret",
                data_root=self.root,
                platform_db_path=self.platform_db,
                roster_path=self.roster_path,
            )
        )
        with self.assertRaises(miniapp_server.APIError) as caught:
            service.wechat_login("test-code")
        self.assertEqual(caught.exception.status, 503)
        self.assertEqual(caught.exception.code, "wechat_not_configured")

    def test_wechat_first_login_returns_bind_ticket(self) -> None:
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-first", "unionid": ""},
        ):
            status, body = self.wechat_login()
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["bind_required"])
        self.assertTrue(body["data"]["bind_ticket"])
        self.assertEqual(self.wechat_binding_count(), 0)

    def test_wechat_wrong_password_does_not_create_binding(self) -> None:
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-wrong-password", "unionid": ""},
        ):
            status, body = self.wechat_login()
            self.assertEqual(status, 200, body)
            status, body = self.bind_wechat(
                body["data"]["bind_ticket"],
                "student_a",
                "wrong-password",
            )
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "invalid_credentials")
        self.assertEqual(self.wechat_binding_count(), 0)

    def test_wechat_bind_then_login_without_password(self) -> None:
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-bound", "unionid": ""},
        ):
            status, body = self.wechat_login()
            self.assertEqual(status, 200, body)
            status, body = self.bind_wechat(
                body["data"]["bind_ticket"],
                "student_a",
                "student-pass",
            )
            self.assertEqual(status, 200, body)
            self.assertTrue(body["data"]["token"])
            self.assertEqual(body["data"]["user"]["username"], "student_a")

            status, body = self.wechat_login()
        self.assertEqual(status, 200, body)
        self.assertNotIn("bind_required", body["data"])
        self.assertTrue(body["data"]["token"])
        self.assertEqual(body["data"]["user"]["username"], "student_a")
        self.assertEqual(self.wechat_binding_count(), 1)

    def test_teacher_can_bind_wechat(self) -> None:
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-teacher", "unionid": ""},
        ):
            status, body = self.wechat_login()
            self.assertEqual(status, 200, body)
            status, body = self.bind_wechat(
                body["data"]["bind_ticket"],
                "teacher",
                "teacher-pass",
            )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["user"]["role"], "teacher")
        self.assertEqual(body["data"]["user"]["username"], "teacher")

    def test_wechat_cannot_bind_two_accounts(self) -> None:
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-two-accounts", "unionid": ""},
        ):
            status, body = self.wechat_login()
            self.assertEqual(status, 200, body)
            status, body = self.bind_wechat(
                body["data"]["bind_ticket"],
                "student_a",
                "student-pass",
            )
            self.assertEqual(status, 200, body)

        second_ticket = miniapp_server.issue_wechat_bind_ticket(
            "openid-two-accounts", b"test-secret"
        )
        status, body = self.bind_wechat(
            second_ticket, "student_b", "student-pass"
        )
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error"]["code"], "wechat_already_bound")
        self.assertEqual(self.wechat_binding_count(), 1)

    def test_account_cannot_bind_two_wechat_identities(self) -> None:
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-one", "unionid": ""},
        ):
            status, body = self.wechat_login()
            self.assertEqual(status, 200, body)
            status, body = self.bind_wechat(
                body["data"]["bind_ticket"],
                "student_a",
                "student-pass",
            )
            self.assertEqual(status, 200, body)

        second_ticket = miniapp_server.issue_wechat_bind_ticket(
            "openid-two", b"test-secret"
        )
        status, body = self.bind_wechat(
            second_ticket, "student_a", "student-pass"
        )
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error"]["code"], "account_already_bound")
        self.assertEqual(self.wechat_binding_count(), 1)

    def test_forged_and_expired_wechat_bind_tickets_are_rejected(self) -> None:
        status, body = self.bind_wechat(
            "forged-ticket", "student_a", "student-pass"
        )
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "wechat_bind_expired")

        ticket = miniapp_server.issue_wechat_bind_ticket(
            "openid-expired", b"test-secret"
        )
        future = time.time() + miniapp_server.WECHAT_BIND_TTL_SECONDS + 5
        with patch("miniapp_api.server.time.time", return_value=future):
            status, body = self.bind_wechat(
                ticket, "student_a", "student-pass"
            )
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "wechat_bind_expired")
        self.assertEqual(self.wechat_binding_count(), 0)

    def test_disabled_bound_account_cannot_wechat_login(self) -> None:
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-disabled", "unionid": ""},
        ):
            status, body = self.wechat_login()
            self.assertEqual(status, 200, body)
            status, body = self.bind_wechat(
                body["data"]["bind_ticket"],
                "student_a",
                "student-pass",
            )
            self.assertEqual(status, 200, body)

        conn = sqlite3.connect(self.db)
        try:
            conn.execute("UPDATE users SET active=0 WHERE username='student_a'")
            conn.commit()
        finally:
            conn.close()

        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-disabled", "unionid": ""},
        ):
            status, body = self.wechat_login()
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "inactive_user")

    def test_platform_admin_cannot_bind_wechat(self) -> None:
        ticket = miniapp_server.issue_wechat_bind_ticket(
            "openid-platform", b"test-secret"
        )
        status, body = self.bind_wechat(
            ticket, "platform_admin", "platform-pass"
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "platform_admin_forbidden")
        self.assertEqual(self.wechat_binding_count(), 0)

    def test_guardian_invite_binds_parent_and_hides_openid(self) -> None:
        teacher_token = self.login("teacher", "teacher-pass")
        status, body = self.create_guardian_invite(teacher_token, 10)
        self.assertEqual(status, 200, body)
        code = body["data"]["code"]
        self.assertNotIn("openid", json.dumps(body, ensure_ascii=False).lower())

        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-guardian-one", "unionid": ""},
        ):
            status, body = self.wechat_login()
        self.assertEqual(status, 200, body)
        bind_ticket = body["data"]["bind_ticket"]

        status, body = self.preview_guardian_invite(bind_ticket, code)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["student_name"], "甲同学")
        self.assertEqual(body["data"]["teacher_name"], "teacher")
        self.assertFalse(body["data"]["requires_profile_choice"])

        status, body = self.accept_guardian_invite(bind_ticket, code)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["token"])
        self.assertEqual(body["data"]["user"]["username"], "student_a")
        self.assertEqual(body["data"]["user"]["display_name"], "甲同学")
        self.assertEqual(body["data"]["user"]["teacher_username"], "teacher")
        self.assertEqual(
            body["data"]["user"]["login_method"], "wechat_guardian"
        )
        status, me = self.request(
            "GET", "/api/me", token=body["data"]["token"]
        )
        self.assertEqual(status, 200, me)
        self.assertEqual(me["data"]["login_method"], "wechat_guardian")

        status, body = self.request(
            "GET", "/api/students/10", token=teacher_token
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["guardian"]["bound"])
        self.assertEqual(body["data"]["guardian"]["guardian_count"], 1)
        self.assertNotIn(
            "openid-guardian-one",
            json.dumps(body, ensure_ascii=False).lower(),
        )

    def test_one_parent_can_bind_multiple_children_and_select(self) -> None:
        teacher_token = self.login("teacher", "teacher-pass")
        status, first = self.create_guardian_invite(teacher_token, 10)
        self.assertEqual(status, 200, first)
        status, second = self.create_guardian_invite(teacher_token, 11)
        self.assertEqual(status, 200, second)
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-two-children", "unionid": ""},
        ):
            status, body = self.wechat_login()
        self.assertEqual(status, 200, body)
        bind_ticket = body["data"]["bind_ticket"]

        status, body = self.accept_guardian_invite(
            bind_ticket, first["data"]["code"]
        )
        self.assertEqual(status, 200, body)
        status, preview = self.preview_guardian_invite(
            bind_ticket, second["data"]["code"]
        )
        self.assertEqual(status, 200, preview)
        self.assertTrue(preview["data"]["can_create_new"])
        status, body = self.accept_guardian_invite(
            bind_ticket, second["data"]["code"], create_new=True
        )
        self.assertEqual(status, 200, body)

        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-two-children", "unionid": ""},
        ):
            status, body = self.wechat_login()
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["select_required"])
        self.assertEqual(len(body["data"]["choices"]), 2)
        choice = body["data"]["choices"][1]
        status, selected = self.select_wechat_account(
            body["data"]["select_ticket"], choice["id"]
        )
        self.assertEqual(status, 200, selected)
        self.assertEqual(
            selected["data"]["user"]["display_name"], choice["title"]
        )

    def test_second_teacher_links_to_same_child_profile(self) -> None:
        self._add_second_teacher()
        teacher_a_token = self.login("teacher", "teacher-pass")
        teacher_b_token = self.login("teacher_b", "teacher-b-pass")
        status, invite_a = self.create_guardian_invite(teacher_a_token, 10)
        self.assertEqual(status, 200, invite_a)
        status, invite_b = self.create_guardian_invite(teacher_b_token, 10)
        self.assertEqual(status, 200, invite_b)

        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-same-child", "unionid": ""},
        ):
            status, body = self.wechat_login()
        self.assertEqual(status, 200, body)
        bind_ticket = body["data"]["bind_ticket"]
        status, body = self.accept_guardian_invite(
            bind_ticket, invite_a["data"]["code"]
        )
        self.assertEqual(status, 200, body)
        status, preview = self.preview_guardian_invite(
            bind_ticket, invite_b["data"]["code"]
        )
        self.assertEqual(status, 200, preview)
        self.assertTrue(preview["data"]["requires_profile_choice"])
        profile_id = preview["data"]["profiles"][0]["id"]
        status, body = self.accept_guardian_invite(
            bind_ticket, invite_b["data"]["code"], profile_id=profile_id
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["user"]["username"], "student_a_b")
        self.assertEqual(body["data"]["user"]["teacher_username"], "teacher_b")

        conn = sqlite3.connect(self.platform_db)
        try:
            profile_count = conn.execute(
                "SELECT COUNT(*) FROM student_profiles"
            ).fetchone()[0]
            link_count = conn.execute(
                "SELECT COUNT(*) FROM guardian_wechat_links"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(profile_count, 1)
        self.assertEqual(link_count, 2)

    def test_guardian_invite_requires_existing_student_account(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, body = self.create_guardian_invite(token, 12)
        self.assertEqual(status, 409, body)
        self.assertEqual(
            body["error"]["code"], "student_account_required"
        )

    def test_review_fixes_grade_promotion_same_name_and_auto_invite(self) -> None:
        token = self.login("teacher", "teacher-pass")
        # 1. 即使后台关闭了 teachers_can_create_students，一键生成家长绑定码传 auto_create_account=True 也能成功
        roster = json.loads(self.roster_path.read_text(encoding="utf-8"))
        roster["settings"] = {"teachers_can_create_students": False}
        self.roster_path.write_text(
            json.dumps(roster, ensure_ascii=False), encoding="utf-8"
        )
        status, invite_body = self.request(
            "POST",
            "/api/students/12/guardian-invite",
            token=token,
            payload={"auto_create_account": True},
        )
        self.assertEqual(status, 200, invite_body)
        self.assertTrue(invite_body["data"]["code"])

        # 2. 不同学校的同名学生（如 实验中学 张子轩 与 一中 张子轩）不会互相覆盖
        status, res_a = self.request(
            "POST",
            "/api/students",
            token=token,
            payload={"names": "张子轩", "school": "实验中学", "grade": "初二"},
        )
        self.assertEqual(status, 200, res_a)
        self.assertEqual(res_a["data"]["added"], 1)

        status, res_b = self.request(
            "POST",
            "/api/students",
            token=token,
            payload={"names": "张子轩", "school": "一中", "grade": "初二"},
        )
        self.assertEqual(status, 200, res_b)
        self.assertEqual(res_b["data"]["added"], 1)
        self.assertNotEqual(
            res_a["data"]["student_ids"], res_b["data"]["student_ids"]
        )

        # 3. 服务端学年自动升年级（幂等且在初三封顶）
        stu_a_id = res_a["data"]["student_ids"][0]
        stu_b_id = res_b["data"]["student_ids"][0]
        prev_year = miniapp_server._current_academic_year() - 1
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                "UPDATE students SET grade='初二', grade_academic_year=? WHERE id=?",
                (prev_year, stu_a_id),
            )
            conn.execute(
                "UPDATE students SET grade='初三', grade_academic_year=? WHERE id=?",
                (prev_year, stu_b_id),
            )
            conn.commit()
        finally:
            conn.close()

        status, list_one = self.request("GET", "/api/students", token=token)
        self.assertEqual(status, 200, list_one)
        self.assertEqual(list_one["data"]["promoted_count"], 1)
        items_map = {item["id"]: item for item in list_one["data"]["items"]}
        self.assertEqual(items_map[stu_a_id]["grade"], "初三")
        self.assertEqual(items_map[stu_b_id]["grade"], "初三")

        # 再次请求（模拟老师在第二台手机打开），不会重复升级
        status, list_two = self.request("GET", "/api/students", token=token)
        self.assertEqual(status, 200, list_two)
        self.assertEqual(list_two["data"]["promoted_count"], 0)

    def test_high_school_grade_promotion_caps_at_senior_three_independently(self) -> None:
        # 1. 纯函数校验：初三独立封顶，高一→高二→高三，到高三后不再变化
        self.assertEqual(miniapp_server._promote_grade_label("初二", 1), "初三")
        self.assertEqual(miniapp_server._promote_grade_label("初二", 3), "初三")
        self.assertEqual(miniapp_server._promote_grade_label("初三", 1), "初三")
        self.assertEqual(miniapp_server._promote_grade_label("高一", 1), "高二")
        self.assertEqual(miniapp_server._promote_grade_label("高一", 2), "高三")
        self.assertEqual(miniapp_server._promote_grade_label("高一", 5), "高三")
        self.assertEqual(miniapp_server._promote_grade_label("高二", 1), "高三")
        self.assertEqual(miniapp_server._promote_grade_label("高三", 1), "高三")
        self.assertEqual(miniapp_server._promote_grade_label("高中一年级", 1), "高二")
        self.assertEqual(miniapp_server._promote_grade_label("十二年级", 1), "高三")

        # 2. 端到端校验：GET /api/students 跨学年同步
        token = self.login("teacher", "teacher-pass")
        created_ids: dict[str, int] = {}
        for name, grade in (
            ("高一在读生", "高一"),
            ("高二在读生", "高二"),
            ("高三在读生", "高三"),
            ("初三毕业生", "初三"),
            ("高一停课生", "高一"),
        ):
            status, res = self.request(
                "POST",
                "/api/students",
                token=token,
                payload={"names": name, "school": "实验高中", "grade": grade},
            )
            self.assertEqual(status, 200, res)
            created_ids[name] = res["data"]["student_ids"][0]

        prev_year = miniapp_server._current_academic_year() - 1
        conn = sqlite3.connect(self.db)
        try:
            for sid in created_ids.values():
                conn.execute(
                    "UPDATE students SET grade_academic_year=? WHERE id=?",
                    (prev_year, sid),
                )
            conn.execute(
                "UPDATE students SET status='停课' WHERE id=?",
                (created_ids["高一停课生"],),
            )
            conn.commit()
        finally:
            conn.close()

        status, list_one = self.request("GET", "/api/students", token=token)
        self.assertEqual(status, 200, list_one)
        # 只有「高一在读生→高二」和「高二在读生→高三」升级；高三、初三、停课生不变
        self.assertEqual(list_one["data"]["promoted_count"], 2)
        items_map = {item["id"]: item for item in list_one["data"]["items"]}
        self.assertEqual(items_map[created_ids["高一在读生"]]["grade"], "高二")
        self.assertEqual(items_map[created_ids["高二在读生"]]["grade"], "高三")
        self.assertEqual(items_map[created_ids["高三在读生"]]["grade"], "高三")
        self.assertEqual(items_map[created_ids["初三毕业生"]]["grade"], "初三")
        self.assertEqual(items_map[created_ids["高一停课生"]]["grade"], "高一")

        # 再跨一年：高二→高三，高三依旧保持高三不变
        conn = sqlite3.connect(self.db)
        try:
            for sid in created_ids.values():
                conn.execute(
                    "UPDATE students SET grade_academic_year=? WHERE id=?",
                    (prev_year, sid),
                )
            conn.commit()
        finally:
            conn.close()

        status, list_two = self.request("GET", "/api/students", token=token)
        self.assertEqual(status, 200, list_two)
        self.assertEqual(list_two["data"]["promoted_count"], 1)
        items_map = {item["id"]: item for item in list_two["data"]["items"]}
        self.assertEqual(items_map[created_ids["高一在读生"]]["grade"], "高三")
        self.assertEqual(items_map[created_ids["高二在读生"]]["grade"], "高三")
        self.assertEqual(items_map[created_ids["高三在读生"]]["grade"], "高三")
        self.assertEqual(items_map[created_ids["初三毕业生"]]["grade"], "初三")

        # 幂等：同一年再次请求不再变动
        status, list_three = self.request("GET", "/api/students", token=token)
        self.assertEqual(status, 200, list_three)
        self.assertEqual(list_three["data"]["promoted_count"], 0)

    def test_suspending_student_removes_pending_one_to_one_but_keeps_done_and_class_plans(self) -> None:
        token = self.login("teacher", "teacher-pass")
        conn = sqlite3.connect(self.db)
        try:
            # 学生 10 既在班级 20，也有一对一记录；为其添加一节待上的一对一课、一节已上的一对一课、一节待上的班课
            o2o = conn.execute(
                "SELECT id FROM one_to_one_students WHERE student_id=10 LIMIT 1"
            ).fetchone()
            if o2o is None:
                cur = conn.execute(
                    "INSERT INTO one_to_one_students(name, grade, subject, total_hours, status, student_id) VALUES('学生甲','初二','数学',10,'在读',10)"
                )
                o2o_id = int(cur.lastrowid)
            else:
                o2o_id = int(o2o[0])
            conn.execute(
                "INSERT INTO plans(target_type, student_id, plan_date, start, end, subject, status) VALUES('一对一', ?, '2026-12-01', '18:00', '19:30', '数学', '待上课')",
                (o2o_id,),
            )
            conn.execute(
                "INSERT INTO plans(target_type, student_id, plan_date, start, end, subject, status) VALUES('一对一', ?, '2026-11-01', '18:00', '19:30', '数学', '已上课')",
                (o2o_id,),
            )
            conn.execute(
                "INSERT INTO plans(target_type, class_id, plan_date, start, end, subject, status) VALUES('班级', 20, '2026-12-02', '19:00', '20:30', '数学', '待上课')"
            )
            conn.commit()
        finally:
            conn.close()

        status, body = self.request(
            "PUT",
            "/api/students/10",
            token=token,
            payload={"name": "学生甲", "grade": "初二", "status": "停课"},
        )
        self.assertEqual(status, 200, body)

        conn = sqlite3.connect(self.db)
        try:
            pending_o2o = conn.execute(
                "SELECT COUNT(*) FROM plans WHERE target_type='一对一' AND student_id=? AND status='待上课'",
                (o2o_id,),
            ).fetchone()[0]
            done_o2o = conn.execute(
                "SELECT COUNT(*) FROM plans WHERE target_type='一对一' AND student_id=? AND status='已上课'",
                (o2o_id,),
            ).fetchone()[0]
            pending_class = conn.execute(
                "SELECT COUNT(*) FROM plans WHERE target_type='班级' AND class_id=20 AND status='待上课'"
            ).fetchone()[0]
            o2o_status = conn.execute(
                "SELECT status FROM one_to_one_students WHERE id=?", (o2o_id,)
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(pending_o2o, 0)
        self.assertGreaterEqual(done_o2o, 1)
        self.assertGreaterEqual(pending_class, 1)
        self.assertEqual(o2o_status, "停课")

    def test_guardian_invite_is_single_use_and_expires(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, first = self.create_guardian_invite(token, 10)
        self.assertEqual(status, 200, first)
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-first-parent", "unionid": ""},
        ):
            status, body = self.wechat_login()
        self.assertEqual(status, 200, body)
        first_ticket = body["data"]["bind_ticket"]
        status, body = self.accept_guardian_invite(
            first_ticket, first["data"]["code"]
        )
        self.assertEqual(status, 200, body)

        second_ticket = miniapp_server.issue_wechat_bind_ticket(
            "openid-second-parent", b"test-secret"
        )
        status, body = self.accept_guardian_invite(
            second_ticket, first["data"]["code"]
        )
        self.assertEqual(status, 410, body)
        self.assertEqual(body["error"]["code"], "guardian_invite_used")

        status, second = self.create_guardian_invite(token, 11)
        self.assertEqual(status, 200, second)
        conn = sqlite3.connect(self.platform_db)
        try:
            conn.execute(
                """UPDATE student_bind_invites SET expires_at='2000-01-01 00:00:00'
                   WHERE code_hash=?""",
                (
                    miniapp_server._guardian_code_hash(
                        second["data"]["code"]
                    ),
                ),
            )
            conn.commit()
        finally:
            conn.close()
        status, body = self.preview_guardian_invite(
            second_ticket, second["data"]["code"]
        )
        self.assertEqual(status, 410, body)
        self.assertEqual(
            body["error"]["code"], "guardian_invite_expired"
        )

    def test_guardian_invite_cannot_be_reused_by_same_openid(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, invite = self.create_guardian_invite(token, 10)
        self.assertEqual(status, 200, invite)
        bind_ticket = miniapp_server.issue_wechat_bind_ticket(
            "openid-reuse-same-parent", b"test-secret"
        )
        status, body = self.accept_guardian_invite(
            bind_ticket, invite["data"]["code"]
        )
        self.assertEqual(status, 200, body)
        status, body = self.accept_guardian_invite(
            bind_ticket, invite["data"]["code"]
        )
        self.assertEqual(status, 410, body)
        self.assertEqual(body["error"]["code"], "guardian_invite_used")

    def test_parent_cannot_choose_another_familys_child(self) -> None:
        teacher_token = self.login("teacher", "teacher-pass")
        status, invite_a = self.create_guardian_invite(teacher_token, 10)
        self.assertEqual(status, 200, invite_a)
        status, invite_b = self.create_guardian_invite(teacher_token, 11)
        self.assertEqual(status, 200, invite_b)
        first_ticket = miniapp_server.issue_wechat_bind_ticket(
            "openid-family-a", b"test-secret"
        )
        status, body = self.accept_guardian_invite(
            first_ticket, invite_a["data"]["code"]
        )
        self.assertEqual(status, 200, body)
        conn = sqlite3.connect(self.platform_db)
        try:
            profile_id = conn.execute(
                "SELECT id FROM student_profiles LIMIT 1"
            ).fetchone()[0]
        finally:
            conn.close()
        second_ticket = miniapp_server.issue_wechat_bind_ticket(
            "openid-family-b", b"test-secret"
        )
        status, body = self.accept_guardian_invite(
            second_ticket, invite_b["data"]["code"], profile_id=profile_id
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(
            body["error"]["code"], "student_profile_forbidden"
        )

    def test_disabled_student_account_blocks_guardian_login(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, invite = self.create_guardian_invite(token, 10)
        self.assertEqual(status, 200, invite)
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-disabled-guardian", "unionid": ""},
        ):
            status, body = self.wechat_login()
        self.assertEqual(status, 200, body)
        bind_ticket = body["data"]["bind_ticket"]
        status, body = self.accept_guardian_invite(
            bind_ticket, invite["data"]["code"]
        )
        self.assertEqual(status, 200, body)
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                "UPDATE users SET active=0 WHERE username='student_a'"
            )
            conn.commit()
        finally:
            conn.close()
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-disabled-guardian", "unionid": ""},
        ):
            status, body = self.wechat_login()
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "inactive_user")

    def test_teacher_without_notice_record_can_login(self) -> None:
        conn = sqlite3.connect(self.platform_db)
        try:
            conn.execute(
                "DELETE FROM teacher_notice_consents WHERE username=?",
                ("teacher",),
            )
            conn.commit()
        finally:
            conn.close()

        status, body = self.request(
            "POST",
            "/api/auth/login",
            payload={"username": "teacher", "password": "teacher-pass"},
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"])
        self.assertEqual(body["data"]["user"]["username"], "teacher")

    def test_disabled_account_invalidates_existing_token(self) -> None:
        token = self.login("student_a", "student-pass")
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("UPDATE users SET active=0 WHERE username='student_a'")
            conn.commit()
        finally:
            conn.close()
        status, body = self.request("GET", "/api/me", token=token)
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "inactive_user")

    def test_expired_token_is_rejected(self) -> None:
        token = self.login("student_a", "student-pass")
        future = time.time() + miniapp_server.TOKEN_TTL_SECONDS + 5
        with patch("miniapp_api.server.time.time", return_value=future):
            status, body = self.request("GET", "/api/me", token=token)
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "unauthorized")

    def test_login_failure_locks_and_writes_audit(self) -> None:
        statuses = []
        for _ in range(5):
            status, body = self.request(
                "POST",
                "/api/auth/login",
                payload={"username": "teacher", "password": "wrong-password"},
            )
            statuses.append(status)
        self.assertEqual(statuses[:4], [401, 401, 401, 401])
        self.assertEqual(statuses[4], 429)
        self.assertEqual(body["error"]["code"], "login_locked")

        status, body = self.request(
            "POST",
            "/api/auth/login",
            payload={"username": "teacher", "password": "teacher-pass"},
        )
        self.assertEqual(status, 429, body)
        self.assertEqual(body["error"]["code"], "login_locked")

        conn = sqlite3.connect(self.platform_db)
        try:
            rows = conn.execute(
                """SELECT action, target_id, detail FROM audit_logs
                   WHERE action='login_failed' ORDER BY id"""
            ).fetchall()
        finally:
            conn.close()
        self.assertGreaterEqual(len(rows), 5)
        self.assertTrue(all(row[0] == "login_failed" for row in rows))
        self.assertTrue(all(row[1] == "teacher" for row in rows))
        self.assertTrue(any(row[2] == "locked" for row in rows))
        self.assertNotIn("wrong-password", str(rows))

    def test_platform_admin_cannot_read_teaching_content(self) -> None:
        token = self.login("platform_admin", "platform-pass")
        status, body = self.request("GET", "/api/me", token=token)
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["is_platform_admin"])

        paths = [
            "/api/home",
            "/api/options",
            "/api/courses?scope=today",
            "/api/courses/1",
            "/api/grades",
            "/api/grades/40",
            "/api/class-report/20",
            "/api/media?exam_id=40&student_id=10&kind=sheet&name=student-a.jpg",
        ]
        for path in paths:
            status, body = self.request("GET", path, token=token)
            self.assertEqual(status, 403, (path, body))
            self.assertEqual(body["error"]["code"], "platform_admin_forbidden")

    def test_teacher_course_crud_and_overlap(self) -> None:
        token = self.login("teacher", "teacher-pass")
        payload = {
            "target_type": "班级",
            "target_id": 20,
            "plan_date": str(date.today()),
            "start": "15:00",
            "end": "16:00",
            "subject": "数学",
            "location_id": 1,
            "note": "测试课程",
            "status": "待上课",
        }
        status, body = self.request("POST", "/api/courses", token=token, payload=payload)
        self.assertEqual(status, 200, body)
        course_id = body["data"]["course"]["id"]
        status, body = self.request(
            "PUT",
            f"/api/courses/{course_id}",
            token=token,
            payload={**payload, "start": "15:30", "end": "16:30"},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["course"]["start"], "15:30")
        status, body = self.request(
            "POST",
            "/api/courses",
            token=token,
            payload={**payload, "start": "09:30", "end": "09:45"},
        )
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "course_overlap")
        status, body = self.request(
            "DELETE", f"/api/courses/{course_id}", token=token
        )
        self.assertEqual(status, 200)
        status, body = self.request("GET", f"/api/courses/{course_id}", token=token)
        self.assertEqual(status, 404)

    def test_teacher_accounts_route_to_their_own_database(self) -> None:
        teacher_b_db = self.root / "teachers" / "teacher_b" / "scores.db"
        teacher_b_db.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.db, teacher_b_db)

        conn = sqlite3.connect(teacher_b_db)
        try:
            conn.execute(
                """INSERT INTO users(
                       id, username, password_hash, role, org_id, student_id,
                       active, must_change_password, created_at, last_login, note
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    6,
                    "teacher_b",
                    hash_password("teacher-b-pass"),
                    "teacher",
                    2,
                    None,
                    1,
                    0,
                    "",
                    "",
                    "",
                ),
            )
            conn.execute("DELETE FROM lessons")
            conn.execute("DELETE FROM plans")
            conn.execute(
                """INSERT INTO plans(
                       id, class_id, student_id, target_type, plan_date, start, end,
                       subject, location, location_id, status, note, completed_at,
                       updated_at
                   ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    99,
                    20,
                    None,
                    "班级",
                    str(date.today()),
                    "15:00",
                    "16:00",
                    "数学",
                    "高新",
                    1,
                    "待上课",
                    "老师B的课程",
                    "",
                    "",
                ),
            )
            conn.commit()
        finally:
            conn.close()

        roster = json.loads(self.roster_path.read_text(encoding="utf-8"))
        roster["teachers"].append(
            {
                "username": "teacher_b",
                "slug": "teacher_b",
                "active": True,
                "is_admin": False,
            }
        )
        roster["usernames"]["teacher_b"] = "teacher_b"
        self.roster_path.write_text(
            json.dumps(roster, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        token_a = self.login("teacher", "teacher-pass")
        status, body = self.request("GET", "/api/courses?scope=today", token=token_a)
        self.assertEqual(status, 200, body)
        self.assertEqual({item["id"] for item in body["data"]["courses"]}, {1, 2, 3})

        token_b = self.login("teacher_b", "teacher-b-pass")
        status, body = self.request("GET", "/api/courses?scope=today", token=token_b)
        self.assertEqual(status, 200, body)
        self.assertEqual({item["id"] for item in body["data"]["courses"]}, {99})
        status, body = self.request("GET", "/api/courses/1", token=token_b)
        self.assertEqual(status, 404, body)

    def test_complete_is_idempotent_and_updates_summary(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, body = self.request(
            "POST", "/api/courses/1/complete", token=token
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["changed"])
        status, body = self.request(
            "POST", "/api/courses/1/complete", token=token
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["already_completed"])
        conn = sqlite3.connect(self.db)
        try:
            lesson_count = conn.execute(
                "SELECT COUNT(*) FROM lessons WHERE plan_id=1"
            ).fetchone()[0]
            status_value = conn.execute(
                "SELECT status FROM plans WHERE id=1"
            ).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(lesson_count, 1)
        self.assertEqual(status_value, "已上课")
        status, body = self.request("GET", "/api/home", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["summary"]["month_class_lessons"], 1)

    def test_one_to_one_billing_mode_controls_charge_generation(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, body = self.request("GET", "/api/targets", token=token)
        self.assertEqual(status, 200, body)
        modes = {
            int(item["id"]): item["billing_mode"]
            for item in body["data"]["one_to_one_students"]
        }
        self.assertEqual(modes, {30: "课时包", 31: "课时包"})

        self.complete_course(token, 2)
        status, body = self.request(
            "GET", "/api/students/10/lesson-charges", token=token
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["items"], [])

        one = self.set_one_to_one_billing_mode(token, 31, "按次")
        self.assertEqual(one["billing_mode"], "按次")
        status, body = self.request(
            "PUT",
            "/api/one-to-one/31/lesson-fee",
            token=token,
            payload={"default_lesson_fee": 150},
        )
        self.assertEqual(status, 200, body)
        self.complete_course(token, 3)

        conn = sqlite3.connect(self.db)
        try:
            rows = conn.execute(
                "SELECT plan_id, amount FROM lesson_charges ORDER BY plan_id"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [(3, 150)])

    def test_per_lesson_billing_does_not_reduce_package_hours(self) -> None:
        token = self.login("teacher", "teacher-pass")
        one = self.set_one_to_one_billing_mode(token, 30, "按次")
        self.assertEqual(one["billing_mode"], "按次")
        self.complete_course(token, 2)

        status, body = self.request("GET", "/api/targets", token=token)
        self.assertEqual(status, 200, body)
        row = next(
            item
            for item in body["data"]["one_to_one_students"]
            if int(item["id"]) == 30
        )
        self.assertEqual(row["used"], 1)
        self.assertEqual(row["package_used"], 0)
        self.assertEqual(row["remain"], 0)

        status, body = self.request(
            "GET", f"/api/stats?month={date.today():%Y-%m}", token=token
        )
        self.assertEqual(status, 200, body)
        stats_row = next(
            item
            for item in body["data"]["one_to_one_students"]
            if int(item["id"]) == 30
        )
        self.assertEqual(stats_row["billing_mode"], "按次")
        self.assertEqual(stats_row["remain"], 0)

    def test_one_to_one_charge_is_idempotent_and_keeps_price_snapshot(
        self,
    ) -> None:
        token = self.login("teacher", "teacher-pass")
        one = self.set_one_to_one_billing_mode(token, 30, "按次")
        self.assertEqual(one["billing_mode"], "按次")
        status, body = self.request(
            "PUT",
            "/api/one-to-one/30/lesson-fee",
            token=token,
            payload={"default_lesson_fee": 120},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["default_lesson_fee"], 120)

        status, body = self.request(
            "POST", "/api/courses/2/complete", token=token
        )
        self.assertEqual(status, 200, body)
        charge = body["data"]["course"]["lesson_charge"]
        self.assertEqual(charge["status"], "未收")
        self.assertEqual(charge["amount"], 120)
        status, body = self.request(
            "POST", "/api/courses/2/complete", token=token
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["already_completed"])

        status, body = self.request(
            "PUT",
            "/api/one-to-one/30/lesson-fee",
            token=token,
            payload={"default_lesson_fee": 160},
        )
        self.assertEqual(status, 200, body)
        status, body = self.request(
            "GET", "/api/students/10/lesson-charges", token=token
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["summary"]["unpaid_count"], 1)
        self.assertEqual(body["data"]["summary"]["unpaid_amount"], 120)
        self.assertEqual(body["data"]["items"][0]["amount"], 120)

        charge_id = body["data"]["items"][0]["id"]
        status, body = self.request(
            "PUT",
            f"/api/lesson-charges/{charge_id}",
            token=token,
            payload={"status": "已收", "amount": 115},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["status"], "已收")
        self.assertEqual(body["data"]["amount"], 115)

        self.complete_course(token, 1)
        conn = sqlite3.connect(self.db)
        try:
            rows = conn.execute(
                "SELECT plan_id, amount FROM lesson_charges ORDER BY plan_id"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(rows, [(2, 115)])

    def test_lesson_charge_read_scope_and_teacher_only_writes(self) -> None:
        teacher = self.login("teacher", "teacher-pass")
        self.set_one_to_one_billing_mode(teacher, 30, "按次")
        self.complete_course(teacher, 2)
        student_a = self.login("student_a", "student-pass")
        status, body = self.request(
            "GET", "/api/students/10/lesson-charges", token=student_a
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "teacher_required")
        status, body = self.request(
            "GET", "/api/students/10/lesson-charges", token=teacher
        )
        self.assertEqual(status, 200, body)
        charge_id = body["data"]["items"][0]["id"]
        status, body = self.request(
            "PUT",
            f"/api/lesson-charges/{charge_id}",
            token=student_a,
            payload={"status": "已收", "amount": 120},
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "teacher_required")
        status, body = self.request(
            "GET", "/api/students/11/lesson-charges", token=student_a
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "teacher_required")

        guardian = self.guardian_token(10, "openid-charge-scope")
        status, body = self.request(
            "GET", "/api/students/10/lesson-charges", token=guardian
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "teacher_required")
        status, body = self.request(
            "PUT",
            f"/api/lesson-charges/{charge_id}",
            token=guardian,
            payload={"status": "已收", "amount": 120},
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "teacher_required")

        visible_paths = (
            "/api/courses?scope=today",
            "/api/home",
            "/api/dashboard",
            "/api/students/10/semester-report",
        )
        for role, token in (("student", student_a), ("guardian", guardian)):
            for path in visible_paths:
                status, body = self.request("GET", path, token=token)
                self.assertEqual(status, 200, (role, path, body))
                self.assertEqual(
                    [],
                    find_fee_related_key_paths(body.get("data")),
                    (role, path),
                )

            status, body = self.request("GET", "/api/students/10", token=token)
            self.assertEqual(status, 403, (role, body))
            self.assertEqual(body["error"]["code"], "teacher_required")

            status, body = self.request(
                "GET", "/api/students/10/lesson-charges", token=token
            )
            self.assertEqual(status, 403, (role, body))
            self.assertEqual(body["error"]["code"], "teacher_required")

            status, body = self.request(
                "PUT",
                f"/api/lesson-charges/{charge_id}",
                token=token,
                payload={"status": "已收", "amount": 120},
            )
            self.assertEqual(status, 403, (role, body))
            self.assertEqual(body["error"]["code"], "teacher_required")

        platform_admin = self.login("platform_admin", "platform-pass")
        status, body = self.request(
            "GET", "/api/students/10/lesson-charges", token=platform_admin
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "platform_admin_forbidden")

    def test_feedback_teacher_saves_draft_and_publishes_completed_class_course(
        self,
    ) -> None:
        token = self.login("teacher", "teacher-pass")
        self.complete_course(token, 1)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"content": "今天复习了二次函数。", "status": "draft"},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["feedback"]["status"], "draft")
        self.assertEqual(body["data"]["feedback"]["recipient_count"], 0)

        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"status": "published"},
        )
        self.assertEqual(status, 200, body)
        feedback = body["data"]["feedback"]
        self.assertEqual(feedback["status"], "published")
        self.assertEqual(feedback["content"], "今天复习了二次函数。")
        self.assertEqual(feedback["recipient_count"], 1)
        self.assertTrue(feedback["published_at"])

        status, body = self.request(
            "GET", "/api/courses?scope=today", token=token
        )
        self.assertEqual(status, 200, body)
        course = next(item for item in body["data"]["courses"] if item["id"] == 1)
        self.assertEqual(course["feedback_status"], "published")
        self.assertTrue(course["has_feedback"])

        guardian_token = self.guardian_token(10, "openid-class-parent")
        status, body = self.request("GET", "/api/home", token=guardian_token)
        self.assertEqual(status, 200, body)
        latest = body["data"]["latest_feedback"]
        self.assertEqual(latest["plan_id"], 1)
        self.assertEqual(latest["content"], "今天复习了二次函数。")

    def test_feedback_draft_hidden_from_guardian(self) -> None:
        token = self.login("teacher", "teacher-pass")
        self.complete_course(token, 1)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"content": "尚未发布的草稿", "status": "draft"},
        )
        self.assertEqual(status, 200, body)
        guardian_token = self.guardian_token(10, "openid-draft-parent")
        status, body = self.request(
            "GET", "/api/courses/1/feedback", token=guardian_token
        )
        self.assertEqual(status, 404, body)
        self.assertEqual(body["error"]["code"], "feedback_not_found")

    def test_feedback_published_visible_only_to_class_recipients(self) -> None:
        token = self.login("teacher", "teacher-pass")
        self.complete_course(token, 1)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"content": "班课反馈正文", "status": "published"},
        )
        self.assertEqual(status, 200, body)

        guardian_token = self.guardian_token(10, "openid-visible-parent")
        status, body = self.request(
            "GET", "/api/courses/1/feedback", token=guardian_token
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["feedback"]["content"], "班课反馈正文")

        student_token = self.login("student_a", "student-pass")
        status, body = self.request(
            "GET", "/api/courses/1/feedback", token=student_token
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "guardian_login_required")
        status, body = self.request(
            "GET", "/api/courses?scope=today", token=student_token
        )
        self.assertEqual(status, 200, body)
        course = next(item for item in body["data"]["courses"] if item["id"] == 1)
        self.assertNotIn("feedback_status", course)
        self.assertNotIn("has_feedback", course)

    def test_feedback_new_class_member_cannot_see_old_feedback(self) -> None:
        token = self.login("teacher", "teacher-pass")
        self.complete_course(token, 1)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"content": "只发给发布时在班的学生", "status": "published"},
        )
        self.assertEqual(status, 200, body)
        conn = sqlite3.connect(self.db)
        try:
            conn.execute("INSERT INTO class_members VALUES(?,?)", (20, 11))
            conn.commit()
        finally:
            conn.close()
        guardian_token = self.guardian_token(11, "openid-new-member-parent")
        status, body = self.request(
            "GET", "/api/courses/1/feedback", token=guardian_token
        )
        self.assertEqual(status, 404, body)
        self.assertEqual(body["error"]["code"], "feedback_not_found")

    def test_feedback_one_to_one_visible_only_to_mapped_student_guardian(
        self,
    ) -> None:
        token = self.login("teacher", "teacher-pass")
        self.complete_course(token, 2)
        status, body = self.request(
            "PUT",
            "/api/courses/2/feedback",
            token=token,
            payload={"content": "一对一课堂反馈", "status": "published"},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["feedback"]["recipient_count"], 1)

        mapped_token = self.guardian_token(10, "openid-one-mapped")
        status, body = self.request(
            "GET", "/api/courses/2/feedback", token=mapped_token
        )
        self.assertEqual(status, 200, body)

        other_token = self.guardian_token(11, "openid-one-other")
        status, body = self.request(
            "GET", "/api/courses/2/feedback", token=other_token
        )
        self.assertEqual(status, 404, body)

    def test_feedback_direct_student_login_is_forbidden(self) -> None:
        token = self.login("teacher", "teacher-pass")
        self.complete_course(token, 1)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"content": "家长可见", "status": "published"},
        )
        self.assertEqual(status, 200, body)
        student_token = self.login("student_a", "student-pass")
        status, body = self.request(
            "GET", "/api/courses/1/feedback", token=student_token
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "guardian_login_required")

    def test_feedback_pending_course_cannot_be_published(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"content": "提前发布", "status": "published"},
        )
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error"]["code"], "course_not_completed")

    def test_feedback_teacher_can_edit_published_content(self) -> None:
        token = self.login("teacher", "teacher-pass")
        self.complete_course(token, 1)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"content": "第一版", "status": "published"},
        )
        self.assertEqual(status, 200, body)
        first_published_at = body["data"]["feedback"]["published_at"]
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"content": "老师更新后的版本", "status": "published"},
        )
        self.assertEqual(status, 200, body)
        feedback = body["data"]["feedback"]
        self.assertEqual(feedback["content"], "老师更新后的版本")
        self.assertEqual(feedback["published_at"], first_published_at)
        self.assertEqual(feedback["recipient_count"], 1)

        guardian_token = self.guardian_token(10, "openid-edit-parent")
        status, body = self.request(
            "GET", "/api/courses/1/feedback", token=guardian_token
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(
            body["data"]["feedback"]["content"], "老师更新后的版本"
        )

    def test_feedback_cross_teacher_access_is_forbidden(self) -> None:
        teacher_b_db = self._add_second_teacher()
        conn = sqlite3.connect(teacher_b_db)
        try:
            conn.execute("DELETE FROM plans WHERE id=1")
            conn.commit()
        finally:
            conn.close()
        teacher_a = self.login("teacher", "teacher-pass")
        self.complete_course(teacher_a, 1)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=teacher_a,
            payload={"content": "老师 A 的反馈", "status": "published"},
        )
        self.assertEqual(status, 200, body)
        teacher_b = self.login("teacher_b", "teacher-b-pass")
        status, body = self.request(
            "GET", "/api/courses/1/feedback", token=teacher_b
        )
        self.assertEqual(status, 404, body)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=teacher_b,
            payload={"content": "越权修改", "status": "draft"},
        )
        self.assertEqual(status, 404, body)

    def test_feedback_guardian_cannot_read_another_family_feedback(self) -> None:
        token = self.login("teacher", "teacher-pass")
        self.complete_course(token, 1)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"content": "甲同学家长可见", "status": "published"},
        )
        self.assertEqual(status, 200, body)
        other_guardian = self.guardian_token(11, "openid-other-family")
        status, body = self.request(
            "GET", "/api/courses/1/feedback", token=other_guardian
        )
        self.assertEqual(status, 404, body)
        self.assertEqual(body["error"]["code"], "feedback_not_found")

    def test_student_course_isolation_and_write_denied(self) -> None:
        token = self.login("student_a", "student-pass")
        status, body = self.request("GET", "/api/courses?scope=today", token=token)
        self.assertEqual(status, 200)
        ids = {item["id"] for item in body["data"]["courses"]}
        self.assertEqual(ids, {1, 2})
        status, body = self.request("GET", "/api/courses/3", token=token)
        self.assertEqual(status, 404)
        status, body = self.request("GET", "/api/options", token=token)
        self.assertEqual(status, 403)
        status, body = self.request(
            "POST",
            "/api/courses",
            token=token,
            payload={
                "target_type": "班级",
                "target_id": 20,
                "plan_date": str(date.today()),
                "start": "18:00",
                "end": "19:00",
            },
        )
        self.assertEqual(status, 403)
        status, body = self.request(
            "POST", "/api/courses/1/complete", token=token
        )
        self.assertEqual(status, 403)

    def test_student_cross_student_and_cross_file_access_denied(self) -> None:
        token = self.login("student_a", "student-pass")
        status, body = self.request("GET", "/api/grades", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(len(body["data"]["items"]), 1)
        self.assertEqual(body["data"]["items"][0]["score"], 98)
        status, body = self.request("GET", "/api/grades/40", token=token)
        self.assertEqual(status, 200)
        detail = body["data"]["exam"]
        self.assertEqual(detail["knowledge"], "函数")
        self.assertEqual(len(detail["media"]), 2)

        own_sheet = (
            "/api/media?exam_id=40&student_id=10&kind=sheet&name=student-a.jpg"
        )
        status, content, content_type = self.request(
            "GET", own_sheet, token=token, raw=True
        )
        self.assertEqual(status, 200)
        self.assertEqual(content, b"student-a-sheet")
        self.assertTrue(content_type.startswith("image/"))

        shared_paper = "/api/media?exam_id=40&student_id=10&kind=paper&name=shared.jpg"
        status, content, _ = self.request("GET", shared_paper, token=token, raw=True)
        self.assertEqual(status, 200)
        self.assertEqual(content, b"shared-paper")

        other_sheet = (
            "/api/media?exam_id=40&student_id=11&kind=sheet&name=student-b.jpg"
        )
        status, body = self.request("GET", other_sheet, token=token)
        self.assertEqual(status, 403)

        other_exam_paper = (
            "/api/media?exam_id=41&student_id=10&kind=paper&name=other-school.jpg"
        )
        status, body = self.request("GET", other_exam_paper, token=token)
        self.assertEqual(status, 403)

        traversal = (
            "/api/media?exam_id=40&student_id=10&kind=sheet&name="
            + urllib.parse.quote("../student-a.jpg")
        )
        status, body = self.request("GET", traversal, token=token)
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "invalid_media_name")

    def test_create_student_account_does_not_require_guardian_consent(self) -> None:
        token = self.login("teacher", "teacher-pass")
        payload = {
            "student_id": 12,
            "username": "student_new",
            "password": "student-new-pass",
        }
        status, body = self.request(
            "POST",
            "/api/students/account",
            token=token,
            payload=payload,
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["account"]["username"], "student_new")

        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM users WHERE username='student_new'"
                ).fetchone()[0],
                1,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM guardian_consent_records"
                ).fetchone()[0],
                0,
            )
        finally:
            conn.close()

    def test_student_account_reset_password_change_and_disable(self) -> None:
        teacher_token = self.login("teacher", "teacher-pass")
        status, body = self.request(
            "POST",
            "/api/students/account",
            token=teacher_token,
            payload={
                "student_id": 12,
                "username": "student_new",
                "password": "initial-pass-123",
            },
        )
        self.assertEqual(status, 200, body)

        status, body = self.request("GET", "/api/accounts", token=teacher_token)
        self.assertEqual(status, 200, body)
        account = next(
            item
            for item in body["data"]["items"]
            if item["username"] == "student_new"
        )
        account_id = int(account["id"])

        status, body = self.request(
            "POST",
            f"/api/accounts/{account_id}/reset",
            token=teacher_token,
        )
        self.assertEqual(status, 200, body)
        reset_password = body["data"]["password"]
        self.assertGreaterEqual(len(reset_password), 8)
        student_token = self.login("student_new", reset_password)

        status, body = self.request(
            "POST",
            "/api/account/password",
            token=student_token,
            payload={
                "current_password": "wrong-password",
                "new_password": "student-final-pass",
            },
        )
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "invalid_current_password")

        status, body = self.request(
            "POST",
            "/api/account/password",
            token=student_token,
            payload={
                "current_password": reset_password,
                "new_password": "student-final-pass",
            },
        )
        self.assertEqual(status, 200, body)

        status, body = self.request(
            "PUT",
            f"/api/accounts/{account_id}/active",
            token=teacher_token,
            payload={"active": False},
        )
        self.assertEqual(status, 200, body)
        self.assertFalse(body["data"]["active"])

        status, body = self.request("GET", "/api/me", token=student_token)
        self.assertEqual(status, 401, body)
        status, body = self.request(
            "POST",
            "/api/auth/login",
            payload={"username": "student_new", "password": "student-final-pass"},
        )
        self.assertEqual(status, 401, body)
        self.assertEqual(body["error"]["code"], "inactive_user")

        status, body = self.request(
            "PUT",
            f"/api/accounts/{account_id}/active",
            token=teacher_token,
            payload={"active": True},
        )
        self.assertEqual(status, 200, body)
        student_token = self.login("student_new", "student-final-pass")

        status, body = self.request(
            "DELETE", f"/api/accounts/{account_id}", token=teacher_token
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["student_data_kept"])
        status, body = self.request("GET", "/api/me", token=student_token)
        self.assertEqual(status, 401, body)
        conn = sqlite3.connect(self.db)
        try:
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM users WHERE username='student_new'"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM students WHERE id=12").fetchone()[0],
                1,
            )
        finally:
            conn.close()

    def test_teacher_grade_detail_and_unauthorized_token(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, body = self.request("GET", "/api/grades/40", token=token)
        self.assertEqual(status, 200)
        self.assertEqual(body["data"]["summary"]["expected_count"], 2)
        self.assertEqual(body["data"]["summary"]["recorded_count"], 2)
        student_a = next(
            item for item in body["data"]["students"] if item["name"] == "甲同学"
        )
        self.assertEqual(student_a["score"], 98)
        self.assertTrue(student_a["has_sheet"])
        self.assertTrue(student_a["media"])
        status, body = self.request("GET", "/api/me", token="invalid.token")
        self.assertEqual(status, 401)

    def test_teacher_class_report_averages_only_class_members(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, body = self.request(
            "GET", "/api/class-report/20", token=token
        )
        self.assertEqual(status, 200, body)
        report = body["data"]
        self.assertEqual(report["class"]["name"], "初三数学班")
        self.assertEqual(report["class"]["member_count"], 1)
        self.assertEqual(len(report["items"]), 1)
        item = report["items"][0]
        self.assertEqual(item["exam_id"], 40)
        self.assertEqual(item["expected_count"], 1)
        self.assertEqual(item["recorded_count"], 1)
        self.assertEqual(item["average_score"], 98)
        self.assertAlmostEqual(item["average_rate"], 81.7)

        student_token = self.login("student_a", "student-pass")
        status, body = self.request(
            "GET", "/api/class-report/20", token=student_token
        )
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "teacher_required")

    def test_teacher_management_pages_match_website_rules(self) -> None:
        token = self.login("teacher", "teacher-pass")

        status, body = self.request("GET", "/api/dashboard", token=token)
        self.assertEqual(status, 200, body)
        self.assertIn("month", body["data"])

        status, body = self.request("GET", "/api/targets", token=token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["classes"][0]["name"], "初三数学班")

        status, body = self.request(
            "POST",
            "/api/classes",
            token=token,
            payload={"name": "初二英语班", "grade": "初二", "subject": "英语"},
        )
        self.assertEqual(status, 200, body)
        class_id = body["data"]["class"]["id"]

        status, body = self.request(
            "PUT",
            f"/api/classes/{class_id}/members",
            token=token,
            payload={"student_ids": [11, 12]},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(
            {item["id"] for item in body["data"]["class"]["members"]},
            {11, 12},
        )

        status, body = self.request(
            "POST",
            "/api/one-to-one",
            token=token,
            payload={
                "name": "丁同学",
                "grade": "初二",
                "subject": "英语",
                "total_hours": 5,
            },
        )
        self.assertEqual(status, 200, body)
        one_id = body["data"]["one_to_one_student"]["id"]

        status, body = self.request(
            "POST",
            f"/api/one-to-one/{one_id}/hours",
            token=token,
            payload={
                "transaction_type": "renewal",
                "hours_delta": 3,
                "occurred_at": str(date.today()),
                "note": "续费",
            },
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["one_to_one_student"]["renewed_hours"], 3)
        status, body = self.request(
            "GET", f"/api/one-to-one/{one_id}/hours", token=token
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(
            any(item["type"] == "续费" for item in body["data"]["items"])
        )

        status, body = self.request(
            "POST",
            "/api/locations",
            token=token,
            payload={"name": "经二路", "active": 1},
        )
        self.assertEqual(status, 200, body)
        location_id = body["data"]["location"]["id"]
        status, body = self.request(
            "PUT",
            f"/api/locations/{location_id}",
            token=token,
            payload={"name": "经二路校区", "active": 1},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["location"]["name"], "经二路校区")

        status, body = self.request(
            "POST",
            "/api/students",
            token=token,
            payload={
                "names": "戊同学\n己同学",
                "school": "第一中学",
                "grade": "初三",
                "class_ids": [class_id],
            },
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["added"], 2)
        status_query = urllib.parse.urlencode({"status": "在读"})
        status, body = self.request(
            "GET", f"/api/students?{status_query}", token=token
        )
        self.assertEqual(status, 200, body)
        student = next(
            item for item in body["data"]["items"] if item["name"] == "戊同学"
        )
        status, body = self.request(
            "PUT",
            f"/api/students/{student['id']}",
            token=token,
            payload={
                "name": "戊同学",
                "school": "第一中学",
                "grade": "初三",
                "status": "在读",
                "contact": "123",
                "note": "测试",
            },
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["student"]["contact"], "123")

        status, body = self.request(
            "GET", f"/api/stats?month={date.today():%Y-%m}", token=token
        )
        self.assertEqual(status, 200, body)
        self.assertIn("locations", body["data"])
        self.assertIn("one_to_one_students", body["data"])

    def test_exam_management_and_grade_entry_round_trip(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, body = self.request("GET", "/api/exams", token=token)
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["categories"][0]["name"], "月考")

        # 乙同学原本只修英语一对一，先加入数学班后再一起参与本场数学期中批量录分
        status, body = self.request(
            "PUT",
            "/api/classes/20/members",
            token=token,
            payload={"student_ids": [10, 11]},
        )
        self.assertEqual(status, 200, body)

        status, body = self.request(
            "POST",
            "/api/exams",
            token=token,
            payload={
                "name": "期中考试",
                "exam_date": str(date.today()),
                "subject": "数学",
                "full_score": 120,
                "category": "期中",
                "school": "第一中学",
                "grade": "初三",
            },
        )
        self.assertEqual(status, 200, body)
        exam_id = body["data"]["exam"]["id"]

        status, body = self.request(
            "POST",
            f"/api/grades/{exam_id}/batch",
            token=token,
            payload={
                "changes": [
                    {"student_id": 10, "status": "已录入", "score": 110},
                    {"student_id": 11, "status": "缺考", "score": None},
                ]
            },
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["saved"], 1)
        self.assertEqual(body["data"]["absent"], 1)

        status, body = self.request(
            "PUT",
            f"/api/grades/{exam_id}/students/10",
            token=token,
            payload={
                "status": "已录入",
                "score": 112,
                "wrong_qs": "5,8",
                "reasons": "计算错误",
                "knowledge": "二次函数",
                "note": "整体表现稳定",
            },
        )
        self.assertEqual(status, 200, body)
        student = next(
            item for item in body["data"]["students"] if item["id"] == 10
        )
        self.assertEqual(student["score"], 112)

        status, body = self.request(
            "POST",
            "/api/parse-grade-text",
            token=token,
            payload={
                "text": (
                    "错题：5,8\n"
                    "错因：计算错误\n"
                    "知识点：二次函数、判别式\n"
                    "得分：112\n"
                    "分析：基础题稳定，压轴题步骤需要加强。"
                )
            },
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["wrong_qs"], "5,8")
        self.assertEqual(body["data"]["score"], 112)
        self.assertIn("压轴题", body["data"]["note"])

        status, body = self.request(
            "GET", "/api/student-report/10", token=token
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["items"])

    def test_exam_eligibility_filters_by_enrolled_subject_and_optional_class(self) -> None:
        token = self.login("teacher", "teacher-pass")
        # 1. 新建「初三物理班」，再加三名第一中学初三学生：
        #    - 甲同学(10)：数学班 + 数学一对一（未修物理）
        #    - 乙同学(11)：英语一对一（未修数学、未修物理）
        #    - 物理班生：只修物理班课
        #    - 物理一对一生：只修物理一对一
        #    - 停课物理生：一对一物理已停课
        status, body = self.request(
            "POST",
            "/api/classes",
            token=token,
            payload={"name": "初三物理班", "grade": "初三", "subject": "物理"},
        )
        self.assertEqual(status, 200, body)
        physics_class_id = body["data"]["class"]["id"]

        status, body = self.request(
            "POST",
            "/api/students",
            token=token,
            payload={
                "names": "物理班生",
                "school": "第一中学",
                "grade": "初三",
                "class_ids": [physics_class_id],
            },
        )
        self.assertEqual(status, 200, body)
        status, body = self.request(
            "POST",
            "/api/students",
            token=token,
            payload={
                "names": "物理一对一生",
                "school": "第一中学",
                "grade": "初三",
                "enable_one_to_one": True,
                "one_to_one": {"subject": "物理", "total_hours": 10},
            },
        )
        self.assertEqual(status, 200, body)
        status, body = self.request(
            "POST",
            "/api/students",
            token=token,
            payload={
                "names": "停课物理生",
                "school": "第一中学",
                "grade": "初三",
                "enable_one_to_one": True,
                "one_to_one": {
                    "subject": "物理",
                    "total_hours": 10,
                },
            },
        )
        self.assertEqual(status, 200, body)
        status, targets_body = self.request("GET", "/api/targets", token=token)
        self.assertEqual(status, 200, targets_body)
        stopped_o2o = next(
            row
            for row in targets_body["data"]["one_to_one_students"]
            if row["name"] == "停课物理生"
        )
        status, body = self.request(
            "PUT",
            f"/api/one-to-one/{stopped_o2o['id']}",
            token=token,
            payload={
                "name": "停课物理生",
                "grade": "初三",
                "school": "第一中学",
                "subject": "物理",
                "total_hours": 10,
                "status": "停课",
            },
        )
        self.assertEqual(status, 200, body)
        status, body = self.request(
            "POST",
            "/api/students",
            token=token,
            payload={
                "names": "未分科新生",
                "school": "第一中学",
                "grade": "初三",
            },
        )
        self.assertEqual(status, 200, body)

        # 2. 建一场第一中学初三物理考试（不关联班级）：只应匹配「物理班生」和「物理一对一生」
        status, body = self.request(
            "POST",
            "/api/exams",
            token=token,
            payload={
                "name": "物理期中测试",
                "exam_date": str(date.today()),
                "subject": "物理",
                "full_score": 100,
                "category": "期中",
                "school": "第一中学",
                "grade": "初三",
            },
        )
        self.assertEqual(status, 200, body)
        physics_exam_id = body["data"]["exam"]["id"]
        self.assertEqual(body["data"]["exam"]["eligible_count"], 2)

        status, body = self.request(
            "GET", f"/api/grades/{physics_exam_id}", token=token
        )
        self.assertEqual(status, 200, body)
        eligible_names = {item["name"] for item in body["data"]["students"]}
        self.assertEqual(eligible_names, {"物理班生", "物理一对一生"})
        self.assertEqual(body["data"]["summary"]["expected_count"], 2)

        # 未修物理的甲同学不可被录入这场物理考试，且学生端也不会看到这场无关考试
        status, body = self.request(
            "PUT",
            f"/api/grades/{physics_exam_id}/students/10",
            token=token,
            payload={"status": "已录入", "score": 88},
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "student_not_eligible")

        student_a_token = self.login("student_a", "student-pass")
        status, body = self.request("GET", "/api/grades", token=student_a_token)
        self.assertEqual(status, 200, body)
        self.assertNotIn(
            physics_exam_id,
            [int(item["exam_id"]) for item in body["data"]["items"]],
        )

        # 3. 建一场明确关联「初三物理班」的考试：只应匹配该班成员「物理班生」
        status, body = self.request(
            "POST",
            "/api/exams",
            token=token,
            payload={
                "name": "物理A班随堂测",
                "exam_date": str(date.today()),
                "subject": "物理",
                "full_score": 100,
                "category": "周测",
                "school": "第一中学",
                "grade": "初三",
                "class_id": physics_class_id,
            },
        )
        self.assertEqual(status, 200, body)
        class_exam_id = body["data"]["exam"]["id"]
        status, body = self.request(
            "GET", f"/api/grades/{class_exam_id}", token=token
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(
            [item["name"] for item in body["data"]["students"]],
            ["物理班生"],
        )

        # 4. 历史考试 40 中乙同学已有成绩，即使没在数学班仍完整保留
        status, body = self.request("GET", "/api/grades/40", token=token)
        self.assertEqual(status, 200, body)
        self.assertEqual(
            {item["name"] for item in body["data"]["students"]},
            {"甲同学", "乙同学"},
        )

    def test_past_academic_year_exam_freezes_roster_while_keeping_history_viewable(
        self,
    ) -> None:
        token = self.login("teacher", "teacher-pass")
        prev_year = miniapp_server._current_academic_year() - 1
        past_date = f"{prev_year}-11-20"
        expected_label = f"{prev_year}-{prev_year + 1}学年"

        # 1. 插入一场上一学年的旧考试，并给已升入初三的老生甲同学(10)保留去年成绩
        conn = sqlite3.connect(self.db)
        try:
            cur = conn.execute(
                """INSERT INTO exams(
                       name, exam_date, subject, full_score, class_id,
                       category, school, grade, paper
                   ) VALUES(?,?,?,?,?,?,?,?,?)""",
                (
                    "去年初二数学期中",
                    past_date,
                    "数学",
                    120,
                    None,
                    "期中",
                    "第一中学",
                    "初二",
                    "",
                ),
            )
            past_exam_id = int(cur.lastrowid)
            conn.execute(
                """INSERT INTO scores(
                       student_id, exam_id, score, wrong_qs, reasons,
                       knowledge, paper, sheet, note, status
                   ) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (10, past_exam_id, 95, "18", "审题", "全等三角形", "", "", "去年历史成绩", "已录入"),
            )
            conn.commit()
        finally:
            conn.close()

        # 2. 新学年新招同校同年级同科目新生「新初二同学」
        status, body = self.request(
            "POST",
            "/api/classes",
            token=token,
            payload={"name": "新初二数学班", "grade": "初二", "subject": "数学"},
        )
        self.assertEqual(status, 200, body)
        new_class_id = body["data"]["class"]["id"]

        status, body = self.request(
            "POST",
            "/api/students",
            token=token,
            payload={
                "names": "新初二同学",
                "school": "第一中学",
                "grade": "初二",
                "class_ids": [new_class_id],
            },
        )
        self.assertEqual(status, 200, body)
        new_student_id = body["data"]["student_ids"][0]

        # 3. 往年考试详情与列表应自动标记冻结，只保留甲同学，不把新初二同学塞进旧考试
        status, body = self.request(
            "GET", f"/api/grades/{past_exam_id}", token=token
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["exam"]["roster_frozen"])
        self.assertEqual(
            body["data"]["exam"]["academic_year_label"], expected_label
        )
        self.assertEqual(
            [item["name"] for item in body["data"]["students"]],
            ["甲同学"],
        )
        self.assertEqual(body["data"]["summary"]["expected_count"], 1)
        self.assertEqual(body["data"]["summary"]["recorded_count"], 1)

        status, list_body = self.request("GET", "/api/grades", token=token)
        self.assertEqual(status, 200, list_body)
        past_list_item = next(
            item
            for item in list_body["data"]["items"]
            if int(item["id"]) == past_exam_id
        )
        self.assertTrue(past_list_item["roster_frozen"])
        self.assertEqual(past_list_item["academic_year_label"], expected_label)
        self.assertEqual(past_list_item["expected_count"], 1)

        status, exams_body = self.request("GET", "/api/exams", token=token)
        self.assertEqual(status, 200, exams_body)
        past_exam_item = next(
            item
            for item in exams_body["data"]["items"]
            if int(item["id"]) == past_exam_id
        )
        self.assertTrue(past_exam_item["roster_frozen"])
        self.assertEqual(past_exam_item["eligible_count"], 1)

        # 4. 不能把新初二同学录进往年冻结考试，新生档案报告也不混入去年旧考试
        status, body = self.request(
            "PUT",
            f"/api/grades/{past_exam_id}/students/{new_student_id}",
            token=token,
            payload={"status": "已录入", "score": 88},
        )
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "student_not_eligible")

        status, new_report = self.request(
            "GET", f"/api/student-report/{new_student_id}", token=token
        )
        self.assertEqual(status, 200, new_report)
        self.assertNotIn(
            past_exam_id,
            [int(item["exam_id"]) for item in new_report["data"]["items"]],
        )

        # 5. 老师仍可补充修改冻结考试中老生的错题分析；即使老生后来停课，本人和老师都仍可完整查看历史成绩
        status, body = self.request(
            "PUT",
            f"/api/grades/{past_exam_id}/students/10",
            token=token,
            payload={
                "status": "已录入",
                "score": 96,
                "wrong_qs": "18",
                "reasons": "步骤遗漏",
                "knowledge": "全等三角形",
                "note": "归档后复查补充",
            },
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["students"][0]["score"], 96)

        status, body = self.request(
            "PUT",
            "/api/students/10",
            token=token,
            payload={
                "name": "甲同学",
                "school": "第一中学",
                "grade": "初三",
                "status": "停课",
                "contact": "",
                "note": "",
            },
        )
        self.assertEqual(status, 200, body)

        status, detail_after_stop = self.request(
            "GET", f"/api/grades/{past_exam_id}", token=token
        )
        self.assertEqual(status, 200, detail_after_stop)
        self.assertEqual(
            [item["name"] for item in detail_after_stop["data"]["students"]],
            ["甲同学"],
        )

        status, old_report = self.request(
            "GET", "/api/student-report/10", token=token
        )
        self.assertEqual(status, 200, old_report)
        self.assertIn(
            past_exam_id,
            [int(item["exam_id"]) for item in old_report["data"]["items"]],
        )

        student_a_token = self.login("student_a", "student-pass")
        status, stu_grades = self.request(
            "GET", "/api/grades", token=student_a_token
        )
        self.assertEqual(status, 200, stu_grades)
        self.assertIn(
            past_exam_id,
            [int(item["exam_id"]) for item in stu_grades["data"]["items"]],
        )
        status, stu_detail = self.request(
            "GET", f"/api/grades/{past_exam_id}", token=student_a_token
        )
        self.assertEqual(status, 200, stu_detail)
        self.assertEqual(stu_detail["data"]["exam"]["score"], 96)

    def test_upload_and_delete_exam_paper_and_answer_sheet(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, body = self.upload(
            "/api/uploads?kind=paper&exam_id=40",
            token=token,
            filename="paper.png",
            content=b"new-paper",
        )
        self.assertEqual(status, 200, body)
        paper_name = body["data"]["name"]
        self.assertTrue((self.photos / paper_name).is_file())

        status, body = self.upload(
            "/api/uploads?kind=sheet&exam_id=40&student_id=10",
            token=token,
            filename="sheet.pdf",
            content=b"new-sheet",
        )
        self.assertEqual(status, 200, body)
        sheet_name = body["data"]["name"]
        self.assertTrue((self.photos / sheet_name).is_file())

        status, body = self.request(
            "DELETE",
            "/api/uploads?kind=paper&exam_id=40&name="
            + urllib.parse.quote(paper_name),
            token=token,
        )
        self.assertEqual(status, 200, body)
        self.assertFalse((self.photos / paper_name).exists())

        status, body = self.request(
            "DELETE",
            "/api/uploads?kind=sheet&exam_id=40&student_id=10&name="
            + urllib.parse.quote(sheet_name),
            token=token,
        )
        self.assertEqual(status, 200, body)
        self.assertFalse((self.photos / sheet_name).exists())

    def test_student_cannot_use_teacher_management_endpoints(self) -> None:
        token = self.login("student_a", "student-pass")
        status, body = self.request("GET", "/api/dashboard", token=token)
        self.assertEqual(status, 200, body)
        for path in (
            "/api/targets",
            "/api/students",
            f"/api/stats?month={date.today():%Y-%m}",
            "/api/exams",
            "/api/accounts",
        ):
            status, body = self.request("GET", path, token=token)
            self.assertEqual(status, 403, (path, body))

    def test_legacy_user_table_without_org_id_can_login_and_create_student(self) -> None:
        legacy_root = self.root / "legacy"
        legacy_root.mkdir()
        legacy_db = legacy_root / "scores.db"
        shutil.copy2(self.db, legacy_db)
        conn = sqlite3.connect(legacy_db)
        try:
            conn.executescript(
                """
                ALTER TABLE users RENAME TO users_with_org;
                CREATE TABLE users(
                    id INTEGER PRIMARY KEY,
                    username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL,
                    student_id INTEGER,
                    active INTEGER NOT NULL DEFAULT 1,
                    must_change_password INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT DEFAULT '',
                    last_login TEXT DEFAULT '',
                    note TEXT DEFAULT ''
                );
                INSERT INTO users(
                    id, username, password_hash, role, student_id, active,
                    must_change_password, created_at, last_login, note
                )
                SELECT id, username, password_hash, role, student_id, active,
                       must_change_password, created_at, last_login, note
                FROM users_with_org;
                DROP TABLE users_with_org;
                """
            )
            conn.commit()
        finally:
            conn.close()

        platform_db = legacy_root / "platform.db"
        roster_path = legacy_root / "teachers.json"
        shutil.copy2(self.platform_db, platform_db)
        shutil.copy2(self.roster_path, roster_path)
        service = AppService(
            APIContext(
                db_path=legacy_db,
                token_secret=b"legacy-secret",
                data_root=legacy_root,
                platform_db_path=platform_db,
                roster_path=roster_path,
            )
        )
        result = service.login("teacher", "teacher-pass")
        self.assertEqual(result["user"]["role"], "teacher")
        self.assertIsNone(result["user"].get("org_id"))

        account = service.create_student_account(
            {
                "id": 1,
                "username": "teacher",
                "role": "teacher",
                "student_id": None,
                "org_id": None,
            },
            {
                "student_id": 12,
                "username": "legacy_student",
                "password": "legacy-pass",
            },
        )
        self.assertEqual(account["account"]["username"], "legacy_student")
        conn = sqlite3.connect(legacy_db)
        try:
            columns = {
                str(row[1]) for row in conn.execute("PRAGMA table_info(users)")
            }
            self.assertNotIn("org_id", columns)
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM users WHERE username='legacy_student'"
                ).fetchone()[0],
                1,
            )
        finally:
            conn.close()

    def test_home_low_hours_excludes_suspended_and_pay_per_lesson(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, _ = self.request("GET", "/api/targets", token=token)
        self.assertEqual(status, 200)
        conn = sqlite3.connect(self.db)
        try:
            conn.execute(
                """INSERT INTO one_to_one_students
                   (id, name, grade, subject, total_hours, status, contact, note, student_id, billing_mode)
                   VALUES
                   (130, '在读课时包少', '初二', '数学', 2, '在读', '', '', 10, '课时包'),
                   (131, '停课课时包零', '初二', '英语', 0, '停课', '', '', 11, '课时包'),
                   (132, '在读按次结算', '初二', '物理', 0, '在读', '', '', 12, '按次')"""
            )
            conn.commit()
        finally:
            conn.close()

        status, body = self.request("GET", "/api/home", token=token)
        self.assertEqual(status, 200, body)
        low_names = {item["name"] for item in body["data"]["low_hours"]}
        self.assertIn("在读课时包少", low_names)
        self.assertNotIn("停课课时包零", low_names)
        self.assertNotIn("在读按次结算", low_names)

    def test_platform_admin_can_manage_teachers_via_miniapp_api(self) -> None:
        teacher_token = self.login("teacher", "teacher-pass")
        status, body = self.request("GET", "/api/admin/teachers", token=teacher_token)
        self.assertEqual(status, 403, body)
        self.assertEqual(body["error"]["code"], "platform_admin_required")

        admin_token = self.login("platform_admin", "platform-pass")
        status, body = self.request("GET", "/api/admin/teachers", token=admin_token)
        self.assertEqual(status, 200, body)
        self.assertTrue(any(item["is_admin"] for item in body["data"]["items"]))
        self.assertIn("summary", body["data"])
        non_admin = [item for item in body["data"]["items"] if not item["is_admin"]]
        self.assertTrue(non_admin)
        self.assertIn("student_count", non_admin[0]["stats"])
        self.assertIn("stage_tag", non_admin[0]["stats"])

        status, body = self.request(
            "POST",
            "/api/admin/teachers",
            token=admin_token,
            payload={
                "display_name": "王老师",
                "username": "way009",
                "password": "way009-pass",
                "personal": False,
                "note": "小程序开通",
            },
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["teacher"]["username"], "way009")

        status, body = self.request(
            "POST",
            "/api/admin/teachers/way009/toggle",
            token=admin_token,
            payload={"active": False},
        )
        self.assertEqual(status, 200, body)
        self.assertFalse(body["data"]["active"])

        status, body = self.request(
            "POST",
            "/api/admin/teachers/way009/toggle",
            token=admin_token,
            payload={"active": True},
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["data"]["active"])

    def test_class_student_leave_keeps_hours_and_shows_leave_feedback(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, cdata = self.request("GET", "/api/courses/1", token=token)
        self.assertEqual(status, 200, cdata)
        cid = cdata["data"]["course"]["class_id"]
        status, _ = self.request(
            "PUT",
            f"/api/classes/{cid}/members",
            token=token,
            payload={"student_ids": [10, 11]},
        )
        self.assertEqual(status, 200)
        status, body = self.request(
            "PUT",
            "/api/courses/1/attendance",
            token=token,
            payload={"leave_student_ids": [10]},
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(body["data"]["course"]["leave_student_ids"], [10])

        self.complete_course(token, 1)
        status, body = self.request(
            "PUT",
            "/api/courses/1/feedback",
            token=token,
            payload={"content": "今日讲了二次函数", "status": "published"},
        )
        self.assertEqual(status, 200, body)

        status, s10 = self.request("GET", "/api/students/10", token=token)
        self.assertEqual(status, 200, s10)
        self.assertEqual(s10["data"]["class_hours_summary"]["leave_lessons"], 1)
        self.assertEqual(s10["data"]["class_hours_summary"]["attended_lessons"], 0)

        status, s11 = self.request("GET", "/api/students/11", token=token)
        self.assertEqual(status, 200, s11)
        self.assertEqual(s11["data"]["class_hours_summary"]["leave_lessons"], 0)
        self.assertEqual(s11["data"]["class_hours_summary"]["attended_lessons"], 1)

        g10 = self.guardian_token(10, "openid-leave-10")
        status, fb10 = self.request("GET", "/api/courses/1/feedback", token=g10)
        self.assertEqual(status, 200, fb10)
        self.assertEqual(fb10["data"]["feedback"]["content"], "本节课已请假")
        self.assertTrue(fb10["data"]["feedback"]["is_leave"])

        g11 = self.guardian_token(11, "openid-attend-11")
        status, fb11 = self.request("GET", "/api/courses/1/feedback", token=g11)
        self.assertEqual(status, 200, fb11)
        self.assertEqual(fb11["data"]["feedback"]["content"], "今日讲了二次函数")

    def test_one_to_one_package_remain_can_be_negative_in_low_hours(self) -> None:
        token = self.login("teacher", "teacher-pass")
        status, created = self.request(
            "POST",
            "/api/one-to-one",
            token=token,
            payload={
                "name": "超上课时学生",
                "grade": "初三",
                "subject": "数学",
                "total_hours": 1,
                "billing_mode": "课时包",
            },
        )
        self.assertEqual(status, 200, created)
        one_id = created["data"]["one_to_one_student"]["id"]
        for i, day in enumerate(("2026-11-18", "2026-11-19", "2026-11-20"), start=1):
            status, plan = self.request(
                "POST",
                "/api/courses",
                token=token,
                payload={
                    "target_type": "一对一",
                    "target_id": one_id,
                    "plan_date": day,
                    "start": f"1{i}:00",
                    "end": f"1{i}:45",
                },
            )
            self.assertEqual(status, 200, plan)
            self.complete_course(token, plan["data"]["course"]["id"])

        status, home = self.request("GET", "/api/home", token=token)
        self.assertEqual(status, 200, home)
        matched = [
            item
            for item in home["data"]["low_hours"]
            if item["id"] == one_id
        ]
        self.assertEqual(len(matched), 1)
        self.assertEqual(matched[0]["remain"], -2)

    def test_writer_settings_templates_and_feedback_generation(self) -> None:
        token = self.login("teacher", "teacher-pass")

        status, initial = self.request(
            "GET", "/api/teacher/writer-settings", token=token
        )
        self.assertEqual(status, 200, initial)
        self.assertFalse(initial["data"]["settings"]["has_api_key"])

        status, bad = self.request(
            "PUT",
            "/api/teacher/writer-settings",
            token=token,
            payload={
                "base_url": "ftp://bad.example.com",
                "api_key": "sk-test1234567890",
                "model_name": "gpt-4o",
            },
        )
        self.assertEqual(status, 400, bad)

        status, saved = self.request(
            "PUT",
            "/api/teacher/writer-settings",
            token=token,
            payload={
                "base_url": "https://relay.example.com/v1/",
                "api_key": "sk-secret9876543210",
                "model_name": "gpt-4o",
            },
        )
        self.assertEqual(status, 200, saved)
        cfg = saved["data"]["settings"]
        self.assertEqual(cfg["base_url"], "https://relay.example.com/v1")
        self.assertTrue(cfg["has_api_key"])
        self.assertNotIn("sk-secret9876543210", json.dumps(saved))
        self.assertIn("3210", cfg["api_key_masked"])

        status, kept = self.request(
            "PUT",
            "/api/teacher/writer-settings",
            token=token,
            payload={
                "base_url": "https://relay.example.com/v1",
                "api_key": "",
                "model_name": "qwen-vl-max",
            },
        )
        self.assertEqual(status, 200, kept)
        self.assertTrue(kept["data"]["settings"]["has_api_key"])
        self.assertEqual(kept["data"]["settings"]["model_name"], "qwen-vl-max")

        status, tpl_list = self.request(
            "GET", "/api/feedback/templates", token=token
        )
        self.assertEqual(status, 200, tpl_list)
        self.assertGreaterEqual(len(tpl_list["data"]["templates"]), 3)

        status, created_tpl = self.request(
            "POST",
            "/api/feedback/templates",
            token=token,
            payload={
                "name": "物理专项模板",
                "prompt_body": "请生成{{学生姓名}}第{{课次}}次{{科目}}反馈（{{日期}}）",
                "is_default": True,
            },
        )
        self.assertEqual(status, 200, created_tpl)
        tpl_id = created_tpl["data"]["template"]["id"]
        self.assertTrue(created_tpl["data"]["template"]["is_default"])

        status, updated_tpl = self.request(
            "PUT",
            f"/api/feedback/templates/{tpl_id}",
            token=token,
            payload={
                "name": "物理专项模板V2",
                "prompt_body": "请生成{{学生姓名}}第{{课次}}次{{科目}}课后反馈",
                "is_default": True,
            },
        )
        self.assertEqual(status, 200, updated_tpl)
        self.assertEqual(updated_tpl["data"]["template"]["name"], "物理专项模板V2")

        self.complete_course(token, 1)

        status, fb_ctx = self.request(
            "GET", "/api/courses/1/feedback", token=token
        )
        self.assertEqual(status, 200, fb_ctx)
        self.assertGreaterEqual(fb_ctx["data"]["course"]["lesson_number"], 1)

        captured_bodies: list[dict] = []

        class _FakeResp:
            def __init__(self, payload: dict) -> None:
                self._raw = json.dumps(payload).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb) -> None:
                return None

        def _fake_urlopen(req, timeout=0):
            captured_bodies.append(json.loads(req.data.decode("utf-8")))
            return _FakeResp(
                {
                    "choices": [
                        {
                            "message": {
                                "content": "【第1次课后反馈】\n板书内容清晰，建议完成课后巩固练习。"
                            }
                        }
                    ]
                }
            )

        with patch.object(miniapp_server, "urlopen", side_effect=_fake_urlopen):
            status, test_res = self.request(
                "POST",
                "/api/teacher/writer-settings/test",
                token=token,
                payload={},
            )
            self.assertEqual(status, 200, test_res)
            self.assertTrue(test_res["data"]["ok"])

            status, gen_res = self.request(
                "POST",
                "/api/courses/1/feedback/generate",
                token=token,
                payload={
                    "template_id": tpl_id,
                    "notes": "牛顿第二定律例题讲解",
                    "images": ["data:image/jpeg;base64,/9j/4AAQSkZJRg=="],
                },
            )
            self.assertEqual(status, 200, gen_res)
            self.assertIn("第1次课后反馈", gen_res["data"]["content"])
            self.assertGreaterEqual(gen_res["data"]["lesson_number"], 1)

        self.assertEqual(len(captured_bodies), 2)
        gen_msg_content = captured_bodies[1]["messages"][1]["content"]
        self.assertIsInstance(gen_msg_content, list)
        self.assertEqual(gen_msg_content[1]["type"], "image_url")
        self.assertIn("第1次", gen_msg_content[0]["text"])

        status, del_res = self.request(
            "DELETE", f"/api/feedback/templates/{tpl_id}", token=token
        )
        self.assertEqual(status, 200, del_res)

    def test_unified_student_entry_creates_one_to_one_with_school_and_syncs_school(
        self,
    ) -> None:
        token = self.login("teacher", "teacher-pass")

        # 1. 在学生名册一步录入学生（含学校、年级）并直接设为一对一
        status, create_res = self.request(
            "POST",
            "/api/students",
            token=token,
            payload={
                "names": "周立航",
                "school": "十一学校",
                "grade": "初三",
                "contact": "13900001111",
                "enable_one_to_one": True,
                "one_to_one": {
                    "enabled": True,
                    "subject": "数学",
                    "billing_mode": "课时包",
                    "total_hours": 12,
                },
            },
        )
        self.assertEqual(status, 200, create_res)
        self.assertEqual(create_res["data"]["added"], 1)
        self.assertEqual(len(create_res["data"]["student_ids"]), 1)
        self.assertEqual(len(create_res["data"]["one_to_one_ids"]), 1)
        stu_id = create_res["data"]["student_ids"][0]
        one_id = create_res["data"]["one_to_one_ids"][0]

        status, targets_res = self.request("GET", "/api/targets", token=token)
        self.assertEqual(status, 200, targets_res)
        one_item = next(
            row
            for row in targets_res["data"]["one_to_one_students"]
            if row["id"] == one_id
        )
        self.assertEqual(one_item["student_id"], stu_id)
        self.assertEqual(one_item["school"], "十一学校")
        self.assertEqual(one_item["grade"], "初三")
        self.assertEqual(one_item["subject"], "数学")
        self.assertEqual(one_item["total_hours"], 12.0)

        # 2. 编辑一对一学生时修改学校，同步回写至学生档案
        status, update_one_res = self.request(
            "PUT",
            f"/api/one-to-one/{one_id}",
            token=token,
            payload={
                "student_id": stu_id,
                "name": "周立航",
                "school": "人大附中",
                "grade": "初三",
                "subject": "数学",
                "total_hours": 12,
                "billing_mode": "课时包",
                "status": "在读",
                "contact": "13900001111",
                "note": "冲刺班一对一",
            },
        )
        self.assertEqual(status, 200, update_one_res)
        self.assertEqual(
            update_one_res["data"]["one_to_one_student"]["school"], "人大附中"
        )

        status, stu_detail = self.request(
            "GET", f"/api/students/{stu_id}", token=token
        )
        self.assertEqual(status, 200, stu_detail)
        self.assertEqual(stu_detail["data"]["student"]["school"], "人大附中")

    def test_wechat_teacher_self_register_and_display_name_update(self) -> None:
        # 1. 新微信首次登录：拿到 bind_ticket
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-new-teacher", "unionid": ""},
        ):
            status, login_res = self.wechat_login()
        self.assertEqual(status, 200, login_res)
        self.assertTrue(login_res["data"]["bind_required"])
        bind_ticket = login_res["data"]["bind_ticket"]

        # 2. 伪造/无效 bind_ticket 必须被拒绝
        status, forged_res = self.request(
            "POST",
            "/api/auth/wechat/register-teacher",
            payload={"bind_ticket": "forged-ticket", "display_name": "林老师"},
        )
        self.assertEqual(status, 401, forged_res)

        # 3. 微信一键开通老师空间并直接登录，无需改密且数据完全隔离
        status, reg_res = self.request(
            "POST",
            "/api/auth/wechat/register-teacher",
            payload={"bind_ticket": bind_ticket, "display_name": "林老师"},
        )
        self.assertEqual(status, 200, reg_res)
        token = reg_res["data"]["token"]
        user = reg_res["data"]["user"]
        self.assertEqual(user["role"], "teacher")
        self.assertEqual(user["display_name"], "林老师")
        self.assertFalse(user["must_change_password"])
        self.assertFalse(user["is_platform_admin"])
        new_username = user["username"]
        self.assertTrue(new_username.startswith("wx_"))

        # 验证隔离：看不到默认老师的学生，可在自己库里新增学生
        status, empty_students = self.request("GET", "/api/students", token=token)
        self.assertEqual(status, 200, empty_students)
        self.assertEqual(empty_students["data"]["items"], [])

        status, add_res = self.request(
            "POST",
            "/api/students",
            token=token,
            payload={"names": "高一新生", "school": "市一中", "grade": "高一"},
        )
        self.assertEqual(status, 200, add_res)
        self.assertEqual(add_res["data"]["added"], 1)

        # 4. 再次点微信一键登录直接进入原老师空间，且重放 bind_ticket 幂等不重复建库
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-new-teacher", "unionid": ""},
        ):
            status, again_res = self.wechat_login()
        self.assertEqual(status, 200, again_res)
        self.assertNotIn("bind_required", again_res["data"])
        self.assertEqual(again_res["data"]["user"]["username"], new_username)
        self.assertEqual(again_res["data"]["user"]["display_name"], "林老师")

        status, replay_res = self.request(
            "POST",
            "/api/auth/wechat/register-teacher",
            payload={"bind_ticket": bind_ticket, "display_name": "另一名字"},
        )
        self.assertEqual(status, 200, replay_res)
        self.assertEqual(replay_res["data"]["user"]["username"], new_username)

        # 5. 修改显示称呼并从 GET /api/me 读回
        status, rename_res = self.request(
            "PUT",
            "/api/account/display-name",
            token=token,
            payload={"display_name": "林数学老师"},
        )
        self.assertEqual(status, 200, rename_res)
        self.assertEqual(rename_res["data"]["display_name"], "林数学老师")

        status, me_res = self.request("GET", "/api/me", token=token)
        self.assertEqual(status, 200, me_res)
        self.assertEqual(me_res["data"]["display_name"], "林数学老师")

        # 6. 平台管理员可在列表看到这位自主开通的老师，并可随时停用
        admin_token = self.login("platform_admin", "platform-pass")
        status, admin_list = self.request(
            "GET", "/api/admin/teachers", token=admin_token
        )
        self.assertEqual(status, 200, admin_list)
        created_entry = next(
            (
                item
                for item in admin_list["data"]["items"]
                if item["username"] == new_username
            ),
            None,
        )
        self.assertIsNotNone(created_entry)
        self.assertTrue(created_entry["personal"])
        self.assertEqual(created_entry["display_name"], "林数学老师")
        slug = created_entry["slug"]

        status, toggle_res = self.request(
            "POST",
            f"/api/admin/teachers/{slug}/toggle",
            token=admin_token,
            payload={"active": False},
        )
        self.assertEqual(status, 200, toggle_res)

        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-new-teacher", "unionid": ""},
        ):
            status, disabled_res = self.wechat_login()
        self.assertEqual(status, 401, disabled_res)
        self.assertEqual(disabled_res["error"]["code"], "inactive_user")

        # 7. 已绑定学生账号的微信不能自助开通覆盖
        with patch.object(
            AppService,
            "_wechat_code_to_session",
            return_value={"openid": "openid-bound-stu", "unionid": ""},
        ):
            _, stu_login = self.wechat_login()
            stu_ticket = stu_login["data"]["bind_ticket"]
            status, _ = self.bind_wechat(stu_ticket, "student_a", "student-pass")
            self.assertEqual(status, 200)
            status, conflict_res = self.request(
                "POST",
                "/api/auth/wechat/register-teacher",
                payload={"bind_ticket": stu_ticket, "display_name": "越权老师"},
            )
            self.assertEqual(status, 409, conflict_res)
            self.assertEqual(conflict_res["error"]["code"], "wechat_already_bound")

        # 8. 限流保护：同一 IP 短时间超过上限返回 429（前面已注册 1 次）
        with patch.object(miniapp_server, "TEACHER_REGISTER_RATE_MAX_REQUESTS", 2):
            t1 = miniapp_server.issue_wechat_bind_ticket("openid-rate-1", b"test-secret")
            t2 = miniapp_server.issue_wechat_bind_ticket("openid-rate-2", b"test-secret")
            s1, r1 = self.request(
                "POST",
                "/api/auth/wechat/register-teacher",
                payload={"bind_ticket": t1, "display_name": "限流一号"},
            )
            self.assertEqual(s1, 200, r1)
            s2, r2 = self.request(
                "POST",
                "/api/auth/wechat/register-teacher",
                payload={"bind_ticket": t2, "display_name": "限流二号"},
            )
            self.assertEqual(s2, 429, r2)
            self.assertEqual(r2["error"]["code"], "register_rate_limited")


if __name__ == "__main__":
    unittest.main()
