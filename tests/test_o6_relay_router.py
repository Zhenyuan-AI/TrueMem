#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O6 中央路由器（apps/gateway/relay.py）与可控 Worker 客户端（truemem_worker.py）端到端单测。"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apps.gateway.relay import RelayRouter, create_relay_app
from apps.gateway.truemem_worker import echo_task_handler


async def _asgi_call(
    app: Any,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    token: str = "",
    query: str = "",
) -> tuple[int, dict[str, str], Any]:
    raw = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else b""
    sent_body = False

    async def receive() -> dict[str, Any]:
        nonlocal sent_body
        if sent_body:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent_body = True
        return {"type": "http.request", "body": raw, "more_body": False}

    status = 500
    headers: dict[str, str] = {}
    chunks: list[bytes] = []

    async def send(msg: dict[str, Any]) -> None:
        nonlocal status, headers
        if msg["type"] == "http.response.start":
            status = int(msg["status"])
            headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in msg.get("headers", [])}
        elif msg["type"] == "http.response.body":
            chunks.append(msg.get("body", b""))

    req_headers: list[tuple[bytes, bytes]] = []
    if token:
        req_headers.append((b"authorization", f"Bearer {token}".encode("ascii")))

    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode("utf-8"),
        "headers": req_headers,
    }
    await app(scope, receive, send)
    joined = b"".join(chunks).decode("utf-8", errors="replace")
    if headers.get("content-type", "").startswith("application/json"):
        return status, headers, json.loads(joined)
    return status, headers, joined


class TestO6RelayRouter(unittest.TestCase):
    def setUp(self) -> None:
        self.tokens = {
            "tok-order": {"scopes": ["relay:order", "relay:read"], "actor": "order-main"},
            "tok-w1": {"scopes": ["relay:worker"], "worker_id": "coder-o3"},
            "tok-w2": {"scopes": ["relay:worker"], "worker_id": "coder-o6"},
        }
        self.router = RelayRouter(heartbeat_ttl_sec=60.0)
        self.app = create_relay_app(router=self.router, tokens=self.tokens)

    def test_01_auth_and_cross_worker_spoofing_blocked(self) -> None:
        async def run() -> None:
            st, _, _ = await _asgi_call(self.app, "GET", "/v1/relay/workers")
            self.assertEqual(st, 401)
            st, _, _ = await _asgi_call(self.app, "GET", "/v1/relay/workers", token="tok-w1")
            self.assertEqual(st, 403)
            # Worker 1 cannot register as Worker 2
            st, _, body = await _asgi_call(
                self.app,
                "POST",
                "/v1/relay/workers/register",
                {"worker_id": "coder-o6", "organ": "O6"},
                token="tok-w1",
            )
            self.assertEqual(st, 403)
            self.assertEqual(body["error"]["code"], "WORKER_MISMATCH")

        asyncio.run(run())

    def test_02_register_heartbeat_and_list_workers(self) -> None:
        async def run() -> None:
            st, hdr, body = await _asgi_call(
                self.app,
                "POST",
                "/v1/relay/workers/register",
                {"worker_id": "coder-o3", "organ": "O3", "capabilities": ["python", "test"]},
                token="tok-w1",
            )
            self.assertEqual(st, 200)
            self.assertIn("total;dur=", hdr["server-timing"])
            self.assertTrue(body["worker"]["online"])

            st, _, body = await _asgi_call(
                self.app,
                "POST",
                "/v1/relay/workers/coder-o3/heartbeat",
                {"status": "busy"},
                token="tok-w1",
            )
            self.assertEqual(st, 200)
            self.assertEqual(body["worker"]["status"], "busy")

            st, _, body = await _asgi_call(self.app, "GET", "/v1/relay/workers", token="tok-order")
            self.assertEqual(st, 200)
            self.assertEqual(len(body["workers"]), 1)
            self.assertEqual(body["workers"][0]["worker_id"], "coder-o3")

        asyncio.run(run())

    def test_03_instant_sse_push_and_order_wait_roundtrip(self) -> None:
        async def run() -> None:
            await _asgi_call(
                self.app,
                "POST",
                "/v1/relay/workers/register",
                {"worker_id": "coder-o3", "organ": "O3"},
                token="tok-w1",
            )

            # Start SSE stream waiting for 1 event BEFORE Order dispatches
            sse_task = asyncio.create_task(
                _asgi_call(
                    self.app,
                    "GET",
                    "/v1/relay/workers/coder-o3/stream",
                    token="tok-w1",
                    query="after_seq=0&max_events=1&timeout=5",
                )
            )
            await asyncio.sleep(0.03)

            t0 = time.perf_counter()
            st, _, disp = await _asgi_call(
                self.app,
                "POST",
                "/v1/relay/dispatch",
                {"worker_id": "coder-o3", "task_type": "code", "title": "implement s2", "payload": {"slice": "O3-S2"}},
                token="tok-order",
            )
            self.assertEqual(st, 200)
            tid = disp["task"]["task_id"]

            # Worker receives SSE push in milliseconds
            sse_st, sse_hdr, sse_text = await sse_task
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(sse_st, 200)
            self.assertIn("text/event-stream", sse_hdr["content-type"])
            self.assertIn(tid, sse_text)
            self.assertLess(elapsed_ms, 500.0)

            # Parse pushed task JSON and simulate Order waiting (?wait=1) while Worker submits result
            data_line = next(l for l in sse_text.splitlines() if l.startswith("data:"))
            pushed = json.loads(data_line[5:].strip())
            wait_task = asyncio.create_task(
                _asgi_call(self.app, "GET", f"/v1/relay/tasks/{tid}", token="tok-order", query="wait=1&timeout=5")
            )
            await asyncio.sleep(0.02)

            # Cross-worker submit must be blocked (403)
            bad_st, _, _ = await _asgi_call(
                self.app,
                "POST",
                f"/v1/relay/tasks/{tid}/result",
                {"status": "done", "summary": "spoof"},
                token="tok-w2",
            )
            self.assertEqual(bad_st, 403)

            # Legitimate worker submits echo handler result
            res_payload = echo_task_handler(pushed)
            sub_st, _, _ = await _asgi_call(
                self.app,
                "POST",
                f"/v1/relay/tasks/{tid}/result",
                res_payload,
                token="tok-w1",
            )
            self.assertEqual(sub_st, 200)

            # Order's ?wait=1 wakes immediately with result
            w_st, _, w_body = await wait_task
            self.assertEqual(w_st, 200)
            self.assertEqual(w_body["task"]["state"], "done")
            self.assertEqual(w_body["task"]["result"]["output"]["received_task_id"], tid)

        asyncio.run(run())

    def test_04_sync_bridge_wuxing_and_asset_traversal_guard(self) -> None:
        from apps.gateway.sync_bridge import call_wuxing_asgi_sync, resolve_web_asset

        st, hdrs, body = call_wuxing_asgi_sync(
            "POST",
            "/v1/wuxing/natal",
            "",
            {"content-type": "application/json", "x-contract-version": "1.0.0"},
            json.dumps({"birth_local_iso": "2024-01-01T00:30:00+08:00", "time_zone": "Asia/Shanghai"}).encode("utf-8"),
        )
        self.assertEqual(st, 200)
        hmap = {k.lower(): v for k, v in hdrs}
        self.assertIn("wuxing;dur=", hmap.get("server-timing", ""))
        parsed = json.loads(body.decode("utf-8"))
        self.assertEqual(parsed["pillars"]["day"]["gan_zhi"], "甲子")
        self.assertTrue(parsed["advisory_only"])
        # Path traversal must be rejected
        self.assertIsNone(resolve_web_asset(ROOT, "/assets/../../VERSION"))


if __name__ == "__main__":
    unittest.main()
