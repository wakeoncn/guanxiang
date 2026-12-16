# FAQ

> [中文](faq.md) · [English](faq.en.md) · [日本語](faq.ja.md) · [Español](faq.es.md) · [Français](faq.fr.md) · [Deutsch](faq.de.md)

### なぜオープンソースリポジトリにデモデータベースが含まれていないのですか？

8 大経営データドメインのデモデータベースは商用デモ資産であり、オープンソース版には含まれません。リポジトリにはスクリーンショットと分析方法の
説明のみを保持しています（[demo-showcase.ja.md](demo-showcase.ja.md) 参照）。オープンソース版は空のシステムデータベースから起動し、ご自身の
データベースを接続してください。

### Web データQ&A クライアントはなぜ管理者アカウントでログインするのですか？

オープンソース版にはサードパーティ SSO が含まれないため、`sys_admin_user` のユーザー名 + パスワード体系を再利用します。アカウントは業務ユーザーに
紐づけられている必要があり（`sys_admin_user.user_id` または同じ携帯番号で `sys_user` に一致）、紐づけがない場合は管理コンソールへのログインのみ可能で、
データQ&A は利用できません。`web_user` ロールはデータQ&A クライアントへのログインのみ可能で、コンソールには入れません。

### データQ&A ユーザーはどう作成しますか？

```bash
cd backend
U_PW='<口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`--full-access` は業務ユーザーを同時に作成／再利用して紐づけます。より細かい権限は管理コンソールの「権限ルール」で調整します。

### どのデータベースに対応していますか？

クエリソース：MySQL/MariaDB、PostgreSQL、Oracle、SQL Server、SQLite（読み取り専用ファイル）。
アップロード書き込み：MySQL/PostgreSQL/Oracle/SQL Server。SQLite はアップロード非対応。
システムデータベース：SQLite（デフォルト）、MySQL、PostgreSQL。

### どの大規模モデルに対応していますか？

OpenAI 互換エンドポイントと Anthropic Messages。管理コンソールの「安全と監査 → 大規模モデル」で登録します。
キーは環境変数名にのみ保存します。有効化していない場合、分析／認識は利用できません。

### フッター広告をオフにするには？

`.env` に `SPONSOR_ENABLED=false` を設定してバックエンドを再起動します。著作権行は引き続き表示されます。広告コンテンツの契約は
[sponsor-api.ja.md](sponsor-api.ja.md) を参照してください。

### なぜフッターに wakeon.cn を表示するのですか？

オープンソース版は商用版への導線です。フッター広告と著作権リンクは商用デモ／導入サービスを指します。広告はオフにできますが、
AGPL ライセンスと著作権表示は保持してください。

### 行レベル権限は必須ですか？

いいえ。データドメイン権限のみでも運用できます。行レベル権限（組織ツリー／本人／分類）は必要に応じて有効化します。必要な場合は
`dim_scope_month` テーブルを用意し、「権限ルール」で設定してください。詳細は
[configuration.ja.md](configuration.ja.md) を参照してください。

### コントリビュートするには？

[CONTRIBUTING.md](../CONTRIBUTING.md) を参照してください。セキュリティ問題は非公開チャネルで報告し、
[SECURITY.md](../SECURITY.md) を参照してください。
