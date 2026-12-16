"""身份 → 维度值规则的唯一映射（审批与迁移共用）。

身份模型（任意深度组织树）：
  - ``scope_type=all``  → 全部身份维度 ["*"]
  - ``scope_type=node`` → org_node 写节点 id，其余身份维度 ["*"]
  - ``scope_type=self`` → owner_name / owner_phone 写本人姓名/手机号，
                          org_node ["*"]
  - 无任何有效身份       → 不写规则（governed 维度默认拒绝）

``node_id`` 以 ``exact:`` 前缀表示“仅本节点，不含下级”；无前缀时由
``app.permission.tree`` 按闭包展开为“节点 + 全部下级”。
"""

from __future__ import annotations

from typing import NamedTuple

import config
from app.permission.rules import ALL_VALUES, RESOLVE_DIRECT, RESOLVE_MAPPED

SCOPE_ALL = "all"
SCOPE_NODE = "node"
SCOPE_SELF = "self"
SCOPE_LABELS = {SCOPE_ALL: "全量", SCOPE_NODE: "组织节点", SCOPE_SELF: "本人"}

EXACT_PREFIX = "exact:"

# 解析表（成员 × 年月 切片表）：维度值 → 可见成员行
RESOLVE_TABLE = config.PERMISSION_SCOPE_TABLE
RESOLVE_COLUMN = config.PERMISSION_SCOPE_RESOLVE_COLUMN

# 身份维度 → 解析表上的取值列
IDENTITY_DIMENSIONS = (
    ("org_node", "组织节点"),
    ("owner_name", "负责人姓名"),
    ("owner_phone", "负责人手机号"),
)

IDENTITY_DIMENSION_KEYS = tuple(key for key, _ in IDENTITY_DIMENSIONS)

# 分类维度（mapped：经解析表映射到成员行）
CATEGORY_DIMENSION_KEY = "category"
CATEGORY_SOURCE_TABLE = RESOLVE_TABLE
CATEGORY_SOURCE_COLUMN = config.PERMISSION_CATEGORY_COLUMN

# 值字典同步上限（与建表迁移注释一致）
MAX_DIM_VALUES = 5000


class DimensionSpec(NamedTuple):
    """一条待注册的权限维度。"""

    dimension_key: str
    dimension_name: str
    source_table: str
    source_column: str
    resolve_kind: str
    resolve_table: str | None
    resolve_column: str | None
    governed: int
    expand_descendants: int = 0


def dimension_specs(include_category: bool = False) -> list[DimensionSpec]:
    """待注册维度清单（身份维度 + 分类维度）。

    分类维度**一律注册**（governed=0 不收紧）；``include_category`` 控制的是
    「要不要把 sys_user_category_perm 回填成规则」，由迁移脚本决定。
    """
    specs = [
        DimensionSpec(
            dimension_key="org_node",
            dimension_name="组织节点",
            source_table=RESOLVE_TABLE,
            source_column=config.PERMISSION_ORG_NODE_COLUMN,
            resolve_kind=RESOLVE_MAPPED,
            resolve_table=RESOLVE_TABLE,
            resolve_column=RESOLVE_COLUMN,
            governed=1,
            expand_descendants=1,
        ),
        DimensionSpec(
            dimension_key="owner_name",
            dimension_name="负责人姓名",
            source_table=RESOLVE_TABLE,
            source_column=config.PERMISSION_OWNER_NAME_COLUMN,
            resolve_kind=RESOLVE_MAPPED,
            resolve_table=RESOLVE_TABLE,
            resolve_column=RESOLVE_COLUMN,
            governed=1,
        ),
        DimensionSpec(
            dimension_key="owner_phone",
            dimension_name="负责人手机号",
            source_table=RESOLVE_TABLE,
            source_column=config.PERMISSION_OWNER_PHONE_COLUMN,
            resolve_kind=RESOLVE_MAPPED,
            resolve_table=RESOLVE_TABLE,
            resolve_column=RESOLVE_COLUMN,
            governed=1,
        ),
    ]
    specs.append(
        DimensionSpec(
            dimension_key=CATEGORY_DIMENSION_KEY,
            dimension_name="分类",
            source_table=CATEGORY_SOURCE_TABLE,
            source_column=CATEGORY_SOURCE_COLUMN,
            resolve_kind=RESOLVE_MAPPED,
            resolve_table=RESOLVE_TABLE,
            resolve_column=RESOLVE_COLUMN,
            governed=0,
        )
    )
    return specs


def _scope_of(row: dict) -> tuple[str, str, int]:
    """身份行 → (scope_type, node_id, include_descendants)。"""
    scope = str(row.get("scope_type") or "").strip().lower()
    node_id = str(row.get("node_id") or "").strip()
    include = int(row.get("include_descendants") if row.get("include_descendants") is not None else 1)
    return scope, node_id, include


def plan_user_rules(
    identity_rows: list[dict], user_row: dict | None
) -> tuple[dict[str, list[str]] | None, list[str]]:
    """一条用户的身份行 → 维度值规则计划。

    返回 (rules, warnings)；None 表示该用户无任何**有效**身份。
    """
    warnings: list[str] = []
    user_id = (user_row or {}).get("id")
    if not identity_rows:
        return None, warnings

    scopes: list[tuple[str, str, int]] = []
    for row in identity_rows:
        scope, node_id, include = _scope_of(row)
        if scope not in (SCOPE_ALL, SCOPE_NODE, SCOPE_SELF):
            warnings.append(
                f"未知身份类型，已忽略：user_id={user_id} scope_type={scope!r}"
            )
            continue
        if scope == SCOPE_NODE and not node_id:
            warnings.append(f"组织节点身份缺少 node_id，已忽略：user_id={user_id}")
            continue
        scopes.append((scope, node_id, include))

    if not scopes:
        warnings.append(f"无有效身份，按默认拒绝处理（不写规则）：user_id={user_id}")
        return None, warnings

    if any(scope == SCOPE_ALL for scope, _node, _inc in scopes):
        return {key: [ALL_VALUES] for key in IDENTITY_DIMENSION_KEYS}, warnings

    values: dict[str, list[str]] = {key: [] for key in IDENTITY_DIMENSION_KEYS}
    has_node = False
    has_self = False
    for scope, node_id, include in scopes:
        if scope == SCOPE_NODE:
            has_node = True
            values["org_node"].append(node_id if include else f"{EXACT_PREFIX}{node_id}")
        elif scope == SCOPE_SELF:
            has_self = True

    if has_self:
        name = ((user_row or {}).get("name") or "").strip()
        phone = ((user_row or {}).get("phone") or "").strip()
        if name and phone:
            values["owner_name"].append(name)
            values["owner_phone"].append(phone)
        else:
            warnings.append(f"本人身份缺少姓名或手机号，已忽略：user_id={user_id}")

    if not any(values.values()):
        warnings.append(f"无有效身份，按默认拒绝处理（不写规则）：user_id={user_id}")
        return None, warnings

    # 没有某类身份时，该维度不收紧（["*"]），避免 AND 维度把用户卡死。
    return (
        {
            key: (sorted(set(vals)) if vals else [ALL_VALUES])
            for key, vals in values.items()
        },
        warnings,
    )


def plan_all_rules(
    identity_rows: list[dict], users: dict[int, dict]
) -> tuple[dict[int, dict[str, list[str]]], list[str]]:
    """全部身份行 → {user_id: 规则计划}（无有效身份的用户不在结果中）。"""
    grouped: dict[int, list[dict]] = {}
    for row in identity_rows:
        grouped.setdefault(int(row["user_id"]), []).append(row)

    plan: dict[int, dict[str, list[str]]] = {}
    warnings: list[str] = []
    for user_id, rows in grouped.items():
        rules, user_warnings = plan_user_rules(rows, users.get(user_id))
        warnings.extend(user_warnings)
        if rules is not None:
            plan[user_id] = rules
    return plan, warnings


def merge_identity_rules(
    existing: dict[str, list[str]], plan: dict[str, list[str]]
) -> dict[str, list[str]]:
    """已有规则值 ∪ 派生计划值（**只放宽**）。

    审批通过是一条「增量授权」：它没有资格撤销管理员手工配的值，也不该
    因为重算把别人配的维度抹掉。因此这里取并集，且 ["*"] 吸收一切。
    """
    keys = set(existing) | set(plan)
    merged: dict[str, list[str]] = {}
    for key in sorted(keys):
        left = list(existing.get(key) or [])
        right = list(plan.get(key) or [])
        if ALL_VALUES in left or ALL_VALUES in right:
            merged[key] = [ALL_VALUES]
            continue
        merged[key] = sorted(set(left) | set(right))
    return merged
