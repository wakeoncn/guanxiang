# Deployment

> [中文](deployment.md) · [English](deployment.en.md) · [日本語](deployment.ja.md) · [Español](deployment.es.md) · [Français](deployment.fr.md) · [Deutsch](deployment.de.md)

## Local

```bash
# 后端 8001
cd backend && .venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8001

# 管理端 5174 / 问数端 5175
cd admin && npm run dev
cd web   && npm run dev
```

## Production (nginx)

Build the frontends:

```bash
cd admin && npm run build     # 产物在 admin/dist，base=/console/
cd web   && npm run build     # 产物在 web/dist，base=/data/
```

Directory example:

```text
/opt/guanxiang-open/backend/          # FastAPI（systemd 或 uvicorn）
/opt/guanxiang-open/frontend/console/ # admin/dist
/opt/guanxiang-open/frontend/data/    # web/dist
```

Key nginx snippet:

```nginx
server {
    listen 443 ssl;
    server_name gx.example.com;

    location /api/ {
        proxy_pass http://127.0.0.1:8001;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Real-IP $remote_addr;
    }
    location = /healthz { proxy_pass http://127.0.0.1:8001/healthz; }

    location = /console { return 302 /console/; }
    location /console/ {
        root /opt/guanxiang-open/frontend;
        try_files $uri $uri/ /console/index.html;
    }
    location = /data { return 302 /data/; }
    location /data/ {
        root /opt/guanxiang-open/frontend;
        try_files $uri $uri/ /data/index.html;
    }

    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options DENY always;
    add_header Referrer-Policy strict-origin-when-cross-origin always;
}
```

Production `.env`:

```ini
APP_ENV=production
WEB_BASE_URL=https://gx.example.com
COOKIE_SECURE=true
SESSION_SECRET=<强随机>
GUANXIANG_SECRET_KEY=<强随机>
CORS_ORIGINS=https://gx.example.com
```

Before release:

```bash
cd backend
python scripts/preflight.py --production
```

## System database

- SQLite: point `GUANXIANG_SYS_PATH` to a persistent directory; back up the file
  regularly (along with `-wal`/`-shm`).
- MySQL/PostgreSQL: initialize as described in the [configuration guide](configuration.en.md);
  follow your existing database backup policy.
- `GUANXIANG_SECRET_KEY` must be backed up separately: if it is lost, data source
  passwords saved in the admin console cannot be decrypted.

## Upgrades

1. Back up the system database.
2. Pull the new code and install dependencies.
3. Run the schema/migration scripts (see `backend/sql/migrations/` and
   `docs/configuration.md`).
4. Run `preflight.py --production` and the full test suite.
5. Restart the backend; rebuild the frontends.

## Data source accounts

- Query source: a read-only account; do not grant write permissions.
- Upload writes: a separate least-privilege account; uploads can be rolled back by batch.
- Prefer environment variable references for data source passwords; use encrypted
  ciphertext only when they must be saved through the UI.
