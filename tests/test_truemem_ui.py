#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立台架单测：TrueMem · 真忆母仓本地控制台 API（概览、快照筛选、全文检索、原文分页、轨迹、Dream 溯源链接）。"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.parse
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import truemem_ui as ui  # noqa: E402


class TestTrueMemUI(unittest.TestCase):
    def test_full_api_chain_snapshots_turns_traces_search_dream(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"
            vault_dir = root / "vault"
            ops_dir = root / "ops_memory"
            vault_dir.mkdir()
            ops_dir.mkdir()

            with astore.ArchiveStore(db_path) as st:
                st.upsert_session(
                    session_id="wb_demo001",
                    source_platform="WorkBuddy/JSONL",
                    source_bucket="WorkBuddy",
                    date_str="2026-12-16",
                    title="[WorkBuddy] 全链路快照测试",
                    turn_count=2,
                    tool_call_count=1,
                    error_count=1,
                    summary="测试快照点击下钻原话与报错轨迹",
                )
                st.replace_session_messages(
                    "wb_demo001",
                    [
                        {"turn_no": 1, "role": "user", "ts": "2026-12-16 10:00:00", "content": "请验证真忆母仓全文检索引擎"},
                        {"turn_no": 2, "role": "assistant", "ts": "2026-12-16 10:00:05", "content": "已完成真忆母仓验证"},
                    ],
                )
                st.replace_session_traces(
                    "wb_demo001",
                    [{"seq": 1, "trace_kind": "tool_error", "tool_name": "Read", "is_error": True, "error_preview": "File not found"}],
                )
                st.commit()

            (ops_dir / "HOT_RULES.md").write_text(
                "# Hot\n- **[R-001] Demo Rule**: Check path first. `derived_from: wb_demo001` (2026-12-16)\n",
                encoding="utf-8",
            )

            backend = ui.TrueMemBackend(
                db_path=db_path,
                vault_dir=vault_dir,
                ops_memory_dir=ops_dir,
            )
            with astore.ArchiveStore(db_path) as st:
                st.upsert_session(
                    session_id="ds_demo002",
                    source_platform="DeepSeek/Export",
                    source_bucket="DeepSeek",
                    date_str="2026-12-10",
                    title="1a01a7c2-ce8f-43f5-9000-111111111111",
                    turn_count=18,
                    tool_call_count=0,
                    error_count=0,
                    summary='@scene#46:"测试" **真忆母仓跨平台架构** 构想讨论',
                )
                st.replace_session_messages(
                    "ds_demo002",
                    [
                        {"turn_no": 1, "role": "user", "ts": "2026-12-10 09:00:00", "content": "我想在多个工具里统一管理真忆母仓想法"},
                        {"turn_no": 2, "role": "assistant", "ts": "2026-12-10 09:00:08", "content": "可以采用跨平台光阴年轮星轨聚合真忆母仓"},
                    ],
                )
                # Duplicate injected-context & <cb_summary>/<analysis> noise regression test
                shared_injected = "This is summary only for context understanding. <analysis>本对话围绕**星轨验证模块**展开长期演进与复盘分析</analysis>"
                st.upsert_session(
                    session_id="wb_noise003",
                    source_platform="WorkBuddy/JSONL",
                    source_bucket="WorkBuddy",
                    date_str="2026-12-11",
                    title="<cb_summary>",
                    turn_count=3,
                    summary=shared_injected,
                )
                st.replace_session_messages(
                    "wb_noise003",
                    [
                        {"turn_no": 1, "role": "user", "ts": "2026-12-11 10:00:00", "content": shared_injected},
                        {"turn_no": 2, "role": "user", "ts": "2026-12-11 10:01:00", "content": shared_injected},
                    ],
                )
                st.upsert_session(
                    session_id="wb_noise004",
                    source_platform="WorkBuddy/JSONL",
                    source_bucket="WorkBuddy",
                    date_str="2026-12-12",
                    title="克隆上下文会话",
                    turn_count=1,
                    summary=shared_injected,
                )
                st.replace_session_messages(
                    "wb_noise004",
                    [{"turn_no": 1, "role": "user", "ts": "2026-12-12 10:00:00", "content": shared_injected}],
                )
                st.commit()
            srv = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(backend))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                html = urllib.request.urlopen(f"{base}/").read().decode("utf-8")
                self.assertIn("TrueMem", html)
                legacy_html = urllib.request.urlopen(f"{base}/legacy").read().decode("utf-8")
                self.assertIn("TrueMem · 真忆母仓", legacy_html)

                ov = json.loads(urllib.request.urlopen(f"{base}/api/overview").read().decode("utf-8"))
                self.assertEqual(ov["stats"]["sessions"], 4)

                snaps = json.loads(urllib.request.urlopen(f"{base}/api/snapshots?bucket=WorkBuddy").read().decode("utf-8"))
                self.assertEqual(snaps["total"], 3)
                self.assertIn("wb_demo001", [x["session_id"] for x in snaps["items"]])

                turns = json.loads(urllib.request.urlopen(f"{base}/api/session/wb_demo001/turns").read().decode("utf-8"))
                self.assertEqual(turns["returned_turns"], 2)
                self.assertIn("真忆母仓", turns["turns"][0]["content"])

                traces = json.loads(urllib.request.urlopen(f"{base}/api/session/wb_demo001/traces?errors_only=1").read().decode("utf-8"))
                self.assertEqual(traces["count"], 1)

                srch = json.loads(urllib.request.urlopen(f"{base}/api/search?q=%E7%9C%9F%E5%BF%86").read().decode("utf-8"))
                self.assertEqual(srch["count"], 2)
                self.assertEqual(len(srch["matched_session_ids"]), 2)
                self.assertEqual(len(srch["tool_breakdown"]), 2)

                # Verify dedup + <cb_summary>/<analysis>/boilerplate/markdown cleanup
                srch2 = json.loads(urllib.request.urlopen(f"{base}/api/search?q=%E6%98%9F%E8%BD%A8%E9%AA%8C%E8%AF%81").read().decode("utf-8"))
                self.assertEqual(srch2["count"], 1)
                self.assertGreaterEqual(srch2["folded_count"], 2)
                h0 = srch2["hits"][0]
                self.assertNotIn("<cb_summary>", h0["clean_title"])
                self.assertNotIn("<analysis>", h0["snippet"])
                self.assertNotIn("summary only for context", h0["snippet"].lower())
                self.assertNotIn("**", h0["snippet"])

                dream = json.loads(urllib.request.urlopen(f"{base}/api/dream").read().decode("utf-8"))
                self.assertEqual(len(dream["rules"]), 1)
                self.assertIn("wb_demo001", dream["rules"][0]["sessions"])

                cfg_req = urllib.request.Request(
                    f"{base}/api/dream/config",
                    data=json.dumps({"provider": "ollama", "model": "qwen2.5:7b", "base_url": "http://127.0.0.1:11434/v1"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                cfg_res = json.loads(urllib.request.urlopen(cfg_req).read().decode("utf-8"))
                self.assertTrue(cfg_res["ok"])
                self.assertEqual(cfg_res["config"]["provider"], "ollama")

                arb_req = urllib.request.Request(
                    f"{base}/api/dream/arbitrate",
                    data=json.dumps({"rule_id": "R-001", "decision": "approve"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                arb_res = json.loads(urllib.request.urlopen(arb_req).read().decode("utf-8"))
                self.assertTrue(arb_res["ok"])
                self.assertEqual(arb_res["status"], "approved")

                rings = json.loads(urllib.request.urlopen(f"{base}/api/timeline_rings").read().decode("utf-8"))
                self.assertEqual(rings["total_months"], 1)
                self.assertEqual(rings["total_items"], 4)
                ds_ring = next(x for x in rings["all_items"] if x["session_id"] == "ds_demo002")
                self.assertNotIn("1a01a7c2", ds_ring["quote"])
                self.assertNotIn("@scene", ds_ring["quote"])
                self.assertNotIn("**", ds_ring["essence"])

                req = urllib.request.Request(
                    f"{base}/api/ingest_note",
                    data=json.dumps({"title": "测试灵感", "content": "封存进手写区验证"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                seal = json.loads(urllib.request.urlopen(req).read().decode("utf-8"))
                self.assertTrue(seal["ok"])
                self.assertTrue((vault_dir / seal["file"]).exists())
            finally:
                srv.shutdown()
                srv.server_close()

    def test_v550_unified_bots_normalize_export_and_audit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"
            vault_dir = root / "vault"
            ops_dir = root / "ops_memory"
            vault_dir.mkdir()
            ops_dir.mkdir()

            with astore.ArchiveStore(db_path) as st:
                st.upsert_session(session_id="m_1", source_platform="muse-1", source_bucket="api", date_str="2026-12-20", title="Lowercase", turn_count=1)
                st.replace_session_messages("m_1", [{"turn_no": 1, "role": "document", "ts": "2026-12-20 10:00:00", "content": "note one"}])
                st.upsert_session(session_id="m_2", source_platform="Muse-1", source_bucket="api", date_str="2026-12-21", title="Uppercase", turn_count=1)
                st.replace_session_messages("m_2", [{"turn_no": 1, "role": "document", "ts": "2026-12-21 10:00:00", "content": "note two"}])
                st.upsert_session(session_id="loc_1", source_platform="OpenClaw", source_bucket="OpenClaw", date_str="2026-12-19", title="Local History", turn_count=1)
                st.replace_session_messages("loc_1", [{"turn_no": 1, "role": "document", "ts": "2026-12-19 10:00:00", "content": "local memory"}])
                st.upsert_session(session_id="rl_1", source_platform="boss", source_bucket="relay", date_str="2026-12-21", title="Chat", turn_count=1)
                st.replace_session_messages("rl_1", [{"turn_no": 1, "role": "document", "ts": "2026-12-21 11:00:00", "content": "chat hidden"}])
                st.upsert_session(session_id="fut_1", source_platform="OpenClaw", source_bucket="OpenClaw", date_str="2099-01-17", title="Future anomaly", turn_count=1)
                st.replace_session_messages("fut_1", [{"turn_no": 1, "role": "document", "ts": "2099-01-17 00:00:00", "content": "future date ignored"}])
                st.commit()

            backend = ui.TrueMemBackend(db_path=db_path, vault_dir=vault_dir, ops_memory_dir=ops_dir, workspaces_dir=root / "workspaces")
            srv = ThreadingHTTPServer(("127.0.0.1", 0), ui.make_handler(backend))
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                html = urllib.request.urlopen(f"{base}/legacy").read().decode("utf-8")
                self.assertIn("view-bots", html)
                self.assertIn("mobile-bottom-nav", html)
                self.assertIn("auditLogWrap", html)

                # Case-insensitive normalization merges Muse-1 & muse-1; relay stays isolated
                ov = json.loads(urllib.request.urlopen(f"{base}/api/overview").read().decode("utf-8"))
                bmap = {b["bucket"]: b["count"] for b in ov["buckets"]}
                self.assertEqual(bmap["muse-1"], 2)
                self.assertNotIn("Muse-1", bmap)
                self.assertEqual(bmap["OpenClaw"], 2)
                self.assertNotIn("boss", bmap)

                # Future anomalous date 2099-01-17 must be excluded from Chrono-Ring PRESENT
                rings_chk = json.loads(urllib.request.urlopen(f"{base}/api/timeline_rings").read().decode("utf-8"))
                self.assertNotEqual(rings_chk["present"], "2099.01")
                self.assertNotIn("fut_1", [x["session_id"] for x in rings_chk["all_items"]])

                # Create Chinese-named remote bot via unified UI API -> pure ASCII token AND immediate 0-memory Chrono-Ring
                req_c = urllib.request.Request(
                    f"{base}/api/bots/create",
                    data=json.dumps({"name": "新助手", "role": "phone helper", "scopes": ["memory:read", "ticket:access"]}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                created = json.loads(urllib.request.urlopen(req_c).read().decode("utf-8"))
                self.assertTrue(created["ok"])
                self.assertTrue(created["token"].isascii())
                self.assertEqual(created["pair_code"], "")

                ov2 = json.loads(urllib.request.urlopen(f"{base}/api/overview").read().decode("utf-8"))
                bmap2 = {b["bucket"]: b["count"] for b in ov2["buckets"]}
                self.assertIn("新助手", bmap2)
                self.assertEqual(bmap2["新助手"], 0)

                # Unified inventory shows BOTH paired & local sources without plaintext tokens
                bots = json.loads(urllib.request.urlopen(f"{base}/api/bots/all").read().decode("utf-8"))
                self.assertNotIn(created["token"], json.dumps(bots, ensure_ascii=False))
                self.assertIn("新助手", [x["agent"] for x in bots["paired"]])
                self.assertIn("OpenClaw", [x["agent"] for x in bots["local"]])

                # Export local/historical source (OpenClaw) as ZIP + verify audit log
                zbytes = urllib.request.urlopen(f"{base}/api/export?agent=OpenClaw&format=zip").read()
                with zipfile.ZipFile(io.BytesIO(zbytes), "r") as zf:
                    self.assertIn("manifest.json", zf.namelist())
                    manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                    self.assertEqual(manifest["session_count"], 2)

                # Export muse-1 captures normalized case records cleanly
                z_m = urllib.request.urlopen(f"{base}/api/export?agent=muse-1&format=zip").read()
                with zipfile.ZipFile(io.BytesIO(z_m), "r") as zf:
                    m2 = json.loads(zf.read("manifest.json").decode("utf-8"))
                    self.assertEqual(m2["session_count"], 2)

                # Read-only connection config: masked by default (no plaintext), reveal returns EXACT existing token without rotating, audited as token_view
                req_c0 = urllib.request.Request(
                    f"{base}/api/bots/connection",
                    data=json.dumps({"name": "新助手", "reveal": False}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                c0 = json.loads(urllib.request.urlopen(req_c0).read().decode("utf-8"))
                self.assertTrue(c0["ok"])
                self.assertIn("****", c0["token_masked"])
                self.assertNotIn("token", c0)

                req_c1 = urllib.request.Request(
                    f"{base}/api/bots/connection",
                    data=json.dumps({"name": "新助手", "reveal": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                c1 = json.loads(urllib.request.urlopen(req_c1).read().decode("utf-8"))
                self.assertTrue(c1["ok"])
                self.assertEqual(c1["token"], created["token"])

                # Rotate token (Explicit security rotation) keeps Bot & scopes intact and issues fresh ASCII token
                req_rot = urllib.request.Request(
                    f"{base}/api/bots/rotate-token",
                    data=json.dumps({"name": "新助手"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                rotated = json.loads(urllib.request.urlopen(req_rot).read().decode("utf-8"))
                self.assertTrue(rotated["ok"])
                self.assertTrue(rotated["token"].isascii())
                self.assertNotEqual(rotated["token"], created["token"])

                # Audit log visibly records data_export, member_add, token_view, and token_rotate
                aud = json.loads(urllib.request.urlopen(f"{base}/api/audit?limit=20").read().decode("utf-8"))
                actions = {e["action"] for e in aud["events"]}
                self.assertIn("data_export", actions)
                self.assertIn("member_add", actions)
                self.assertIn("token_view", actions)
                self.assertIn("token_rotate", actions)

                # V5.7 Task Hall: create ticket, inspect dashboard, approve ticket, verify bot department/tier update
                req_upd = urllib.request.Request(
                    f"{base}/api/bots/update",
                    data=json.dumps(
                        {
                            "name": "新助手",
                            "department": "内容运营",
                            "tier": "executor",
                            "dept_peer_read": True,
                            "connected_departments": ["产品研发"],
                            "connected_bots": ["muse-1"],
                            "expected_checkin_hours": 12,
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                upd_res = json.loads(urllib.request.urlopen(req_upd).read().decode("utf-8"))
                self.assertTrue(upd_res["ok"])
                self.assertEqual(upd_res["department"], "内容运营")
                self.assertTrue(upd_res["dept_peer_read"])

                req_tk = urllib.request.Request(
                    f"{base}/api/tasks/create",
                    data=json.dumps(
                        {
                            "to": "新助手",
                            "reviewer": "muse-1",
                            "priority": "high",
                            "title": "Weekly report",
                            "goal": "Archive weekly digest",
                            "acceptance": "Report saved in workspace",
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                tk_res = json.loads(urllib.request.urlopen(req_tk).read().decode("utf-8"))
                self.assertTrue(tk_res["ok"])
                tid = tk_res["ticket"]["id"]

                tdash = json.loads(urllib.request.urlopen(f"{base}/api/tasks/dashboard").read().decode("utf-8"))
                self.assertEqual(tdash["summary"]["open"], 1)
                self.assertIn("内容运营", tdash["departments"])

                req_act = urllib.request.Request(
                    f"{base}/api/tasks/action",
                    data=json.dumps({"id": tid, "action": "approve", "note": "Looks good"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                act_res = json.loads(urllib.request.urlopen(req_act).read().decode("utf-8"))
                self.assertTrue(act_res["ok"])
                self.assertEqual(act_res["ticket"]["state"], "done")

                # V5.8 Recurring schedule CRUD + run-now via Task Hall API
                req_sch = urllib.request.Request(
                    f"{base}/api/tasks/schedules/save",
                    data=json.dumps(
                        {
                            "name": "Daily Digest",
                            "to": "新助手",
                            "cadence": "daily",
                            "run_time": "09:00",
                            "title": "Daily digest",
                            "goal": "Archive digest",
                            "acceptance": "Doc saved",
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                sch_res = json.loads(urllib.request.urlopen(req_sch).read().decode("utf-8"))
                self.assertTrue(sch_res["ok"])
                sid_sch = sch_res["schedule"]["id"]

                req_run = urllib.request.Request(
                    f"{base}/api/tasks/schedules/run-now",
                    data=json.dumps({"id": sid_sch}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                run_res = json.loads(urllib.request.urlopen(req_run).read().decode("utf-8"))
                self.assertTrue(run_res["ok"])
                self.assertEqual(run_res["ticket"]["to"], "新助手")

                # V5.8 Built-in commercial web auth (first-run setup + PBKDF2 login + HttpOnly cookie + logout)
                setup_r = backend.setup_owner_auth("owner_demo", "StrongPass!2026")
                self.assertTrue(setup_r["ok"])
                self.assertTrue(backend.web_auth_enabled())
                # Now unauthenticated API call MUST return 401
                try:
                    urllib.request.urlopen(f"{base}/api/overview")
                    self.fail("Expected 401 when web auth enabled")
                except urllib.error.HTTPError as e:
                    self.assertEqual(e.code, 401)
                # Login with PBKDF2 password -> receives HttpOnly session cookie that unlocks /api/overview
                req_lg = urllib.request.Request(
                    f"{base}/api/auth/login",
                    data=json.dumps({"username": "owner_demo", "password": "StrongPass!2026"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_lg) as resp_lg:
                    set_ck = resp_lg.headers.get("Set-Cookie") or ""
                    self.assertIn("truemem_session=", set_ck)
                    self.assertIn("HttpOnly", set_ck)
                    cookie_pair = set_ck.split(";", 1)[0]
                req_authed = urllib.request.Request(f"{base}/api/overview", headers={"Cookie": cookie_pair})
                ov_authed = json.loads(urllib.request.urlopen(req_authed).read().decode("utf-8"))
                self.assertIn("stats", ov_authed)

                # V5.8 Cloud Sync status endpoint & config masking
                req_cs = urllib.request.Request(
                    f"{base}/api/cloud_sync/config",
                    data=json.dumps({"remote_url": "https://example.invalid", "token": "tm_syncdemo_1234567890abcdef"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Cookie": cookie_pair},
                    method="POST",
                )
                cs_res = json.loads(urllib.request.urlopen(req_cs).read().decode("utf-8"))
                self.assertTrue(cs_res["ok"])
                self.assertIn("****", cs_res["token_masked"])
                self.assertNotIn("1234567890abcdef", json.dumps(cs_res))

                # V5.9 Per-Bot Workspace Folders, CSV Online Table Preview, Folder Grants & Boss One-Click Ingest
                req_mk = urllib.request.Request(
                    f"{base}/api/workspace/mkdir",
                    data=json.dumps({"bot": "muse-1", "folder": "projects/table-demo"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Cookie": cookie_pair},
                    method="POST",
                )
                self.assertTrue(json.loads(urllib.request.urlopen(req_mk).read().decode("utf-8"))["ok"])

                req_wr = urllib.request.Request(
                    f"{base}/api/workspace/write",
                    data=json.dumps(
                        {
                            "bot": "muse-1",
                            "path": "projects/table-demo/nodes_2026-12-20.csv",
                            "content": "region,status,latency\ntokyo,ok,45ms\nosaka,ok,52ms\n",
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Cookie": cookie_pair},
                    method="POST",
                )
                wr_res = json.loads(urllib.request.urlopen(req_wr).read().decode("utf-8"))
                self.assertTrue(wr_res["ok"])

                req_rd = urllib.request.Request(
                    f"{base}/api/workspace/read?bot=muse-1&path=projects/table-demo/nodes_2026-12-20.csv",
                    headers={"Cookie": cookie_pair},
                )
                rd_res = json.loads(urllib.request.urlopen(req_rd).read().decode("utf-8"))
                self.assertIsNotNone(rd_res["table_preview"])
                self.assertEqual(rd_res["table_preview"]["headers"], ["region", "status", "latency"])
                self.assertEqual(rd_res["table_preview"]["total_rows"], 2)

                req_gr = urllib.request.Request(
                    f"{base}/api/workspace/grants/save",
                    data=json.dumps({"owner": "muse-1", "folder": "projects/table-demo", "grantee": "新助手", "mode": "read"}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Cookie": cookie_pair},
                    method="POST",
                )
                gr_res = json.loads(urllib.request.urlopen(req_gr).read().decode("utf-8"))
                self.assertTrue(gr_res["ok"])

                req_ing = urllib.request.Request(
                    f"{base}/api/workspace/ingest",
                    data=json.dumps({"bot": "", "force": False}).encode("utf-8"),
                    headers={"Content-Type": "application/json", "Cookie": cookie_pair},
                    method="POST",
                )
                ing_res = json.loads(urllib.request.urlopen(req_ing).read().decode("utf-8"))
                self.assertTrue(ing_res["ok"])
                self.assertEqual(ing_res["ingested"], 1)
                self.assertTrue((ops_dir / f"brief-{ing_res['brief_date']}.md").exists())
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
