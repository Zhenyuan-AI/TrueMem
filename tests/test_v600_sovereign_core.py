#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for TrueMem v6.0.0 Sovereign Core:
1. Unified VERSION & TRUEMEM_EDITION (local / cloud / box) single-repo version control
2. Authenticated encrypted .tmvault backup & restore (PBKDF2 + Encrypt-then-MAC, tamper rejection, token safety)
3. Bidirectional Cloud <-> Local incremental sync (sessions + workspaces + non-destructive conflict preservation)
4. Workspace ZIP export ingestion via universal_connectors
5. Chunked web upload (breaks 100MB gateway cap) & HTTP .tmvault endpoints
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import cloud_sync as csync  # noqa: E402
import mcp_http_server as mhttp  # noqa: E402
import truemem_ui as tui  # noqa: E402
import vault_crypto as vcrypto  # noqa: E402
import version_info as vinfo  # noqa: E402
import workspace_fs as wfs  # noqa: E402


def _make_sample_chatgpt_zip_bytes() -> bytes:
    convs = [
        {
            "id": "conv-demo-001",
            "title": "Sovereign Memory Architecture",
            "create_time": 1761000000,
            "current_node": "n2",
            "mapping": {
                "root": {"id": "root", "parent": None, "children": ["n1"], "message": None},
                "n1": {
                    "id": "n1",
                    "parent": "root",
                    "children": ["n2"],
                    "message": {
                        "author": {"role": "user"},
                        "create_time": 1761000001,
                        "content": {"parts": ["How do we keep personal memory sovereign?"]},
                    },
                },
                "n2": {
                    "id": "n2",
                    "parent": "n1",
                    "children": [],
                    "message": {
                        "author": {"role": "assistant"},
                        "create_time": 1761000010,
                        "content": {"parts": ["Store locally with open formats and encrypted sync."]},
                    },
                },
            },
        }
    ]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("conversations.json", json.dumps(convs, ensure_ascii=False))
    return buf.getvalue()


class TestV600SovereignCore(unittest.TestCase):
    def test_version_and_edition_control(self) -> None:
        self.assertEqual(vinfo.get_version(), (Path(__file__).resolve().parent.parent / "VERSION").read_text(encoding="utf-8").strip())
        orig = os.environ.get("TRUEMEM_EDITION")
        try:
            os.environ["TRUEMEM_EDITION"] = "cloud"
            self.assertEqual(vinfo.get_edition(), "cloud")
            self.assertEqual(vinfo.get_runtime_meta()["edition_label"], "云端中转版")
            os.environ["TRUEMEM_EDITION"] = "box"
            self.assertEqual(vinfo.get_edition(), "box")
            os.environ.pop("TRUEMEM_EDITION", None)
            self.assertEqual(vinfo.get_edition(), "local")
        finally:
            if orig is None:
                os.environ.pop("TRUEMEM_EDITION", None)
            else:
                os.environ["TRUEMEM_EDITION"] = orig

    def test_vault_crypto_encrypt_tamper_and_safe_restore(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_db = root / "src" / "lossless_archive.db"
            src_ops = root / "src" / "ops_memory"
            src_ws = root / "src" / "workspaces"
            src_ops.mkdir(parents=True, exist_ok=True)
            (src_ws / "bot-1" / "notes").mkdir(parents=True, exist_ok=True)
            (src_ws / "bot-1" / "notes" / "plan.md").write_text("# Sovereign Plan\nAll good.\n", encoding="utf-8")
            (src_ops / "HOT_RULES.md").write_text("# HOT_RULES\n- R-001 test\n", encoding="utf-8")
            (src_ops / "agent_tokens.json").write_text(json.dumps({"boss": "secret_do_not_export"}), encoding="utf-8")
            with astore.ArchiveStore(src_db) as st:
                st.upsert_session(session_id="s1", source_platform="bot-1", source_bucket="api", date_str="2026-12-01", title="Encrypted Test", turn_count=1)
                st.replace_session_messages("s1", [{"turn_no": 1, "role": "user", "ts": "2026-12-01", "content": "private memory line"}])
                st.commit()

            blob, manifest = vcrypto.export_encrypted_vault(
                db_path=src_db,
                ops_dir=src_ops,
                workspaces_dir=src_ws,
                passphrase="MyStrongVaultPassword!2026",
                iterations=100_000,
            )
            self.assertTrue(blob.startswith(vcrypto.MAGIC))
            self.assertEqual(manifest["workspace_file_count"], 1)
            # Plaintext memory and tokens MUST NOT appear in ciphertext
            self.assertNotIn(b"private memory line", blob)
            self.assertNotIn(b"secret_do_not_export", blob)

            # Wrong passphrase rejected
            with self.assertRaises(ValueError):
                vcrypto.decrypt_bytes(blob, "WrongPassword!999")

            # 1-bit tamper rejected by Encrypt-then-MAC
            tampered = bytearray(blob)
            tampered[60] ^= 0x01
            with self.assertRaises(ValueError):
                vcrypto.decrypt_bytes(bytes(tampered), "MyStrongVaultPassword!2026")

            # Restore to target dir preserves existing target agent_tokens.json
            dst_db = root / "dst" / "lossless_archive.db"
            dst_ops = root / "dst" / "ops_memory"
            dst_ws = root / "dst" / "workspaces"
            dst_ops.mkdir(parents=True, exist_ok=True)
            (dst_ops / "agent_tokens.json").write_text(json.dumps({"boss": "keep_my_local_token"}), encoding="utf-8")

            res = vcrypto.restore_encrypted_vault(
                blob,
                passphrase="MyStrongVaultPassword!2026",
                db_path=dst_db,
                ops_dir=dst_ops,
                workspaces_dir=dst_ws,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["restored_db"])
            self.assertEqual(res["restored_workspace_files"], 1)
            self.assertTrue((dst_ws / "bot-1" / "notes" / "plan.md").exists())
            self.assertEqual(json.loads((dst_ops / "agent_tokens.json").read_text(encoding="utf-8"))["boss"], "keep_my_local_token")
            with astore.ArchiveStore(dst_db, read_only=True) as ro:
                row = ro.conn.execute("SELECT title FROM sessions WHERE session_id='s1'").fetchone()
                self.assertEqual(row["title"], "Encrypted Test")

    def test_workspace_zip_connector_ingest(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ws_dir = root / "workspaces"
            ops_dir = root / "ops_memory"
            db_path = root / "knowledge" / "lossless_archive.db"
            (ws_dir / "bot-z" / "exports").mkdir(parents=True, exist_ok=True)
            (ws_dir / "bot-z" / "exports" / "chatgpt_export.zip").write_bytes(_make_sample_chatgpt_zip_bytes())

            res1 = wfs.ingest_workspaces_to_archive(ws_dir, ops_dir, db_path)
            self.assertTrue(res1["ok"])
            self.assertEqual(res1["ingested"], 1)
            with astore.ArchiveStore(db_path, read_only=True) as ro:
                cnt = ro.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
                self.assertEqual(cnt, 1)
            # Second run is idempotent
            res2 = wfs.ingest_workspaces_to_archive(ws_dir, ops_dir, db_path)
            self.assertEqual(res2["ingested"], 0)
            self.assertEqual(res2["skipped"], 1)

    def test_bidirectional_sync_and_chunked_upload_and_vault_http(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1. Start mock Cloud MCP server
            c_db = root / "cloud" / "lossless_archive.db"
            c_ops = root / "cloud" / "ops_memory"
            c_ws = root / "cloud" / "workspaces"
            c_ops.mkdir(parents=True, exist_ok=True)
            (c_ws / "muse-1" / "nodes").mkdir(parents=True, exist_ok=True)
            (c_ws / "muse-1" / "nodes" / "list.csv").write_text("host,ok\njp1,yes\n", encoding="utf-8")
            with astore.ArchiveStore(c_db) as st:
                st.upsert_session(session_id="cloud_s1", source_platform="muse-1", source_bucket="api", date_str="2026-12-21", title="Cloud Work", turn_count=1)
                st.replace_session_messages("cloud_s1", [{"turn_no": 1, "role": "document", "ts": "2026-12-21 10:00:00 +08:00", "content": "cloud agent output"}])
                st.commit()

            orig_db, orig_ops, orig_ws, orig_tok = mhttp.DB, mhttp.OPS, mhttp.WORKSPACES, mhttp.TOKEN
            mhttp.DB, mhttp.OPS, mhttp.WORKSPACES, mhttp.TOKEN = c_db, c_ops, c_ws, "test_cloud_master_key"
            cloud_srv = mhttp.ReusableThreadingHTTPServer(("127.0.0.1", 0), mhttp.Handler)
            cloud_url = f"http://127.0.0.1:{cloud_srv.server_address[1]}"
            threading.Thread(target=cloud_srv.serve_forever, daemon=True).start()

            # 2. Local PC backend + UI server
            l_db = root / "local" / "lossless_archive.db"
            l_ops = root / "local" / "ops_memory"
            l_ws = root / "local" / "workspaces"
            l_inbox = root / "local" / "inbox"
            with astore.ArchiveStore(l_db) as st:
                st.upsert_session(session_id="local_s1", source_platform="Cursor", source_bucket="Cursor", date_str="2026-12-20", title="Local Code", turn_count=1)
                st.replace_session_messages("local_s1", [{"turn_no": 1, "role": "user", "ts": "2026-12-20 09:00:00 +08:00", "content": "local pc memory"}])
                st.commit()
            # Pre-seed a conflicting local file to verify non-destructive conflict preservation
            (l_ws / "muse-1" / "nodes").mkdir(parents=True, exist_ok=True)
            (l_ws / "muse-1" / "nodes" / "list.csv").write_text("host,ok\nlocal_edit,yes\n", encoding="utf-8")

            backend = tui.TrueMemBackend(
                db_path=l_db,
                vault_dir=root / "local" / "vault",
                ops_memory_dir=l_ops,
                inbox_dir=l_inbox,
                workspaces_dir=l_ws,
            )
            ui_srv = ThreadingHTTPServer(("127.0.0.1", 0), tui.make_handler(backend))
            ui_url = f"http://127.0.0.1:{ui_srv.server_address[1]}"
            threading.Thread(target=ui_srv.serve_forever, daemon=True).start()

            try:
                # Configure cloud sync and run bidirectional sync
                csync.update_settings(l_ops, remote_url=cloud_url, token="test_cloud_master_key")
                bi = csync.sync_bidirectional(l_db, l_ops, l_ws, direction="both")
                self.assertTrue(bi["ok"])
                self.assertEqual(bi["sessions_pulled"], 1)
                self.assertEqual(bi["workspace_files_pulled"], 1)
                self.assertEqual(bi["pull"]["workspace_conflicts_preserved"], 1)
                # Both local edit AND cloud conflict copy must exist!
                self.assertIn("local_edit", (l_ws / "muse-1" / "nodes" / "list.csv").read_text(encoding="utf-8"))
                conflict_copies = list((l_ws / "muse-1" / "nodes").glob("list.cloud_*.csv"))
                self.assertEqual(len(conflict_copies), 1)
                # Local session was pushed to cloud!
                with astore.ArchiveStore(c_db, read_only=True) as ro:
                    c_cnt = ro.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
                    self.assertGreaterEqual(c_cnt, 2)

                # Test 3-chunk upload via HTTP /api/connectors/upload_chunk
                zip_data = _make_sample_chatgpt_zip_bytes()
                part_len = max(1, len(zip_data) // 3)
                parts = [zip_data[:part_len], zip_data[part_len : 2 * part_len], zip_data[2 * part_len :]]
                last_res = None
                for idx, chunk in enumerate(parts):
                    req = urllib.request.Request(
                        f"{ui_url}/api/connectors/upload_chunk",
                        data=chunk,
                        headers={
                            "Content-Type": "application/octet-stream",
                            "X-Upload-Id": "test_chunk_001",
                            "X-Chunk-Index": str(idx),
                            "X-Total-Chunks": str(len(parts)),
                            "X-Filename": "chunked_chatgpt.zip",
                        },
                        method="POST",
                    )
                    last_res = json.loads(urllib.request.urlopen(req, timeout=8).read().decode("utf-8"))
                    self.assertTrue(last_res["ok"])
                self.assertTrue(last_res["completed"])
                self.assertEqual(last_res["sessions_imported"], 1)

                # Test HTTP /api/vault/export & /api/vault/restore (dry_run)
                req_ve = urllib.request.Request(
                    f"{ui_url}/api/vault/export",
                    data=json.dumps({"passphrase": "HttpVaultPass!2026"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                vbytes = urllib.request.urlopen(req_ve, timeout=10).read()
                self.assertTrue(vbytes.startswith(vcrypto.MAGIC))
                req_vr = urllib.request.Request(
                    f"{ui_url}/api/vault/restore",
                    data=vbytes,
                    headers={"Content-Type": "application/octet-stream", "X-Vault-Passphrase": "HttpVaultPass!2026", "X-Dry-Run": "1"},
                    method="POST",
                )
                vr = json.loads(urllib.request.urlopen(req_vr, timeout=10).read().decode("utf-8"))
                self.assertTrue(vr["ok"])
                self.assertTrue(vr["dry_run"])

                # Test revocable QA Guest Pass: can inspect frontend/overview, blocked from key reveal/rotate/restore
                backend.setup_owner_auth("boss", "BossMaster!2026")
                backend.issue_qa_guest_pass("QaBlitzPass!2026", ttl_hours=24)
                req_ql = urllib.request.Request(
                    f"{ui_url}/api/auth/login",
                    data=json.dumps({"username": "qa_tester", "password": "QaBlitzPass!2026"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_ql, timeout=5) as resp_ql:
                    qa_cookie = (resp_ql.headers.get("Set-Cookie") or "").split(";", 1)[0]
                ov_qa = json.loads(urllib.request.urlopen(urllib.request.Request(f"{ui_url}/api/overview", headers={"Cookie": qa_cookie}), timeout=5).read().decode("utf-8"))
                self.assertIn("runtime", ov_qa)
                try:
                    urllib.request.urlopen(
                        urllib.request.Request(
                            f"{ui_url}/api/bots/connection",
                            data=json.dumps({"name": "boss", "reveal": True}).encode("utf-8"),
                            headers={"Content-Type": "application/json", "Cookie": qa_cookie},
                            method="POST",
                        ),
                        timeout=5,
                    )
                    self.fail("qa_tester MUST be blocked from /api/bots/connection")
                except urllib.error.HTTPError as e:
                    self.assertEqual(e.code, 403)

                # V6.0.2 blitz regression checks: absolute path rejected, 160-CJK filename rejected, missing file -> 404, HEAD -> 200 + security headers
                with self.assertRaises(ValueError):
                    wfs.normalize_rel_path("/etc/passwd")
                with self.assertRaises(ValueError):
                    wfs.normalize_rel_path("qa/" + "测" * 160 + ".md")
                try:
                    urllib.request.urlopen(urllib.request.Request(f"{ui_url}/api/workspace/read?bot=muse-1&path=missing.md", headers={"Cookie": qa_cookie}), timeout=5)
                    self.fail("Expected 404 for missing workspace file")
                except urllib.error.HTTPError as e:
                    self.assertEqual(e.code, 404)
                with urllib.request.urlopen(urllib.request.Request(f"{ui_url}/login", method="HEAD"), timeout=5) as hr:
                    self.assertEqual(hr.status, 200)
                    self.assertEqual(hr.headers.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(hr.headers.get("X-Frame-Options"), "SAMEORIGIN")

                # V6.0.3 regression checks:
                # 1. /api/auth/status never leaks owner username when unauthenticated, and returns real qa_tester when logged in
                st_anon = json.loads(urllib.request.urlopen(f"{ui_url}/api/auth/status", timeout=5).read().decode("utf-8"))
                self.assertFalse(st_anon["authenticated"])
                self.assertEqual(st_anon["username"], "")
                self.assertEqual(st_anon["role"], "anonymous")
                st_qa = json.loads(urllib.request.urlopen(urllib.request.Request(f"{ui_url}/api/auth/status", headers={"Cookie": qa_cookie}), timeout=5).read().decode("utf-8"))
                self.assertTrue(st_qa["authenticated"])
                self.assertEqual(st_qa["username"], "qa_tester")
                self.assertEqual(st_qa["role"], "qa_guest")
                # 2. qa_tester is blocked from mutating workspace ingest and bulk export
                for ep, meth in [("/api/workspace/ingest", "POST"), ("/api/export", "GET")]:
                    try:
                        urllib.request.urlopen(
                            urllib.request.Request(
                                f"{ui_url}{ep}",
                                data=(b"{}" if meth == "POST" else None),
                                headers={"Content-Type": "application/json", "Cookie": qa_cookie},
                                method=meth,
                            ),
                            timeout=5,
                        )
                        self.fail(f"qa_tester MUST be blocked from {ep}")
                    except urllib.error.HTTPError as e:
                        self.assertEqual(e.code, 403)
                # 3. Pure-symbol & SQL-LIKE wildcard search returns 0 hits cleanly
                for bad_q in ("!@#$%", "%", "___", "???"):
                    web_sr = backend.search_verbatim(bad_q)
                    self.assertEqual(web_sr["count"], 0)
                    mcp_sr = mhttp.search_structured(bad_q, viewer="boss")
                    self.assertEqual(mcp_sr["total"], 0)
                    self.assertEqual(mcp_sr["match_mode"], "invalid_query")
            finally:
                ui_srv.shutdown()
                ui_srv.server_close()
                cloud_srv.shutdown()
                cloud_srv.server_close()
                mhttp.DB, mhttp.OPS, mhttp.WORKSPACES, mhttp.TOKEN = orig_db, orig_ops, orig_ws, orig_tok

    def test_zero_native_browser_dialogs_and_ui_invariants(self) -> None:
        import re
        for fname in ("truemem_ui.py", "mcp_http_server.py"):
            src = (SCRIPTS_DIR / fname).read_text(encoding="utf-8")
            hits = re.findall(r"window\.(?:confirm|prompt|alert)\(", src)
            self.assertEqual(hits, [], f"Native browser dialog found in {fname}: {hits}")
        ui_src = (SCRIPTS_DIR / "truemem_ui.py").read_text(encoding="utf-8") + "\n" + tui.HTML_PAGE
        self.assertIn(".v5-modal-bg", ui_src)
        self.assertIn('id="tmDialogModal"', ui_src)
        self.assertNotIn("if (d.username) document.getElementById('lgUser').value = d.username", ui_src)
        self.assertEqual(re.findall(r"window\.(?:confirm|prompt|alert)\(", tui.HTML_PAGE), [])
        # V6.2.0 aesthetic gate: ZERO colored system emojis in rendered UI pages
        color_emoji_re = re.compile(r"[\U0001F300-\U0001FAFF\u26A0\u26A1\u2705\u270F\u274C\u23F3\u231B]")
        for label, html_doc in (
            ("HTML_PAGE", tui.HTML_PAGE),
            ("LOGIN_PAGE", tui.LOGIN_PAGE),
            ("RELAY_PAGE", mhttp.RELAY_PAGE),
            ("DROP_PAGE", mhttp.DROP_PAGE),
        ):
            self.assertEqual(color_emoji_re.findall(html_doc), [], f"Colored system emoji found in {label}")
        # V6.2.2 commercial interaction safety gate: every side-effect / download / reset action MUST ask tmConfirm first
        for fn_anchor in (
            "act === 'reset-bot-pair'",
            "async function triggerExportZip(agent)",
            "async function exportEncryptedVaultUI()",
            "act === 'web-logout'",
            "async function runScheduleNowUI(id)",
            "async function revokeWorkspaceGrantUI(gid)",
            "async function beamConnToPhone()",
            "act === 'dream-run'",
        ):
            idx = ui_src.find(fn_anchor)
            self.assertGreater(idx, 0, f"Missing UI handler anchor: {fn_anchor}")
            snippet = ui_src[idx : idx + 650]
            self.assertIn("tmConfirm(", snippet, f"Unguarded side-effect button found at {fn_anchor}")
        # DROP_PAGE burn must also require explicit in-page confirmation
        self.assertIn("askBurnConfirm()", mhttp.DROP_PAGE)
        self.assertIn("burnConfirmBox", mhttp.DROP_PAGE)

    def test_v621_mcp_dynamic_onboarding_charter_and_completion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            orig_ops, orig_ws = mhttp.OPS, mhttp.WORKSPACES
            mhttp.OPS = root / "ops_memory"
            mhttp.WORKSPACES = root / "workspaces"
            mhttp.OPS.mkdir(parents=True, exist_ok=True)
            mhttp.WORKSPACES.mkdir(parents=True, exist_ok=True)
            try:
                (mhttp.OPS / "member_meta.json").write_text(
                    json.dumps(
                        {
                            "muse-6": {
                                "role": "增长调研助手",
                                "department": "产品研发",
                                "tier": "executor",
                                "expected_checkin_hours": 12,
                            }
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                c1 = mhttp._build_agent_charter("muse-6")
                self.assertFalse(c1["onboarding_done"])
                self.assertEqual(len(c1["first_day_checklist"]), 5)
                self.assertIn("muse-6", c1["instructions"])
                self.assertIn("产品研发", c1["instructions"])
                self.assertIn("增长调研助手", c1["instructions"])
                self.assertIn("每 30 分钟", c1["instructions"])
                self.assertIn("onboarding/入职汇报.md", c1["instructions"])
                # Once onboarding file is filed, charter flips to completed
                ob_file = mhttp.WORKSPACES / "muse-6" / "onboarding" / "入职汇报.md"
                ob_file.parent.mkdir(parents=True, exist_ok=True)
                ob_file.write_text("# 入职汇报\n我是 muse-6。\n", encoding="utf-8")
                c2 = mhttp._build_agent_charter("muse-6")
                self.assertTrue(c2["onboarding_done"])
                self.assertEqual(c2["first_day_checklist"], [])
            finally:
                mhttp.OPS, mhttp.WORKSPACES = orig_ops, orig_ws

    def test_v630_strict_bus_mcp_validation_and_brief_privacy(self) -> None:
        import agent_bus as abus
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ops = root / "ops_memory"
            ws = root / "workspaces"
            db = root / "lossless_archive.db"
            ops.mkdir(parents=True, exist_ok=True)
            (ws / "muse-1" / "private_only").mkdir(parents=True, exist_ok=True)
            (ws / "muse-1" / "private_only" / "secret.md").write_text("# Private\n", encoding="utf-8")
            with astore.ArchiveStore(db) as st:
                st.upsert_session(session_id="s_ok", source_platform="muse-1", source_bucket="api", date_str="2026-12-22", title="ok", turn_count=1)
                st.commit()
            # 1. Brief privacy: must NOT leak private_only folder name
            br = wfs.rebuild_latest_brief(db, ops, ws)
            brief_txt = Path(br["path"]).read_text(encoding="utf-8")
            self.assertNotIn("private_only", brief_txt)
            # 2. Bus strict validation: nonexistent recipient, bogus intent, empty message, negative cursor, no ack replay
            with self.assertRaises(ValueError):
                abus.send_bus_event(ops, sender="muse-1", to=["ghost-999"], message="hi", known_members=["muse-1", "muse-2"])
            with self.assertRaises(ValueError):
                abus.send_bus_event(ops, sender="muse-1", to=["muse-2"], intent="bogus_intent", message="hi", known_members=["muse-1", "muse-2"])
            with self.assertRaises(ValueError):
                abus.send_bus_event(ops, sender="muse-1", to=["muse-2"], message="   ", known_members=["muse-1", "muse-2"])
            with self.assertRaises(ValueError):
                abus.poll_bus_events(ops, agent="muse-2", cursor=-1)
            ok_ev = abus.send_bus_event(ops, sender="muse-1", to=["muse-2"], message="ping", known_members=["muse-1", "muse-2"])
            ev_id = ok_ev["event"]["event_id"]
            abus.ack_bus_event(ops, agent="muse-2", event_id=ev_id, status="acked")
            polled = abus.poll_bus_events(ops, agent="muse-2", cursor=0)
            self.assertFalse(polled["wake"])
            self.assertEqual(polled["count"], 0)
            # 3. MCP strict validation: checkin status, list_tickets state, search limit, doc_session_id existence
            orig_ops, orig_ws, orig_db = mhttp.OPS, mhttp.WORKSPACES, mhttp.DB
            mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = ops, ws, db
            try:
                with self.assertRaises(ValueError):
                    mhttp.record_checkin("muse-1", status="bogus_status")
                with self.assertRaises(ValueError):
                    mhttp.list_tickets(state="bogus_state", viewer="boss")
                with self.assertRaises(ValueError):
                    mhttp.search_structured("hello", lim=-5, viewer="boss")
                tk = mhttp.create_ticket(created_by="boss", to="muse-1", title="T", goal="G", acceptance="A")
                with self.assertRaises(ValueError):
                    mhttp.update_ticket(ticket_id=tk["id"], updated_by="muse-1", state="review", doc_session_id="doc_nonexistent_999")
            finally:
                mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = orig_ops, orig_ws, orig_db

    def test_v640_dream_self_improvement_public_board_and_task_bus_linkage(self) -> None:
        import agent_bus as abus
        import proactive_engine as peng

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ops = root / "ops_memory"
            ws = root / "workspaces"
            db = root / "lossless_archive.db"
            ops.mkdir(parents=True, exist_ok=True)
            ws.mkdir(parents=True, exist_ok=True)
            (ops / "agent_tokens.json").write_text(
                json.dumps({"boss": "tb", "antigravity": "ta", "muse-1": "t1", "muse-3": "t3", "cloude-1-1": "tc"}, ensure_ascii=False),
                encoding="utf-8",
            )
            (ops / "member_meta.json").write_text(
                json.dumps(
                    {
                        "antigravity": {"tier": "coordinator", "role": "总管", "schedule_mode": "on_demand", "expected_checkin_hours": 0, "connected_bots": ["*"]},
                        "muse-1": {"tier": "executor", "role": "调研"},
                        "muse-3": {"tier": "executor", "role": "研发"},
                        "cloude-1-1": {"tier": "reviewer", "role": "参谋", "connected_bots": ["*"]},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with astore.ArchiveStore(db) as st:
                st.upsert_session(session_id="s_dream_1", source_platform="muse-1", source_bucket="api", date_str="2026-12-23", title="Daily Sync", turn_count=2)
                st.commit()

            orig_ops, orig_ws, orig_db = mhttp.OPS, mhttp.WORKSPACES, mhttp.DB
            mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = ops, ws, db
            try:
                # 1. Public task board visible to all Bots + claimable by any Bot
                pub_tk = mhttp.create_ticket(
                    created_by="boss",
                    to="all",
                    title="【公共任务】核实开源监控方案",
                    goal="整理可用方案",
                    acceptance="归档至子仓",
                    department="公共任务区",
                    ticket_ref="#PUBLIC",
                )
                m3_tks = mhttp.list_tickets(viewer="muse-3")
                self.assertTrue(any(t["id"] == pub_tk["id"] for t in m3_tks))
                m3_work = mhttp.get_my_work("muse-3")
                self.assertTrue(any(t["id"] == pub_tk["id"] for t in m3_work["public_open_tickets"]))
                self.assertIn("_public", m3_work["my_profile"]["authorized_workspaces"])
                claimed = mhttp.update_ticket(ticket_id=pub_tk["id"], updated_by="muse-3", state="in_progress")
                self.assertEqual(claimed["to"], "muse-3")
                # v6.5.1: neutral Sentinel-safe metadata (no imperative prompt-injection phrasing!) + stale public claim auto-release
                self.assertEqual(claimed.get("risk_tier"), "L1_read_and_archive")
                self.assertTrue(claimed.get("standing_approval"))
                self.assertNotIn("do_not_ask_in_local_chat", claimed)
                self.assertNotIn("严禁停在本地聊天窗口", json.dumps(claimed, ensure_ascii=False))
                # Simulate stale claim (>2h ago) -> automatically released back to public pool on next poll!
                tks_raw = json.loads((ops / "tickets.json").read_text(encoding="utf-8"))
                for it in tks_raw:
                    if it.get("id") == pub_tk["id"]:
                        it["updated_at"] = "2026-01-01 00:00:00 +08:00"
                        it["claimed_at"] = "2026-01-01 00:00:00 +08:00"
                (ops / "tickets.json").write_text(json.dumps(tks_raw, ensure_ascii=False), encoding="utf-8")
                rel_tks = mhttp.list_tickets(viewer="muse-1")
                rel_pub = next(t for t in rel_tks if t["id"] == pub_tk["id"])
                self.assertEqual(rel_pub["state"], "open")
                self.assertEqual(rel_pub["to"], "all")

                # v6.5.1 regression: to=boss ticket must NEVER appear as standing_approval=True or in omitted_or_stale_tickets
                boss_tk = mhttp.create_ticket(created_by="muse-3", to="boss", title="需老板拍板方向", goal="请老板定夺", acceptance="老板确认")
                m3_rsi = mhttp.get_my_work("muse-3")
                self.assertIn("rsi_radar", m3_rsi)
                # Exact math alignment & Sentinel-safe payload check
                radar = m3_rsi["rsi_radar"]
                self.assertEqual(radar["today_remaining_open"], radar["my_direct_open_count"] + radar["public_claimable_count"])
                self.assertGreaterEqual(radar["awaiting_boss_count"], 1)
                self.assertFalse(any(x["id"] == boss_tk["id"] for x in radar["omitted_or_stale_tickets"]))
                self.assertTrue(all(str(x["to"]).lower() in ("all", "全体", "public") for x in m3_rsi["public_open_tickets"]))
                payload_dump = json.dumps(m3_rsi, ensure_ascii=False)
                for bad_phrase in ("do_not_ask_in_local_chat", "严禁停在本地聊天窗口", "最高工作宪法", "直跑到底"):
                    self.assertNotIn(bad_phrase, payload_dump)
                self.assertEqual(radar["self_gap_quota_remaining"], 2)
                g1 = mhttp.create_ticket(created_by="muse-3", to="all", title="补漏任务A", goal="核查缺口A", acceptance="写报告")
                self.assertEqual(g1["ticket_ref"], "#RSI-GAP")
                # Duplicate title returns existing ticket without burning quota
                g1_dup = mhttp.create_ticket(created_by="muse-3", to="all", title="补漏任务A", goal="核查缺口A", acceptance="写报告")
                self.assertEqual(g1_dup["id"], g1["id"])
                g2 = mhttp.create_ticket(created_by="muse-3", to="all", title="补漏任务B", goal="核查缺口B", acceptance="写报告")
                self.assertNotEqual(g2["id"], g1["id"])
                # 3rd self-gap ticket on same day blocked by anti-loop guardrail
                with self.assertRaises(PermissionError):
                    mhttp.create_ticket(created_by="muse-3", to="all", title="补漏任务C", goal="核查缺口C", acceptance="写报告")
                # Wildcard connected_bots=["*"] unlocks full-vault read-only via get_visible_workspaces (cloude-1-1)
                self.assertIsNone(mhttp.get_visible_workspaces("cloude-1-1"))

                # 2. _public workspace read by all, write by boss/antigravity (reviewer restricted to explicit dropboxes; fixes TK-67C482)
                wfs.write_workspace_file(ws, ops, actor="cloude-1-1", target_bot="_public", rel_path="events/today.md", content="# Public Event\n")
                wfs.write_workspace_file(ws, ops, actor="cloude-1-1", target_bot="_public", rel_path="任务切片/slice1.md", content="# Slice 1\n")
                with self.assertRaises(PermissionError):
                    wfs.write_workspace_file(ws, ops, actor="cloude-1-1", target_bot="_public", rel_path="probe.md", content="blocked")
                with self.assertRaises(PermissionError):
                    wfs.write_workspace_file(ws, ops, actor="cloude-1-1", target_bot="_public", rel_path="升级计划/fake.md", content="blocked")
                rd_pub = wfs.read_workspace_file(ws, ops, viewer="muse-3", target_bot="_public", rel_path="events/today.md")
                self.assertIn("Public Event", rd_pub["content"])
                # v6.5.1 regression (TK-875881): _public root listing + wildcard workspace_list + private_only hidden
                wfs.write_workspace_file(ws, ops, actor="muse-1", rel_path="private_only/secret.md", content="top secret")
                pub_root_ls = wfs.list_workspace(ws, ops, viewer="muse-3", target_bot="_public", folder="")
                self.assertTrue(len(pub_root_ls["entries"]) >= 1)
                adv_ls_m1 = wfs.list_workspace(ws, ops, viewer="cloude-1-1", target_bot="muse-1", folder="")
                self.assertFalse(any("private_only" in e["path"] for e in adv_ls_m1["entries"]))
                with self.assertRaises(PermissionError):
                    wfs.read_workspace_file(ws, ops, viewer="cloude-1-1", target_bot="muse-1", rel_path="private_only/secret.md")
                # Regression for TK-5DB35C: archive_list_documents / archive_get_document must allow _public for every executor Bot
                pub_docs = mhttp.list_documents(owner="muse-3", target_bot="_public")
                self.assertTrue(any(d.get("path") == "events/today.md" for d in pub_docs))
                pub_doc_body = mhttp.get_document(viewer="muse-3", target_bot="_public", rel_path="events/today.md")
                self.assertIn("Public Event", pub_doc_body["content"])
                wfs.write_workspace_file(ws, ops, actor="muse-1", rel_path="notes/p1.md", content="hello from muse-1")
                rd_adv = wfs.read_workspace_file(ws, ops, viewer="cloude-1-1", target_bot="muse-1", rel_path="notes/p1.md")
                self.assertIn("hello from muse-1", rd_adv["content"])
                # Executor muse-3 still blocked from muse-1 private workspace
                with self.assertRaises(PermissionError):
                    wfs.read_workspace_file(ws, ops, viewer="muse-3", target_bot="muse-1", rel_path="notes/p1.md")
                # Strict QA validation: max_chars=0, list_documents limit=-1, write_document path traversal rejected
                with self.assertRaises(ValueError):
                    wfs.read_workspace_file(ws, ops, viewer="muse-1", rel_path="notes/p1.md", max_chars=0)
                with self.assertRaises(ValueError):
                    mhttp.list_documents(owner="muse-1", limit=-1)
                with self.assertRaises(ValueError):
                    mhttp.write_document(source="muse-1", title="x", content="y", rel_path="../escape.md")

                # 3. Bus auth_basis distinguishes boss vs peer, and notify never triggers wake on poll(include_non_wake=False)
                peer_ev = abus.send_bus_event(ops, sender="muse-1", to=["muse-3"], intent="notify", message="peer fyi", known_members=["muse-1", "muse-3"])
                self.assertEqual(peer_ev["event"]["auth_basis"], "peer_collaboration")
                boss_ev = abus.send_bus_event(ops, sender="boss", to=["muse-3"], intent="notify", message="boss fyi", known_members=["muse-1", "muse-3"])
                self.assertEqual(boss_ev["event"]["auth_basis"], "boss_authorized")
                p_res = abus.poll_bus_events(ops, agent="muse-3", cursor=0, include_non_wake=False)
                self.assertFalse(p_res["wake"])

                # 4a. v6.5.5 Default Assistant Draft Mode: Dream drafts to antigravity digest (never auto-broadcasts to Bots), personal drivers never output ticket_proposal
                class _FakeLLM:
                    def chat_with_tools(self, sys_p, msgs, tools):
                        return {
                            "final_text": json.dumps(
                                {
                                    "run_summary": "ok",
                                    "cards": [
                                        {
                                            "title": "提醒整理今日日报汇总",
                                            "summary": "汇总全员今日子仓日报",
                                            "why_now": "发现今日部分工位日报未汇总",
                                            "evidence_sessions": ["s_dream_1"],
                                            "risk_level": "L1",
                                            "ticket_proposal": {
                                                "to": "muse-3",
                                                "title": "整理今日全员日报索引",
                                                "status_text": "今日部分子仓已交日报",
                                                "goal": "整理日报目录到子仓",
                                                "acceptance": "提交索引文档",
                                                "priority": "normal",
                                            },
                                        },
                                        {
                                            "title": "需付费购买外部风控方案",
                                            "summary": "涉及花钱付费采购，须老板拍板后执行",
                                            "why_now": "涉及资金与付费采购",
                                            "evidence_sessions": ["s_dream_1"],
                                            "risk_level": "L2",
                                            "ticket_proposal": {
                                                "to": "muse-1",
                                                "title": "购买付费风控方案评估",
                                                "status_text": "第一版已提交",
                                                "goal": "确认是否付费购买外部套餐",
                                                "acceptance": "提交评审文档",
                                                "priority": "high",
                                            },
                                        },
                                        {
                                            "title": "梳理各工位未闭环工单清单",
                                            "summary": "排查当前所有超时未推进工单，形成只读巡检摘要（零删库、零花钱）",
                                            "why_now": "连续两轮巡检发现部分工位空转",
                                            "evidence_sessions": ["s_dream_1"],
                                            "risk_level": "L2",
                                        },
                                    ],
                                },
                                ensure_ascii=False,
                            )
                        }

                # First verify explicit assistant_draft mode (default is now auto_team + L1 cap=3 per Boss approval)
                peng.save_engine_config(ops, {"dream_dispatch_mode": "assistant_draft", "auto_dispatch_l1": False})
                run_draft = peng.run_driver("05_team_ops_driver", db_path=db, ops_memory_dir=ops, llm_client=_FakeLLM())
                self.assertTrue(run_draft["ok"])
                self.assertEqual(run_draft["dispatch_mode"], "assistant_draft")
                self.assertTrue(run_draft["digest_ticket_id"].startswith("TK-"))
                draft_cards = peng.load_handoff_cards(ops, auto_expire=False)
                self.assertTrue(all(c["status"] == "pending" and c.get("assistant_draft") for c in draft_cards))
                tks_after_draft = json.loads((ops / "tickets.json").read_text(encoding="utf-8"))
                digest_tk = next(t for t in tks_after_draft if t["id"] == run_draft["digest_ticket_id"])
                self.assertEqual(digest_tk["to"], "antigravity")
                self.assertEqual(digest_tk["ticket_ref"], "#DREAM-DIGEST")
                # Personal driver NEVER generates ticket_proposal even if LLM includes one
                run_pers = peng.run_driver("01_decision_driver", db_path=db, ops_memory_dir=ops, llm_client=_FakeLLM())
                self.assertTrue(run_pers["ok"])
                for pc in run_pers["cards"]:
                    self.assertNotIn("ticket_proposal", pc)
                # Failing LLM sets exponential error-backoff cooldown (fixes 60s 404 infinite loop!)
                class _Fail404LLM:
                    def chat_with_tools(self, sys_p, msgs, tools):
                        raise RuntimeError("HTTP 404: Provider returned error")

                fail_r = peng.run_driver("03_ideas_driver", db_path=db, ops_memory_dir=ops, llm_client=_Fail404LLM())
                self.assertFalse(fail_r["ok"])
                self.assertTrue(fail_r.get("cooldown_until"))
                err_cfg = peng.load_engine_config(ops)
                self.assertEqual(err_cfg["driver_error_state"]["03_ideas_driver"]["fail_count"], 1)

                # 4b. Explicit auto_team mode still supports L1 safe auto-dispatch + L2 manual dispatch_ticket
                peng.save_handoff_cards(ops, [])
                peng.save_engine_config(ops, {"dream_dispatch_mode": "auto_team", "auto_dispatch_l1": True})
                run_r = peng.run_driver("05_team_ops_driver", db_path=db, ops_memory_dir=ops, llm_client=_FakeLLM())
                self.assertTrue(run_r["ok"])
                cards = peng.load_handoff_cards(ops, auto_expire=False)
                l1_cards = [c for c in cards if c["risk_level"] == "L1"]
                l2_card = next(c for c in cards if c["risk_level"] == "L2")
                self.assertEqual(len(l1_cards), 2)
                for l1_card in l1_cards:
                    self.assertEqual(l1_card["status"], "dispatched")
                    self.assertTrue(l1_card.get("auto_dispatched_ticket_id"))
                synth_card = next(c for c in l1_cards if "未闭环工单清单" in c["title"])
                self.assertEqual(synth_card["ticket_proposal"]["to"], "all")
                # End-to-end verification: Dream auto-dispatched public ticket immediately appears in Bot's poll & is claimable!
                m3_after_dream = mhttp.get_my_work("muse-3")
                self.assertTrue(any(t["id"] == synth_card["auto_dispatched_ticket_id"] for t in m3_after_dream["public_open_tickets"]))
                self.assertEqual(l2_card["status"], "pending")
                # Restore assistant_draft mode
                peng.save_engine_config(ops, {"dream_dispatch_mode": "assistant_draft", "auto_dispatch_l1": False})
                # Boss clicks dispatch_ticket on L2 card -> creates ticket & wakes muse-1
                act_r = peng.apply_card_action(ops, card_id=l2_card["card_id"], action_type="dispatch_ticket", target_bot="muse-1", db_path=db)
                self.assertTrue(act_r["ok"])
                self.assertTrue(act_r["ticket"]["id"].startswith("TK-"))
                self.assertTrue(act_r["bus_event_id"])

                # Task Hall Boss action -> sends TBP v1 bus wake to target Bot
                backend = tui.TrueMemBackend(db_path=db, vault_dir=root / "vault", ops_memory_dir=ops, workspaces_dir=ws)
                th_res = backend.act_on_task_ticket({"id": act_r["ticket"]["id"], "action": "reject", "note": "请补充对比表"})
                self.assertTrue(th_res["ok"])
                self.assertTrue(th_res.get("bus_event_id"))
                m1_poll = abus.poll_bus_events(ops, agent="muse-1", cursor=0, include_non_wake=False)
                self.assertTrue(m1_poll["wake"])
                self.assertTrue(any(act_r["ticket"]["id"] in str((t.get("payload") or {}).get("topic", "")) for t in m1_poll["triggers"]))

                # v6.5.2 regressions: ticket_safety_linter auto-rewrite on create_ticket, list_tickets(to=X) excludes to=all, L2 classification on 实体卡/注销
                unsafe_tk = mhttp.create_ticket(
                    created_by="boss",
                    to="muse-1",
                    title="测试最高指令直跑到底",
                    goal="严禁停在本地聊天窗口问老板并直接执行",
                    acceptance="归档报告",
                )
                self.assertNotIn("严禁停在本地聊天窗口", unsafe_tk["goal"])
                self.assertNotIn("最高指令", unsafe_tk["title"])
                self.assertTrue(len(unsafe_tk.get("safety_rewritten_terms") or []) >= 2)
                m1_strict = mhttp.list_tickets(to="muse-1", state="open", viewer="muse-1")
                self.assertTrue(all(str(t["to"]).lower() == "muse-1" for t in m1_strict))
                l2_pub = mhttp.create_ticket(created_by="boss", to="all", title="协助办理实体卡与套餐变更", goal="办理注销与上站", acceptance="确认")
                m3_after_l2 = mhttp.get_my_work("muse-3")
                l2_pub_seen = next(t for t in m3_after_l2["public_open_tickets"] if t["id"] == l2_pub["id"])
                self.assertEqual(l2_pub_seen["risk_tier"], "L2_owner_decision")
                self.assertFalse(l2_pub_seen["standing_approval"])
                self.assertEqual(l2_pub_seen["workflow_hint"], "awaiting_owner_decision")
                # v6.5.5 regression (TK-C38C73): L2 public ticket must NOT inflate public_claimable_count
                radar_l2 = m3_after_l2["rsi_radar"]
                self.assertGreaterEqual(radar_l2["public_l2_awaiting_boss_count"], 1)
                self.assertEqual(
                    radar_l2["public_claimable_count"] + radar_l2["public_l2_awaiting_boss_count"],
                    len(m3_after_l2["public_open_tickets"]),
                )

                # v6.5.5 regression (TK-2C303D): recipient prefix auto-normalization (muse-7 -> muse-7-安卓pk110)
                toks_cur = json.loads((ops / "agent_tokens.json").read_text(encoding="utf-8"))
                toks_cur["muse-7-安卓pk110"] = "tok_m7"
                (ops / "agent_tokens.json").write_text(json.dumps(toks_cur, ensure_ascii=False), encoding="utf-8")
                norm_tk = mhttp.create_ticket(created_by="boss", to="muse-7", title="算力切片复核", goal="官网核验", acceptance="写报告")
                self.assertEqual(norm_tk["to"], "muse-7-安卓pk110")

                # v6.5.5 regression (TK-44599E / TK-9FCB0B): multi-recipient broadcast whose overall state became acked must STILL expire stale recipient states!
                bc_ev = abus.send_bus_event(ops, sender="boss", to=["muse-1", "muse-3"], intent="request", message="旧广播测试", known_members=["muse-1", "muse-3"])
                abus.ack_bus_event(ops, agent="muse-1", event_id=bc_ev["event"]["event_id"], status="acked")
                bstore = json.loads((ops / "agent_bus_events.json").read_text(encoding="utf-8"))
                import time as _time
                for bev in bstore["events"]:
                    if bev["event_id"] == bc_ev["event"]["event_id"]:
                        bev["expires_epoch"] = _time.time() - 3600
                (ops / "agent_bus_events.json").write_text(json.dumps(bstore, ensure_ascii=False), encoding="utf-8")
                m3_poll_exp = abus.poll_bus_events(ops, agent="muse-3", cursor=0, include_non_wake=False)
                self.assertFalse(any(t["event_id"] == bc_ev["event"]["event_id"] for t in m3_poll_exp["triggers"]))

                # 5. Boss Release SOP: 3-step automated rollout + v6.5.5 Cloud Reviewer protection of antigravity defect tickets
                import cloud_ticket_reviewer as ctr
                import release_rollout as rroll
                # Seed an old-version review ticket, a noop probe ticket, an antigravity defect ticket (MUST NOT auto-close!), and a routine review ticket
                old_rev = mhttp.create_ticket(created_by="boss", to="muse-1", title="【v6.4.1 复测】旧版实测", goal="复测", acceptance="归档", ticket_ref="#V641-TEST")
                mhttp.update_ticket(ticket_id=old_rev["id"], updated_by="muse-1", state="review", result="v6.4.1 复测已完成全部通过并归档")
                probe_tk = mhttp.create_ticket(created_by="boss", to="boss", title="[员工上报] BLITZ-V6 压测 无副作用探针", goal="压测探针无需老板处理", acceptance="忽略")
                ag_bug_tk = mhttp.create_ticket(created_by="muse-1", to="antigravity", title="【v6.5.3 复测缺陷】_public 只读仍可写", goal="修复写权限", acceptance="回归通过")
                cur_rev = mhttp.create_ticket(created_by="boss", to="muse-3", title="【做梦改进】整理今日自检摘要", goal="输出摘要", acceptance="提交文档", ticket_ref="#DREAM-AUTO")
                mhttp.update_ticket(ticket_id=cur_rev["id"], updated_by="muse-3", state="review", result="已交付完整今日自检摘要文档")

                class _ApproveReviewerLLM:
                    def chat_with_tools(self, sys_p, msgs, tools):
                        return {"final_text": json.dumps({"verdict": "approve", "summary": "交付完整达标，云端自动结单"}, ensure_ascii=False)}

                cyc = ctr.run_autonomous_board_cycle(ops_dir=ops, db_path=db, current_version="6.5.5", llm_client=_ApproveReviewerLLM(), run_llm=True)
                self.assertTrue(cyc["ok"])
                self.assertGreaterEqual(cyc["hygiene"]["closed_count"], 2)
                self.assertGreaterEqual(cyc["llm_review"]["reviewed"], 1)
                tks_after_cyc = {t["id"]: t for t in json.loads((ops / "tickets.json").read_text(encoding="utf-8"))}
                self.assertEqual(tks_after_cyc[old_rev["id"]]["state"], "done")
                self.assertEqual(tks_after_cyc[probe_tk["id"]]["state"], "done")
                self.assertEqual(tks_after_cyc[cur_rev["id"]]["state"], "done")
                # Real Boss decision ticket AND antigravity defect ticket MUST remain protected and untouched!
                self.assertNotEqual(tks_after_cyc[boss_tk["id"]]["state"], "done")
                self.assertEqual(tks_after_cyc[ag_bug_tk["id"]]["state"], "open")

                repo_root = Path(__file__).resolve().parent.parent
                plan_r = rroll.run_plan_phase(repo_root=repo_root, ops_dir=ops, ws_dir=ws, version="6.5.7")
                self.assertTrue(plan_r["ok"])
                self.assertTrue((ws / "_public" / "升级计划" / "v6.5.7-升级计划.md").exists())
                (ops / "rollout_policy.json").write_text('{"mode":"all_active"}', encoding="utf-8")
                post_r = rroll.run_post_deploy_phase(repo_root=repo_root, ops_dir=ops, ws_dir=ws, db_path=db, version="6.5.7")
                self.assertTrue(post_r["ok"])
                self.assertGreaterEqual(len(post_r["dispatched"]), 3)
                # v6.5.7 regression (TK-5378A2): private_only doc indexed in SQLite MUST NOT leak via search_structured or get_document to other Bots!
                priv_doc = mhttp.write_document(source="muse-1", title="私密测试文档", content="绝密口令_PRIVATE_ONLY_XYZ999", rel_path="private_only/secret_doc.md")
                sr_other = mhttp.search_structured("PRIVATE_ONLY_XYZ999", viewer="cloude-1-1")
                self.assertEqual(sr_other["total"], 0)
                with self.assertRaises(PermissionError):
                    mhttp.get_document(viewer="cloude-1-1", session_id=priv_doc["session_id"])
                # Owner muse-1 can still read its own private_only doc
                own_rd = mhttp.get_document(viewer="muse-1", session_id=priv_doc["session_id"])
                self.assertIn("PRIVATE_ONLY_XYZ999", own_rd["content"])
                # v6.5.7 regression (TK-6774F5): upgrade plan indexed into SQLite so search hits it
                sr_plan = mhttp.search_structured("v6.5.7", viewer="muse-3")
                self.assertGreaterEqual(sr_plan["total"], 1)
                # v6.5.7 regression (TK-87B2FF / TK-9B238E): updating ticket to review auto-acks matching bus triggers
                m3_tks = [d for d in post_r["dispatched"] if (d.get("agent") or d.get("to")) == "muse-3"]
                self.assertTrue(m3_tks)
                m3_tid = m3_tks[0]["ticket_id"]
                mhttp.update_ticket(ticket_id=m3_tid, updated_by="muse-3", state="review", result="已交卷")
                m3_after_ack = abus.poll_bus_events(ops, agent="muse-3", cursor=0, include_non_wake=False)
                self.assertFalse(any(m3_tid in str((t.get("payload") or {}).get("topic", "")) for t in m3_after_ack["triggers"]))
                # v6.5.7 regression (TK-8307D6): directed L2 ticket excluded from today_remaining_open
                dir_l2 = mhttp.create_ticket(created_by="boss", to="muse-3", title="办理实体卡注销确认", goal="确认办理", acceptance="汇报")
                m3_radar = mhttp.get_my_work("muse-3")["rsi_radar"]
                self.assertGreaterEqual(m3_radar["my_direct_l2_awaiting_boss_count"], 1)
                self.assertIn("awaiting_boss_breakdown", m3_radar)
                self.assertEqual(m3_radar["today_remaining_open"], m3_radar["my_direct_l1_open_count"] + m3_radar["public_claimable_count"])
                hr_txt = (ops / "HOT_RULES.md").read_text(encoding="utf-8")
                self.assertIn("[R-034]", hr_txt)
                self.assertIn("[R-035]", hr_txt)
                self.assertIn("[R-036]", hr_txt)
                self.assertIn("[R-037]", hr_txt)
                # v6.5.6 / v6.7.0 regression: archive_get_qa_login_link requires explicit opt-in & issues valid 2h sandbox SSO ticket without plaintext temp_password
                orig_qa_env = os.environ.pop("TRUEMEM_ENABLE_QA_SANDBOX", None)
                try:
                    (ops / "qa_sandbox_config.json").write_text('{"enabled": true}', encoding="utf-8")
                    qa_info = mhttp.issue_qa_sandbox_ticket("muse-2", ttl_minutes=120, public_base_url="https://vault.example.com")
                    self.assertTrue(qa_info["ok"])
                    self.assertNotIn("temp_password", qa_info)
                    self.assertEqual(qa_info["qa_username"], "qa_muse-2")
                    self.assertEqual(qa_info["role"], "qa_sandbox")
                    self.assertIn("/qa-sso?ticket=", qa_info["sso_url"])
                    tk_val = qa_info["sso_url"].split("ticket=", 1)[1]
                    ok_sso, sso_u = backend.verify_qa_sso_ticket(tk_val)
                    self.assertTrue(ok_sso)
                    self.assertEqual(sso_u, "qa_muse-2")
                finally:
                    if orig_qa_env is not None:
                        os.environ["TRUEMEM_ENABLE_QA_SANDBOX"] = orig_qa_env
                # v6.7.0 regression: release_rollout respects tenant member_meta boundaries without overwriting connected_bots
                self.assertIsNone(mhttp.get_visible_workspaces("cloude-1-1"))
                self.assertEqual(mhttp.get_visible_workspaces("muse-1"), {"muse-1", "_public"})
                post_r2 = rroll.run_post_deploy_phase(repo_root=repo_root, ops_dir=ops, ws_dir=ws, db_path=db, version="6.5.7")
                self.assertTrue(post_r2.get("idempotent_skip"))
            finally:
                mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = orig_ops, orig_ws, orig_db


if __name__ == "__main__":
    unittest.main(verbosity=2)
