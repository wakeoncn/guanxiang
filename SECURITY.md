# Security Policy

## Reporting a vulnerability

Please **do not** disclose vulnerability details, keys, database connection
information, or customer data in a public issue.

Use GitHub Security Advisories:

- Go to the repository's **Security → Advisories → New draft security advisory**.
- Include affected version/commit, reproduction steps, impact, and whether the
  issue involves permission bypass, SQL injection, secret leakage, or report XSS.

We will confirm and fix as soon as possible, and coordinate disclosure.

## Principles

- Rotate any exposed secret first, then fix the code.
- Do not publish exploitable details before a fix is available.
- Supported version: the latest release and `main` branch. Older versions do not
  receive guaranteed security updates.

## Not in scope

- Attacks requiring physical access or an already-compromised administrator.
- Social engineering, phishing, and denial of service.
- Vulnerabilities already public in third-party dependencies (report them to the
  dependency maintainers as well).
