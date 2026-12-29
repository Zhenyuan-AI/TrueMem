# STATUS · TrueMem · 真忆母仓（MyLifeOS M2 数据连接器 D01~D05 & M3-Vault 记忆门户 — v6.13.0）

- **状态**：已完成并上线 `v6.13.0`（全量修复云端伙伴实测暴露的 5 类高优网关/镜像/性能缺陷：① 新增 `core/env_loader.py` 让 `truemem_ui.py` 与 `mcp_http_server.py` 启动自动加载 `.env` 且不覆盖显式环境变量；② 修正 JSON-RPC 未知方法返回标准 `-32601`、未知 `POST /api/v1/*` 及 `PUT`/`DELETE` 返回 JSON `405`、路径穿越返回 `400`、`truemem_ui.py` 代理端口改读 `TRUEMEM_MCP_LOCAL_PORT`；③ 修复 `pr_pipeline.py` 与 `deploy.yml` 使 `.env.example`、`README.md` 与最新 `/ade` 构建产物零残留同步至 `_public/代码仓/`，并在 `workspace_fs.py` 允许只读白名单模板文件，不再把 `.env.example` 误判为无权读取；④ 新增 `apps/gateway/my_work_ecology_cache.py` 45s TTL 缓存，将 `archive_get_my_work` 生态画像热读耗时压降至 `<50ms`）
- **本轮目标**：在不改动下游 30 分钟轮询、同伴派子单、子仓 `handover/`、TBP v1 总线唤醒与 `[R-036]` 互审闭环的前提下，持续推进 TrueMem v7.0 单仓新区（`core/` + `plugins/` + `apps/`）八大器官插件落地，保持 29 项 MCP 工具面稳定与商业零硬编码治理。
- **已完成**：
  - **Tier-0 无损双轨库 (`knowledge/lossless_archive.db`)**：**305.39 MB**（原始 3.10 GB 压缩去重），含 **2,173+** 条会话、**68,249+** 条无损脱敏原文消息、**108,168+** 条 6 工具结构化轨迹（**1,910** 处真实报错）、**834** 条文件断点游标；二次真增量耗时 **3.2~7.1s**；全库隐私审计 **0 泄漏**；CJK 2 字 FTS5 毫秒级检索命中。
  - **TrueMem · 真忆母仓 — 光阴年轮 V2.4 (`scripts/truemem_ui.py` + `启动_TrueMem真忆母仓.bat`)**：纯 Python 3.12+ 标准库零依赖离线运行，支持全量 2,113+ 刻度连续拨动、外环月密度光弧、当月深潜缩放、平台刻度校准、零跳动固定步进、**搜索双层智能去重净屏**、**一键表盘点亮「思想星轨」虚线连线穿梭**，以及 100% 原始对话/工具轨迹下钻。
  - **M2 契约导出与 `DataBus(mode="real")` 实盘回读通过**：`raw_events.jsonl` **2,173** 条（原生 2,124 + 外部隔离 49，每条桥接 `metrics.archive_session_id` & `archive_uri`，时间轴 `2025-02-02 ~ 2026-12-16`）、`tool_registry.json` **130** 条（38 条含 `redundancy_group`）、`bloat_manifest.json` **45** 条（**36.71 GB** 可释放）。
  - **M3-Vault（Upsert 增量）与双层 MCP 上线**：Obsidian Vault 共 **2,425 篇 `.md` + 3 张 `.base`**（`vault_nodes = 2,425`、28 个冻结稳定专题、18 个原生目录零污染，无改动增量写盘 `0` 次），`@bitbonsai/mcpvault` 实盘在线；`scripts/m2_archive_mcp.py`（二进制 LF Stdio MCP + `--blind-mode` 硬拦截 + `--cli` 查看器）与 `scripts/bootstrap_portable.py`（4 大 IDE 配置包）已过台架单测。
  - **商业级 ReAct 单 Agent Dream 闭环 (`scripts/dream_agent.py` + `ops_memory/`)**：独立于 `vault/` 之外，升级三轨商业价值导向（合作与偏好 `USER_PREFS` / 拍板与演进 `ACTIVE_DECISIONS` / AI 避坑纪律 `AGENT_GUARDRAILS`）；纯标准库兼容 DeepSeek / OpenAI / Claude / Gemini / 本机 Ollama，内置 6 工具受限 ReAct 循环 + 沙箱 5 项硬门控自纠偏 + 人类主权审批（`dream_arbitration.json` 置顶与永久驳回黑名单）+ 全透明思考轨迹（`last_dream_run.json`）。
  - **通用连接器与多格式拖拽解析引擎 (`scripts/universal_connectors.py`)**：纯 Python 3.12+ 标准库零依赖、零 AI 费用、100% 外部只读，自动探测 18 款本机 AI 工具与自定义目录；支持 ChatGPT（mapping 树）、Claude.ai（`chat_messages`）、DeepSeek、Google Takeout 及通用 JSON/JSONL/MD/TXT/HTML 拖拽直传解析并统一 PII 脱敏写入 Tier-0 无损库。
  - **个人主动引擎三层架构 (`scripts/proactive_hooks.py` + `scripts/proactive_engine.py` + `ops_memory/engine/`)**：
    - **第三层（零 Token 机械钩子）**：`quiet_after_chat` / `new_sessions` / `error_spike` / `tracker_due` / `schedule_pulse`，无变化 0 Token 静默；
    - **第二层（声明式驱动器仓）**：4 份内置中性 Markdown 驱动说明书（人生决策 / 人生角色 / 记忆点子 / AI 进化）+ 支持在线编辑与自由新建自定义驱动；
    - **第一层（交接总线与追踪闭环）**：实跑全部 4 驱动生成 7 张真实溯源交接卡（每条绑定真实 `session_id` 原话直跳），点击卡片按钮可拍板、自动建长线追踪、带 SHA-256 快照写入热规则供全部外部 AI 读取，或淡忘并沉淀口味边界，全程追加透明日志 `ops_memory/engine/NOTES.md`。
  - **全仓回归与红线自检**：**17** 个通用脚本 `py_compile` 全过、10 套单元测试套件 **32/32 OK**（含 `test_dream_distillation_pipeline_runs_only_distill_drivers`）、`scripts/` + `tests/` 全仓扫描 `ZERO_HARDCODE_HITS=0`、`SELF_AUDIT_PASS=True`。
- **阻塞项**：无
- **提交的 RFC**：无（严格只读遵守 `packages/contracts`，未提契约变更；Tier-0 桥接复用现有开放字段 `LifeRawEvent.metrics`）
- **下一步**：日常挂机体验自动做梦流水线与晨间交付；配合下游 M4/M6 模块通过 `MCPVault` + `m2_archive_mcp --blind-mode` 接入。
- **最后更新**：2026-12-27 22:55

---

## 1. 模块职责与分工边界

| 编号 / 板块 | 负责范围 | 当前状态 | 主要产物 |
| :--- | :--- | :--- | :--- |
| **`D01` 本地 AI 会话与轨迹采集** | WorkBuddy 全量流式 JSONL、DSH 多帧 `.zstd`、Codex (WAL)、Antigravity (`transcript_full`)、OpenClaw (UUID 合并)、MemorySQL (去重) | 已完成 (V2.2) | `scripts/ingest_raw_sources.py`、`scripts/extract_dsh_zstd.mjs`、`scripts/archive_store.py` → `knowledge/lossless_archive.db` |
| **`D02` 云端归档包摄取** | Google Takeout（Gemini Apps / AI Mode / NotebookLM / Keep / Drive / YouTube）、DeepSeek 全量导出、Inbox 长对话切分 | 已完成 (V2.2) | `scripts/ingest_raw_sources.py` → `knowledge/lossless_archive.db` → `output/raw_events.jsonl` |
| **`D03` 统一 PII 脱敏与物理隔离** | PEM / JWT / 12 类密钥前缀 / URI 密码 / GB 11643-1999 身份证 / BIN+Luhn 银行卡 / 手机邮箱 / 运行时路径用户名动态脱敏、`is_external_upload` 分轨 | 已完成 (V2.2) | `scripts/pii_sanitizer.py` + `scripts/refresh_all.py` 12 脚本红线自检门禁 |
| **`D04` 宿主机武器库普查** | 硬件算力、命令行运行时、软件资产去重归类、AI Skills / Plugins / MCP 总账 | 已完成 | `scripts/full_pc_audit.py` → `output/tool_registry.json` |
| **`D05` 磁盘肿胀与明文资产盘点** | 全逻辑盘目录盘点、微信本地明文文件仓（零触碰加密 `.db`）、暴露凭证安全定位、可释放空间清单 | 已完成 | `scripts/full_pc_audit.py` → `output/bloat_manifest.json` |
| **`M3-Vault` 记忆门户与双层 MCP** | Upsert 增量原生 Obsidian 知识库 + `@bitbonsai/mcpvault` + Tier-0 `m2_archive_mcp.py` 无损下钻 + 4 IDE 一键配置器 | 已完成 (V2.2) | `scripts/sync_to_obsidian_vault.py`、`scripts/m2_archive_mcp.py`、`scripts/bootstrap_portable.py` → `vault/` |
| **`Ops-Dream` 物理隔离自省闭环** | 位于 `vault/` 外的 `ops_memory/`：24h+5会话门控抽取 + 4 阶段语义蒸馏协议 + 5 项硬门控校验 | 已完成 (V2.2) | `scripts/dream_extract.py`、`scripts/dream_validate.py`、`ops_memory/{DREAM_CONSOLIDATION_SKILL,HOT_RULES,AGENT_HEALTH,HOT_WARM_COLD_LEDGER}.md` |

> 边界说明：M3 内核链（`C01` `SoulBlock`、`C03` 8 个专用 MCP 工具、`C04` Memory Daemon）、M2 外延（`D06`）以及 `M1 / M4 / M5 / M6` 均归其他独立板块，不由本工作区负责。

---

## 2. 最新导出条数与实盘验证快照（2026-12-16 V2.2）

### 2.1 M2 标准契约（`output/` & 总装中枢 `DataBus(mode="real")` 已回读通过）

| 契约文件 / DataBus 槽位 | 契约模型 | 导出条数 | 关键构成与校验摘要 |
| :--- | :--- | ---: | :--- |
| `output/raw_events.jsonl` (`raw_events`) | `LifeRawEvent` | **2,173** | 原生对话 **2,124** + 外部上传 **49**（`is_external_upload=true`）；含 `archive_session_id` 桥接；覆盖 `2025-02-02 ~ 2026-12-16`；先验泄漏 **0** |
| `output/tool_registry.json` (`tool_registry`) | `ToolEntry` | **130** | 覆盖宿主机运行时、AI IDE/助手、音视频、浏览器、办公与模拟器；含 `redundancy_group` **38** 条 |
| `output/bloat_manifest.json` (`bloat_manifest`) | `BloatItem` | **45** | 合计可释放空间 **36.71 GB**；全部包含 `reclaimable_bytes`、`risk_level`、`suggested_choice` |

### 2.2 `raw_events` & `lossless_archive.db` 按来源桶分布（2,173 会话 / 68,235 无损消息 / 108,155 轨迹）

| 来源桶 (`source_bucket`) | 会话数 | 属性说明 |
| :--- | ---: | :--- |
| WorkBuddy | 538 | 全量流式 JSONL 字节偏移真增量（已过滤 303MB `file-history-snapshot`） |
| DeepSeek | 476 | 原生对话（含 `>=50` 轮长会话窗口切片与 100% 原文） |
| DSH & Claude & Codex | 412 | DSH 多帧 `.zstd` 无损流 + MemorySQL 去重非重叠工具会话与记忆 |
| Gemini & AI Mode | 325 | 原生对话（已过滤 `Visited` 浏览噪音） |
| Codex | 167 | WAL 感知直采 + 原生 `contextCompaction` / `commandExecution` / `mcpToolCall` 轨迹 |
| Antigravity | 106 | 优先 `transcript_full.jsonl` 字节偏移增量 + `tool_calls` / `ERROR_MESSAGE` 轨迹 |
| OpenClaw | 100 | `.jsonl` 与 `.trajectory.jsonl` 同 UUID 合并 + 无损工作区 Markdown |
| NotebookLM | 44 | 外部上传隔离（`is_external_upload=true`） |
| Drive & Keep & YouTube | 5 | 外部上传隔离（`is_external_upload=true`） |

### 2.3 Obsidian Vault (`vault/`) 与双层 MCP 状态

| 指标 | 数值 | 说明 |
| :--- | ---: | :--- |
| Vault 文件总数 (`mcpvault` 实测) | **2,428** | 2,425 篇 `.md` + 3 张 Obsidian 原生 `.base` 多维表，18 个目录（零 Dream 污染） |
| 原生对话节点 (`04_AI对话原生节点/`) | **2,124** | `is_external_upload: false`，全部挂载 `archive_session_id` |
| 外部上传隔离区 (`02_外部上传资料隔离区/`) | **49** | `is_external_upload: true` |
| 稳定专题聚簇 (`01_专题记忆图谱/`) | **28** | 经 `knowledge/topic_cluster_registry.json` 冻结防漂移，已清除旧噪音碎片 |
| 月度时间线 (`03_时间线记忆链/`) | **24** | 覆盖 `2025-02 ~ 2026-12` + `unknown` |
| 磁盘与电脑资产卡 (`05_电脑资产图谱_C盘D盘/`) | **177** | 硬件、运行时、软件清单、AI Skills/MCP、微信明文仓与分盘目录卡 |
| 双层 MCP 接口 | **已就绪** | `@bitbonsai/mcpvault`（宏观图谱）+ `scripts/m2_archive_mcp.py`（无损原文下钻，支持 `--blind-mode`） |

---

## 3. 自动化流水线、测试台架与红线自检记录

* **一键总控入口**：`scripts/refresh_all.py`（默认 `--incremental` 极速刷新，支持 `--full`、`--dream`、`--audit-db`、`--publish-to <instance_dir>`）
* **定时任务安装助手**：`scripts/install_schedule.ps1`（默认 `-DryRun` 预览，`-Install` 注册每日增量与每周 Dream 门控）
* **全套 17 个通用脚本**：`pii_sanitizer.py`、`archive_store.py`、`full_pc_audit.py`、`extract_dsh_zstd.mjs`、`ingest_raw_sources.py`、`universal_connectors.py`、`sync_to_obsidian_vault.py`、`export_to_contracts.py`、`m2_archive_mcp.py`、`bootstrap_portable.py`、`dream_extract.py`、`dream_validate.py`、`dream_agent.py`、`proactive_hooks.py`、`proactive_engine.py`、`truemem_ui.py`、`refresh_all.py`
* **10 套独立单元测试台架 (`tests/`)**：`test_pii_sanitizer.py`、`test_archive_store.py`、`test_incremental_ingest.py`、`test_archive_mcp.py`、`test_vault_upsert.py`、`test_dream_pipeline.py`、`test_dream_agent.py`、`test_truemem_ui.py`、`test_universal_connectors.py`、`test_proactive_engine.py`（共 31 项单测全部通过）
* **盲测隔离红线**：下游 M4 代理严禁读取本仓库根目录历史归档文档及兄弟目录 `ops_memory/`，仅允许消费 `vault/`（经 `MCPVault`）、`m2_archive_mcp.py --blind-mode` 或 `output/` / `DataBus` 三份标准契约文件。
