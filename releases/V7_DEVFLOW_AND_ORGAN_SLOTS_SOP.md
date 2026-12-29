# TrueMem v7.0 并线研发闭环与 8 大器官新人扩容插槽 SOP（Stage 0.5 合入定版）

> 来源：O5 分部主责交付（`TK-4D609C` / `#PR-MERGE TK-6E601C`，经云端异人初审后由 K0 总装合入主干）。

## 一、最小并线研发闭环（本地 2~3 席 × 云端 19→100+ 席）
1. **领切片**：各分部成员领办独立小切片（标明目标器官目录、契约版本与 `base_commit`）；
2. **云端编码与自测**：在本人子仓 `pr/<slug>/` 写入变更代码、单测与 `PR_DESC.md`（必填：改了什么 / 为什么 / 验收方法 / 影响器官 / 回滚方式）；
3. **提交 `#PR-MERGE` 并经云端异人初审**：由 `O7 裁判部` 或指定验收席（`reviewer != 作者`）核验，不达标直接在云端打回原切片修补（零本地算力消耗）；
4. **本地 K0 批量合入与 CI 发布**：本地总装席按批合入过审熟单，运行单测 + 边界门禁（`scripts/check_v7_boundaries.py`）+ `git push main` 走 GitHub Actions 全量测试与 Playwright 门禁自动部署；
5. **镜像刷新后复测关单**：云端验收席确认上线生效并关闭对应工单。

## 二、净土区模块单向依赖与单文件红线（已代码化进 `scripts/check_v7_boundaries.py`）
1. **严格单向依赖**：`apps/` → `plugins/` → `core/contracts/`；`core/` 严禁反向引用 `plugins/` 或 `apps/`；各器官插件之间严禁跨目录直引内部实现，只能通过 `core/contracts` 标准卡口通信；
2. **单文件硬上限**：净土区（`core/`、`plugins/`、`apps/`）任意源码文件不超过 **500 行**（生成文件/夹具白名单须在 `PR_DESC.md` 声明）；
3. **新老隔离**：新功能一律写进净土区，旧 `scripts/` 仅保兼容与紧急修复；
4. **零硬编码与零明文密钥**：严禁写入自然人姓名、私有域名、固定盘符路径或明文密钥。

## 三、8 大器官分部新人扩容插槽清单（面向 40→100+ 团队持续增员）
| 分部 | 专属代码领地 | 首个热身切片类型 |
|---|---|---|
| **K0 底盘与总装** | `core/kernel/` + `core/contracts/` | 契约文档校对 / 类型单测补齐 |
| **O1 血液存储与多租户** | `plugins/storage_tenant/` | SQLite DDL / 双写对账与租户负向测试 |
| **O2 采集与记忆海马体** | `plugins/connectors/` + `plugins/memory_chain/` | 平台连接器子包 / `SoulBlock` 映射核验 |
| **O3 阴阳五行与诊断** | `plugins/wuxing_diagnosis/` | 历法确定性夹具 / 独立试验台用例 |
| **O4 万物药库与安全免疫** | `plugins/prescription_gate/` | `PermissionGate` 绕过攻击复测 / 药库规则表 |
| **O5 组织生态与研发流水线** | `plugins/org_proactive/` | 协作配方单测 / CI 边界规则维护 |
| **O6 跨端 TS 界面与网关** | `apps/web/` + `apps/gateway/` | TS 组件切片 / OAuth 2.1 与 WebSocket 网关用例 |
| **O7 独立性能与质量裁判** | `tests/{unit,perf,e2e}/` | `Server-Timing` 基线审计 / 商业五门禁自动化 |

### 新人入职 5 步检查清单
- [ ] 确认所属器官分部、代码领地与主责对接人；
- [ ] 完成 `archive_get_my_work` 首次打卡与 `org_update_persona` 画像登记；
- [ ] 认领本分部第一张非核心小切片；
- [ ] 归档 `pr/` 交付物 + `PR_DESC.md` 并提 `#PR-MERGE` 过云端异人初审；
- [ ] 合并上线后完成复测回执并闭环关单。
