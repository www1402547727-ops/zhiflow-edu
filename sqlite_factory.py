"""统一的 SQLite 连接入口。

WAL 是数据库级设置；busy_timeout、foreign_keys 和 synchronous 是连接级设置。
所有业务连接都从这里创建，避免不同进程使用不同的超时和锁策略。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any


DEFAULT_BUSY_TIMEOUT_MS = 5000


def sqlite_connection(
    path: str | Path,
    *,
    read_only: bool = False,
    timeout: float = 15,
    row_factory: Any = sqlite3.Row,
    busy_timeout_ms: int = DEFAULT_BUSY_TIMEOUT_MS,
    factory: type[sqlite3.Connection] | None = None,
) -> sqlite3.Connection:
    """创建带统一 PRAGMA 的 SQLite 连接。

    read_only=True 时使用 URI 只读模式，不创建目录，也不执行 WAL 切换。
    这样备份、导出和演练不会意外写入源库。
    """
    target = Path(path)
    busy_timeout_ms = int(busy_timeout_ms)
    if busy_timeout_ms < 1000 or busy_timeout_ms > 60000:
        raise ValueError("busy_timeout_ms 必须在 1000 到 60000 之间")

    if read_only:
        uri = target.resolve().as_uri() + "?mode=ro"
        kwargs = {"uri": True, "timeout": timeout}
        if factory is not None:
            kwargs["factory"] = factory
        conn = sqlite3.connect(uri, **kwargs)
    else:
        target.parent.mkdir(parents=True, exist_ok=True)
        kwargs = {"timeout": timeout}
        if factory is not None:
            kwargs["factory"] = factory
        conn = sqlite3.connect(str(target), **kwargs)

    if row_factory is not None:
        conn.row_factory = row_factory
    try:
        conn.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
        conn.execute("PRAGMA foreign_keys=ON")
        if not read_only:
            current_mode = str(
                conn.execute("PRAGMA journal_mode").fetchone()[0]
            ).lower()
            if current_mode != "wal":
                conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
        return conn
    except Exception:
        conn.close()
        raise
