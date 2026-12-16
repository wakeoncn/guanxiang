"""数据源注册表（G3-1）。

三条硬规矩：

1. **密码永不落库、不出接口、不进审计**（约束 2）。表里只有 `secret_ref`
   ——一个**环境变量名**（`DS_<CODE>_PASSWORD`）。密码本身只在建连那一瞬间
   从环境变量读进内存。所以本表可以整表导出给运维，也泄不出凭据。

2. **`secret_ref` 由 `code` 派生，不接受调用方传入**。让管理员手填环境变量名
   是个纯粹的坑：拼错一个字母，界面显示「已注册」，实际永远连不上，而错误
   现场在运维那边。派生就没有这个失配面。

3. **`code` 规范化后再判唯一**。`sales` 与 `SALES` 是同一个数据源，否则
   `DS_SALES_PASSWORD` 会被两个 code 指向（其中一个必然没配密码）。

接口只回 `configured` / `not_configured`（与 `/api/health/config` 同一套口径）：
管理员需要知道「密码配没配」，不需要看到密码。
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Callable

import pymysql

from app.datasource.drivers import base as driver_base
from app.security import secrets as secret_box

logger = logging.getLogger(__name__)

# code 会进环境变量名（DS_<CODE>_PASSWORD），所以字符集收得很紧：
# 首字符字母 + 大写字母/数字/下划线，2~32 位。
_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,31}$")

MAX_NAME_LEN = 200
MAX_HOST_LEN = 255
MAX_IDENT_LEN = 128
MAX_PATH_LEN = 500
MAX_REMARK_LEN = 500
# 注册表是给人看的清单，不是数据表：一次给全，到顶如实截断
MAX_LIST = 200

DEFAULT_PORT = 3306
DEFAULT_CHARSET = "utf8mb4"

# 支持的驱动：mysql（默认，远端库）/ postgresql / oracle / sqlserver / sqlite
DRIVERS = driver_base.supported_drivers()
DEFAULT_DRIVER = driver_base.DEFAULT_DRIVER
# SQLite 行没有主机/账号/密码：这些列仍非空，用固定占位值填，
# 界面按 driver 分支展示，不会把它们当成真实连接信息。
SQLITE_HOST = "local"
SQLITE_USER = "sqlite"

# 连通测试的结论（中文，脱敏后落库并回显）
CHECK_OK_MESSAGE = "连接正常"

# 连通测试三态。库里 `last_check_ok` 是 NULL/0/1，前端**不该**自己去分辨：
# NULL 与 0 都"不是 1"，随手写成 `ok ? 正常 : 失败` 就会把「从未检测」说成
# 「检测失败」，而这两件事让管理员去做的事完全不同。枚举在这里定死一次。
CHECK_NEVER = "never"
CHECK_OK = "ok"
CHECK_FAILED = "failed"

# MySQL 错误码 → 中文结论。**只描述「哪一类问题」，不带主机/账号/密码**：
# 连通测试的失败原因要能指导排查，但不能变成一台内网探测仪。
_CHECK_HINTS = {
    1045: "账号或密码不正确，请检查数据源账号与对应的环境变量密码",
    1044: "账号无权访问该库，请在数据库侧授权",
    1049: "库不存在或账号无权访问，请检查库名",
    1142: "账号无权访问该表",
    1040: "数据库连接数已满，请稍后重试",
    2002: "无法连接，请检查主机与端口（以及网络是否可达）",
    2003: "无法连接，请检查主机与端口（以及网络是否可达）",
    2006: "连接已断开，请重试",
    2013: "连接超时，请检查主机与端口",
}
_CHECK_FALLBACK = "连接失败，请检查主机、端口、账号与网络"


class DatasourceError(Exception):
    """数据源相关错误：直接映射为 HTTP 状态 + 中文提示。"""

    def __init__(self, detail: str, status: int = 422):
        super().__init__(detail)
        self.detail = detail
        self.status = status


class DatasourceNotFoundError(DatasourceError):
    def __init__(self, detail: str = "数据源不存在"):
        super().__init__(detail, status=404)


class DuplicateDatasourceCodeError(DatasourceError):
    def __init__(self, detail: str = "该数据源编码已存在"):
        super().__init__(detail, status=409)


class DatasourceSecretMissingError(DatasourceError):
    """密码未配置（界面未保存，环境变量也没有）。409 而非 422：这不是入参写错。"""

    def __init__(self, secret_ref: str):
        detail = (
            f"数据源密码未配置：请在「数据接入」保存密码，"
            f"或在服务端环境变量 {secret_ref} 中设置后重试"
        )
        super().__init__(detail, status=409)
        self.secret_ref = secret_ref


class DatasourceSecretKeyError(DatasourceError):
    """加密主密钥缺失/格式错误/解密失败。409：环境或密钥问题，不是入参错误。"""

    def __init__(self, detail: str):
        super().__init__(detail, status=409)


class InvalidDatasourceError(DatasourceError):
    def __init__(self, detail: str):
        super().__init__(detail, status=422)


# --------------------------------------------------------------------------- #
# 纯函数：code / secret_ref / 密码解析
# --------------------------------------------------------------------------- #


def normalize_code(raw: str) -> str:
    """数据源编码规范化：去空格、转大写、校验字符集。"""
    code = (raw or "").strip().upper()
    if not _CODE_RE.match(code):
        raise InvalidDatasourceError(
            "数据源编码只能是 2~32 位大写字母、数字、下划线，且以字母开头"
            "（它会拼进环境变量名 DS_<编码>_PASSWORD）"
        )
    return code


def default_secret_ref(code: str) -> str:
    """编码 → 密码环境变量名。**唯一派生处**：注册与解析读同一份规则。"""
    return f"DS_{normalize_code(code)}_PASSWORD"


def normalize_driver(raw: str | None) -> str:
    """驱动规范化：空值按 mysql（兼容存量行），未知值明确拒绝。"""
    try:
        return driver_base.normalize_driver(raw)
    except driver_base.UnsupportedDriverError as exc:
        raise InvalidDatasourceError(str(exc)) from exc


def driver_of(ds: dict) -> str:
    """登记行的驱动；空值回落 mysql（存量行），未知非空值 fail-closed。"""
    try:
        return driver_base.driver_of(ds)
    except driver_base.UnsupportedDriverError as exc:
        raise InvalidDatasourceError(str(exc)) from exc


def is_sqlite(ds: dict) -> bool:
    return driver_of(ds) == "sqlite"


def driver_params(ds: dict) -> dict[str, str]:
    """登记行的驱动扩展参数（JSON 文本 → 白名单字典）。"""
    try:
        return driver_base.normalize_params(driver_of(ds), ds.get("params"))
    except driver_base.UnsupportedDriverError as exc:
        raise InvalidDatasourceError(str(exc)) from exc


def _env_value(env: dict | None, key: str) -> str:
    if not key:
        return ""
    return str((env if env is not None else os.environ).get(key, "") or "")


def resolve_password(ds: dict, *, env: dict | None = None) -> str:
    """取数据源密码（只在建连瞬间调用）。

    优先级：界面加密保存的密码 > `secret_ref` 指向的环境变量。
    SQLite 文件不需要密码，返回空串；其余驱动两者都没有时抛
    `DatasourceSecretMissingError`——提示里只有变量名/动作，没有值。
    """
    if is_sqlite(ds):
        return ""
    ciphertext = str(ds.get("password_ciphertext") or "")
    if ciphertext:
        try:
            return secret_box.decrypt(
                ciphertext, code=str(ds.get("code") or ""), env=env
            )
        except secret_box.SecretKeyError as exc:
            raise DatasourceSecretKeyError(str(exc)) from exc
    secret_ref = str(ds.get("secret_ref") or "")
    value = _env_value(env, secret_ref)
    if not value:
        raise DatasourceSecretMissingError(secret_ref or "(未命名)")
    return value


def password_state(ds: dict, *, env: dict | None = None) -> str:
    """密码来源三态：encrypted / env / none（只回状态，不回值）。"""
    if is_sqlite(ds):
        return "none"
    if str(ds.get("password_ciphertext") or ""):
        return "encrypted"
    if _env_value(env, str(ds.get("secret_ref") or "")):
        return "env"
    return "none"


def secret_configured(ds: dict, *, env: dict | None = None) -> bool:
    """密码是否已配置（只回布尔，不回值，连长度都不给）。

    SQLite 没有密码这一项：不是「未配置」，而是「不需要配置」。
    """
    if is_sqlite(ds):
        return True
    return password_state(ds, env=env) != "none"


# --------------------------------------------------------------------------- #
# 读
# --------------------------------------------------------------------------- #

# 对内读取要带上密文列（解析密码用）；对外由 to_public 显式挑列，密文不会漏出。
_BASE_COLUMNS = (
    "id", "code", "name", "driver", "host", "port", "db_user", "db_name",
    "charset", "params", "secret_ref", "password_key_id", "password_updated_at",
    "domain_id", "read_only", "is_default", "status", "remark",
    "last_check_at", "last_check_ok", "last_check_message", "created_at", "updated_at",
)
_PUBLIC_COLUMNS = _BASE_COLUMNS
_ROW_COLUMNS = ", ".join(_BASE_COLUMNS + ("password_ciphertext",))


def check_state(row: dict) -> str:
    """连通测试结论三态（`never` / `ok` / `failed`）。

    `last_check_ok` 为 NULL 就是「从未检测」——它与 0（测过、失败）在库里
    只差一个字符，在界面上却是「要不要去排查」的区别，所以在这里分开命名。
    """
    value = row.get("last_check_ok")
    if value is None:
        return CHECK_NEVER
    return CHECK_OK if int(value) else CHECK_FAILED


def to_public(row: dict, *, env: dict | None = None) -> dict:
    """行 → 接口可见结构。

    这里显式挑列而不是 `dict(row)` 后删：白名单式输出才经得起「以后表里
    加了个 password 列」——加列不会自动漏出去。
    """
    item = {key: row.get(key) for key in _PUBLIC_COLUMNS}
    item["params"] = driver_base.public_params(row.get("driver"), row.get("params"))
    try:
        item["driver_label"] = driver_base.get_spec(row.get("driver")).label
    except driver_base.UnsupportedDriverError:
        item["driver_label"] = row.get("driver")
    item["password_configured"] = password_state(row, env=env)
    item["secret_configured"] = (
        "configured" if secret_configured(row, env=env) else "not_configured"
    )
    item["check_state"] = check_state(row)
    return item


def list_datasources(
    conn, *, status: int | None = None, env: dict | None = None
) -> dict:
    """数据源清单（含停用的：停用是「先关掉入口」，不是删除）。"""
    sql = f"SELECT {_ROW_COLUMNS} FROM sys_datasource"
    params: list = []
    if status is not None:
        sql += " WHERE status = %s"
        params.append(int(status))
    sql += " ORDER BY id"
    with conn.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall() or []
    items = [to_public(dict(row), env=env) for row in rows]
    return {"items": items[:MAX_LIST], "total": len(items), "limit": MAX_LIST}


def default_source(conn) -> dict | None:
    """平台的查询源登记行（`is_default = 1`），**不论启停**——调用方要能区分
    「没设」和「设了但停用了」，这两件事该让管理员做的动作完全不同。"""
    sql = (
        f"SELECT {_ROW_COLUMNS} FROM sys_datasource"
        " WHERE is_default = 1 ORDER BY id LIMIT 1"
    )
    with conn.cursor() as cur:
        cur.execute(sql, [])
        row = cur.fetchone()
    return dict(row) if row else None


def bound_source(conn, domain_id: int) -> dict | None:
    """绑定到某个数据域的查询源（`domain_id` 匹配），**不论启停**。

    一个域绑定一行；历史数据里若有多行（改绑中途留下的），取 id 最小的那行，
    结果稳定，管理员也容易判断哪一行在生效。
    """
    sql = (
        f"SELECT {_ROW_COLUMNS} FROM sys_datasource"
        " WHERE domain_id = %s ORDER BY id LIMIT 1"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (int(domain_id),))
        row = cur.fetchone()
    return dict(row) if row else None


def source_for_domain(conn, domain_id: int | None) -> dict | None:
    """数据域 → 查询源：绑定了就用绑定行，没绑定回落到平台查询源（`is_default`）。

    回落是**域级别**的，不是「绑定行坏了就用别的」：绑定行停用或密码没配时
    `require_query_source` 会明确报错，不会悄悄换一个库查——那样问出来的数字
    来自另一个业务系统，比报错危险得多。
    """
    if domain_id is not None:
        row = bound_source(conn, domain_id)
        if row is not None:
            return row
    return default_source(conn)


def get_datasource(conn, ds_id: int) -> dict:
    """单条（内部用，含原始行；对外请再过一次 to_public）。"""
    sql = f"SELECT {_ROW_COLUMNS} FROM sys_datasource WHERE id = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (int(ds_id),))
        row = cur.fetchone()
    if not row:
        raise DatasourceNotFoundError()
    return dict(row)


# --------------------------------------------------------------------------- #
# 写
# --------------------------------------------------------------------------- #


def _clean_text(raw, *, field: str, max_len: int, required: bool) -> str | None:
    text = str(raw).strip() if raw is not None else ""
    if not text:
        if required:
            raise InvalidDatasourceError(f"{field}不能为空")
        return None
    if len(text) > max_len:
        raise InvalidDatasourceError(f"{field}过长（最多 {max_len} 字）")
    return text


def _clean_port(raw) -> int:
    try:
        port = int(raw)
    except (TypeError, ValueError) as e:
        raise InvalidDatasourceError("端口必须是数字") from e
    if not (1 <= port <= 65535):
        raise InvalidDatasourceError("端口必须在 1~65535 之间")
    return port


def _clean_optional_id(raw, *, field: str) -> int | None:
    if raw in (None, "", 0, "0"):
        return None
    try:
        return int(raw)
    except (TypeError, ValueError) as e:
        raise InvalidDatasourceError(f"{field}必须是数字 id") from e


def _clean_sqlite_path(raw) -> str:
    """SQLite 文件路径：去空白、拒绝控制字符、存绝对路径。

    存绝对路径的理由与密码同源：运行时的当前目录可能和注册时不同，
    相对路径会在「测试连接通过」之后悄悄指向另一个文件。
    """
    path = _clean_text(
        raw, field="数据库文件路径", max_len=MAX_PATH_LEN, required=True
    )
    if any(ord(ch) < 32 for ch in path):
        raise InvalidDatasourceError("数据库文件路径不能包含控制字符")
    return os.path.abspath(os.path.expanduser(path))


def _encrypt_password(
    password: str, *, code: str, env: dict | None
) -> tuple[str, str]:
    try:
        return secret_box.encrypt(password, code=code, env=env)
    except secret_box.SecretKeyError as exc:
        raise DatasourceSecretKeyError(str(exc)) from exc


def _params_json(kind: str, params) -> str | None:
    try:
        values = driver_base.normalize_params(kind, params)
    except driver_base.UnsupportedDriverError as exc:
        raise InvalidDatasourceError(str(exc)) from exc
    if not values:
        return None
    return json.dumps(values, ensure_ascii=False, sort_keys=True)


def create_datasource(
    conn,
    *,
    code: str,
    name: str,
    driver: str = DEFAULT_DRIVER,
    host: str | None = None,
    port=None,
    db_user: str | None = None,
    db_name: str,
    charset: str | None = None,
    params=None,
    password: str | None = None,
    domain_id=None,
    read_only: int = 1,
    remark: str | None = None,
    env: dict | None = None,
) -> dict:
    """注册数据源。

    密码有两种来源：界面传入的 `password`（AES-GCM 加密后落库）或
    `secret_ref` 指向的环境变量。两者都没有也行，只是连通测试会提示
    「密码未配置」。SQLite 只需要 `code/name/db_name`（文件路径）。
    """
    from datetime import datetime

    normalized = normalize_code(code)
    kind = normalize_driver(driver)
    if kind == "sqlite":
        host = SQLITE_HOST
        port = DEFAULT_PORT
        db_user = SQLITE_USER
        db_name = _clean_sqlite_path(db_name)
        charset = DEFAULT_CHARSET
        params_json = None
        ciphertext = None
        password_key_id = None
        password_updated_at = None
    else:
        if port in (None, ""):
            port = driver_base.default_port(kind) or DEFAULT_PORT
        params_json = _params_json(kind, params)
        if password is not None and str(password) != "":
            ciphertext, password_key_id = _encrypt_password(
                str(password), code=normalized, env=env
            )
            password_updated_at = datetime.now()
        else:
            ciphertext = None
            password_key_id = None
            password_updated_at = None
    values = (
        normalized,
        _clean_text(name, field="数据源名称", max_len=MAX_NAME_LEN, required=True),
        kind,
        _clean_text(host, field="主机", max_len=MAX_HOST_LEN, required=True),
        _clean_port(port),
        _clean_text(db_user, field="账号", max_len=MAX_IDENT_LEN, required=True),
        _clean_text(db_name, field="库名", max_len=MAX_PATH_LEN, required=True),
        _clean_text(charset, field="字符集", max_len=32, required=False) or DEFAULT_CHARSET,
        params_json,
        default_secret_ref(normalized),
        ciphertext,
        password_key_id,
        password_updated_at,
        _clean_optional_id(domain_id, field="数据域"),
        1 if int(read_only or 0) else 0,
        _clean_text(remark, field="备注", max_len=MAX_REMARK_LEN, required=False),
    )
    sql = (
        "INSERT INTO sys_datasource"
        " (code, name, driver, host, port, db_user, db_name, charset, params,"
        "  secret_ref, password_ciphertext, password_key_id, password_updated_at,"
        "  domain_id, read_only, remark)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    try:
        with conn.cursor() as cur:
            cur.execute(sql, values)
            new_id = cur.lastrowid
        conn.commit()
    except pymysql.err.IntegrityError as e:
        conn.rollback()
        # 不把驱动原文（含重复值）回给前端：编码本来就是管理员自己填的
        logger.info("数据源编码重复：%s", normalized)
        raise DuplicateDatasourceCodeError(
            f"数据源编码 {normalized} 已存在（编码会拼进环境变量名，不能重复）"
        ) from e
    return to_public(get_datasource(conn, int(new_id)), env=env)


# 可改的字段 → 列名。secret_ref 不在其中：它由 code 派生，不许被改。
_UPDATE_FIELDS = {
    "name": ("数据源名称", MAX_NAME_LEN, True),
    "host": ("主机", MAX_HOST_LEN, True),
    "db_user": ("账号", MAX_IDENT_LEN, True),
    "db_name": ("库名", MAX_PATH_LEN, True),
    "charset": ("字符集", 32, False),
    "remark": ("备注", MAX_REMARK_LEN, False),
}


def update_datasource(conn, ds_id: int, payload: dict, *, env: dict | None = None) -> dict:
    """改数据源。只认 `_UPDATE_FIELDS` 里的键——白名单之外（含 `secret_ref`）一律忽略。

    驱动注册后不可改：一个 MySQL 行改成 SQLite 会让已登记的库名/账号静默变成
    文件路径，地址就失去意义；要换类型请重新注册一行。

    `password` 是只写字段：不传=保持原样；空串=清除已保存密码（回落环境变量）；
    非空=加密后覆盖。绝不回显。
    """
    from datetime import datetime

    current = get_datasource(conn, ds_id)  # 不存在 → 404
    kind = driver_of(current)
    if payload.get("driver") and normalize_driver(payload.get("driver")) != kind:
        raise InvalidDatasourceError(
            "数据源类型注册后不能修改：请重新注册一个数据源，再把查询源切过去"
        )
    sqlite = kind == "sqlite"
    sets: list[str] = []
    params: list = []
    for key, (label, max_len, required) in _UPDATE_FIELDS.items():
        if key not in payload:
            continue
        if key == "db_name" and sqlite:
            value = _clean_sqlite_path(payload[key])
        elif key == "db_name":
            value = _clean_text(
                payload[key], field="库名", max_len=max_len, required=True
            )
        else:
            value = _clean_text(payload[key], field=label, max_len=max_len, required=required)
        if key == "charset" and not value:
            # charset 列是 NOT NULL；清空时回到默认值，而不是写 NULL
            value = DEFAULT_CHARSET
        elif not value and not required:
            value = None
        sets.append(f"{key} = %s")
        params.append(value)
    if "port" in payload:
        port = payload["port"]
        if port in (None, ""):
            port = (
                DEFAULT_PORT if sqlite
                else (driver_base.default_port(kind) or DEFAULT_PORT)
            )
        sets.append("port = %s")
        params.append(_clean_port(port))
    if "params" in payload:
        if sqlite:
            values = driver_base.normalize_params("sqlite", payload["params"])
            sets.append("params = %s")
            params.append(_params_json("sqlite", values))
        else:
            sets.append("params = %s")
            params.append(_params_json(kind, payload["params"]))
    if "password" in payload:
        if sqlite:
            if payload.get("password"):
                raise InvalidDatasourceError("SQLite 数据源不需要密码")
        else:
            password = payload.get("password")
            if password in (None, ""):
                sets.extend(
                    (
                        "password_ciphertext = %s",
                        "password_key_id = %s",
                        "password_updated_at = %s",
                    )
                )
                params.extend((None, None, None))
            else:
                ciphertext, key_id = _encrypt_password(
                    str(password), code=str(current.get("code") or ""), env=env
                )
                sets.extend(
                    (
                        "password_ciphertext = %s",
                        "password_key_id = %s",
                        "password_updated_at = %s",
                    )
                )
                params.extend((ciphertext, key_id, datetime.now()))
    if "domain_id" in payload:
        sets.append("domain_id = %s")
        params.append(_clean_optional_id(payload["domain_id"], field="数据域"))
    if "read_only" in payload:
        sets.append("read_only = %s")
        params.append(1 if int(payload["read_only"] or 0) else 0)
    if not sets:
        raise InvalidDatasourceError("没有需要修改的字段")
    params.append(int(ds_id))
    with conn.cursor() as cur:
        cur.execute(f"UPDATE sys_datasource SET {', '.join(sets)} WHERE id = %s", params)
    conn.commit()
    return to_public(get_datasource(conn, ds_id), env=env)


def set_datasource_status(conn, ds_id: int, status, *, env: dict | None = None) -> dict:
    """启用 / 停用。停用不删行：审计与提案里都引用着这个 id。"""
    try:
        value = int(status)
    except (TypeError, ValueError) as e:
        raise InvalidDatasourceError("状态只能是 0（停用）或 1（启用）") from e
    if value not in (0, 1):
        raise InvalidDatasourceError("状态只能是 0（停用）或 1（启用）")
    get_datasource(conn, ds_id)
    with conn.cursor() as cur:
        cur.execute("UPDATE sys_datasource SET status = %s WHERE id = %s", (value, int(ds_id)))
    conn.commit()
    return to_public(get_datasource(conn, ds_id), env=env)


def set_default(conn, ds_id: int, *, env: dict | None = None) -> dict:
    """把某个数据源设为**平台查询源**（全局唯一）。

    先把其它行的标记清掉再置位：`is_default` 靠「应用层保证唯一」而不是
    唯一索引——唯一索引只能保证「至多一个 1」，但换源时必须能在一个事务里
    先清后置，否则中途失败会留下两个 1 或者一个都没有。
    """
    row = get_datasource(conn, ds_id)
    if int(row.get("status") or 0) != 1:
        raise InvalidDatasourceError("停用的数据源不能设为查询源，请先启用")
    with conn.cursor() as cur:
        cur.execute("UPDATE sys_datasource SET is_default = 0 WHERE is_default <> 0")
        cur.execute("UPDATE sys_datasource SET is_default = 1 WHERE id = %s", (int(ds_id),))
    conn.commit()
    return to_public(get_datasource(conn, ds_id), env=env)


def set_secret_ref(conn, ds_id: int, secret_ref: str) -> None:
    """改密码环境变量名（**仅限运维脚本/存量迁移**，不走接口）。

    登记时 `secret_ref` 由 code 派生（`DS_<CODE>_PASSWORD`）；只有把部署里
    既有的环境变量（如 `SALES_PASSWORD`）接过来时才需要改一次，免得运维为了
    改名去动已经跑着的 .env。
    """
    name = (secret_ref or "").strip()
    if not name or len(name) > 128:
        raise InvalidDatasourceError("环境变量名不合法")
    get_datasource(conn, ds_id)
    with conn.cursor() as cur:
        cur.execute("UPDATE sys_datasource SET secret_ref = %s WHERE id = %s", (name, int(ds_id)))
    conn.commit()


def record_check(conn, ds_id: int, *, ok: bool, message: str) -> None:
    """落连通测试结论。失败不抛：测试结果写不进去，不该让「测试」这个动作本身报错。"""
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE sys_datasource"
                " SET last_check_at = NOW(), last_check_ok = %s, last_check_message = %s"
                " WHERE id = %s",
                (1 if ok else 0, (message or "")[:MAX_REMARK_LEN], int(ds_id)),
            )
        conn.commit()
    except Exception:  # noqa: BLE001
        logger.exception("写数据源连通测试结果失败：ds_id=%s", ds_id)
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass


# --------------------------------------------------------------------------- #
# 连通测试
# --------------------------------------------------------------------------- #


def check_hint(exc: Exception) -> str:
    """建连异常 → 一句可照着排查的中文结论（**不含主机、账号、密码**）。

    「测试连接」按钮与运行时取查询源共用：同一个失败原因不该有两种说法。
    """
    return _check_message(exc)


def _check_message(exc: Exception, *, driver: str = DEFAULT_DRIVER) -> str:
    """异常 → 中文结论（**不带主机、账号、密码**）。

    `errors.sanitize` 能挡掉 IP 与 `user 'x'@'y'` 这类模式，但挡不住
    `db.internal:3306` 这种主机名——所以这里根本不拼主机，只用错误码说话。
    """
    from app.datasource.sqlite import SqlitePathError

    if isinstance(exc, (SqlitePathError, DatasourceSecretKeyError)):
        return str(exc)
    if driver == "sqlite":
        text = str(exc).lower()
        if "unable to open database file" in text:
            return "SQLite 数据库文件不存在或无法打开，请检查文件路径"
        if "not a database" in text:
            return "该文件不是有效的 SQLite 数据库，请检查文件路径"
        return "SQLite 数据库无法打开，请检查文件路径与文件权限"
    code = exc.args[0] if getattr(exc, "args", None) else None
    if isinstance(code, int) and code in _CHECK_HINTS:
        return _CHECK_HINTS[code]
    return _CHECK_FALLBACK


def check_connection(
    ds: dict,
    *,
    env: dict | None = None,
    opener: Callable[..., object] | None = None,
) -> dict:
    """真连一次并跑 `SELECT 1`；返回 `{ok, message}`，绝不回显凭据。

    连不上是**预期内**的结果（网络、授权、密码错），所以走返回值而不是抛异常
    ——否则「测试连接」这个按钮本身会变成一个 500。
    """
    from app.datasource.connect import open_datasource

    kind = driver_of(ds)
    if kind != "sqlite":
        try:
            resolve_password(ds, env=env)
        except (DatasourceSecretMissingError, DatasourceSecretKeyError) as e:
            # 密码没配/解不开就别去连了：硬连会以「账号或密码不正确」失败，那是误导。
            return {"ok": False, "message": str(e)}
    open_ = opener or open_datasource
    conn = None
    try:
        conn = open_(ds, env=env)
        with conn.cursor() as cur:
            cur.execute("SELECT 1")
            cur.fetchone()
        return {"ok": True, "message": CHECK_OK_MESSAGE}
    except Exception as e:  # noqa: BLE001 —— 连不上是结果之一，不是崩溃
        logger.info(
            "数据源连通测试失败：code=%s 原因=%s", ds.get("code"), type(e).__name__
        )
        return {"ok": False, "message": _check_message(e, driver=kind)}
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def test_and_record(conn, ds_id: int, *, env: dict | None = None, opener=None) -> dict:
    """测试 + 留痕：结果落 `last_check_*`，界面据此显示「上次检测」。"""
    ds = get_datasource(conn, ds_id)
    result = check_connection(ds, env=env, opener=opener)
    record_check(conn, ds_id, ok=result["ok"], message=result["message"])
    return {**result, "datasource": to_public(get_datasource(conn, ds_id), env=env)}
