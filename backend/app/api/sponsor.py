"""开源版商业信息：广告与版权（公开接口）。

从 wakeon.cn 的静态 `ads.json` 拉取一条/多条广告，服务端做超时、大小、
字段与 URL scheme 校验，并缓存结果。远端不可用时回退到内置广告，
保证页脚不会空白。**不发送任何用户数据。**
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime

from fastapi import APIRouter
from fastapi.responses import JSONResponse

import config

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/public", tags=["public"])

MAX_ADS = 3
MAX_BYTES = 64 * 1024
MAX_TEXT = {"eyebrow": 40, "title": 160, "body": 500, "cta": 60}

_FALLBACK_AD = {
    "id": "guanxiang-commercial",
    "eyebrow": "商业版",
    "title": "需要开箱即用的 8 大经营数据域？",
    "body": "私有化部署、数据接入、语义建模、权限配置与持续支持，按需交付。",
    "cta": "访问 wakeon.cn",
    "url": config.COMMERCIAL_URL,
}

_lock = threading.Lock()
_cache: dict | None = None
_cache_at = 0.0


def _clean(value, *, limit: int) -> str:
    text = str(value or "")
    text = re.sub(r"<[^>]*>", "", text)
    text = re.sub(r"[\x00-\x1f\x7f]", "", text).strip()
    return text[:limit]


def _safe_url(value) -> str | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return text


def validate_ads(payload: dict) -> list[dict]:
    """远端 JSON → 白名单广告列表；非法项直接丢弃。"""
    ads = payload.get("ads")
    if not isinstance(ads, list):
        return []
    result: list[dict] = []
    for item in ads[:MAX_ADS]:
        if not isinstance(item, dict):
            continue
        url = _safe_url(item.get("url"))
        if not url:
            continue
        ad = {
            "id": _clean(item.get("id") or f"ad-{len(result) + 1}", limit=64),
            "eyebrow": _clean(item.get("eyebrow"), limit=MAX_TEXT["eyebrow"]),
            "title": _clean(item.get("title"), limit=MAX_TEXT["title"]),
            "body": _clean(item.get("body"), limit=MAX_TEXT["body"]),
            "cta": _clean(item.get("cta"), limit=MAX_TEXT["cta"]),
            "url": url,
        }
        if ad["title"]:
            result.append(ad)
    return result


def _load_remote() -> list[dict]:
    url = config.SPONSOR_ADS_URL
    if not _safe_url(url):
        raise ValueError("SPONSOR_ADS_URL 不是合法的 http/https 地址")
    request = urllib.request.Request(
        url, headers={"User-Agent": "guanxiang-open/1.0"}
    )
    with urllib.request.urlopen(
        request, timeout=config.SPONSOR_TIMEOUT_SECONDS
    ) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("ads.json 超过大小上限")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("ads.json 顶层不是对象")
    return validate_ads(payload)


def _payload(source: str, ads: list[dict]) -> dict:
    return {
        "enabled": True,
        "source": source,
        "ads": ads,
        "commercial_url": config.COMMERCIAL_URL,
        "copyright": {
            "holder": config.COPYRIGHT_HOLDER,
            "year": datetime.now().year,
            "license": "AGPL-3.0",
            "repo": config.REPO_URL,
        },
    }


def get_sponsor_payload() -> dict:
    global _cache, _cache_at
    if not config.SPONSOR_ENABLED:
        return {
            "enabled": False,
            "source": "disabled",
            "ads": [],
            "commercial_url": config.COMMERCIAL_URL,
            "copyright": {
                "holder": config.COPYRIGHT_HOLDER,
                "year": datetime.now().year,
                "license": "AGPL-3.0",
                "repo": config.REPO_URL,
            },
        }

    now = time.time()
    with _lock:
        if _cache is not None and now - _cache_at < config.SPONSOR_CACHE_SECONDS:
            return _cache

    try:
        ads = _load_remote()
        payload = _payload("remote", ads) if ads else _payload("fallback", [_FALLBACK_AD])
    except Exception as exc:  # noqa: BLE001 —— 广告失败不能影响页面
        logger.info("广告拉取失败，使用兜底：%s", type(exc).__name__)
        payload = _payload("fallback", [_FALLBACK_AD])

    with _lock:
        _cache = payload
        _cache_at = now
    return payload


@router.get("/sponsor")
def sponsor():
    return JSONResponse(
        get_sponsor_payload(),
        headers={"Cache-Control": "public, max-age=300"},
    )
