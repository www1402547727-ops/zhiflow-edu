from __future__ import annotations

import io
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from tools import excel_import


def _column_name(index: int) -> str:
    value = index + 1
    result = ""
    while value:
        value, remainder = divmod(value - 1, 26)
        result = chr(65 + remainder) + result
    return result


def _xlsx(rows: list[list[str]]) -> bytes:
    template = excel_import.build_template("students")
    source = zipfile.ZipFile(io.BytesIO(template))
    parts = {
        name: source.read(name)
        for name in source.namelist()
    }
    source.close()
    row_xml = []
    for row_index, row in enumerate(rows, start=1):
        cells = []
        for column_index, value in enumerate(row):
            ref = f"{_column_name(column_index)}{row_index}"
            cells.append(
                f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>'
            )
        row_xml.append(f'<row r="{row_index}">{"".join(cells)}</row>')
    parts["xl/worksheets/sheet1.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(row_xml)}</sheetData>'
        "</worksheet>"
    ).encode("utf-8")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return output.getvalue()


class ExcelImportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.db = self.root / "scores.db"
        conn = sqlite3.connect(self.db)
        try:
            conn.executescript(
                """
                CREATE TABLE students(
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    class_name TEXT DEFAULT '',
                    grade TEXT DEFAULT '',
                    school TEXT DEFAULT '',
                    contact TEXT DEFAULT '',
                    status TEXT DEFAULT '在读',
                    note TEXT DEFAULT ''
                );
                CREATE TABLE classes(
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE
                );
                CREATE TABLE class_members(
                    class_id INTEGER NOT NULL,
                    student_id INTEGER NOT NULL,
                    UNIQUE(class_id, student_id)
                );
                CREATE TABLE exams(
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    exam_date TEXT,
                    subject TEXT,
                    full_score REAL DEFAULT 100
                );
                CREATE TABLE scores(
                    id INTEGER PRIMARY KEY,
                    student_id INTEGER,
                    exam_id INTEGER,
                    score REAL,
                    wrong_qs TEXT DEFAULT '',
                    reasons TEXT DEFAULT '',
                    knowledge TEXT DEFAULT '',
                    paper TEXT DEFAULT '',
                    sheet TEXT DEFAULT '',
                    note TEXT DEFAULT '',
                    status TEXT DEFAULT ''
                );
                CREATE UNIQUE INDEX idx_scores_exam_student
                    ON scores(exam_id, student_id);
                INSERT INTO classes(id, name) VALUES(1, '初三数学班');
                INSERT INTO students(
                    id, name, grade, school, contact, status
                ) VALUES(10, '甲同学', '初三', '第一中学', '', '在读');
                INSERT INTO exams(
                    id, name, exam_date, subject, full_score
                ) VALUES(20, '十月月考', '2026-10-01', '数学', 120);
                """
            )
            conn.commit()
        finally:
            conn.close()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_template_round_trip_has_expected_headers(self) -> None:
        for kind in ("students", "grades"):
            rows = excel_import.read_xlsx_rows(excel_import.build_template(kind))
            self.assertEqual(rows[0], excel_import.template_headers(kind))

    def test_student_import_reuses_existing_and_joins_class(self) -> None:
        data = _xlsx(
            [
                ["姓名", "学校", "年级", "联系方式", "班级"],
                ["甲同学", "第一中学", "初三", "", "初三数学班"],
                ["乙同学", "第一中学", "初三", "13800000000", "初三数学班"],
            ]
        )
        existing = [
            {
                "id": 10,
                "name": "甲同学",
                "school": "第一中学",
                "grade": "初三",
            }
        ]
        preview = excel_import.preview_students(
            data,
            valid_classes={"初三数学班"},
            existing_students=existing,
        )
        self.assertTrue(preview.valid, preview.errors)
        conn = sqlite3.connect(self.db)
        try:
            conn.row_factory = sqlite3.Row
            result = excel_import.apply_student_preview(conn, preview)
            conn.commit()
            self.assertEqual(result["added"], 1)
            self.assertEqual(result["reused"], 1)
            self.assertEqual(result["joined"], 2)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM class_members").fetchone()[0],
                2,
            )
        finally:
            conn.close()

    def test_student_import_reports_row_column_for_missing_class(self) -> None:
        data = _xlsx(
            [
                ["姓名", "学校", "年级", "联系方式", "班级"],
                ["乙同学", "第一中学", "初三", "", "不存在的班级"],
            ]
        )
        preview = excel_import.preview_students(
            data,
            valid_classes={"初三数学班"},
        )
        self.assertFalse(preview.valid)
        self.assertEqual(preview.errors[0]["row"], 2)
        self.assertEqual(preview.errors[0]["column"], "班级")

    def test_student_import_reports_duplicate_row(self) -> None:
        data = _xlsx(
            [
                ["姓名", "学校", "年级", "联系方式", "班级"],
                ["乙同学", "第一中学", "初三", "", ""],
                ["乙同学", "第一中学", "初三", "", ""],
            ]
        )
        preview = excel_import.preview_students(data)
        self.assertFalse(preview.valid)
        self.assertEqual(preview.errors[0]["row"], 3)
        self.assertEqual(preview.errors[0]["column"], "姓名")

    def test_grade_import_updates_without_duplicate_and_keeps_media(self) -> None:
        conn = sqlite3.connect(self.db)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute(
                """INSERT INTO scores(
                       student_id, exam_id, score, paper, sheet, status
                   ) VALUES(?,?,?,?,?,?)""",
                (10, 20, 80, "shared.jpg", "sheet.jpg", "已录入"),
            )
            conn.commit()
        finally:
            conn.close()
        data = _xlsx(
            [
                [
                    "学生姓名",
                    "学校",
                    "年级",
                    "考试名称",
                    "考试日期",
                    "科目",
                    "满分",
                    "得分",
                    "状态",
                    "错题",
                    "错因",
                    "知识点",
                    "分析",
                ],
                [
                    "甲同学",
                    "第一中学",
                    "初三",
                    "十月月考",
                    "2026-10-01",
                    "数学",
                    "120",
                    "105",
                    "已录入",
                    "12",
                    "审题",
                    "函数",
                    "已订正",
                ],
            ]
        )
        preview = excel_import.preview_grades(
            data,
            students=[
                {
                    "id": 10,
                    "name": "甲同学",
                    "school": "第一中学",
                    "grade": "初三",
                }
            ],
            exams=[
                {
                    "id": 20,
                    "name": "十月月考",
                    "exam_date": "2026-10-01",
                    "subject": "数学",
                    "full_score": 120,
                }
            ],
        )
        self.assertTrue(preview.valid, preview.errors)
        conn = sqlite3.connect(self.db)
        try:
            conn.row_factory = sqlite3.Row
            result = excel_import.apply_grade_preview(conn, preview)
            conn.commit()
            row = conn.execute(
                """SELECT score, paper, sheet, knowledge
                   FROM scores WHERE exam_id=20 AND student_id=10"""
            ).fetchone()
            self.assertEqual(result, {"created": 0, "updated": 1})
            self.assertEqual(row["score"], 105)
            self.assertEqual(row["paper"], "shared.jpg")
            self.assertEqual(row["sheet"], "sheet.jpg")
            self.assertEqual(row["knowledge"], "函数")
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0], 1
            )
        finally:
            conn.close()

    def test_grade_import_reports_invalid_status_column(self) -> None:
        data = _xlsx(
            [
                ["学生姓名", "考试名称", "考试日期", "科目", "状态"],
                ["甲同学", "十月月考", "2026-10-01", "数学", "待定"],
            ]
        )
        preview = excel_import.preview_grades(
            data,
            students=[
                {
                    "id": 10,
                    "name": "甲同学",
                    "school": "",
                    "grade": "",
                }
            ],
            exams=[
                {
                    "id": 20,
                    "name": "十月月考",
                    "exam_date": "2026-10-01",
                    "subject": "数学",
                    "full_score": 120,
                }
            ],
        )
        self.assertFalse(preview.valid)
        self.assertEqual(preview.errors[0]["row"], 2)
        self.assertEqual(preview.errors[0]["column"], "状态")


if __name__ == "__main__":
    unittest.main()
