"""驱动元数据与标识符/参数规范化（纯逻辑，不建连）。

这里只回答「这个驱动叫什么、默认端口是多少、标识符怎么引用、扩展参数
允许哪些键」。真正的连接、内省、上传 SQL 分别在 drivers/*.py、
datasource/introspect.py、upload/dialects.py 里。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

DEFAULT_DRIVER = "mysql"

# 显示名与兼容别名（登记时统一落到规范值）
_ALIASES = {
    "postgres": "postgresql",
    "pgsql": "postgresql",
    "mssql": "sqlserver",
    "sql_server": "sqlserver",
    "mariadb": "mysql",
}

_MAX_IDENT_LEN = 128
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class UnsupportedDriverError(ValueError):
    """未知/未启用的驱动。消息是给管理员看的中文结论。"""


@dataclass(frozen=True)
class ParamSpec:
    """驱动扩展参数的一项（白名单）。"""

    key: str
    label: str
    default: str = ""
    choices: tuple[str, ...] = ()
    max_len: int = 128
    required: bool = False


@dataclass(frozen=True)
class DriverSpec:
    key: str
    label: str
    sqlglot_dialect: str
    default_port: int | None
    quote_style: str  # backtick / double / bracket
    requires_password: bool
    supports_upload: bool
    db_name_label: str
    params: tuple[ParamSpec, ...] = field(default_factory=tuple)

    @property
    def driver(self) -> str:
        return self.key


DRIVER_SPECS: dict[str, DriverSpec] = {
    "mysql": DriverSpec(
        key="mysql",
        label="MySQL / MariaDB",
        sqlglot_dialect="mysql",
        default_port=3306,
        quote_style="backtick",
        requires_password=True,
        supports_upload=True,
        db_name_label="数据库名",
    ),
    "postgresql": DriverSpec(
        key="postgresql",
        label="PostgreSQL",
        sqlglot_dialect="postgres",
        default_port=5432,
        quote_style="double",
        requires_password=True,
        supports_upload=True,
        db_name_label="数据库名",
        params=(
            ParamSpec("schema", "模式（schema）", default="public", max_len=128),
            ParamSpec(
                "sslmode",
                "SSL 模式",
                default="prefer",
                choices=(
                    "disable",
                    "allow",
                    "prefer",
                    "require",
                    "verify-ca",
                    "verify-full",
                ),
                max_len=16,
            ),
        ),
    ),
    "oracle": DriverSpec(
        key="oracle",
        label="Oracle",
        sqlglot_dialect="oracle",
        default_port=1521,
        quote_style="double",
        requires_password=True,
        supports_upload=True,
        db_name_label="服务名 / SID",
        params=(
            ParamSpec(
                "mode",
                "连接方式",
                default="service_name",
                choices=("service_name", "sid"),
                max_len=16,
            ),
        ),
    ),
    "sqlserver": DriverSpec(
        key="sqlserver",
        label="SQL Server",
        sqlglot_dialect="tsql",
        default_port=1433,
        quote_style="bracket",
        requires_password=True,
        supports_upload=True,
        db_name_label="数据库名",
        params=(
            ParamSpec("instance", "实例名", default="", max_len=128),
        ),
    ),
    "sqlite": DriverSpec(
        key="sqlite",
        label="SQLite（本地只读文件）",
        sqlglot_dialect="sqlite",
        default_port=None,
        quote_style="double",
        requires_password=False,
        supports_upload=False,
        db_name_label="数据库文件",
    ),
}


def supported_drivers() -> tuple[str, ...]:
    return tuple(DRIVER_SPECS)


def get_spec(driver: str | None) -> DriverSpec:
    key = normalize_driver(driver)
    return DRIVER_SPECS[key]


def _driver_message() -> str:
    labels = "、".join(spec.label for spec in DRIVER_SPECS.values())
    return f"数据源类型不受支持，可选：{labels}"


def normalize_driver(raw: str | None) -> str:
    """驱动规范化：空值按 mysql（兼容存量行），未知值明确拒绝。"""
    value = str(raw or "").strip().lower()
    if not value:
        return DEFAULT_DRIVER
    value = _ALIASES.get(value, value)
    if value not in DRIVER_SPECS:
        raise UnsupportedDriverError(_driver_message())
    return value


def driver_of(ds: Mapping[str, Any]) -> str:
    """登记行的驱动；空值回落 mysql（存量行），未知非空值 fail-closed。"""
    value = str(ds.get("driver") or "").strip().lower()
    if not value:
        return DEFAULT_DRIVER
    return normalize_driver(value)


def default_port(driver: str | None) -> int | None:
    return get_spec(driver).default_port


def _as_text(value: Any, *, label: str, max_len: int) -> str:
    if isinstance(value, bool):
        text = "true" if value else "false"
    elif value is None:
        text = ""
    else:
        text = str(value).strip()
    if _CONTROL_RE.search(text):
        raise UnsupportedDriverError(f"{label}不能包含控制字符")
    if len(text) > max_len:
        raise UnsupportedDriverError(f"{label}过长（最多 {max_len} 字）")
    return text


def normalize_params(driver: str | None, raw: Any) -> dict[str, str]:
    """驱动扩展参数 → 白名单字典。

    只接受该驱动声明的键；未知键明确拒绝（避免「填了但永远不生效」）。
    空值回落到 ParamSpec 的默认值。
    """
    spec = get_spec(driver)
    if raw in (None, ""):
        data: dict[str, Any] = {}
    elif isinstance(raw, Mapping):
        data = dict(raw)
    elif isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise UnsupportedDriverError("驱动扩展参数不是合法的 JSON") from exc
        if parsed in (None, ""):
            data = {}
        elif isinstance(parsed, Mapping):
            data = dict(parsed)
        else:
            raise UnsupportedDriverError("驱动扩展参数必须是 JSON 对象")
    else:
        raise UnsupportedDriverError("驱动扩展参数必须是 JSON 对象")

    allowed = {item.key: item for item in spec.params}
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        raise UnsupportedDriverError(
            f"{spec.label} 不支持参数：{'、'.join(unknown)}；"
            f"可选：{'、'.join(allowed) or '（无）'}"
        )

    result: dict[str, str] = {}
    for key, item in allowed.items():
        text = _as_text(
            data.get(key, item.default), label=item.label, max_len=item.max_len
        )
        if item.required and not text:
            raise UnsupportedDriverError(f"{item.label}不能为空")
        if text and item.choices and text not in item.choices:
            raise UnsupportedDriverError(
                f"{item.label}只能是：{'、'.join(item.choices)}"
            )
        if text or item.default:
            result[key] = text
    return result


def public_params(driver: str | None, raw: Any) -> dict[str, str]:
    """接口回显用的参数（不含任何敏感值；当前参数都不是秘密）。"""
    try:
        return normalize_params(driver, raw)
    except UnsupportedDriverError:
        return {}


def quote_identifier(name: Any, driver: str | None = None) -> str:
    """按驱动引用标识符（用于服务端生成的 SQL）。

    调用方别名是用户可控文本：一律转义引号，而不是拒绝——拒绝会让
    「模型起了个带引号的别名」变成整条查询失败。
    """
    spec = get_spec(driver)
    text = str(name if name is not None else "").strip()
    if not text:
        raise UnsupportedDriverError("标识符不能为空")
    if _CONTROL_RE.search(text):
        raise UnsupportedDriverError("标识符不能包含控制字符")
    if len(text) > _MAX_IDENT_LEN:
        raise UnsupportedDriverError(f"标识符过长（最多 {_MAX_IDENT_LEN} 字）")
    if spec.quote_style == "backtick":
        return "`" + text.replace("`", "``") + "`"
    if spec.quote_style == "bracket":
        return "[" + text.replace("]", "]]") + "]"
    return '"' + text.replace('"', '""') + '"'


def quote_identifier_strict(
    name: Any, driver: str | None = None, *, max_len: int = 64
) -> str:
    """严格引用（用于内省拿到的表名/列名）：含引号直接拒绝。"""
    spec = get_spec(driver)
    text = str(name if name is not None else "").strip()
    if not text or len(text) > max_len or _CONTROL_RE.search(text):
        raise UnsupportedDriverError("非法的表名或列名（为空、含控制字符或长度超限）")
    if spec.quote_style == "backtick" and "`" in text:
        raise UnsupportedDriverError("非法的表名或列名（含反引号）")
    if spec.quote_style == "double" and '"' in text:
        raise UnsupportedDriverError("非法的表名或列名（含双引号）")
    if spec.quote_style == "bracket" and "]" in text:
        raise UnsupportedDriverError("非法的表名或列名（含右方括号）")
    return quote_identifier(text, spec.key)


__all__ = [
    "DEFAULT_DRIVER",
    "DRIVER_SPECS",
    "DriverSpec",
    "ParamSpec",
    "UnsupportedDriverError",
    "default_port",
    "driver_of",
    "get_spec",
    "normalize_driver",
    "normalize_params",
    "public_params",
    "quote_identifier",
    "quote_identifier_strict",
    "supported_drivers",
]
