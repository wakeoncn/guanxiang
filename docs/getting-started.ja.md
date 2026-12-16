# ゼロからの起動

> [中文](getting-started.md) · [English](getting-started.en.md) · [日本語](getting-started.ja.md) · [Español](getting-started.es.md) · [Français](getting-started.fr.md) · [Deutsch](getting-started.de.md)

本書では「空のサーバー → 管理コンソールにログイン → データQ&A ができる」までの最短経路を説明します。本番デプロイとセキュリティ強化については
[deployment.ja.md](deployment.ja.md) と [configuration.ja.md](configuration.ja.md) を参照してください。

## 1. 前提条件

- Python 3.11+
- Node.js 20+（Vite 7 の要件）
- 任意：MySQL / PostgreSQL のシステムデータベース、MySQL / PostgreSQL / Oracle / SQL Server /
  SQLite の業務クエリソース

## 2. バックエンド

```bash
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

`backend/.env` に少なくとも次を設定します：

```ini
SESSION_SECRET=<64 位十六进制随机串>
GUANXIANG_SECRET_KEY=<64 位十六进制随机串>
```

生成：

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

システムデータベースを初期化（デフォルト SQLite、空の構造から開始）：

```bash
python scripts/init_system_db.py --driver sqlite --source none
```

最初の管理者を作成（`--full-access` は業務ユーザーも同時に作成・紐づけするため、データQ&A クライアントへのログインに便利です）：

```bash
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access
```

起動：

```bash
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

ヘルスチェック：

```bash
curl http://127.0.0.1:8001/healthz
# {"status":"ok"}
```

## 3. 管理コンソールとデータQ&A クライアント

```bash
# 另开命令行窗口
cd admin && npm install && npm run dev
# http://127.0.0.1:5174

# 再开一个命令行窗口
cd web && npm install && npm run dev
# http://127.0.0.1:5175
```

管理コンソールには `admin` とパスワードでログインします。データQ&A クライアントにも同じアカウントでログインできます（`--full-access` により業務ユーザーに紐づけ済み）。
独立したデータQ&A ユーザーが必要な場合：

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`web_user` はデータQ&A クライアントへのログインのみ可能で、管理コンソールには入れません。

## 4. 最初のデータを接続する

1. 管理コンソール →「データ接続」→ 新規データソース。
   - MySQL/PostgreSQL/Oracle/SQL Server：読み取り専用アカウントを入力します。パスワードには環境変数名
     `secret_ref` を指定するか、暗号化された密文として直接保存できます（`GUANXIANG_SECRET_KEY` が必要）。
   - SQLite：ローカルの読み取り専用ファイルの絶対パスを入力します（ドライバは `mode=ro` で開きます）。
2. 接続をテスト → データドメインにバインド。
3. 「データドメインとセマンティックレイヤー」でテーブル／列のメタデータと指標の集計定義を維持します。
4. 「権限ルール」でユーザーに組織ノード／本人／全量の範囲を設定します（任意、必要に応じて）。
5. Web クライアントでデータドメインを選択 → 質問。

## 5. 大規模モデルを設定する

管理コンソール →「安全と監査 → 大規模モデル」→ 新規作成：

- プロバイダー：OpenAI 互換 / Anthropic Messages
- Base URL、モデル名
- キーの環境変数名（デフォルト `LLM_<编码>_API_KEY`）。`backend/.env` に値を設定します
- 保存後に「接続テスト」をクリックし、続いて「有効化」

大規模モデルを有効化していない場合、アップロード認識、セマンティック抽出、Web 分析は使用できませんが、管理コンソールと読み取り専用クエリは引き続き動作します。

## 6. よくある質問

- **Web ログインでデータQ&A 権限が未開通と表示される**：アカウントが業務ユーザーに紐づいていません。
  `create_admin.py --role web_user --full-access` を使用するか、管理コンソールのアカウントに
  `sys_user.phone` と一致する携帯番号を入力してください。
- **クエリが 503 を返す**：クエリソースが未登録、またはクエリソースが無効化されている／パスワードの環境変数が未設定です。
  「データ接続」で確認してください。
- **レポートにグラフがない**：`backend/app/web_agent/assets/` 配下に Chart.js リソースが存在することを確認してください。
- **ポートの競合**：バックエンド 8001、管理コンソール 5174、データQ&A クライアント 5175。`.env` と
  `vite.config.ts` で調整できます。

次のステップ：[設定ガイド](configuration.ja.md) · [8 大データドメインのデモ](demo-showcase.ja.md)。
