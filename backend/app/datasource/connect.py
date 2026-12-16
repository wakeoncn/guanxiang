"""数据源建连（G3）。

密码在这一层才从环境变量/加密列读进内存，用完即随连接对象一起丢掉。
建连参数里的 `connect_timeout` 是刻意的：内网里一个不可达的主机会让
TCP 挂很久，「测试连接」按钮不能一转就是几分钟。

驱动分发：
- `mysql`：pymysql；
- `sqlite`：本地文件，只读打开（演示/本地测试用），不需要密码；
- `postgresql`：psycopg 3；
- `oracle`：oracledb（thin）；
- `sqlserver`：pymssql。

只读由**数据库账号**保证（注册时 `read_only=1` 是声明，不是强制手段）：
平台从不向数据源写数据，`read_only` 的用途是让「建表/上传」这类动作
明确拒绝一个声明为只读的数据源。SQLite 在连接层用 `mode=ro` 强制；
PostgreSQL 在查询连接上额外加 `default_transaction_read_only=on`。
"""

from __future__ import annotations

from typing import Any, Mapping

from app.datasource.drivers import base

# 兼容旧常量名
SUPPORTED_DRIVERS = base.supported_drivers()
DEFAULT_DRIVER = base.DEFAULT_DRIVER

# 连不通就尽快说连不通（秒）；读超时留宽一点，元数据内省在冷库上会慢
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 30


def driver_of(ds: Mapping[str, Any]) -> str:
    """登记行的驱动（缺省为 mysql，兼容未跑迁移的存量行；未知值 fail-closed）。"""
    return base.driver_of(ds)


def build_connect_kwargs(ds: Mapping[str, Any], *, env: dict | None = None) -> dict:
    """MySQL 建连参数（兼容旧调用方）。**返回值含密码，只许在内存里传**。"""
    from app.datasource import registry
    from app.datasource.drivers.mysql import build_connect_kwargs as _mysql_kwargs

    return _mysql_kwargs(ds, password=registry.resolve_password(ds, env=env))


def open_datasource(
    ds: Mapping[str, Any],
    *,
    env: dict | None = None,
    read_only: bool | None = None,
):
    """打开一个数据源连接（调用方负责关闭）。"""
    from app.datasource import registry
    from app.datasource.drivers import mysql as mysql_driver
    from app.datasource.drivers import oracle as oracle_driver
    from app.datasource.drivers import postgresql as pg_driver
    from app.datasource.drivers import sqlite as sqlite_driver
    from app.datasource.drivers import sqlserver as mssql_driver

    kind = driver_of(ds)
    params = registry.driver_params(ds)

    if read_only is None:
        read_only = int(ds.get("read_only") or 0) == 1

    if kind == "sqlite":
        return sqlite_driver.connect(ds)

    password = registry.resolve_password(ds, env=env)

    if kind == "mysql":
        return mysql_driver.connect(ds, password=password, params=params)
    if kind == "postgresql":
        return pg_driver.connect(
            ds, password=password, params=params, read_only=read_only
        )
    if kind == "oracle":
        return oracle_driver.connect(ds, password=password, params=params)
    if kind == "sqlserver":
        return mssql_driver.connect(ds, password=password, params=params)
    raise base.UnsupportedDriverError("数据源类型不受支持")


__all__ = [
    "CONNECT_TIMEOUT",
    "READ_TIMEOUT",
    "SUPPORTED_DRIVERS",
    "build_connect_kwargs",
    "driver_of",
    "open_datasource",
]
