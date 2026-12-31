# STATUS · TrueMem · 真忆母仓（MyLifeOS M2 数据连接器 D01~D05 & M3-Vault 记忆门户 — v7.0.0）

- **状态**：已完成并准备上线 **`v7.0.0`**（全量 152 份审计重盘 5 阶段整改清零与 V7 正式切换：① **阶段 1 P0 隐私与安全封口**：AWS 线上库明文 CVV/ROOGOO 与旧 `tm_*` 串不可逆脱敏并重建 FTS5 索引，Cloudflare 升级 `Full (Strict)` 并收窄 `/mcp` WAF 放行，`/v1/*` 与 `verify_http.py` 全面 fail-closed、阻断 `qa_sandbox` 访问 `/v1/wuxing/`、彻底根除 `127.0.0.1` 回退并下线 `/workbench/wuxing`；② **阶段 2 治理与路由硬门禁**：新增 3 项治理 MCP 工具 `archive_submit_daily_report`/`archive_query_daily_reports`/`archive_get_team_heartbeats`（共 32 工具）、0 参工具严格拒绝未知键、切片认领防越权隔离、每日每项目 1 次发版节流与离线 >24h/退场席位过滤、总线 `filtered_count` 与 `awaiting_boss_breakdown` 拆解、发单安全词预检与 `#BUG-AUTO` 补标、`HOT_RULES.md` 编号映射表与规则可用性门禁、商业许可 README 对齐；③ **阶段 3 前端确认护栏与提速**：`/ade` 全部状态变更按钮接入 `ConfirmActionDialog`、`SettingsDialog` 补齐退出登录与整库 ZIP 导出、`get_my_work` 消除 5 次重复读盘、`TABLE_EXTENSIONS` 仅标 `.csv/.tsv`；④ **阶段 4 V7 主页切换与单体大瘦身**：主入口 `/` 正式切换为新版 V7 母仓 SPA（老页面保留于 `/legacy` 作 1 个周期应急回退），将 7,364 行 `HTML_PAGE` 剥离至 `apps/web/public/legacy_ui.html`，`scripts/truemem_ui.py` 从 11,151 行直降至 3,790 行（棘轮锁死 3,850 行）；⑤ **阶段 5 数据主权底座**：新增 `plugins/memory_chain/data_sovereignty.py`，支持导入完整性防截断校验、SHA-256 无损导出校验清单与仅限主人的两步审计真删除）
- **本轮目标**：以单一规范大版本 `v7.0.0` 完成历史审计债清零、V7 母仓主入口切换、单体大瘦身与数据主权内核落地，保持 32 项 MCP 工具面稳定、商业许可边界清晰与 ORCA `[R-000]` 零违规。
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
  - **全仓回归与红线自检**：`scripts/check_v7_boundaries.py` 全绿（`scripts/truemem_ui.py` 棘轮收紧至 3,850 行，新增 `[ISLAND_PLUGIN_MODULE]` 反孤岛门禁与 `[ADE_CSS_BARE_HEX]` 主题门禁）、`tests/test_commercial_hygiene.py` 零硬编码零禁用词、`unittest discover -s tests` 全量 **315+ 项单测**通过、Playwright 桌面 + 390px 真浏览器 E2E 门禁全绿并自动归档实证。
- **阻塞项**：无
- **提交的 RFC**：`RFC-V7-REVIEW-VERDICT.md` v1.1（已完成评审并进入 v7.0.0 施工）
- **下一步**：云端异人复核阶段 1~5 交付与真机 390px 验收，持续推进 v7.1 数据主权加密与外部连接器自动接入。
- **最后更新**：2027-01-01 01:15 +08:00

---

## 1. 模块职责与分工边界（v7.0.0 微内核架构）

| 编号 / 板块 | 负责范围 | 当前状态 | 主要产物 |
| :--- | :--- | :--- | :--- |
| **`core/` 契约与基础层** | 公网基址安全解析（生产禁回退 loopback）、核心数据结构与跨器官接口契约 | 已完成 (v7.0.0) | `core/public_url.py`、`core/contracts/` |
| **`plugins/memory_chain/` 记忆主权核** | Tier-0 无损库、导入完整性校验、SHA-256 导出清单、两步审计真删除与对话存证 | 已完成 (v7.0.0) | `plugins/memory_chain/data_sovereignty.py`、`dialogue_provenance.py` |
| **`plugins/org_proactive/` 治理与调度核** | 发版仓镜像同步（自动递增 `build_revision`）、幂等分维度派测、日报/心跳/互审均衡门禁、盲测防串味封口 | 已完成 (v7.0.0) | `plugins/org_proactive/{release_hub,release_test_dispatcher,governance_gates}.py` |
| **`apps/gateway/` & `apps/mcp_tools/`** | Fail-closed `/v1/*` 网关、QA 沙箱隔离、`verify_http` 验真、32 项严格模式 MCP 工具注册与分发 | 已完成 (v7.0.0) | `apps/gateway/{sync_bridge,verify_http}.py`、`apps/mcp_tools/` |
| **`apps/web/` V7 母仓前端** | 主入口 `/` V7 母仓 SPA（光阴年轮/全舰工位/跨设备私传/分页任务大厅/晨间交付/成员画像/历史档案）、确认护栏、移动端 390px 适配与 `/legacy` 应急回退 | 已完成 (v7.0.0) | `apps/web/src/ade/`、`apps/web/public/legacy_ui.html` |
| **`scripts/pii_sanitizer.py` 脱敏与隐私核** | PEM / JWT / 12 类密钥前缀 / URI 密码 / 身份证 / 银行卡 / 手机邮箱 / 直接与非相邻 CVV 安全码不可逆脱敏 | 已完成 (v7.0.0) | `scripts/pii_sanitizer.py` |

---

## 2. v7.0.0 工程门禁与质量验证基线

* **微内核与商业洁净门禁**：`python scripts/check_v7_boundaries.py` 全绿（`core/`、`plugins/`、`apps/` 全部单文件 `<= 500` 行；`scripts/truemem_ui.py` 已从 11,151 行瘦身至 3,790 行，棘轮上限锁死 `3850`）；`tests/test_commercial_hygiene.py` 零硬编码、零私有域名、零禁用词。
* **全量单测与回归台架**：`python -u -X utf8 -m unittest discover -s tests -p "test_*.py"` 全量 **315+ 项单测**通过，覆盖三权自治、工单生命周期、总线防刷屏降噪、哨兵驳回重唤醒、数据主权、32 项 MCP 工具权限/0 参校验、非相邻 CVV 脱敏与发版镜像自动刷新。
* **真浏览器端到端验收**：`tests/e2e_browser_qa.py` 覆盖桌面端 + 390×844 移动端 5-Tab 零溢出与 `>=44px` 触控目标、任务大厅筛选即时刷新、无障碍焦点陷阱与 QA 沙箱零改动生产文件及 403 私传写入口锁定。
* **盲测隔离红线**：下游诊断代理严禁读取非契约历史归档及 `ops_memory/`，仅允许消费脱敏后标准契约输出或经只读隔离入口检索。
