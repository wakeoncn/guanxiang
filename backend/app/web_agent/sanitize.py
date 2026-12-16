"""HTML 片段清洗（允许清单重建）。

LLM 写的版式片段一律视为不可信内容：
  - **重建**而不是过滤：只输出白名单标签/属性，未知标签整棵丢弃；
  - 危险标签（script/style/iframe/…）整棵丢弃，避免「剥掉标签留下内容」；
  - class 按词表过滤，`data-chart` 只认真实存在的 `ch1..ch3` 且只用一次；
  - 任何 URL 都不允许出现在输出里；
  - 超长 / 过深 / 解析异常 → 抛 `SanitizeError`，由调用方回落到简化版式。

标准库实现，不引入第三方依赖。
"""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser

MAX_INPUT_CHARS = 200_000
MAX_OUTPUT_CHARS = 200_000
MAX_TAGS = 5_000
MAX_DEPTH = 20

ALLOWED_TAGS = {
    "section", "div", "h1", "h2", "h3", "h4", "p", "b", "strong", "em", "span",
    "small", "ul", "ol", "li", "table", "thead", "tbody", "tfoot", "tr", "th",
    "td", "blockquote", "br", "hr", "code", "pre",
}
DROP_TAGS = {
    "script", "style", "iframe", "object", "embed", "link", "meta", "base",
    "form", "input", "button", "textarea", "select", "option", "svg", "math",
    "template", "noscript", "frame", "frameset", "applet",
}
VOID_TAGS = {
    "br", "hr", "img", "input", "meta", "link", "base", "source", "track",
    "wbr", "area", "col", "embed", "param",
}
ALLOWED_CLASSES = {
    "wrap", "alert", "cards", "card", "lab", "val", "note", "up", "down",
    "flat", "panel", "cap", "legend", "swatch", "dot", "chartbox", "tag",
    "foot", "warnbox",
}
ALLOWED_CLASSES |= {f"swatch-{index}" for index in range(1, 9)}
ALLOWED_ATTRS = {"class", "data-chart", "colspan", "rowspan", "scope", "role", "aria-label"}
ALLOWED_ROLES = {"img", "table", "note", "presentation", "region"}
ALLOWED_SCOPES = {"row", "col", "rowgroup", "colgroup"}
URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]*>")


class SanitizeError(Exception):
    """片段不可安全使用（超限或结构异常）。"""


def _strip_shell(raw: str) -> str:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:html)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    text = re.sub(r"<!DOCTYPE[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<head\b[^>]*>.*?</head>", "", text, flags=re.S | re.IGNORECASE)
    match = re.search(r"<body\b[^>]*>(.*?)</body>", text, re.S | re.IGNORECASE)
    if match:
        text = match.group(1)
    text = re.sub(r"</?html\b[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"</?body\b[^>]*>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<style\b[^>]*>.*?</style>", "", text, flags=re.S | re.IGNORECASE)
    text = re.sub(r"<script\b[^>]*>.*?</script>", "", text, flags=re.S | re.IGNORECASE)
    # LLM 常自己再包一层 .wrap；报告壳已有，剥掉避免双层
    wrap_pattern = re.compile(r"^\s*<div\b[^>]*class=[\"']wrap[\"'][^>]*>", re.IGNORECASE)
    if wrap_pattern.search(text):
        text = wrap_pattern.sub("", text, count=1)
        text = re.sub(r"</div>\s*$", "", text, count=1)
    return text.strip()


def _clean_classes(value: str) -> str:
    kept = []
    for token in str(value or "").split():
        if token in ALLOWED_CLASSES and token not in kept:
            kept.append(token)
    return " ".join(kept)


def _clean_attrs(attrs, chart_ids: set[str], seen_charts: set[str]) -> str:
    rendered: list[str] = []
    for name, value in attrs:
        name = (name or "").lower()
        if name not in ALLOWED_ATTRS:
            continue
        value = "" if value is None else str(value)
        if name == "class":
            value = _clean_classes(value)
            if not value:
                continue
        elif name == "data-chart":
            value = value.strip()
            if value not in chart_ids or value in seen_charts:
                continue
            seen_charts.add(value)
        elif name in {"colspan", "rowspan"}:
            if not value.isdigit() or not 1 <= int(value) <= 20:
                continue
        elif name == "scope":
            if value.lower() not in ALLOWED_SCOPES:
                continue
            value = value.lower()
        elif name == "role":
            if value.lower() not in ALLOWED_ROLES:
                continue
            value = value.lower()
        elif name == "aria-label":
            value = value[:200]
        rendered.append(f'{name}="{html.escape(value, quote=True)}"')
    return (" " + " ".join(rendered)) if rendered else ""


class _Parser(HTMLParser):
    def __init__(self, chart_ids: set[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.chart_ids = chart_ids
        self.seen_charts: set[str] = set()
        self.parts: list[str] = []
        self.length = 0
        self.stack: list[str] = []
        self.tag_count = 0
        self.skip_tag: str | None = None
        self.skip_depth = 0

    # —— 丢弃子树 ——
    def _enter_skip(self, tag: str) -> None:
        self.skip_tag = tag
        self.skip_depth = 1

    def handle_starttag(self, tag, attrs):
        tag = (tag or "").lower()
        self.tag_count += 1
        if self.tag_count > MAX_TAGS:
            raise SanitizeError("片段标签数量超过上限")
        if self.skip_tag:
            if tag == self.skip_tag and tag not in VOID_TAGS:
                self.skip_depth += 1
            return
        if tag in DROP_TAGS or tag not in ALLOWED_TAGS:
            if tag not in VOID_TAGS:
                self._enter_skip(tag)
            return
        if len(self.stack) >= MAX_DEPTH:
            raise SanitizeError("片段嵌套过深")
        self._emit(f"<{tag}{_clean_attrs(attrs, self.chart_ids, self.seen_charts)}>")
        if tag not in VOID_TAGS:
            self.stack.append(tag)
        self._check_size()

    def handle_startendtag(self, tag, attrs):
        tag = (tag or "").lower()
        if self.skip_tag:
            return
        if tag in DROP_TAGS or tag not in ALLOWED_TAGS:
            return
        self.tag_count += 1
        if self.tag_count > MAX_TAGS:
            raise SanitizeError("片段标签数量超过上限")
        if len(self.stack) >= MAX_DEPTH:
            raise SanitizeError("片段嵌套过深")
        self._emit(f"<{tag}{_clean_attrs(attrs, self.chart_ids, self.seen_charts)}>")
        if tag not in VOID_TAGS:
            self._emit(f"</{tag}>")
        self._check_size()

    def handle_endtag(self, tag):
        tag = (tag or "").lower()
        if self.skip_tag:
            if tag == self.skip_tag:
                self.skip_depth -= 1
                if self.skip_depth <= 0:
                    self.skip_tag = None
                    self.skip_depth = 0
            return
        if tag not in ALLOWED_TAGS or tag not in self.stack:
            return
        while self.stack:
            current = self.stack.pop()
            self._emit(f"</{current}>")
            if current == tag:
                break
        self._check_size()

    def handle_data(self, data):
        if self.skip_tag or not data:
            return
        cleaned = URL_RE.sub("", data)
        if not cleaned:
            return
        self._emit(html.escape(cleaned, quote=False))
        self._check_size()

    def handle_comment(self, data):
        return

    def handle_decl(self, decl):
        return

    def handle_pi(self, data):
        return

    def handle_entityref(self, name):
        if not self.skip_tag:
            self._emit(f"&{name};")

    def handle_charref(self, name):
        if not self.skip_tag:
            self._emit(f"&#{name};")

    def _emit(self, text: str) -> None:
        self.parts.append(text)
        self.length += len(text)
        if self.length > MAX_OUTPUT_CHARS:
            raise SanitizeError("片段输出超过上限")

    def _check_size(self) -> None:
        if self.length > MAX_OUTPUT_CHARS:
            raise SanitizeError("片段输出超过上限")

    def finish(self) -> str:
        while self.stack:
            self._emit(f"</{self.stack.pop()}>")
        result = "".join(self.parts).strip()
        if len(result) > MAX_OUTPUT_CHARS:
            raise SanitizeError("片段输出超过上限")
        if URL_RE.search(result):
            raise SanitizeError("片段仍包含外部链接")
        return result


def sanitize_fragment(raw: str, *, chart_ids: set[str] | None = None) -> str:
    """清洗 LLM 产出的 HTML 片段；不可用时抛 `SanitizeError`。"""
    if raw is None:
        raise SanitizeError("片段为空")
    if len(raw) > MAX_INPUT_CHARS:
        raise SanitizeError("片段输入超过上限")
    cleaned = _strip_shell(raw)
    if not cleaned:
        raise SanitizeError("片段为空")
    parser = _Parser(set(chart_ids or {"ch1", "ch2", "ch3"}))
    try:
        parser.feed(cleaned)
        parser.close()
    except SanitizeError:
        raise
    except Exception as exc:  # HTMLParser 的异常也按不可用处理
        raise SanitizeError("片段解析失败") from exc
    return parser.finish()


def referenced_chart_ids(fragment: str) -> set[str]:
    """片段里实际出现的 data-chart id（用于「图未展示」告警）。"""
    return {
        value
        for value in re.findall(r'data-chart=["\'](ch\d+)["\']', fragment or "")
        if value
    }
