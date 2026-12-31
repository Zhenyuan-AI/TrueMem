#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for scripts/mcp_http_server.py (HTTP MCP + REST + team relay + pairing + privacy)
and truemem_ui.find_free_port SO_REUSEADDR behavior.
All fixtures are strictly generic synthetic data (zero personal/business/drive/secret hardcoding).
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import mcp_http_server as mhttp  # noqa: E402
import truemem_ui as tui  # noqa: E402


class TestMcpHttpServer(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.db_path = self.root / "knowledge" / "lossless_archive.db"
        self.ops_dir = self.root / "ops_memory"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.ops_dir.mkdir(parents=True, exist_ok=True)

        # Seed minimal archive database + HOT_RULES.md
        with astore.ArchiveStore(self.db_path) as st:
            st.upsert_session(
                session_id="demo_001",
                source_platform="TestTool",
                source_bucket="TestTool",
                date_str="2026-07-01",
                title="Sample discussion",
                turn_count=1,
            )
            st.replace_session_messages(
                "demo_001",
                [{"turn_no": 1, "role": "user", "ts": "2026-07-01 10:00:00", "content": "alpha beta gamma sample memory"}],
            )
            st.commit()
        (self.ops_dir / "HOT_RULES.md").write_text("# HOT_RULES\n- **[R-001] Sample rule**: keep it simple.\n", encoding="utf-8")

        self._orig_db = mhttp.DB
        self._orig_ops = mhttp.OPS
        self._orig_ws = mhttp.WORKSPACES
        self._orig_tok = mhttp.TOKEN
        mhttp.DB = self.db_path
        mhttp.OPS = self.ops_dir
        mhttp.WORKSPACES = self.root / "workspaces"
        mhttp.WORKSPACES.mkdir(parents=True, exist_ok=True)
        mhttp.TOKEN = "unit_test_master_token_placeholder"
        mhttp.reset_pair_rate_limits()

        self.server = mhttp.ReusableThreadingHTTPServer(("127.0.0.1", 0), mhttp.Handler)
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self._thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        mhttp.DB = self._orig_db
        mhttp.OPS = self._orig_ops
        mhttp.WORKSPACES = self._orig_ws
        mhttp.TOKEN = self._orig_tok
        self._td.cleanup()

    def _req(self, method: str, path: str, *, token: str = "", body: dict | None = None, extra_headers: dict[str, str] | None = None) -> tuple[int, dict | str]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers: dict[str, str] = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if data is not None:
            headers["Content-Type"] = "application/json"
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                ctype = resp.headers.get("Content-Type", "")
                return resp.status, json.loads(raw) if "application/json" in ctype else raw
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8")
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, raw

    def test_auth_required_and_relay_page_serves_cleanly(self) -> None:
        st, _ = self._req("GET", "/api/v1/stats")
        self.assertEqual(st, 401)
        st, _ = self._req("POST", "/mcp", body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(st, 401)

        st, html = self._req("GET", "/relay")
        self.assertEqual(st, 200)
        self.assertIn("doPair()", html)
        self.assertIn("addMember()", html)
        self.assertIn("showConnGuide(", html)
        self.assertIn("复制 MCP JSON", html)
        self.assertNotIn("onclick=pair()", html)

    def test_boss_only_add_member_reusable_pair_code_and_private_messages(self) -> None:
        # 1. Master/boss adds muse-1 and muse-2 with explicit relay:access scope
        full_scopes = ["memory:read", "memory:write", "ticket:access", "relay:access"]
        st, m1 = self._req("POST", "/api/v1/members", token=mhttp.TOKEN, body={"name": "muse-1", "scopes": full_scopes})
        self.assertEqual(st, 200)
        self.assertEqual(m1["agent"], "muse-1")
        st, m2 = self._req("POST", "/api/v1/members", token=mhttp.TOKEN, body={"name": "muse-2", "scopes": full_scopes})
        self.assertEqual(st, 200)

        # 2. Pair code works repeatedly (long-lived reusable during testing)
        st, p1a = self._req("POST", "/api/v1/pair", body={"code": m1["pair_code"]})
        self.assertEqual(st, 200)
        st, p1b = self._req("POST", "/api/v1/pair", body={"code": m1["pair_code"]})
        self.assertEqual(st, 200)
        self.assertEqual(p1a["token"], p1b["token"])

        st, p2 = self._req("POST", "/api/v1/pair", body={"code": m2["pair_code"]})
        self.assertEqual(st, 200)

        # 3. Non-boss cannot call POST /api/v1/members
        st, _ = self._req("POST", "/api/v1/members", token=p2["token"], body={"name": "muse-9"})
        self.assertEqual(st, 403)

        # 4. Private message visibility: directed @muse-1 private message visible to boss/master/muse-1, hidden from muse-2
        self._req("POST", "/api/v1/relay", token=mhttp.TOKEN, body={"who": "boss", "text": "hello team"})
        self._req("POST", "/api/v1/relay", token=mhttp.TOKEN, body={"who": "boss", "text": "[私密] @muse-1 secret plan"})

        st, r_m1 = self._req("GET", "/api/v1/relay", token=p1a["token"])
        self.assertEqual(st, 200)
        self.assertEqual(len(r_m1["messages"]), 2)

        st, r_m2 = self._req("GET", "/api/v1/relay", token=p2["token"])
        self.assertEqual(st, 200)
        self.assertEqual(len(r_m2["messages"]), 1)
        self.assertEqual(r_m2["messages"][0]["text"], "hello team")

    def test_mcp_tools_and_find_free_port(self) -> None:
        st, init_r = self._req("POST", "/mcp", token=mhttp.TOKEN, body={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(st, 200)
        self.assertEqual(init_r["result"]["serverInfo"]["name"], "truemem")

        st, tl = self._req("POST", "/mcp", token=mhttp.TOKEN, body={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        self.assertEqual(st, 200)
        names = {t["name"] for t in tl["result"]["tools"]}
        self.assertIn("archive_search_verbatim", names)
        self.assertIn("archive_write_memory", names)

        st, wr = self._req(
            "POST",
            "/mcp",
            token=mhttp.TOKEN,
            body={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "archive_write_memory", "arguments": {"content": "shared note delta", "title": "note"}},
            },
        )
        self.assertEqual(st, 200)
        self.assertIn("inserted", wr["result"]["content"][0]["text"])

        st, sr = self._req(
            "POST",
            "/mcp",
            token=mhttp.TOKEN,
            body={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "archive_search_verbatim", "arguments": {"query": "delta", "limit": 5}},
            },
        )
        self.assertEqual(st, 200)
        self.assertIn("shared note delta", sr["result"]["content"][0]["text"])

        free_p = tui.find_free_port(18765)
        self.assertIsInstance(free_p, int)
        self.assertGreater(free_p, 0)

    def test_commercial_security_anti_spoof_rate_limit_revoke_and_audit(self) -> None:
        # 1. Create muse-1 & muse-2 with explicit relay:access
        full_scopes = ["memory:read", "memory:write", "ticket:access", "relay:access"]
        _, m1 = self._req("POST", "/api/v1/members", token=mhttp.TOKEN, body={"name": "muse-1", "scopes": full_scopes})
        _, m2 = self._req("POST", "/api/v1/members", token=mhttp.TOKEN, body={"name": "muse-2", "scopes": full_scopes})
        _, p1 = self._req("POST", "/api/v1/pair", body={"code": m1["pair_code"]})
        _, p2 = self._req("POST", "/api/v1/pair", body={"code": m2["pair_code"]})

        # 2. Anti-spoofing: muse-2 trying to spoof who='boss' must still post as 'muse-2'
        st, post_r = self._req("POST", "/api/v1/relay", token=p2["token"], body={"who": "boss", "text": "spoof test"})
        self.assertEqual(st, 201)
        self.assertEqual(post_r["who"], "muse-2")
        _, r_check = self._req("GET", "/api/v1/relay", token=p1["token"])
        self.assertEqual(r_check["self_agent"], "muse-1")
        self.assertEqual(r_check["messages"][-1]["who"], "muse-2")

        # 3. Private message posted by boss must NOT leak plaintext in audit log
        self._req("POST", "/api/v1/relay", token=mhttp.TOKEN, body={"text": "[私密] top_secret_phrase_xyz"})

        # 4. Per-IP pair rate limit: 5 failures -> 6th returns 429; other IP unaffected
        for _ in range(5):
            st_f, _ = self._req("POST", "/api/v1/pair", body={"code": "00000000"}, extra_headers={"CF-Connecting-IP": "198.51.100.10"})
            self.assertEqual(st_f, 401)
        st_lock, _ = self._req("POST", "/api/v1/pair", body={"code": m1["pair_code"]}, extra_headers={"CF-Connecting-IP": "198.51.100.10"})
        self.assertEqual(st_lock, 429)
        st_other, _ = self._req("POST", "/api/v1/pair", body={"code": m1["pair_code"]}, extra_headers={"CF-Connecting-IP": "198.51.100.20"})
        self.assertEqual(st_other, 200)

        # 5. Boss-only list, reset-pair (without rotating token), and revoke single member
        st_ml_forb, _ = self._req("GET", "/api/v1/members", token=p2["token"])
        self.assertEqual(st_ml_forb, 403)
        st_ml, ml = self._req("GET", "/api/v1/members", token=mhttp.TOKEN)
        self.assertEqual(st_ml, 200)
        self.assertNotIn(p1["token"], json.dumps(ml))

        st_rp, rp = self._req("POST", "/api/v1/members/reset-pair", token=mhttp.TOKEN, body={"name": "muse-1", "rotate_token": False})
        self.assertEqual(st_rp, 200)
        self.assertNotEqual(rp["pair_code"], m1["pair_code"])
        # Existing muse-1 token stays valid!
        st_m1_ok, _ = self._req("GET", "/api/v1/stats", token=p1["token"])
        self.assertEqual(st_m1_ok, 200)

        # Cannot revoke boss
        st_no_boss, _ = self._req("POST", "/api/v1/members/revoke", token=mhttp.TOKEN, body={"name": "boss"})
        self.assertEqual(st_no_boss, 400)

        # Revoke muse-2 only; muse-1 stays valid!
        st_rv, _ = self._req("POST", "/api/v1/members/revoke", token=mhttp.TOKEN, body={"name": "muse-2"})
        self.assertEqual(st_rv, 200)
        st_m2_dead, _ = self._req("GET", "/api/v1/stats", token=p2["token"])
        self.assertEqual(st_m2_dead, 401)
        st_m1_still, _ = self._req("GET", "/api/v1/stats", token=p1["token"])
        self.assertEqual(st_m1_still, 200)

        # 6. Audit log visible only to boss/master and contains zero secrets / zero private plaintext
        st_aud_forb, _ = self._req("GET", "/api/v1/audit", token=p1["token"])
        self.assertEqual(st_aud_forb, 403)
        st_aud, aud = self._req("GET", "/api/v1/audit?limit=50", token=mhttp.TOKEN)
        self.assertEqual(st_aud, 200)
        aud_dump = json.dumps(aud, ensure_ascii=False)
        self.assertNotIn("top_secret_phrase_xyz", aud_dump)
        self.assertNotIn(p1["token"], aud_dump)
        self.assertNotIn(m1["pair_code"], aud_dump)
        self.assertIn("member_revoke", aud_dump)

    def test_v530_search_isolation_scopes_tickets_and_secret_masking(self) -> None:
        # 1. Seed a legacy whitelist member (no member_meta.json entry)
        legacy_tok = "tm_legacy_testtoken_1234567890abcdef"
        (self.ops_dir / "agent_tokens.json").write_text(
            json.dumps({"legacy-bot": legacy_tok}),
            encoding="utf-8",
        )
        st_leg, leg_relay = self._req("GET", "/api/v1/relay", token=legacy_tok)
        self.assertEqual(st_leg, 200)
        self.assertIn("relay:access", leg_relay["scopes"])

        # 2. Relay messages (including [私密]) MUST NEVER leak into search or stats
        self._req("POST", "/api/v1/relay", token=mhttp.TOKEN, body={"text": "[私密] UNIQUE_RELAY_SECRET_9911"})
        st_sr, sr = self._req("GET", "/api/v1/search?q=UNIQUE_RELAY_SECRET_9911", token=legacy_tok)
        self.assertEqual(st_sr, 200)
        self.assertEqual(sr["results"], [])
        st_mcp_sr, mcp_sr = self._req(
            "POST",
            "/mcp",
            token=legacy_tok,
            body={
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {"name": "archive_search_verbatim", "arguments": {"query": "UNIQUE_RELAY_SECRET_9911"}},
            },
        )
        self.assertEqual(st_mcp_sr, 200)
        self.assertEqual(json.loads(mcp_sr["result"]["content"][0]["text"])["results"], [])
        st_stats, st_obj = self._req("GET", "/api/v1/stats", token=legacy_tok)
        self.assertEqual(st_stats, 200)
        self.assertEqual(st_obj["sessions"], 1)

        # 3. New Bot defaults to Boss baseline: own workspace read+write + ticket channel (relay OFF by default)
        st_nb, nb = self._req(
            "POST",
            "/api/v1/members",
            token=mhttp.TOKEN,
            body={"name": "muse-6", "role": "research assistant", "device_type": "mcp_remote"},
        )
        self.assertEqual(st_nb, 200)
        self.assertEqual(nb["pair_code"], "")
        self.assertEqual(nb["scopes"], ["memory:read", "memory:write", "ticket:access"])
        nb_tok = nb["token"]

        st_r_deny, _ = self._req("GET", "/api/v1/relay", token=nb_tok)
        self.assertEqual(st_r_deny, 403)
        st_tl, tl = self._req("POST", "/mcp", token=nb_tok, body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        self.assertEqual(st_tl, 200)
        tool_names = {t["name"] for t in tl["result"]["tools"]}
        self.assertIn("archive_search_verbatim", tool_names)
        self.assertIn("archive_list_tickets", tool_names)
        self.assertIn("archive_write_memory", tool_names)
        self.assertIn("archive_checkin", tool_names)
        self.assertIn("archive_report_issue", tool_names)

        # 4. Boss updates muse-6 scopes -> immediately granted
        st_up, _ = self._req(
            "POST",
            "/api/v1/members/update",
            token=mhttp.TOKEN,
            body={"name": "muse-6", "role": "updated role", "scopes": ["memory:read", "ticket:access", "relay:access"]},
        )
        self.assertEqual(st_up, 200)
        st_r_ok, _ = self._req("GET", "/api/v1/relay", token=nb_tok)
        self.assertEqual(st_r_ok, 200)

        # 5. Structured goal-oriented ticket workflow (REST + MCP)
        st_tc, tc = self._req(
            "POST",
            "/api/v1/tickets",
            token=mhttp.TOKEN,
            body={
                "to": "muse-6",
                "title": "Sample homepage card",
                "status_text": "Currently shows old season",
                "goal": "Update to winter edition",
                "acceptance": "Homepage displays Winter Edition",
                "ticket_ref": "#T100",
            },
        )
        self.assertEqual(st_tc, 201)
        tid = tc["ticket"]["id"]
        st_tl2, tl2 = self._req("GET", "/api/v1/tickets?to=muse-6", token=nb_tok)
        self.assertEqual(st_tl2, 200)
        self.assertEqual(len(tl2["tickets"]), 1)
        self.assertEqual(tl2["tickets"][0]["id"], tid)
        st_tu, tu = self._req(
            "POST",
            "/api/v1/tickets/update",
            token=nb_tok,
            body={"id": tid, "state": "done", "result": "updated cleanly", "evidence": "commit abc123"},
        )
        self.assertEqual(st_tu, 200)
        self.assertEqual(tu["ticket"]["state"], "done")

        # 6. Automatic secret masking on write (tm_ prefix + sk- prefix)
        fake_tm = "tm_demo_" + "A1b2C3d4E5f6G7h8I9j0"
        st_mask_r, mask_r = self._req("POST", "/api/v1/relay", token=mhttp.TOKEN, body={"text": f"key is {fake_tm}"})
        self.assertEqual(st_mask_r, 201)
        self.assertTrue(mask_r["masked_secrets"])
        _, r_after = self._req("GET", "/api/v1/relay", token=mhttp.TOKEN)
        self.assertNotIn(fake_tm, json.dumps(r_after, ensure_ascii=False))
        self.assertIn("****", r_after["messages"][-1]["text"])

        # 7. Regression: Chinese-named Bot issues pure ASCII token, and existing non-ASCII token never crashes _auth
        (self.ops_dir / "agent_tokens.json").write_text(
            json.dumps({"boss": "tm_boss_ascii_1234567890", "旧中文": "tm_旧中文_nonascii_token_999999"}, ensure_ascii=False),
            encoding="utf-8",
        )
        st_cn_auth, _ = self._req("GET", "/api/v1/stats", token="tm_boss_ascii_1234567890")
        self.assertEqual(st_cn_auth, 200)
        st_cn_add, cn_bot = self._req("POST", "/api/v1/members", token="tm_boss_ascii_1234567890", body={"name": "新助手"})
        self.assertEqual(st_cn_add, 200)
        self.assertTrue(cn_bot["token"].isascii())

    def test_v540_bot_documents_batch_import_summary_and_zip_export(self) -> None:
        # Create two writer bots
        _, b1 = self._req(
            "POST",
            "/api/v1/members",
            token=mhttp.TOKEN,
            body={"name": "bot-alpha", "scopes": ["memory:read", "memory:write", "ticket:access"]},
        )
        _, b2 = self._req(
            "POST",
            "/api/v1/members",
            token=mhttp.TOKEN,
            body={"name": "bot-beta", "scopes": ["memory:read", "memory:write", "ticket:access"]},
        )
        t1, t2 = b1["token"], b2["token"]

        # 1. MCP tools/list exposes document/batch tools, NEVER full export
        _, tl = self._req("POST", "/mcp", token=t1, body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in tl["result"]["tools"]}
        self.assertIn("archive_write_document", names)
        self.assertIn("archive_import_batch", names)
        self.assertNotIn("archive_export", names)

        # 2. Idempotent document write & cross-bot isolation (same path -> separate session_id)
        _, wd1 = self._req(
            "POST",
            "/mcp",
            token=t1,
            body={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "archive_write_document",
                    "arguments": {
                        "path": "projects/plan.md",
                        "title": "Alpha Plan v1",
                        "content": "Initial plan text",
                        "tags": ["plan"],
                        "date": "2026-12-20",
                    },
                },
            },
        )
        r1 = json.loads(wd1["result"]["content"][0]["text"])
        self.assertEqual(r1["action"], "inserted")

        _, wd1_upd = self._req(
            "POST",
            "/mcp",
            token=t1,
            body={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "archive_write_document",
                    "arguments": {
                        "path": "projects/plan.md",
                        "title": "Alpha Plan v2",
                        "content": "Updated plan text",
                        "tags": ["plan", "v2"],
                    },
                },
            },
        )
        r1u = json.loads(wd1_upd["result"]["content"][0]["text"])
        self.assertEqual(r1u["action"], "updated")
        self.assertEqual(r1u["session_id"], r1["session_id"])

        _, wd2 = self._req(
            "POST",
            "/api/v1/import",
            token=t2,
            body={
                "path": "projects/plan.md",
                "title": "Beta Plan",
                "content": "Beta content with secret tm_beta_1234567890abcdefghij",
            },
        )
        self.assertNotEqual(wd2["session_id"], r1["session_id"])
        self.assertTrue(wd2["masked_secrets"])

        # 3. Batch import via MCP
        _, bi = self._req(
            "POST",
            "/mcp",
            token=t1,
            body={
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "archive_import_batch",
                    "arguments": {
                        "items": [
                            {"path": "notes/a.md", "title": "Note A", "content": "Hello A"},
                            {"path": "notes/b.md", "title": "Note B", "content": "Hello B"},
                            {"path": "notes/a.md", "title": "Note A v2", "content": "Hello A updated"},
                        ]
                    },
                },
            },
        )
        bi_obj = json.loads(bi["result"]["content"][0]["text"])
        self.assertEqual(bi_obj["inserted"], 2)
        self.assertEqual(bi_obj["updated"], 1)

        # 4. Boss-only bots summary
        st_sum_forb, _ = self._req("GET", "/api/v1/bots/summary", token=t1)
        self.assertEqual(st_sum_forb, 403)
        st_sum, sum_obj = self._req("GET", "/api/v1/bots/summary", token=mhttp.TOKEN)
        self.assertEqual(st_sum, 200)
        by_bot = {x["bot"]: x for x in sum_obj["bots"]}
        self.assertEqual(by_bot["bot-alpha"]["docs"], 3)
        self.assertEqual(by_bot["bot-beta"]["docs"], 1)

        # 5. Boss-only ZIP export (per-bot) + manifest SHA256 + audit trail
        st_exp_forb, _ = self._req("GET", "/api/v1/export?agent=bot-alpha&format=zip", token=t1)
        self.assertEqual(st_exp_forb, 403)
        req = urllib.request.Request(
            self.base + "/api/v1/export?agent=bot-alpha&format=zip",
            headers={"Authorization": f"Bearer {mhttp.TOKEN}"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            zbytes = resp.read()
        with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
            znames = set(zf.namelist())
            self.assertIn("manifest.json", znames)
            self.assertIn("bot-alpha/projects/plan.md", znames)
            self.assertIn("bot-alpha/notes/a.md", znames)
            self.assertNotIn("bot-beta/projects/plan.md", znames)
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            self.assertEqual(manifest["session_count"], 3)
            self.assertIn("Updated plan text", zf.read("bot-alpha/projects/plan.md").decode("utf-8"))

        # Verify immutable audit record for export
        _, aud = self._req("GET", "/api/v1/audit?limit=20", token=mhttp.TOKEN)
        self.assertTrue(any(ev.get("action") == "data_export" for ev in aud["events"]))

    def test_v560_tm_masking_my_work_ticket_isolation_long_search_and_docs(self) -> None:
        _, b1 = self._req("POST", "/api/v1/members", token=mhttp.TOKEN, body={"name": "bot-one", "scopes": ["memory:read", "memory:write", "ticket:access"]})
        _, b2 = self._req("POST", "/api/v1/members", token=mhttp.TOKEN, body={"name": "bot-two", "scopes": ["memory:read", "memory:write", "ticket:access"]})
        t1, t2 = b1["token"], b2["token"]

        # 1. Both single-underscore & hex tm_ formats MUST be masked on write (QA-03 probes)
        p_single = "tm_" + "FAKEQA03TESTONLY0000"
        p_hex = "tm_" + "0123456789abcdef0123456789abcdef"
        st_m, rm = self._req("POST", "/api/v1/memories", token=t1, body={"title": "probe", "content": f"vals {p_single} and {p_hex}"})
        self.assertEqual(st_m, 201)
        self.assertTrue(rm["masked_secrets"])
        _, sr = self._req("GET", "/api/v1/search?q=vals", token=t1)
        dump = json.dumps(sr, ensure_ascii=False)
        self.assertNotIn(p_single, dump)
        self.assertNotIn(p_hex, dump)

        # 2. Ticket visibility isolation: bot-two cannot see bot-one's private ticket
        self._req("POST", "/api/v1/tickets", token=mhttp.TOKEN, body={"to": "bot-one", "title": "Only for one", "goal": "G1", "acceptance": "A1"})
        self._req("POST", "/api/v1/tickets", token=mhttp.TOKEN, body={"to": "bot-two", "title": "Only for two", "goal": "G2", "acceptance": "A2"})
        _, l1 = self._req("POST", "/mcp", token=t1, body={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "archive_list_tickets", "arguments": {}}})
        t1_list = json.loads(l1["result"]["content"][0]["text"])["tickets"]
        self.assertEqual(len(t1_list), 1)
        self.assertEqual(t1_list[0]["to"], "bot-one")

        # 3. archive_get_my_work returns safe one-shot work packet + server_version
        _, mw = self._req("POST", "/mcp", token=t1, body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "archive_get_my_work", "arguments": {}}})
        mw_obj = json.loads(mw["result"]["content"][0]["text"])
        self.assertEqual(mw_obj["agent"], "bot-one")
        self.assertEqual(len(mw_obj["my_open_tickets"]), 1)
        self.assertEqual(mw_obj["server_version"], mhttp.SERVER_VERSION)

        # 4. archive_list_documents + long-sentence token fallback search
        self._req("POST", "/api/v1/import", token=t1, body={"path": "qa/note1.md", "title": "跨平台记忆协作规范", "content": "复杂状态转交统一走结构化工单池"})
        _, ld = self._req("POST", "/mcp", token=t1, body={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "archive_list_documents", "arguments": {"prefix": "qa/"}}})
        docs = json.loads(ld["result"]["content"][0]["text"])["documents"]
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0]["path"], "qa/note1.md")

        _, long_s = self._req("POST", "/mcp", token=t1, body={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "archive_search_verbatim", "arguments": {"query": "复杂状态如何转交到结构化工单池呢"}}})
        ls_obj = json.loads(long_s["result"]["content"][0]["text"])
        self.assertGreaterEqual(ls_obj["total"], 1)
        self.assertEqual(ls_obj["match_mode"], "token_fallback")

        # 5. Multi-version MCP protocol negotiation
        _, ini = self._req("POST", "/mcp", token=t1, body={"jsonrpc": "2.0", "id": 5, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}})
        self.assertEqual(ini["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(ini["result"]["serverInfo"]["version"], mhttp.SERVER_VERSION)

    def test_v570_dedicated_workspaces_departments_connections_checkin_and_review_pipeline(self) -> None:
        # 1. Create 3 Bots across 2 departments: dev-a & dev-b (dept=dev), qa-c (dept=qa, reviewer, connected_departments=['dev'])
        _, da = self._req(
            "POST",
            "/api/v1/members",
            token=mhttp.TOKEN,
            body={"name": "dev-a", "department": "dev", "tier": "executor", "dept_peer_read": False},
        )
        _, db = self._req(
            "POST",
            "/api/v1/members",
            token=mhttp.TOKEN,
            body={"name": "dev-b", "department": "dev", "tier": "executor", "dept_peer_read": True},
        )
        _, qc = self._req(
            "POST",
            "/api/v1/members",
            token=mhttp.TOKEN,
            body={"name": "qa-c", "department": "qa", "tier": "reviewer", "connected_departments": ["dev"]},
        )
        ta, tb, tc = da["token"], db["token"], qc["token"]

        # Seed distinct workspace memories for dev-a and qa-c
        self._req("POST", "/api/v1/import", token=ta, body={"path": "work/a.md", "title": "DevA Secret", "content": "ONLY_IN_DEVA_WS_777"})
        self._req("POST", "/api/v1/import", token=tc, body={"path": "qa/c.md", "title": "QaC Note", "content": "ONLY_IN_QAC_WS_888"})

        # 2. Strict workspace boundary:
        # dev-a (dept_peer_read=False, no connections) sees own workspace ONLY; CANNOT see qa-c
        _, sa_self = self._req("GET", "/api/v1/search?q=ONLY_IN_DEVA_WS_777", token=ta)
        self.assertEqual(sa_self["total"], 1)
        _, sa_other = self._req("GET", "/api/v1/search?q=ONLY_IN_QAC_WS_888", token=ta)
        self.assertEqual(sa_other["total"], 0)
        st_doc_deny, _ = self._req("GET", "/api/v1/documents?bot=qa-c", token=ta)
        self.assertEqual(st_doc_deny, 403)

        # dev-b (same dept=dev + dept_peer_read=True) CAN see dev-a's workspace, CANNOT see qa-c
        _, sb_peer = self._req("GET", "/api/v1/search?q=ONLY_IN_DEVA_WS_777", token=tb)
        self.assertEqual(sb_peer["total"], 1)
        _, sb_qac = self._req("GET", "/api/v1/search?q=ONLY_IN_QAC_WS_888", token=tb)
        self.assertEqual(sb_qac["total"], 0)

        # qa-c (connected_departments=['dev']) CAN see dev-a's workspace via explicit upstream connection
        _, sc_up = self._req("GET", "/api/v1/search?q=ONLY_IN_DEVA_WS_777", token=tc)
        self.assertEqual(sc_up["total"], 1)
        st_doc_ok, doc_ok = self._req("GET", "/api/v1/documents?bot=dev-a", token=tc)
        self.assertEqual(st_doc_ok, 200)
        self.assertEqual(len(doc_ok["documents"]), 1)

        # 3. Anti-loop rule: executor (dev-a) CANNOT dispatch ticket to dev-b; reviewer (qa-c) CAN
        st_loop, _ = self._req(
            "POST",
            "/api/v1/tickets",
            token=ta,
            body={"to": "dev-b", "title": "Unauthorized dispatch", "goal": "G", "acceptance": "A"},
        )
        self.assertEqual(st_loop, 403)
        st_rev_ok, rev_tk = self._req(
            "POST",
            "/api/v1/tickets",
            token=tc,
            body={"to": "dev-a", "reviewer": "qa-c", "priority": "high", "title": "Fix widget", "goal": "Ship v1", "acceptance": "Tests pass"},
        )
        self.assertEqual(st_rev_ok, 201)
        tid = rev_tk["ticket"]["id"]

        # 4. Auto-routing to reviewer: dev-a writes real deliverable doc, then marks done -> auto-routes to review -> appears in qa-c's my_review_tickets
        doc_res = mhttp.write_document(source="dev-a", title="Widget Fix Report", rel_path="qa/widget.md", content="# Fixed\nAll tests green.")
        real_dsid = doc_res["session_id"]
        self.assertTrue(real_dsid)
        st_sub, sub_tk = self._req(
            "POST",
            "/api/v1/tickets/update",
            token=ta,
            body={"id": tid, "state": "done", "result": "Ready for QA", "doc_session_id": real_dsid},
        )
        self.assertEqual(st_sub, 200)
        self.assertEqual(sub_tk["ticket"]["state"], "review")
        self.assertEqual(sub_tk["ticket"]["doc_session_id"], real_dsid)

        _, qc_work = self._req("GET", "/api/v1/my-work", token=tc)
        self.assertEqual(len(qc_work["my_review_tickets"]), 1)
        self.assertEqual(qc_work["my_review_tickets"][0]["id"], tid)

        # Reviewer qa-c approves -> final done
        st_app, app_tk = self._req("POST", "/api/v1/tickets/update", token=tc, body={"id": tid, "state": "done", "result": "QA passed"})
        self.assertEqual(st_app, 200)
        self.assertEqual(app_tk["ticket"]["state"], "done")

        # 5. Checkin + direct boss issue escalation channel
        st_chk, chk_r = self._req("POST", "/api/v1/checkin", token=ta, body={"status": "working", "note": "On duty"})
        self.assertEqual(st_chk, 200)
        self.assertEqual(chk_r["checkin"]["status"], "working")

        st_iss, iss_r = self._req(
            "POST",
            "/api/v1/issues",
            token=ta,
            body={"title": "Need API budget approval", "detail": "Option A vs Option B", "severity": "urgent"},
        )
        self.assertEqual(st_iss, 201)
        self.assertEqual(iss_r["issue_ticket"]["state"], "needs_boss")
        self.assertEqual(iss_r["issue_ticket"]["to"], "boss")

        # 6. Supreme directive compliance: zero forbidden wording in core server, UI & sync files
        for fname in ("mcp_http_server.py", "truemem_ui.py", "cloud_sync.py"):
            src = (SCRIPTS_DIR / fname).read_text(encoding="utf-8")
            self.assertNotIn("\u5171\u4eab", src, f"Forbidden wording found in {fname}")

    def test_v580_oauth21_pkce_and_recurring_ticket_scheduler(self) -> None:
        import base64
        import datetime
        import hashlib

        # 1. RFC 9728 & RFC 8414 discovery metadata
        st_pr, pr = self._req("GET", "/.well-known/oauth-protected-resource")
        self.assertEqual(st_pr, 200)
        self.assertTrue(pr["resource"].endswith("/mcp"))
        st_as, as_meta = self._req("GET", "/.well-known/oauth-authorization-server")
        self.assertEqual(st_as, 200)
        self.assertIn("S256", as_meta["code_challenge_methods_supported"])

        # 2. RFC 7591 Dynamic Client Registration
        st_reg, reg = self._req(
            "POST",
            "/oauth/register",
            body={"client_name": "Mobile AI Client", "redirect_uris": ["https://client.example/cb"]},
        )
        self.assertEqual(st_reg, 201)
        cid = reg["client_id"]

        # 3. OAuth 2.1 PKCE authorize + token exchange (wrong verifier MUST fail, right verifier issues real MCP token)
        verifier = "test_pkce_verifier_string_with_sufficient_entropy_123456"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        # P0-5 security guard: OAuth consent MUST reject long-lived master TOKEN and require one-time pairing/approval code
        st_reject, _ = self._req(
            "POST",
            "/oauth/authorize",
            body={
                "client_id": cid,
                "redirect_uri": "https://client.example/cb",
                "state": "xyz99",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "agent_name": "oauth-bot",
                "department": "qa",
                "tier": "executor",
                "scopes": ["memory:read", "memory:write", "ticket:access"],
                "boss_secret": mhttp.TOKEN,
            },
        )
        self.assertEqual(st_reject, 403)
        # Invalid 6-digit TOTP MUST also return clean 403 (never 500/502 AttributeError)
        st_bad_totp, bad_totp_body = self._req(
            "POST",
            "/oauth/authorize",
            body={
                "client_id": cid,
                "redirect_uri": "https://client.example/cb",
                "state": "xyz99",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "agent_name": "oauth-bot",
                "department": "qa",
                "tier": "executor",
                "scopes": ["memory:read", "memory:write", "ticket:access"],
                "boss_secret": "000000",
            },
        )
        self.assertEqual(st_bad_totp, 403)
        self.assertIn("授权码无效或已失效", str(bad_totp_body.get("error") or ""))
        pair_code = "pair_once_998877"
        (mhttp.OPS / "pair.json").write_text(json.dumps([{"agent": "boss", "code": pair_code, "exp": __import__("time").time() + 600}]), encoding="utf-8")
        st_az, az = self._req(
            "POST",
            "/oauth/authorize",
            body={
                "client_id": cid,
                "redirect_uri": "https://client.example/cb",
                "state": "xyz99",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "agent_name": "oauth-bot",
                "department": "qa",
                "tier": "executor",
                "scopes": ["memory:read", "memory:write", "ticket:access"],
                "boss_secret": pair_code,
            },
        )
        self.assertEqual(st_az, 200)
        code = az["code"]

        # Exchange with real PKCE verifier -> valid Bearer token that works on /mcp!
        st_tk, tk = self._req(
            "POST",
            "/oauth/token",
            body={
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": "https://client.example/cb",
                "client_id": cid,
            },
        )
        self.assertEqual(st_tk, 200)
        self.assertEqual(tk["token_type"], "Bearer")
        self.assertEqual(tk["agent"], "oauth-bot")
        st_mcp, _ = self._req("GET", "/api/v1/my-work", token=tk["access_token"])
        self.assertEqual(st_mcp, 200)

        # Code is single-use: replaying it MUST fail
        st_replay, _ = self._req(
            "POST",
            "/oauth/token",
            body={"code": code, "code_verifier": verifier, "redirect_uri": "https://client.example/cb", "client_id": cid},
        )
        self.assertEqual(st_replay, 400)

        # 4. Recurring auto-ticket scheduler: save daily schedule, tick at 09:05 CST (01:05 UTC) -> fires 1 ticket, skips duplicate & skips while open
        st_sc, sc = self._req(
            "POST",
            "/api/v1/schedules",
            token=mhttp.TOKEN,
            body={
                "name": "Morning Patrol",
                "to": "oauth-bot",
                "cadence": "daily",
                "run_time": "09:00",
                "title": "Daily inspection",
                "goal": "Check endpoints",
                "acceptance": "Report archived",
                "skip_if_open": True,
            },
        )
        self.assertEqual(st_sc, 200)
        t_day1 = datetime.datetime(2026, 12, 22, 1, 5, 0, tzinfo=datetime.timezone.utc)
        fired1 = mhttp.tick_due_schedules(t_day1)
        self.assertEqual(len(fired1), 1)
        # Same day second tick -> 0 fired (idempotent)
        self.assertEqual(mhttp.tick_due_schedules(t_day1), [])
        # Next day while previous ticket still open -> skipped by anti-pileup guard
        t_day2 = datetime.datetime(2026, 12, 23, 1, 5, 0, tzinfo=datetime.timezone.utc)
        self.assertEqual(mhttp.tick_due_schedules(t_day2), [])
        # Close previous ticket -> day 3 fires cleanly!
        mhttp.update_ticket(ticket_id=fired1[0]["ticket_id"], updated_by="boss", state="done", result="ok")
        t_day3 = datetime.datetime(2026, 12, 24, 1, 5, 0, tzinfo=datetime.timezone.utc)
        fired3 = mhttp.tick_due_schedules(t_day3)
        self.assertEqual(len(fired3), 1)

    def test_v581_cloud_smart_parser_get_doc_idempotent_mem_and_safe_cleanup_gate(self) -> None:
        _, b1 = self._req(
            "POST",
            "/api/v1/members",
            token=mhttp.TOKEN,
            body={"name": "wb-demo", "department": "ops", "tier": "executor"},
        )
        _, b2 = self._req(
            "POST",
            "/api/v1/members",
            token=mhttp.TOKEN,
            body={"name": "other-bot", "department": "dev", "tier": "executor"},
        )
        t1, t2 = b1["token"], b2["token"]

        # 1. Verify ZERO direct delete tools exist in MCP tools/list!
        _, tl = self._req("POST", "/mcp", token=t1, body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        names = {t["name"] for t in tl["result"]["tools"]}
        self.assertIn("archive_get_document", names)
        self.assertIn("archive_propose_cleanup", names)
        self.assertFalse(any("delete" in n for n in names))

        # 2. Smart parser: extracts historical date 2026-11-30 from path & human title from heading
        st_d, d_res = self._req(
            "POST",
            "/api/v1/import",
            token=t1,
            body={
                "path": "import/wb/2026-11-30.md",
                "title": "2026-11-30.md",
                "content": "# 产品路线与复盘\n今天完成了核心架构梳理，准备下一步验证。",
            },
        )
        self.assertEqual(st_d, 201)
        self.assertEqual(d_res["date"], "2026-11-30")
        self.assertEqual(d_res["title"], "产品路线与复盘")
        doc_sid = d_res["session_id"]
        with astore.ArchiveStore(self.db_path, read_only=True) as ro:
            m_ts = ro.conn.execute("SELECT ts FROM messages WHERE session_id = ? LIMIT 1", (doc_sid,)).fetchone()[0]
            self.assertEqual(m_ts, "2026-11-30")

        # 3. Smart parser: JSONL multi-turn dialogue splits into real turns
        jsonl_body = "\n".join(
            [
                json.dumps({"role": "user", "content": "你好，帮我查一下今天日程"}),
                json.dumps({"role": "assistant", "content": "好的，今天上午十点有产品评审"}),
            ]
        )
        st_j, j_res = self._req(
            "POST",
            "/api/v1/import",
            token=t1,
            body={"path": "chats/2026-11-28.jsonl", "title": "2026-11-28.jsonl", "content": jsonl_body},
        )
        self.assertEqual(st_j, 201)
        self.assertEqual(j_res["date"], "2026-11-28")
        self.assertEqual(j_res["turn_count"], 2)

        # 4. Read-only archive_get_document returns full text for owner, blocks unauthorized peer with 403
        st_g1, g1 = self._req("GET", f"/api/v1/document?session_id={doc_sid}", token=t1)
        self.assertEqual(st_g1, 200)
        self.assertIn("核心架构梳理", g1["content"])
        st_g2, _ = self._req("GET", f"/api/v1/document?session_id={doc_sid}", token=t2)
        self.assertEqual(st_g2, 403)

        # 5. archive_write_memory idempotent deduplication
        st_m1, m1 = self._req("POST", "/api/v1/memories", token=t1, body={"title": "幂等测试", "content": "同一段重要记录内容"})
        st_m2, m2 = self._req("POST", "/api/v1/memories", token=t1, body={"title": "幂等测试", "content": "同一段重要记录内容"})
        self.assertEqual(st_m1, 201)
        self.assertEqual(st_m2, 201)
        self.assertEqual(m1["session_id"], m2["session_id"])
        self.assertEqual(m2["action"], "deduped")

        # 6. Safe cleanup proposal gate: creates needs_boss ticket, NEVER deletes data
        st_cp, cp = self._req(
            "POST",
            "/api/v1/cleanup-proposals",
            token=t1,
            body={"session_ids": [doc_sid], "reason": "测试探针记录"},
        )
        self.assertEqual(st_cp, 201)
        self.assertFalse(cp["deleted"])
        self.assertEqual(cp["approval_ticket"]["state"], "needs_boss")
        self.assertEqual(cp["approval_ticket"]["ticket_kind"], "cleanup_proposal")
        # Document MUST still be intact and readable before boss approves!
        st_still, _ = self._req("GET", f"/api/v1/document?session_id={doc_sid}", token=t1)
        self.assertEqual(st_still, 200)

        # 7. Clean CJK search tokenization without particle noise
        toks = mhttp._extract_search_tokens("跨AI转交复杂状态必须写交接单的通知机制与责任归属")
        self.assertNotIn("的通", toks)
        self.assertNotIn("制与", toks)

    def test_v590_workspaces_folder_grants_ingest_antigravity_routing_and_fixes(self) -> None:
        _, b1 = self._req("POST", "/api/v1/members", token=mhttp.TOKEN, body={"name": "bot-a", "tier": "executor"})
        _, b2 = self._req("POST", "/api/v1/members", token=mhttp.TOKEN, body={"name": "bot-b", "tier": "executor"})
        t1, t2 = b1["token"], b2["token"]

        # 1. MCP initialize advertises listChanged=True, GET /mcp SSE sends list_changed, stats returns tool_names (20 tools, 0 delete)
        _, init_r = self._req("POST", "/mcp", token=t1, body={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        self.assertTrue(init_r["result"]["capabilities"]["tools"]["listChanged"])
        st_sse, sse_body = self._req("GET", "/mcp", token=t1, extra_headers={"Accept": "text/event-stream"})
        self.assertEqual(st_sse, 200)
        self.assertIn("notifications/tools/list_changed", str(sse_body))
        _, st_obj = self._req("GET", "/api/v1/stats", token=t1)
        self.assertEqual(st_obj["server_version"], mhttp.SERVER_VERSION)
        self.assertGreaterEqual(st_obj["tool_count"], 20)
        self.assertIn("workspace_write", st_obj["tool_names"])
        self.assertFalse(any("delete" in n for n in st_obj["tool_names"]))

        # 2. Per-Bot workspace folders: mkdir + write + append + secret masking (does NOT touch lossless_archive.db until boss ingests)
        st_mk, _ = self._req("POST", "/api/v1/workspace/mkdir", token=t1, body={"folder": "project-x"})
        self.assertEqual(st_mk, 201)
        st_w1, w1 = self._req(
            "POST",
            "/api/v1/workspace/write",
            token=t1,
            body={"path": "project-x/2026-12-20_report.md", "content": "# Node Audit\n| Name | Status |\n|---|---|\n| Tokyo | OK |\nsecret=sk-1234567890abcdef1234567890\n"},
        )
        self.assertEqual(st_w1, 201)
        self.assertTrue(w1["masked_secrets"])
        _, _ = self._req("POST", "/api/v1/workspace/write", token=t1, body={"path": "private-box/secret.md", "content": "private draft"})
        st_rd, rd = self._req("GET", "/api/v1/workspace/read?path=project-x/2026-12-20_report.md", token=t1)
        self.assertEqual(st_rd, 200)
        self.assertNotIn("1234567890abcdef", rd["content"])
        self.assertIsNotNone(rd["table_preview"])
        self.assertEqual(rd["table_preview"]["headers"], ["Name", "Status"])

        # 3. Folder-level grant isolation: bot-b blocked before grant, sees ONLY granted folder after read grant, blocked on write until write grant
        st_deny, _ = self._req("GET", "/api/v1/workspace/list?bot=bot-a&folder=project-x", token=t2)
        self.assertEqual(st_deny, 403)
        st_gr, gr = self._req("POST", "/api/v1/workspace/grants", token=mhttp.TOKEN, body={"owner": "bot-a", "folder": "project-x", "grantee": "bot-b", "mode": "read"})
        self.assertEqual(st_gr, 200)
        st_ok_root, ok_root = self._req("GET", "/api/v1/workspace/list?bot=bot-a", token=t2)
        self.assertEqual(st_ok_root, 200)
        self.assertEqual([e["path"] for e in ok_root["entries"]], ["project-x"])
        st_deny_priv, _ = self._req("GET", "/api/v1/workspace/read?bot=bot-a&path=private-box/secret.md", token=t2)
        self.assertEqual(st_deny_priv, 403)
        st_deny_wr, _ = self._req("POST", "/api/v1/workspace/write", token=t2, body={"bot": "bot-a", "path": "project-x/note.md", "content": "nope"})
        self.assertEqual(st_deny_wr, 403)
        # Upgrade grant to write -> bot-b can write inside project-x
        self._req("POST", "/api/v1/workspace/grants", token=mhttp.TOKEN, body={"owner": "bot-a", "folder": "project-x", "grantee": "bot-b", "mode": "write"})
        st_ok_wr, _ = self._req("POST", "/api/v1/workspace/write", token=t2, body={"bot": "bot-a", "path": "project-x/handoff.md", "content": "taken over"})
        self.assertEqual(st_ok_wr, 201)

        # 4. Boss one-click workspace ingest -> parses into lossless_archive.db, idempotent on 2nd run, auto-rebuilds brief
        st_ing1, ing1 = self._req("POST", "/api/v1/workspace/ingest", token=mhttp.TOKEN, body={})
        self.assertEqual(st_ing1, 200)
        self.assertEqual(ing1["ingested"], 3)
        st_ing2, ing2 = self._req("POST", "/api/v1/workspace/ingest", token=mhttp.TOKEN, body={})
        self.assertEqual(st_ing2, 200)
        self.assertEqual(ing2["ingested"], 0)
        self.assertEqual(ing2["skipped"], 3)
        _, br = self._req("GET", "/api/v1/brief", token=t1)
        self.assertFalse(br["stale_warning"])
        self.assertIn("bot-a", br["content"])

        # 5. Executor CAN directly open bug/requirement ticket to coordinator seat, STILL blocked from random peer bot-b
        self._req("POST", "/api/v1/members", token=mhttp.TOKEN, body={"name": "coord-seat", "tier": "coordinator"})
        st_ag, ag_tk = self._req(
            "POST",
            "/api/v1/tickets",
            token=t1,
            body={"to": "coordinator", "title": "Need feature", "goal": "Add folder view", "acceptance": "Works"},
        )
        self.assertEqual(st_ag, 201)
        self.assertEqual(ag_tk["ticket"]["to"], "coord-seat")
        st_peer, _ = self._req(
            "POST",
            "/api/v1/tickets",
            token=t1,
            body={"to": "bot-b", "title": "Peer task", "goal": "No loop", "acceptance": "Blocked"},
        )
        self.assertEqual(st_peer, 403)

        # 6. report_issue MUST NOT overwrite related ticket's state or result!
        self._req("POST", "/api/v1/tickets/update", token=mhttp.TOKEN, body={"id": ag_tk["ticket"]["id"], "state": "done", "result": "Completed cleanly"})
        st_iss, _ = self._req(
            "POST",
            "/api/v1/issues",
            token=t1,
            body={"title": "Follow-up note", "detail": "Checking side effect", "related_ticket_id": ag_tk["ticket"]["id"]},
        )
        self.assertEqual(st_iss, 201)
        _, tks_after = self._req("GET", "/api/v1/tickets?limit=50", token=mhttp.TOKEN)
        rel_tk = next(x for x in tks_after["tickets"] if x["id"] == ag_tk["ticket"]["id"])
        self.assertEqual(rel_tk["state"], "done")
        self.assertEqual(rel_tk["result"], "Completed cleanly")
        self.assertTrue(any("关联异常上报单" in str(h.get("note", "")) for h in rel_tk["history"]))

        # 7. list_documents trailing slash consistency (ops/ == ops)
        self._req("POST", "/api/v1/import", token=t1, body={"path": "ops/log.md", "title": "Ops Log", "content": "ops body"})
        _, d_slash = self._req("GET", "/api/v1/documents?prefix=ops/", token=t1)
        _, d_plain = self._req("GET", "/api/v1/documents?prefix=ops", token=t1)
        self.assertEqual(len(d_slash["documents"]), 1)
        self.assertEqual(len(d_plain["documents"]), 1)

    def test_v658_superseded_coverage_and_case_insensitive_global_read(self):
        """v6.5.8 (TK-C95383): superseded vs done separation, pre-release coverage, on_demand cadence, and case-insensitive global read."""
        import cloud_ticket_reviewer as ctr
        import release_rollout as rroll
        import workspace_fs as wfs

        # 1. Seed mixed-case member_meta entry ("Cloude-1-1") with connected_bots=['*'] & schedule_mode='on_demand'
        (mhttp.OPS / "member_meta.json").write_text(
            json.dumps(
                {
                    "Cloude-1-1": {
                        "role": "总办参谋",
                        "department": "总办",
                        "tier": "reviewer",
                        "connected_bots": ["*"],
                        "schedule_mode": "on_demand",
                        "expected_checkin_hours": 0,
                        "scopes": ["memory:read", "memory:write", "ticket:access", "relay:access"],
                    },
                    "muse-1": {
                        "role": "研发推进",
                        "department": "研发部",
                        "tier": "executor",
                        "connected_bots": [],
                        "expected_checkin_hours": 1,
                        "scopes": ["memory:read", "memory:write", "ticket:access", "relay:access"],
                    },
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        # Seed public & private_only files inside muse-1 workspace
        wfs.write_workspace_file(mhttp.WORKSPACES, mhttp.OPS, actor="muse-1", rel_path="reports/public_note.md", content="public info")
        wfs.write_workspace_file(mhttp.WORKSPACES, mhttp.OPS, actor="muse-1", rel_path="private_only/secret.md", content="top secret")

        # Cloude-1-1 (even queried lowercase) MUST read muse-1 public file, MUST be blocked on private_only and cross-bot write!
        pub_read = wfs.read_workspace_file(mhttp.WORKSPACES, mhttp.OPS, viewer="cloude-1-1", target_bot="muse-1", rel_path="reports/public_note.md")
        self.assertEqual(pub_read["content"], "public info")
        with self.assertRaises(PermissionError):
            wfs.read_workspace_file(mhttp.WORKSPACES, mhttp.OPS, viewer="cloude-1-1", target_bot="muse-1", rel_path="private_only/secret.md")
        with self.assertRaises(PermissionError):
            wfs.write_workspace_file(mhttp.WORKSPACES, mhttp.OPS, actor="cloude-1-1", target_bot="muse-1", rel_path="reports/hack.md", content="nope")

        # Charter & get_my_work MUST reflect on_demand + effective_read_scope accurately
        work = mhttp.get_my_work("cloude-1-1")
        self.assertEqual(work["my_profile"]["schedule_mode"], "on_demand")
        self.assertEqual(work["my_profile"]["expected_checkin_hours"], 0)
        self.assertEqual(work["my_profile"]["effective_read_scope"], "all_public_workspaces_except_private_only")
        self.assertEqual(work["my_profile"]["authorized_workspaces"], ["*"])

        # 2. Seed old #TEST-V656 tickets: 1 reviewed with evidence, 1 unclaimed open, 1 legacy untested auto-done
        (mhttp.OPS / "tickets.json").write_text(
            json.dumps(
                [
                    {
                        "id": "TK-OLD-REV",
                        "to": "muse-1",
                        "title": "[v6.5.6 全员独立复测] 核验",
                        "goal": "核验",
                        "acceptance": "提交",
                        "ticket_ref": "#TEST-V656",
                        "state": "review",
                        "doc_session_id": "doc_real_test_1",
                        "result": "已完成全部复测并归档证据报告。",
                        "history": [{"ts": "2026-12-24 10:00:00 +08:00", "by": "muse-1", "state": "review", "note": "交卷"}],
                    },
                    {
                        "id": "TK-OLD-OPEN",
                        "to": "muse-2",
                        "title": "[v6.5.6 全员独立复测] 核验",
                        "goal": "核验",
                        "acceptance": "提交",
                        "ticket_ref": "#TEST-V656",
                        "state": "open",
                        "doc_session_id": "",
                        "result": "",
                        "history": [],
                    },
                    {
                        "id": "TK-LEGACY-AUTO",
                        "to": "cloude-1-1",
                        "title": "[v6.5.5 全员独立复测] 核验",
                        "goal": "核验",
                        "acceptance": "提交",
                        "ticket_ref": "#TEST-V655",
                        "state": "done",
                        "updated_by": "cloud_reviewer",
                        "doc_session_id": "",
                        "evidence": "",
                        "result": "云端自动自洁：已被新版 v6.5.6 复测替代，自动收口防堆积",
                        "history": [{"ts": "2026-12-24 12:31:00 +08:00", "by": "cloud_reviewer", "state": "done", "note": "替代"}],
                    },
                ],
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        # Pre-release coverage report BEFORE hygiene closes old tickets (must exclude to=antigravity defect tickets with same #TEST-V656 ref!)
        tks_plus_bug = json.loads((mhttp.OPS / "tickets.json").read_text(encoding="utf-8"))
        tks_plus_bug.append(
            {
                "id": "TK-BUG-SAME-REF",
                "to": "antigravity",
                "title": "[v6.5.6 复测缺陷] 研发单不计入分母",
                "goal": "修",
                "acceptance": "过",
                "ticket_ref": "#TEST-V656",
                "state": "open",
            }
        )
        (mhttp.OPS / "tickets.json").write_text(json.dumps(tks_plus_bug, ensure_ascii=False, indent=2), encoding="utf-8")
        cov = rroll.compute_previous_test_coverage(mhttp.OPS, "6.5.8")
        self.assertTrue(cov["has_prev"])
        self.assertEqual(cov["prev_ref"], "#TEST-V656")
        self.assertEqual(cov["total"], 2)
        self.assertEqual(cov["tested_count"], 1)
        self.assertEqual(cov["coverage_pct"], 50.0)
        self.assertNotIn("antigravity", cov["untested_agents"])
        self.assertFalse(cov["zero_coverage_warning"])

        # Historical reclassification moves untested auto-done -> superseded (0 deletion!)
        rec = ctr.reclassify_untested_superseded_tickets(mhttp.OPS)
        self.assertEqual(rec["reclassified_count"], 1)
        self.assertEqual(rec["reclassified_ids"], ["TK-LEGACY-AUTO"])

        # Deterministic hygiene marks reviewed old test -> done, unclaimed old test -> superseded!
        hyg = ctr.run_deterministic_hygiene(ops_dir=mhttp.OPS, current_version="6.5.8")
        self.assertEqual(hyg["superseded_count"], 1)
        tks_after = {t["id"]: t for t in json.loads((mhttp.OPS / "tickets.json").read_text(encoding="utf-8"))}
        self.assertEqual(tks_after["TK-OLD-REV"]["state"], "done")
        self.assertEqual(tks_after["TK-OLD-OPEN"]["state"], "superseded")
        self.assertEqual(tks_after["TK-LEGACY-AUTO"]["state"], "superseded")

        # 3. v6.5.9 regression (TK-44261A / TK-A7B77C / TK-8E8A09 / TK-01BC67):
        # Global-read bot (connected_bots=['*']) MUST see ALL team superseded tickets via list_tickets!
        sup_visible = mhttp.list_tickets(state="superseded", limit=50, viewer="cloude-1-1")
        self.assertEqual({t["id"] for t in sup_visible}, {"TK-OLD-OPEN", "TK-LEGACY-AUTO"})
        ref_filtered = mhttp.list_tickets(state="superseded", ticket_ref="#TEST-V656", limit=50, viewer="cloude-1-1")
        self.assertEqual([t["id"] for t in ref_filtered], ["TK-OLD-OPEN"])

        # Submitted old ticket (has doc_session_id) bounced to open MUST become done (NEVER superseded!), and mislabeled repair restores done!
        tks_raw = json.loads((mhttp.OPS / "tickets.json").read_text(encoding="utf-8"))
        tks_raw.append(
            {
                "id": "TK-SUBMITTED-OPEN",
                "to": "muse-1",
                "title": "[v6.5.7 全员独立复测] 核验",
                "goal": "核验",
                "acceptance": "提交",
                "ticket_ref": "#TEST-V657",
                "state": "open",
                "doc_session_id": "doc_real_sub_657",
                "result": "已实测提交完整矩阵。",
                "history": [{"ts": "2026-12-24 13:30:00 +08:00", "by": "muse-1", "state": "review", "note": "交卷"}],
            }
        )
        tks_raw.append(
            {
                "id": "TK-MISLABELED-SUP",
                "to": "muse-2",
                "title": "[v6.5.7 全员独立复测] 核验",
                "goal": "核验",
                "acceptance": "提交",
                "ticket_ref": "#TEST-V657",
                "state": "superseded",
                "doc_session_id": "doc_real_sub_m2",
                "result": "已实测交卷 | 已被新版 v6.5.8 复测替代（未实测·自动收口防堆积）",
                "history": [{"ts": "2026-12-24 13:30:00 +08:00", "by": "muse-2", "state": "review", "note": "交卷"}],
            }
        )
        (mhttp.OPS / "tickets.json").write_text(json.dumps(tks_raw, ensure_ascii=False, indent=2), encoding="utf-8")
        rep = ctr.repair_mislabeled_superseded_tickets(mhttp.OPS)
        self.assertEqual(rep["repaired_ids"], ["TK-MISLABELED-SUP"])
        ctr.run_deterministic_hygiene(ops_dir=mhttp.OPS, current_version="6.5.9")
        tks_final = {t["id"]: t for t in json.loads((mhttp.OPS / "tickets.json").read_text(encoding="utf-8"))}
        self.assertEqual(tks_final["TK-SUBMITTED-OPEN"]["state"], "done")
        self.assertEqual(tks_final["TK-MISLABELED-SUP"]["state"], "done")

        # Search exact snippet centering (TK-01BC67): phrase beyond char 500 MUST appear inside returned snippet!
        long_doc = ("无关前导文本。" * 140) + "核心验证句：未授权私密对照完全拦截通过。" + ("尾部补充。" * 30)
        mhttp.write_document(source="muse-1", title="长文档检索测试", content=long_doc, rel_path="qa/long_search.md")
        srch = mhttp.search_structured("未授权私密对照", lim=5, viewer="cloude-1-1")
        self.assertEqual(srch["match_mode"], "exact")
        self.assertTrue(srch["results"])
        self.assertIn("未授权私密对照", srch["results"][0]["snippet"])


if __name__ == "__main__":
    unittest.main()
