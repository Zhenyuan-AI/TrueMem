# Security Policy

## Supported Versions

Security fixes are delivered on the latest `6.14.x` release line on `main`. Always upgrade to the latest version in `VERSION` before reporting a vulnerability.

## Reporting a Vulnerability

Please **do not** disclose security vulnerabilities in public GitHub issues or pull requests.

1. Use GitHub's private Security Advisory channel (`Security -> Advisories -> Report a vulnerability`) on the repository, or contact the workspace maintainers privately.
2. Include:
   - Affected component/file path and version (`VERSION`);
   - Step-by-step reproduction steps (with **dummy/synthetic tokens only** — never include live credentials or personal data);
   - Security impact assessment and suggested remediation if known.

## Security Design Guarantees

- **Fail-Closed Auth**: Administrative and private endpoints (`/v1/personal-transfer*`, `/v1/alumni*`, `/v1/bootstrap`) enforce fail-closed authentication and strict role isolation (`owner` vs `worker` vs read-only `qa_sandbox`).
- **Credential Redaction**: All ingested memories, workspace text writes, and mirrored source snapshots pass through `scripts/pii_sanitizer.py`.
- **Zero Silent Delete**: No agent MCP endpoint exposes destructive delete primitives on user archives.
