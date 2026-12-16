# Security

> [中文](security.md) · [English](security.en.md) · [日本語](security.ja.md) · [Español](security.es.md) · [Français](security.fr.md) · [Deutsch](security.de.md)

## Secrets

- `.env` is not stored in the repository, printed, or pasted into conversations; it is
  injected only through environment variables.
- Data source passwords have two sources: the environment variable `secret_ref`, or
  AES-256-GCM ciphertext from the admin console (master key `GUANXIANG_SECRET_KEY`).
  Plaintext is never stored in the database, returned by APIs, or written to audits.
- LLM keys are stored only as environment variable names (default
  `LLM_<CODE>_API_KEY`).
- API key plaintext is returned only once at issuance; only SHA-256 is stored in the
  database.

## Permissions

- Permissions are injected only server-side; caller SQL is never trusted.
- No valid identity → `WHERE 1=0`; a strictly controlled dimension with no rule → empty
  result (fail-closed).
- The four defense layers — table/column allowlist, SQL AST validation, read-only
  execution, and audit — are consistent across all drivers.
- Organization tree nodes expand by closure; if a node does not exist or the expansion is
  too large, the request is rejected rather than silently opened up.

## Reports

- Reports are untrusted content: the server rebuilds them from an allowlist and discards
  the entire subtree of dangerous tags.
- The report shell uses a CSP with a random nonce, forbidding external resources, inline
  scripts, and form submission.
- The frontend hosts it in an iframe with `sandbox="allow-scripts"` (no
  `allow-same-origin`).
- Values and chart data are derived only from query result rows; the model does not copy
  or compute numbers.
- Report responses carry `Cache-Control: no-store`, `nosniff`, `no-referrer`, and similar
  headers.

## Audit and errors

- Admin write operations write to `sys_admin_audit_log`; queries write to
  `sys_audit_log`.
- Error responses uniformly carry a Chinese `detail`, `error_code`, and `request_id`
  (`X-Request-Id`).
- Error messages never echo request values, accounts, hosts, keys, or stack traces.

## Vulnerability reporting

See [SECURITY.md](../SECURITY.md). Do not disclose vulnerability details or any secrets in
public issues.
