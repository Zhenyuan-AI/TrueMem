# TrueMem v7.0 微内核底盘（`core/` · K0 领地）

本目录为 TrueMem v7.0 Monorepo 的 **K0 微内核底盘与全局强类型契约净土区**（对标 Orca `src/shared` + 微内核宿主，单文件上限 ≤ 500 行，禁止反向 `import` 外围 `plugins/` 或 `apps/`）：

- `core/contracts/`：全局强类型数据结构、插件接口卡口（`IWuxingEngine` / `IDoctrineProvider` / `ILifeConnector` / `IMemoryEngine` / `IStorageRepo`）与 Schema 单一事实源；
- `core/kernel/`：异步微内核插件生命周期宿主（`register` / `health` / `dispose`）与多租户上下文注入。
