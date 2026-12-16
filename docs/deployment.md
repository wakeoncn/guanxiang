# 部署

> [中文](deployment.md) · [English](deployment.en.md) · [日本語](deployment.ja.md) · [Español](deployment.es.md) · [Français](deployment.fr.md) · [Deutsch](deployment.de.md)

## 本地

```bash
# 后端 8001
cd backend && .venv/Scripts/python -m uvicorn app.main:app --host 127.0.0.1 --port 8001

# 管理端 5174 / 问数端 5175
cd admin && npm run dev
cd web   && npm run dev
```

## 生产（nginx）

构建前端：

```bash
cd admin && npm run build     # 产物在 admin/dist，base=/console/
cd web   && npm run build     # 产物在 web/dist，base=/data/
```

目录示例：

```text
/opt/guanxiang-open/backend/          # FastAPI（systemd 或 uvicorn）
/opt/guanxiang-open/frontend/console/ # admin/dist
/opt/guanxiang-open/frontend/data/    # web/dist
```

nginx 关键片段：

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

生产 `.env`：

```ini
APP_ENV=production
WEB_BASE_URL=https://gx.example.com
COOKIE_SECURE=true
SESSION_SECRET=<强随机>
GUANXIANG_SECRET_KEY=<强随机>
CORS_ORIGINS=https://gx.example.com
```

发布前：

```bash
cd backend
python scripts/preflight.py --production
```

## 系统库

- SQLite：把 `GUANXIANG_SYS_PATH` 指向持久化目录；定期备份文件（连同 `-wal`/`-shm`）。
- MySQL/PostgreSQL：按 [配置教程](configuration.md) 初始化；备份策略沿用现有数据库。
- `GUANXIANG_SECRET_KEY` 必须单独备份：丢失后管理端保存的数据源密码无法解密。

## 升级

1. 备份系统库。
2. 拉取新代码，安装依赖。
3. 执行结构/迁移脚本（见 `backend/sql/migrations/` 与 `docs/configuration.md`）。
4. 跑 `preflight.py --production` 与全量测试。
5. 重启后端；前端重新构建。

## 数据源账号

- 查询源：只读账号；不要授予写权限。
- 上传写库：独立最小权限账号；上传按批次可回滚。
- 数据源密码优先使用环境变量引用；需要界面保存时再使用加密密文。
