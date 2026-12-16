"""MySQL / MariaDB 建连（pymysql）。"""

from __future__ import annotations

from typing import Any, Mapping

import pymysql

# 连不通就尽快说连不通（秒）；读超时留宽一点
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 30


def build_connect_kwargs(
    ds: Mapping[str, Any], *, password: str
) -> dict[str, Any]:
    """注册行 → pymysql 建连参数。返回值含密码，只许在内存里传。"""
    return {
        "host": ds.get("host"),
        "port": int(ds.get("port") or 3306),
        "user": ds.get("db_user"),
        "password": password,
        "database": ds.get("db_name"),
        "charset": ds.get("charset") or "utf8mb4",
        "connect_timeout": CONNECT_TIMEOUT,
        "read_timeout": READ_TIMEOUT,
        "cursorclass": pymysql.cursors.DictCursor,
    }


def connect(ds: Mapping[str, Any], *, password: str, params: Mapping[str, str] | None = None):
    conn = pymysql.connect(**build_connect_kwargs(ds, password=password))
    try:
        conn.driver = "mysql"
    except Exception:  # noqa: BLE001 —— 连接对象不允许设属性时按默认 mysql 处理
        pass
    return conn


__all__ = ["CONNECT_TIMEOUT", "READ_TIMEOUT", "build_connect_kwargs", "connect"]
