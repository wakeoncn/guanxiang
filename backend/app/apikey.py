"""分析接口 API Key 管理（数据库分析技能）。

AI 工具无法走浏览器登录，改用长期 API Key：
  - 明文仅创建响应返回一次，库里只存 SHA-256 摘要（key_hash 唯一键）；
  - Key 绑定业务用户 user_id，域权限/行级权限/审计全部继承该用户；
  - status=0 即时吊销；last_used_at fail-safe 更新（失败不影响鉴权）；
  - expires_at 过期即失效（长期凭据退路）；domain_ids 可把 Key 收窄到
    部分数据域（只减不增——Key 永远拿不到绑定用户没有的域）。
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
from datetime import datetime

logger = logging.getLogger(__name__)

# 展示用密钥前缀长度（非完整密钥，用于识别"哪一把"）
KEY_PREFIX_LEN = 8


class ApiKeyNotFoundError(Exception):
    """API 密钥不存在。"""


class ApiKeyUserInvalidError(Exception):
    """绑定的业务用户不存在或已停用。"""


def hash_key(raw: str) -> str:
    """明文密钥 → SHA-256 摘要（库里只存这个）。"""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_api_key(
    conn,
    *,
    user_id: int,
    name: str,
    expires_at: datetime | None = None,
    domain_ids: list[int] | None = None,
) -> dict:
    """签发密钥：绑定业务用户；明文仅本次返回，之后不可再取。

    expires_at=None 表示长期有效；domain_ids=None 表示随绑定用户的全部数据域，
    给定则把 Key 收窄到这些域（越权访问该域之外的域 → 403）。
    """
    _require_active_user(conn, user_id)
    raw = secrets.token_urlsafe(32)
    stored_domains = _dump_domain_ids(domain_ids)
    sql = (
        "INSERT INTO sys_api_key"
        " (key_prefix, key_hash, user_id, name, status, expires_at, domain_ids)"
        " VALUES (%s, %s, %s, %s, 1, %s, %s)"
    )
    with conn.cursor() as cur:
        cur.execute(
            sql,
            (
                raw[:KEY_PREFIX_LEN], hash_key(raw), user_id, name.strip(),
                expires_at, stored_domains,
            ),
        )
        key_id = cur.lastrowid
    conn.commit()
    return {
        "id": key_id,
        "api_key": raw,
        "user_id": user_id,
        "name": name.strip(),
        "expires_at": expires_at.isoformat() if expires_at else None,
        # 回显与落库一致（去重排序后）；None=不限域
        "domain_ids": parse_domain_ids(stored_domains),
    }


def list_api_keys(conn) -> list[dict]:
    """密钥列表（管理员视角）；绝不返回 hash 与明文。

    带出绑定用户姓名（LEFT JOIN，用户被删也要能看见这把 Key 的存在），
    以及服务端判定的 state——「这把还能用吗」与 resolve_api_key 的鉴权条件
    必须同源，否则页面会显示一把「看起来生效、实际已被拒」的密钥。
    """
    sql = (
        "SELECT k.id, k.key_prefix, k.user_id, k.name, k.status, k.last_used_at,"
        " k.created_at, k.expires_at, k.domain_ids, k.total_calls,"
        " u.name AS user_name, u.username AS username"
        " FROM sys_api_key k LEFT JOIN sys_user u ON u.id = k.user_id"
        " ORDER BY k.id"
    )
    with conn.cursor() as cur:
        cur.execute(sql)
        rows = cur.fetchall()
    for row in rows:
        row["domain_ids"] = parse_domain_ids(row.get("domain_ids"))
        row["state"] = key_state(row.get("status"), row.get("expires_at"))
    return rows


def key_state(status, expires_at, now: datetime | None = None) -> str:
    """密钥可用性三态：revoked / expired / active（与 resolve_api_key 判据一致）。"""
    if int(status or 0) != 1:
        return "revoked"
    if expires_at is None:
        return "active"
    if isinstance(expires_at, str):  # 兼容驱动/替身给出的字符串
        try:
            expires_at = datetime.fromisoformat(expires_at)
        except ValueError:
            return "active"
    return "expired" if expires_at <= (now or datetime.now()) else "active"


def revoke_api_key(conn, key_id: int) -> dict:
    """吊销密钥（软删，保留审计线索）；幂等：已停用再次吊销不报错。"""
    sql = "SELECT id, status FROM sys_api_key WHERE id = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (key_id,))
        row = cur.fetchone()
    if row is None:
        raise ApiKeyNotFoundError("API 密钥不存在")
    if row["status"] == 0:
        return {"id": key_id, "status": 0}
    with conn.cursor() as cur:
        cur.execute("UPDATE sys_api_key SET status = 0 WHERE id = %s", (key_id,))
    conn.commit()
    return {"id": key_id, "status": 0}


def resolve_api_key(conn, raw_key: str) -> dict | None:
    """按明文密钥解析绑定用户；命中后 fail-safe 更新 last_used_at。

    返回 {id, user_id, name, expires_at, domain_ids}；无效/已吊销/绑定用户停用/
    已过期一律返回 None（调用方统一 401，不区分原因——避免向调用方暴露
    「密钥存在但已过期」这类信息）。具体原因只记服务端日志。
    """
    # 绑定用户停用后，其 Key 一并失效（避免停用账号继续读取元数据）
    sql = (
        "SELECT k.id, k.user_id, k.name, k.expires_at, k.domain_ids FROM sys_api_key k"
        " JOIN sys_user u ON u.id = k.user_id"
        " WHERE k.key_hash = %s AND k.status = 1 AND u.status = 1"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (hash_key(raw_key),))
        row = cur.fetchone()
    if row is None:
        return None
    if is_expired(row.get("expires_at")):
        logger.warning("API Key 已过期，拒绝：key_id=%s", row.get("id"))
        return None
    row["domain_ids"] = parse_domain_ids(row.get("domain_ids"))
    _touch_last_used(conn, row["id"])
    return row


def is_expired(expires_at, now: datetime | None = None) -> bool:
    """密钥是否已过期（expires_at 为 NULL/空 → 长期有效）。"""
    if not expires_at:
        return False
    if isinstance(expires_at, str):
        try:
            expires_at = datetime.fromisoformat(expires_at)
        except ValueError:
            logger.warning("API Key 过期时间无法解析，按已过期处理")
            return True
    return expires_at <= (now or datetime.now())


def parse_domain_ids(raw) -> list[int] | None:
    """domain_ids 列 → 域 id 列表；NULL/空/非法 → None（= 不限域，随绑定用户）。"""
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        try:
            raw = json.loads(text)
        except (ValueError, TypeError):
            logger.warning("API Key domain_ids 不是合法 JSON，按不限域处理")
            return None
    if not isinstance(raw, (list, tuple)):
        return None
    ids: list[int] = []
    for item in raw:
        try:
            value = int(item)
        except (TypeError, ValueError):
            continue
        if value > 0:
            ids.append(value)
    return sorted(set(ids)) or None


def _dump_domain_ids(domain_ids: list[int] | None) -> str | None:
    if domain_ids is None:
        return None
    cleaned = sorted({int(d) for d in domain_ids if int(d) > 0})
    return json.dumps(cleaned) if cleaned else None


def domain_allowed(key: dict, domain_id: int) -> bool:
    """Key 是否被授权访问该数据域（domain_ids 为 NULL → 不限，随绑定用户）。"""
    allowed = key.get("domain_ids")
    if not allowed:
        return True
    return int(domain_id) in set(allowed)


def record_query_call(conn, key_id: int) -> None:
    """累计成功查询次数（fail-safe：失败不影响查询结果返回）。"""
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE sys_api_key SET total_calls = total_calls + 1 WHERE id = %s",
                (key_id,),
            )
        conn.commit()
    except Exception:  # noqa: BLE001 —— 用量计数非关键路径
        logger.exception("更新 API Key total_calls 失败：key_id=%s", key_id)
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass


def _require_active_user(conn, user_id: int) -> None:
    """绑定用户必须存在且启用，防止给停用账号签发密钥。"""
    with conn.cursor() as cur:
        cur.execute("SELECT id FROM sys_user WHERE id = %s AND status = 1", (user_id,))
        row = cur.fetchone()
    if row is None:
        raise ApiKeyUserInvalidError("绑定的用户不存在或已停用")


def _touch_last_used(conn, key_id: int) -> None:
    """更新 last_used_at；失败只记日志，不影响鉴权主流程。"""
    try:
        with conn.cursor() as cur:
            cur.execute("UPDATE sys_api_key SET last_used_at = NOW() WHERE id = %s", (key_id,))
        conn.commit()
    except Exception:  # noqa: BLE001 —— last_used_at 非关键路径
        logger.exception("更新 API Key last_used_at 失败")
        try:
            conn.rollback()
        except Exception:  # noqa: BLE001
            pass
