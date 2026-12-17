# Configuration guide

> [中文](configuration.md) · [English](configuration.en.md) · [日本語](configuration.ja.md) · [Español](configuration.es.md) · [Français](configuration.fr.md) · [Deutsch](configuration.de.md)

This guide follows the order "system database → data source → LLM → accounts →
permissions → ads → production". All secrets are passed only through environment
variables or saved encrypted by the admin console, and are never written to source code,
logs, or API responses.

## 1. System database

The system database `guanxiang_sys` stores metadata, permissions, sessions, audits,
business memory, and Web tasks.

| Driver | Notes |
|---|---|
| `sqlite` (default) | Single file; suitable for local/small-scale use. In production, put it in a persistent directory and back it up regularly. |
| `mysql` | Requires full connection information; create the schema with `scripts/apply_base_schema.py` + `scripts/apply_migrations.py`. |
| `postgresql` | Requires host/user/db/password; create the schema with `scripts/init_system_db.py --driver postgresql`. |

Initialize (empty SQLite database):

```bash
cd backend
python scripts/init_system_db.py --driver sqlite --source none
```

Key entries in `backend/.env`:

```ini
GUANXIANG_SYS_DRIVER=sqlite
GUANXIANG_SYS_PATH=            # 空=backend/dev/guanxiang_sys.sqlite
SESSION_SECRET=<随机串>
GUANXIANG_SECRET_KEY=<随机串>
```

## 2. Business data sources

At runtime the platform connects only to query sources registered under "Data
onboarding"; it **never** falls back to legacy connection variables in `.env`.

Supported:

| Driver | Purpose | Notes |
|---|---|---|
| MySQL / MariaDB | Remote read-only | Read-only account recommended |
| PostgreSQL | Remote read-only | `sslmode` configurable |
| Oracle | Remote read-only | thin mode |
| SQL Server | Remote read-only | pymssql |
| SQLite | Local read-only file | `mode=ro`, uploads not supported |

Steps:

1. Admin console → "Data onboarding" → New.
2. Enter host/port/user/database name; choose one of two password options:
   - **Environment variable reference**: enter a `secret_ref` (such as
     `DS_SALES_PASSWORD`) and set a variable with the same name in `.env`;
   - **Admin console encryption**: enter the password directly; the server encrypts it
     with `GUANXIANG_SECRET_KEY` using AES-256-GCM before storing it.
3. Test connection → save → bind a data domain (it can be set as the platform default
   source).
4. Each domain can bind its own query source; unbound domains fall back to the platform
   source with `is_default=1`.

## 3. LLM

Admin console → "Security & Audit → LLM":

- Multiple configurations can be registered, but only one is enabled globally.
- Provider: `openai` (OpenAI-compatible) or `anthropic` (Messages).
- Keys are stored only as environment variable names, `LLM_<CODE>_API_KEY` by default.
- Test the connection before enabling; if nothing is enabled or the key is missing, the
  call fails explicitly instead of falling back silently.

## 4. Accounts and login

### Admin console

`sys_admin_user` uses a username + password (PBKDF2-SHA256). Roles:

| Role | Capabilities |
|---|---|
| `system_admin` | Full control, including administrator accounts and audit export |
| `business_admin` | Data domains/semantic layer/approvals/permissions/audit |
| `data_admin` | Data onboarding/uploads/metadata proposal execution |
| `web_user` | **Can only sign in to the data Q&A portal**, no console permissions |

Create an account:

```bash
cd backend
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

### Web data Q&A portal

Web login reuses administrator accounts but requires a bound business user:

- `sys_admin_user.user_id` points to an active `sys_user`; or
- `sys_admin_user.phone` matches exactly one active `sys_user.phone`.

The issued credential is an HttpOnly Cookie with `typ=web` and `aud=web`; it carries no
administrator identity and cannot call admin APIs. A `web_user` account cannot sign in to
the admin console.

## 5. Organization tree and row-level permissions

### Organization tree

`sys_org_node` is an arbitrary-depth tree:

- `org_id`: node business key
- `parent_id`: parent node
- `level`: depth (1..N)
- `node_type`: 1=organization, 2=position, 3=person
- `hierarchy_path`: materialized path

After adding or moving nodes, rebuild the closure:

```bash
cd backend
python scripts/rebuild_org_closure.py
```

`sys_org_closure` is used to expand "node + all descendants"; with
`include_descendants=0`, only the node itself matches.

### Identity

`sys_user_org_role`:

- `scope_type=all`: all data
- `scope_type=node` + `node_id`: organization node (`include_descendants` controls
  whether descendants are included)
- `scope_type=self`: the user (by name + phone number)

### Row-level scope table `dim_scope_month`

In the business data source, used to map "business entity × year-month" to an
organization/owner/category:

```sql
CREATE TABLE dim_scope_month (
  entity_name   VARCHAR(200) NOT NULL,  -- 业务对象/客户名称
  owner_name    VARCHAR(100) NULL,      -- 负责人姓名
  owner_phone   VARCHAR(32)  NULL,      -- 负责人手机号
  category      VARCHAR(100) NULL,      -- 分类
  org_node_id   VARCHAR(64)  NULL,      -- 对应 sys_org_node.org_id
  year          SMALLINT NOT NULL,
  month         TINYINT NOT NULL
);
CREATE INDEX idx_scope_ym ON dim_scope_month (year, month, org_node_id);
```

If your business table uses different column names, override them in `.env`:

```ini
PERMISSION_SCOPE_TABLE=dim_scope_month
PERMISSION_SCOPE_COLUMN=entity_name
PERMISSION_SCOPE_RESOLVE_COLUMN=entity_name
PERMISSION_ORG_NODE_COLUMN=org_node_id
PERMISSION_OWNER_NAME_COLUMN=owner_name
PERMISSION_OWNER_PHONE_COLUMN=owner_phone
PERMISSION_CATEGORY_COLUMN=category
```

If you do not use row-level permissions, set the identity dimension to not tighten
(`governed=0`), or configure data domain permissions only.

## 6. Ads and copyright

Footer ads come from `https://www.wakeon.cn/ads.json` by default. The backend
`/api/public/sponsor` fetches, validates, caches, and falls back; the browser never
accesses the external domain directly, avoiding CORS/CSP/mixed-content issues.

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

Disable ads with `SPONSOR_ENABLED=false` (the copyright line still shows). For the
contract, see [sponsor-api.en.md](sponsor-api.en.md).

## 7. Production configuration

```ini
APP_ENV=production
SESSION_SECRET=<强随机>
COOKIE_SECURE=true
WEB_BASE_URL=https://your.domain
CORS_ORIGINS=https://your.domain
```

Before release:

```bash
cd backend
python scripts/preflight.py --production
```

Exit code 1 means there are blocking issues; do not go live. Production recommendations:

- Terminate TLS at the reverse proxy; use https for `WEB_BASE_URL`.
- Mount the admin console build at `/console/` and the data Q&A portal at `/data/`.
- Back up the system database regularly; back up `GUANXIANG_SECRET_KEY` separately.
- Use read-only accounts for data sources; use a separate least-privilege account for
  upload writes.
