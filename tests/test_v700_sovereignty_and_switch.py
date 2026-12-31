#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stage 4 & Stage 5 Tests: V7 '/' Mothership Switch, Monolith Reduction & Data Sovereignty Core."""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from apps.gateway.sync_bridge import resolve_web_asset
from plugins.memory_chain.data_sovereignty import (
    build_sovereign_export_manifest,
    execute_owner_true_delete,
    issue_true_delete_challenge,
    validate_import_completeness,
)


class TestV700SovereigntyAndSwitch(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.tmp = Path(self._td.name)
        self.ops = self.tmp / "ops_memory"
        self.ws = self.tmp / "workspaces"
        self.ops.mkdir(parents=True, exist_ok=True)
        self.ws.mkdir(parents=True, exist_ok=True)
        self.db = self.tmp / "lossless_archive.db"
        con = sqlite3.connect(str(self.db))
        try:
            con.execute("CREATE TABLE sessions (session_id TEXT PRIMARY KEY, title TEXT)")
            con.execute("CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, content TEXT)")
            con.execute("INSERT INTO sessions VALUES ('s1', 'test session')")
            con.execute("INSERT INTO messages VALUES (1, 's1', 'hello sovereign world')")
            con.commit()
        finally:
            con.close()

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_v7_root_route_resolves_spa_and_monolith_shrunk(self) -> None:
        tui_lines = len((ROOT / "scripts" / "truemem_ui.py").read_text(encoding="utf-8").splitlines())
        self.assertLessEqual(tui_lines, 3850, f"truemem_ui.py must remain shrunk <=3850, got {tui_lines}")
        self.assertTrue((ROOT / "apps" / "web" / "public" / "legacy_ui.html").is_file())
        if (ROOT / "apps" / "web" / "dist" / "index.html").is_file():
            res = resolve_web_asset(ROOT, "/")
            self.assertIsNotNone(res)
            self.assertEqual(res[0].name, "index.html")  # type: ignore[index]

    def test_import_completeness_catches_silent_truncation(self) -> None:
        big_raw = "导出记录总计：共 2396 条\n" + ("有效记录内容一行。\n" * 6000)
        truncated_items = [{"content": "短片段"} for _ in range(35)]
        rep = validate_import_completeness(big_raw, truncated_items)
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["truncated"])
        self.assertEqual(rep["declared_count"], 2396)
        self.assertEqual(rep["actual_count"], 35)
        self.assertTrue(len(rep["warnings"]) >= 1)

        good_raw = "共 2 条\n第一条内容\n第二条内容"
        good_rep = validate_import_completeness(good_raw, [{"content": "第一条内容"}, {"content": "第二条内容"}])
        self.assertTrue(good_rep["ok"])
        self.assertFalse(good_rep["truncated"])

    def test_sovereign_export_manifest_and_owner_only_true_delete(self) -> None:
        (self.ws / "worker-a").mkdir(parents=True, exist_ok=True)
        (self.ws / "worker-a" / "note.md").write_text("# Note\nhello", encoding="utf-8")
        mf = build_sovereign_export_manifest(self.db, self.ops, self.ws)
        mf2 = build_sovereign_export_manifest(self.db, self.ops, self.ws)
        self.assertEqual(mf["archive_db"]["sessions"], 1)
        self.assertEqual(mf["archive_db"]["messages"], 1)
        self.assertEqual(mf["workspace_file_count"], 1)
        self.assertEqual(len(mf["manifest_sha256"]), 64)
        self.assertEqual(mf["manifest_sha256"], mf2["manifest_sha256"], "manifest_sha256 must be deterministic without volatile timestamp")

        # Non-owner MUST be blocked
        with self.assertRaises(PermissionError):
            issue_true_delete_challenge(self.ops, session_id="s1", actor="worker-a")

        # Missing session true delete MUST return ok=False (not silent ok=True)
        ch_miss = issue_true_delete_challenge(self.ops, session_id="nonexistent_sid", actor="boss")
        res_miss = execute_owner_true_delete(self.db, self.ops, session_id="nonexistent_sid", actor="boss", confirmation_token=ch_miss["confirmation_token"])
        self.assertFalse(res_miss["ok"])
        self.assertEqual(res_miss.get("error"), "session_not_found")

        # Owner 2-step true delete works and records tombstone
        ch = issue_true_delete_challenge(self.ops, session_id="s1", actor="boss")
        bad_tok = "invalid_placeholder_value"
        with self.assertRaises(PermissionError):
            execute_owner_true_delete(self.db, self.ops, session_id="s1", actor="boss", confirmation_token=bad_tok)
        res = execute_owner_true_delete(
            self.db, self.ops, session_id="s1", actor="boss", confirmation_token=ch["confirmation_token"], reason="owner cleanup"
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["tombstone"]["deleted_sessions"], 1)
        self.assertEqual(res["tombstone"]["deleted_messages"], 1)
        audit = json.loads((self.ops / "sovereign_delete_audit.json").read_text(encoding="utf-8"))
        self.assertEqual(len(audit), 1)

    def test_sovereignty_http_gateway_owner_only_wiring(self) -> None:
        from apps.gateway.sync_bridge import dispatch_v1_http
        (self.ops / "agent_tokens.json").write_text(json.dumps({"boss": "tb", "worker-a": "tw"}), encoding="utf-8")
        # Anonymous -> 401; worker / qa_sandbox -> 403; owner -> 200
        st_anon, _, _ = dispatch_v1_http(self.ops, "GET", "/v1/sovereignty/export-manifest", "", {})
        self.assertEqual(st_anon, 401)
        st_wk, _, _ = dispatch_v1_http(self.ops, "GET", "/v1/sovereignty/export-manifest", "", {}, web_user="worker-a", is_bot_token=True)
        self.assertEqual(st_wk, 403)
        st_qa, _, _ = dispatch_v1_http(self.ops, "GET", "/v1/sovereignty/export-manifest", "", {}, web_user="qa_bot", is_bot_token=False)
        self.assertEqual(st_qa, 403)
        st_ok, _, raw_ok = dispatch_v1_http(self.ops, "GET", "/v1/sovereignty/export-manifest", "", {}, web_user="owner", is_bot_token=False)
        self.assertEqual(st_ok, 200)
        mf = json.loads(raw_ok.decode("utf-8"))["manifest"]
        self.assertEqual(len(mf["manifest_sha256"]), 64)


if __name__ == "__main__":
    unittest.main()
