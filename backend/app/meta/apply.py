"""提案生效（G3-2b）：**唯一**会把 AI 结果写进语义层的入口。

这一层承担约束 5 的全部重量，所以它的规矩比别处多：

1. **只认 pending**：已采纳/已驳回的提案再走一次会被拒——重复生效意味着
   同一批元数据被写两遍，而第二遍没人看过。

2. **列名必须与库里真实存在的列取交集**：生效前重新内省一次数据源。
   提案是几小时前生成的，表结构可能已经变了；更重要的是，LLM 会臆造列名。
   「AI 说的 ∩ 库里有的」才是可以写进语义层的东西，差集全部丢掉并**报出来**。

3. **一次事务**：所有语义层写入与提案置为 approved 在同一个事务里提交。
   中途失败就整体回滚，提案仍是 pending——绝不会出现「语义层改了但提案
   还挂着待审批」这种两边对不上的状态。

4. **空值不覆盖既有非空值**（`COALESCE(VALUES(x), x)`）：AI 没认出来的渠道
   不该把人工填好的渠道抹掉。审批人点的是「采纳这条提案」，不是「清空这张表
   已有的元数据」。

5. **绝不改 `governed`**：维度候选以 `governed=0` 登记，已存在的注册行一律
   原样不动。开启强管控会让没配规则的人看不到数据，那必须是管理员在权限页
   的显式动作，不能由一次元数据审批顺带完成。
"""

from __future__ import annotations

import json
import logging
import re

from app.datasource.drivers.base import quote_identifier
from app.meta import (
    KIND_TABLE_DESIGN,
    KIND_TABLE_SEMANTICS,
    STATUS_PENDING,
    MetaApplyError,
    MetaConflictError,
    status_name,
)
from app.meta import proposals

logger = logging.getLogger(__name__)

MAX_SAMPLE_VALUES = 500
MAX_SYNONYM_LEN = 100


# ---- 小工具（对「管理员手改过的 JSON」也保持不信任）----


def _str(value, *, max_len: int | None = None) -> str | None:
    if value is None or isinstance(value, (list, dict)):
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:max_len] if max_len else text


def _items(value) -> list[dict]:
    if not isinstance(value, (list, tuple)):
        return []
    return [item for item in value if isinstance(item, dict)]


_VALUES_REF = re.compile(r"VALUES\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)", re.IGNORECASE)


def _upsert(
    conn,
    table: str,
    columns: list[str],
    key_columns: list[str],
    update_sql: str,
    rows: list[tuple],
) -> int:
    """幂等 upsert（**不提交**：提交由 apply_proposal 统一做，才谈得上原子）。

    与 `app.semantic.loader.upsert` 的差别就在这一点上——那个是给「整份配置
    导入」用的，每张表各自提交无所谓；这里必须同生共死。

    `update_sql` 里可以写 `VALUES(col)`（MySQL 习惯）；PostgreSQL/SQLite
    会把它换成对应的 `EXCLUDED.col` / `excluded.col`，键列显式给出。
    """
    if not rows:
        return 0
    kind = getattr(conn, "driver", "mysql")
    from app.system_sql import quote_if_needed

    col_sql = ", ".join(quote_if_needed(c, kind) for c in columns)
    placeholders = ", ".join(["%s"] * len(columns))
    head = (
        f"INSERT INTO {quote_if_needed(table, kind)} ({col_sql})"
        f" VALUES ({placeholders})"
    )
    if kind == "mysql":
        sql = f"{head} ON DUPLICATE KEY UPDATE {update_sql}"
    else:
        from app.system_sql import excluded_ref

        transformed = _VALUES_REF.sub(
            lambda match: excluded_ref(kind, match.group(1)), update_sql
        )
        conflict = ", ".join(quote_identifier(c, kind) for c in key_columns)
        sql = f"{head} ON CONFLICT ({conflict}) DO UPDATE SET {transformed}"
    with conn.cursor() as cur:
        cur.executemany(sql, rows)
    return len(rows)


def _sample_text(rows: list[dict], column: str) -> str | None:
    """从采样里取该列的去重值，拼成示例串（截断）。"""
    seen: list[str] = []
    for row in rows:
        value = row.get(column)
        if value is None:
            continue
        text = str(value).strip()
        if text and text not in seen:
            seen.append(text)
        if len(", ".join(seen)) > MAX_SAMPLE_VALUES:
            break
    if not seen:
        return None
    return ", ".join(seen)[:MAX_SAMPLE_VALUES]


def _real_columns(conn, row: dict, *, env, opener) -> tuple[list[dict], list[dict]]:
    """生效前重新内省：返回（真实列清单, 采样行）。

    连不上数据源 → 拒绝生效。宁可让管理员去修连接，也不能凭一份几小时前的
    内省结果往语义层写列名——那正是「AI 臆造列名」能混进来的地方。
    """
    from app.datasource import introspect
    from app.datasource.registry import DatasourceError

    datasource_id = row.get("datasource_id")
    if not datasource_id:
        raise MetaApplyError("提案没有关联数据源，无法核对列名，已拒绝生效")

    from app.datasource import registry

    ds = registry.get_datasource(conn, int(datasource_id))
    if int(ds.get("status") or 0) != 1:
        raise MetaApplyError(f"数据源 {ds['code']} 已停用，请先启用再采纳提案")

    open_ = opener
    if open_ is None:
        from app.datasource.connect import open_datasource

        open_ = open_datasource
    try:
        ds_conn = open_(ds, env=env)
    except DatasourceError as e:
        raise MetaApplyError(f"无法连接数据源 {ds['code']}：{e.detail}") from e
    except Exception as e:  # noqa: BLE001 —— 连不上就是不能生效，原因不细说
        raise MetaApplyError(
            f"无法连接数据源 {ds['code']}，请先做一次连通测试再采纳提案"
        ) from e
    try:
        package = introspect.describe_with_samples(
            ds_conn, ds.get("db_name"), row.get("target_table")
        )
    except DatasourceError as e:
        raise MetaApplyError(str(e.detail)) from e
    finally:
        try:
            ds_conn.close()
        except Exception:  # noqa: BLE001
            pass

    columns = package.get("columns") or []
    if not columns:
        raise MetaApplyError(
            f"数据源里找不到表 {row.get('target_table')} 的列定义，已拒绝生效"
            "（表可能已被删除或改名）"
        )
    return columns, package.get("sample_rows") or []


def _apply_table_semantics(conn, row: dict, payload: dict, *, env, opener) -> dict:
    """接入现有表：列/指标/同义词/关系/维度候选写进语义层。"""
    target = str(row.get("target_table"))
    real_columns, sample_rows = _real_columns(conn, row, env=env, opener=opener)
    real_names = {str(c.get("column_name")) for c in real_columns}

    table_raw = payload.get("table") if isinstance(payload.get("table"), dict) else {}
    business_name = _str(table_raw.get("business_name"), max_len=200) or target

    # 表元数据：审批就是这张表进入问数范围的依据，所以 enabled 直接置 1
    # （不靠表名前缀判断——那是旧 JSON 导入留下的启发式）
    _upsert(
        conn,
        "sys_table_meta",
        ["domain_id", "table_name", "business_name", "channel", "date_range", "enabled"],
        ["table_name"],
        "business_name = VALUES(business_name),"
        " channel = COALESCE(VALUES(channel), channel),"
        " date_range = COALESCE(VALUES(date_range), date_range),"
        " domain_id = COALESCE(VALUES(domain_id), domain_id),"
        " enabled = VALUES(enabled)",
        [(
            row.get("domain_id"), target, business_name,
            _str(table_raw.get("channel"), max_len=64),
            _str(table_raw.get("date_range"), max_len=64), 1,
        )],
    )

    dropped_columns: list[str] = []
    column_rows: list[tuple] = []
    for item in _items(payload.get("columns")):
        name = _str(item.get("column_name"), max_len=128)
        if not name:
            continue
        if name not in real_names:
            dropped_columns.append(name)  # LLM 臆造的列：丢掉并报出来
            continue
        column_rows.append((
            target, name,
            _str(item.get("column_comment"), max_len=200),
            _str(item.get("semantics"), max_len=200),
            _str(item.get("unit"), max_len=32),
            _sample_text(sample_rows, name),
        ))
    written_columns = _upsert(
        conn,
        "sys_column_meta",
        ["table_name", "column_name", "column_comment", "semantics", "unit", "sample_values"],
        ["table_name", "column_name"],
        "column_comment = COALESCE(VALUES(column_comment), column_comment),"
        " semantics = COALESCE(VALUES(semantics), semantics),"
        " unit = COALESCE(VALUES(unit), unit),"
        " sample_values = COALESCE(VALUES(sample_values), sample_values)",
        column_rows,
    )

    # 指标：metric_code 与 definition 都是 NOT NULL。缺一个就不写——写进去一个
    # 「口径待补充」的指标，等于在语义层里放一条看着像真事的空壳。
    metric_rows: list[tuple] = []
    dropped_metrics: list[dict] = []
    for item in _items(payload.get("metrics")):
        name = _str(item.get("metric_name"), max_len=100)
        code = _str(item.get("metric_code"), max_len=64) or _str(
            item.get("column_name"), max_len=64
        )
        definition = _str(item.get("definition"))
        if not name or not code:
            continue
        if not definition:
            dropped_metrics.append({"metric_name": name, "reason": "AI 未给出口径"})
            continue
        column_name = _str(item.get("column_name"), max_len=128)
        metric_rows.append((
            row.get("domain_id"), code, name, definition, target,
            # 指标落在哪一列是它最有用的附带信息，塞进 params 而不是丢掉
            json.dumps({"column": column_name}, ensure_ascii=False) if column_name else None,
            1,
        ))
    written_metrics = _upsert(
        conn,
        "sys_metric_def",
        ["domain_id", "metric_code", "metric_name", "definition", "table_refs",
         "params", "status"],
        ["metric_code"],
        "metric_name = VALUES(metric_name), definition = VALUES(definition),"
        " table_refs = COALESCE(VALUES(table_refs), table_refs),"
        " params = COALESCE(VALUES(params), params),"
        " domain_id = COALESCE(VALUES(domain_id), domain_id), status = VALUES(status)",
        metric_rows,
    )

    synonym_rows: list[tuple] = []
    for item in _items(payload.get("synonyms")):
        standard = _str(item.get("standard_term"), max_len=MAX_SYNONYM_LEN)
        synonym = _str(item.get("synonym"), max_len=MAX_SYNONYM_LEN)
        if standard and synonym and standard != synonym:
            synonym_rows.append((standard, synonym, 1))
    written_synonyms = _upsert(
        conn, "sys_synonym", ["standard_term", "synonym", "status"],
        ["standard_term", "synonym"], "status = VALUES(status)",
        synonym_rows,
    )

    relation_rows: list[tuple] = []
    for item in _items(payload.get("relations")):
        to_table = _str(item.get("to_table"), max_len=128)
        if not to_table or to_table == target:
            continue  # 自己指向自己的「关系」是噪声
        relation_rows.append((
            target,
            _str(item.get("from_column"), max_len=128),
            to_table,
            _str(item.get("to_column"), max_len=128),
            _str(item.get("relation"), max_len=32) or "many_to_one",
            row.get("domain_id"), "ai", row.get("id"), 1,
        ))
    written_relations = _upsert(
        conn,
        "sys_table_relation",
        ["from_table", "from_column", "to_table", "to_column", "relation",
         "domain_id", "source", "proposal_id", "status"],
        ["from_table", "from_column", "to_table", "to_column"],
        "relation = VALUES(relation), status = VALUES(status)",
        relation_rows,
    )

    # 维度候选：只登记，不收紧。已存在的注册行一律不动（见模块 docstring 第 5 条）。
    dimension_rows: list[tuple] = []
    dropped_dimensions: list[str] = []
    for item in _items(payload.get("dimensions")):
        key = _str(item.get("dimension_key"), max_len=64)
        column = _str(item.get("column_name"), max_len=128)
        if not key or not column:
            continue
        if column not in real_names:
            dropped_dimensions.append(column)
            continue
        dimension_rows.append((
            key, _str(item.get("dimension_name"), max_len=200) or key,
            row.get("domain_id"), target, column, "direct", 0, 1,
        ))
    written_dimensions = _upsert(
        conn,
        "sys_perm_dimension",
        ["dimension_key", "dimension_name", "domain_id", "source_table",
         "source_column", "resolve_kind", "governed", "status"],
        ["dimension_key"],
        # 只更新显示名：governed / 解析方式由管理员在权限页决定，这里碰不得
        "dimension_name = VALUES(dimension_name)",
        dimension_rows,
    )

    warnings = []
    if written_dimensions:
        warnings.append(
            f"已登记 {written_dimensions} 个权限维度候选，均**未开启强管控**："
            "要收紧可见范围请在权限规则页逐个开启并配置规则。"
        )
    if dropped_columns:
        warnings.append(
            f"{len(dropped_columns)} 个列在数据源里不存在，已忽略："
            + "、".join(dropped_columns[:10])
        )
    if dropped_dimensions:
        warnings.append(
            f"{len(dropped_dimensions)} 个维度指向的列不存在，已忽略："
            + "、".join(dropped_dimensions[:10])
        )
    for item in dropped_metrics:
        warnings.append(f"指标「{item['metric_name']}」未写入：{item['reason']}")

    return {
        "kind": KIND_TABLE_SEMANTICS,
        "target_table": target,
        "counts": {
            "columns": written_columns,
            "metrics": written_metrics,
            "synonyms": written_synonyms,
            "relations": written_relations,
            "dimensions": written_dimensions,
        },
        "dropped_columns": dropped_columns,
        "dropped_metrics": dropped_metrics,
        "warnings": warnings,
    }


def apply_proposal(conn, proposal_id: int, *, reviewer_id: int, env=None, opener=None) -> dict:
    """采纳并生效一条提案（原子：要么全写进去，要么什么都没变）。

    返回生效摘要（写了什么、丢了什么、要提醒什么）。摘要不是装饰：
    「AI 提的 20 个列里有 3 个库里没有」这件事必须让审批人看到，
    否则他以为自己采纳了一份完整元数据。
    """
    row = proposals._fetch(conn, proposal_id)
    if row.get("status") != STATUS_PENDING:
        raise MetaConflictError(
            f"提案已是「{status_name(row.get('status'))}」，不能重复采纳"
        )

    payload = proposals.effective_payload(row)
    if not payload:
        raise MetaApplyError("提案内容为空，无法生效")

    kind = str(row.get("kind"))
    try:
        if kind == KIND_TABLE_SEMANTICS:
            summary = _apply_table_semantics(conn, row, payload, env=env, opener=opener)
        elif kind == KIND_TABLE_DESIGN:
            # 建表提案在 app.meta.design 里实现（要连业务库建表，是另一套事务边界）
            from app.meta import design

            summary = design.apply_table_design(conn, row, payload, env=env, opener=opener)
        else:
            raise MetaApplyError(f"未知的提案类型：{kind}")
    except Exception:
        conn.rollback()  # 提案保持 pending：不会出现「改了一半还挂着待审批」
        raise

    proposals.mark_approved(conn, proposal_id, reviewer_id=reviewer_id)
    conn.commit()

    summary["proposal_id"] = int(proposal_id)
    summary["reviewer_id"] = int(reviewer_id)
    logger.info(
        "提案生效：id=%s kind=%s table=%s counts=%s",
        proposal_id, kind, summary.get("target_table"),
        json.dumps(summary.get("counts") or {}, ensure_ascii=False),
    )
    return summary
