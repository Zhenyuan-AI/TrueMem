# Contributing to TrueMem

Thank you for your interest in improving TrueMem. Before opening an issue or pull request, please review the repository license boundaries and engineering standards below.

## 1. Licensing & Contribution Boundary

TrueMem is distributed under the **TrueMem Commercial & Self-Hosted Software License** (see [LICENSE](./LICENSE)).
- Self-hosted personal or organizational workspace evaluation and authorized commercial deployments are governed by [LICENSE](./LICENSE).
- By submitting a pull request, you confirm that your contribution is your original work and may be incorporated into TrueMem under the repository license.

## 2. ORCA `[R-000]` Engineering Standards

All code contributions MUST satisfy the automated architecture and commercial-hygiene gates:
1. **Microkernel File Size**: Every module under `core/`, `plugins/`, and `apps/` must remain `<= 500` lines with single responsibility.
2. **Unidirectional Dependencies**: `core/` never imports `plugins/` or `apps/`; cross-organ calls go through `core/contracts/`.
3. **Zero Hardcoding**: Never commit natural-person names, private domains, hardcoded tenant/member IDs, hardcoded sub-project names, or plaintext credentials.
4. **Zero Silent Deletion**: External files and historical archive records are read-only by default.

## 3. Local Verification Before Opening a PR

```bash
python3 scripts/check_v7_boundaries.py && python3 -u -X utf8 -m unittest discover -s tests
```

If you modify `apps/web/`, also verify the production build:

```bash
cd apps/web && npm ci && npm run build
```

## 4. Reporting Bugs & Feature Requests

- Use the [Bug Report template](./.github/ISSUE_TEMPLATE/bug_report.md) for reproducible defects (include version, reproduction steps, expected vs actual behavior, and logs with secrets scrubbed).
- For security vulnerabilities, **do not** open a public issue — follow [SECURITY.md](./SECURITY.md).
