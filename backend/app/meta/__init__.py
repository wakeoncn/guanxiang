"""AI 元数据管线（G3）：提取任务 → 提案 → 审批 → 生效。

分工：
  jobs.py       提取任务：内省数据源 + 逐表问 LLM + 落 pending 提案；
  proposals.py  提案的读改（编辑/驳回）；**生效不在这里**；
  apply.py      审批通过 + 写进语义层（唯一会改变问数可见范围的入口）。

约束 5 的落地点：`pending` 提案对问数链路**完全不可见**——它不写
sys_table_meta，因此不出现在 `/api/analysis/schema` 与表白名单里。
「AI 说的」与「人批过的」之间那道门，就在 apply.py 的入口上。
"""

from __future__ import annotations


class MetaError(Exception):
    """元数据管线错误：直接映射为 HTTP 状态 + 中文提示。"""

    def __init__(self, detail: str, status: int = 422):
        super().__init__(detail)
        self.detail = detail
        self.status = status


class MetaNotFoundError(MetaError):
    def __init__(self, detail: str = "对象不存在"):
        super().__init__(detail, status=404)


class MetaConflictError(MetaError):
    """状态机冲突：对已审批的提案再审批、编辑非 pending 提案等。"""

    def __init__(self, detail: str):
        super().__init__(detail, status=409)


class MetaApplyError(MetaError):
    """生效失败（列不存在、缺必填、数据源连不上等）。提案保持 pending。"""

    def __init__(self, detail: str):
        super().__init__(detail, status=422)


# ---- 提案类型 ----
KIND_TABLE_SEMANTICS = "table_semantics"  # 给已有表提语义（接入现有库）
KIND_TABLE_DESIGN = "table_design"        # 首传文件 → 建新表
KINDS = (KIND_TABLE_SEMANTICS, KIND_TABLE_DESIGN)

KIND_NAMES = {
    KIND_TABLE_SEMANTICS: "表语义提案",
    KIND_TABLE_DESIGN: "建表设计提案",
}

# ---- 提案状态 ----
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"

STATUS_NAMES = {
    STATUS_PENDING: "待审批",
    STATUS_APPROVED: "已采纳",
    STATUS_REJECTED: "已驳回",
}

# ---- 提取任务状态 ----
JOB_PENDING = "pending"
JOB_RUNNING = "running"
JOB_DONE = "done"
JOB_PARTIAL = "partial"
JOB_FAILED = "failed"

JOB_STATUS_NAMES = {
    JOB_PENDING: "待执行",
    JOB_RUNNING: "执行中",
    JOB_DONE: "已完成",
    JOB_PARTIAL: "部分完成",
    JOB_FAILED: "失败",
}

# 低于此置信度标记 low_confidence：界面要显眼提示，但**不阻断**审批
# （阈值是提醒，不是规则——AI 说没把握的事，人看两眼就可能对）
LOW_CONFIDENCE_THRESHOLD = 0.85

# 单次提取任务的表数上限：一次接入几千张表，AI 提不出有用的东西，
# 审批人也看不过来（真需要就分批跑）
MAX_JOB_TABLES = 200


def kind_name(kind: str | None) -> str:
    return KIND_NAMES.get(kind or "", kind or "")


def status_name(status: str | None) -> str:
    return STATUS_NAMES.get(status or "", status or "")


def job_status_name(status: str | None) -> str:
    return JOB_STATUS_NAMES.get(status or "", status or "")
