# Getting started

> [中文](getting-started.md) · [English](getting-started.en.md) · [日本語](getting-started.ja.md) · [Español](getting-started.es.md) · [Français](getting-started.fr.md) · [Deutsch](getting-started.de.md)

This guide covers the shortest path from "empty server → can sign in to the admin
console → can run data Q&A". For production deployment and security hardening, see
[deployment.en.md](deployment.en.md) and [configuration.en.md](configuration.en.md).

## 1. Prerequisites

- Python 3.11+
- Node.js 20+ (required by Vite 7)
- Optional: MySQL / PostgreSQL system database; MySQL / PostgreSQL / Oracle / SQL Server /
  SQLite business query source

## 2. Backend

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Set at least the following in `backend/.env`:

```ini
SESSION_SECRET=<64 位十六进制随机串>
GUANXIANG_SECRET_KEY=<64 位十六进制随机串>
```

Generate:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

Initialize the system database (SQLite by default, starting from an empty schema):

```bash
python scripts/init_system_db.py --driver sqlite --source none
```

Create the first administrator (`--full-access` also creates and binds a business
identity, so the account can sign in to the data Q&A portal):

```bash
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

Start:

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Health check:

```bash
curl http://127.0.0.1:8001/healthz
# {"status":"ok"}
```

## 3. Admin console and data Q&A portal

```bash
# 另开命令行窗口
cd admin && npm install && npm run dev
# http://127.0.0.1:5174

# 再开一个命令行窗口
cd web && npm install && npm run dev
# http://127.0.0.1:5175
```

Sign in to the admin console with `admin` and your password. Use the same account for
the data Q&A portal (`--full-access` has already bound a business identity). For a
separate data-Q&A user:

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`web_user` can only sign in to the data Q&A portal and cannot enter the admin console.

## 4. Connect your first dataset

1. Admin console → "Data onboarding" → New data source.
   - MySQL/PostgreSQL/Oracle/SQL Server: enter a read-only account; the password can be
     the environment variable name `secret_ref`, or saved directly as ciphertext
     (requires `GUANXIANG_SECRET_KEY`).
   - SQLite: enter the absolute path of a local read-only file (the driver opens it with
     `mode=ro`).
2. Test connection → bind a data domain.
3. Maintain table/column metadata and metric definitions under "Data domains & semantic
   layer".
4. Configure organization node/self/all scope for users under "Permission rules"
   (optional, as needed).
5. Select a data domain in the Web portal → ask a question.

## 5. Configure the LLM

Admin console → "Security & Audit → LLM" → New:

- Provider: OpenAI-compatible / Anthropic Messages
- Base URL, model name
- Secret environment variable name (default `LLM_<CODE>_API_KEY`); set the value in
  `backend/.env`
- After saving, click "Test connection", then "Enable"

When no LLM is enabled, upload recognition, semantic extraction, and Web analysis are
unavailable, but the admin console and read-only queries still work.

## 6. Troubleshooting

- **Web login says data-Q&A permission is not enabled**: the account is not bound to a
  business user. Use `create_admin.py --role web_user --full-access`, or set a phone
  number on the admin account that matches `sys_user.phone`.
- **Query returns 503**: no query source is registered, or the query source is disabled /
  its password environment variable is missing. Check "Data onboarding".
- **Reports have no charts**: confirm that the Chart.js assets under
  `backend/app/web_agent/assets/` exist.
- **Port conflicts**: backend 8001, admin console 5174, data Q&A portal 5175; adjust them
  in `.env` and `vite.config.ts`.

Next: [Configuration guide](configuration.en.md) · [8 data domain showcase](demo-showcase.en.md).
