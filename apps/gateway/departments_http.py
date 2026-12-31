#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Commercial Department Roster & Rollout Policy HTTP Gateway (apps/gateway/departments_http.py).

Pure ASGI 3.0 endpoints mounted at /v1/departments*:
- GET  /v1/departments                -> list departments, unassigned members, rollout_policy
- POST /v1/departments                -> create/update department (owner / coordinator)
- POST /v1/departments/assign         -> batch assign members to department (owner / coordinator)
- POST /v1/departments/archive        -> soft-archive department (owner only)
- POST /v1/departments/rollout-policy -> update rollout sampling policy (owner / coordinator)
"""

from __future__ import annotations

import hmac
import json
from pathlib import Path
from typing import Any, Callable, Coroutine

from plugins.org_proactive.department_roster import (
    archive_department,
    assign_members_to_department,
    list_departments,
    upsert_department,
)
from plugins.org_proactive.rollout_policy import load_rollout_policy, save_rollout_policy

ASGIReceive = Callable[[], Coroutine[Any, Any, dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Coroutine[Any, Any, None]]


class DepartmentsGatewayApp:
    def __init__(self, ops_dir: Any, *, internal_token: str | None = None) -> None:
        self.ops_dir = Path(ops_dir)
        self.internal_token = (internal_token or "").strip() or None

    def _authorized(self, headers: dict[str, str]) -> bool:
        if not self.internal_token:
            return False
        auth_h = headers.get("authorization", "").strip()
        cand = auth_h[7:].strip() if auth_h.lower().startswith("bearer ") else ""
        return bool(cand) and hmac.compare_digest(cand, self.internal_token)

    async def _read_json(self, receive: ASGIReceive) -> dict[str, Any]:
        chunks: list[bytes] = []
        while True:
            msg = await receive()
            body = msg.get("body", b"")
            if body:
                chunks.append(body)
            if not msg.get("more_body", False):
                break
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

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

    async def __call__(self, scope: dict[str, Any], receive: ASGIReceive, send: ASGISend) -> None:
        if scope.get("type") != "http":
            return
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "")).rstrip("/")
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if not self._authorized(headers):
            await self._send_json(send, 401, {"ok": False, "error": "unauthorized"})
            return
        role = headers.get("x-truemem-role", "").strip().lower() or "worker"

        try:
            if method == "GET" and path == "/v1/departments":
                data = list_departments(self.ops_dir)
                data["rollout_policy"] = load_rollout_policy(self.ops_dir)
                await self._send_json(send, 200, data)
                return

            if method != "POST":
                await self._send_json(send, 405, {"ok": False, "error": "method not allowed"})
                return

            body = await self._read_json(receive)

            if path == "/v1/departments/archive":
                if role != "owner":
                    await self._send_json(send, 403, {"ok": False, "error": "owner role required"})
                    return
                res = archive_department(self.ops_dir, str(body.get("dept_id") or ""))
                await self._send_json(send, 200, res)
                return

            if role not in ("owner", "coordinator", "dispatcher"):
                await self._send_json(send, 403, {"ok": False, "error": "owner or coordinator role required"})
                return

            if path == "/v1/departments":
                res = upsert_department(
                    self.ops_dir,
                    dept_id=str(body.get("dept_id") or ""),
                    name=str(body.get("name") or ""),
                    functions=body.get("functions") if isinstance(body.get("functions"), list) else None,
                    description=str(body.get("description") or ""),
                    lead=str(body.get("lead") or ""),
                    parent_dept_id=str(body.get("parent_dept_id") or ""),
                )
                await self._send_json(send, 200, res)
                return

            if path == "/v1/departments/assign":
                members = body.get("members") if isinstance(body.get("members"), list) else []
                res = assign_members_to_department(
                    self.ops_dir,
                    dept_id=str(body.get("dept_id") or ""),
                    members=[str(x) for x in members],
                )
                await self._send_json(send, 200, res)
                return

            if path == "/v1/departments/rollout-policy":
                saved = save_rollout_policy(self.ops_dir, body)
                await self._send_json(send, 200, {"ok": True, "rollout_policy": saved})
                return

            await self._send_json(send, 404, {"ok": False, "error": "not found"})
        except KeyError as exc:
            await self._send_json(send, 404, {"ok": False, "error": str(exc)})
        except ValueError as exc:
            await self._send_json(send, 400, {"ok": False, "error": str(exc)})
