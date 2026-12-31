#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Comprehensive regression tests for remaining audit-closure modules & gates
(tests/test_audit_closure_gates.py).

Covers:
1. G-4: Stale `review` (>24h untouched) auto-reassignment to least-loaded active peer.
2. G-7 & P0-5: `owner_signed_release` HMAC sign/verify/one-time consume + tamper rejection.
3. G-7: Dynamic `schedule_mode` polling interval (`polling_60m` -> 60, `on_demand` -> 0).
4. G-7: `bus_poll` distinguishes `needs_reply`, `awaiting_reply_count`, `read_only_count`.
5. P1-12: Canonical member-name case normalization against `member_meta.json`.
6. P1-13: Request-scoped `X-TrueMem-Window-Tag` validation & context isolation.
7. P1-10: `backfill_wuxing_index` incremental checkpointed SQLite -> WuXing sidecar sync.
8. P1-10: `team_session_sync` incremental verbatim session + tool-trace sync with PII/CVV redaction.
9. P1-9: `format_server_timing` & cached workspace summary / coverage helpers.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import agent_bus
import archive_store
from apps.gateway.my_work_ecology_cache import format_server_timing, get_cached_workspace_summary
from plugins.memory_chain.backfill_wuxing_index import backfill_wuxing_index
from plugins.memory_chain.team_session_sync import sync_agent_sessions_incremental
from plugins.memory_chain.wuxing_memory_index import load_memory_index
from plugins.org_proactive.audit_closure_gates import (
    WINDOW_TAG_VAR,
    auto_reassign_stale_reviews,
    canonicalize_member_name,
    current_window_tag,
    issue_owner_signed_release,
    list_active_owner_releases,
    parse_polling_interval_minutes,
    sanitize_window_tag,
    verify_owner_signed_release,
)


class TestAuditClosureGates(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.ops = self.root / "ops_memory"
        self.ops.mkdir(parents=True, exist_ok=True)
        self.db = self.root / "lossless_archive.db"

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_owner_signed_release_hmac_and_one_time_consume(self) -> None:
        rel = issue_owner_signed_release(self.ops, scope="cross_window_trust", note="Allow read", ttl_hours=12)
        self.assertTrue(rel["ok"])
        v1 = verify_owner_signed_release(self.ops, rel["release_id"], expected_scope="cross_window_trust")
        self.assertTrue(v1["valid"])
        self.assertEqual(len(list_active_owner_releases(self.ops)), 1)

        # Wrong scope rejected
        self.assertFalse(verify_owner_signed_release(self.ops, rel["release_id"], expected_scope="oauth_approve")["valid"])

        # One-time OAuth approval code works exactly once
        once = issue_owner_signed_release(self.ops, scope="oauth_approve", ttl_hours=1, one_time=True)
        self.assertTrue(verify_owner_signed_release(self.ops, once["approval_code"], expected_scope="oauth_approve", consume=True)["valid"])
        self.assertFalse(verify_owner_signed_release(self.ops, once["approval_code"], expected_scope="oauth_approve", consume=True)["valid"])

    def test_stale_review_auto_reassignment_over_24h(self) -> None:
        cst = timezone(timedelta(hours=8))
        now = datetime.now(cst)
        old_ts = (now - timedelta(hours=30)).strftime("%Y-%m-%d %H:%M:%S +08:00")
        fresh_ts = now.strftime("%Y-%m-%d %H:%M:%S +08:00")
        (self.ops / "agent_tokens.json").write_text(
            json.dumps({"worker-a": "t1", "worker-b": "t2", "worker-c": "t3"}), encoding="utf-8"
        )
        (self.ops / "heartbeats.json").write_text(
            json.dumps({"worker-a": {"last_checkin": fresh_ts}, "worker-b": {"last_checkin": fresh_ts}, "worker-c": {"last_checkin": fresh_ts}}),
            encoding="utf-8",
        )
        (self.ops / "tickets.json").write_text(
            json.dumps([
                {"id": "T-STALE", "state": "review", "to": "worker-a", "reviewer": "worker-b", "updated_at": old_ts, "history": []},
                {"id": "T-FRESH", "state": "review", "to": "worker-a", "reviewer": "worker-b", "updated_at": fresh_ts, "history": []},
            ]),
            encoding="utf-8",
        )
        moved = auto_reassign_stale_reviews(self.ops, stale_hours=24.0)
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0]["id"], "T-STALE")
        self.assertEqual(moved[0]["new_reviewer"], "worker-c")

    def test_polling_interval_member_case_window_tag_and_server_timing(self) -> None:
        self.assertEqual(parse_polling_interval_minutes("on_demand"), 0)
        self.assertEqual(parse_polling_interval_minutes("polling_30m"), 30)
        self.assertEqual(parse_polling_interval_minutes("polling_60m"), 60)
        self.assertEqual(parse_polling_interval_minutes("polling_2h"), 120)

        (self.ops / "member_meta.json").write_text(json.dumps({"worker-Alpha": {"tier": "executor"}}), encoding="utf-8")
        self.assertEqual(canonicalize_member_name(self.ops, "WORKER-ALPHA"), "worker-Alpha")

        self.assertEqual(sanitize_window_tag("mothership_01"), "mothership_01")
        self.assertEqual(sanitize_window_tag("bad tag!"), "")
        tok = WINDOW_TAG_VAR.set("win-main")
        try:
            self.assertEqual(current_window_tag(), "win-main")
        finally:
            WINDOW_TAG_VAR.reset(tok)

        hdr = format_server_timing({"tickets": 12.34, "total": 45.6})
        self.assertIn("tickets;dur=12.3", hdr)
        self.assertIn("total;dur=45.6", hdr)

        calls = {"n": 0}
        ws_root = self.root / "ws"
        (ws_root / "worker-a").mkdir(parents=True)

        def _builder(w, o, a):
            calls["n"] += 1
            return {"count": 3}

        self.assertEqual(get_cached_workspace_summary(ws_root, self.ops, "worker-a", _builder)["count"], 3)
        self.assertEqual(get_cached_workspace_summary(ws_root, self.ops, "worker-a", _builder)["count"], 3)
        self.assertEqual(calls["n"], 1)

    def test_bus_poll_splits_awaiting_reply_vs_read_only(self) -> None:
        agent_bus.send_bus_event(self.ops, sender="worker-a", to=["worker-b"], topic="Need reply", message="Please verify", intent="request")
        agent_bus.send_bus_event(self.ops, sender="worker-a", to=["worker-b"], topic="FYI", message="Heads up", intent="notify")
        polled = agent_bus.poll_bus_events(self.ops, agent="worker-b", cursor=0, include_non_wake=True, mark_delivered=False)
        self.assertEqual(polled["count"], 2)
        self.assertEqual(polled["awaiting_reply_count"], 1)
        self.assertEqual(polled["read_only_count"], 1)

    def test_team_session_sync_and_wuxing_backfill_incremental(self) -> None:
        res1 = sync_agent_sessions_incremental(
            self.db,
            self.ops,
            agent="worker-a",
            sessions=[
                {
                    "session_id": "sync_s1",
                    "title": "安全审计与权限门禁排查",
                    "summary": "核验脱敏与越权拦截",
                    "messages": [{"role": "user", "content": "CVV: 842 请排查安全门禁"}],
                    "traces": [{"tool_name": "archive_get_stats", "status": "ok", "summary": "ok"}],
                }
            ],
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(res1["ingested_sessions"], 1)
        self.assertEqual(res1["year_ring_visible_sessions"], 1)

        # Second identical call skips unchanged session
        res2 = sync_agent_sessions_incremental(
            self.db,
            self.ops,
            agent="worker-a",
            sessions=[
                {
                    "session_id": "sync_s1",
                    "title": "安全审计与权限门禁排查",
                    "summary": "核验脱敏与越权拦截",
                    "messages": [{"role": "user", "content": "CVV: 842 请排查安全门禁"}],
                    "traces": [{"tool_name": "archive_get_stats", "status": "ok", "summary": "ok"}],
                }
            ],
        )
        self.assertEqual(res2["skipped_unchanged"], 1)

        # Verify CVV was sanitized in lossless_archive.db
        with archive_store.ArchiveStore(self.db) as st:
            row = st.conn.execute("SELECT content FROM messages WHERE session_id='sync_s1'").fetchone()
            self.assertNotIn("842", row[0])

        # Incremental WuXing backfill indexes sync_s1 cleanly
        bf1 = backfill_wuxing_index(self.db, self.ops, limit=100)
        self.assertTrue(bf1["ok"])
        self.assertEqual(bf1["processed"], 1)
        idx = load_memory_index(self.ops)
        self.assertIn("sync_s1", idx)
        self.assertEqual(idx["sync_s1"]["primary_element"], "metal")

        bf2 = backfill_wuxing_index(self.db, self.ops, limit=100)
        self.assertEqual(bf2["processed"], 0)
        self.assertEqual(bf2["skipped"], 1)

    def test_get_my_work_no_200_truncation_and_public_url_fail_closed_default(self) -> None:
        import os
        import mcp_http_server as mhttp
        from core.public_url import resolve_public_base_url

        # 1. resolve_public_base_url defaults to require_public=True, allow_local_default=False
        old_pub = os.environ.pop("TRUEMEM_PUBLIC_URL", None)
        old_alw = os.environ.pop("TRUEMEM_ALLOW_LOCALHOST_URL", None)
        try:
            with self.assertRaises(RuntimeError):
                resolve_public_base_url()
        finally:
            if old_pub is not None:
                os.environ["TRUEMEM_PUBLIC_URL"] = old_pub
            if old_alw is not None:
                os.environ["TRUEMEM_ALLOW_LOCALHOST_URL"] = old_alw

        # 2. get_my_work with 250 done tickets + 5 old in_progress + 13 to=boss open/blocked -> ZERO truncation
        old_ops, old_db, old_ws = mhttp.OPS, mhttp.DB, mhttp.WORKSPACES
        ws_dir = self.root / "workspaces"
        (ws_dir / "worker-z").mkdir(parents=True, exist_ok=True)
        (self.ops / "agent_tokens.json").write_text(json.dumps({"boss": "tb", "worker-z": "tz"}), encoding="utf-8")
        (self.ops / "member_meta.json").write_text(json.dumps({"worker-z": {"tier": "coordinator", "scopes": ["memory:read", "ticket:access"]}}), encoding="utf-8")
        tks = []
        for i in range(5):
            tks.append({"id": f"T-OLD-PROG-{i}", "to": "worker-z", "state": "in_progress", "title": f"Old active {i}", "created_by": "boss", "updated_at": "2026-12-01 10:00:00 +08:00"})
        for i in range(13):
            tks.append({"id": f"T-BOSS-{i}", "to": "boss", "state": "blocked" if i == 0 else "open", "title": f"Boss pending {i}", "created_by": "worker-z", "updated_at": "2026-12-02 10:00:00 +08:00"})
        for i in range(250):
            tks.append({"id": f"T-DONE-{i}", "to": "worker-z", "state": "done", "title": f"Done {i}", "created_by": "boss", "updated_at": f"2026-12-31 12:{i // 60:02d}:{i % 60:02d} +08:00"})
        (self.ops / "tickets.json").write_text(json.dumps(tks), encoding="utf-8")
        mhttp.OPS, mhttp.DB, mhttp.WORKSPACES = self.ops, self.db, ws_dir
        try:
            res = mhttp.get_my_work("worker-z", skip_checkin=True)
            self.assertEqual(len(res["my_in_progress_tickets"]), 5)
            self.assertEqual(res["rsi_radar"]["awaiting_boss_breakdown"]["to_boss_open_or_blocked"], 13)
        finally:
            mhttp.OPS, mhttp.DB, mhttp.WORKSPACES = old_ops, old_db, old_ws


if __name__ == "__main__":
    unittest.main()
