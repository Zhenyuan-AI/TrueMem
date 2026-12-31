#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for TrueMem v6.1.0:
1. TrueMem Bus Protocol (TBP v1): Bot-to-Bot group messaging, signature verification,
   archive_get_my_work pending_triggers injection, bus_poll / bus_ack / reply auto-close,
   anti-loop circuit breaker (max_hops), @mention auto-trigger, and ticket feedback mirroring.
2. L1 Push Outbound Signed Webhook delivery (<1s real-time wake-up).
3. RAM-Only Burn-After-Reading Secret Drop + Pure-Python Offline QR SVG + /drop + /manifest.json.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_bus as abus  # noqa: E402
import mcp_http_server as mhttp  # noqa: E402


class TestV610AgentBusAndDrop(unittest.TestCase):
    def test_offline_qr_format_bits_and_svg(self) -> None:
        # ISO/IEC 18004 standard format string for ECC Level L (01) + Mask 0 (000) == 0x77C4
        self.assertEqual(abus._qr_format_bits(0), 0x77C4)
        svg = abus.generate_qr_svg("https://truemem.mylifeos.cv/drop?c=849203", px=180)
        self.assertTrue(svg.startswith("<svg"))
        self.assertIn("</svg>", svg)
        self.assertIn("<rect ", svg)

    def test_end_to_end_bus_triggers_antiloop_webhook_mirror_and_secret_drop(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_p = root / "knowledge" / "lossless_archive.db"
            ops_p = root / "ops_memory"
            ws_p = root / "workspaces"
            ops_p.mkdir(parents=True, exist_ok=True)
            ws_p.mkdir(parents=True, exist_ok=True)

            # Start a tiny local Webhook receiver for muse-4 (L1 push test)
            received_webhooks: list[tuple[str, dict]] = []

            class _WhHandler(BaseHTTPRequestHandler):
                def log_message(self, fmt, *a):
                    return

                def do_POST(self):
                    n = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(n)
                    sig = self.headers.get("X-TrueMem-Signature", "")
                    received_webhooks.append((sig, json.loads(raw.decode("utf-8"))))
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"ok":true}')

            wh_srv = HTTPServer(("127.0.0.1", 0), _WhHandler)
            wh_url = f"http://127.0.0.1:{wh_srv.server_address[1]}/wake"
            threading.Thread(target=wh_srv.serve_forever, daemon=True).start()

            toks = {
                "boss": "tm_boss_test_key_0001",
                "muse-1": "tm_muse1_test_key_0002",
                "muse-4": "tm_muse4_test_key_0003",
            }
            (ops_p / "agent_tokens.json").write_text(json.dumps(toks), encoding="utf-8")
            meta = {
                "muse-1": {"scopes": ["memory:read", "memory:write", "ticket:access", "relay:access"], "tier": "reviewer"},
                "muse-4": {
                    "scopes": ["memory:read", "memory:write", "ticket:access", "relay:access"],
                    "tier": "executor",
                    "webhook_url": wh_url,
                    "webhook_secret": "wh_test_secret_99",
                },
            }
            (ops_p / "member_meta.json").write_text(json.dumps(meta), encoding="utf-8")

            orig_db, orig_ops, orig_ws, orig_tok = mhttp.DB, mhttp.OPS, mhttp.WORKSPACES, mhttp.TOKEN
            mhttp.DB, mhttp.OPS, mhttp.WORKSPACES, mhttp.TOKEN = db_p, ops_p, ws_p, "master_test_tok"
            srv = mhttp.ReusableThreadingHTTPServer(("127.0.0.1", 0), mhttp.Handler)
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            threading.Thread(target=srv.serve_forever, daemon=True).start()

            def _post(path: str, data: dict, token: str = "") -> tuple[int, dict]:
                hdrs = {"Content-Type": "application/json"}
                if token:
                    hdrs["Authorization"] = f"Bearer {token}"
                req = urllib.request.Request(base + path, data=json.dumps(data).encode("utf-8"), headers=hdrs, method="POST")
                try:
                    with urllib.request.urlopen(req, timeout=8) as r:
                        return r.status, json.loads(r.read().decode("utf-8"))
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read().decode("utf-8"))

            def _get(path: str, token: str = "") -> tuple[int, str]:
                hdrs = {"Authorization": f"Bearer {token}"} if token else {}
                req = urllib.request.Request(base + path, headers=hdrs, method="GET")
                with urllib.request.urlopen(req, timeout=8) as r:
                    return r.status, r.read().decode("utf-8")

            try:
                # 1. MCP tools count == 32 (29 core/collab + 3 governance daily_reports/heartbeats)
                tool_names = [t["name"] for t in mhttp.TOOLS]
                self.assertEqual(len(tool_names), 32)
                for tn in ("archive_submit_daily_report", "archive_query_daily_reports", "archive_get_team_heartbeats"):
                    self.assertIn(tn, tool_names)
                self.assertIn("archive_get_qa_login_link", tool_names)
                self.assertIn("auth_owner_challenge", tool_names)
                for tn in ("bus_send", "bus_poll", "bus_ack", "org_get_ecology", "org_update_persona", "org_propose_or_vote", "org_manage_collab"):
                    self.assertIn(tn, tool_names)

                # 2. muse-1 sends a group collaboration request to muse-4 via MCP bus_send
                ok, raw_res = mhttp.call(
                    "bus_send",
                    {
                        "to": "muse-4",
                        "topic": "冬至素材交叉核对",
                        "message": "初稿已放到子仓，请核对日期并回群。",
                        "intent": "request",
                        "attachments": ["ws://muse-1/winter/draft.md"],
                    },
                    agent="muse-1",
                )
                self.assertTrue(ok)
                sent = json.loads(raw_res)
                ev = sent["event"]
                self.assertEqual(ev["proto"], "truemem.bus.v1")
                self.assertTrue(abus.verify_envelope_signature(ops_p, ev))
                self.assertIn("muse-4", sent["webhooks_dispatched"])

                # Wait briefly for async L1 Webhook push
                for _ in range(25):
                    if received_webhooks:
                        break
                    time.sleep(0.1)
                self.assertEqual(len(received_webhooks), 1)
                sig_hdr, wh_body = received_webhooks[0]
                self.assertTrue(sig_hdr.startswith("sha256="))
                self.assertEqual(wh_body["envelope"]["event_id"], ev["event_id"])

                # 3. Verify mirrored into live /relay group chat with bus_state badge
                msgs = mhttp.relay_list(lim=20, agent="boss")
                self.assertTrue(any(m.get("bus_event_id") == ev["event_id"] for m in msgs))

                # 4. muse-4 calls existing archive_get_my_work -> automatically sees pending_triggers!
                ok_w, raw_w = mhttp.call("archive_get_my_work", {}, agent="muse-4")
                self.assertTrue(ok_w)
                work_d = json.loads(raw_w)
                self.assertTrue(work_d["bus_wake"])
                self.assertTrue(any(t["event_id"] == ev["event_id"] for t in work_d["pending_triggers"]))

                # 5. muse-4 acks and replies in-thread -> original event flips to 'replied'
                ok_a, _ = mhttp.call("bus_ack", {"event_id": ev["event_id"], "status": "acked", "note": "已接手"}, agent="muse-4")
                self.assertTrue(ok_a)
                ok_r, _ = mhttp.call(
                    "bus_send",
                    {
                        "to": "muse-1",
                        "topic": "Re: 冬至素材交叉核对",
                        "message": "已核对完毕，日期全部准确。",
                        "intent": "reply",
                        "thread_id": ev["thread_id"],
                        "reply_to_event_id": ev["event_id"],
                    },
                    agent="muse-4",
                )
                self.assertTrue(ok_r)
                msgs2 = mhttp.relay_list(lim=20, agent="boss")
                orig_msg = [m for m in msgs2 if m.get("bus_event_id") == ev["event_id"]][0]
                self.assertEqual(orig_msg["bus_state"], "replied")

                # 6. Anti-loop circuit breaker: exceeding max_hops=2 trips circuit_broken & escalates to boss
                th_loop = "th_loop_test"
                r1 = abus.send_bus_event(ops_p, sender="muse-1", to="muse-4", message="hop 1", intent="request", thread_id=th_loop, max_hops=2, fire_webhooks=False)
                self.assertFalse(r1["circuit_broken"])
                r2 = abus.send_bus_event(ops_p, sender="muse-4", to="muse-1", message="hop 2", intent="request", thread_id=th_loop, max_hops=2, fire_webhooks=False)
                self.assertFalse(r2["circuit_broken"])
                r3 = abus.send_bus_event(ops_p, sender="muse-1", to="muse-4", message="hop 3 overflow", intent="request", thread_id=th_loop, max_hops=2, fire_webhooks=False)
                self.assertTrue(r3["circuit_broken"])
                self.assertEqual(r3["event"]["to"], ["boss"])
                self.assertEqual(r3["event"]["state"], "circuit_broken")

                # 7. Group @mention auto-triggers target Bot & ticket update mirrors feedback into group chat
                st_r, res_r = _post("/api/v1/relay", {"text": "@muse-4 请帮我看下这份数据"}, token=toks["boss"])
                self.assertEqual(st_r, 201)
                self.assertTrue(res_r["bus_event_id"].startswith("evt_"))

                tk = mhttp.create_ticket(created_by="boss", to="muse-1", title="核查报告", goal="完成核查", acceptance="输出回执")
                mhttp.update_ticket(ticket_id=tk["id"], updated_by="muse-1", state="review", result="核查全部通过")
                msgs3 = mhttp.relay_list(lim=30, agent="boss")
                self.assertTrue(any(f"[工单回执 {tk['id']}]" in m["text"] and "核查全部通过" in m["text"] for m in msgs3))

                # 8. RAM-Only Secret Drop: unmasked, zero DB persistence, burn-after-read, /drop & /manifest.json 200
                st_dp, drop_page = _get("/drop")
                self.assertEqual(st_dp, 200)
                self.assertIn("安全领取私密内容", drop_page)
                st_mf, mf_raw = _get("/manifest.json")
                self.assertEqual(st_mf, 200)
                self.assertEqual(json.loads(mf_raw)["short_name"], "TrueMem")

                secret_val = "tm_muse4_SUPER_RAW_UNMASKED_KEY_987654321"
                st_dc, dc = _post(
                    "/api/v1/drop",
                    {"content": secret_val, "label": "muse-4 连接钥匙", "target_agent": "muse-4", "mcp_url": "https://truemem.mylifeos.cv/mcp", "max_reads": 1},
                    token=toks["boss"],
                )
                self.assertEqual(st_dc, 201)
                self.assertEqual(len(dc["code"]), 6)
                self.assertIn("<svg", dc["qr_svg"])
                # Verify secret was NOT stored in SQLite relay messages
                all_relay_txt = "\n".join(m["text"] for m in mhttp.relay_list(lim=100, agent="boss"))
                self.assertNotIn(secret_val, all_relay_txt)
                # Claim once -> returns 100% unmasked secret and burns immediately!
                st_cl1, cl1 = _post("/api/v1/drop/claim", {"code": dc["code"]})
                self.assertEqual(st_cl1, 200)
                self.assertEqual(cl1["content"], secret_val)
                self.assertTrue(cl1["burned"])
                # Second claim -> 404 burned!
                st_cl2, _ = _post("/api/v1/drop/claim", {"code": dc["code"]})
                self.assertEqual(st_cl2, 404)
            finally:
                srv.shutdown()
                srv.server_close()
                wh_srv.shutdown()
                wh_srv.server_close()
                mhttp.DB, mhttp.OPS, mhttp.WORKSPACES, mhttp.TOKEN = orig_db, orig_ops, orig_ws, orig_tok


if __name__ == "__main__":
    unittest.main(verbosity=2)
