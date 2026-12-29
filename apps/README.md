# TrueMem v7.0 跨端应用与网关目录（`apps/` · O6 专职领地）

- `apps/web/`：现代 **TypeScript + Vite** 组件化跨端前端（一套源码同时支撑 Web 云端页、Tauri v2 桌面壳与手机自适应视图，取代旧 `scripts/truemem_ui.py`）；
- `apps/gateway/`：异步 ASGI 路由网关 + OAuth 2.1 (PKCE) + Streamable HTTP MCP 入口（取代旧 `scripts/mcp_http_server.py` 单体路由）。
