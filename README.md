# TrueMem · Sovereign Memory Hub & ORCA Microkernel

TrueMem is a self-hosted, local-first sovereign memory hub, human-readable vault portal, and multi-agent collaboration runtime built on the **ORCA `[R-000]` Microkernel Architecture** (strict single-responsibility modules `<= 500` lines, unidirectional contracts, zero tenant hardcoding, zero silent deletion).

---

## Requirements

- **Python**: `3.12+` (standard library first; SQLite with FTS5 enabled)
- **Node.js** *(optional, only required to rebuild `apps/web` TypeScript UI)*: `20+`
- **OS**: Linux, macOS, or Windows

---

## Quick Start (3 Steps)

### 1. Clone & Configure

```bash
git clone --depth 1 https://github.com/Zhenyuan-AI/TrueMem.git
cd TrueMem
cp .env.example .env
```

Edit `.env` as needed (defaults work out of the box for local single-user mode).

### 2. Verify Installation & Architecture Gates

```bash
python3 scripts/check_v7_boundaries.py
python3 -u -X utf8 -m unittest discover -s tests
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
| `TRUEMEM_ENABLE_QA_SANDBOX` | `0` | Read-only QA sandbox switch (`0` by default in production) |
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

## License

See [LICENSE](./LICENSE) for license terms.
