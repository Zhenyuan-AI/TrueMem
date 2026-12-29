#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for Owner-Only Personal Cross-Device Transfer Vault & HTTP Gateway."""

from __future__ import annotations

import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path

from apps.gateway.transfer_http import PersonalTransferGatewayApp
from plugins.org_proactive.personal_transfer import (
    add_transfer,
    clear_transfers,
    delete_transfer,
    get_transfer_file,
    list_transfers,
)


def _asgi_call(app, method: str, path: str, *, query: str = "", body: dict | None = None, role: str = "owner", token: str = "sec"):
    raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
    sent = {"done": False}

    async def receive():
        if not sent["done"]:
            sent["done"] = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    resp = {"status": 0, "headers": {}, "body": b""}

    async def send(msg):
        if msg["type"] == "http.response.start":
            resp["status"] = msg["status"]
            resp["headers"] = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in msg.get("headers", [])}
        elif msg["type"] == "http.response.body":
            resp["body"] += msg.get("body", b"")

    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode("utf-8"),
        "headers": [
            (b"authorization", f"Bearer {token}".encode("latin-1")),
            (b"x-truemem-role", role.encode("latin-1")),
        ],
    }
    asyncio.run(app(scope, receive, send))
    return resp["status"], resp["headers"], resp["body"]


class TestPersonalTransfer(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ops = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_verbatim_email_and_file_roundtrip(self) -> None:
        sample_email = "owner.demo@example.com code=849201"
        r1 = add_transfer(self.ops, text=sample_email, ttl_hours=24, device_label="phone")
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["item"]["text"], sample_email)

        payload = b"hello cross-device file"
        b64 = base64.b64encode(payload).decode("ascii")
        r2 = add_transfer(self.ops, text="attached note", filename="memo.txt", content_b64=b64, mime="text/plain")
        fid = r2["item"]["id"]

        listed = list_transfers(self.ops)
        self.assertEqual(listed["count"], 2)
        self.assertEqual(listed["items"][0]["text"], sample_email)

        fp, fname, mime = get_transfer_file(self.ops, fid)
        self.assertEqual(fname, "memo.txt")
        self.assertEqual(mime, "text/plain")
        self.assertEqual(fp.read_bytes(), payload)

        delete_transfer(self.ops, fid)
        self.assertFalse(fp.exists())
        self.assertEqual(list_transfers(self.ops)["count"], 1)

        cleared = clear_transfers(self.ops)
        self.assertEqual(cleared["cleared"], 1)
        self.assertEqual(list_transfers(self.ops)["count"], 0)

    def test_http_gateway_strict_owner_only_rbac(self) -> None:
        app = PersonalTransferGatewayApp(self.ops, internal_token="sec")

        # Worker / bot roles MUST be blocked with 403
        st_w, _, _ = _asgi_call(app, "GET", "/v1/personal-transfer", role="worker")
        self.assertEqual(st_w, 403)
        st_c, _, _ = _asgi_call(app, "POST", "/v1/personal-transfer", body={"text": "x"}, role="coordinator")
        self.assertEqual(st_c, 403)

        # Owner can write verbatim email & read back intact
        st_post, _, raw_post = _asgi_call(
            app, "POST", "/v1/personal-transfer", body={"text": "test.user@outlook.com"}, role="owner"
        )
        self.assertEqual(st_post, 200)
        d_post = json.loads(raw_post.decode("utf-8"))
        self.assertEqual(d_post["item"]["text"], "test.user@outlook.com")

        st_get, _, raw_get = _asgi_call(app, "GET", "/v1/personal-transfer", role="owner")
        self.assertEqual(st_get, 200)
        d_get = json.loads(raw_get.decode("utf-8"))
        self.assertEqual(d_get["items"][0]["text"], "test.user@outlook.com")


if __name__ == "__main__":
    unittest.main(verbosity=2)
