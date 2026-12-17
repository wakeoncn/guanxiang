# 設定ガイド

> [中文](configuration.md) · [English](configuration.en.md) · [日本語](configuration.ja.md) · [Español](configuration.es.md) · [Français](configuration.fr.md) · [Deutsch](configuration.de.md)

本書では「システムデータベース → データソース → 大規模モデル → アカウント → 権限 → 広告 → 本番」の順に説明します。
すべてのキーは環境変数または管理コンソールの暗号化保存を経由するのみで、ソースコード、ログ、API レスポンスには書き込みません。

## 1. システムデータベース

システムデータベース `guanxiang_sys` は、メタデータ、権限、セッション、監査、ビジネスメモリ、Web タスクを保存します。

| ドライバ | 説明 |
|---|---|
| `sqlite`（デフォルト） | 単一ファイル。ローカル／小規模に適しています。本番では永続化ディレクトリに置き、定期的にバックアップしてください。 |
| `mysql` | 完全な接続情報が必要です。構造は `scripts/apply_base_schema.py` + `scripts/apply_migrations.py` で作成します。 |
| `postgresql` | host/user/db/password が必要です。構造は `scripts/init_system_db.py --driver postgresql` で作成します。 |

初期化（SQLite の空データベース）：

```bash
cd backend
python scripts/init_system_db.py --driver sqlite --source none
```

`backend/.env` の主要項目：

```ini
GUANXIANG_SYS_DRIVER=sqlite
GUANXIANG_SYS_PATH=            # 空=backend/dev/guanxiang_sys.sqlite
SESSION_SECRET=<随机串>
GUANXIANG_SECRET_KEY=<随机串>
```

## 2. 業務データソース

実行時は「データ接続」で登録したクエリソースにのみ接続し、`.env` の旧接続変数に**フォールバックしません**。

対応：

| ドライバ | 用途 | 備考 |
|---|---|---|
| MySQL / MariaDB | リモート読み取り専用 | 読み取り専用アカウントを推奨 |
| PostgreSQL | リモート読み取り専用 | `sslmode` を設定可能 |
| Oracle | リモート読み取り専用 | thin mode |
| SQL Server | リモート読み取り専用 | pymssql |
| SQLite | ローカル読み取り専用ファイル | `mode=ro`、アップロード非対応 |

操作：

1. 管理コンソール →「データ接続」→ 新規作成。
2. host/port/user/データベース名を入力します。パスワードは次のいずれか：
   - **環境変数参照**：`secret_ref` を入力し（例：`DS_SALES_PASSWORD`）、`.env` に
     同名の変数を設定します。
   - **管理コンソールでの暗号化**：パスワードを直接入力すると、サーバーが `GUANXIANG_SECRET_KEY` で
     AES-256-GCM 暗号化してからデータベースに保存します。
3. 接続をテスト → 保存 → データドメインにバインド（プラットフォームのデフォルトソースに設定可能）。
4. 各ドメインは独立したクエリソースをバインドできます。未バインドのドメインは `is_default=1` のプラットフォームソースにフォールバックします。

## 3. 大規模モデル

管理コンソール →「安全と監査 → 大規模モデル」：

- 複数登録できますが、全体で1つだけ有効になります。
- プロバイダー：`openai`（OpenAI 互換）または `anthropic`（Messages）。
- キーは環境変数名にのみ保存し、デフォルトは `LLM_<编码>_API_KEY` です。
- 有効化する前に「接続テスト」を実行してください。未設定／キー欠落の場合は明確に失敗し、暗黙にフォールバックしません。

## 4. アカウントとログイン

### 管理コンソール

`sys_admin_user` のユーザー名 + パスワード（PBKDF2-SHA256）。ロール：

| ロール | 権限 |
|---|---|
| `system_admin` | 全権限。管理者アカウントと監査エクスポートを含む |
| `business_admin` | データドメイン／セマンティックレイヤー／承認／権限／監査 |
| `data_admin` | データ接続／アップロード／メタデータ提案の実行 |
| `web_user` | **データQ&A クライアントへのログインのみ**。管理権限なし |

アカウント作成：

```bash
cd backend
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

### Web データQ&A クライアント

Web ログインは管理者アカウントを再利用しますが、業務ユーザーへの紐づけが必要です：

- `sys_admin_user.user_id` が有効な `sys_user` を指している、または
- `sys_admin_user.phone` が、有効な `sys_user.phone` のいずれか1つと一致する。

発行されるのは `typ=web`、`aud=web` の HttpOnly Cookie で、管理者の身元を含まず、管理 API を呼び出せません。
`web_user` アカウントは管理コンソールにログインできません。

## 5. 組織ツリーと行レベル権限

### 組織ツリー

`sys_org_node` は任意の深さのツリーです：

- `org_id`：ノードの業務主キー
- `parent_id`：親ノード
- `level`：深さ（1..N）
- `node_type`：1=組織 2=職位 3=人員
- `hierarchy_path`：マテリアライズドパス

ノードの追加／移動後にクロージャを再構築：

```bash
cd backend
python scripts/rebuild_org_closure.py
```

`sys_org_closure` は「ノード + すべての下位」の展開に使用します。`include_descendants=0` の場合はこのノードのみに一致します。

### データ範囲

`sys_user_org_role`：

- `scope_type=all`：全量
- `scope_type=node` + `node_id`：組織ノード（`include_descendants` で下位を含むかを制御）
- `scope_type=self`：本人（氏名 + 携帯番号で判定）

### 行レベル範囲テーブル `dim_scope_month`

業務データソース内に置き、「業務オブジェクト × 年月」を組織／責任者／分類にマッピングするために使用します：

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

業務テーブルの列名が異なる場合は、`.env` で上書きします：

```ini
PERMISSION_SCOPE_TABLE=dim_scope_month
PERMISSION_SCOPE_COLUMN=entity_name
PERMISSION_SCOPE_RESOLVE_COLUMN=entity_name
PERMISSION_ORG_NODE_COLUMN=org_node_id
PERMISSION_OWNER_NAME_COLUMN=owner_name
PERMISSION_OWNER_PHONE_COLUMN=owner_phone
PERMISSION_CATEGORY_COLUMN=category
```

行レベル権限を使用しない場合は、データ範囲ディメンションを制限なし（`governed=0`）にするか、データドメイン権限のみを設定します。

## 6. 広告と著作権

フッター広告はデフォルトで `https://www.wakeon.cn/ads.json` から取得します。バックエンドの `/api/public/sponsor` が
取得・検証・キャッシュ・フォールバックを行います。ブラウザが外部ドメインに直接アクセスすることはないため、CORS／CSP／混合コンテンツの問題を回避できます。

```ini
SPONSOR_ENABLED=true
SPONSOR_ADS_URL=https://www.wakeon.cn/ads.json
SPONSOR_CACHE_SECONDS=600
SPONSOR_TIMEOUT_SECONDS=3
COMMERCIAL_URL=https://www.wakeon.cn/
COPYRIGHT_HOLDER=观象问数
REPO_URL=https://github.com/wakeoncn/guanxiang
```

広告をオフにする：`SPONSOR_ENABLED=false`（著作権行は引き続き表示されます）。契約は
[sponsor-api.ja.md](sponsor-api.ja.md) を参照してください。

## 7. 本番設定

```ini
APP_ENV=production
SESSION_SECRET=<强随机>
COOKIE_SECURE=true
WEB_BASE_URL=https://your.domain
CORS_ORIGINS=https://your.domain
```

リリース前：

```bash
cd backend
python scripts/preflight.py --production
```

終了コード 1 はブロック項目があることを示します。リリースしないでください。本番環境の推奨事項：

- リバースプロキシで TLS を終端し、`WEB_BASE_URL` には https を使用します。
- 管理コンソールのビルド成果物は `/console/`、データQ&A クライアントは `/data/` に配置します。
- システムデータベースは定期的にバックアップし、`GUANXIANG_SECRET_KEY` は別途バックアップします。
- データソースには読み取り専用アカウントを使用し、アップロード書き込み用には独立した最小権限アカウントを使用します。
