#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for Wave 3 Built-In System Capabilities (S9-S10)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
for p in (ROOT, SCRIPTS_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import agent_bus as abus  # noqa: E402
import workspace_fs as wfs  # noqa: E402
from plugins.org_proactive.daily_checkin_board import query_daily_reports  # noqa: E402


class TestWave3NoiseAndDailyBridge(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.ops = self.root / "ops_memory"
        self.ws = self.root / "workspaces"
        self.ops.mkdir(parents=True, exist_ok=True)
        self.ws.mkdir(parents=True, exist_ok=True)
        self.members = [f"bot-{i}" for i in range(1, 11)]

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_s9_broadcast_hourly_limit_and_owner_exemption(self) -> None:
        r1 = abus.send_bus_event(self.ops, sender="bot-1", to="all", intent="notify", topic="Update 1", message="First team update", known_members=self.members, fire_webhooks=False)
        r2 = abus.send_bus_event(self.ops, sender="bot-1", to="all", intent="notify", topic="Update 2", message="Second team update", known_members=self.members, fire_webhooks=False)
        r3 = abus.send_bus_event(self.ops, sender="bot-1", to="all", intent="notify", topic="Update 3", message="Third broadcast spam", known_members=self.members, fire_webhooks=False)
        self.assertFalse(r1.get("suppressed", False))
        self.assertFalse(r2.get("suppressed", False))
        self.assertTrue(r3.get("suppressed", False))
        self.assertIn("broadcast_hourly_limit_exceeded", r3.get("collapsed_reason", ""))

        # Quiet log recorded the suppressed event
        qlog = (self.ops / "bus_quiet_log.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(qlog), 1)

        # Owner & escalate are NEVER suppressed
        rb1 = abus.send_bus_event(self.ops, sender="boss", to="all", intent="notify", topic="Boss 1", message="Owner broadcast 1", known_members=self.members, fire_webhooks=False)
        rb2 = abus.send_bus_event(self.ops, sender="boss", to="all", intent="notify", topic="Boss 2", message="Owner broadcast 2", known_members=self.members, fire_webhooks=False)
        rb3 = abus.send_bus_event(self.ops, sender="boss", to="all", intent="notify", topic="Boss 3", message="Owner broadcast 3", known_members=self.members, fire_webhooks=False)
        self.assertFalse(rb1.get("suppressed", False))
        self.assertFalse(rb2.get("suppressed", False))
        self.assertFalse(rb3.get("suppressed", False))

    def test_s9_duplicate_and_zero_change_collapse(self) -> None:
        a1 = abus.send_bus_event(self.ops, sender="bot-2", to=["bot-3"], intent="notify", topic="Status", message="Same status ping", known_members=self.members, fire_webhooks=False)
        a2 = abus.send_bus_event(self.ops, sender="bot-2", to=["bot-3"], intent="notify", topic="Status", message="Same status ping", known_members=self.members, fire_webhooks=False)
        self.assertFalse(a1.get("suppressed", False))
        self.assertTrue(a2.get("suppressed", False))
        self.assertEqual(a2.get("collapsed_reason"), "duplicate_within_2h_collapsed")

        z1 = abus.send_bus_event(self.ops, sender="bot-4", to=["bot-5"], intent="notify", topic="巡检", message="本轮巡检零变化，继续待命", known_members=self.members, fire_webhooks=False)
        z2 = abus.send_bus_event(self.ops, sender="bot-4", to=["bot-6"], intent="notify", topic="巡检2", message="最新巡检零变化，无新增工单", known_members=self.members, fire_webhooks=False)
        self.assertFalse(z1.get("suppressed", False))
        self.assertTrue(z2.get("suppressed", False))
        self.assertEqual(z2.get("collapsed_reason"), "zero_change_patrol_collapsed")

    def test_s9_daily_workspace_note_auto_bridges_to_daily_reports(self) -> None:
        res = wfs.write_workspace_file(
            self.ws,
            self.ops,
            actor="bot-1",
            rel_path="daily/2026-12-31.md",
            content="# 2026-12-31 日报\n- 完成两张复审工单验收\n- 无阻塞项\n",
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["daily_report_bridged"])
        board = query_daily_reports(self.ops, date_str="2026-12-31", agent="bot-1")
        self.assertEqual(len(board["entries"]), 1)
        self.assertIn("完成两张复审工单验收", board["entries"][0]["done_today"])

    def test_s10_deploy_workflow_archives_e2e_evidence(self) -> None:
        yml = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
        self.assertIn("TRUEMEM_E2E_ARTIFACT_DIR", yml)
        self.assertIn("latest_e2e", yml)

    def test_s9_mcp_bus_send_to_all_suppressed_returns_event_without_keyerror(self) -> None:
        import mcp_http_server as mhttp

        (self.ops / "agent_tokens.json").write_text(
            json.dumps({m: f"tm_{m}" for m in self.members}),
            encoding="utf-8",
        )
        old_ops, old_db, old_ws = mhttp.OPS, mhttp.DB, mhttp.WORKSPACES
        mhttp.OPS, mhttp.DB, mhttp.WORKSPACES = self.ops, self.root / "none.db", self.ws
        try:
            for idx in range(1, 4):
                res = mhttp._bus_send_and_mirror(
                    "bot-1",
                    {"to": "all", "intent": "notify", "topic": f"Broadcast {idx}", "message": f"Broadcast body {idx}"},
                )
                self.assertTrue(res["ok"])
                self.assertIn("event", res)
                self.assertIn("event_id", res["event"])
                self.assertIn("hop", res["event"])
                if idx == 3:
                    self.assertTrue(res.get("suppressed"))
        finally:
            mhttp.OPS, mhttp.DB, mhttp.WORKSPACES = old_ops, old_db, old_ws

    def test_sentinel_catches_reviewer_rejection_executor_bug_and_dev_review(self) -> None:
        from plugins.org_proactive.cloud_inbox_queue import ack_cloud_dev_inbox, poll_cloud_dev_inbox

        (self.ops / "member_meta.json").write_text(
            json.dumps({
                "dev-lead": {"tier": "coordinator", "role": "总管协调", "department": "K0-底盘"},
                "exec-1": {"tier": "executor", "role": "测试执行", "department": "O1"},
                "rev-1": {"tier": "reviewer", "role": "质量验收", "department": "O7"},
            }),
            encoding="utf-8",
        )
        tickets = [
            {
                "id": "T-REJ-1", "to": "dev-lead", "reviewer": "rev-1", "created_by": "dev-lead",
                "state": "in_progress", "ticket_ref": "#SYS-CAP", "title": "System capability review",
                "result": "rev-1 独立复审打回: 修复回归", "updated_at": "2027-01-01 01:02:00 +08:00",
                "history": [
                    {"ts": "2027-01-01 00:42:00 +08:00", "by": "dev-lead", "state": "review"},
                    {"ts": "2027-01-01 01:02:00 +08:00", "by": "rev-1", "state": "in_progress"},
                ],
            },
            {
                "id": "T-EXEC-BUG", "to": "dev-lead", "reviewer": "rev-1", "created_by": "exec-1",
                "state": "open", "ticket_ref": "#BUG-AUTO", "title": "[Bug·bus] broadcast failure",
                "updated_at": "2027-01-01 00:37:00 +08:00",
            },
            {
                "id": "T-DEV-REV", "to": "exec-1", "reviewer": "dev-lead", "created_by": "exec-1",
                "state": "review", "ticket_ref": "#METHOD", "title": "Partner methodology report",
                "updated_at": "2027-01-01 00:40:00 +08:00",
            },
        ]
        (self.ops / "tickets.json").write_text(json.dumps(tickets, ensure_ascii=False), encoding="utf-8")
        # Even if T-REJ-1 was previously acked as direct:T-REJ-1, a fresh rejection MUST re-wake dev!
        ack_cloud_dev_inbox(self.ops, ["direct:T-REJ-1"])

        inbox = poll_cloud_dev_inbox(self.ops)
        kinds = {it["ticket_id"]: it["kind"] for items in inbox["by_project"].values() for it in items}
        self.assertEqual(kinds.get("T-REJ-1"), "reviewer_rejected")
        self.assertEqual(kinds.get("T-EXEC-BUG"), "direct_dev_ticket")
        self.assertEqual(kinds.get("T-DEV-REV"), "pending_dev_review")


if __name__ == "__main__":
    unittest.main()
