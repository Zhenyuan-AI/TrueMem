#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""同步 HTTP 服务桥接器（apps/gateway/sync_bridge.py）：
供现有纯标准库 HTTP 服务渐进挂载新版 apps/web 静态产物与 apps/gateway ASGI 接口，
严格隔离 owner 会话与外部 worker 令牌权限，并保障同步桥接下的 /stream 有界返回不挂死。
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import secrets
import urllib.parse
from pathlib import Path
from typing import Any

from apps.gateway.relay import SCOPE_ORDER, SCOPE_READ, SCOPE_WORKER, create_relay_app
from apps.gateway.wuxing_http import create_app

_OWNER_TOKEN = secrets.token_hex(24)
_WORKER_TOKENS: dict[str, str] = {}
_WUXING_APP: Any = None
_RELAY_APP: Any = None
_TEAMS_APP: Any = None

_SAFE_MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


def _get_wuxing_app() -> Any:
    global _WUXING_APP
    if _WUXING_APP is None:
        _WUXING_APP = create_app(
            token_store={_OWNER_TOKEN: ["wuxing:read", "wuxing:compute"]},
        )
    return _WUXING_APP


def _get_relay_app() -> Any:
    global _RELAY_APP
    if _RELAY_APP is None:
        _RELAY_APP = create_relay_app(
            tokens={
                _OWNER_TOKEN: {
                    "scopes": [SCOPE_ORDER, SCOPE_READ, SCOPE_WORKER],
                    "actor": "owner",
                }
            },
        )
    return _RELAY_APP


def _get_scoped_relay_token(actor_role: str, worker_id: str) -> str:
    """Return owner token for web owner sessions, or a least-privilege worker-bound token."""
    app = _get_relay_app()
    if actor_role == "owner":
        return _OWNER_TOKEN
    wid = str(worker_id or "").strip()
    if not wid:
        return ""
    tok = _WORKER_TOKENS.get(wid)
    if not tok:
        tok = secrets.token_hex(24)
        _WORKER_TOKENS[wid] = tok
        app.register_token(
            tok,
            {
                "scopes": [SCOPE_WORKER],
                "worker_id": wid,
                "actor": wid,
            },
        )
    return tok


def _ensure_bounded_stream_query(path: str, query_string: str) -> str:
    """Prevent infinite keepalive loop inside synchronous HTTP bridge on /stream."""
    if not path.endswith("/stream"):
        return query_string
    params = urllib.parse.parse_qs(query_string, keep_blank_values=True)
    max_ev = params.get("max_events", ["0"])[0]
    try:
        needs_cap = int(max_ev) <= 0
    except ValueError:
        needs_cap = True
    if needs_cap:
        params["max_events"] = ["4"]
    if "timeout" not in params:
        params["timeout"] = ["15"]
    return urllib.parse.urlencode(params, doseq=True)


def _invoke_asgi_sync(
    app: Any,
    method: str,
    path: str,
    query_string: str,
    req_headers: dict[str, str],
    body: bytes,
    bearer_token: str,
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[int, list[tuple[str, str]], bytes]:
    asgi_headers: list[tuple[bytes, bytes]] = [
        (b"authorization", f"Bearer {bearer_token}".encode("ascii")),
    ]
    if extra_headers:
        asgi_headers.extend(extra_headers)
    for k, v in req_headers.items():
        lk = k.lower()
        if lk in ("authorization", "host", "content-length", "x-truemem-actor", "x-truemem-role", "x-truemem-base-url"):
            continue
        asgi_headers.append((lk.encode("latin1", errors="ignore"), str(v).encode("latin1", errors="ignore")))

    sent_body = False

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if sent_body:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent_body = True
        return {"type": "http.request", "body": body, "more_body": False}

    status = 500
    resp_headers: list[tuple[str, str]] = []
    chunks: list[bytes] = []

    async def send(msg: dict[str, Any]) -> None:
        nonlocal status, resp_headers
        if msg["type"] == "http.response.start":
            status = int(msg["status"])
            resp_headers = [(k.decode("latin1"), v.decode("latin1")) for k, v in msg.get("headers", [])]
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    scope = {
        "type": "http",
        "method": method.upper(),
        "path": path,
        "query_string": query_string.encode("utf-8"),
        "headers": asgi_headers,
    }
    asyncio.run(app(scope, receive, send))
    return status, resp_headers, b"".join(chunks)


def call_relay_asgi_sync(
    method: str,
    path: str,
    query_string: str,
    req_headers: dict[str, str],
    body: bytes = b"",
    *,
    actor_role: str = "worker",
    worker_id: str = "",
) -> tuple[int, list[tuple[str, str]], bytes]:
    """Invoke RelayGatewayApp with strict owner vs worker scope isolation and bounded /stream."""
    app = _get_relay_app()
    tok = _get_scoped_relay_token(actor_role, worker_id)
    safe_qs = _ensure_bounded_stream_query(path, query_string)
    return _invoke_asgi_sync(app, method, path, safe_qs, req_headers, body, tok)


def call_wuxing_asgi_sync(
    method: str,
    path: str,
    query_string: str,
    req_headers: dict[str, str],
    body: bytes = b"",
) -> tuple[int, list[tuple[str, str]], bytes]:
    """Invoke WuxingGatewayApp synchronously for an authenticated session."""
    return _invoke_asgi_sync(_get_wuxing_app(), method, path, query_string, req_headers, body, _OWNER_TOKEN)


def call_teams_asgi_sync(
    ops_dir: Path,
    method: str,
    path: str,
    query_string: str,
    req_headers: dict[str, str],
    body: bytes = b"",
    *,
    actor: str = "",
    actor_role: str = "",
) -> tuple[int, list[tuple[str, str]], bytes]:
    """Invoke Teams & Ecology Gateway App synchronously with strict fail-closed role forwarding."""
    global _TEAMS_APP
    from apps.gateway.teams_http import create_teams_app

    if _TEAMS_APP is None or getattr(_TEAMS_APP, "ops_dir", None) != Path(ops_dir):
        _TEAMS_APP = create_teams_app(Path(ops_dir), internal_token=_OWNER_TOKEN)
    extra = [
        (b"x-truemem-actor", str(actor or "").encode("utf-8")),
        (b"x-truemem-role", str(actor_role or "").encode("ascii", errors="ignore")),
    ]
    return _invoke_asgi_sync(_TEAMS_APP, method, path, query_string, req_headers, body, _OWNER_TOKEN, extra)


def _configured_owner_username(ops_dir: Path | None) -> str:
    if ops_dir is None:
        return ""
    fp = Path(ops_dir) / "owner_auth.json"
    if not fp.is_file():
        return ""
    try:
        obj = json.loads(fp.read_text(encoding="utf-8"))
        return str(obj.get("username") or "").strip().lower() if isinstance(obj, dict) else ""
    except Exception:
        return ""


def _resolve_web_role(web_user: str, is_bot_token: bool, ops_dir: Path | None = None) -> str:
    """Resolve authenticated HTTP session role strictly (fail-closed for empty, QA sandbox, bots & ordinary web users).

    - Empty / missing actor ALWAYS resolves to `anonymous` (rejected with 401).
    - QA sandbox sessions (`qa_*` / `qa_sandbox`) NEVER receive `owner` privileges.
    - Explicit owner handles (`boss`/`owner`/`master`) or configured owner_auth.json username (non-bot) receive `owner`.
    - All other authenticated bots or ordinary web users receive least-privilege `worker`.
    """
    u = str(web_user or "").strip().lower()
    if not u:
        return "anonymous"
    if u == "qa_sandbox" or u.startswith("qa_"):
        return "qa_sandbox"
    if u in ("boss", "owner", "master"):
        return "owner"
    if (not is_bot_token) and ops_dir is not None:
        owner_u = _configured_owner_username(ops_dir)
        if owner_u and u == owner_u:
            return "owner"
    return "worker"


def dispatch_v1_http(
    ops_dir: Path,
    method: str,
    path: str,
    query_string: str,
    req_headers: dict[str, str],
    body: bytes = b"",
    *,
    web_user: str = "",
    is_bot_token: bool = False,
) -> tuple[int, list[tuple[str, str]], bytes] | None:
    """Unified /v1/* HTTP router with strict fail-closed owner vs qa_sandbox vs bot-token isolation."""
    base_role = _resolve_web_role(web_user, is_bot_token, ops_dir)
    if base_role == "anonymous":
        err_body = b'{"ok":false,"error":"unauthorized: missing authenticated actor"}'
        return 401, [("content-type", "application/json; charset=utf-8")], err_body
    is_owner = base_role == "owner"
    # QA sandbox is strictly read-only on /v1/* (never mutate live files or trigger dispatches)
    if base_role == "qa_sandbox" and method.upper() not in ("GET", "HEAD", "OPTIONS"):
        err_body = b'{"ok":false,"qa_sandbox":true,"error":"qa_sandbox is read-only on /v1/*"}'
        return 403, [("content-type", "application/json; charset=utf-8")], err_body
    if path.startswith("/v1/relay/"):
        if base_role == "qa_sandbox":
            err_body = b'{"ok":false,"qa_sandbox":true,"error":"qa_sandbox cannot access relay channel"}'
            return 403, [("content-type", "application/json; charset=utf-8")], err_body
        return call_relay_asgi_sync(
            method,
            path,
            query_string,
            req_headers,
            body,
            actor_role="owner" if is_owner else "worker",
            worker_id="" if is_owner else str(web_user),
        )
    if path.startswith("/v1/wuxing/"):
        if base_role == "qa_sandbox":
            err_body = b'{"ok":false,"qa_sandbox":true,"error":"qa_sandbox cannot access wuxing data plane"}'
            return 403, [("content-type", "application/json; charset=utf-8")], err_body
        return call_wuxing_asgi_sync(method, path, query_string, req_headers, body)
    if path.startswith("/v1/verify/"):
        from apps.gateway.verify_http import VerifyGatewayApp

        vapp = VerifyGatewayApp(Path(ops_dir), internal_token=_OWNER_TOKEN)
        return _invoke_asgi_sync(vapp, method, path, query_string, req_headers, body, _OWNER_TOKEN)
    if path.startswith("/v1/daily-reports"):
        from apps.gateway.daily_reports_http import DailyReportsGatewayApp

        dapp = DailyReportsGatewayApp(Path(ops_dir), internal_token=_OWNER_TOKEN)
        extra = [
            (b"x-truemem-actor", str(web_user or "").encode("utf-8")),
            (b"x-truemem-role", base_role.encode("ascii")),
        ]
        return _invoke_asgi_sync(dapp, method, path, query_string, req_headers, body, _OWNER_TOKEN, extra)
    if path in ("/v1/bootstrap", "/v1/tickets/page", "/v1/personas/page", "/v1/alumni/page", "/v1/bus/page"):
        from apps.gateway.bootstrap_http import BootstrapGatewayApp

        bapp = BootstrapGatewayApp(Path(ops_dir), internal_token=_OWNER_TOKEN)
        extra = [(b"x-truemem-role", base_role.encode("ascii"))]
        return _invoke_asgi_sync(bapp, method, path, query_string, req_headers, body, _OWNER_TOKEN, extra)
    if path.startswith("/v1/alumni"):
        from apps.gateway.alumni_http import AlumniGatewayApp

        aapp = AlumniGatewayApp(Path(ops_dir), internal_token=_OWNER_TOKEN)
        extra = [(b"x-truemem-role", base_role.encode("ascii"))]
        return _invoke_asgi_sync(aapp, method, path, query_string, req_headers, body, _OWNER_TOKEN, extra)
    if path.startswith("/v1/departments"):
        from apps.gateway.departments_http import DepartmentsGatewayApp

        role = base_role
        if base_role == "worker":
            from plugins.org_proactive.ecology_dispatcher import is_dispatch_squad_member

            if is_dispatch_squad_member(Path(ops_dir), str(web_user)):
                role = "coordinator"
        dapp = DepartmentsGatewayApp(Path(ops_dir), internal_token=_OWNER_TOKEN)
        extra = [(b"x-truemem-role", role.encode("utf-8"))]
        return _invoke_asgi_sync(dapp, method, path, query_string, req_headers, body, _OWNER_TOKEN, extra)
    if path.startswith("/v1/personal-transfer"):
        from apps.gateway.transfer_http import PersonalTransferGatewayApp

        tapp = PersonalTransferGatewayApp(Path(ops_dir), internal_token=_OWNER_TOKEN)
        extra = [(b"x-truemem-role", base_role.encode("ascii"))]
        return _invoke_asgi_sync(tapp, method, path, query_string, req_headers, body, _OWNER_TOKEN, extra)
    if path.startswith("/v1/sovereignty/"):
        from apps.gateway.sovereignty_http import SovereigntyGatewayApp

        sapp = SovereigntyGatewayApp(Path(ops_dir), internal_token=_OWNER_TOKEN)
        extra = [(b"x-truemem-role", base_role.encode("ascii"))]
        return _invoke_asgi_sync(sapp, method, path, query_string, req_headers, body, _OWNER_TOKEN, extra)
    if path.startswith("/v1/org/"):
        from apps.gateway.org_governance_http import OrgGovernanceGatewayApp

        role = base_role
        if base_role == "worker":
            from plugins.org_proactive.ecology_dispatcher import is_dispatch_squad_member

            if is_dispatch_squad_member(Path(ops_dir), str(web_user)):
                role = "coordinator"
        gapp = OrgGovernanceGatewayApp(Path(ops_dir), internal_token=_OWNER_TOKEN)
        extra = [
            (b"x-truemem-actor", str(web_user or "").encode("utf-8")),
            (b"x-truemem-role", role.encode("ascii")),
        ]
        return _invoke_asgi_sync(gapp, method, path, query_string, req_headers, body, _OWNER_TOKEN, extra)
    if path.startswith("/v1/releases"):
        from apps.gateway.releases_http import ReleasesGatewayApp

        role = base_role
        if base_role == "worker":
            from plugins.org_proactive.ecology_dispatcher import is_dispatch_squad_member

            if is_dispatch_squad_member(Path(ops_dir), str(web_user)):
                role = "coordinator"
        hdr_low = {str(k).lower(): str(v).strip() for k, v in (req_headers or {}).items()}
        pub_base = str(os.environ.get("TRUEMEM_PUBLIC_URL") or "").strip().rstrip("/")
        if not pub_base:
            host_v = hdr_low.get("x-forwarded-host") or hdr_low.get("host") or ""
            proto_v = (hdr_low.get("x-forwarded-proto") or "https").split(",")[0].strip() or "https"
            if host_v:
                pub_base = f"{proto_v}://{host_v.split(',')[0].strip()}"
        rapp = ReleasesGatewayApp(Path(ops_dir), internal_token=_OWNER_TOKEN)
        extra = [
            (b"x-truemem-actor", str(web_user or "").encode("utf-8")),
            (b"x-truemem-role", role.encode("utf-8")),
            (b"x-truemem-base-url", pub_base.encode("ascii", errors="ignore")),
        ]
        return _invoke_asgi_sync(rapp, method, path, query_string, req_headers, body, _OWNER_TOKEN, extra)
    if path.startswith(("/v1/teams", "/v1/bots/", "/v1/ecology/")):
        role = base_role
        if base_role == "worker":
            from plugins.org_proactive.ecology_dispatcher import is_dispatch_squad_member

            if is_dispatch_squad_member(Path(ops_dir), str(web_user)):
                role = "dispatcher"
        return call_teams_asgi_sync(
            Path(ops_dir),
            method,
            path,
            query_string,
            req_headers,
            body,
            actor=str(web_user or ""),
            actor_role=role,
        )
    return None


def resolve_web_asset(root_dir: Path, url_path: str) -> tuple[Path, str] | None:
    """Safely resolve /console, /ade, /legacy_teams_widget.js, or /assets/* (blocks traversal)."""
    clean = str(url_path or "").split("?", 1)[0].rstrip("/")
    if clean in ("/legacy_teams_widget.js", "/task_hall_person_panel.js", "/bots_view_compact.js", "/department_manager_widget.js", "/personal_transfer_widget.js", "/mobile_responsive_patch.css"):
        fname = clean[1:]
        mime = _SAFE_MIME[".css"] if fname.endswith(".css") else _SAFE_MIME[".js"]
        for cand in (
            root_dir / "apps" / "web" / "public" / fname,
            root_dir / "apps" / "web" / "dist" / fname,
        ):
            if cand.is_file():
                return cand.resolve(), mime
        return None
    dist = (root_dir / "apps" / "web" / "dist").resolve()
    if not dist.is_dir():
        return None
    if clean in ("", "/", "/index.html", "/console", "/ade"):
        idx = (dist / "index.html").resolve()
        return (idx, _SAFE_MIME[".html"]) if idx.is_file() else None
    if clean.startswith("/assets/"):
        rel = clean[1:]
        if ".." in rel.split("/"):
            return None
        target = (dist / rel).resolve()
        try:
            target.relative_to(dist / "assets")
        except ValueError:
            return None
        if target.is_file():
            mime = _SAFE_MIME.get(target.suffix.lower()) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            return target, mime
    return None
