#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""apps/gateway/verify_http.py 只读验真网关单测：ASGI 直调、零第三方依赖。"""
from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apps.gateway.verify_http import VerifyGatewayApp  # noqa: E402
from plugins.memory_chain.dialogue_provenance import (  # noqa: E402
    anchor_dialogue,
    resolve_chain_path,
)

BOSS_TEXT = "老板：请把这段对话原样存证。\nAI：已逐字上链。"


def _call(app: VerifyGatewayApp, method: str, path: str, query: str = "",
          token: str | None = None) -> tuple[int, dict[str, str], Any, bytes]:
    hdrs: list[tuple[bytes, bytes]] = [(b"content-type", b"application/json")]
    if token is not None:
        hdrs.append((b"authorization", f"Bearer {token}".encode("utf-8")))
    scope = {"type": "http", "method": method, "path": path,
             "query_string": query.encode("utf-8"), "headers": hdrs,
             "http_version": "1.1", "scheme": "http", "server": ("test", 80), "client": ("test", 1)}
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    asyncio.run(app(scope, receive, send))
    status = sent[0]["status"]
    head = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in sent[0]["headers"]}
    raw = b"".join(m.get("body", b"") for m in sent[1:])
    return status, head, json.loads(raw.decode("utf-8")), raw


class TestO6VerifyHttp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ops = Path(self._tmp.name)
        self.transcripts = self.ops / "ops_memory" / "dialogue_transcripts"
        self.transcripts.mkdir(parents=True, exist_ok=True)
        anchor_dialogue(self.ops, session_id="sess-001", bot="bot-a", content=BOSS_TEXT,
                        ts="2026-12-27T20:00:00+08:00")
        anchor_dialogue(self.ops, session_id="sess-002", bot="bot-b", content="第二段对话",
                        ts="2026-12-27T20:01:00+08:00")
        (self.transcripts / "sess-001.txt").write_text(BOSS_TEXT, encoding="utf-8")
        (self.transcripts / "sess-002.txt").write_text("第二段对话", encoding="utf-8")
        self.app = VerifyGatewayApp(self.ops, internal_token="unit-test-token")
        self._tok = "unit-test-token"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_session_verified_and_no_content_leak(self) -> None:
        status, head, body, raw = _call(self.app, "GET", "/v1/verify/session", "session_id=sess-001", token=self._tok)
        self.assertEqual(status, 200)
        self.assertIn("application/json", head["content-type"])
        self.assertEqual(head["cache-control"], "no-store")
        self.assertTrue(body["ok"])
        self.assertEqual(body["status"], "verified")
        self.assertTrue(body["verified"])
        self.assertTrue(body["chain_ok"])
        self.assertEqual(body["session_id"], "sess-001")
        self.assertEqual(body["evidence"][0]["bot"], "bot-a")
        self.assertEqual(len(body["evidence"][0]["block_hash"]), 64)
        self.assertNotIn("老板：请把这段对话", raw.decode("utf-8"))
        self.assertNotIn("content", json.dumps(body, ensure_ascii=False).replace("content_sha256", ""))

    def test_session_tampered_negative(self) -> None:
        (self.transcripts / "sess-001.txt").write_text("老板：请把这段对话原样存证。", encoding="utf-8")
        status, _, body, _ = _call(self.app, "GET", "/v1/verify/session", "session_id=sess-001", token=self._tok)
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "tampered")
        self.assertFalse(body["verified"])
        self.assertNotEqual(body["recomputed_sha256"], body["on_chain_sha256"])
        self.assertTrue(body["errors"])

    def test_session_unanchored_and_source_missing(self) -> None:
        status, _, body, _ = _call(self.app, "GET", "/v1/verify/session", "session_id=sess-unknown", token=self._tok)
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "unanchored")
        self.assertFalse(body["verified"])
        (self.transcripts / "sess-002.txt").unlink()
        status2, _, body2, _ = _call(self.app, "GET", "/v1/verify/session", "session_id=sess-002", token=self._tok)
        self.assertEqual(status2, 200)
        self.assertEqual(body2["status"], "source_missing")
        self.assertFalse(body2["verified"])

    def test_session_bad_or_missing_param(self) -> None:
        status, _, body, _ = _call(self.app, "GET", "/v1/verify/session", "", token=self._tok)
        self.assertEqual(status, 400)
        self.assertFalse(body["ok"])
        status2, _, _, _ = _call(self.app, "GET", "/v1/verify/session", "session_id=..%2Fetc", token=self._tok)
        self.assertEqual(status2, 400)
        status3, _, _, _ = _call(self.app, "GET", "/v1/verify/session", "session_id=", token=self._tok)
        self.assertEqual(status3, 400)

    def test_chain_verified_then_tampered_then_corrupt(self) -> None:
        status, _, body, _ = _call(self.app, "GET", "/v1/verify/chain", token=self._tok)
        self.assertEqual(status, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["status"], "verified")
        self.assertTrue(body["verified"])
        self.assertEqual(body["count"], 2)
        self.assertEqual(body["dialogue_blocks"], 2)
        self.assertEqual(body["sessions"], 2)
        chain_p = resolve_chain_path(self.ops)
        chain = json.loads(chain_p.read_text(encoding="utf-8"))
        chain[1]["payload"]["content_sha256"] = "0" * 64
        chain_p.write_text(json.dumps(chain, ensure_ascii=False), encoding="utf-8")
        status2, _, body2, _ = _call(self.app, "GET", "/v1/verify/chain", token=self._tok)
        self.assertEqual(status2, 200)
        self.assertTrue(body2["ok"])
        self.assertEqual(body2["status"], "tampered")
        self.assertFalse(body2["verified"])
        self.assertTrue(body2["errors"])
        chain_p.write_text("broken", encoding="utf-8")
        status3, _, body3, _ = _call(self.app, "GET", "/v1/verify/chain", token=self._tok)
        self.assertEqual(status3, 200)
        self.assertEqual(body3["status"], "tampered")
        self.assertTrue(body3["errors"])

    def test_non_get_methods_rejected_and_no_write(self) -> None:
        chain_p = resolve_chain_path(self.ops)
        before = chain_p.read_bytes()
        for method in ("POST", "PUT", "DELETE", "PATCH"):
            status, head, body, _ = _call(self.app, method, "/v1/verify/session", "session_id=sess-001", token=self._tok)
            self.assertEqual(status, 405, method)
            self.assertEqual(head.get("allow"), "GET")
            self.assertFalse(body["ok"])
        self.assertEqual(chain_p.read_bytes(), before)

    def test_verify_never_writes_chain_or_transcripts(self) -> None:
        chain_p = resolve_chain_path(self.ops)
        before = (chain_p.read_bytes(), chain_p.stat().st_mtime_ns,
                  sorted(p.name for p in self.transcripts.iterdir()))
        _call(self.app, "GET", "/v1/verify/session", "session_id=sess-001", token=self._tok)
        _call(self.app, "GET", "/v1/verify/session", "session_id=sess-unknown", token=self._tok)
        _call(self.app, "GET", "/v1/verify/chain", token=self._tok)
        after = (chain_p.read_bytes(), chain_p.stat().st_mtime_ns,
                 sorted(p.name for p in self.transcripts.iterdir()))
        self.assertEqual(before, after)

    def test_token_auth_when_configured(self) -> None:
        empty_app = VerifyGatewayApp(self.ops)
        s0, _, b0, _ = _call(empty_app, "GET", "/v1/verify/chain")
        self.assertEqual(s0, 401)
        self.assertFalse(b0["ok"])
        guarded = VerifyGatewayApp(self.ops, internal_token="local-test-token")
        s1, _, b1, _ = _call(guarded, "GET", "/v1/verify/chain")
        self.assertEqual(s1, 401)
        self.assertFalse(b1["ok"])
        s2, _, _, _ = _call(guarded, "GET", "/v1/verify/chain", token="wrong-token")
        self.assertEqual(s2, 401)
        s3, _, b3, _ = _call(guarded, "GET", "/v1/verify/chain", token="local-test-token")
        self.assertEqual(s3, 200)
        self.assertEqual(b3["status"], "verified")

    def test_unknown_path_404_and_trailing_slash(self) -> None:
        status, _, body, _ = _call(self.app, "GET", "/v1/verify/unknown", token=self._tok)
        self.assertEqual(status, 404)
        self.assertFalse(body["ok"])
        status2, _, body2, _ = _call(self.app, "GET", "/v1/verify/session/", "session_id=sess-002", token=self._tok)
        self.assertEqual(status2, 200)
        self.assertEqual(body2["status"], "verified")


if __name__ == "__main__":
    unittest.main(verbosity=2)
