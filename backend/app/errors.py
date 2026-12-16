"""统一错误处理（P3）：错误码 + 脱敏。

原则：
  - 界面只回安全文案 + 临时错误码；错误细节（含异常栈）只落服务端日志，
    管理员按错误码在日志中定位，避免把用户名/密码/key/IP/端口等泄露给前端。
"""

from __future__ import annotations

import logging
import re
import secrets
import string

from app import i18n
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)

# 脱敏规则：凭据 / key / token / 账号 / 连接串 / IP / 主机端口
_SENSITIVE = [
    re.compile(r"(?i)(password|passwd|pwd)\s*[:=]\s*\S+"),
    re.compile(r"(?i)(api[_-]?key|access[_-]?key|secret|auth[_-]?token|token)\s*[:=]\s*\S+"),
    re.compile(r"(?i)(user(name)?|username)\s*[:=]\s*\S+"),
    re.compile(r"(?i)\b(mysql|mariadb|postgres(?:ql)?|redis|mongodb)://\S+"),
    re.compile(r"(?i)user\s+'[^']*'@'[^']*'"),  # pymysql 拒绝访问：'user'@'host'
    re.compile(r"(?i)(host|hostname|port)\s*[:=]\s*\S+"),
    re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"),  # IPv4
]

_ALPHABET = string.ascii_uppercase + string.digits


def generate_error_code() -> str:
    """生成临时错误码（8 位大写字母数字，便于用户口述给管理员）。"""
    return "".join(secrets.choice(_ALPHABET) for _ in range(8))


def sanitize(text: str) -> str:
    """脱敏：把凭据、IP、端口等敏感信息替换为 <redacted>。"""
    result = text or ""
    for pat in _SENSITIVE:
        result = pat.sub("<redacted>", result)
    return result


def public_error(code: str, fallback: str = "查询失败") -> str:
    """回给用户的安全文案：分类提示 + 错误码。"""
    return f"{fallback}（错误码 {code}），请稍后重试或联系管理员并提供该错误码。"


# --------------------------------------------------------------------------- #
# 统一错误契约（全局规范，2026-11-08）
#
# 每个错误响应都带三样东西：
#   - detail      中文可读原因（字符串；前端直接展示）
#   - error_code  8 位错误码，服务端日志用同一个码
#   - request_id  请求标识，同时回写到响应头 X-Request-Id
#
# 请求参数校验是曾经最容易丢原因的地方：FastAPI 默认把 Pydantic 错误数组
# 塞进 detail，前端只认字符串，管理员最后只看到「请求失败（HTTP 422）」。
# 这里把它翻译成「哪个字段、为什么错」，且**绝不回显请求值**（可能是误粘的
# 口令或密钥，见约束 2 / 14）。
# --------------------------------------------------------------------------- #

# 请求字段 → 中文名。未登记的字段名原样展示，保证仍可定位。
FIELD_LABELS: dict[str, str] = {
    "code": "编码",
    "name": "名称",
    "driver": "类型",
    "host": "主机",
    "port": "端口",
    "db_user": "账号",
    "db_name": "库名 / 文件路径",
    "charset": "字符集",
    "domain_id": "归属数据域",
    "domain_ids": "数据域",
    "domain_code": "数据域编码",
    "domain_name": "数据域名",
    "read_only": "只读",
    "remark": "备注",
    "file": "文件",
    "file_name": "文件名",
    "keyword": "关键词",
    "limit": "条数",
    "offset": "偏移量",
    "username": "用户名",
    "password": "口令",
    "role_type": "角色",
    "phone": "手机号",
    "status": "状态",
    "question": "问题",
    "depth": "思考深度",
    "thread_id": "线程",
    "ask_id": "提问",
    "sql": "SQL",
    "tables": "表",
    "columns": "列",
    "reason": "原因",
    "content": "内容",
    "title": "标题",
    "comment": "备注",
    "start": "开始时间",
    "end": "结束时间",
    "kind": "类型",
    "filters": "筛选条件",
    "model": "模型",
    "provider": "服务商",
    "base_url": "接口地址",
    "prompt": "提示词",
    "days": "天数",
    "year_months": "月份",
}

_INPUT_LOCATIONS = {"body", "query", "path", "header", "cookie"}


def _field_of(loc) -> str:
    """Pydantic 的 loc → 字段路径；去掉 body/query 与列表下标。"""
    return ".".join(
        str(part)
        for part in (loc or ())
        if not isinstance(part, int) and str(part) not in _INPUT_LOCATIONS
    )


def _label_of(field: str) -> str:
    if not field:
        return "请求体"
    return FIELD_LABELS.get(field.split(".")[-1], field.split(".")[-1])


def _validation_reason(err: dict) -> str:
    """Pydantic 错误类型 → 中文原因（只描述规则，不带输入值）。"""
    kind = str(err.get("type") or "")
    ctx = err.get("ctx") or {}
    if kind == "missing":
        return "不能为空"
    if kind == "string_too_short":
        minimum = ctx.get("min_length")
        if minimum in (None, 0, 1):
            return "不能为空"
        return f"长度至少 {minimum} 个字符"
    if kind == "string_too_long":
        maximum = ctx.get("max_length")
        return f"最多 {maximum} 个字符" if maximum else "长度超出上限"
    if kind in {"string_type", "bytes_type"}:
        return "必须是文本"
    if kind in {"int_type", "int_parsing", "int_from_float"}:
        return "必须是整数"
    if kind in {"float_type", "float_parsing", "decimal_parsing"}:
        return "必须是数字"
    if kind in {"bool_type", "bool_parsing"}:
        return "必须是布尔值"
    if kind in {"list_type", "tuple_type", "set_type"}:
        return "必须是列表"
    if kind in {"dict_type", "model_type", "model_attributes_type"}:
        return "必须是对象"
    if kind == "json_invalid":
        return "不是合法的 JSON"
    if kind in {
        "datetime_parsing",
        "datetime_type",
        "date_parsing",
        "date_from_datetime_parsing",
        "date_from_datetime_type",
        "time_parsing",
        "time_type",
    }:
        return "日期时间格式不正确"
    if kind in {"literal_error", "enum", "enum_member"}:
        expected = ctx.get("expected")
        return f"只能是：{expected}" if expected else "取值不在允许范围"
    if kind == "extra_forbidden":
        return "不支持该字段"
    if kind == "value_error":
        return "取值不合法"
    if kind in {"uuid_parsing", "uuid_type", "url_parsing", "url_type"}:
        return "格式不正确"
    if kind == "string_pattern_mismatch":
        return "格式不正确"
    return "格式不正确"


def translate_validation_errors(errors: list[dict]) -> tuple[str, list[dict]]:
    """请求校验错误 → （中文总述，逐字段明细）。

    同一字段的同一原因只保留一条：FastAPI 可能对同一个字段给出多条
    （如空字符串同时触发 min_length 与 pattern），逐条罗列只会让人更糊涂。
    """
    items: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for err in errors or []:
        field = _field_of(err.get("loc"))
        label = _label_of(field)
        reason = _validation_reason(err)
        key = (field, reason)
        if key in seen:
            continue
        seen.add(key)
        items.append({"field": field or "(请求体)", "label": label, "message": reason})
    if not items:
        return "请求参数有误，请检查后重试", []
    detail = "请求参数有误：" + "；".join(
        f"{item['label']}{item['message']}" for item in items
    )
    return detail, items


def request_id_of(request) -> str:
    rid = getattr(getattr(request, "state", None), "request_id", "")
    return rid if isinstance(rid, str) and rid else generate_error_code()


def error_response(
    request,
    status_code: int,
    detail,
    *,
    code: str | None = None,
    errors: list[dict] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """统一错误响应：中文 detail + 错误码 + 请求 ID（头与正文一致）。"""
    rid = request_id_of(request)
    body: dict = {"detail": i18n.translate(detail), "request_id": rid}
    if code:
        body["error_code"] = code
    if errors:
        body["errors"] = errors
    merged = dict(headers or {})
    merged.setdefault("X-Request-Id", rid)
    return JSONResponse(status_code=status_code, content=body, headers=merged)


_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


class RequestIdMiddleware:
    """给每个请求分配可追溯的 request_id，并回写 X-Request-Id。

    调用方自带合法 ID 时沿用（便于跨系统串联）；非法值不落日志，换成新的
    8 位错误码，避免日志注入。
    """

    def __init__(self, app):  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send):  # noqa: ANN001
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        incoming = Headers(scope=scope).get("x-request-id", "")
        rid = incoming if _REQUEST_ID_RE.match(incoming or "") else generate_error_code()
        scope.setdefault("state", {})["request_id"] = rid

        async def _send(message):  # noqa: ANN001
            if message.get("type") == "http.response.start":
                MutableHeaders(scope=message)["X-Request-Id"] = rid
            await send(message)

        await self.app(scope, receive, _send)


# MySQL 错误码 → 面向用户的明确中文提示（已知错误正常提示，不裸露内部细节）。
_MYSQL_ERROR_HINTS = {
    1054: "查询字段不存在",
    1140: "查询分组有误，已按规范改写，请重试",
    1146: "查询的数据表不存在，可能尚未建表或未授权",
    # 权限不足（账号无库/表/列权限）
    1044: "数据源无访问权限",
    1045: "数据源无访问权限",
    1142: "数据源无访问权限",
    1143: "数据源无访问权限",
    1227: "数据源无访问权限",
}


def mysql_error_hint(exc: Exception) -> str | None:
    """从 pymysql 异常提取错误码，返回对应中文提示；非已知码返回 None。

    pymysql 异常 args 形如 (1049, "Unknown database ...")，取 args[0] 作错误码。
    """
    code = _mysql_error_code(exc)
    return _MYSQL_ERROR_HINTS.get(code) if code is not None else None


# MySQL 连接类错误码（连不上 / 断开 / 超载）→ 属环境故障，应答 503 供重试
_MYSQL_CONNECT_CODES = {1040, 2002, 2003, 2006, 2013}


def is_mysql_connect_error(exc: Exception) -> bool:
    """判断是否数据库连接类错误（连不上 / 断开 / 超载），用于映射 503。"""
    code = _mysql_error_code(exc)
    return code in _MYSQL_CONNECT_CODES if code is not None else False


def _mysql_error_code(exc: Exception) -> int | None:
    """从异常 args 提取 MySQL 错误码；非整数错误码（或无）返回 None。"""
    try:
        code = exc.args[0]  # type: ignore[attr-defined]
    except (AttributeError, IndexError, TypeError):
        return None
    return code if isinstance(code, int) else None
