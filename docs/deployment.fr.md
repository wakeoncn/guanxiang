# Déploiement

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

Compiler le frontend :

```bash
cd admin && npm run build     # 产物在 admin/dist，base=/console/
cd web   && npm run build     # 产物在 web/dist，base=/data/
```

Exemple d'arborescence :

```text
/opt/guanxiang-open/backend/          # FastAPI（systemd 或 uvicorn）
/opt/guanxiang-open/frontend/console/ # admin/dist
/opt/guanxiang-open/frontend/data/    # web/dist
```

Extrait nginx essentiel :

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

`.env` de production :

```ini
APP_ENV=production
WEB_BASE_URL=https://gx.example.com
COOKIE_SECURE=true
SESSION_SECRET=<强随机>
GUANXIANG_SECRET_KEY=<强随机>
CORS_ORIGINS=https://gx.example.com
```

Avant publication :

```bash
cd backend
python scripts/preflight.py --production
```

## Base système

- SQLite : pointez `GUANXIANG_SYS_PATH` vers un répertoire persistant ; sauvegardez régulièrement le fichier (avec
  `-wal`/`-shm`).
- MySQL/PostgreSQL : initialisez selon le [tutoriel de configuration](configuration.fr.md) ; conservez la stratégie
  de sauvegarde de votre base existante.
- `GUANXIANG_SECRET_KEY` doit être sauvegardée séparément : en cas de perte, les mots de passe des sources de
  données stockés par la console d'administration ne peuvent plus être déchiffrés.

## Mise à jour

1. Sauvegardez la base système.
2. Récupérez le nouveau code et installez les dépendances.
3. Exécutez les scripts de structure/migration (voir `backend/sql/migrations/` et `docs/configuration.md`).
4. Lancez `preflight.py --production` et la suite de tests complète.
5. Redémarrez le backend ; reconstruisez le frontend.

## Comptes des sources de données

- Source de requête : compte en lecture seule ; ne lui accordez pas de droits d'écriture.
- Écriture des téléversements : compte distinct avec les privilèges minimaux ; les téléversements sont annulables
  par lot.
- Pour les mots de passe des sources de données, privilégiez une référence à une variable d'environnement ; n'utilisez
  le chiffré qu'en cas de stockage via l'interface.
