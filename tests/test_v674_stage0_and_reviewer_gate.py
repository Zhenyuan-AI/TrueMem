#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v6.7.4 单元测试：v7.0 净土区骨架、Server-Timing 响应头、R-036 远程协调席关单放行与摘要截断省略号。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import core
import core.contracts as core_contracts
import mcp_http_server as mhttp
import release_rollout as rroll


class TestV674Stage0AndReviewerGate(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.ops = self.tmp / "ops_memory"
        self.ws = self.tmp / "workspaces"
        self.ops.mkdir(parents=True, exist_ok=True)
        self.ws.mkdir(parents=True, exist_ok=True)
        meta = {
            "coord-local": {
                "tier": "coordinator",
                "device_type": "local_pc",
                "schedule_mode": "on_demand",
            },
            "coord-remote": {
                "tier": "coordinator",
                "device_type": "mcp_remote",
                "schedule_mode": "polling_30m",
            },
            "rev-qa": {
                "tier": "reviewer",
                "device_type": "mcp_remote",
                "schedule_mode": "polling_30m",
            },
        }
        (self.ops / "member_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        self._orig_ops, self._orig_ws = mhttp.OPS, mhttp.WORKSPACES
        mhttp.OPS, mhttp.WORKSPACES = self.ops, self.ws

    def tearDown(self) -> None:
        mhttp.OPS, mhttp.WORKSPACES = self._orig_ops, self._orig_ws
        self._tmp.cleanup()

    def test_v7_new_zone_scaffold_importable(self) -> None:
        self.assertTrue(hasattr(core, "contracts"))
        self.assertTrue(str(core_contracts.CONTRACTS_VERSION).startswith("1.0.0"))
        self.assertTrue((ROOT / "plugins" / "README.md").exists())
        self.assertTrue((ROOT / "apps" / "README.md").exists())

    def test_reviewer_can_close_remote_coordinator_discussion_ticket_but_not_local_dev(self) -> None:
        t_remote = mhttp.create_ticket(
            created_by="owner",
            to="coord-remote",
            title="架构研讨个人单",
            status_text="事项：架构研讨",
            goal="目标：交R1/R2",
            acceptance="验收：归档",
            ticket_ref="#ARCH-UNIFY-DAY",
        )
        res = mhttp.update_ticket(
            ticket_id=t_remote["id"],
            updated_by="rev-qa",
            state="done",
            result="复核通过",
        )
        self.assertEqual(res["state"], "done")

        t_local = mhttp.create_ticket(
            created_by="owner",
            to="coord-local",
            title="底层缺陷单",
            status_text="事项：系统缺陷",
            goal="目标：修复",
            acceptance="验收：单测通过",
            ticket_ref="#BUG-CORE",
        )
        with self.assertRaises(PermissionError):
            mhttp.update_ticket(
                ticket_id=t_local["id"],
                updated_by="rev-qa",
                state="done",
                result="越权关闭",
            )

    def test_release_plan_summary_truncation_uses_ellipsis(self) -> None:
        long_plan = "# TrueMem v6.7.4 — " + ("超长标题" * 30) + "\n1. " + ("超长条目内容" * 30) + "\n"
        headline, summary = rroll._extract_plan_summary(long_plan, "6.7.4")
        self.assertTrue(headline.endswith("…"))
        self.assertTrue(summary.endswith("…"))

    def test_server_timing_hook_present(self) -> None:
        src = (ROOT / "scripts" / "mcp_http_server.py").read_text(encoding="utf-8")
        self.assertIn("Server-Timing", src)
        self.assertIn("TRUEMEM_SERVER_TIMING", src)


if __name__ == "__main__":
    unittest.main()
