"""上传入库流水线编排（S0–S9，P4）。

纯逻辑（识别/质量/转换）落在 signature/identify/quality；本模块负责 IO 编排：
  preview  —— S2 解析 + S3 识别 + S4 质量 + S5 重复预检，持久化 sys_upload（不写业务库）
  confirm  —— S6 人工确认后 S7 写入（带 BATCH_ID 分段），记录批次与错误明细
  rollback —— 按 BATCH_ID 整体清除（DELETE 前 COUNT 预检防误删）

安全：目标表/列名仅来自 sys_upload_type_route / sys_upload_column_map（白名单，
不受文件内容控制）；值全参数化。

三条「重复/交叉写库」的防线（G4 加固）：
  1. **文件级去重**：同一个 SHA-256 已经入库成功过 → 预检即拒（原先只抽样提示）；
     只认「真的落了行」的状态，回滚过/失败过的不算，否则回滚完就再也传不进来。
  2. **维度表 upsert**：`batch_required=0` 的路由走 `ON DUPLICATE KEY UPDATE`
     且不写批次列——维度表没有 BATCH_ID，硬塞会直接 1054；没有唯一键则拒绝，
     否则「存在即更新」永远不会触发，每次上传都追加一份。
  3. **命名锁串行化**：同一张表的写入用 `GET_LOCK` 串起来。拿不到锁就报忙，
     不交叉写：交叉写会让「本批写了哪些行」变成无法回答的问题。
"""

from __future__ import annotations

import logging
import secrets
from contextlib import contextmanager
from datetime import datetime

from pymysql.err import IntegrityError

from app.upload import dialects as upload_dialects
from app.upload.identify import Identification, identify_with_llm
from app.upload.parser import parse_file
from app.upload.quality import (
    QualityIssue,
    QualityReport,
    profile_columns,
    summarize_issues,
    transform_rows,
)

logger = logging.getLogger(__name__)

SEGMENT_SIZE = 10_000  # 大文件分段提交（每段一事务，同 BATCH_ID）
SAMPLE_N = 10  # 重复预检抽样条数

# 「已经真的落了行」的状态（见 find_landed_upload）：只有这些才构成重复导入
IMPORT_LOCK_TIMEOUT = 30  # 等锁上限（秒）；到点报忙，让后来者重试而不是交叉写
IMPORT_LOCK_PREFIX = "guanxiang:import:"
MAX_LOCK_NAME = 64  # MySQL 锁名上限
UPSERT_KEY_CHUNK = 500  # 单条 IN 里放多少个键组合


class IdentifyFailedError(Exception):
    """文件无法自动识别目标表（< 0.85 或未命中）。"""


class UploadNotFoundError(Exception):
    """按 upload_no 找不到上传记录。"""


class BatchNotFoundError(Exception):
    """按 batch_no 找不到入库批次。"""


class RollbackGuardError(Exception):
    """回滚命中数超出本批上报行数，拒绝执行（防误删）。"""


class BatchColumnMissingError(Exception):
    """目标表缺少 BATCH_ID 入库批次列（入库/回滚依赖该列）。"""

    def __init__(self, table: str) -> None:
        self.table = table
        super().__init__(
            f"目标表 {table} 缺少批次列 BATCH_ID，暂不能入库，请联系管理员补充字段"
        )


class DuplicateDataError(Exception):
    """导入数据与库内唯一约束冲突（重复导入，MySQL 1062）。"""

    def __init__(self) -> None:
        super().__init__("导入数据与库内已有数据重复（唯一约束冲突），请检查是否重复导入或调整数据后重试")


class DuplicateFileError(Exception):
    """同一份文件（SHA-256 相同）已经入库成功过。

    错误信息必须带上**上一次的单号与目标表**：只说「重复」等于让管理员自己
    去猜该撤哪一单。这不是格式问题，是数据问题——重复导入会真的落两份行。
    """

    def __init__(self, landed: dict) -> None:
        self.landed = landed
        upload_no = landed.get("upload_no") or "（单号缺失）"
        target = landed.get("target_table") or "（目标表未知）"
        when = landed.get("finished_at") or landed.get("created_at")
        super().__init__(
            f"这个文件已经上传并入库过：单号 {upload_no}，目标表 {target}"
            f"{f'，完成于 {when}' if when else ''}。"
            "重复上传会产生重复数据。若上次导入有误，请先在批次管理里回滚那一批，再重新上传。"
        )


class ImportBusyError(Exception):
    """同一张表上有另一个导入正在进行（命名锁没拿到）。"""

    def __init__(self, table: str) -> None:
        self.table = table
        super().__init__(
            f"目标表 {table} 上还有另一个导入正在进行，本次未执行任何写入。"
            "请等它结束后重试（同时写同一张表会让批次边界失去意义）。"
        )


class ImportLockUnavailableError(Exception):
    """数据库侧没有可用的应用锁（如 Oracle 未授予 DBMS_LOCK 执行权限）。"""

    def __init__(self, table: str) -> None:
        self.table = table
        super().__init__(
            f"目标表 {table} 所在数据库无法获取导入锁："
            "请让 DBA 授予当前账号 DBMS_LOCK 的执行权限后重试"
        )


class UpsertKeyMissingError(Exception):
    """维度表（batch_required=0）没有唯一键，upsert 会退化成无限追加。"""

    def __init__(self, table: str) -> None:
        self.table = table
        super().__init__(
            f"目标表 {table} 没有唯一键，无法做「存在即更新」：这样每次上传都会追加一份，"
            "越传越脏。请先给该表补唯一键，或在路由里把它改回事实表（写批次列、可回滚）。"
        )


# --------------------------------------------------------------------------- #
# 纯辅助
# --------------------------------------------------------------------------- #

def gen_no(prefix: str, now: datetime) -> str:
    """生成唯一单号：前缀 + 时间戳 + 6 位随机十六进制。"""
    return f"{prefix}{now.strftime('%Y%m%d%H%M%S')}-{secrets.token_hex(3).upper()}"


def _db_columns(column_mapping: dict[str, str]) -> list[str]:
    """由列映射推导有序业务列（保持文件表头顺序，去重）。"""
    seen: list[str] = []
    for db_col in column_mapping.values():
        if db_col not in seen:
            seen.append(db_col)
    return seen


def _sample_columns(route: dict) -> list[str]:
    raw = route.get("sample_columns") or ""
    return [c.strip() for c in raw.split(",") if c.strip()]


def lock_name(table: str) -> str:
    """命名锁名：`guanxiang:import:<表名>`，超长截断（MySQL 上限 64 字符）。

    截断的代价是「表名前 48 字符相同的两张表共用一个锁」——只是多串行一点，
    不会让两张表同时被写；反过来（让 GET_LOCK 报错）会让超长表名的表根本导不进去。
    """
    return f"{IMPORT_LOCK_PREFIX}{table}"[:MAX_LOCK_NAME]


def build_upsert_sql(
    table: str, db_columns: list[str], key_columns: list[str], *, conn=None
) -> str:
    """维度表 upsert 语句（按驱动：ON DUPLICATE / ON CONFLICT / MERGE）。

    `conn=None` 时按 MySQL 生成，兼容旧调用方与测试。
    """
    return upload_dialects.build_upsert_sql(conn, table, db_columns, key_columns)


# --------------------------------------------------------------------------- #
# 系统库 IO（sys_conn）
# --------------------------------------------------------------------------- #

def load_upload_routes(conn) -> list[dict]:
    sql = "SELECT * FROM sys_upload_type_route WHERE status = 1 ORDER BY priority DESC"
    with conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall()


def load_column_maps(conn) -> list[dict]:
    sql = (
        "SELECT m.file_column, m.db_column, m.data_type, m.transform, r.route_code"
        " FROM sys_upload_column_map m"
        " JOIN sys_upload_type_route r ON m.route_id = r.id"
        " WHERE m.status = 1"
    )
    with conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchall()


def insert_upload(conn, *, upload_no, admin_id, file_name, file_size, file_sha256,
                  upload_type, target_table, total_rows, status, dup_hint_rows=0) -> None:
    sql = (
        "INSERT INTO sys_upload"
        " (upload_no, admin_id, file_name, file_size, file_sha256, upload_type,"
        "  target_table, total_rows, dup_hint_rows, status)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (upload_no, admin_id, file_name, file_size, file_sha256,
                          upload_type, target_table, total_rows, dup_hint_rows, status))
    conn.commit()


def find_landed_upload(conn, file_sha256: str | None) -> dict | None:
    """同一份文件是否已经**真的落了行**（status=success/partial）。

    回滚过、失败过的不算：否则「传错了 → 回滚 → 改好重传」这条正常路径会被自己堵死。
    """
    if not file_sha256:
        return None
    sql = (
        "SELECT upload_no, target_table, status, finished_at, created_at"
        " FROM sys_upload"
        " WHERE file_sha256 = %s AND status IN ('success', 'partial')"
        " ORDER BY id DESC LIMIT 1"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (file_sha256,))
        return cur.fetchone()


def get_upload(conn, upload_no: str) -> dict:
    sql = "SELECT * FROM sys_upload WHERE upload_no = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (upload_no,))
        row = cur.fetchone()
    if not row:
        raise UploadNotFoundError(upload_no)
    return row


def update_upload(conn, upload_id, *, status, success_rows=0, fail_rows=0, error_summary=None) -> None:
    sql = (
        "UPDATE sys_upload SET status=%s, success_rows=%s, fail_rows=%s,"
        " error_summary=%s, finished_at=NOW() WHERE id=%s"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (status, success_rows, fail_rows, error_summary, upload_id))
    conn.commit()


def insert_batch(conn, *, batch_no, upload_id, admin_id, target_table, total_rows,
                 write_mode="insert") -> int:
    sql = (
        "INSERT INTO sys_import_batch"
        " (batch_no, upload_id, admin_id, target_table, total_rows, status, write_mode)"
        " VALUES (%s, %s, %s, %s, %s, 'importing', %s)"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (batch_no, upload_id, admin_id, target_table, total_rows, write_mode))
        batch_id = cur.lastrowid
    conn.commit()
    return batch_id


def update_batch(conn, batch_id, *, status, success_rows, fail_rows, remark=None) -> None:
    sql = (
        "UPDATE sys_import_batch SET status=%s, success_rows=%s, fail_rows=%s,"
        " finished_at=NOW(), remark=%s WHERE id=%s"
    )
    with conn.cursor() as cur:
        cur.execute(sql, (status, success_rows, fail_rows, remark, batch_id))
    conn.commit()


def get_batch(conn, batch_no: str) -> dict:
    sql = "SELECT * FROM sys_import_batch WHERE batch_no = %s"
    with conn.cursor() as cur:
        cur.execute(sql, (batch_no,))
        row = cur.fetchone()
    if not row:
        raise BatchNotFoundError(batch_no)
    return row


# 批次状态 → 中文名。界面直接显示，前端不另抄一份（否则加一个状态时总有一处漏）
BATCH_STATUS_NAMES = {
    "pending": "待处理",
    "importing": "导入中",
    "success": "成功",
    "partial": "部分成功",
    "failed": "失败",
    "rolled_back": "已回滚",
}

_WRITE_MODE_NAMES = {"insert": "按批次追加", "upsert": "存在即更新"}

# 回滚只对「确实按批次打了标记」的批次成立：upsert 没有标记，
# 已回滚/导入中的再回滚没有意义
_ROLLBACKABLE_STATUSES = ("success", "partial", "failed")


def list_batches(conn) -> list[dict]:
    """列出入库批次（关联上传单号/文件名/操作人姓名），供批次管理查看。"""
    sql = (
        "SELECT b.id, b.batch_no, b.target_table, b.total_rows, b.success_rows,"
        " b.fail_rows, b.status, b.write_mode, b.finished_at, b.remark,"
        " u.upload_no, u.file_name, a.name AS admin_name"
        " FROM sys_import_batch b"
        " LEFT JOIN sys_upload u ON b.upload_id = u.id"
        " LEFT JOIN sys_admin_user a ON b.admin_id = a.id"
        " ORDER BY b.id DESC"
    )
    with conn.cursor() as cur:
        cur.execute(sql)
        return [_decorate_batch(row) for row in (cur.fetchall() or [])]


def is_upsert_batch(batch: dict) -> bool:
    """老批次行没有 write_mode 列（迁移前建的）→ 按追加处理，行为不变。"""
    return (batch.get("write_mode") or "insert") == "upsert"


def _decorate_batch(row) -> dict:
    """补上界面会直接用到、前端不该自己算的三样：状态中文名、写入方式中文名、
    能否回滚。

    「能否回滚」尤其不能在界面上按 `status == 'success'` 猜：upsert 批次同样
    是 success，但它回滚不回去——猜错就会给出一个点了必然失败的按钮。
    """
    item = dict(row)
    status = str(item.get("status") or "")
    upsert = is_upsert_batch(item)
    item["status_name"] = BATCH_STATUS_NAMES.get(status, status)
    item["write_mode_name"] = _WRITE_MODE_NAMES["upsert" if upsert else "insert"]
    item["rollbackable"] = (
        not upsert
        and status in _ROLLBACKABLE_STATUSES
        and int(item.get("success_rows") or 0) > 0
    )
    item["deletable"] = status in ("rolled_back", "failed") or upsert
    return item


def delete_batch(conn, batch_no: str) -> dict:
    """删除批次记录（仅限已回滚/失败，防误删仍带业务行的批次）。

    upsert 批次例外：它一行都没打批次标记，删掉这条记录不会让任何业务行失去归属
    （这类批次的存在意义只是「当时导过一份维度表」的留痕，审计日志里还有一条）。
    """
    batch = get_batch(conn, batch_no)
    if batch["status"] not in ("rolled_back", "failed") and not is_upsert_batch(batch):
        raise RollbackGuardError("仅已回滚或失败的批次可删除；请先回滚")
    with conn.cursor() as cur:
        cur.execute("DELETE FROM sys_upload_error WHERE batch_id = %s", (batch["id"],))
        cur.execute("DELETE FROM sys_import_batch WHERE id = %s", (batch["id"],))
    conn.commit()
    return {"batch_no": batch_no, "deleted": True}


def insert_errors(conn, upload_id, batch_id, issues: list[QualityIssue]) -> None:
    if not issues:
        return
    sql = (
        "INSERT INTO sys_upload_error"
        " (upload_id, batch_id, row_no, column_name, error_code, error_msg)"
        " VALUES (%s, %s, %s, %s, %s, %s)"
    )
    values = [(upload_id, batch_id, i.row_no, i.column, i.code, i.msg) for i in issues]
    with conn.cursor() as cur:
        cur.executemany(sql, values)
    conn.commit()


# --------------------------------------------------------------------------- #
# 业务库 IO（sales_conn）
# --------------------------------------------------------------------------- #

def sample_duplicate(sales_conn, table: str, sample_columns: list[str],
                     rows: list[dict], sample_n: int = SAMPLE_N) -> tuple[int, list[dict]]:
    """抽 M 条样本与库内比对，返回 (命中数, 样本明细)。只报证据不下结论。"""
    if not sample_columns or not rows:
        return 0, []
    samples = rows[:sample_n]
    cond = " AND ".join(
        f"{upload_dialects.q(c, sales_conn)} = %s" for c in sample_columns
    )
    sql = (
        f"SELECT COUNT(*) AS cnt FROM {upload_dialects.q(table, sales_conn)}"
        f" WHERE {cond}"
    )
    hits = []
    for r in samples:
        with sales_conn.cursor() as cur:
            cur.execute(sql, [r.get(c) for c in sample_columns])
            one = cur.fetchone()
        cnt = upload_dialects.row_get(one, "cnt") or 0
        hits.append({
            "matched": cnt > 0,
            "count": cnt,
            "sample": {c: r.get(c) for c in sample_columns},
        })
    return sum(1 for h in hits if h["matched"]), hits


def ensure_batch_column(sales_conn, table: str) -> None:
    """确认目标表含批次列，缺则抛明确错误（而非裸露的 1054）。"""
    if upload_dialects.batch_column(sales_conn, table) is None:
        raise BatchColumnMissingError(table)


@contextmanager
def table_import_lock(sales_conn, table: str, timeout: int = IMPORT_LOCK_TIMEOUT):
    """按目标表取导入锁，把「同一张表的写入」串起来。

    拿不到锁就抛 `ImportBusyError`（不排队硬等、也不放行）：等太久会把请求挂死，
    放行则两个导入交叉写，事后无法回答「这个批次到底写了哪些行」。
    """
    try:
        with upload_dialects.table_import_lock(sales_conn, table, timeout):
            yield
    except ValueError as exc:
        if str(exc) == "lock_busy":
            raise ImportBusyError(table) from exc
        if str(exc) == "lock_unavailable":
            raise ImportLockUnavailableError(table) from exc
        raise


def unique_key_columns(sales_conn, table: str) -> list[str]:
    """目标表的唯一键列（优先主键），没有唯一键则返回空。

    upsert 的正确性完全押在这上面：没有唯一键时 upsert 永不触发，
    语句会退化成「每次追加一份」——比报错更糟，因为它不报错。
    """
    return upload_dialects.unique_key_columns(sales_conn, table)


def count_existing_keys(sales_conn, table: str, key_columns: list[str],
                        rows: list[dict], chunk: int = UPSERT_KEY_CHUNK) -> int:
    """本批键值里有多少行已经在库（用来把「写入 N 行」拆成新建/更新）。"""
    if not key_columns or not rows:
        return 0
    arity = len(key_columns)
    size = max(
        1, min(int(chunk or UPSERT_KEY_CHUNK), upload_dialects.key_chunk(sales_conn, arity))
    )
    total = 0
    for start in range(0, len(rows), size):
        segment = rows[start:start + size]
        condition, _ = upload_dialects.key_in_condition(
            sales_conn, key_columns, len(segment)
        )
        sql = (
            f"SELECT COUNT(*) AS cnt FROM {upload_dialects.q(table, sales_conn)}"
            f" WHERE {condition}"
        )
        params = [row.get(c) for row in segment for c in key_columns]
        with sales_conn.cursor() as cur:
            cur.execute(sql, params)
            one = cur.fetchone()
        total += int(upload_dialects.row_get(one, "cnt") or 0)
    return total


def upsert_rows(sales_conn, table: str, db_columns: list[str], rows: list[dict],
                key_columns: list[str], segment_size: int = SEGMENT_SIZE) -> int:
    """维度表写入（存在即更新），返回写入行数。

    不写 BATCH_ID：维度表没有批次列，也没有「按批次回滚」的语义
    （原值已被覆盖，删掉新行也回不到旧值）。
    """
    if not rows:
        return 0
    sql = build_upsert_sql(table, db_columns, key_columns, conn=sales_conn)
    written = 0
    for start in range(0, len(rows), segment_size):
        segment = rows[start:start + segment_size]
        values = [tuple(r.get(c) for c in db_columns) for r in segment]
        try:
            with sales_conn.cursor() as cur:
                cur.executemany(sql, values)
            sales_conn.commit()
        except IntegrityError as e:
            # upsert 命中的唯一键不该再冲突；还能撞上说明另有唯一索引拦着
            logger.warning("维度表 upsert 唯一约束冲突（1062）：%s", e)
            raise DuplicateDataError() from e
        written += len(values)
    return written


def write_rows(sales_conn, table: str, db_columns: list[str], rows: list[dict],
               batch_no: str, segment_size: int = SEGMENT_SIZE) -> tuple[int, int]:
    """分段 INSERT（同 BATCH_ID），返回 (成功行数, 失败行数)。"""
    if not rows:
        return 0, 0
    batch = upload_dialects.batch_column(sales_conn, table)
    if batch is None:
        raise BatchColumnMissingError(table)
    sql = upload_dialects.write_rows_sql(sales_conn, table, db_columns, batch)

    total = 0
    for start in range(0, len(rows), segment_size):
        segment = rows[start:start + segment_size]
        values = [tuple(r.get(c) for c in db_columns) + (batch_no,) for r in segment]
        try:
            with sales_conn.cursor() as cur:
                cur.executemany(sql, values)
            sales_conn.commit()
        except IntegrityError as e:
            # 1062 唯一约束冲突：细节（含键值/业务对象名）只落日志，回给明确中文提示
            logger.warning("入库唯一约束冲突（1062）：%s", e)
            raise DuplicateDataError() from e
        total += len(values)
    return total, 0


def _batch_where(sales_conn, table: str) -> str:
    batch = upload_dialects.batch_column(sales_conn, table)
    if batch is None:
        raise BatchColumnMissingError(table)
    return upload_dialects.batch_where_sql(sales_conn, batch)


def count_batch_rows(sales_conn, table: str, batch_no: str) -> int:
    where = _batch_where(sales_conn, table)
    sql = (
        f"SELECT COUNT(*) AS cnt FROM {upload_dialects.q(table, sales_conn)}"
        f" WHERE {where}"
    )
    with sales_conn.cursor() as cur:
        cur.execute(sql, (batch_no,))
        one = cur.fetchone()
    return int(upload_dialects.row_get(one, "cnt") or 0)


def delete_batch_rows(sales_conn, table: str, batch_no: str) -> int:
    where = _batch_where(sales_conn, table)
    sql = f"DELETE FROM {upload_dialects.q(table, sales_conn)} WHERE {where}"
    with sales_conn.cursor() as cur:
        cur.execute(sql, (batch_no,))
    sales_conn.commit()
    return getattr(cur, "rowcount", 0)


# --------------------------------------------------------------------------- #
# 编排
# --------------------------------------------------------------------------- #

def preview(file_path, filename, file_size, file_sha256, *,
            sys_conn, sales_conn, admin_id, llm=None, now=None) -> dict:
    """S2–S5 预检：解析 + 识别 + 质量 + 重复预检，持久化 sys_upload（status=confirming）。

    不写业务库；返回完整预检报告（含 upload_no，供 confirm 使用）。
    """
    now = now or datetime.now()
    # 先做最便宜的否决：同一份文件已经入库过就别再解析一遍了
    landed = find_landed_upload(sys_conn, file_sha256)
    if landed is not None:
        raise DuplicateFileError(landed)

    parsed = parse_file(file_path, filename)
    routes = load_upload_routes(sys_conn)
    column_maps = load_column_maps(sys_conn)
    ident = identify_with_llm(parsed, routes, column_maps, llm)
    if ident.rejected:
        reason = "未命中任何目标表" if ident.target_table is None else f"置信度 {ident.confidence} 低于 0.85"
        raise IdentifyFailedError(f"无法自动识别目标表：{reason}")

    good_rows, issues = transform_rows(
        parsed.rows, ident.column_mapping, ident.column_types, ident.required_columns
    )
    quality = QualityReport(
        total_rows=parsed.total_rows,
        issues=tuple(issues),
        summary=summarize_issues(parsed.total_rows, issues),
    )
    hit_count, samples = sample_duplicate(
        sales_conn, ident.target_table, _sample_columns(ident.route), good_rows
    )

    upload_no = gen_no("UPL", now)
    insert_upload(
        sys_conn,
        upload_no=upload_no,
        admin_id=admin_id,
        file_name=filename,
        file_size=file_size,
        file_sha256=file_sha256,
        upload_type=ident.route.get("upload_type"),
        target_table=ident.target_table,
        total_rows=parsed.total_rows,
        dup_hint_rows=hit_count,
        status="confirming",
    )
    return {
        "upload_no": upload_no,
        "target_table": ident.target_table,
        "upload_type": ident.route.get("upload_type"),
        "confidence": ident.confidence,
        "needs_confirm": ident.needs_confirm,
        "hit_columns": list(ident.hit_columns),
        "missing_columns": list(ident.missing_columns),
        "column_mapping": dict(ident.column_mapping),
        "columns": profile_columns(parsed.rows, ident.column_mapping, ident.column_types),
        "quality": {
            "total_rows": quality.total_rows,
            "error_count": quality.error_count,
            "summary": quality.summary,
            "issues": [{"row_no": i.row_no, "column": i.column, "code": i.code, "msg": i.msg}
                       for i in quality.issues[:50]],
        },
        "duplicate": {"hit_count": hit_count, "samples": samples},
    }


def confirm(upload_no, file_path, *, sys_conn, sales_conn, admin_id, llm=None, now=None) -> dict:
    """S6–S7：人工确认后整批写入，记录批次与错误明细。

    事实表（`batch_required=1`）带 BATCH_ID 分段追加，可按批次回滚；
    维度表（`batch_required=0`）走 upsert，不写批次列、不可回滚。
    """
    now = now or datetime.now()
    upload = get_upload(sys_conn, upload_no)
    parsed = parse_file(file_path, upload["file_name"])
    ident = identify_with_llm(parsed, load_upload_routes(sys_conn), load_column_maps(sys_conn), llm)
    if ident.rejected:
        raise IdentifyFailedError("确认时重新识别失败，无法确定目标表")

    good_rows, issues = transform_rows(
        parsed.rows, ident.column_mapping, ident.column_types, ident.required_columns
    )
    db_columns = _db_columns(ident.column_mapping)
    upsert = not ident.batch_required

    # 业务库写入整段进锁：批次记录也放在锁内，拿不到锁时不会留下一条
    # 「正在导入」但其实没在导的批次行
    with table_import_lock(sales_conn, ident.target_table):
        updated_rows = 0
        if upsert:
            key_columns = unique_key_columns(sales_conn, ident.target_table)
            if not key_columns:
                raise UpsertKeyMissingError(ident.target_table)
            updated_rows = count_existing_keys(
                sales_conn, ident.target_table, key_columns, good_rows
            )
        else:
            ensure_batch_column(sales_conn, ident.target_table)

        batch_no = gen_no("IMP", now)
        batch_id = insert_batch(
            sys_conn,
            batch_no=batch_no,
            upload_id=upload["id"],
            admin_id=admin_id,
            target_table=ident.target_table,
            total_rows=len(good_rows),
            write_mode="upsert" if upsert else "insert",
        )

        if upsert:
            success_rows = upsert_rows(sales_conn, ident.target_table, db_columns,
                                       good_rows, key_columns)
            fail_rows = 0
            inserted_rows = max(success_rows - updated_rows, 0)
        else:
            success_rows, fail_rows = write_rows(sales_conn, ident.target_table,
                                                 db_columns, good_rows, batch_no)
            inserted_rows = success_rows

    insert_errors(sys_conn, upload["id"], batch_id, issues)
    final_status = "success" if fail_rows == 0 else "partial"
    update_batch(sys_conn, batch_id, status=final_status, success_rows=success_rows,
                 fail_rows=fail_rows, remark=_batch_remark(upsert, inserted_rows, updated_rows))
    update_upload(sys_conn, upload["id"], status=final_status,
                  success_rows=success_rows, fail_rows=fail_rows,
                  error_summary=summarize_issues(len(good_rows), issues))
    return {
        "batch_no": batch_no,
        "target_table": ident.target_table,
        "mode": "upsert" if upsert else "insert",
        "success_rows": success_rows,
        "fail_rows": fail_rows,
        "inserted_rows": inserted_rows,
        "updated_rows": updated_rows,
        "rollbackable": not upsert,
    }


def _batch_remark(upsert: bool, inserted: int, updated: int) -> str | None:
    """批次备注：维度表的 upsert 必须当场说清「原值已被覆盖」，否则没人知道不能回滚。"""
    if not upsert:
        return None
    return (f"维度表 upsert：新建 {inserted} 行、更新 {updated} 行"
            "（更新会覆盖原值，无批次标记，不可回滚）")


def rollback(batch_no, *, sys_conn, sales_conn, admin_id, now=None) -> dict:
    """按批次整体清除：DELETE 前 COUNT 预检，命中数超出本批上报行数则拒绝。"""
    batch = get_batch(sys_conn, batch_no)
    if batch["status"] == "rolled_back":
        return {"batch_no": batch_no, "rolled_back_rows": 0, "already_rolled_back": True}
    if is_upsert_batch(batch):
        raise RollbackGuardError(
            f"批次 {batch_no} 是维度表 upsert 写入：存在即更新，原值已被覆盖，"
            "没有批次标记可删，回滚不回去。如需纠正请重新上传正确的文件。"
        )

    cnt = count_batch_rows(sales_conn, batch["target_table"], batch_no)
    expected = batch.get("success_rows") or 0
    if cnt > expected:
        raise RollbackGuardError(
            f"命中 {cnt} 行，超出本批上报 {expected} 行，拒绝回滚以保护数据"
        )
    if cnt > 0:
        delete_batch_rows(sales_conn, batch["target_table"], batch_no)

    update_batch(sys_conn, batch["id"], status="rolled_back", success_rows=0, fail_rows=0,
                 remark=f"回滚 {cnt} 行")
    return {"batch_no": batch_no, "rolled_back_rows": cnt}
