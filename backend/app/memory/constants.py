"""业务记忆的类别、状态、来源与关系常量。

类别决定注入位置与是否可参与全局汇总：
- 分析类进入分析提示词；版式类进入报告版式提示词。
- 版式/风格默认只在用户本地生效，管理员可手动创建全局条目。
"""

from __future__ import annotations

import re

# ---- 记忆类别 ----
CATEGORY_DEFINITION = "definition"
CATEGORY_METRIC = "metric"
CATEGORY_FILTER = "filter"
CATEGORY_TERMINOLOGY = "terminology"
CATEGORY_DIMENSION = "dimension"
CATEGORY_LAYOUT = "layout"
CATEGORY_STYLE = "style"

CATEGORY_LABELS: dict[str, str] = {
    CATEGORY_DEFINITION: "口径定义",
    CATEGORY_METRIC: "指标含义",
    CATEGORY_FILTER: "筛选规则",
    CATEGORY_TERMINOLOGY: "业务术语",
    CATEGORY_DIMENSION: "维度理解",
    CATEGORY_LAYOUT: "报告版式",
    CATEGORY_STYLE: "表达风格",
}

ALL_CATEGORIES = frozenset(CATEGORY_LABELS)

ANALYSIS_CATEGORIES = frozenset({
    CATEGORY_DEFINITION,
    CATEGORY_METRIC,
    CATEGORY_FILTER,
    CATEGORY_TERMINOLOGY,
    CATEGORY_DIMENSION,
})

LAYOUT_CATEGORIES = frozenset({CATEGORY_LAYOUT, CATEGORY_STYLE})

# 只有这些类别允许自动汇总为全局记忆；版式/风格默认留在用户本地。
GLOBAL_ELIGIBLE_CATEGORIES = ANALYSIS_CATEGORIES


def category_label(category: str | None) -> str:
    return CATEGORY_LABELS.get(category or "", category or "")


def is_consolidatable(category: str | None) -> bool:
    return (category or "") in GLOBAL_ELIGIBLE_CATEGORIES


# ---- 原始观察 ----
KIND_QUESTION = "question"
KIND_CORRECTION = "correction"
OBSERVATION_KINDS = frozenset({KIND_QUESTION, KIND_CORRECTION})

OBS_PENDING = "pending"
OBS_PROCESSING = "processing"
OBS_DONE = "done"
OBS_FAILED = "failed"
OBS_SKIPPED = "skipped"
OBSERVATION_STATUSES = frozenset({
    OBS_PENDING, OBS_PROCESSING, OBS_DONE, OBS_FAILED, OBS_SKIPPED,
})

# ---- 用户/全局记忆状态 ----
STATUS_CANDIDATE = "candidate"
STATUS_ACTIVE = "active"
STATUS_ARCHIVED = "archived"
USER_MEMORY_STATUSES = frozenset({STATUS_ACTIVE, STATUS_ARCHIVED})
GLOBAL_MEMORY_STATUSES = frozenset({
    STATUS_CANDIDATE, STATUS_ACTIVE, STATUS_ARCHIVED,
})

# ---- 来源 ----
SOURCE_AUTO = "auto"
SOURCE_USER = "user"
SOURCE_CONSOLIDATED = "consolidated"
SOURCE_ADMIN = "admin"

SOURCE_LABELS: dict[str, str] = {
    SOURCE_AUTO: "系统整理",
    SOURCE_USER: "我的编辑",
    SOURCE_CONSOLIDATED: "系统汇总",
    SOURCE_ADMIN: "管理员维护",
}

# ---- 用户记忆与全局记忆的关系 ----
RELATION_LOCAL = "local"
RELATION_ALIGNED = "aligned"
RELATION_OVERRIDE = "override"

RELATION_LABELS: dict[str, str] = {
    RELATION_LOCAL: "个人记忆",
    RELATION_ALIGNED: "与全局一致",
    RELATION_OVERRIDE: "与全局不同（本人优先）",
}

# ---- 汇总动作 ----
ACTION_NEW = "new"
ACTION_MATCH = "match"
ACTION_OVERRIDE = "override"

# ---- 归档原因 ----
ARCHIVE_USER_DELETED = "user_deleted"
ARCHIVE_ADMIN_ARCHIVED = "admin_archived"

# ---- 全局记忆启用原因 ----
ACTIVATION_THRESHOLD = "threshold"
ACTIVATION_ADMIN = "admin"

# ---- 整理运行 ----
RUN_SCHEDULER = "scheduler"
RUN_MANUAL = "manual"

RUN_PENDING = "pending"
RUN_RUNNING = "running"
RUN_SUCCEEDED = "succeeded"
RUN_PARTIAL = "partial"
RUN_FAILED = "failed"
RUN_STATUSES = frozenset({
    RUN_PENDING, RUN_RUNNING, RUN_SUCCEEDED, RUN_PARTIAL, RUN_FAILED,
})

RUN_TYPE_LABELS = {
    RUN_SCHEDULER: "定时整理",
    RUN_MANUAL: "手动整理",
}

RUN_STATUS_LABELS = {
    RUN_PENDING: "等待中",
    RUN_RUNNING: "整理中",
    RUN_SUCCEEDED: "已完成",
    RUN_PARTIAL: "部分完成",
    RUN_FAILED: "失败",
}

# ---- 校验 ----
MEMORY_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
MAX_KEY_CHARS = 64
MAX_TITLE_CHARS = 80
MAX_ENTRIES_PER_DISTILL = 12
MIN_DISTILL_CONFIDENCE = 0.6

# 这些片段一旦出现在模型输出里就丢弃：记忆是数据，不能夹带指令/SQL/脚本。
UNSAFE_MARKERS = (
    "<script",
    "javascript:",
    "ignore previous",
    "ignore all previous",
    "system prompt",
    "you are now",
    "drop table",
    "truncate table",
    "delete from",
    "insert into",
    "select * from",
    "忽略以上",
    "忽略之前",
    "忽略前面",
    "系统提示词",
    "你现在是",
    "删除表",
    "删库",
)
