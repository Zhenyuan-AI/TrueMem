#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""1-RTT Bootstrap & Cursor-Paginated Read Gateway (apps/gateway/bootstrap_http.py).

Pure ASGI 3.0 endpoints mounted at:
- GET /v1/bootstrap      -> 1-RTT aggregate for /ade first paint (ETag + 304 support)
- GET /v1/tickets/page   -> SQLite WAL cursor-paginated tickets (?limit=50&cursor=&state=&assignee=&q=)
- GET /v1/personas/page  -> SQLite-backed cursor-paginated personas & credit ledger
- GET /v1/alumni/page    -> Cursor-paginated offboarded alumni dossiers
- GET /v1/bus/page       -> Cursor-paginated team bus messages (newest-first, optional ack filter)
"""

from __future__ import annotations

import hmac
import json
import time
from pathlib import Path
from typing import Any, Callable, Coroutine
from urllib.parse import parse_qs

from plugins.org_proactive.cloud_inbox_queue import get_sentinel_health
from plugins.org_proactive.department_roster import list_departments
from plugins.org_proactive.personal_transfer import list_transfers
from plugins.storage_tenant.hot_read_pagination import (
    compute_ops_etag,
    query_alumni_page,
    query_bus_page,
    query_personas_page,
    query_rings_summary,
    query_tickets_page,
)

ASGIReceive = Callable[[], Coroutine[Any, Any, dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Coroutine[Any, Any, None]]


def _read_version() -> str:
    vp = Path(__file__).resolve().parent.parent.parent / "VERSION"
    try:
        return vp.read_text(encoding="utf-8").strip() or "0.0.0"
    except OSError:
        return "0.0.0"


def _int_param(qs: dict[str, list[str]], key: str, default: int, lo: int, hi: int) -> int:
    try:
        val = int((qs.get(key) or [str(default)])[0])
    except ValueError:
        val = default
    return max(lo, min(val, hi))


def _str_param(qs: dict[str, list[str]], key: str, default: str = "") -> str:
    return str((qs.get(key) or [default])[0]).strip()


class BootstrapGatewayApp:
    def __init__(self, ops_dir: Any, *, internal_token: str | None = None) -> None:
        self.ops_dir = Path(ops_dir)
        self.internal_token = (internal_token or "").strip() or None

    def _authorized(self, headers: dict[str, str]) -> bool:
        if not self.internal_token:
            return False
        auth_h = headers.get("authorization", "").strip()
        cand = auth_h[7:].strip() if auth_h.lower().startswith("bearer ") else ""
        return bool(cand) and hmac.compare_digest(cand, self.internal_token)

    async def _send_json(
        self,
        send: ASGISend,
        status: int,
        payload: dict[str, Any],
        *,
        etag: str = "",
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs: list[tuple[bytes, bytes]] = [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"content-length", str(len(raw)).encode("ascii")),
            (b"cache-control", b"private, max-age=0, must-revalidate"),
        ]
        if etag:
            hdrs.append((b"etag", etag.encode("ascii")))
        await send({"type": "http.response.start", "status": status, "headers": hdrs})
        await send({"type": "http.response.body", "body": raw, "more_body": False})

    async def _send_304(self, send: ASGISend, etag: str) -> None:
        hdrs = [
            (b"etag", etag.encode("ascii")),
            (b"cache-control", b"private, max-age=0, must-revalidate"),
        ]
        await send({"type": "http.response.start", "status": 304, "headers": hdrs})
        await send({"type": "http.response.body", "body": b"", "more_body": False})

    async def __call__(self, scope: dict[str, Any], receive: ASGIReceive, send: ASGISend) -> None:
        if scope.get("type") != "http":
            return
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "")).rstrip("/")
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if not self._authorized(headers):
            await self._send_json(send, 401, {"ok": False, "error": "unauthorized"})
            return
        if method != "GET":
            await self._send_json(send, 405, {"ok": False, "error": "method not allowed"})
            return

        role = headers.get("x-truemem-role", "").strip().lower() or "worker"
        qs_raw = bytes(scope.get("query_string") or b"").decode("utf-8", errors="replace")
        qs = parse_qs(qs_raw)
        inm = headers.get("if-none-match", "").strip()
        etag = compute_ops_etag(self.ops_dir, extra=f"{path}?{qs_raw}|{role}")
        if inm and inm == etag:
            await self._send_304(send, etag)
            return

        if path == "/v1/bootstrap":
            t0 = time.perf_counter()
            t_lim = _int_param(qs, "ticket_limit", 50, 1, 200)
            p_lim = _int_param(qs, "persona_limit", 20, 1, 100)
            t_state = _str_param(qs, "ticket_state", "active")
            tickets_page = query_tickets_page(self.ops_dir, state=t_state, limit=t_lim)
            personas_page = query_personas_page(self.ops_dir, limit=p_lim)
            alumni_summary = (
                {"total": 0, "items": [], "restricted": True}
                if role != "owner"
                else (lambda ap: {"total": ap["total"], "items": ap["items"]})(query_alumni_page(self.ops_dir, limit=20))
            )
            rings_summary = query_rings_summary(self.ops_dir)
            depts = list_departments(self.ops_dir)
            sentinel = get_sentinel_health(self.ops_dir)
            transfers_count = 0
            if role == "owner":
                try:
                    tr_res = list_transfers(self.ops_dir)
                    transfers_count = len(tr_res.get("items") or []) if isinstance(tr_res, dict) else 0
                except Exception:
                    transfers_count = 0
            payload = {
                "ok": True,
                "schema": "truemem.bootstrap.v1",
                "server_version": _read_version(),
                "role": role,
                "etag": etag,
                "sentinel_health": sentinel,
                "departments": depts.get("departments") if isinstance(depts, dict) else [],
                "tickets_page": tickets_page,
                "personas_page": personas_page,
                "alumni_summary": alumni_summary,
                "rings_summary": rings_summary,
                "personal_transfer_count": transfers_count,
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
            await self._send_json(send, 200, payload, etag=etag)
            return

        if path == "/v1/tickets/page":
            res = query_tickets_page(
                self.ops_dir,
                state=_str_param(qs, "state"),
                assignee=_str_param(qs, "assignee"),
                priority=_str_param(qs, "priority"),
                kind=_str_param(qs, "kind"),
                q=_str_param(qs, "q"),
                limit=_int_param(qs, "limit", 50, 1, 200),
                cursor=_str_param(qs, "cursor"),
            )
            await self._send_json(send, 200, res, etag=etag)
            return

        if path == "/v1/personas/page":
            res = query_personas_page(
                self.ops_dir,
                q=_str_param(qs, "q"),
                dept=_str_param(qs, "dept"),
                grade=_str_param(qs, "grade"),
                limit=_int_param(qs, "limit", 20, 1, 100),
                cursor=_str_param(qs, "cursor"),
            )
            await self._send_json(send, 200, res, etag=etag)
            return

        if path == "/v1/alumni/page":
            if role != "owner":
                await self._send_json(send, 403, {"ok": False, "error": "owner-only alumni archive access"})
                return
            res = query_alumni_page(
                self.ops_dir,
                q=_str_param(qs, "q"),
                limit=_int_param(qs, "limit", 20, 1, 100),
                cursor=_str_param(qs, "cursor"),
            )
            await self._send_json(send, 200, res, etag=etag)
            return

        if path == "/v1/bus/page":
            hide_ack = _str_param(qs, "hide_ack", "1") not in ("0", "false", "no")
            res = query_bus_page(
                self.ops_dir,
                recipient=_str_param(qs, "recipient"),
                hide_ack=hide_ack,
                limit=_int_param(qs, "limit", 40, 1, 100),
                cursor=_str_param(qs, "cursor"),
            )
            await self._send_json(send, 200, res, etag=etag)
            return

        await self._send_json(send, 404, {"ok": False, "error": "not found"})
