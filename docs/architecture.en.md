# Architecture

> [中文](architecture.md) · [English](architecture.en.md) · [日本語](architecture.ja.md) · [Español](architecture.es.md) · [Français](architecture.fr.md) · [Deutsch](architecture.de.md)

## Components

| Directory | Responsibility |
|---|---|
| `backend/` | FastAPI: analysis API (for skills), admin API, Web data Q&A API; permission injection, audit, business memory |
| `admin/` | React admin console: data domains/semantic layer, data onboarding, uploads and proposal approval, permissions, accounts, keys, LLM, memory, audit |
| `web/` | React data Q&A portal: select a data domain, ask questions, live progress, charts, reports, quick query, business memory |
| `skills/db-analysis/` | Read-only analysis skill: `dq.py` calls 4 frozen endpoints |

## Request flow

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

## Four defense layers

1. **Identity**: three entry points — admin console / data Q&A portal / skill; skill
   keys are bound only to business users and never carry an administrator identity.
2. **Allowlist**: SQL may reference only tables and columns registered in the current
   domain; anything unregistered is rejected.
3. **SQL validation**: a single SELECT/WITH; write operations, system databases,
   cross-database references, and dangerous functions are forbidden; parse failures are
   rejected.
4. **Permission injection**: the server forcibly appends row-level constraints to the
   final SQL; no identity → `WHERE 1=0`; only tighten, never widen.

## Data source routing

- Queries connect only to rows registered in `sys_datasource`.
- A data domain can bind its own query source; unbound domains fall back to the platform
  source with `is_default=1`.
- Resolution is centralized in `app/datasource/routing.py`; database name/dialect are
  stored in `contextvars`, so concurrent requests do not affect each other.
- Drivers: MySQL/MariaDB, PostgreSQL, Oracle, SQL Server, SQLite (read-only file).

## Identity model

- Admin console: `sys_admin_user` username + password → Bearer JWT (`typ=admin`).
- Web portal: the same account + a bound business user → HttpOnly Cookie JWT (`typ=web`,
  `aud=web`). The `web_user` role can only sign in to the Web portal.
- Skill: an administrator issues an API key (SHA-256 stored; plaintext returned only
  once at issuance).
- Row-level identity: organization tree node / self / all; a node can include all
  descendants; category grants are also supported.

## AI and reports

- The LLM uses only the row with `is_default=1` in `sys_llm_config`; keys are stored only
  as environment variable names.
- AI metadata/upload recognition results are proposals and are written to the semantic
  layer only after administrator approval.
- Report fragments are rebuilt from an allowlist, use a CSP nonce, and render in a
  frontend iframe with `sandbox="allow-scripts"`; numbers and charts are derived only
  from query result rows.

## Business memory

Question/correction → observation table → scheduled refinement into user-level memory →
after support from multiple users in the same domain, aggregated into global memory.
Memory only enters prompts; it is not written to the semantic layer, does not participate
in table allowlists, is not injected into permissions, and is not concatenated into SQL.
