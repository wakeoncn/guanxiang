"""数据源密码的加密存储（AES-256-GCM）。

红线：
- 主密钥只从环境变量 `GUANXIANG_SECRET_KEY` 读取，不进库、不进接口、不进日志；
- 明文密码只在内存里存在，绝不落库/回显；
- 密文绑定数据源编码（AAD），防止把 A 行的密文挪到 B 行；
- 解密失败明确报错，不静默回退到环境变量。

密钥格式：64 位 hex，或 44 位 base64（解码后 32 字节）。
存储格式：base64(nonce(12) + ciphertext + tag)。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import os
from typing import Mapping

KEY_ENV = "GUANXIANG_SECRET_KEY"
KEY_BYTES = 32
NONCE_BYTES = 12


class SecretKeyError(Exception):
    """主密钥缺失/格式错误/解密失败。消息可直接给管理员看。"""


def _raw_key(env: Mapping[str, str] | None = None) -> str:
    source = env if env is not None else os.environ
    return str(source.get(KEY_ENV) or "").strip()


def load_key(env: Mapping[str, str] | None = None) -> bytes:
    """读取并校验主密钥；缺失或格式错误抛 SecretKeyError。"""
    raw = _raw_key(env)
    if not raw:
        raise SecretKeyError(
            f"未配置主密钥 {KEY_ENV}：如需在管理端保存数据源密码，"
            "请在服务端环境变量中配置 32 字节密钥"
        )
    key = _decode_key(raw)
    if key is None:
        raise SecretKeyError(
            f"{KEY_ENV} 格式不正确：应为 64 位十六进制或 44 位 base64（解码后 32 字节）"
        )
    return key


def _decode_key(raw: str) -> bytes | None:
    candidates: list[bytes] = []
    try:
        if len(raw) == KEY_BYTES * 2:
            candidates.append(bytes.fromhex(raw))
    except ValueError:
        pass
    try:
        candidates.append(base64.b64decode(raw, validate=True))
    except (binascii.Error, ValueError):
        pass
    for value in candidates:
        if len(value) == KEY_BYTES:
            return value
    return None


def configured(env: Mapping[str, str] | None = None) -> bool:
    try:
        load_key(env)
        return True
    except SecretKeyError:
        return False


def key_id(env: Mapping[str, str] | None = None) -> str | None:
    """主密钥指纹（前 8 位），用于识别密钥是否更换。"""
    try:
        key = load_key(env)
    except SecretKeyError:
        return None
    return hashlib.sha256(key).hexdigest()[:8]


def _aad(code: str) -> bytes:
    return f"datasource:{str(code or '').strip().upper()}".encode("utf-8")


def encrypt(plaintext: str, *, code: str, env: Mapping[str, str] | None = None) -> tuple[str, str]:
    """明文 → (密文 base64, 密钥指纹)。"""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:  # pragma: no cover
        raise SecretKeyError(
            "未安装加密依赖 cryptography：请执行 pip install -r backend/requirements.txt"
        ) from exc
    key = load_key(env)
    nonce = os.urandom(NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, str(plaintext).encode("utf-8"), _aad(code))
    payload = base64.b64encode(nonce + ciphertext).decode("ascii")
    return payload, key_id(env) or ""


def decrypt(
    payload: str, *, code: str, env: Mapping[str, str] | None = None
) -> str:
    """密文 base64 → 明文；失败抛 SecretKeyError。"""
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as exc:  # pragma: no cover
        raise SecretKeyError(
            "未安装加密依赖 cryptography：请执行 pip install -r backend/requirements.txt"
        ) from exc
    key = load_key(env)
    try:
        raw = base64.b64decode(str(payload), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SecretKeyError("数据源密码密文格式不正确，请在「数据接入」重新保存密码") from exc
    if len(raw) <= NONCE_BYTES:
        raise SecretKeyError("数据源密码密文格式不正确，请在「数据接入」重新保存密码")
    nonce, ciphertext = raw[:NONCE_BYTES], raw[NONCE_BYTES:]
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, _aad(code))
    except Exception as exc:  # noqa: BLE001 —— 不暴露底层细节
        raise SecretKeyError(
            "数据源密码无法解密：主密钥可能已更换，请在「数据接入」重新保存密码"
        ) from exc
    return plaintext.decode("utf-8")


__all__ = [
    "KEY_ENV",
    "KEY_BYTES",
    "SecretKeyError",
    "configured",
    "decrypt",
    "encrypt",
    "key_id",
    "load_key",
]
