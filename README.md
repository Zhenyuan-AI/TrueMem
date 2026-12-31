# TrueMem · Sovereign Memory Hub & ORCA Microkernel

TrueMem is a self-hosted, local-first sovereign memory hub, human-readable vault portal, and multi-agent collaboration runtime built on the **ORCA `[R-000]` Microkernel Architecture** (strict single-responsibility modules `<= 500` lines, unidirectional contracts, zero tenant hardcoding, zero silent deletion).

---

## Requirements

- **Python**: `3.12+` (standard library first; SQLite with FTS5 enabled)
- **Node.js** *(optional, only required to rebuild `apps/web` TypeScript UI)*: `20+`
- **OS**: Linux, macOS, or Windows

---

## Quick Start (Authorized Self-Hosted Deployment)

### 1. Obtain Authorized Release Package & Configure

> **Commercial License Notice**: TrueMem is proprietary commercial software distributed under the **TrueMem Commercial & Self-Hosted Software License** ([LICENSE](./LICENSE)). To request an evaluation or commercial deployment license, follow the licensing contact instructions in [LICENSE](./LICENSE). Authorized licensees download the signed release bundle and verify its SHA-256 digest (matching `sha256` in the release manifest / `_LATEST_RELEASE.json`) before unpacking:

```bash
# Verify bundle integrity and unpack your authorized release archive
sha256sum truemem-v<VERSION>.tar.gz
tar -xzf truemem-v<VERSION>.tar.gz -C truemem && cd truemem
cp .env.example .env
```

Edit `.env` as needed (defaults work out of the box for local single-user mode).

### 2. Verify Installation & Architecture Gates

```bash
python3 scripts/check_v7_boundaries.py && python3 -u -X utf8 -m unittest discover -s tests
```

### 3. Launch Web UI & MCP Gateway

```bash
# Start the Web UI (default http://127.0.0.1:8765)
python3 scripts/truemem_ui.py --port 8765

# Optional: start the local MCP HTTP server (default http://127.0.0.1:8766)
python3 scripts/mcp_http_server.py --port 8766
```

---

## Environment Variables (`.env.example`)

| Variable | Default | Description |
| :--- | :--- | :--- |
| `TRUEMEM_EDITION` | `local` | Deployment edition: `local` \| `cloud` \| `box` |
| `TRUEMEM_PUBLIC_URL` | *(empty)* | Public base URL (e.g. `https://vault.example.com`) used for OAuth discovery and links |
| `TRUEMEM_UI_PORT` | `8765` | Web UI HTTP port |
| `TRUEMEM_MCP_LOCAL_PORT` | `8766` | Local MCP HTTP server port |
| `TRUEMEM_WEB_AUTH` | `0` | Enable PBKDF2 Web UI owner login lock (`1` = enabled, `0` = local open) |
| `TRUEMEM_MCP_TOKEN` | *(empty)* | Optional master MCP bearer token (per-bot tokens live in `ops_memory/agent_tokens.json`) |
| `TRUEMEM_ENABLE_QA_SANDBOX` | *(empty — OFF)* | Read-only QA sandbox 3-state switch: empty = default OFF (allows `ops_memory/qa_sandbox_config.json` opt-in), `0` = hard OFF, `1` = force ON |
| `TRUEMEM_WEBHOOK_URL` | *(empty)* | Optional outbound webhook URL (Feishu / DingTalk / WeCom / Bark / Generic JSON) |
| `TRUEMEM_WEBHOOK_TYPE` | `auto` | Webhook payload adapter (`auto` by default) |
| `TRUEMEM_WEBHOOK_SECRET` | *(empty)* | Optional webhook signing secret |

> Never commit `.env`, `ops_memory/`, `knowledge/`, `vault/`, or `workspaces/` with real personal data or credentials.

---

## Architecture Overview

- `core/` — Core contracts, schemas, and unidirectional interfaces (`<= 500` lines per file).
- `plugins/` — Independent domain organs (storage/tenant, memory chain, diagnosis/ecology, proactive governance, department roster, rollout policy, owner-only personal transfer vault).
- `apps/gateway/` — Pure ASGI 3.0 HTTP endpoints (`/v1/departments*`, `/v1/alumni*`, `/v1/personal-transfer*`, `/v1/releases*`, `/v1/verify*`).
- `apps/web/` — Cross-platform React + TypeScript UI and lightweight progressive widgets.
- `scripts/` — CLI entrypoints, archive ingestion, vault sync, boundary checks, and release tooling.
- `releases/` — Versioned release plans aligned with `VERSION`.

---

## License & Authorized Collaboration Boundary

- **Commercial License**: TrueMem is proprietary commercial software distributed strictly under the **TrueMem Commercial & Self-Hosted Software License** — see [LICENSE](./LICENSE) for authorized self-hosted deployment terms, commercial licensing boundaries, and our User Data Sovereignty Guarantee. It is **not** an open-source license.
- **Authorized Feedback & PR Channel**: Authorized licensees and internal contributors may file structured defect reports or patches following [CONTRIBUTING.md](./CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](./CODE_OF_CONDUCT.md) (templates: [Bug Report](./.github/ISSUE_TEMPLATE/bug_report.md), [PR](./.github/PULL_REQUEST_TEMPLATE.md)).
- **Security Reporting**: Never post live credentials or unpatched vulnerabilities publicly — follow [SECURITY.md](./SECURITY.md).
