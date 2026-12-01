from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from sqlite_factory import sqlite_connection


def _quote(value: str) -> str:
    return '"' + str(value).replace('"', '""') + '"'


def _summary(conn: sqlite3.Connection, path: Path) -> dict[str, Any]:
    tables = [
        str(row[0])
        for row in conn.execute(
            """SELECT name FROM sqlite_master
               WHERE type='table' AND name NOT LIKE 'sqlite_%'
               ORDER BY name"""
        )
    ]
    return {
        "path": str(path),
        "journal_mode": str(conn.execute("PRAGMA journal_mode").fetchone()[0]),
        "busy_timeout_ms": int(conn.execute("PRAGMA busy_timeout").fetchone()[0]),
        "synchronous": int(conn.execute("PRAGMA synchronous").fetchone()[0]),
        "integrity_check": str(
            conn.execute("PRAGMA integrity_check").fetchone()[0]
        ),
        "tables": {
            table: int(
                conn.execute(
                    f"SELECT COUNT(*) FROM {_quote(table)}"
                ).fetchone()[0]
            )
            for table in tables
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="检查或设置 SQLite WAL、busy_timeout、synchronous"
    )
    parser.add_argument("--db", action="append", required=True, type=Path)
    parser.add_argument("--apply", action="store_true", help="实际设置 PRAGMA")
    parser.add_argument("--busy-timeout-ms", type=int, default=5000)
    args = parser.parse_args()
    if args.busy_timeout_ms < 1000 or args.busy_timeout_ms > 60000:
        parser.error("busy_timeout 必须在 1000 到 60000 毫秒之间")

    results: list[dict[str, Any]] = []
    failed = False
    for path in args.db:
        target = path.resolve()
        if not target.is_file():
            results.append({"path": str(target), "status": "FAIL", "error": "missing"})
            failed = True
            continue
        conn = sqlite_connection(
            target,
            read_only=not args.apply,
            timeout=15,
            row_factory=None,
            busy_timeout_ms=args.busy_timeout_ms,
        )
        try:
            if args.apply:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute(f"PRAGMA busy_timeout={args.busy_timeout_ms}")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute("PRAGMA wal_autocheckpoint=1000")
                conn.commit()
            summary = _summary(conn, target)
            summary["status"] = (
                "PASS"
                if summary["integrity_check"] == "ok"
                and summary["busy_timeout_ms"] == args.busy_timeout_ms
                else "FAIL"
            )
            results.append(summary)
            if summary["status"] != "PASS":
                failed = True
        finally:
            conn.close()
    print(json.dumps({"status": "FAIL" if failed else "PASS", "results": results}, ensure_ascii=False, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
