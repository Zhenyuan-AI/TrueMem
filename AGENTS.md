# Workspace Charter — M2 (D01~D05) Data Connectors & M3-Vault (Obsidian / MCPVault)

## 1. Exclusive Scope Inside the MyLifeOS Architecture
- **Assigned Scope**:
  1. **M2 Data Connectors (`D01`~`D05`)**: Read-only ingestion, PII/secret sanitization, external-upload isolation, and contract export (`raw_events.jsonl`, `tool_registry.json`, `bloat_manifest.json`) conforming strictly to `packages/contracts` (`LifeRawEvent`, `ToolEntry`, `BloatItem`).
  2. **M3-Vault (Human-Readable Memory Portal)**: Lossless, zero-bias projection into the native Obsidian Vault (`vault/`) plus standard `MCPVault` (`@bitbonsai/mcpvault`) exposure for multi-agent shared access.
- **Explicitly Out of Scope (Owned by Other Independent Modules)**:
  - **M3 Core Chain (`C01` `SoulBlock` hash ledger, `C03` DOC-02 8 dedicated MCP tools, `C04` Memory Daemon)** — NOT owned by this workspace.
  - **M2 Life Extensions (`D06` commerce/media-geo/health-bio/natal connectors)** — NOT owned by this workspace.
  - **M1 (`core_wuxing`), M4 (`engine_diagnosis`), M5 (`engine_prescription` / Permission Gate), M6 (`harness_proactive`), and `packages/contracts`** — strictly owned by other modules; never modify `packages/contracts`.

## 2. Hard Engineering & Blind-Test Redlines
0. **[R-000] Supreme Orca Microkernel Standard (Applies to EVERY Agent Including Coordinator)**:
   - Every new or refactored code file in `core/`, `plugins/`, `apps/` MUST stay `<= 500` lines (target `200~400` lines per single-responsibility module).
   - Legacy monoliths (`scripts/truemem_ui.py`, `scripts/mcp_http_server.py`) are **STRICTLY FROZEN FOR NEW FEATURES** under a CI line-count ratchet in `scripts/check_v7_boundaries.py` — they may ONLY shrink as logic is extracted into `plugins/`, `apps/gateway/`, `apps/mcp_tools/`, and `apps/web/src/ade/`.
   - Strict unidirectional dependencies (`core/` never imports `plugins/` or `apps/`; cross-organ calls go through `core/contracts/`) and human-layer smoothness redlines (`<50ms` UI switching, P95 `<80ms` hot API reads, heavy compute offloaded asynchronously).
1. **Zero Hardcoding in Engine Code**: ALL active universal M2/M3-Vault scripts (`scripts/pii_sanitizer.py`, `scripts/archive_store.py`, `scripts/full_pc_audit.py`, `scripts/extract_dsh_zstd.mjs`, `scripts/ingest_raw_sources.py`, `scripts/sync_to_obsidian_vault.py`, `scripts/export_to_contracts.py`, `scripts/m2_archive_mcp.py`, `scripts/bootstrap_portable.py`, `scripts/dream_extract.py`, `scripts/dream_validate.py`, `scripts/refresh_all.py`) MUST NOT hardcode natural-person names, local usernames, business/domain keywords, or fixed drive paths. All paths resolve via CLI arguments, dynamic logical drive discovery, or runtime relative roots; local usernames/names are scrubbed dynamically at runtime.
2. **Downstream M4 Blind-Test Quarantine (CRITICAL REDLINE)**:
   - Downstream diagnosis agents (M4) are **STRICTLY FORBIDDEN** from opening or reading legacy root archive files in this workspace (`00_CEO_RULES.md`, `01_PROFILE.md`, `02_PROJECTS_MAP.md`, `03_ASSETS_INDEX.md`, `04_OPEN_LOOPS.md`, `05_DECISION_LOG.md`, `06_ECOSYSTEM_BLUEPRINT.md`, `cognition-graph.html`, `opc-dashboard.html`, or `knowledge/pc_audit/00_FULL_UNDERSTANDING_PROFILE_DRAFT.md`).
   - Downstream M4 agents may **ONLY** consume unbiased native data via:
     - `MCPVault` reading `vault/`, OR
     - The 3 contract-validated files (`output/raw_events.jsonl`, `output/tool_registry.json`, `output/bloat_manifest.json` / published `DataBus` slots).
3. **Zero Subjective Judgment in Vault**: `vault/` contains objective native facts only (zero keep/delete/trash judgments). External books/notes live in `vault/02_外部上传资料隔离区/` with `is_external_upload: true`, strictly separated from native dialogues (`is_external_upload: false`).
4. **External Read-Only & Zero Plaintext Secrets**: Never delete, move, or modify files outside this workspace (except explicit `--publish-to <instance_dir>` delivery of the 3 contract slots). All credentials are irreversibly masked (`xxx****yy`). Never overwrite `vault/99_用户手写笔记/`.

## 3. Standard Deliverables & Entry Points
- **One-Click Incremental Refresh Pipeline**: `scripts/refresh_all.py` (default `--incremental` chains incremental ingestion → Upsert-only Obsidian Vault sync → M2 contract export + optional `--publish-to <instance_dir>` & `--dream` → 12-script zero-hardcoding/Vault-whitelist/privacy/Dream self-audit).
- **Unified PII & Secret Sanitizer**: `scripts/pii_sanitizer.py` (PEM, JWT, 12 vendor key prefixes, URI inline passwords, GB 11643-1999 ID, BIN+Luhn bank cards, mobile/email precision, runtime home/username scrubber).
- **Tier-0 Lossless Dual-Track Archive (DOC-02 §4.4)**: `scripts/archive_store.py` → `knowledge/lossless_archive.db` (SQLite WAL SSOT, 100% verbatim sanitized `messages` + contentless CJK-spaced FTS5, metadata-only `agent_traces`, `checkpoints`, `vault_nodes`, `rule_usage_log`, `dream_state`).
- **Universal PC Audit Engine**: `scripts/full_pc_audit.py` → `knowledge/pc_audit/pc_audit_raw.json` (read-only host hardware, software, dynamic drives, WeChat plaintext仓, masked secret exposure audit).
- **Incremental Multi-Platform Chat & Trace Ingestor**: `scripts/ingest_raw_sources.py` (+ `scripts/extract_dsh_zstd.mjs`) → `knowledge/lossless_archive.db` & materialized `knowledge/raw_corpus.json` (9 platforms, byte-offset/WAL/mtime checkpoints, 6-tool exact trace extraction, strict `is_external_upload` tagging).
- **Contract Exporter**: `scripts/export_to_contracts.py` → `output/{raw_events.jsonl, tool_registry.json, bloat_manifest.json}` (populates `LifeRawEvent.metrics["archive_session_id"]` & `archive_uri`; supports `--publish-to <instance_dir>` with `DataBus(mode="real")` verification).
- **Upsert-Only Obsidian Vault Sync Engine**: `scripts/sync_to_obsidian_vault.py` → `vault/` (immutable paths via `vault_nodes`, pinned `knowledge/topic_cluster_registry.json`, `archive_session_id` drill-down anchors; entry: `vault/00_Vault_Guide_For_Agents.md` & `vault/00_索引与多维表/总入口_MOC.md`).
- **Dual-Layer MCP Interfaces & 4-IDE Bootstrap**: `@bitbonsai/mcpvault` (`vault/`) + `scripts/m2_archive_mcp.py` (Windows binary LF-only stdio JSON-RPC 2.0 verbatim drill-down + `--blind-mode` M4 guard + `--cli` viewer) + `scripts/bootstrap_portable.py` (Antigravity / WorkBuddy / Codex / DSH zero-hardcoding config generator).
- **Physically Isolated Two-Stage Dream Memory (`ops_memory/`, strictly outside `vault/`)**: `scripts/dream_extract.py` (24h+5-session gate + `.dream.lock`), `ops_memory/DREAM_CONSOLIDATION_SKILL.md` (4-phase protocol), `scripts/dream_validate.py` (hard gate: <=100 lines, valid `session_id`, 0 relative dates, 0 leaks, 0 `vault/` contamination), and `scripts/install_schedule.ps1` (opt-in Windows Task Scheduler helper).

## 4. 公共办公区与双闸门交接纪律 (Shared Office SOP)
- **开工必查**：若工作区已挂载公共办公区 `docs/team/`，开工前先读 `docs/team/OFFICE_SOP.md` 与 `docs/team/INBOX/<本工号>.md`（或 `D00` 相关通知）。
- **双台账与送检**：完成刷新/修改并跑通自检后，同步更新本仓 `STATUS.md` 与 `docs/team/STATUS/` 对应记录，并往 `docs/team/INBOX/I02.md`（或指定验收人）投递标准 6 行 `[待办]` 邮件。
- **QA + 参谋长 + CEO 放行铁律**：任何产出须经 QA 复跑、参谋长技术把关与老板亲审放行后方可合龙；若老板 1 对 1 进工位提出修改，改完重测后重新投信送检并标注 `[老板已面审微调]`；严禁在公共办公区写入盘符绝对路径或个人用户名。
