#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对话存证只读验真网关（apps/gateway/verify_http.py）。

纯 ASGI 3.0，只读、不落盘、不返回对话原文，仅暴露哈希与链上证据：
- GET /v1/verify/session?session_id=... -> 实时重算原文哈希并比对链上记录，
  status ∈ verified / tampered / unanchored / source_missing；
- GET /v1/verify/chain                   -> 全链完整性校验，
  status ∈ verified / tampered。
响应约定：ok 仅表示请求已被处理，验真结论看 status 与 verified 字段。
鉴权：严格 fail-closed，必须配置非空 internal_token 且携带有效 Authorization: Bearer <token>，否则返回 401。
非 GET 一律 405；缺少或非法 session_id 返回 400；未知路径 404。
"""
from __future__ import annotations

import hmac
import json
import time
from pathlib import Path
from typing import Any, Callable, Coroutine
from urllib.parse import parse_qs

from plugins.memory_chain.dialogue_provenance import verify_dialogue_chain, verify_session

ASGIReceive = Callable[[], Coroutine[Any, Any, dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Coroutine[Any, Any, None]]

class VerifyGatewayApp:
    """只读验真 ASGI 应用：无写接口、无原文回显、无第三方依赖。"""

    def __init__(self, ops_dir: Any, *, internal_token: str | None = None,
                 transcript_loader: Callable[[str], Any] | None = None,
                 transcript_dir: Any = None, chain_path: Any = None) -> None:
        self.ops_dir = Path(ops_dir)
        self.internal_token = (internal_token or "").strip() or None
        self.transcript_loader = transcript_loader
        self.transcript_dir = transcript_dir
        self.chain_path = chain_path

    def _authorized(self, headers: dict[str, str]) -> bool:
        if not self.internal_token:
            return False
        auth_h = headers.get("authorization", "").strip()
        cand = auth_h[7:].strip() if auth_h.lower().startswith("bearer ") else ""
        return bool(cand) and hmac.compare_digest(cand, self.internal_token)

    async def _send_json(self, send: ASGISend, status: int, payload: dict[str, Any],
                         t0: float, extra_headers: tuple[tuple[bytes, bytes], ...] = ()) -> None:
        dur_ms = (time.perf_counter() - t0) * 1000.0
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"content-length", str(len(raw)).encode("ascii")),
            (b"cache-control", b"no-store"),
            (b"server-timing", f"app;dur={dur_ms:.2f}".encode("ascii")),
            *extra_headers,
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": raw, "more_body": False})

    async def __call__(self, scope: dict[str, Any], receive: ASGIReceive, send: ASGISend) -> None:
        if scope.get("type") != "http":
            return
        t0 = time.perf_counter()
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "")).rstrip("/") or "/"
        headers = {k.decode("latin-1").lower(): v.decode("latin-1")
                   for k, v in scope.get("headers", [])}
        if not self._authorized(headers):
            await self._send_json(send, 401, {"ok": False, "error": "unauthorized"}, t0)
            return
        if method != "GET":
            await self._send_json(send, 405, {"ok": False, "error": "method not allowed: read-only GET only"},
                                  t0, ((b"allow", b"GET"),))
            return
        try:
            if path == "/v1/verify/session":
                qs = parse_qs(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
                sid = (qs.get("session_id") or [""])[0].strip()
                if not sid:
                    await self._send_json(send, 400, {"ok": False, "error": "session_id is required"}, t0)
                    return
                res = verify_session(self.ops_dir, sid, transcript_loader=self.transcript_loader,
                                     transcript_dir=self.transcript_dir, chain_path=self.chain_path)
                await self._send_json(send, 200, {"ok": True, **res}, t0)
                return
            if path == "/v1/verify/chain":
                res = verify_dialogue_chain(self.ops_dir, chain_path=self.chain_path)
                body = {"ok": True, "status": "verified" if res["ok"] else "tampered",
                        "verified": bool(res["ok"]), "count": res["count"],
                        "head_hash": res["head_hash"], "errors": res["errors"],
                        "dialogue_blocks": res["dialogue_blocks"], "sessions": res["sessions"],
                        "conflicts": res["conflicts"]}
                await self._send_json(send, 200, body, t0)
                return
            await self._send_json(send, 404, {"ok": False, "error": "not found"}, t0)
        except ValueError as exc:
            await self._send_json(send, 400, {"ok": False, "error": str(exc)}, t0)
        except Exception:
            await self._send_json(send, 500, {"ok": False, "error": "verification failed"}, t0)
