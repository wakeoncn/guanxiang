"""上传类型识别（S3）：文件 → 目标表路由 + 列映射（纯函数，无 IO）。

匹配逻辑：
  ① 结构签名（表头列集合） + ② 内容指纹 → 对每条路由打分，取最高分。
  置信度阈值（写路径从严）：
    ≥ 0.95 自动确定；0.85–0.95 人工确认；< 0.85 拒绝/转人工。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app.upload.signature import (
    build_signature,
    content_fingerprint,
    match_route,
    normalize_header,
)

logger = logging.getLogger(__name__)

CONFIDENCE_AUTO = 0.95
CONFIDENCE_MANUAL = 0.85


@dataclass(frozen=True)
class Identification:
    """识别结果：目标表 + 置信度 + 列映射 + 质量/写入所需的元数据。"""

    route: dict | None
    confidence: float
    target_table: str | None
    hit_columns: tuple[str, ...] = ()
    missing_columns: tuple[str, ...] = ()
    column_mapping: dict[str, str] = field(default_factory=dict)  # 文件表头 → 业务列
    column_types: dict[str, str] = field(default_factory=dict)  # 业务列 → 目标类型
    required_columns: tuple[str, ...] = ()  # 业务必填列
    batch_required: bool = True  # 事实表=1 写 BATCH_ID；维度表=0 走 upsert

    @property
    def needs_confirm(self) -> bool:
        """0.85–0.95：需人工确认目标表。"""
        return self.confidence < CONFIDENCE_AUTO

    @property
    def rejected(self) -> bool:
        """无命中或 < 0.85：拒绝/转人工。"""
        return self.target_table is None or self.confidence < CONFIDENCE_MANUAL


def build_column_mapping(headers: list[str], column_maps: list[dict]) -> tuple[dict[str, str], dict[str, str]]:
    """列映射行 → (文件表头→业务列, 业务列→目标类型)，按规范化列名对齐。"""
    norm_to_orig = {normalize_header(h): h for h in headers}
    mapping: dict[str, str] = {}
    types: dict[str, str] = {}
    for m in column_maps:
        file_col = m.get("file_column")
        db_col = m.get("db_column")
        if not file_col or not db_col:
            continue
        orig = norm_to_orig.get(normalize_header(file_col))
        if orig is not None:
            mapping[orig] = db_col
            if m.get("data_type"):
                types[db_col] = m["data_type"]
    return mapping, types


def _maps_for(column_maps: list[dict], route_code: str | None) -> list[dict]:
    if not route_code:
        return []
    return [m for m in column_maps if m.get("route_code") == route_code]


def _required(route: dict) -> tuple[str, ...]:
    raw = route.get("required_columns") or ""
    return tuple(c.strip() for c in raw.split(",") if c.strip())


def identify(parsed, routes: list[dict], column_maps: list[dict]) -> Identification:
    """文件 → 最佳路由（目标表 + 置信度 + 列映射）。"""
    signature = build_signature(list(parsed.headers))
    fingerprint = content_fingerprint(list(parsed.headers), parsed.rows)

    best: Identification | None = None
    for route in routes:
        if route.get("status", 1) != 1:
            continue
        conf, hit, missing = match_route(signature, fingerprint, route)
        if best is not None and conf <= best.confidence:
            continue
        maps = _maps_for(column_maps, route.get("route_code"))
        mapping, types = build_column_mapping(list(parsed.headers), maps)
        best = Identification(
            route=route,
            confidence=conf,
            target_table=route.get("target_table"),
            hit_columns=tuple(hit),
            missing_columns=tuple(missing),
            column_mapping=mapping,
            column_types=types,
            required_columns=_required(route),
            batch_required=bool(route.get("batch_required", 1)),
        )

    if best is None:
        return Identification(route=None, confidence=0.0, target_table=None)
    return best


def identify_by_llm(parsed, routes: list[dict], column_maps: list[dict], llm) -> Identification | None:
    """用大模型识表（LLM 先选路由 + 产列映射），后端白名单校验后构建 Identification。

    失败（LLM 返回空 / 路由不存在 / 列映射全越界）返回 None，交由调用方降级到规则。
    """
    result = llm.identify_upload(list(parsed.headers), parsed.rows[:10], routes, column_maps)
    if not isinstance(result, dict):
        return None
    route_code = result.get("route_code")
    route = next((r for r in routes if r.get("route_code") == route_code), None)
    if route is None:
        logger.warning("LLM 识表返回未知路由 %s，丢弃", route_code)
        return None

    maps = _maps_for(column_maps, route_code)
    allowed = {m["db_column"] for m in maps if m.get("db_column")}
    type_by_db = {m["db_column"]: m["data_type"] for m in maps if m.get("db_column") and m.get("data_type")}

    raw_mapping = result.get("column_mapping")
    if not isinstance(raw_mapping, dict):
        return None

    norm_to_orig = {normalize_header(h): h for h in parsed.headers}
    mapping: dict[str, str] = {}
    for file_col, db_col in raw_mapping.items():
        if db_col not in allowed:  # 越界列丢弃（不信任 LLM 臆造列）
            continue
        orig = norm_to_orig.get(normalize_header(file_col))
        if orig is None:
            continue
        mapping[orig] = db_col
    if not mapping:
        return None

    types = {db_col: type_by_db[db_col] for db_col in mapping.values() if db_col in type_by_db}
    try:
        confidence = float(result.get("confidence", CONFIDENCE_AUTO))
    except (TypeError, ValueError):
        confidence = CONFIDENCE_AUTO
    confidence = max(0.0, min(1.0, confidence))

    required = _required(route)
    hit = [c for c in required if c in mapping.values()]
    missing = [c for c in required if c not in mapping.values()]
    return Identification(
        route=route,
        confidence=confidence,
        target_table=route.get("target_table"),
        hit_columns=tuple(hit),
        missing_columns=tuple(missing),
        column_mapping=mapping,
        column_types=types,
        required_columns=required,
        batch_required=bool(route.get("batch_required", 1)),
    )


def identify_with_llm(parsed, routes: list[dict], column_maps: list[dict], llm=None) -> Identification:
    """识表入口：LLM 优先（识别更泛化，能认中文/别名表头），失败降级到规则匹配。"""
    if llm is not None:
        try:
            ident = identify_by_llm(parsed, routes, column_maps, llm)
        except Exception:
            logger.exception("LLM 识表失败，降级到规则匹配")
            ident = None
        if ident is not None and not ident.rejected:
            return ident
    return identify(parsed, routes, column_maps)
