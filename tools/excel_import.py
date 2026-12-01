"""不依赖第三方库的轻量 .xlsx 读取与导入预检。"""

from __future__ import annotations

import io
import posixpath
import re
import sqlite3
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from xml.sax.saxutils import escape


MAX_XLSX_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
NS = {
    "main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pkg": "http://schemas.openxmlformats.org/package/2006/relationships",
}


class ExcelImportError(ValueError):
    pass


@dataclass
class ImportPreview:
    rows: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    ignored_blank_rows: int = 0

    @property
    def valid(self) -> bool:
        return not self.errors


def _column_index(reference: str) -> int:
    match = re.match(r"([A-Z]+)", str(reference or "").upper())
    if not match:
        return -1
    value = 0
    for char in match.group(1):
        value = value * 26 + ord(char) - 64
    return value - 1


def _xml_text(node: ElementTree.Element | None) -> str:
    if node is None:
        return ""
    return "".join(node.itertext()).strip()


def _shared_strings(archive: zipfile.ZipFile) -> list[str]:
    try:
        root = ElementTree.fromstring(archive.read("xl/sharedStrings.xml"))
    except KeyError:
        return []
    return [
        _xml_text(item)
        for item in root.findall("main:si", NS)
    ]


def _first_sheet_path(archive: zipfile.ZipFile) -> str:
    try:
        workbook = ElementTree.fromstring(archive.read("xl/workbook.xml"))
        rels = ElementTree.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        first = workbook.find("main:sheets/main:sheet", NS)
        relation_id = first.get(f"{{{NS['rel']}}}id") if first is not None else ""
        for relation in rels.findall("pkg:Relationship", NS):
            if relation.get("Id") == relation_id:
                target = str(relation.get("Target") or "")
                target = target.lstrip("/")
                if not target.startswith("xl/"):
                    target = posixpath.normpath(posixpath.join("xl", target))
                return target
    except (KeyError, ElementTree.ParseError):
        pass
    return "xl/worksheets/sheet1.xml"


def read_xlsx_rows(data: bytes) -> list[list[str]]:
    if not data:
        raise ExcelImportError("文件为空")
    if len(data) > MAX_XLSX_BYTES:
        raise ExcelImportError("Excel 文件不能超过 10MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ExcelImportError("不是有效的 .xlsx 文件，旧版 .xls 请先另存为 .xlsx") from exc
    with archive:
        total = sum(item.file_size for item in archive.infolist())
        if total > MAX_UNCOMPRESSED_BYTES:
            raise ExcelImportError("Excel 解压后内容过大")
        shared = _shared_strings(archive)
        try:
            sheet = ElementTree.fromstring(archive.read(_first_sheet_path(archive)))
        except (KeyError, ElementTree.ParseError) as exc:
            raise ExcelImportError("Excel 中找不到可读取的工作表") from exc
        rows: list[list[str]] = []
        for row_node in sheet.findall(".//main:sheetData/main:row", NS):
            cells: dict[int, str] = {}
            max_index = -1
            for cell in row_node.findall("main:c", NS):
                index = _column_index(str(cell.get("r") or ""))
                if index < 0:
                    continue
                value_type = str(cell.get("t") or "")
                value_node = cell.find("main:v", NS)
                if value_type == "inlineStr":
                    value = _xml_text(cell.find("main:is", NS))
                else:
                    value = _xml_text(value_node)
                    if value_type == "s" and value:
                        try:
                            value = shared[int(value)]
                        except (IndexError, ValueError):
                            value = ""
                    elif value_type == "b":
                        value = "是" if value == "1" else "否"
                cells[index] = value.strip()
                max_index = max(max_index, index)
            if max_index < 0:
                rows.append([])
            else:
                rows.append([cells.get(index, "") for index in range(max_index + 1)])
        return rows


def _normalize_header(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).replace("＊", "*")


def _table(rows: list[list[str]]) -> tuple[list[str], list[tuple[int, list[str]]]]:
    if not rows:
        raise ExcelImportError("Excel 没有内容")
    header_index = next(
        (index for index, row in enumerate(rows) if any(str(cell).strip() for cell in row)),
        None,
    )
    if header_index is None:
        raise ExcelImportError("Excel 没有表头")
    headers = [_normalize_header(cell) for cell in rows[header_index]]
    data_rows = [
        (index + 1, row)
        for index, row in enumerate(rows[header_index + 1 :], start=header_index + 1)
    ]
    return headers, data_rows


def _cell(row: list[str], headers: list[str], name: str) -> str:
    try:
        index = headers.index(name)
    except ValueError:
        return ""
    return str(row[index] if index < len(row) else "").strip()


def preview_students(
    data: bytes,
    *,
    valid_classes: set[str] | None = None,
    existing_students: list[dict[str, Any]] | None = None,
) -> ImportPreview:
    headers, rows = _table(read_xlsx_rows(data))
    if "姓名" not in headers:
        raise ExcelImportError("学生表缺少必填列：姓名")
    allowed = {str(item).strip() for item in (valid_classes or set()) if str(item).strip()}
    existing = list(existing_students or [])
    preview = ImportPreview()
    seen: set[tuple[str, str, str]] = set()
    for row_number, row in rows:
        if not any(str(cell).strip() for cell in row):
            preview.ignored_blank_rows += 1
            continue
        name = _cell(row, headers, "姓名")
        school = _cell(row, headers, "学校")
        grade = _cell(row, headers, "年级")
        contact = _cell(row, headers, "联系方式")
        class_text = _cell(row, headers, "班级")
        class_names = [
            item.strip()
            for item in re.split(r"[,，、;；]+", class_text)
            if item.strip()
        ]
        if not name:
            preview.errors.append(
                {"row": row_number, "column": "姓名", "message": "姓名不能为空"}
            )
            continue
        key = (name, school, grade)
        if key in seen:
            preview.errors.append(
                {
                    "row": row_number,
                    "column": "姓名",
                    "message": "表内出现重复的姓名/学校/年级",
                }
            )
            continue
        seen.add(key)
        missing_classes = [item for item in class_names if item not in allowed]
        if missing_classes:
            preview.errors.append(
                {
                    "row": row_number,
                    "column": "班级",
                    "message": "找不到班级：" + "、".join(missing_classes),
                }
            )
            continue
        candidates = [
            item
            for item in existing
            if str(item.get("name") or "").strip() == name
            and (not school or str(item.get("school") or "").strip() == school)
            and (not grade or str(item.get("grade") or "").strip() == grade)
        ]
        if len(candidates) > 1:
            preview.errors.append(
                {
                    "row": row_number,
                    "column": "姓名",
                    "message": "系统中存在多个同名同校同年级学生，请先清理重复档案",
                }
            )
            continue
        preview.rows.append(
            {
                "row": row_number,
                "name": name,
                "school": school,
                "grade": grade,
                "contact": contact,
                "classes": class_names,
                "existing_student_id": (
                    int(candidates[0]["id"]) if candidates else None
                ),
            }
        )
    return preview


def _score_value(value: str) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError as exc:
        raise ValueError("必须是数字") from exc


def preview_grades(
    data: bytes,
    *,
    students: list[dict[str, Any]],
    exams: list[dict[str, Any]],
) -> ImportPreview:
    headers, rows = _table(read_xlsx_rows(data))
    required = ["学生姓名", "考试名称", "考试日期", "科目"]
    missing_headers = [name for name in required if name not in headers]
    if missing_headers:
        raise ExcelImportError("成绩表缺少必填列：" + "、".join(missing_headers))
    student_map = {
        (str(item.get("name") or "").strip(), str(item.get("school") or "").strip(), str(item.get("grade") or "").strip()): int(item["id"])
        for item in students
    }
    exam_map = {
        (
            str(item.get("name") or "").strip(),
            str(item.get("exam_date") or "").strip(),
            str(item.get("subject") or "").strip(),
        ): item
        for item in exams
    }
    preview = ImportPreview()
    seen: set[tuple[int, int]] = set()
    for row_number, row in rows:
        if not any(str(cell).strip() for cell in row):
            preview.ignored_blank_rows += 1
            continue
        name = _cell(row, headers, "学生姓名")
        school = _cell(row, headers, "学校")
        grade = _cell(row, headers, "年级")
        exam_name = _cell(row, headers, "考试名称")
        exam_date = _cell(row, headers, "考试日期")
        subject = _cell(row, headers, "科目")
        status = _cell(row, headers, "状态") or "已录入"
        if status not in {"未录入", "已录入", "缺考"}:
            preview.errors.append(
                {
                    "row": row_number,
                    "column": "状态",
                    "message": "只能是未录入、已录入或缺考",
                }
            )
            continue
        candidates = [
            (key, sid)
            for key, sid in student_map.items()
            if key[0] == name
            and (not school or key[1] == school)
            and (not grade or key[2] == grade)
        ]
        if len(candidates) != 1:
            preview.errors.append(
                {
                    "row": row_number,
                    "column": "学生姓名",
                    "message": "找不到唯一学生，请补填学校或年级",
                }
            )
            continue
        student_id = candidates[0][1]
        exam = exam_map.get((exam_name, exam_date, subject))
        if exam is None:
            preview.errors.append(
                {
                    "row": row_number,
                    "column": "考试名称",
                    "message": "系统中没有同名同日期同科目的考试，请先创建考试",
                }
            )
            continue
        exam_id = int(exam["id"])
        key = (student_id, exam_id)
        if key in seen:
            preview.errors.append(
                {
                    "row": row_number,
                    "column": "学生姓名",
                    "message": "同一学生在同一考试中重复出现",
                }
            )
            continue
        seen.add(key)
        try:
            full_score = _score_value(_cell(row, headers, "满分"))
            score = _score_value(_cell(row, headers, "得分"))
            if full_score is None:
                full_score = float(exam.get("full_score") or 0)
        except ValueError as exc:
            preview.errors.append(
                {"row": row_number, "column": "满分/得分", "message": str(exc)}
            )
            continue
        if status == "已录入" and score is None:
            preview.errors.append(
                {"row": row_number, "column": "得分", "message": "已录入状态必须填写得分"}
            )
            continue
        if score is not None and (score < 0 or score > full_score):
            preview.errors.append(
                {
                    "row": row_number,
                    "column": "得分",
                    "message": f"得分应在 0 到 {full_score:g} 之间",
                }
            )
            continue
        preview.rows.append(
            {
                "row": row_number,
                "student_id": student_id,
                "exam_id": exam_id,
                "student_name": name,
                "exam_name": exam_name,
                "score": score,
                "status": status,
                "wrong_qs": _cell(row, headers, "错题"),
                "reasons": _cell(row, headers, "错因"),
                "knowledge": _cell(row, headers, "知识点"),
                "note": _cell(row, headers, "分析"),
            }
        )
    return preview


def template_headers(kind: str) -> list[str]:
    if kind == "students":
        return ["姓名", "学校", "年级", "联系方式", "班级"]
    if kind == "grades":
        return [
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
        ]
    raise ValueError("未知模板类型")


def apply_student_preview(
    conn: sqlite3.Connection,
    preview: ImportPreview,
) -> dict[str, int]:
    """在调用方事务内写入学生预检结果，返回新增/复用/入班数量。"""
    if not preview.valid:
        raise ExcelImportError("预检有错误，不能导入")
    class_map = {
        str(row[1]).strip(): int(row[0])
        for row in conn.execute("SELECT id, name FROM classes").fetchall()
    }
    added = reused = joined = 0
    for row in preview.rows:
        class_ids: list[int] = []
        for name in row["classes"]:
            class_id = class_map.get(str(name))
            if class_id is None:
                raise ExcelImportError(f"找不到班级：{name}")
            class_ids.append(class_id)
        student_id = row.get("existing_student_id")
        if student_id is None:
            cur = conn.execute(
                """INSERT INTO students(
                       name, grade, contact, school, status
                   ) VALUES(?,?,?,?,?)""",
                (
                    row["name"],
                    row["grade"],
                    row["contact"],
                    row["school"],
                    "在读",
                ),
            )
            student_id = int(cur.lastrowid)
            added += 1
        else:
            reused += 1
        for class_id in class_ids:
            before = conn.total_changes
            conn.execute(
                "INSERT OR IGNORE INTO class_members(class_id, student_id) VALUES(?,?)",
                (class_id, int(student_id)),
            )
            if conn.total_changes > before:
                joined += 1
    return {"added": added, "reused": reused, "joined": joined}


def apply_grade_preview(
    conn: sqlite3.Connection,
    preview: ImportPreview,
) -> dict[str, int]:
    """按 exam_id + student_id 更新或新增成绩，不覆盖试卷和答题卡文件。"""
    if not preview.valid:
        raise ExcelImportError("预检有错误，不能导入")
    created = updated = 0
    for row in preview.rows:
        exists = conn.execute(
            "SELECT id FROM scores WHERE exam_id=? AND student_id=? LIMIT 1",
            (int(row["exam_id"]), int(row["student_id"])),
        ).fetchone()
        conn.execute(
            """INSERT INTO scores(
                   student_id, exam_id, score, wrong_qs, reasons, knowledge,
                   paper, sheet, note, status
               ) VALUES(?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(exam_id, student_id) DO UPDATE SET
                   score=excluded.score,
                   wrong_qs=excluded.wrong_qs,
                   reasons=excluded.reasons,
                   knowledge=excluded.knowledge,
                   note=excluded.note,
                   status=excluded.status""",
            (
                int(row["student_id"]),
                int(row["exam_id"]),
                row["score"],
                row["wrong_qs"],
                row["reasons"],
                row["knowledge"],
                "",
                "",
                row["note"],
                row["status"],
            ),
        )
        if exists is None:
            created += 1
        else:
            updated += 1
    return {"created": created, "updated": updated}


def _sheet_xml(headers: list[str]) -> str:
    cells = []
    for index, header in enumerate(headers):
        column = ""
        value = index + 1
        while value:
            value, remainder = divmod(value - 1, 26)
            column = chr(65 + remainder) + column
        cells.append(
            f'<c r="{column}1" t="inlineStr"><is><t>{escape(header)}</t></is></c>'
        )
    columns = "".join(
        f'<col min="{index + 1}" max="{index + 1}" width="18" customWidth="1"/>'
        for index in range(len(headers))
    )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<cols>{columns}</cols>"
        '<sheetViews><sheetView workbookViewId="0">'
        '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        "</sheetView></sheetViews>"
        f'<sheetData><row r="1">{"".join(cells)}</row></sheetData>'
        "</worksheet>"
    )


def build_template(kind: str) -> bytes:
    """生成只含表头、不含示例学生数据的 .xlsx 模板。"""
    headers = template_headers(kind)
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            "</Types>",
        )
        archive.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        archive.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="导入模板" sheetId="1" r:id="rId1"/></sheets>'
            "</workbook>",
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/>'
            "</Relationships>",
        )
        archive.writestr("xl/worksheets/sheet1.xml", _sheet_xml(headers))
    return output.getvalue()
