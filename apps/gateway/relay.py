#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TrueMem v7.0 中央路由器 HTTP/SSE ASGI 传输层（apps/gateway/relay.py · 纯 ASGI 3.0 · 零第三方依赖）。

路由（/v1/relay/*）：
- POST /v1/relay/workers/register              （scope: relay:worker）Worker 注册上线
- POST /v1/relay/workers/{worker_id}/heartbeat （scope: relay:worker）保活心跳与负载上报
- GET  /v1/relay/workers                       （scope: relay:read|relay:order）查询在线 Worker 池
- POST /v1/relay/dispatch                      （scope: relay:order）Order 毫秒级派单并唤醒目标 Worker
- GET  /v1/relay/workers/{worker_id}/stream    （scope: relay:worker）持久 SSE 推送流（断线按 seq 续拉）
- POST /v1/relay/tasks/{task_id}/result        （scope: relay:worker）Worker 提交执行结果并秒唤醒 Order
- GET  /v1/relay/tasks/{task_id}[?wait=1&timeout=30]（scope: relay:read|relay:order）Order 获取/等待结果
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from typing import Any

from apps.gateway.relay_store import DEFAULT_HEARTBEAT_TTL_SEC, RelayRouter, RelayTask, WorkerRecord

MAX_BODY_BYTES = 256 * 1024
DEFAULT_SSE_KEEPALIVE_SEC = 15.0

SCOPE_WORKER = "relay:worker"
SCOPE_ORDER = "relay:order"
SCOPE_READ = "relay:read"

__all__ = [
    "DEFAULT_HEARTBEAT_TTL_SEC",
    "RelayGatewayApp",
    "RelayRouter",
    "RelayTask",
    "WorkerRecord",
    "app",
    "create_relay_app",
]


def _load_relay_tokens(explicit: dict[str, dict[str, Any]] | None) -> dict[str, dict[str, Any]]:
    if explicit is not None:
        return explicit
    raw = str(os.environ.get("TRUEMEM_RELAY_TOKENS") or "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            out: dict[str, dict[str, Any]] = {}
            for k, v in parsed.items():
                if isinstance(v, list):
                    out[str(k)] = {"scopes": [str(s) for s in v]}
                elif isinstance(v, dict):
                    out[str(k)] = {
                        "scopes": [str(s) for s in v.get("scopes", [])],
                        "worker_id": str(v.get("worker_id") or "").strip(),
                        "actor": str(v.get("actor") or "").strip(),
                    }
            return out
    except json.JSONDecodeError:
        pass
    return {}


class RelayGatewayApp:
    """Pure ASGI 3.0 HTTP + SSE app wrapping RelayRouter."""

    def __init__(
        self,
        router: RelayRouter | None = None,
        tokens: dict[str, dict[str, Any]] | None = None,
        sse_keepalive_sec: float = DEFAULT_SSE_KEEPALIVE_SEC,
    ) -> None:
        self.router = router or RelayRouter()
        self._tokens = tokens
        self.sse_keepalive_sec = float(sse_keepalive_sec)

    def register_token(self, token: str, meta: dict[str, Any]) -> None:
        if self._tokens is None:
            self._tokens = {}
        self._tokens[token] = meta

    def _auth(self, headers: dict[str, str], required: set[str]) -> tuple[dict[str, Any] | None, int, str]:
        auth_h = headers.get("authorization", "")
        if not auth_h.lower().startswith("bearer "):
            return None, 401, "UNAUTHENTICATED"
        tok = auth_h[7:].strip()
        meta = _load_relay_tokens(self._tokens).get(tok)
        if meta is None:
            return None, 401, "UNAUTHENTICATED"
        if not (set(meta.get("scopes") or []) & required):
            return None, 403, "FORBIDDEN"
        return meta, 200, ""

    async def _read_json(self, receive: Any) -> dict[str, Any]:
        chunks: list[bytes] = []
        total = 0
        while True:
            msg = await receive()
            body = msg.get("body", b"")
            if body:
                total += len(body)
                if total > MAX_BODY_BYTES:
                    raise ValueError("request body exceeds limit")
                chunks.append(body)
            if not msg.get("more_body", False):
                break
        raw = b"".join(chunks).decode("utf-8").strip()
        if not raw:
            return {}
        obj = json.loads(raw)
        if not isinstance(obj, dict):
            raise ValueError("JSON body must be an object")
        return obj

    async def _send_json(self, send: Any, status: int, body: Any, t0: float, req_id: str) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        dur = (time.perf_counter() - t0) * 1000.0
        headers = [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"cache-control", b"no-store"),
            (b"x-request-id", req_id.encode("ascii")),
            (b"server-timing", f"total;dur={dur:.2f}".encode("ascii")),
            (b"content-length", str(len(raw)).encode("ascii")),
        ]
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": raw})

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            return
        t0 = time.perf_counter()
        req_id = uuid.uuid4().hex[:12]
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "")).rstrip("/") or "/"
        qs = str(scope.get("query_string", b"").decode("utf-8", errors="ignore"))
        qmap = dict(p.split("=", 1) for p in qs.split("&") if "=" in p)
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}

        if method == "GET" and path == "/v1/relay/workers":
            _, st, code = self._auth(headers, {SCOPE_ORDER, SCOPE_READ})
            if st != 200:
                await self._send_json(send, st, {"error": {"code": code, "request_id": req_id}}, t0, req_id)
                return
            await self._send_json(send, 200, {"workers": self.router.list_workers()}, t0, req_id)
            return

        if method == "POST" and path == "/v1/relay/workers/register":
            meta, st, code = self._auth(headers, {SCOPE_WORKER})
            if st != 200 or meta is None:
                await self._send_json(send, st, {"error": {"code": code, "request_id": req_id}}, t0, req_id)
                return
            try:
                body = await self._read_json(receive)
                wid = str(body.get("worker_id") or meta.get("worker_id") or "").strip()
                bound = str(meta.get("worker_id") or "").strip()
                if bound and wid != bound:
                    await self._send_json(send, 403, {"error": {"code": "WORKER_MISMATCH", "request_id": req_id}}, t0, req_id)
                    return
                rec = self.router.register_worker(
                    wid,
                    organ=str(body.get("organ") or ""),
                    capabilities=body.get("capabilities") if isinstance(body.get("capabilities"), list) else [],
                    mode=str(body.get("mode") or "sse"),
                )
                await self._send_json(send, 200, {"worker": rec}, t0, req_id)
            except (ValueError, json.JSONDecodeError) as exc:
                await self._send_json(send, 400, {"error": {"code": "BAD_REQUEST", "message": str(exc), "request_id": req_id}}, t0, req_id)
            return

        if method == "POST" and path.startswith("/v1/relay/workers/") and path.endswith("/heartbeat"):
            meta, st, code = self._auth(headers, {SCOPE_WORKER})
            if st != 200 or meta is None:
                await self._send_json(send, st, {"error": {"code": code, "request_id": req_id}}, t0, req_id)
                return
            wid = path[len("/v1/relay/workers/") : -len("/heartbeat")].strip("/")
            bound = str(meta.get("worker_id") or "").strip()
            if bound and wid != bound:
                await self._send_json(send, 403, {"error": {"code": "WORKER_MISMATCH", "request_id": req_id}}, t0, req_id)
                return
            try:
                body = await self._read_json(receive)
                rec = self.router.heartbeat(wid, status=str(body.get("status") or "idle"))
                await self._send_json(send, 200, {"worker": rec}, t0, req_id)
            except KeyError as exc:
                await self._send_json(send, 404, {"error": {"code": "NOT_FOUND", "message": str(exc), "request_id": req_id}}, t0, req_id)
            except (ValueError, json.JSONDecodeError) as exc:
                await self._send_json(send, 400, {"error": {"code": "BAD_REQUEST", "message": str(exc), "request_id": req_id}}, t0, req_id)
            return

        if method == "GET" and path.startswith("/v1/relay/workers/") and path.endswith("/stream"):
            meta, st, code = self._auth(headers, {SCOPE_WORKER})
            if st != 200 or meta is None:
                await self._send_json(send, st, {"error": {"code": code, "request_id": req_id}}, t0, req_id)
                return
            wid = path[len("/v1/relay/workers/") : -len("/stream")].strip("/")
            bound = str(meta.get("worker_id") or "").strip()
            if bound and wid != bound:
                await self._send_json(send, 403, {"error": {"code": "WORKER_MISMATCH", "request_id": req_id}}, t0, req_id)
                return
            if not self.router.has_worker(wid):
                self.router.register_worker(wid)
            after_seq = int(qmap.get("after_seq", headers.get("last-event-id", "0")) or "0")
            max_events = int(qmap.get("max_events", "0") or "0")
            timeout_s = float(qmap.get("timeout", str(self.sse_keepalive_sec)) or str(self.sse_keepalive_sec))
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"text/event-stream; charset=utf-8"),
                    (b"cache-control", b"no-store"),
                    (b"x-request-id", req_id.encode("ascii")),
                ],
            })
            sent = 0
            while True:
                tasks = await self.router.wait_for_tasks(wid, after_seq, timeout_sec=timeout_s)
                if not tasks:
                    await send({"type": "http.response.body", "body": b": keepalive\n\n", "more_body": max_events == 0})
                    if max_events > 0:
                        break
                    continue
                for tk in tasks:
                    after_seq = max(after_seq, tk.seq)
                    tk.state = "running"
                    frame = f"id: {tk.seq}\nevent: task\ndata: {json.dumps(tk.to_dict(), ensure_ascii=False)}\n\n".encode("utf-8")
                    sent += 1
                    more = max_events == 0 or sent < max_events
                    await send({"type": "http.response.body", "body": frame, "more_body": more})
                    if max_events > 0 and sent >= max_events:
                        return
            return

        if method == "POST" and path == "/v1/relay/dispatch":
            meta, st, code = self._auth(headers, {SCOPE_ORDER})
            if st != 200 or meta is None:
                await self._send_json(send, st, {"error": {"code": code, "request_id": req_id}}, t0, req_id)
                return
            try:
                body = await self._read_json(receive)
                tk = self.router.dispatch(
                    worker_id=str(body.get("worker_id") or ""),
                    order_by=str(body.get("order_by") or meta.get("actor") or "order"),
                    task_type=str(body.get("task_type") or "code"),
                    title=str(body.get("title") or ""),
                    payload=body.get("payload") if isinstance(body.get("payload"), dict) else {},
                )
                await self._send_json(send, 200, {"task": tk.to_dict()}, t0, req_id)
            except KeyError as exc:
                await self._send_json(send, 404, {"error": {"code": "WORKER_NOT_FOUND", "message": str(exc), "request_id": req_id}}, t0, req_id)
            except (ValueError, json.JSONDecodeError) as exc:
                await self._send_json(send, 400, {"error": {"code": "BAD_REQUEST", "message": str(exc), "request_id": req_id}}, t0, req_id)
            return

        if method == "POST" and path.startswith("/v1/relay/tasks/") and path.endswith("/result"):
            meta, st, code = self._auth(headers, {SCOPE_WORKER})
            if st != 200 or meta is None:
                await self._send_json(send, st, {"error": {"code": code, "request_id": req_id}}, t0, req_id)
                return
            tid = path[len("/v1/relay/tasks/") : -len("/result")].strip("/")
            try:
                body = await self._read_json(receive)
                wid = str(meta.get("worker_id") or body.get("worker_id") or "").strip()
                tk = self.router.submit_result(
                    tid,
                    worker_id=wid,
                    status=str(body.get("status") or "done"),
                    summary=str(body.get("summary") or ""),
                    output=body.get("output"),
                    artifacts=body.get("artifacts") if isinstance(body.get("artifacts"), list) else [],
                )
                await self._send_json(send, 200, {"task": tk.to_dict()}, t0, req_id)
            except PermissionError as exc:
                await self._send_json(send, 403, {"error": {"code": "FORBIDDEN", "message": str(exc), "request_id": req_id}}, t0, req_id)
            except KeyError as exc:
                await self._send_json(send, 404, {"error": {"code": "NOT_FOUND", "message": str(exc), "request_id": req_id}}, t0, req_id)
            except (ValueError, json.JSONDecodeError) as exc:
                await self._send_json(send, 400, {"error": {"code": "BAD_REQUEST", "message": str(exc), "request_id": req_id}}, t0, req_id)
            return

        if method == "GET" and path.startswith("/v1/relay/tasks/"):
            _, st, code = self._auth(headers, {SCOPE_ORDER, SCOPE_READ})
            if st != 200:
                await self._send_json(send, st, {"error": {"code": code, "request_id": req_id}}, t0, req_id)
                return
            tid = path[len("/v1/relay/tasks/") :].strip("/")
            tk = self.router.get_task(tid)
            if tk is None:
                await self._send_json(send, 404, {"error": {"code": "NOT_FOUND", "request_id": req_id}}, t0, req_id)
                return
            if qmap.get("wait") in ("1", "true", "yes") and not tk.done_event.is_set():
                timeout_s = min(60.0, max(0.05, float(qmap.get("timeout", "30") or "30")))
                try:
                    await asyncio.wait_for(tk.done_event.wait(), timeout=timeout_s)
                except asyncio.TimeoutError:
                    pass
            await self._send_json(send, 200, {"task": tk.to_dict()}, t0, req_id)
            return

        await self._send_json(send, 404, {"error": {"code": "NOT_FOUND", "request_id": req_id}}, t0, req_id)


def create_relay_app(
    router: RelayRouter | None = None,
    tokens: dict[str, dict[str, Any]] | None = None,
) -> RelayGatewayApp:
    return RelayGatewayApp(router=router, tokens=tokens)


app = create_relay_app()
