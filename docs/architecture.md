# 架构

> [中文](architecture.md) · [English](architecture.en.md) · [日本語](architecture.ja.md) · [Español](architecture.es.md) · [Français](architecture.fr.md) · [Deutsch](architecture.de.md)

## 组件

| 目录 | 职责 |
|---|---|
| `backend/` | FastAPI：分析接口（技能用）、管理接口、Web 问数接口；权限注入、审计、业务记忆 |
| `admin/` | React 管理控制台：数据域/语义层、数据接入、上传与提案审批、权限、账号、密钥、大模型、记忆、审计 |
| `web/` | React 问数端：选择数据域、提问、实时进度、图表、报告、快速查询、业务记忆 |
| `skills/db-analysis/` | 只读分析技能：`dq.py` 调用 4 个冻结端点 |

## 请求链路

```text
浏览器 / AI 技能
   │
   ├─ 管理端 Bearer JWT ──► /api/admin/*
   ├─ Web Cookie JWT ─────► /api/web/*
   └─ X-Api-Key ──────────► /api/analysis/*
                              │
                    ┌─────────▼──────────┐
                    │ 身份与数据域权限    │
                    │ 表/列白名单        │
                    │ SQL AST 校验       │
                    │ 行级权限注入       │
                    │ 只读执行 + 审计    │
                    └─────────┬──────────┘
                              │
                    业务查询源（只读）
```

## 四层防线

1. **身份**：管理端/问数端/技能三套入口；技能 Key 只绑定业务用户，永不携带管理员身份。
2. **白名单**：SQL 只能引用当前域已登记的表与列；未登记即拒绝。
3. **SQL 校验**：单条 SELECT/WITH；禁止写操作、系统库、跨库引用、危险函数；
   解析失败即拒绝。
4. **权限注入**：服务端在最终 SQL 上强制追加行级约束；无身份 → `WHERE 1=0`；
   只收紧、不放大。

## 数据源路由

- 取数只连 `sys_datasource` 登记行。
- 域可绑定独立查询源；未绑定的域回落到 `is_default=1` 的平台源。
- 解析集中在 `app/datasource/routing.py`；库名/方言放在 `contextvars`，并发请求互不影响。
- 驱动：MySQL/MariaDB、PostgreSQL、Oracle、SQL Server、SQLite（只读文件）。

## 身份模型

- 管理端：`sys_admin_user` 用户名 + 口令 → Bearer JWT（`typ=admin`）。
- Web 端：同一账号 + 绑定业务用户 → HttpOnly Cookie JWT（`typ=web`、`aud=web`）。
  `web_user` 角色只能登录 Web 端。
- 技能：管理员签发 API Key（SHA-256 入库，明文仅签发时返回一次）。
- 行级身份：组织树节点 / 本人 / 全量；节点可含全部下级；另可按分类授权。

## AI 与报告

- 大模型只认 `sys_llm_config` 中 `is_default=1` 的一行；密钥只存环境变量名。
- AI 元数据/上传识别结果是提案，管理员审批后才写入语义层。
- 报告片段按允许清单重建，CSP nonce，前端用 `sandbox="allow-scripts"` iframe；
  数字与图表只从查询结果行派生。

## 业务记忆

提问/纠正 → 观察表 → 定时提炼为用户级记忆 → 同域多用户支持后汇总为全局记忆。
记忆只进入提示词，不写语义层、不参与表白名单、不注入权限、不拼 SQL。
