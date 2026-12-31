#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-Only Historical Partner (Alumni) Archive HTTP Gateway (apps/gateway/alumni_http.py).

Pure ASGI 3.0 endpoints mounted at /v1/alumni*:
- GET /v1/alumni                     -> returns lossless alumni_archive.json records
- GET /v1/alumni/export?handle=<id>  -> downloads full single-partner archive JSON attachment
"""

from __future__ import annotations

import hmac
import json
import re
from pathlib import Path
from typing import Any, Callable, Coroutine
from urllib.parse import parse_qs

ASGIReceive = Callable[[], Coroutine[Any, Any, dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Coroutine[Any, Any, None]]


class AlumniGatewayApp:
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
        download_filename: str = "",
    ) -> None:
        raw = json.dumps(payload, ensure_ascii=False, indent=2 if download_filename else None).encode("utf-8")
        headers: list[tuple[bytes, bytes]] = [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"content-length", str(len(raw)).encode("ascii")),
            (b"cache-control", b"no-store"),
        ]
        if download_filename:
            headers.append((b"content-disposition", f'attachment; filename="{download_filename}"'.encode("ascii")))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": raw, "more_body": False})

    def _load_store(self) -> dict[str, Any]:
        fp = self.ops_dir / "alumni_archive.json"
        store: dict[str, Any] = {"version": 1, "updated_at": "", "alumni": []}
        if fp.is_file():
            try:
                loaded = json.loads(fp.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("alumni"), list):
                    store = loaded
            except Exception:
                pass
        return store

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
        role = headers.get("x-truemem-role", "").strip().lower()
        if role != "owner":
            await self._send_json(send, 403, {"ok": False, "error": "owner-only alumni archive access"})
            return

        store = self._load_store()
        alumni = list(store.get("alumni") or [])

        if path == "/v1/alumni/export":
            qs = parse_qs(bytes(scope.get("query_string") or b"").decode("utf-8", errors="replace"))
            handle = str((qs.get("handle") or [""])[0]).strip()
            if not handle:
                await self._send_json(send, 400, {"ok": False, "error": "handle query parameter is required"})
                return
            match = next((a for a in alumni if isinstance(a, dict) and str(a.get("handle") or "").strip() == handle), None)
            if match is None:
                await self._send_json(send, 404, {"ok": False, "error": f"alumni record not found: {handle}"})
                return
            safe = re.sub(r"[^A-Za-z0-9._-]+", "_", handle).strip("_") or "partner"
            export_doc = {
                "schema": "truemem.alumni_export.v1",
                "archive_version": int(store.get("version") or 1),
                "handle": handle,
                "record": match,
            }
            await self._send_json(send, 200, export_doc, download_filename=f"alumni_{safe}.json")
            return

        await self._send_json(send, 200, {"ok": True, "count": len(alumni), "updated_at": store.get("updated_at", ""), "alumni": alumni})
