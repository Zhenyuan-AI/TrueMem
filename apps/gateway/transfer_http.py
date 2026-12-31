#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Owner-Only Personal Cross-Device Transfer HTTP Gateway (apps/gateway/transfer_http.py).

Pure ASGI 3.0 endpoints mounted at /v1/personal-transfer*:
- Strictly enforces x-truemem-role == "owner" (403 for all bots / workers / guests).
- GET  /v1/personal-transfer          -> list verbatim transfer items
- POST /v1/personal-transfer          -> create verbatim text/file transfer item
- POST /v1/personal-transfer/delete   -> delete/burn single item
- POST /v1/personal-transfer/clear    -> clear all items
- GET  /v1/personal-transfer/file?id= -> download original attachment
"""

from __future__ import annotations

import hmac
import json
from pathlib import Path
from typing import Any, Callable, Coroutine
from urllib.parse import parse_qs, quote

from plugins.org_proactive.personal_transfer import (
    add_transfer,
    clear_transfers,
    delete_transfer,
    get_transfer_file,
    list_transfers,
)

ASGIReceive = Callable[[], Coroutine[Any, Any, dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Coroutine[Any, Any, None]]


class PersonalTransferGatewayApp:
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
        role = headers.get("x-truemem-role", "").strip().lower()
        if role != "owner":
            await self._send_json(send, 403, {"ok": False, "error": "owner-only private transfer channel"})
            return

        try:
            if method == "GET" and path == "/v1/personal-transfer":
                qs = parse_qs(bytes(scope.get("query_string") or b"").decode("utf-8", errors="replace"))
                lim = int((qs.get("limit") or ["80"])[0] or 80)
                await self._send_json(send, 200, list_transfers(self.ops_dir, limit=lim))
                return

            if method == "GET" and path == "/v1/personal-transfer/file":
                qs = parse_qs(bytes(scope.get("query_string") or b"").decode("utf-8", errors="replace"))
                tid = str((qs.get("id") or [""])[0]).strip()
                fp, fname, mime = get_transfer_file(self.ops_dir, tid)
                raw = fp.read_bytes()
                disp = f"attachment; filename*=UTF-8''{quote(fname)}"
                await send({
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"content-type", mime.encode("latin-1", errors="ignore")),
                        (b"content-length", str(len(raw)).encode("ascii")),
                        (b"content-disposition", disp.encode("ascii")),
                        (b"cache-control", b"no-store"),
                    ],
                })
                await send({"type": "http.response.body", "body": raw, "more_body": False})
                return

            if method != "POST":
                await self._send_json(send, 405, {"ok": False, "error": "method not allowed"})
                return

            body = await self._read_json(receive)
            if path == "/v1/personal-transfer":
                res = add_transfer(
                    self.ops_dir,
                    text=str(body.get("text") or ""),
                    filename=str(body.get("filename") or ""),
                    content_b64=str(body.get("content_b64") or ""),
                    mime=str(body.get("mime") or ""),
                    ttl_hours=int(body.get("ttl_hours") or 0),
                    device_label=str(body.get("device_label") or ""),
                )
                await self._send_json(send, 200, res)
                return

            if path == "/v1/personal-transfer/delete":
                res = delete_transfer(self.ops_dir, str(body.get("id") or ""))
                await self._send_json(send, 200, res)
                return

            if path == "/v1/personal-transfer/clear":
                res = clear_transfers(self.ops_dir)
                await self._send_json(send, 200, res)
                return

            await self._send_json(send, 404, {"ok": False, "error": "not found"})
        except (KeyError, FileNotFoundError) as exc:
            await self._send_json(send, 404, {"ok": False, "error": str(exc)})
        except ValueError as exc:
            await self._send_json(send, 400, {"ok": False, "error": str(exc)})
