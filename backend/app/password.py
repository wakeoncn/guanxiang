"""管理员口令哈希：PBKDF2-HMAC-SHA256（标准库实现，不引第三方依赖）。

存储格式（自描述，便于将来换算法时逐行迁移）：

    pbkdf2_sha256$<迭代次数>$<盐 hex>$<摘要 hex>

为什么不用 bcrypt/argon2：本项目没有这两个依赖，而口令校验是登录必经路径，
多一个二进制依赖就多一种装不上的可能。PBKDF2-HMAC-SHA256 是 NIST SP 800-132
推荐的方案，21 万次迭代（OWASP 2023 建议值）下单次校验约几十毫秒。

注意：`verify_password` 对任何畸形输入返回 False，绝不抛异常——登录失败必须是
「口令不对」，不能是「哈希格式坏了」这种能把内部状态泄露给调用方的错误。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

ALGORITHM = "pbkdf2_sha256"
ITERATIONS = 210_000
SALT_BYTES = 16
DIGEST_BYTES = 32


def hash_password(password: str, *, iterations: int = ITERATIONS) -> str:
    """生成可入库的口令哈希（每次调用用新的随机盐）。"""
    salt = secrets.token_hex(SALT_BYTES)
    digest = _derive(password, salt, iterations)
    return f"{ALGORITHM}${iterations}${salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    """校验口令；任何畸形哈希都返回 False（不抛异常）。"""
    if not password or not stored:
        return False
    parts = stored.split("$")
    if len(parts) != 4:
        return False
    algorithm, raw_iterations, salt, expected = parts
    if algorithm != ALGORITHM:
        return False
    try:
        iterations = int(raw_iterations)
    except ValueError:
        return False
    if iterations <= 0 or not salt or not expected:
        return False
    actual = _derive(password, salt, iterations)
    return hmac.compare_digest(actual, expected)


def _derive(password: str, salt: str, iterations: int) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
        dklen=DIGEST_BYTES,
    ).hex()
