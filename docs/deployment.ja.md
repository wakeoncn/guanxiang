# デプロイ

> [中文](deployment.md) · [English](deployment.en.md) · [日本語](deployment.ja.md) · [Español](deployment.es.md) · [Français](deployment.fr.md) · [Deutsch](deployment.de.md)

## ローカル

```bash
# 后端 8001
cd backend && .venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8001

# 管理端 5174 / 问数端 5175
cd admin && npm run dev
cd web   && npm run dev
```

## 本番（nginx）

フロントエンドをビルド：

```bash
cd admin && npm run build     # 产物在 admin/dist，base=/console/
cd web   && npm run build     # 产物在 web/dist，base=/data/
```

ディレクトリ例：

```text
/opt/guanxiang-open/backend/          # FastAPI（systemd 或 uvicorn）
/opt/guanxiang-open/frontend/console/ # admin/dist
/opt/guanxiang-open/frontend/data/    # web/dist
```

nginx の主要な設定断片：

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

本番用 `.env`：

```ini
APP_ENV=production
WEB_BASE_URL=https://gx.example.com
COOKIE_SECURE=true
SESSION_SECRET=<强随机>
GUANXIANG_SECRET_KEY=<强随机>
CORS_ORIGINS=https://gx.example.com
```

リリース前：

```bash
cd backend
python scripts/preflight.py --production
```

## システムデータベース

- SQLite：`GUANXIANG_SYS_PATH` を永続化ディレクトリに向け、ファイル（`-wal`／`-shm` を含む）を定期的にバックアップします。
- MySQL/PostgreSQL：[設定ガイド](configuration.ja.md)に従って初期化し、バックアップ方針は既存のデータベースに従います。
- `GUANXIANG_SECRET_KEY` は必ず別途バックアップしてください。紛失すると、管理コンソールで保存したデータソースのパスワードを復号できなくなります。

## アップグレード

1. システムデータベースをバックアップします。
2. 新しいコードを取得し、依存関係をインストールします。
3. 構造／マイグレーションスクリプトを実行します（`backend/sql/migrations/` と `docs/configuration.md` を参照）。
4. `preflight.py --production` と全テストを実行します。
5. バックエンドを再起動し、フロントエンドを再ビルドします。

## データソースアカウント

- クエリソース：読み取り専用アカウント。書き込み権限は付与しないでください。
- アップロード書き込み：独立した最小権限アカウント。アップロードはバッチ単位でロールバックできます。
- データソースのパスワードは環境変数参照を優先し、画面への保存が必要な場合にのみ暗号文を使用してください。
