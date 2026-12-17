# GuanXiang · GuanXiang Open

> [中文](README.md) · [English](README.en.md) · [日本語](README.ja.md) · [Español](README.es.md) · [Français](README.fr.md) · [Deutsch](README.de.md)

> 主仓库 / Repository: [GitHub](https://github.com/wakeoncn/guanxiang) · Gitee 镜像 / Mirror: [gitee.com/wakeon/guanxiang](https://gitee.com/wakeon/guanxiang) · 文档 / Docs: [www.wakeon.cn/docs](https://www.wakeon.cn/docs/)

**一文でデータに問いかけ、そのまま共有できる分析レポートを手に入れる。**

GuanXiang は、プライベートデプロイ可能な企業向け AI データQ&A プラットフォームです。既存のデータベースに接続し、
自然言語で質問すると、KPI・グラフ・共有可能なレポートを自動生成します。すべてのクエリは読み取り専用で、
権限はサーバー側で注入され、全プロセスを監査できます。

[中文](README.md) · [English](README.en.md) · [クイックスタート](docs/getting-started.ja.md) · [設定ガイド](docs/configuration.ja.md) ·
[8 大データドメインのデモ](docs/demo-showcase.ja.md) · [商用版 / オンラインデモ](https://www.wakeon.cn/)

![Web データQ&A クライアントのホーム画面](docs/assets/screens/web-home.webp)

## コア機能

- **自然言語データQ&A**：データドメインを選択してそのまま質問すると、プラットフォームが読み取り専用 SQL を生成・実行し、結論をまとめます。
- **レポートとグラフ**：分析結果からグラフと共有可能なレポートを自動生成します。レポートのフラグメントは許可リストに従ってサニタイズし、
  `sandbox="allow-scripts"` iframe 内でレンダリングされ、数値はクエリ結果からのみ導出されます。
- **任意のデータベース接続**：MySQL/MariaDB、PostgreSQL、Oracle、SQL Server。SQLite は
  読み取り専用のデモ／ファイルクエリに対応します。データソースは管理コンソールの「データ接続」で登録し、パスワードはデータベースに保存されません。
- **セマンティックレイヤーと権限**：テーブル／列の許可リスト、SQL AST 検証、行レベル権限の注入、全量監査という4層の防御線。
  組織ツリーは任意の深さに対応し、データ範囲は「組織ノード / 本人 / 全量」、さらに分類による認可も可能です。
- **管理コンソール**：データドメイン、セマンティックレイヤー、AI 提案の承認、ユーザーと組織、権限ルール、API キー、
  大規模モデル設定、ビジネスメモリ、監査ログ。
- **読み取り専用分析スキル**：`skills/db-analysis` は、AI アシスタントが `dq.py` 経由で分析 API を呼び出す
  最小構成を提供します（キーは会話にもコードにも入りません）。
- **商用版の入口**：フッターに wakeon.cn の商用版と導入サービスのリンクがあります。

> オープンソース版には**サードパーティ SSO は含まれず**、8 大プライベートデモデータベースも**含まれません**。
> 8 大データドメインのスクリーンショットと説明は [docs/demo-showcase.ja.md](docs/demo-showcase.ja.md) を参照してください。
> 完全なデモ環境と導入サービスは [wakeon.cn](https://www.wakeon.cn/) をご覧ください。

## アーキテクチャ

```text
┌──────────────────────────┐      ┌──────────────────────────┐
│ web/  React 问数端 5175   │      │ admin/ React 管理端 5174  │
└────────────┬─────────────┘      └────────────┬─────────────┘
             │ /api/web/*                       │ /api/admin/*
             └───────────────┬──────────────────┘
                             ▼
                ┌────────────────────────────┐
                │ backend/ FastAPI 8001      │
                │ 分析接口 / 管理接口 / Web   │
                │ 四层防线 + 审计 + 业务记忆  │
                └───────┬───────────┬────────┘
                        │           │
              ┌─────────▼───┐   ┌───▼──────────────┐
              │ 系统库       │   │ 业务查询源（只读）│
              │ SQLite/MySQL │   │ MySQL/PG/Oracle/ │
              │ /PostgreSQL  │   │ SQL Server/SQLite│
              └─────────────┘   └──────────────────┘
```

- **2つの ID 体系、2つの入口**：管理コンソールは Bearer JWT、Web データQ&A クライアントは HttpOnly Cookie JWT
  （`typ=web`、`aud=web`）を使用します。どちらも他方を付与しません。
- **Web ログインは管理者アカウントを再利用**：アカウントは業務ユーザーに紐づけられている必要があります（`sys_admin_user.user_id`
  または同じ携帯番号で `sys_user` に一致）。`web_user` ロールはデータQ&A クライアントへのログインのみ可能で、管理コンソールには入れません。
- **権限はサーバー側でのみ注入**：データ範囲がない場合は `WHERE 1=0`。行レベル権限は組織ノード／本人／全量
  と分類ルールに基づいて生成され、呼び出し側の SQL は決して信頼されません。
- **AI の出力は提案**：AI メタデータとアップロード認識結果は、管理者の承認前には反映されません。

## クイックスタート

前提：Python 3.11+、Node.js 20+。

```bash
# 1. 后端
cd backend
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# 生成并填入 SESSION_SECRET / GUANXIANG_SECRET_KEY：
python -c "import secrets; print(secrets.token_hex(32))"

# 2. 初始化系统库（默认 SQLite，从空结构开始）
python scripts/init_system_db.py --driver sqlite --source none

# 3. 建第一个管理员（--full-access 同时创建业务身份；口令不回显）
ADMIN_PW='<强口令>' python scripts/create_admin.py \
  --username admin --password-env ADMIN_PW --full-access

# 4. 启动后端
python -m uvicorn app.main:app --host 127.0.0.1 --port 8001
```

別のコマンドラインウィンドウを開きます：

```bash
cd admin && npm install && npm run dev   # http://127.0.0.1:5174
cd web   && npm install && npm run dev   # http://127.0.0.1:5175
```

管理コンソールには `admin` と前の手順のパスワードでログインします。Web データQ&A クライアントにも同じアカウントでログインできます（業務ユーザーに紐づけ済み）。
データQ&A 専用ユーザーが必要な場合：

```bash
cd backend
U_PW='<问数用户口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

## 初回設定

1. **データ接続**：管理コンソールの「データ接続」で MySQL/PostgreSQL/Oracle/SQL Server または
   SQLite の読み取り専用ファイルを登録します。保存後に接続をテストし、データドメインにバインドします。パスワードは環境変数 `secret_ref` を利用でき、
   管理コンソールでの暗号化保存も可能です（`GUANXIANG_SECRET_KEY` が必要）。
2. **セマンティックレイヤー**：「データドメインとセマンティックレイヤー」でテーブル／列のメタデータと指標の集計定義を維持します。AI の抽出結果はまず
   「承認センター」に入り、承認後に反映されます。
3. **大規模モデル**：管理コンソールの「安全と監査 → 大規模モデル」で OpenAI 互換または Anthropic Messages
   エンドポイントを登録します。キーは環境変数名 `LLM_<CODE>_API_KEY` にのみ保存します。
4. **権限**：「権限ルール」で組織ノード／本人／全量に基づくユーザー範囲を設定します。行レベル権限が必要な場合は
   `dim_scope_month` テーブルを用意します（構造は[設定ガイド](docs/configuration.ja.md)参照）。
5. **データQ&A**：Web クライアントでデータドメインを選択 → 質問 → グラフ／レポートを確認 → 追加質問または共有。

詳細：[設定ガイド](docs/configuration.ja.md) · [ゼロからの起動](docs/getting-started.ja.md)。

## 8 大データドメインのデモ

スクリーンショットは商用デモ環境のもので、すべてシミュレーションデータです。分析方法を示す目的でのみ使用しており、デモデータベースはオープンソース版には含まれません。

| # | データドメイン | 説明 |
|---|---|---|
| 01 | EC 効率 | GMV、注文、客単価、プラットフォーム構成、リピート購入、カテゴリ／ブランド集中度 |
| 02 | サプライチェーン | 購買、サプライヤー集中度、在庫／DSI、デッドストック、欠品、納品 |
| 03 | 営業効率 | 組織／チーム達成、顧客セグメント、リードファネル、訪問、成約 |
| 04 | 製造 | 生産量、OEE、歩留まり、停止、保全、材料コスト |
| 05 | マーケティングとブランド | 費用 ROI、ブランドシェア、SOV、競合価格、キャンペーン効率 |
| 06 | 業務効率 | 承認所要時間、プロセスの滞留点、タスクの期日遵守、人件費、離職 |
| 07 | 財務と回収 | 債権年齢、延滞、DSO、粗利要因分解、費用、キャッシュフロー |
| 08 | チャネルと店舗 | 店舗あたり売上／坪効率、開店・閉店、販売動向、販促、チャネル衝突 |

**完全なスクリーンショットとドメイン別の説明：[docs/demo-showcase.ja.md](docs/demo-showcase.ja.md)**。
完全な 8 ドメインのデモデータベース、プライベートデプロイ、導入サポートが必要な場合は [wakeon.cn](https://www.wakeon.cn/) をご覧ください。

![管理コンソールのダッシュボード](docs/assets/screens/admin-dashboard.webp)

## セキュリティモデル（概要）

- クエリソースは読み取り専用。SQL は AST 検証とテーブル／列の許可リストを通過する必要があります。
- 行レベル権限はサーバー側で強制注入されます。有効なデータ範囲がない場合は `WHERE 1=0`。
- レポートは信頼できないコンテンツです：許可リストによるサニタイズ + CSP nonce + サンドボックス iframe。
- キーはフロントエンド、リポジトリ、ログ、エクスポートファイル、API レスポンスに入りません。データソースのパスワードは暗号化して保存できます。
- エラーレスポンスには中国語の `detail`、`error_code`、`request_id` を統一して含め、追跡しやすくしています。
- セキュリティ報告の方法は [SECURITY.md](SECURITY.md) を参照してください。


## 開発と検証

```bash

# Build check
cd admin && npm run build
cd web   && npm run build

# 发布前配置体检（退出码 1 = 有阻断项）
cd backend && .venv/Scripts/python scripts/preflight.py --production
```

コントリビューションガイド：[CONTRIBUTING.md](CONTRIBUTING.md)。ドキュメント索引：[docs/README.md](docs/README.md)。

## ライセンス

[GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0）。
自由に使用、変更、プライベートデプロイが可能です。変更版をネットワークサービスとして外部提供する場合は、ライセンスに従って
対応するソースコードを提供する必要があります。ソフトウェアは無料です。インストール／デプロイ、データ接続、セマンティックモデリング、権限設定、継続サポートなどの導入サービスは
必要に応じて提供します（[wakeon.cn](https://www.wakeon.cn/)）。

Copyright (C) 2026 GuanXiang (wakeon.cn)。
