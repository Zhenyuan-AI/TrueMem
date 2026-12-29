# TrueMem v7.0 可热插拔器官插件目录（`plugins/` · O1–O5 专职领地）

每个器官均为独立可运行、独立可单测的插件包，仅通过 `core/contracts` 标准卡口与底盘交互，严禁跨插件私自 `import`：

- `plugins/storage_tenant/`（**O1 · 血液存储与多租户部**）：`truemem_ops.db` SQLite WAL、Per-Tenant 物理隔离、幂等/租约/`append-only` 额度账本；
- `plugins/connectors/` & `plugins/memory_chain/`（**O2 · 数据采集与记忆海马体部**）：18+ 平台连接器子插件、脱敏、FTS5/向量检索与 `SoulBlock` 因果链；
- `plugins/wuxing_diagnosis/`（**O3 · 阴阳五行基因与诊断部**）：神仙客五行发动机（支持独立加密拆分、师门数据热加载与无限代际升级）+ `/workbench/wuxing` 独立试验台；
- `plugins/prescription_gate/`（**O4 · 万物药库与安全免疫部**）：四维万物药库配伍、来源防伪、内置 TOTP 与零免责 `PermissionGate`；
- `plugins/org_proactive/`（**O5 · 组织生态与研发流水线部**）：五维协作积木、TBP 总线、`T0–T3` 信任准入、70/30 主动脉冲与 `#PR-MERGE` 并行研发调度。
