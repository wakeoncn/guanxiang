"""SQLite 业务源（本地只读文件）。"""

from __future__ import annotations

from typing import Any, Mapping

from app.datasource.sqlite import (
    DEFAULT_QUERY_TIMEOUT,
    SqliteConnection,
    SqlitePathError,
    open_sqlite,
)


def connect(
    ds: Mapping[str, Any],
    *,
    password: str = "",
    params: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_QUERY_TIMEOUT,
) -> SqliteConnection:
    # SQLite 不需要密码；params 目前没有可选项
    return open_sqlite(dict(ds), timeout=timeout)


__all__ = ["SqliteConnection", "SqlitePathError", "connect"]
