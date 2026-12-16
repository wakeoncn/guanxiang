"""Request language and user-facing message translation.

The UI sends ``X-Language`` / ``Accept-Language``. Only user-facing messages are
translated; business data (names, table names, domain names) is never touched.
"""

from __future__ import annotations

import json
import logging
import re
from contextvars import ContextVar
from pathlib import Path
from typing import Mapping

logger = logging.getLogger(__name__)

LANGUAGES = ("zh", "en", "ja", "es", "fr", "de")
DEFAULT_LANGUAGE = "zh"

_LANG_HEADER = "x-language"
_current: ContextVar[str] = ContextVar("gx_lang", default=DEFAULT_LANGUAGE)

_DICT_DIR = Path(__file__).resolve().parent / "i18n"
_cache: dict[str, dict[str, str]] = {}


def normalize_language(value: str | None) -> str | None:
    code = str(value or "").strip().lower().split("-")[0].split(",")[0]
    return code if code in LANGUAGES else None


def resolve_language(*, x_language: str | None, accept_language: str | None) -> str:
    for candidate in (x_language, accept_language):
        if not candidate:
            continue
        for item in str(candidate).split(","):
            code = normalize_language(item.split(";")[0])
            if code:
                return code
    return DEFAULT_LANGUAGE


def set_language(lang: str) -> str:
    normalized = normalize_language(lang) or DEFAULT_LANGUAGE
    _current.set(normalized)
    return normalized


def get_language() -> str:
    return _current.get()


def _load(lang: str) -> dict[str, str]:
    if lang in _cache:
        return _cache[lang]
    if lang == DEFAULT_LANGUAGE:
        _cache[lang] = {}
        return _cache[lang]
    path = _DICT_DIR / f"messages.{lang}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.info("翻译词典不可用：%s", path.name)
        data = {}
    if not isinstance(data, dict):
        data = {}
    _cache[lang] = {str(k): str(v) for k, v in data.items()}
    return _cache[lang]


def translate(text, lang: str | None = None) -> str:
    """Translate an exact source message; unknown messages fall back to Chinese."""
    source = str(text or "")
    target = normalize_language(lang) or get_language()
    if target == DEFAULT_LANGUAGE or not source:
        return source
    dictionary = _load(target)
    if source in dictionary:
        return dictionary[source]
    # A few messages embed a field/code; translate the stable prefix when known.
    for key, value in dictionary.items():
        if key.endswith("*") and source.startswith(key[:-1]):
            return value + source[len(key) - 1:]
    return source


class LanguageMiddleware:
    """Read the language header once and expose it via a contextvar."""

    def __init__(self, app):  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send):  # noqa: ANN001
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope.get("headers", [])}
        lang = resolve_language(
            x_language=headers.get(_LANG_HEADER),
            accept_language=headers.get("accept-language"),
        )
        token = _current.set(lang)
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(token)
