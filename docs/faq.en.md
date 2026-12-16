# FAQ

> [中文](faq.md) · [English](faq.en.md) · [日本語](faq.ja.md) · [Español](faq.es.md) · [Français](faq.fr.md) · [Deutsch](faq.de.md)

### Why doesn't the open-source repository include demo databases?

The 8 business data domain demo databases are commercial demo assets and are not
distributed with the open-source edition. The repository keeps only screenshots and
analysis-method descriptions (see [demo-showcase.en.md](demo-showcase.en.md)). The
open-source edition starts from an empty system database; just connect your own database.

### Why does the Web data Q&A portal sign in with administrator accounts?

The open-source edition does not include third-party SSO and reuses the `sys_admin_user`
username + password system. The account must be bound to a business user
(`sys_admin_user.user_id` or the same phone number matching `sys_user`); otherwise it can
only sign in to the admin console and cannot use data Q&A. The `web_user` role can only
sign in to the portal and cannot enter the console.

### How do I create a data-Q&A user?

```bash
cd backend
U_PW='<口令>' python scripts/create_admin.py \
  --username analyst --password-env U_PW --role web_user --full-access
```

`--full-access` also creates/reuses a business user and binds it. Adjust finer-grained
permissions under "Permission rules" in the admin console.

### Which databases are supported?

Query sources: MySQL/MariaDB, PostgreSQL, Oracle, SQL Server, SQLite (read-only file).
Upload ingestion: MySQL/PostgreSQL/Oracle/SQL Server; SQLite does not support uploads.
System database: SQLite (default), MySQL, PostgreSQL.

### Which LLMs are supported?

OpenAI-compatible endpoints and Anthropic Messages. Register them under
"Security & Audit → LLM" in the admin console; keys are stored only as environment
variable names. When none is enabled, analysis/recognition is unavailable.

### How do I turn off the footer ads?

Set `SPONSOR_ENABLED=false` in `.env` and restart the backend. The copyright line still
shows; see [sponsor-api.en.md](sponsor-api.en.md) for the ad content contract.

### Why does the footer show wakeon.cn?

The open-source edition is the acquisition entry point for the commercial edition: the
footer ads and copyright links point to the commercial demo/implementation services. You
can turn off ads, but please keep the AGPL license and copyright notice.

### Is row-level permission mandatory?

No. You can use data domain permissions only; row-level permissions (organization
tree/self/category) are enabled as needed. When needed, prepare a `dim_scope_month` table
and configure it under "Permission rules"; see
[configuration.en.md](configuration.en.md) for details.

### How can I contribute?

See [CONTRIBUTING.md](../CONTRIBUTING.md). For security issues, use a private channel; see
[SECURITY.md](../SECURITY.md).
