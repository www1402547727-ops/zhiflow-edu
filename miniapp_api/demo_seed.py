from __future__ import annotations

import argparse
import getpass
import json
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from miniapp_api.server import hash_password
from sqlite_factory import sqlite_connection


DEMO_GUARDIAN_OPENID = "demo-parent-openid"


def _create_platform_database(
    path: Path,
    *,
    db_slug: str,
    teacher_username: str,
    student_username: str,
) -> None:
    conn = sqlite_connection(path, timeout=15)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS teacher_notice_consents(
                username TEXT NOT NULL COLLATE NOCASE,
                version TEXT NOT NULL,
                accepted_at TEXT NOT NULL,
                PRIMARY KEY(username, version)
            );
            CREATE TABLE IF NOT EXISTS audit_logs(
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
            CREATE TABLE IF NOT EXISTS wechat_bindings(
                openid TEXT PRIMARY KEY,
                unionid TEXT NOT NULL DEFAULT '',
                user_id INTEGER NOT NULL,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                db_slug TEXT NOT NULL DEFAULT 'default',
                created_at TEXT NOT NULL,
                last_login TEXT NOT NULL DEFAULT ''
            );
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
            """
        )
        conn.execute(
            """INSERT OR IGNORE INTO student_profiles(
                   id, display_name, grade, school, status, created_at, updated_at
               ) VALUES(1,?,?,?,?,?,?)""",
            (
                "演示学生甲",
                "初三",
                "演示中学",
                "active",
                "2026-01-01 00:00:00",
                "2026-01-01 00:00:00",
            ),
        )
        conn.execute(
            """INSERT OR IGNORE INTO wechat_bindings(
                   openid, unionid, user_id, username, db_slug,
                   created_at, last_login
               ) VALUES(?,?,?,?,?,?,?)""",
            (
                DEMO_GUARDIAN_OPENID,
                "",
                2,
                student_username,
                db_slug,
                "2026-01-01 00:00:00",
                "",
            ),
        )
        conn.execute(
            """INSERT OR IGNORE INTO guardian_wechat_links(
                   openid, unionid, profile_id, db_slug, user_id, username,
                   local_student_id, teacher_username, active, created_at,
                   last_login
               ) VALUES(?,?,?,?,?,?,?,?,1,?,'')""",
            (
                DEMO_GUARDIAN_OPENID,
                "",
                1,
                db_slug,
                2,
                student_username,
                10,
                teacher_username,
                "2026-01-01 00:00:00",
            ),
        )
        conn.commit()
    finally:
        conn.close()


def _safe_slug(value: str) -> str:
    text = re.sub(r"[^0-9a-zA-Z_]+", "_", str(value or "").strip().lower()).strip("_")
    if not text:
        raise ValueError("数据标识不能为空")
    return text[:40]


def _create_teacher_database(
    path: Path,
    teacher_password: str,
    student_password: str,
    *,
    teacher_username: str = "demo_teacher",
    student_username: str = "demo_student",
) -> None:
    today = date.today()
    tomorrow = today + timedelta(days=1)
    last_week = today - timedelta(days=7)
    last_month = today - timedelta(days=30)
    exam_dates = [
        today - timedelta(days=150),
        today - timedelta(days=120),
        today - timedelta(days=90),
        today - timedelta(days=60),
        today - timedelta(days=30),
        today - timedelta(days=7),
    ]
    conn = sqlite_connection(path, timeout=15)
    try:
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
                student_id INTEGER,
                default_lesson_fee REAL NOT NULL DEFAULT 0,
                billing_mode TEXT NOT NULL DEFAULT '课时包'
            );
            CREATE TABLE lesson_charges(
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
            CREATE TABLE course_feedback(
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
            CREATE TABLE course_feedback_recipients(
                id INTEGER PRIMARY KEY,
                feedback_id INTEGER NOT NULL,
                student_id INTEGER NOT NULL,
                target_type TEXT NOT NULL,
                target_id INTEGER,
                UNIQUE(feedback_id, student_id)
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
                    1,
                    teacher_username,
                    hash_password(teacher_password),
                    "teacher",
                    None,
                    None,
                    1,
                    0,
                    "",
                    "",
                    "本地演示老师",
                ),
                (
                    2,
                    student_username,
                    hash_password(student_password),
                    "student",
                    None,
                    10,
                    1,
                    0,
                    "",
                    "",
                    "本地演示学生",
                ),
            ],
        )
        conn.executemany(
            "INSERT INTO students VALUES(?,?,?,?,?,?,?,?)",
            [
                (10, "演示学生甲", "", "初三", "演示中学", "", "在读", ""),
                (11, "演示学生乙", "", "初三", "演示中学", "", "在读", ""),
                (12, "演示学生丙", "", "初三", "演示中学", "", "在读", ""),
                (13, "演示学生丁", "", "初三", "演示中学", "", "在读", ""),
            ],
        )
        conn.executemany(
            "INSERT INTO classes VALUES(?,?,?,?,?,?,?)",
            [
                (20, "演示数学一班", "初三", "数学", 0, "", "班课"),
                (21, "演示数学二班", "初三", "数学", 0, "", "班课"),
            ],
        )
        conn.executemany(
            "INSERT INTO class_members(class_id, student_id) VALUES(?,?)",
            [(20, 10), (20, 11), (21, 12), (21, 13)],
        )
        conn.executemany(
            """INSERT INTO one_to_one_students(
                   id, name, grade, subject, total_hours, status, contact,
                   note, student_id, default_lesson_fee, billing_mode
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (30, "演示学生甲", "初三", "数学", 10, "在读", "", "演示一对一", 10, 120, "按次"),
                (31, "演示学生丙", "初三", "数学", 8, "在读", "", "演示一对一", 12, 150, "课时包"),
                (32, "演示学生丁", "初三", "数学", 6, "在读", "", "演示一对一", 13, 100, "按次"),
            ],
        )
        conn.executemany(
            "INSERT INTO teaching_locations VALUES(?,?,?,?,?)",
            [
                (1, "演示校区 A", 1, "", ""),
                (2, "演示校区 B", 1, "", ""),
            ],
        )
        conn.executemany(
            """INSERT INTO plans
               (id, class_id, student_id, target_type, plan_date, start, end,
                subject, location, location_id, status, note, completed_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (1, 20, None, "班级", str(today), "09:00", "10:30", "数学", "演示校区 A", 1, "待上课", "", "", ""),
                (2, None, 30, "一对一", str(today), "11:00", "12:00", "数学", "演示校区 A", 1, "待上课", "", "", ""),
                (3, 21, None, "班级", str(tomorrow), "14:00", "15:30", "英语", "演示校区 B", 2, "待上课", "", "", ""),
                (4, None, 30, "一对一", str(last_week), "11:00", "12:00", "数学", "演示校区 A", 1, "已上课", "", str(last_week), str(last_week)),
                (5, None, 30, "一对一", str(last_month), "11:00", "12:00", "数学", "演示校区 A", 1, "已上课", "", str(last_month), str(last_month)),
                (6, 20, None, "班级", str(last_month), "09:00", "10:30", "数学", "演示校区 A", 1, "已上课", "", str(last_month), str(last_month)),
            ],
        )
        conn.executemany(
            """INSERT INTO lessons
               (id, class_id, student_id, lesson_date, start, end, hours, content,
                mastery, homework, note, plan_id, target_type, subject, location, location_id)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (1, 20, None, str(last_week), "09:00", "10:30", 1, "演示课程", "良好", "", "", None, "班级", "数学", "演示校区 A", 1),
                (2, None, 30, str(last_month), "11:00", "12:00", 1, "演示一对一", "良好", "", "", None, "一对一", "数学", "演示校区 A", 1),
            ],
        )
        conn.executemany(
            """INSERT INTO course_feedback(
                   id, plan_id, teacher_user_id, content, status,
                   created_at, updated_at, published_at
               ) VALUES(?,?,?,?,?,?,?,?)""",
            [
                (
                    1,
                    4,
                    1,
                    "这节课重点复习了二次函数图像与参数关系。课堂练习完成度不错，已经能主动画草图判断开口和顶点；下一步继续巩固含参数的分类讨论，做题时把条件先圈出来。",
                    "published",
                    str(last_week),
                    str(last_week),
                    str(last_week),
                ),
                (
                    2,
                    5,
                    1,
                    "本周一对一主要梳理一次函数应用题。读题速度比之前更稳，但列式后容易漏写单位。已经约定每次完成后用半分钟检查单位和取值范围。",
                    "published",
                    str(last_month),
                    str(last_month),
                    str(last_month),
                ),
                (
                    3,
                    6,
                    1,
                    "班课整体配合度很好，基础题正确率稳定。几何证明的书写还需要更规范，下一次课会安排两道证明题做步骤训练。",
                    "published",
                    str(last_month),
                    str(last_month),
                    str(last_month),
                ),
            ],
        )
        conn.executemany(
            """INSERT INTO course_feedback_recipients(
                   id, feedback_id, student_id, target_type, target_id
               ) VALUES(?,?,?,?,?)""",
            [
                (1, 1, 10, "一对一", 30),
                (2, 2, 10, "一对一", 30),
                (3, 3, 10, "班级", 20),
                (4, 3, 11, "班级", 20),
            ],
        )
        conn.executemany(
            """INSERT INTO lesson_charges(
                   id, plan_id, one_to_one_id, student_id, subject,
                   lesson_date, start, amount, status, paid_at, note,
                   created_by, created_at, updated_at
               ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (
                    1,
                    4,
                    30,
                    10,
                    "数学",
                    str(last_week),
                    "11:00",
                    120,
                    "已收",
                    str(last_week),
                    "",
                    1,
                    str(last_week),
                    str(last_week),
                ),
                (
                    2,
                    5,
                    30,
                    10,
                    "数学",
                    str(last_month),
                    "11:00",
                    120,
                    "未收",
                    "",
                    "",
                    1,
                    str(last_month),
                    str(last_month),
                ),
            ],
        )
        conn.executemany(
            "INSERT INTO exam_categories(id, name, sort) VALUES(?,?,?)",
            [(1, "月考", 1), (2, "期中", 2), (3, "期末", 3), (4, "模拟", 4)],
        )
        conn.executemany(
            """INSERT INTO exams
               (id, name, exam_date, subject, full_score, class_id, category,
                school, grade, paper)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            [
                (40, "演示九月月考", str(exam_dates[0]), "数学", 100, None, "月考", "演示中学", "初三", ""),
                (41, "演示十月月考", str(exam_dates[1]), "数学", 120, None, "月考", "演示中学", "初三", ""),
                (42, "演示第一次模拟", str(exam_dates[2]), "数学", 120, None, "模拟", "演示中学", "初三", ""),
                (43, "演示期中考试", str(exam_dates[3]), "数学", 100, None, "期中", "演示中学", "初三", ""),
                (44, "演示第二次模拟", str(exam_dates[4]), "数学", 120, None, "模拟", "演示中学", "初三", ""),
                (45, "演示阶段测试", str(exam_dates[5]), "数学", 120, None, "月考", "演示中学", "初三", ""),
            ],
        )
        conn.executemany(
            """INSERT INTO scores
               (id, student_id, exam_id, score, wrong_qs, reasons, knowledge,
                paper, sheet, note, status)
               VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            [
                (50, 10, 40, 82, "7,10", "审题", "有理数", "", "", "基础题步骤需要更完整", "已录入"),
                (51, 10, 41, 96, "12,18", "计算", "一次函数", "", "", "函数图像判断不稳", "已录入"),
                (52, 10, 42, 104, "9,20", "步骤", "二次函数", "", "", "综合题思路已形成", "已录入"),
                (53, 10, 44, 85, "4,11", "审题", "几何证明", "", "", "证明题条件漏读", "已录入"),
                (54, 10, 45, 111, "16", "步骤", "综合应用", "", "", "压轴题计算失误", "已录入"),
                (55, 11, 40, 75, "5,8,14", "计算", "有理数", "", "", "计算准确率需要提升", "已录入"),
                (56, 11, 41, 88, "3,15", "审题", "一次函数", "", "", "读题速度偏慢", "已录入"),
                (57, 11, 42, 96, "8,19", "计算", "二次函数", "", "", "中档题进步明显", "已录入"),
                (58, 11, 43, 78, "6,12", "步骤", "全等三角形", "", "", "几何书写需要规范", "已录入"),
                (59, 11, 44, 102, "10,21", "审题", "函数综合", "", "", "综合题完成度提高", "已录入"),
                (60, 11, 45, 108, "14", "计算", "综合应用", "", "", "最后一道题丢步骤分", "已录入"),
                (61, 12, 40, 91, "9", "步骤", "有理数", "", "", "基础扎实", "已录入"),
                (62, 12, 41, 105, "7,17", "审题", "一次函数", "", "", "错题集中在应用题", "已录入"),
                (63, 12, 42, 101, "11,18", "计算", "二次函数", "", "", "计算速度影响发挥", "已录入"),
                (64, 12, 43, 88, "5,13", "步骤", "几何证明", "", "", "证明过程缺少依据", "已录入"),
                (65, 12, 44, 109, "15,22", "审题", "函数综合", "", "", "整体表现稳定", "已录入"),
                (66, 12, 45, 114, "18", "步骤", "综合应用", "", "", "压轴题只丢小步骤", "已录入"),
                (67, 13, 40, 65, "2,6,11,15", "计算", "有理数", "", "", "基础计算需要巩固", "已录入"),
                (68, 13, 41, 76, "4,9,16", "审题", "一次函数", "", "", "函数概念还需复习", "已录入"),
                (69, 13, 42, 84, "7,13,20", "步骤", "二次函数", "", "", "解题步骤逐渐完整", "已录入"),
                (70, 13, 43, 72, "5,10,14", "计算", "全等三角形", "", "", "几何基础题失分较多", "已录入"),
                (71, 13, 44, None, "", "", "", "", "", "当天身体不适未参加", "缺考"),
                (72, 13, 45, 98, "12,19", "步骤", "综合应用", "", "", "近期成绩明显提升", "已录入"),
            ],
        )
        conn.executemany(
            """INSERT INTO hour_transactions
               (id, student_id, transaction_type, hours_delta, occurred_at,
                note, created_at, created_by)
               VALUES(?,?,?,?,?,?,?,?)""",
            [
                (1, 30, "初始购买", 10, str(today), "演示课时包", str(today), 1),
                (2, 30, "已使用", -1, str(last_month), "演示上课", str(last_month), 1),
                (3, 31, "初始购买", 8, str(today), "演示课时包", str(today), 1),
            ],
        )
        conn.commit()
    finally:
        conn.close()


def seed(
    root: Path,
    teacher_password: str,
    student_password: str,
    *,
    slug: str = "default",
    teacher_username: str = "demo_teacher",
    student_username: str = "demo_student",
    review_mode: bool = False,
) -> None:
    root.mkdir(parents=True, exist_ok=True)
    safe_slug = _safe_slug(slug)
    teacher_name = str(teacher_username or "").strip()
    student_name = str(student_username or "").strip()
    if not teacher_name or not student_name:
        raise ValueError("老师账号和学生账号不能为空")
    if safe_slug == "default":
        data_dir = root
    else:
        data_dir = root / "teachers" / safe_slug
    data_dir.mkdir(parents=True, exist_ok=True)
    photos = data_dir / "photos"
    photos.mkdir(exist_ok=True)
    _create_teacher_database(
        data_dir / "scores.db",
        teacher_password,
        student_password,
        teacher_username=teacher_name,
        student_username=student_name,
    )
    _create_platform_database(
        root / "platform.db",
        db_slug=safe_slug,
        teacher_username=teacher_name,
        student_username=student_name,
    )
    roster = {
        "version": 1,
        "teachers": [
            {
                "username": teacher_name,
                "slug": safe_slug,
                "active": True,
                "is_admin": False,
                "display_name": "演示老师",
                "review_mode": bool(review_mode or safe_slug != "default"),
            }
        ],
        "usernames": {
            teacher_name: safe_slug,
            student_name: safe_slug,
        },
        "settings": {"teachers_can_create_students": True},
    }
    (root / "teachers.json").write_text(
        json.dumps(roster, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="生成本地小程序联调假数据")
    parser.add_argument("--root", required=True)
    parser.add_argument(
        "--teacher-password",
        default="",
        help="不传则交互输入，避免把密码写进命令历史",
    )
    parser.add_argument(
        "--student-password",
        default="",
        help="不传则交互输入，避免把密码写进命令历史",
    )
    parser.add_argument("--slug", default="default")
    parser.add_argument("--teacher-username", default="demo_teacher")
    parser.add_argument("--student-username", default="demo_student")
    parser.add_argument("--review-mode", action="store_true")
    args = parser.parse_args()
    teacher_password = args.teacher_password or getpass.getpass("审核老师密码: ")
    student_password = args.student_password or getpass.getpass("审核学生密码: ")
    if not teacher_password or not student_password:
        parser.error("审核账号密码不能为空")
    seed(
        Path(args.root),
        teacher_password,
        student_password,
        slug=args.slug,
        teacher_username=args.teacher_username,
        student_username=args.student_username,
        review_mode=args.review_mode,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
