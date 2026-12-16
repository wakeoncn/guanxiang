# Despliegue

> [中文](deployment.md) · [English](deployment.en.md) · [日本語](deployment.ja.md) · [Español](deployment.es.md) · [Français](deployment.fr.md) · [Deutsch](deployment.de.md)

## Local

```bash
# 后端 8001
cd backend && .venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8001

# 管理端 5174 / 问数端 5175
cd admin && npm run dev
cd web   && npm run dev
```

## Producción (nginx)

Compile el frontend:

```bash
cd admin && npm run build     # 产物在 admin/dist，base=/console/
cd web   && npm run build     # 产物在 web/dist，base=/data/
```

Ejemplo de directorios:

```text
/opt/guanxiang-open/backend/          # FastAPI（systemd 或 uvicorn）
/opt/guanxiang-open/frontend/console/ # admin/dist
/opt/guanxiang-open/frontend/data/    # web/dist
```

Fragmento clave de nginx:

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

`.env` de producción:

```ini
APP_ENV=production
WEB_BASE_URL=https://gx.example.com
COOKIE_SECURE=true
SESSION_SECRET=<强随机>
GUANXIANG_SECRET_KEY=<强随机>
CORS_ORIGINS=https://gx.example.com
```

Antes de publicar:

```bash
cd backend
python scripts/preflight.py --production
```

## Base de datos del sistema

- SQLite: apunte `GUANXIANG_SYS_PATH` a un directorio persistente; haga copias de seguridad
  periódicas del archivo (junto con `-wal`/`-shm`).
- MySQL/PostgreSQL: inicialice según la [guía de configuración](configuration.es.md);
  mantenga la estrategia de copias de seguridad de la base de datos existente.
- `GUANXIANG_SECRET_KEY` debe respaldarse por separado: si se pierde, las contraseñas de
  orígenes de datos guardadas en el panel de administración no se podrán descifrar.

## Actualización

1. Haga una copia de seguridad de la base de datos del sistema.
2. Obtenga el nuevo código e instale las dependencias.
3. Ejecute los scripts de estructura/migración (consulte `backend/sql/migrations/` y
   `docs/configuration.md`).
4. Ejecute `preflight.py --production` y la batería completa de pruebas.
5. Reinicie el backend; vuelva a compilar el frontend.

## Cuentas de origen de datos

- Origen de consulta: cuenta de solo lectura; no conceda permisos de escritura.
- Cargas que escriben en la base de datos: cuenta independiente con privilegios mínimos;
  las cargas se pueden revertir por lote.
- Para la contraseña del origen de datos, priorice la referencia a una variable de entorno;
  use el texto cifrado solo cuando necesite guardarla desde la interfaz.
