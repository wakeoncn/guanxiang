# GuanXiang Open

> [中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md)

> 主仓库 / Repository: [GitHub](https://github.com/wakeoncn/guanxiang) · Gitee 镜像 / Mirror: [gitee.com/wakeon/guanxiang](https://gitee.com/wakeon/guanxiang) · 文档 / Docs: [www.wakeon.cn/docs](https://www.wakeon.cn/docs/)

**Ask your data in one sentence and get an analysis report you can forward as-is.**

GuanXiang is a self-hostable enterprise AI data-Q&A platform: connect your existing
database, ask questions in natural language, and automatically generate KPIs, charts,
and forwardable reports. All queries are read-only, permissions are injected
server-side, and the entire process is auditable.

[中文](README.md) · [Getting started](docs/getting-started.en.md) ·
[Configuration guide](docs/configuration.en.md) ·
[8 data domain showcase](docs/demo-showcase.en.md) ·
[Commercial edition / live demo](https://www.wakeon.cn/)

![Web data Q&A portal home](docs/assets/screens/web-home.en.webp)

## Highlights

- **Natural-language data Q&A**: select a data domain and ask directly; the platform
  generates read-only SQL, executes it, and summarizes the conclusions.
- **Reports and charts**: analysis results automatically produce charts and
  forwardable reports; report fragments are sanitized against an allowlist and
  rendered in a `sandbox="allow-scripts"` iframe, and numbers are derived only from
  query results.
- **Any database**: MySQL/MariaDB, PostgreSQL, Oracle, SQL Server; SQLite supports
  read-only demo/file queries. Data sources are registered under "Data onboarding" in
  the admin console, and passwords are never stored in plaintext.
- **Semantic layer and permissions**: four defense layers — table/column allowlist,
  SQL AST validation, row-level permission injection, and full audit; the organization
  tree supports arbitrary depth, identities are "organization node / self / all", and
  category grants are also supported.
- **Admin console**: data domains, semantic layer, AI proposal approval, users and
  organization, permission rules, API keys, LLM configuration, business memory, and
  audit log.
- **Read-only analysis skill**: `skills/db-analysis` provides a minimal loop for AI
  assistants to call the analysis API through `dq.py` (keys never enter the
  conversation or the code).
- **Commercial edition entry**: the footer links to the wakeon.cn commercial edition
  and implementation services.

> The open-source edition **does not include** third-party SSO, nor the 8 private demo
> databases. Screenshots and descriptions of the 8 data domains are in
> [docs/demo-showcase.en.md](docs/demo-showcase.en.md); for the full demo environment
> and implementation services, see [wakeon.cn](https://www.wakeon.cn/).

## Architecture

```text
┌──────────────────────────┐      ┌──────────────────────────┐
│ web/  React 问数端 5175   │      │ admin/ React 管理端 5174  │
└────────────┬─────────────┘      └────────────┬─────────────┘
             │ /api/web/*                       │ /api/admin/*
             └───────────────┬──────────────────┘
                             ▼
                ┌────────────────────────────┐
                │ backend/ FastAPI 8001      │
                │ 分析接口 / 管理接口 / Web   │
                │ 四层防线 + 审计 + 业务记忆  │
                └───────┬───────────┬────────┘
                        │           │
              ┌─────────▼───┐   ┌───▼──────────────┐
              │ 系统库       │   │ 业务查询源（只读）│
              │ SQLite/MySQL │   │ MySQL/PG/Oracle/ │
              │ /PostgreSQL  │   │ SQL Server/SQLite│
              └─────────────┘   └──────────────────┘
```

- **Two identity planes, two entry points**: the admin console uses Bearer JWT; the
  Web data Q&A portal uses an HttpOnly Cookie JWT (`typ=web`, `aud=web`). Neither
  grants the other.
- **Web login reuses administrator accounts**: the account must be bound to a business
  user (`sys_admin_user.user_id` or the same phone number matching `sys_user`). The
  `web_user` role can only sign in to the data Q&A portal, not the admin console.
- **Permissions are injected only server-side**: no identity → `WHERE 1=0`; row-level
  permissions are generated from organization node/self/all and category rules, and
  caller SQL is never trusted.
- **AI output is a proposal**: AI metadata and upload recognition results do not take
  effect until an administrator approves them.

## Quick start

Prerequisites: Python 3.11+, Node.js 20+.

```bash
# 1. 后端
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 生成并填入 SESSION_SECRET / GUANXIANG_SECRET_KEY：
python -c "import secrets; print(secrets.token_hex(32))"

# 2. 初始化系统库（默认 SQLite，从空结构开始）
python scripts/init_system_db.py --driver sqlite --source none

# 3. 建第一个管理员（--full-access 同时创建业务身份；口令不回显）
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access

# 4. 启动后端
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Open separate terminal windows:

```bash
cd admin && npm install && npm run dev   # http://127.0.0.1:5174
cd web   && npm install && npm run dev   # http://127.0.0.1:5175
```

Sign in to the admin console with `admin` and the password from the previous step. Use
the same account for the Web portal (the business identity is already bound). To create
a separate data-Q&A user:

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

## First configuration

1. **Data onboarding**: register MySQL/PostgreSQL/Oracle/SQL Server or a SQLite
   read-only file under "Data onboarding" in the admin console; after saving, test the
   connection and bind a data domain. The password can use an environment variable
   `secret_ref`, or be stored encrypted in the console (requires
   `GUANXIANG_SECRET_KEY`).
2. **Semantic layer**: maintain table/column metadata and metric definitions under
   "Data domains & semantic layer"; AI extraction results first go to the "Approval
   center" and take effect after approval.
3. **LLM**: register an OpenAI-compatible or Anthropic Messages endpoint under
   "Security & Audit → LLM"; the key is stored only as the environment variable name
   `LLM_<CODE>_API_KEY`.
4. **Permissions**: configure user scope by organization node/self/all under
   "Permission rules"; if row-level permissions are needed, prepare a `dim_scope_month`
   table (schema in the [configuration guide](docs/configuration.en.md)).
5. **Data Q&A**: in the Web portal, select a data domain → ask a question → view the
   charts/report → follow up or forward.

Detailed documentation: [Configuration guide](docs/configuration.en.md) ·
[Getting started from scratch](docs/getting-started.en.md).

## 8 data domain showcase

The screenshots come from the commercial demo environment; all data is simulated and
used only to demonstrate analysis methods. The demo databases are not distributed with
the open-source edition.

| # | Data domain | Description |
|---|---|---|
| 01 | E-commerce performance | GMV, orders, average order value, platform mix, repeat purchase, and category/brand concentration |
| 02 | Supply chain | Purchasing, supplier concentration, inventory/DSI, dead stock, stockouts, and fulfillment |
| 03 | Sales performance | Organization/team attainment, customer segmentation, lead funnel, visits, and closed deals |
| 04 | Manufacturing | Output, OEE, yield, downtime, maintenance, and material cost |
| 05 | Marketing & brand | Spend ROI, brand share, SOV, competitor pricing, and campaign efficiency |
| 06 | Work efficiency | Approval duration, process bottlenecks, on-time tasks, labor cost, and attrition |
| 07 | Finance & collections | Aging, overdue, DSO, gross-margin attribution, expenses, and cash flow |
| 08 | Channels & stores | Store output/sales per square meter, openings/closures, sell-through, promotions, and channel conflict |

**Full screenshots and per-domain descriptions: [docs/demo-showcase.en.md](docs/demo-showcase.en.md)**.
For the full 8-domain demo databases, private deployment, and implementation support,
visit [wakeon.cn](https://www.wakeon.cn/).

![Admin dashboard](docs/assets/screens/admin-dashboard.en.webp)

## Security model (summary)

- Query sources are read-only; SQL must pass AST validation and the table/column allowlist.
- Row-level permissions are enforced server-side; no valid identity → `WHERE 1=0`.
- Reports are untrusted content: allowlist sanitization + CSP nonce + sandboxed iframe.
- Secrets never enter the frontend, repository, logs, export files, or API responses;
  data source passwords can be stored encrypted.
- Error responses uniformly carry a Chinese `detail`, `error_code`, and `request_id` for
  traceability.
- For how to report security issues, see [SECURITY.md](SECURITY.md).


## Development and verification

```bash

# Build check
cd admin && npm run build
cd web   && npm run build

# 发布前配置体检（退出码 1 = 有阻断项）
cd backend && .venv/Scripts/python scripts/preflight.py --production
```

Contributing: [CONTRIBUTING.md](CONTRIBUTING.md). Documentation index: [docs/README.md](docs/README.md).

## License

[GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0). You are free to use,
modify, and self-host the software; if you provide a modified version as a network
service, you must provide the corresponding source code under the license. The software
is free; implementation services such as installation and deployment, data onboarding,
semantic modeling, permission configuration, and ongoing support are available on demand
([wakeon.cn](https://www.wakeon.cn/)).

Copyright (C) 2026 GuanXiang (wakeon.cn).
