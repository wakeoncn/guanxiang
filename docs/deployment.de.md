# Bereitstellung

> [中文](deployment.md) · [English](deployment.en.md) · [日本語](deployment.ja.md) · [Español](deployment.es.md) · [Français](deployment.fr.md) · [Deutsch](deployment.de.md)

## Lokal

```bash
# 后端 8001
cd backend && .venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8001

# 管理端 5174 / 问数端 5175
cd admin && npm run dev
cd web   && npm run dev
```

## Produktion (nginx)

Frontend bauen:

```bash
cd admin && npm run build     # 产物在 admin/dist，base=/console/
cd web   && npm run build     # 产物在 web/dist，base=/data/
```

Verzeichnisbeispiel:

```text
/opt/guanxiang-open/backend/          # FastAPI（systemd 或 uvicorn）
/opt/guanxiang-open/frontend/console/ # admin/dist
/opt/guanxiang-open/frontend/data/    # web/dist
```

Wichtiger nginx-Ausschnitt:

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

Produktions-`.env`:

```ini
APP_ENV=production
WEB_BASE_URL=https://gx.example.com
COOKIE_SECURE=true
SESSION_SECRET=<强随机>
GUANXIANG_SECRET_KEY=<强随机>
CORS_ORIGINS=https://gx.example.com
```

Vor der Veröffentlichung:

```bash
cd backend
python scripts/preflight.py --production
```

## Systemdatenbank

- SQLite: `GUANXIANG_SYS_PATH` auf ein persistentes Verzeichnis setzen; die Datei
  regelmäßig sichern (einschließlich `-wal`/`-shm`).
- MySQL/PostgreSQL: gemäß [Konfiguration](configuration.de.md) initialisieren; die
  vorhandene Sicherungsstrategie der Datenbank beibehalten.
- `GUANXIANG_SECRET_KEY` muss separat gesichert werden: Nach Verlust können die in der
  Administrationskonsole gespeicherten Datenquellenpasswörter nicht mehr entschlüsselt
  werden.

## Aktualisierung

1. Systemdatenbank sichern.
2. Neuen Code abrufen und Abhängigkeiten installieren.
3. Struktur-/Migrationsskripte ausführen (siehe `backend/sql/migrations/` und
   `docs/configuration.md`).
4. `preflight.py --production` und die vollständigen Tests ausführen.
5. Backend neu starten; Frontend neu bauen.

## Datenquellenkonten

- Abfragequelle: schreibgeschütztes Konto; keine Schreibrechte vergeben.
- Upload-Schreibvorgänge: separates Konto mit minimalen Rechten; Uploads können
  batchweise zurückgerollt werden.
- Für Datenquellenpasswörter vorzugsweise Umgebungsvariablenreferenzen verwenden; nur wenn
  eine Speicherung in der Oberfläche erforderlich ist, verschlüsselte Geheimtexte einsetzen.
