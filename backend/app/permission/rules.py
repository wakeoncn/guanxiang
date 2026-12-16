"""通用维度值权限规则引擎（G1）。

设计目标（约束 4）：权限模型**完全数据驱动**——语义层登记的任何维度都可以
注册为权限维度（sys_perm_dimension）并给用户配值规则（sys_perm_rule）；
引擎里没有「角色 → 列」的映射表，因此不存在业务角色硬编码。

语义：
  - 不同维度之间 AND；同一维度多值 OR（IN）；
  - 域专属规则（domain_id=N）与全域规则（domain_id IS NULL）**并集**；
  - rule_values 含 "*" → 该维度全量（不产生过滤）；
  - governed=1 的维度，用户无任何规则 → 该用户在此域**默认拒绝**（1=0）；
  - governed=0 的维度，用户无规则 → 不收紧（新注册维度默认不收紧，
    管理员补齐规则后再开启强管控，避免误锁全量数据）。

解析方式（resolve_kind）：
  - direct：查询的事实表本身含该维度列 → 直接 `列 IN (值...)`；
  - mapped：事实表不含该列，但解析表可按维度值映射到成员行
    （解析表约定为「成员 × 年月」切片表：resolve_column 为成员键，
     另有 year / month 期间列）→ 权限子查询 JOIN。

本模块只做「模型 + 取数 + 出计划」，不碰 SQL AST；SQL 组装见
app.query.guard.enforce_dimension_rules（复用已验证的注入框架）。
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass

logger = logging.getLogger(__name__)

RESOLVE_DIRECT = "direct"
RESOLVE_MAPPED = "mapped"

# rule_values 中的「全量」通配值
ALL_VALUES = "*"

# 单维度可见值上限（防御性：异常大的规则集会生成超长 IN 列表）
MAX_RULE_VALUES = 2000


@dataclass(frozen=True)
class PermDimension:
    """一个已注册的权限维度。"""

    dimension_key: str
    dimension_name: str
    domain_id: int | None
    source_table: str
    source_column: str
    resolve_kind: str
    resolve_table: str | None
    resolve_column: str | None
    governed: bool
    expand_descendants: bool = False

    @property
    def is_mapped(self) -> bool:
        return self.resolve_kind == RESOLVE_MAPPED

    def applies_to(self, domain_id: int | None) -> bool:
        """维度是否作用于该数据域：域专属维度只在自身域生效，跨域维度处处生效。"""
        return self.domain_id is None or self.domain_id == domain_id


@dataclass(frozen=True)
class EffectiveRule:
    """合并后的有效规则（域专属 ∪ 全域；同维度多值并集）。"""

    dimension_key: str
    values: tuple[str, ...]
    allow_all: bool
    sources: tuple[str, ...]

    def is_empty(self) -> bool:
        return not self.allow_all and not self.values


@dataclass(frozen=True)
class DimensionFilter:
    """一个待注入的维度约束。"""

    dimension_key: str
    dimension_name: str
    kind: str  # direct | mapped
    # direct：事实表上的列名；mapped：解析表上承载维度值的列（source_column）
    column: str
    values: tuple[str, ...]
    resolve_table: str | None = None
    resolve_column: str | None = None

    @property
    def is_mapped(self) -> bool:
        return self.kind == RESOLVE_MAPPED


@dataclass(frozen=True)
class RulePlan:
    """权限注入计划：要么拒绝，要么给出必须全部满足的维度约束。"""

    filters: tuple[DimensionFilter, ...]
    # governed 且无规则 → 默认拒绝（任一命中即整体 1=0）
    denied_dimensions: tuple[str, ...]
    # 显式全量（["*"]）或 governed=0 且无规则 → 该维度不产生约束
    unrestricted_dimensions: tuple[str, ...]

    @property
    def denies_all(self) -> bool:
        return bool(self.denied_dimensions)

    def filter_for(self, dimension_key: str) -> DimensionFilter | None:
        for f in self.filters:
            if f.dimension_key == dimension_key:
                return f
        return None


# --------------------------------------------------------------------------- #
# 规则值解析
# --------------------------------------------------------------------------- #

def parse_rule_values(raw) -> tuple[tuple[str, ...], bool]:
    """解析 rule_values 列 → (值元组, 是否全量)。

    容忍三种输入：JSON 字符串（pymysql 默认返回）、已解析的 list、None。
    非字符串项（数字/布尔）转成字符串（年份类维度常见）；空串与 None 丢弃；
    结构不合法（非数组）→ 视为空规则（fail-safe：不放大权限）。
    """
    if raw is None:
        return (), False
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", errors="replace")
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return (), False
        try:
            parsed = json.loads(text)
        except (ValueError, TypeError):
            logger.warning("权限规则值不是合法 JSON，按空规则处理")
            return (), False
    else:
        parsed = raw
    if not isinstance(parsed, (list, tuple)):
        logger.warning("权限规则值不是数组，按空规则处理")
        return (), False

    allow_all = False
    values: list[str] = []
    for item in parsed:
        if item is None:
            continue
        text = item if isinstance(item, str) else str(item)
        text = text.strip()
        if not text:
            continue
        if text == ALL_VALUES:
            allow_all = True
            continue
        values.append(text)

    deduped = tuple(sorted(set(values))[:MAX_RULE_VALUES])
    return deduped, allow_all


def merge_rules(rows) -> dict[str, EffectiveRule]:
    """把 sys_perm_rule 行按 dimension_key 合并（多值并集；任一 "*" 即全量）。"""
    merged: dict[str, dict] = {}
    for row in rows:
        key = row.get("dimension_key")
        if not key:
            continue
        values, allow_all = parse_rule_values(row.get("rule_values"))
        bucket = merged.setdefault(
            key, {"values": set(), "allow_all": False, "sources": set()}
        )
        bucket["values"].update(values)
        bucket["allow_all"] = bucket["allow_all"] or allow_all
        source = row.get("source")
        if source:
            bucket["sources"].add(str(source))

    return {
        key: EffectiveRule(
            dimension_key=key,
            values=tuple(sorted(bucket["values"])),
            allow_all=bool(bucket["allow_all"]),
            sources=tuple(sorted(bucket["sources"])),
        )
        for key, bucket in merged.items()
    }


# --------------------------------------------------------------------------- #
# 取数（IO）
# --------------------------------------------------------------------------- #

def load_dimensions(conn, domain_id: int | None = None) -> dict[str, PermDimension]:
    """已启用的权限维度注册表。

    不按 domain_id 过滤取数（跨域维度 domain_id IS NULL 必须一并载入），
    是否作用于某域由 PermDimension.applies_to 判定。
    """
    sql = (
        "SELECT dimension_key, dimension_name, domain_id, source_table, source_column,"
        " resolve_kind, resolve_table, resolve_column, governed, expand_descendants"
        " FROM sys_perm_dimension WHERE status = 1"
    )
    with conn.cursor() as cur:
        cur.execute(sql)
        rows = cur.fetchall()
    dimensions: dict[str, PermDimension] = {}
    for row in rows:
        key = row.get("dimension_key")
        if not key:
            continue
        kind = (row.get("resolve_kind") or RESOLVE_DIRECT).strip().lower()
        if kind not in (RESOLVE_DIRECT, RESOLVE_MAPPED):
            logger.warning("未知解析方式，按 direct 处理：%s", kind)
            kind = RESOLVE_DIRECT
        dimensions[key] = PermDimension(
            dimension_key=key,
            dimension_name=row.get("dimension_name") or key,
            domain_id=row.get("domain_id"),
            source_table=row.get("source_table") or "",
            source_column=row.get("source_column") or "",
            resolve_kind=kind,
            resolve_table=row.get("resolve_table"),
            resolve_column=row.get("resolve_column"),
            governed=bool(row.get("governed")),
            expand_descendants=bool(row.get("expand_descendants")),
        )
    return dimensions


def resolve_rules(
    conn,
    user_id: int,
    domain_id: int | None,
    dimensions: dict[str, PermDimension] | None = None,
) -> dict[str, EffectiveRule]:
    """用户在该域的有效规则：域专属 ∪ 全域，按维度合并。

    对 ``expand_descendants=1`` 的维度（如组织节点），把规则值展开为
    “该节点 + 全部下级”。展开失败/过大时保留原值（更窄，不会放大权限）。
    """
    sql = (
        "SELECT dimension_key, rule_values, source FROM sys_perm_rule"
        " WHERE user_id = %s AND status = 1 AND (domain_id = %s OR domain_id IS NULL)"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (user_id, domain_id))
        rows = cur.fetchall()
    merged = merge_rules(rows)
    return expand_tree_rules(conn, merged, dimensions)


def expand_tree_rules(
    conn,
    rules: dict[str, EffectiveRule],
    dimensions: dict[str, PermDimension] | None = None,
) -> dict[str, EffectiveRule]:
    """展开带 expand_descendants 的维度值；其他规则原样返回。"""
    if not rules:
        return rules
    dims = dimensions if dimensions is not None else load_dimensions(conn)
    from app.permission import tree

    expanded_rules: dict[str, EffectiveRule] = {}
    for key, rule in rules.items():
        dim = dims.get(key)
        if dim is None or not dim.expand_descendants or rule.allow_all or not rule.values:
            expanded_rules[key] = rule
            continue
        try:
            values = tree.descendant_ids(conn, rule.values)
        except tree.TreeExpansionTooLarge:
            # 保留原值：范围更窄，不会把用户放到更大范围。
            logger.warning("组织树展开过大，保留原始节点值：%s", key)
            expanded_rules[key] = rule
            continue
        expanded_rules[key] = EffectiveRule(
            dimension_key=key,
            values=tuple(values),
            allow_all=False,
            sources=rule.sources,
        )
    return expanded_rules


# --------------------------------------------------------------------------- #
# 计划
# --------------------------------------------------------------------------- #

def build_rule_plan(
    dimensions: dict[str, PermDimension],
    rules: dict[str, EffectiveRule],
    *,
    domain_id: int | None = None,
) -> RulePlan:
    """把「已注册维度 × 用户规则」编译成注入计划。

    - 未注册维度上的规则被忽略（只认注册表，避免脏数据造成意外收紧）；
    - governed=1 且无有效规则 → 记入 denied_dimensions（调用方必须 1=0）；
    - mapped 维度缺少 resolve_table/resolve_column → 无法解析，按 governed 处理：
      强管控则拒绝，非强管控则跳过（不产生约束）。
    """
    filters: list[DimensionFilter] = []
    denied: list[str] = []
    unrestricted: list[str] = []

    for key, dim in sorted(dimensions.items()):
        if not dim.applies_to(domain_id):
            continue
        rule = rules.get(key)

        if rule is None or rule.is_empty():
            if dim.governed:
                denied.append(key)
            else:
                unrestricted.append(key)
            continue

        if rule.allow_all:
            unrestricted.append(key)
            continue

        if dim.is_mapped:
            if not dim.resolve_table or not dim.resolve_column:
                logger.warning("mapped 维度缺少解析表/成员列：%s", key)
                if dim.governed:
                    denied.append(key)
                else:
                    unrestricted.append(key)
                continue
            filters.append(
                DimensionFilter(
                    dimension_key=key,
                    dimension_name=dim.dimension_name,
                    kind=RESOLVE_MAPPED,
                    column=dim.source_column,
                    values=rule.values,
                    resolve_table=dim.resolve_table,
                    resolve_column=dim.resolve_column,
                )
            )
            continue

        if not dim.source_column:
            logger.warning("direct 维度缺少来源列：%s", key)
            if dim.governed:
                denied.append(key)
            else:
                unrestricted.append(key)
            continue

        filters.append(
            DimensionFilter(
                dimension_key=key,
                dimension_name=dim.dimension_name,
                kind=RESOLVE_DIRECT,
                column=dim.source_column,
                values=rule.values,
            )
        )

    return RulePlan(
        filters=tuple(filters),
        denied_dimensions=tuple(denied),
        unrestricted_dimensions=tuple(unrestricted),
    )
