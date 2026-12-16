"""AI 元数据提取任务（G3-2c）：内省数据源 → 逐表问 LLM → 落 pending 提案。

**任务刻意不是原子的**，这与 apply.py 恰好相反，理由也正相反：
生效要么全成要么全不成（语义层被改了一半是灾难），而提取是一批独立的
「一表一提案」——50 张表里 3 张 LLM 没看懂，那 47 条提案没有理由跟着作废。
所以任务状态有 `partial`，且失败的表会被**逐条列出来**。

三条硬规矩：

1. **任务状态一定收敛**。不管中间出什么事，都不能停在 `running`——前端在
   轮询它，停住的 running 就是一个永远转不完的圈。收尾写在 `finally` 里。

2. **只有数据源侧的错误才中断循环**。连接断了/账号没权限时，继续跑只会把
   同一条错误重复 200 遍、还多花 200 次 LLM 调用的钱。LLM 单表失败则相反：
   继续跑下一张。

3. **本模块只写 `sys_meta_proposal`（pending）**。提案对问数链路零影响，
   这是约束 5 的分界线——越过它的只有 `apply.py`。
"""

from __future__ import annotations

import json
import logging

import pymysql

from app.meta import (
    JOB_DONE,
    JOB_FAILED,
    JOB_PARTIAL,
    JOB_PENDING,
    JOB_RUNNING,
    KIND_TABLE_SEMANTICS,
    MAX_JOB_TABLES,
    MetaConflictError,
    MetaError,
    MetaNotFoundError,
    job_status_name,
)
from app.meta import proposals

logger = logging.getLogger(__name__)

MAX_LIST = 200
MAX_MESSAGE_LEN = 500

_COLUMNS = (
    "id, datasource_id, domain_id, scope, status, total_tables, done_tables,"
    " failed_tables, skipped_tables, proposal_count, message, created_by,"
    " started_at, finished_at, created_at, updated_at"
)


def _loads(raw) -> dict:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, (str, bytes, bytearray)) and raw:
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return {}
        return data if isinstance(data, dict) else {}
    return {}


def to_public(row: dict) -> dict:
    """行 → 接口结构（补中文状态名、还原 scope、给出进度百分比）。"""
    item = dict(row)
    item["scope"] = _loads(item.get("scope"))
    item["status_name"] = job_status_name(item.get("status"))
    total = int(item.get("total_tables") or 0)
    done = int(item.get("done_tables") or 0)
    item["total_tables"] = total
    item["done_tables"] = done
    item["failed_tables"] = int(item.get("failed_tables") or 0)
    item["skipped_tables"] = int(item.get("skipped_tables") or 0)
    item["proposal_count"] = int(item.get("proposal_count") or 0)
    # 进度由服务端算：前端各算各的，迟早会出现两个不一样的百分比
    item["finished"] = bool(item.get("finished_at")) or item.get("status") in (
        JOB_DONE, JOB_PARTIAL, JOB_FAILED,
    )
    if total:
        item["progress"] = min(100, int(round((done + int(item["failed_tables"])
                                                + int(item["skipped_tables"])) * 100 / total)))
    else:
        item["progress"] = 100 if item["finished"] else 0
    return item


def _fetch(conn, job_id: int) -> dict:
    sql = f"SELECT {_COLUMNS} FROM sys_meta_job WHERE id = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (int(job_id),))
        row = cur.fetchone()
    if not row:
        raise MetaNotFoundError("提取任务不存在")
    return dict(row)


def get_job(conn, job_id: int) -> dict:
    return to_public(_fetch(conn, job_id))


def list_jobs(
    conn,
    *,
    datasource_id: int | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    clauses: list[str] = []
    params: list = []
    if datasource_id is not None:
        clauses.append("datasource_id = %s")
        params.append(int(datasource_id))
    if status:
        clauses.append("status = %s")
        params.append(str(status))
    where = "".join(f" AND {c}" for c in clauses)

    try:
        size = max(1, min(int(limit), MAX_LIST))
    except (TypeError, ValueError):
        size = 50
    try:
        skip = max(0, int(offset))
    except (TypeError, ValueError):
        skip = 0

    with conn.cursor() as cur:
        cur.execute(
            f"SELECT {_COLUMNS} FROM sys_meta_job WHERE 1 = 1{where}"
            " ORDER BY id DESC LIMIT %s OFFSET %s",
            [*params, size, skip],
        )
        rows = cur.fetchall() or []
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT COUNT(*) AS total FROM sys_meta_job WHERE 1 = 1{where}", params
        )
        total_row = cur.fetchone()
    return {
        "items": [to_public(dict(r)) for r in rows],
        "total": int((total_row or {}).get("total") or 0),
        "limit": size,
        "offset": skip,
    }


def normalize_tables(tables) -> list[str]:
    """表清单规范化：去空、去重、保序、限长。

    限长是必须的：`scope` 里的表名会被拼进 information_schema 查询与日志，
    不设上限等于让调用方决定我们查多少张表。
    """
    if not isinstance(tables, (list, tuple)):
        return []
    seen: list[str] = []
    for raw in tables:
        text = str(raw or "").strip()
        if text and len(text) <= 128 and text not in seen:
            seen.append(text)
    return seen


def create_job(
    conn,
    *,
    datasource_id: int,
    created_by: int,
    domain_id: int | None = None,
    tables=None,
) -> dict:
    """建一条待执行任务。scope 为空 = 该库全部基表（执行时才内省出来）。"""
    if not datasource_id:
        raise MetaConflictError("提取任务必须指定数据源")
    scope = normalize_tables(tables)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO sys_meta_job"
            " (datasource_id, domain_id, scope, status, created_by)"
            " VALUES (%s, %s, %s, %s, %s)",
            (
                int(datasource_id), domain_id,
                json.dumps({"tables": scope}, ensure_ascii=False) if scope else None,
                JOB_PENDING, int(created_by),
            ),
        )
        new_id = cur.lastrowid
    conn.commit()
    return get_job(conn, int(new_id))


def _domain_name(conn, domain_id) -> str | None:
    if not domain_id:
        return None
    with conn.cursor() as cur:
        cur.execute(
            "SELECT domain_name FROM sys_data_domain WHERE id = %s", (int(domain_id),)
        )
        row = cur.fetchone()
    return str((row or {}).get("domain_name") or "") or None


def _resolve_tables(row: dict, *, ds_conn, db_name) -> tuple[list[str], str | None]:
    """任务实际要处理的表清单（来自数据源内省，不信任 scope）。

    scope 里写了一张库里没有的表 → 不静默忽略，交给调用方记进失败说明。
    返回 (表清单, 说明)。说明非空时表示「scope 与实际不一致」。
    """
    from app.datasource import introspect

    available = [
        str(t.get("table_name"))
        for t in introspect.list_tables(ds_conn, db_name)
    ]
    wanted = normalize_tables((_loads(row.get("scope")) or {}).get("tables"))
    if not wanted:
        return available, None

    missing = [t for t in wanted if t not in available]
    found = [t for t in wanted if t in available]
    note = None
    if missing:
        note = (
            f"任务范围里有 {len(missing)} 张表在数据源中不存在，已跳过："
            + "、".join(missing[:10])
        )
    return found, note


def _mark(conn, job_id: int, **fields) -> None:
    """更新任务行（**不提交**：由调用点决定事务边界）。"""
    if not fields:
        return
    sets = ", ".join(f"{k} = %s" for k in fields)
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE sys_meta_job SET {sets} WHERE id = %s",
            [*fields.values(), int(job_id)],
        )


def run_job(conn, job_id: int, *, llm=None, env=None, opener=None) -> dict:
    """执行提取任务。**不抛异常**（除「任务不是待执行」外）——

    这个函数由 BackgroundTasks 调用，抛出去没人接，任务就会永远停在 running。
    所以所有失败都被收敛成任务状态与中文说明。
    """
    row = _fetch(conn, job_id)
    if row.get("status") != JOB_PENDING:
        raise MetaConflictError(
            f"任务已是「{job_status_name(row.get('status'))}」，不能重复执行"
        )

    if llm is None:
        from app.llm import default_client

        # 用任务现成的系统库连接解析「启用中的大模型」：换模型后新任务即生效
        llm = default_client(conn)

    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_meta_job SET status = %s, started_at = NOW() WHERE id = %s",
            (JOB_RUNNING, int(job_id)),
        )
    conn.commit()  # 先落 running：前端轮询要看得到「已经在跑了」

    total = done = failed = skipped = 0
    notes: list[str] = []
    try:
        # 数据源连接整场任务只开一次：内省与采样共用它，逐表重连纯属浪费。
        # 它一旦坏掉就是数据源侧故障，见下面循环里的中断分支。
        ds, ds_conn = _open_for_job(conn, row, env=env, opener=opener)
        try:
            tables, note = _resolve_tables(
                row, ds_conn=ds_conn, db_name=ds.get("db_name")
            )
            if note:
                notes.append(note)
            if len(tables) > MAX_JOB_TABLES:
                notes.append(
                    f"表数超过单次上限（{MAX_JOB_TABLES}），本次只处理前 {MAX_JOB_TABLES} 张，"
                    "其余请分批再跑。"
                )
                tables = tables[:MAX_JOB_TABLES]
            total = len(tables)
            _mark(conn, job_id, total_tables=total)
            conn.commit()

            if not tables:
                notes.append("数据源里没有可处理的基表，或任务范围里的表都不存在。")
                _finish(conn, job_id, status=JOB_FAILED, done=0, failed=0, skipped=0,
                        count=0, notes=notes)
                return get_job(conn, job_id)

            domain_hint = _domain_name(conn, row.get("domain_id"))
            ds_id = int(row["datasource_id"])
            aborted = None

            from app.datasource import introspect

            for index, table in enumerate(tables):
                try:
                    package = introspect.describe_with_samples(
                        ds_conn, ds.get("db_name"), table
                    )
                except Exception as e:  # noqa: BLE001 —— 数据源侧出错，见模块 docstring 第 2 条
                    aborted = type(e).__name__
                    remaining = total - index
                    failed += remaining
                    logger.warning("提取任务中断：job=%s 已处理=%s 原因=%s",
                                   job_id, index, aborted)
                    notes.append(
                        f"数据源在第 {index + 1} 张表处中断，其后 {remaining} 张表未处理"
                        "（请先做一次连通测试确认连接与账号权限）。"
                    )
                    break

                if not package.get("columns"):
                    failed += 1
                    notes.append(f"表 {table} 在数据源里取不到列定义，已跳过。")
                    continue

                try:
                    raw = llm.extract_table_semantics(
                        table, package["columns"], package.get("sample_rows") or [],
                        domain_hint=domain_hint,
                    )
                except Exception as e:  # noqa: BLE001 —— 单表 LLM 失败不影响其他表
                    failed += 1
                    notes.append(f"表 {table} 的 AI 提取失败（{type(e).__name__}）。")
                    continue

                if not raw:
                    failed += 1
                    notes.append(f"表 {table} 的 AI 未能给出可用语义，已跳过。")
                    continue

                created = proposals.create_proposal(
                    conn,
                    kind=KIND_TABLE_SEMANTICS,
                    target_table=table,
                    payload=raw,
                    job_id=int(job_id),
                    datasource_id=ds_id,
                    domain_id=row.get("domain_id"),
                    confidence=raw.get("confidence"),
                )
                if created is None:
                    skipped += 1  # 已有待审提案：跳过不是失败
                else:
                    done += 1

                _mark(conn, job_id, done_tables=done, failed_tables=failed,
                      skipped_tables=skipped, proposal_count=done)
                conn.commit()  # 逐表落盘：跑到一半被重启，前面的成果还在
        finally:
            try:
                ds_conn.close()
            except Exception:  # noqa: BLE001
                pass

        if aborted is not None:
            status = JOB_PARTIAL if done else JOB_FAILED
        elif failed == total:
            status = JOB_FAILED
        elif failed:
            status = JOB_PARTIAL
        else:
            status = JOB_DONE
        if status == JOB_DONE:
            notes.append(
                f"共处理 {total} 张表，生成 {done} 条待审提案"
                + (f"，{skipped} 张已有待审提案故跳过。" if skipped else "。")
                + "提案需管理员在数据接入页审批后才会生效。"
            )
        _finish(conn, job_id, status=status, done=done, failed=failed,
                skipped=skipped, count=done, notes=notes)
    except MetaError as e:
        # 「数据源已停用」这类**我们自己给出的**结论必须原样带出去：
        # 换成「任务执行中断」，管理员就不知道该去启用数据源了
        logger.warning("提取任务未执行：job=%s 原因=%s", job_id, e.detail)
        conn.rollback()
        _finish(conn, job_id, status=JOB_FAILED, done=done, failed=failed,
                skipped=skipped, count=done, notes=[*notes, e.detail])
    except pymysql.MySQLError as e:
        logger.error("提取任务失败：job=%s 原因=%s", job_id, type(e).__name__)
        conn.rollback()
        _finish(conn, job_id, status=JOB_FAILED, done=done, failed=failed,
                skipped=skipped, count=done,
                notes=[*notes, "任务执行失败，请稍后重试或联系系统管理员。"])
    except Exception as e:  # noqa: BLE001 —— 兜底：绝不能让任务停在 running
        logger.error("提取任务异常：job=%s 原因=%s", job_id, type(e).__name__)
        conn.rollback()
        _finish(conn, job_id, status=JOB_FAILED, done=done, failed=failed,
                skipped=skipped, count=done,
                notes=[*notes, "任务执行中断，已停止；已生成的提案不受影响。"])
    return get_job(conn, job_id)


def _open_for_job(conn, row: dict, *, env, opener):
    """开一条任务专用的数据源连接，返回 (数据源行, 连接)。

    顺带做两件必须做的事：数据源必须存在（不存在直接 404）、必须启用。
    在这里挡掉，循环里就不必反复担心「数据源没了」。
    """
    from app.datasource import registry
    from app.datasource.connect import open_datasource

    ds = registry.get_datasource(conn, int(row["datasource_id"]))
    if int(ds.get("status") or 0) != 1:
        raise MetaConflictError(f"数据源 {ds['code']} 已停用，请先启用再提取")
    open_ = opener or open_datasource
    return ds, open_(ds, env=env)


def _finish(conn, job_id: int, *, status: str, done: int, failed: int,
            skipped: int, count: int, notes: list[str]) -> None:
    """收尾：写结论 + finished_at。无论成败都必须走到这里。"""
    message = " ".join(n for n in notes if n)[:MAX_MESSAGE_LEN] or None
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE sys_meta_job SET status = %s, done_tables = %s, failed_tables = %s,"
            " skipped_tables = %s, proposal_count = %s, message = %s, finished_at = NOW()"
            " WHERE id = %s",
            (status, int(done), int(failed), int(skipped), int(count), message,
             int(job_id)),
        )
    conn.commit()


__all__ = [
    "create_job",
    "get_job",
    "list_jobs",
    "normalize_tables",
    "run_job",
    "to_public",
]
