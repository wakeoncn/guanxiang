# Contributing

Thanks for your interest in Guanxiang Open. Please read this before opening an
issue or pull request.

## Reporting problems

- Usage/deployment questions: open a GitHub issue with OS, Python/Node versions,
  reproduction steps, and the error code/request id shown in the UI.
- Security issues: **do not open a public issue**. Use GitHub Security
  Advisories (see [SECURITY.md](SECURITY.md)).
- Never paste `.env` files, API keys, database passwords, or real business data
  into issues, logs, or screenshots.

## Pull requests

1. Open an issue first for non-trivial changes.
2. Keep one PR focused on one thing. Use a clear title and describe the change.
3. New behavior needs a failing test first, then the implementation.
4. Before submitting, run the production builds:

```bash
cd admin && npm run build
cd web   && npm run build
```

5. Do not commit secrets, `.env`, customer data, internal hostnames, or runtime
   databases.
6. Product code must not contain customer-specific organization/business terms;
   use the generic organization-tree and category model.

## License

By contributing you agree that your contribution is licensed under
[AGPL-3.0](LICENSE). Keep copyright and license notices intact.
