"""大模型配置注册表：可以配置多个，**全局只有一个在生效**。

原先大模型完全由环境变量决定（`app.llm.default_client`：有 `ANTHROPIC_*`
就走 Anthropic，否则走 OpenAI 兼容端点），管理端既看不见、也换不了。
现在改成一张登记表，规则与数据源注册表保持一致：

1. **密钥永不落库、不出接口、不进审计**（约束 2）。表里只有 `secret_ref`
   ——一个环境变量名，默认由 `code` 派生为 `LLM_<CODE>_API_KEY`。API Key
   只在构造客户端那一瞬间从环境变量读进内存。
2. **`is_default = 1` 全局唯一**：启用新的会自动清掉旧的。「两个都启用」时
   「刚才那次识别用的是哪个模型」就没人说得清，排障方向会直接跑偏。
3. **没有启用项就明确失败，不回退环境变量**：回退会让「界面没配」和
   「界面配错了」表现成同一种现象——显示正常，实际用的是谁也不知道。
   占位实现 `app.llm.UnavailableClient` 在调用时抛中文错误，启动不受影响。
4. **每次请求现查一次系统库**（与平台查询源同一原则）：换模型要立刻生效，
   不值得做进程内缓存。

接口只回 `configured` / `not_configured`（与 `/api/health/config` 同一口径）：
管理员需要知道密钥配没配，不需要看到密钥。
"""

from __future__ import annotations

import logging
import os
import re

logger = logging.getLogger(__name__)

# code 会进环境变量名（LLM_<CODE>_API_KEY），字符集收得很紧：
# 首字符字母 + 大写字母/数字/下划线，2~32 位。
_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,31}$")

# 提供方：决定用哪套协议发请求，不是自由文本
PROVIDERS: dict[str, str] = {
    "openai": "OpenAI 兼容",
    "anthropic": "Anthropic Messages",
}

MAX_NAME_LEN = 200
MAX_URL_LEN = 255
MAX_MODEL_LEN = 128
MAX_REF_LEN = 128
MAX_REMARK_LEN = 500
# 注册表是给人看的清单，不是分页数据：一次给全，到顶如实截断
MAX_LIST = 200

# 连通测试三态。NULL 与 0 都「不是 1」：随手写成 `ok ? 正常 : 失败` 会把
# 「从未检测」说成「检测失败」，而这两件事让管理员去做的事完全不同。
CHECK_NEVER = "never"
CHECK_OK = "ok"
CHECK_FAILED = "failed"

CHECK_OK_MESSAGE = "调用正常"


class LLMConfigError(Exception):
    """配置层错误：`detail` 是给管理员看的中文结论，`status` 是 HTTP 状态。"""

    def __init__(self, detail: str, status: int = 422):
        super().__init__(detail)
        self.detail = detail
        self.status = status


class LLMConfigNotFound(LLMConfigError):
    def __init__(self, detail: str = "大模型配置不存在"):
        super().__init__(detail, status=404)


class LLMCodeExists(LLMConfigError):
    def __init__(self, detail: str = "该大模型编码已存在"):
        super().__init__(detail, status=409)


class LLMNotConfigured(Exception):
    """没有可用的大模型配置。`detail` 给管理员照做，用户侧文案由调用方决定。"""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


# --------------------------------------------------------------------------- #
# 纯函数：code / secret_ref / 密钥解析
# --------------------------------------------------------------------------- #


def normalize_code(raw: str) -> str:
    """编码规范化：去空格、转大写、校验字符集。"""
    code = (raw or "").strip().upper()
    if not _CODE_RE.match(code):
        raise LLMConfigError(
            "大模型编码只能是 2~32 位大写字母、数字、下划线，且以字母开头"
            "（它会拼进环境变量名 LLM_<编码>_API_KEY）"
        )
    return code


def default_secret_ref(code: str) -> str:
    """编码 → 密钥环境变量名。**唯一派生处**：注册与解析读同一份规则。"""
    return f"LLM_{normalize_code(code)}_API_KEY"


def _env(env: dict | None) -> dict:
    return env if env is not None else os.environ


def resolve_api_key(row: dict, *, env: dict | None = None) -> str:
    """取 API Key（只在构造客户端瞬间调用）。未配置返回空串。"""
    secret_ref = str(row.get("secret_ref") or "")
    if not secret_ref:
        return ""
    return (_env(env).get(secret_ref) or "").strip()


def secret_configured(row: dict, *, env: dict | None = None) -> bool:
    """密钥是否已配置（只回布尔，不回值，连长度都不给）。"""
    return bool(resolve_api_key(row, env=env))


def check_state(row: dict) -> str:
    """连通测试结论三态（`never` / `ok` / `failed`）。"""
    value = row.get("last_check_ok")
    if value is None:
        return CHECK_NEVER
    return CHECK_OK if int(value) else CHECK_FAILED


# --------------------------------------------------------------------------- #
# 读
# --------------------------------------------------------------------------- #

_PUBLIC_COLUMNS = (
    "id, code, name, provider, base_url, model, secret_ref, is_default, remark,"
    " last_check_at, last_check_ok, last_check_message, created_at, updated_at"
)


def to_public(row: dict, *, env: dict | None = None) -> dict:
    """行 → 接口可见结构（白名单式输出，以后加列也不会自动漏出去）。"""
    item = {key: row.get(key) for key in _PUBLIC_COLUMNS.split(", ")}
    item["provider_name"] = PROVIDERS.get(str(item.get("provider")), "")
    item["secret_configured"] = (
        "configured" if secret_configured(row, env=env) else "not_configured"
    )
    item["check_state"] = check_state(row)
    return item


def list_configs(conn, *, env: dict | None = None) -> dict:
    """配置清单（启用的排最前，其余按 id）。"""
    sql = (
        f"SELECT {_PUBLIC_COLUMNS} FROM sys_llm_config"
        " ORDER BY is_default DESC, id"
    )
    with conn.cursor() as cur:
        cur.execute(sql, [])
        rows = cur.fetchall() or []
    items = [to_public(dict(row), env=env) for row in rows]
    return {"items": items[:MAX_LIST], "total": len(items), "limit": MAX_LIST}


def get_config(conn, cfg_id: int) -> dict:
    """单条（内部用，含原始行；对外请再过一次 to_public）。"""
    sql = f"SELECT {_PUBLIC_COLUMNS} FROM sys_llm_config WHERE id = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (int(cfg_id),))
        row = cur.fetchone()
    if not row:
        raise LLMConfigNotFound()
    return dict(row)


def default_config(conn) -> dict | None:
    """启用中的配置行（`is_default = 1`），没有则 None。"""
    sql = (
        f"SELECT {_PUBLIC_COLUMNS} FROM sys_llm_config"
        " WHERE is_default = 1 ORDER BY id LIMIT 1"
    )
    with conn.cursor() as cur:
        cur.execute(sql, [])
        row = cur.fetchone()
    return dict(row) if row else None


def require_default(conn, *, env: dict | None = None) -> dict:
    """启用中的配置；不可用时抛 `LLMNotConfigured`（中文、可照做）。"""
    row = default_config(conn)
    if row is None:
        raise LLMNotConfigured(
            "平台还没有启用大模型：请到「安全与审计 → 大模型」登记一个端点并启用"
        )
    if not secret_configured(row, env=env):
        raise LLMNotConfigured(
            f"启用中的大模型 {row.get('code')} 的密钥未配置：请在服务端环境变量"
            f" {row.get('secret_ref')} 中配置后重试"
        )
    return row


# --------------------------------------------------------------------------- #
# 写
# --------------------------------------------------------------------------- #


def _clean_text(raw, *, field: str, max_len: int, required: bool) -> str | None:
    text = str(raw).strip() if raw is not None else ""
    if not text:
        if required:
            raise LLMConfigError(f"{field}不能为空")
        return None
    if len(text) > max_len:
        raise LLMConfigError(f"{field}不能超过 {max_len} 个字符")
    return text


def _clean_provider(raw) -> str:
    provider = (str(raw).strip().lower() if raw is not None else "") or "openai"
    if provider not in PROVIDERS:
        allowed = "、".join(PROVIDERS)
        raise LLMConfigError(f"提供方只能是 {allowed} 之一")
    return provider


def _clean_base_url(raw) -> str:
    url = _clean_text(raw, field="接口地址", max_len=MAX_URL_LEN, required=True)
    if not url.startswith(("http://", "https://")):
        raise LLMConfigError("接口地址必须以 http:// 或 https:// 开头")
    return url.rstrip("/")


def create_config(
    conn,
    *,
    code: str,
    name: str,
    provider: str,
    base_url: str,
    model: str,
    remark: str | None = None,
    secret_ref: str | None = None,
    env: dict | None = None,
) -> dict:
    """登记一个配置（**不自动启用**：启用是单独的动作，见 `activate`）。

    `secret_ref` 正常由 code 派生；只有存量部署的注册脚本会显式传入
    （沿用已有的 `LLM_API_KEY` / `ANTHROPIC_API_KEY`）。
    """
    norm = normalize_code(str(code or ""))
    if secret_ref is None:
        secret_ref = default_secret_ref(norm)
    ref = _clean_text(secret_ref, field="密钥变量名", max_len=MAX_REF_LEN, required=True)
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", ref or ""):
        raise LLMConfigError("密钥变量名只能是字母、数字、下划线，且不以数字开头")
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM sys_llm_config WHERE code = %s", (norm,))
        if cur.fetchone():
            raise LLMCodeExists()
        cur.execute(
            "INSERT INTO sys_llm_config"
            " (code, name, provider, base_url, model, secret_ref, remark)"
            " VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                norm,
                _clean_text(name, field="名称", max_len=MAX_NAME_LEN, required=True),
                _clean_provider(provider),
                _clean_base_url(base_url),
                _clean_text(model, field="模型名", max_len=MAX_MODEL_LEN, required=True),
                ref,
                _clean_text(remark, field="备注", max_len=MAX_REMARK_LEN, required=False),
            ),
        )
        cfg_id = cur.lastrowid
    conn.commit()
    return to_public(get_config(conn, int(cfg_id)), env=env)


_UPDATE_FIELDS = {
    "name": ("名称", MAX_NAME_LEN, True),
    "model": ("模型名", MAX_MODEL_LEN, True),
    "remark": ("备注", MAX_REMARK_LEN, False),
}


def update_config(conn, cfg_id: int, payload: dict, *, env: dict | None = None) -> dict:
    """改配置。**code 与 secret_ref 不在可改范围内**（换了 code 就换了变量名）。"""
    current = get_config(conn, cfg_id)
    sets: list[str] = []
    params: list = []
    for field, (label, max_len, required) in _UPDATE_FIELDS.items():
        if field not in payload:
            continue
        sets.append(f"{field} = %s")
        params.append(_clean_text(payload[field], field=label, max_len=max_len, required=required))
    if "provider" in payload:
        sets.append("provider = %s")
        params.append(_clean_provider(payload["provider"]))
    if "base_url" in payload:
        sets.append("base_url = %s")
        params.append(_clean_base_url(payload["base_url"]))
    if not sets:
        return to_public(current, env=env)
    params.append(int(cfg_id))
    with conn.cursor() as cur:
        cur.execute(f"UPDATE sys_llm_config SET {', '.join(sets)} WHERE id = %s", params)
    conn.commit()
    return to_public(get_config(conn, cfg_id), env=env)


def set_secret_ref(conn, cfg_id: int, secret_ref: str) -> None:
    """显式指定密钥变量名（只给存量部署的注册脚本用）。"""
    ref = _clean_text(secret_ref, field="密钥变量名", max_len=MAX_REF_LEN, required=True)
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", ref or ""):
        raise LLMConfigError("密钥变量名只能是字母、数字、下划线，且不以数字开头")
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_llm_config SET secret_ref = %s WHERE id = %s",
            (ref, int(cfg_id)),
        )
    conn.commit()


def activate(conn, cfg_id: int, *, env: dict | None = None) -> dict:
    """启用一条：先清掉旧的，再置位（全局唯一由这一步保证）。"""
    get_config(conn, cfg_id)  # 不存在 → 404
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_llm_config SET is_default = 0 WHERE is_default <> 0 AND id <> %s",
            (int(cfg_id),),
        )
        cur.execute(
            "UPDATE sys_llm_config SET is_default = 1 WHERE id = %s", (int(cfg_id),)
        )
    conn.commit()
    return to_public(get_config(conn, cfg_id), env=env)


def delete_config(conn, cfg_id: int) -> None:
    """删除未启用的配置。启用中的不能删：先启用另一个，或保留它。"""
    row = get_config(conn, cfg_id)
    if int(row.get("is_default") or 0) == 1:
        raise LLMConfigError(
            "启用中的大模型不能删除：请先启用另一个配置，再删除它", status=409
        )
    with conn.cursor() as cur:
        cur.execute("DELETE FROM sys_llm_config WHERE id = %s", (int(cfg_id),))
    conn.commit()


def record_check(conn, cfg_id: int, *, ok: bool, message: str) -> None:
    """记录一次检测结论（message 已脱敏：只有结论，没有地址/密钥）。"""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_llm_config"
            " SET last_check_at = NOW(), last_check_ok = %s, last_check_message = %s"
            " WHERE id = %s",
            (1 if ok else 0, (message or "")[:MAX_REMARK_LEN], int(cfg_id)),
        )
    conn.commit()


# --------------------------------------------------------------------------- #
# 客户端构造与连通测试
# --------------------------------------------------------------------------- #


def build_client(row: dict, *, env: dict | None = None):
    """按登记行构造 LLM 客户端（密钥只在此时从环境变量读出）。"""
    from app.llm import AnthropicClient, LLMError, OpenAICompatClient

    api_key = resolve_api_key(row, env=env)
    if not api_key:
        raise LLMError(
            "观象问数服务未配置，请联系管理员",
            detail=f"密钥未配置：请在服务端环境变量 {row.get('secret_ref')} 中配置",
        )
    provider = str(row.get("provider") or "openai")
    if provider == "anthropic":
        return AnthropicClient(
            base_url=row.get("base_url") or None,
            api_key=api_key,
            model=row.get("model") or None,
        )
    return OpenAICompatClient(
        base_url=row.get("base_url") or None,
        api_key=api_key,
        model=row.get("model") or None,
    )


def test_and_record(
    conn,
    cfg_id: int,
    *,
    env: dict | None = None,
    client_factory=None,
) -> dict:
    """真调一次最轻的请求验证地址 / 密钥 / 模型名，结论落 last_check_*。

    调不通是**正常返回值**（`ok: false` + 中文原因），不是 5xx：
    密钥没配、地址写错都是排查过程的一部分。
    """
    from app.llm import LLMError

    row = get_config(conn, cfg_id)
    ok = True
    message = CHECK_OK_MESSAGE
    factory = client_factory or build_client
    try:
        factory(row, env=env).ping()
    except LLMError as e:
        ok = False
        message = getattr(e, "detail", None) or str(e)
    except Exception:  # noqa: BLE001 —— 结论回落，不能把测试端点变成 500
        logger.warning("大模型连通测试异常：cfg_id=%s", cfg_id)
        ok = False
        message = "调用失败，请检查接口地址、模型名与网络"
    record_check(conn, cfg_id, ok=ok, message=message)
    return {
        "ok": ok,
        "message": message,
        "config": to_public(get_config(conn, cfg_id), env=env),
    }
