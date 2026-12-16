"""管理端导航规格与能力清单（G2，约束 13）。

唯一事实源：前端按 `nav_for(role)` 渲染侧栏，后端按 `CAPABILITY_ROLES` 判定接口。
两边读同一份定义，「页面上看得见、点进去 403」这种割裂才不会成为常态。

注意：导航过滤只是体验，**不是权限边界**——每个接口仍必须自带
`require_roles(...)`（见 app.authz），前端藏起来不等于服务端放行。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.authz import (
    ADMIN_ROLES,
    APPROVAL_ROLES,
    DOMAIN_ROLES,
    INGEST_ROLES,
    ROLE_BUSINESS_ADMIN,
    ROLE_DATA_ADMIN,
    ROLE_SYSTEM_ADMIN,
    ROLE_WEB_USER,
)

# 角色规格：(角色, 中文名, 权限范围提示)。顺序即管理端下拉顺序（从高到低）。
# 中文名与「权限范围」都只有这一份来源——账号管理页的下拉与提示由接口下发，
# 前端不另抄一套，否则加一个角色时总有一处漏掉。
ROLE_SPECS: tuple[tuple[str, str, str], ...] = (
    (ROLE_SYSTEM_ADMIN, "系统管理员", "全权：含管理员账号与密钥导出（范围留空）"),
    (ROLE_BUSINESS_ADMIN, "业务管理员", "可审批的组织节点 / 分类"),
    (ROLE_DATA_ADMIN, "数据管理员", "可上传的目标表"),
    (ROLE_WEB_USER, "问数用户", "仅登录问数端，无后台权限"),
)

ROLE_NAMES = {role: label for role, label, _hint in ROLE_SPECS}


def role_specs() -> list[dict]:
    """角色下拉选项（角色键 + 中文名 + 权限范围提示）。"""
    return [
        {"role": role, "label": label, "scope_hint": hint}
        for role, label, hint in ROLE_SPECS
    ]

# 动作级能力 → 允许角色（接口侧以 app.authz.require_roles 落地，这里是导航与前端开关）
CAPABILITY_ROLES: dict[str, tuple[str, ...]] = {
    "domain.edit": DOMAIN_ROLES,
    "upload.confirm": INGEST_ROLES,
    "datasource.manage": INGEST_ROLES,
    "meta.job.run": INGEST_ROLES,
    "meta.proposal.approve": APPROVAL_ROLES,
    "perm.edit": APPROVAL_ROLES,
    "perm.preview": APPROVAL_ROLES,
    "user.edit": APPROVAL_ROLES,
    "apply.approve": APPROVAL_ROLES,
    "apikey.issue": APPROVAL_ROLES,
    # 大模型驱动的是数据接入（上传识别 / 元数据提取），与数据源同一档权限
    "llm.manage": INGEST_ROLES,
    # 业务记忆由管理员修正与清理，与审批/权限同一档
    "memory.manage": APPROVAL_ROLES,
    # 审计导出会带出大量业务明细，只给系统管理员
    "audit.export": (ROLE_SYSTEM_ADMIN,),
    "account.manage": (ROLE_SYSTEM_ADMIN,),
}


@dataclass(frozen=True)
class NavItem:
    key: str
    label: str
    group: str
    roles: tuple[str, ...]
    # 该页面上可用的动作（名称需在 CAPABILITY_ROLES 中声明）
    capabilities: tuple[str, ...] = ()


# 顺序即侧栏渲染顺序（总览 → 数据管理 → 权限与用户 → 安全与审计 → 自助查询）
NAV_ITEMS: tuple[NavItem, ...] = (
    NavItem("dashboard", "工作台", "总览", tuple(sorted(ADMIN_ROLES))),
    NavItem("domains", "数据域与语义层", "数据管理", DOMAIN_ROLES,
            ("domain.edit",)),
    # 数据接入页对三种管理员都开放：数据管理员跑提取任务，
    # 业务/系统管理员在页内做提案审批（页内动作再按 capability 控制）
    NavItem("onboarding", "数据接入", "数据管理", tuple(sorted(ADMIN_ROLES)),
            ("datasource.manage", "meta.job.run", "meta.proposal.approve")),
    NavItem("uploads", "数据上传", "数据管理", INGEST_ROLES, ("upload.confirm",)),
    NavItem("memory", "业务记忆", "数据管理", APPROVAL_ROLES, ("memory.manage",)),
    NavItem("perm", "权限规则", "权限与用户", APPROVAL_ROLES,
            ("perm.edit", "perm.preview")),
    NavItem("users", "用户与组织", "权限与用户", APPROVAL_ROLES, ("user.edit",)),
    NavItem("approvals", "审批中心", "权限与用户", APPROVAL_ROLES,
            ("apply.approve",)),
    NavItem("apikeys", "API 密钥", "安全与审计", APPROVAL_ROLES, ("apikey.issue",)),
    # 大模型：可配多个、全局只启用一个。和 API 密钥一样属于「凭据类」配置，
    # 但使用者是数据接入，因此对数据管理员开放。
    NavItem("llm", "大模型", "安全与审计", INGEST_ROLES, ("llm.manage",)),
    NavItem("audit", "审计日志", "安全与审计", APPROVAL_ROLES, ("audit.export",)),
    NavItem("accounts", "管理员账号", "安全与审计", (ROLE_SYSTEM_ADMIN,),
            ("account.manage",)),
    # 数据查询（自助查询）：勾维度看数据，不写 SQL。三种管理员都开放——它只读，
    # 且行级权限照样由服务端按「当前账号绑定的业务用户」注入（无绑定则查不了）。
    NavItem("selfquery", "数据查询", "自助查询", tuple(sorted(ADMIN_ROLES))),
)


def role_name(role: str | None) -> str:
    """角色中文名（未知角色回显原值，便于排查脏数据）。"""
    return ROLE_NAMES.get(role or "", role or "")


def capabilities_for(role: str | None) -> list[str]:
    """该角色的全部动作能力（按名称排序，便于前端稳定渲染与快照测试）。"""
    return sorted(
        name for name, roles in CAPABILITY_ROLES.items() if role in roles
    )


def nav_for(role: str | None) -> list[dict]:
    """该角色可见的导航项（页内动作按角色二次过滤），未知/停用角色 → 空列表。"""
    if role not in ADMIN_ROLES:
        return []
    return [
        {
            "key": item.key,
            "label": item.label,
            "group": item.group,
            "capabilities": [
                name for name in item.capabilities if role in CAPABILITY_ROLES[name]
            ],
        }
        for item in NAV_ITEMS
        if role in item.roles
    ]
