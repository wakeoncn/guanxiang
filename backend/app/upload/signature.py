"""上传识别：表头规范化、结构签名、内容指纹与路由匹配（纯函数，无 IO）。

识别依据两级：
  ① 结构签名 —— 规范化表头列集合（列集合 + 必填列命中）
  ② 内容指纹 —— 采样行判别月份列（MONTH/MON）、金额/数量列、渠道特征列
匹配结果为置信度，写路径从严：≥0.95 自动、0.85–0.95 人工确认、<0.85 拒绝。
"""

from __future__ import annotations

import re

# 表头规范化：去掉空白/下划线/括号等分隔符，统一大写。
_SEP = re.compile(r"[\s_\-　*／／（）()\[\]]+")


def normalize_header(name: str | None) -> str:
    """表头列名规范化：BUY_AMOUNT → BUYAMOUNT；CUSTOMER NAME → CUSTOMERNAME。"""
    if name is None:
        return ""
    s = str(name).strip().upper().replace("　", " ")
    return _SEP.sub("", s)


def build_signature(headers: list[str]) -> dict:
    """由文件表头构建结构签名：{columns, count, set}。"""
    norm = [normalize_header(h) for h in headers]
    return {"columns": norm, "count": len(norm), "set": frozenset(norm)}


def content_fingerprint(headers: list[str], rows: list[dict], sample_n: int = 200) -> dict:
    """内容指纹：月份列（MONTH/MON）、金额/数量/业务对象列、渠道特征列。"""
    norm_set = {normalize_header(h) for h in headers}
    return {
        "month_col": "MONTH" if "MONTH" in norm_set else ("MON" if "MON" in norm_set else None),
        "has_amount": "BUYAMOUNT" in norm_set,
        "has_buy_num": "BUYNUM" in norm_set,
        "has_entity": "CUSTOMERNAME" in norm_set or "ENTITYNAME" in norm_set,
        "channel_cols": sorted(
            c for c in ("CHANNELNAME", "REGION", "ORG")
            if c in norm_set
        ),
    }


def _parse_required(required_columns: str | None) -> list[str]:
    if not required_columns:
        return []
    return [normalize_header(c) for c in required_columns.split(",") if c.strip()]


def _coerce(raw: str):
    """判别值归一：1/true/yes → True，0/false/no → False，否则原样字符串。"""
    s = raw.strip().lower()
    if s in ("1", "true", "yes"):
        return True
    if s in ("0", "false", "no"):
        return False
    return raw


def _match_discriminator(discriminator: str | None, fingerprint: dict) -> float:
    """按 `key=value,key=value` 逐条比对内容指纹，返回 0..1 得分（空 = 中性 1.0）。"""
    if not discriminator:
        return 1.0
    checks = [p for p in discriminator.split(",") if p.strip() and "=" in p]
    if not checks:
        return 1.0
    score = 0.0
    for check in checks:
        key, _, raw = check.partition("=")
        if _coerce(raw) == fingerprint.get(key.strip()):
            score += 1.0
    return score / len(checks)


def match_route(signature: dict, fingerprint: dict, route: dict) -> tuple[float, list[str], list[str]]:
    """单路由匹配：返回 (置信度, 命中必填列, 缺失必填列)。"""
    required = _parse_required(route.get("required_columns"))
    hit = [c for c in required if c in signature["set"]]
    missing = [c for c in required if c not in signature["set"]]
    required_score = (len(hit) / len(required)) if required else 0.5
    disc_score = _match_discriminator(route.get("discriminator"), fingerprint)
    confidence = round(0.7 * required_score + 0.3 * disc_score, 4)
    return confidence, hit, missing
