#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v6.7.3 单元测试：总线角色别名、协调席考勤解耦、4字段复制 UI 与接口契约 D1~D4。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import agent_bus
import mcp_http_server as mhttp
import release_rollout as rroll
import workspace_fs as wfs


class TestV673OnboardingAndContracts(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.ops = self.tmp / "ops_memory"
        self.ws = self.tmp / "workspaces"
        self.ops.mkdir(parents=True, exist_ok=True)
        self.ws.mkdir(parents=True, exist_ok=True)

        # 构造模拟成员花名册：本地协调席 + 远程30分钟协调席 + 普通执行员工
        meta = {
            "coord-local": {
                "tier": "coordinator",
                "device_type": "local_pc",
                "department": "总办协调",
                "expected_checkin_hours": 0,
                "schedule_mode": "on_demand",
            },
            "coord-remote": {
                "tier": "coordinator",
                "device_type": "mcp_remote",
                "department": "总办协调",
                "expected_checkin_hours": 24,
                "schedule_mode": "polling_30m",
            },
            "worker-a": {
                "tier": "executor",
                "device_type": "mcp_remote",
                "department": "产品研发",
                "expected_checkin_hours": 24,
                "schedule_mode": "polling_30m",
            },
        }
        (self.ops / "member_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        toks = {
            "coord-local": {"token_hash": "h1"},
            "coord-remote": {"token_hash": "h2"},
            "worker-a": {"token_hash": "h3"},
        }
        (self.ops / "agent_tokens.json").write_text(json.dumps(toks, ensure_ascii=False, indent=2), encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_bus_role_alias_resolution(self) -> None:
        ev1 = agent_bus.send_bus_event(
            self.ops,
            sender="worker-a",
            to=["coordinator"],
            intent="handoff",
            topic="新员工报到联调测试",
            message="测试 coordinator 别名解析",
        )
        e1 = ev1.get("event", ev1)
        self.assertIn("coord-local", e1["to"])
        self.assertIn("coord-remote", e1["to"])
        self.assertNotIn("coordinator", e1["to"])

        ev2 = agent_bus.send_bus_event(
            self.ops,
            sender="worker-a",
            to=["owner"],
            intent="request",
            topic="升级请示测试",
            message="测试 owner 别名解析",
        )
        e2 = ev2.get("event", ev2)
        self.assertEqual(e2["to"], ["boss"])

    def test_remote_coordinator_included_in_rollout_targets(self) -> None:
        targets, _all_m, _revs = rroll._active_test_targets(self.ops)
        self.assertIn("coord-remote", targets)
        self.assertIn("worker-a", targets)
        self.assertNotIn("coord-local", targets)

    def test_public_grants_unified_schema_d1(self) -> None:
        (self.ws / "_public").mkdir(parents=True, exist_ok=True)
        (self.ws / "_public" / "README.md").write_text("# Public\n", encoding="utf-8")
        res = wfs.list_workspace(self.ws, self.ops, viewer="worker-a", target_bot="_public")
        grants = res.get("grants") or []
        self.assertTrue(grants, "expected non-empty grants for _public")
        required_keys = {"id", "owner", "grantee", "folder", "mode", "exclude", "source"}
        for g in grants:
            self.assertTrue(required_keys.issubset(g.keys()), f"missing keys in {g}")
            self.assertEqual(g["owner"], "_public")
            self.assertEqual(g["grantee"], "worker-a")

    def test_previous_coverage_dedup_d3(self) -> None:
        tickets = [
            {"id": "TK-000001", "to": "worker-a", "state": "done", "ticket_ref": "#TEST-V672", "created_by": "owner", "title": "[v6.7.2 升级核验] A1", "doc_session_id": "doc_1"},
            {"id": "TK-000002", "to": "worker-a", "state": "done", "ticket_ref": "#TEST-V672", "created_by": "owner", "title": "[v6.7.2 升级核验] A2", "doc_session_id": "doc_2"},
            {"id": "TK-000003", "to": "coord-remote", "state": "open", "ticket_ref": "#TEST-V672", "created_by": "owner", "title": "[v6.7.2 升级核验] C1"},
        ]
        (self.ops / "tickets.json").write_text(json.dumps(tickets, ensure_ascii=False), encoding="utf-8")
        cov = rroll.compute_previous_test_coverage(self.ops, "6.7.3")
        self.assertTrue(cov["has_prev"])
        self.assertEqual(cov["total"], 2)
        self.assertEqual(cov["tested_count"], len(cov["tested_agents"]))
        self.assertEqual(cov["tested_count"], 1)
        self.assertEqual(cov["tested_agents"], ["worker-a"])

    def test_truncation_ellipsis_d4(self) -> None:
        long_text = "甲" * 100
        clipped_r = rroll._truncate_ellipsis(long_text, 20)
        self.assertEqual(len(clipped_r), 20)
        self.assertTrue(clipped_r.endswith("…"))
        clipped_s = mhttp._clip_ellipsis(long_text, 20)
        self.assertEqual(len(clipped_s), 20)
        self.assertTrue(clipped_s.endswith("…"))
        self.assertEqual(mhttp._clip_ellipsis("短文本", 20), "短文本")

    def test_ui_has_four_field_mcp_copy_labels(self) -> None:
        ui_src = (
            (ROOT / "scripts" / "truemem_ui.py").read_text(encoding="utf-8")
            + "\n"
            + (ROOT / "apps" / "web" / "public" / "legacy_ui.html").read_text(encoding="utf-8")
        )
        for label in ("MCP 名称", "MCP 地址", "Header 名称", "Header 值", "header_val", "header_name", "mcp_name"):
            self.assertIn(label, ui_src, f"UI missing {label}")


if __name__ == "__main__":
    unittest.main()
