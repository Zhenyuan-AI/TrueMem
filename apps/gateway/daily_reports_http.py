#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unified Team Daily Check-In & Efficiency HTTP Gateway (apps/gateway/daily_reports_http.py).

Pure ASGI 3.0 endpoint mounted at /v1/daily-reports:
- GET  /v1/daily-reports?date=YYYY-MM-DD&agent=...&days=7 -> 3-layer Boss view (alerts / summary / entries)
- POST /v1/daily-reports -> upsert 1 compact daily entry per (agent, date)
"""

from __future__ import annotations

import hmac
import json
from pathlib import Path
from typing import Any, Callable, Coroutine
from urllib.parse import parse_qs

from plugins.org_proactive.daily_checkin_board import query_daily_reports, submit_daily_report

ASGIReceive = Callable[[], Coroutine[Any, Any, dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Coroutine[Any, Any, None]]


class DailyReportsGatewayApp:
    def __init__(self, ops_dir: Any, *, internal_token: str | None = None) -> None:
        self.ops_dir = Path(ops_dir)
        self.internal_token = (internal_token or "").strip() or None

    def _authorized(self, headers: dict[str, str]) -> bool:
        if not self.internal_token:
            return False
        auth_h = headers.get("authorization", "").strip()
        cand = auth_h[7:].strip() if auth_h.lower().startswith("bearer ") else ""
        return bool(cand) and hmac.compare_digest(cand, self.internal_token)

    async def _send_json(self, send: ASGISend, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(raw)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        })
        await send({"type": "http.response.body", "body": raw, "more_body": False})

    async def _read_body(self, receive: ASGIReceive) -> bytes:
        chunks: list[bytes] = []
        while True:
            msg = await receive()
            chunks.append(msg.get("body", b""))
            if not msg.get("more_body", False):
                break
        return b"".join(chunks)

    async def __call__(self, scope: dict[str, Any], receive: ASGIReceive, send: ASGISend) -> None:
        if scope.get("type") != "http":
            return
        method = str(scope.get("method", "GET")).upper()
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if not self._authorized(headers):
            await self._send_json(send, 401, {"ok": False, "error": "unauthorized"})
            return
        try:
            if method == "GET":
                qs = parse_qs(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
                date_str = (qs.get("date") or [""])[0].strip()
                agent = (qs.get("agent") or [""])[0].strip()
                days = int((qs.get("days") or ["7"])[0] or 7)
                res = query_daily_reports(self.ops_dir, date_str=date_str, agent=agent, days=days)
                alerts = [
                    {"agent": e["agent"], "date": e["date"], "blocked_on": e["blocked_on"]}
                    for e in res["entries"]
                    if str(e.get("blocked_on") or "").strip() not in ("", "无", "none", "-")
                ]
                res["alerts"] = alerts
                await self._send_json(send, 200, res)
                return
            if method == "POST":
                role = headers.get("x-truemem-role", "").strip().lower()
                if role == "qa_sandbox":
                    await self._send_json(send, 403, {"ok": False, "error": "qa_sandbox is read-only"})
                    return
                raw = await self._read_body(receive)
                body = json.loads(raw.decode("utf-8")) if raw else {}
                actor = headers.get("x-truemem-actor", "").strip()
                agent_name = str(body.get("agent") or actor or "").strip()
                res = submit_daily_report(
                    self.ops_dir,
                    agent=agent_name,
                    done_today=str(body.get("done_today") or ""),
                    blocked_on=str(body.get("blocked_on") or ""),
                    next_tomorrow=str(body.get("next_tomorrow") or ""),
                    date_str=str(body.get("date") or ""),
                    poll_rounds=int(body.get("poll_rounds") or 0),
                    idle_rounds=int(body.get("idle_rounds") or 0),
                    productive_rounds=int(body.get("productive_rounds") or 0),
                    quota_used_pct=body.get("quota_used_pct"),
                )
                await self._send_json(send, 200, res)
                return
            await self._send_json(send, 405, {"ok": False, "error": "method not allowed"})
        except ValueError as exc:
            await self._send_json(send, 400, {"ok": False, "error": str(exc)})
        except Exception:
            await self._send_json(send, 500, {"ok": False, "error": "daily report request failed"})
