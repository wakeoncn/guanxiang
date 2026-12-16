"""数据库连接工厂。

凭据统一来自 config.py（环境变量），此处不硬编码。
只读约束由账号层权限控制：业务库 SALES_USER 应为只读账号；
上传写路径（P4）将使用独立最小权限写账号。

系统库支持两种驱动（仅开发/测试可用 SQLite）：

- `mysql`：生产唯一形态，行为与原先完全一致；
- `sqlite`：本地开发/测试用的可写文件（`GUANXIANG_SYS_PATH`），
  由 `app.sqlite_system` 补齐 MySQL 方言与异常类型。

`connect_sys()` **在调用时**读取 `config.GUANXIANG_SYS`（而不是导入时绑定），
这样测试可以用 `dataclasses.replace` 临时切换，运行中的请求也不用逐个改。
"""

import pymysql

import config
from app.datasource.sqlite import SqlitePathError

# 连接阶段必须有上限：库不可达时不能把请求线程无限挂住（健康检查尤其需要
# 快速给出「库连不上」而不是一直转圈）。查询本身的超时由分析服务控制。
CONNECT_TIMEOUT_SECONDS = 10


def connect(cfg) -> pymysql.connections.Connection:
    if getattr(cfg, "driver", "mysql") != "mysql":
        raise ValueError(
            f"connect() 只支持 MySQL 连接；{cfg.driver} 请走 connect_sys()"
        )
    return pymysql.connect(
        host=cfg.host,
        port=cfg.port,
        user=cfg.user,
        password=cfg.password,
        database=cfg.database,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=CONNECT_TIMEOUT_SECONDS,
    )


def connect_sys():
    """系统库 guanxiang_sys（本系统自建，读写）。

    支持 sqlite（默认）/ mysql / postgresql 三种后端；延迟导入保证
    未使用某个后端时不必加载它的适配层。
    """
    cfg = config.GUANXIANG_SYS
    if cfg.driver == "sqlite":
        from app.sqlite_system import open_system_sqlite

        try:
            return open_system_sqlite(cfg.path)
        except SqlitePathError as exc:
            raise pymysql.err.OperationalError(
                2003,
                f"{exc}。请先运行 scripts/init_system_db.py --driver sqlite 初始化系统库",
            ) from exc
    if cfg.driver == "postgresql":
        from app.postgres_system import connect_postgres_system

        return connect_postgres_system(cfg)
    return connect(cfg)


def connect_sales() -> pymysql.connections.Connection:
    """业务库**只供运维脚本**（迁移、导出、一次性修补）使用。

    API 运行时不允许调用它：问数/上传/权限预览连的是数据源注册表里的
    平台查询源（`app.datasource.routing.open_business_conn`）。走这条旁路
    会让「界面上配了哪个库」和「实际查的是哪个库」悄悄分叉。
    """
    return connect(config.SALES)


