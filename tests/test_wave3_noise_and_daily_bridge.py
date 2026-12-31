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


if __name__ == "__main__":
    unittest.main()
