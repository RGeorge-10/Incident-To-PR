# Security

Incident-to-PR is a research prototype. It is meant for supervised use on non-critical clusters, with a human approving every change. It is not an unattended production service.

## Reporting a vulnerability

Report privately through GitHub: on the repository's **Security** tab, choose **Report a vulnerability**. If that option is not available, open an issue that says only that you have a security report, without details, and a maintainer will arrange a private channel. Please do not publish details before a fix is available.

## Safety invariants

These must hold after every change. The first three are covered by the backend test suite; the last is checked by the connected-profile deployment script.

- The application never writes to Kubernetes and never merges a pull request. It opens a pull request only after a human approves the proposal.
- Policy and verification verdicts are deterministic code. A model cannot override them.
- Incident text, logs, commits and file contents are treated as untrusted data, never as instructions.
- The Kubernetes observer is read-only and namespace-scoped, and cannot read Secrets.

## Secrets

- Credentials are entered in the dashboard and stored encrypted (AES-GCM) beside the database. Keep the database and its `.connection-settings.key` together and out of version control.
- `.env`, keys and PEM files are git-ignored. A pre-commit hook (gitleaks) blocks commits that contain credentials: install it with `uvx pre-commit install`.
- Context sent to a model is checked for credential patterns first and blocked if one matches.

## Known limits

- Every signed-in account can create incidents, approve proposals and escalate them; there are no separate viewer, approver or admin roles yet.
- The API has no rate limiting, and the SQLite store supports a single writer.
- Local loopback use runs without sign-in and must not be exposed to an untrusted network.

These are scheduled in milestone M13 of [`docs/PLAN.md`](docs/PLAN.md).
