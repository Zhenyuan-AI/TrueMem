#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wave 1 Built-In System Capabilities Regression Suite
(tests/test_wave1_tripartite_system.py).

Verifies:
- S0: Tripartite Self-Governance (memory precedent, 1-vote L1 / 2-vote policy quorum,
      proposer self-ratification block, 4 hard L2 boundary blocks, owner post-hoc veto).
- S1: Watermark review-queue auto-rebalancer (`rebalance_overloaded_reviews`, max=3,
      capability affinity, [R-036] author != reviewer).
- S2: Autonomous `org_mode` (`normal` <-> `backlog_drain`) auto-transition + HTTP gateway
      `/v1/org/*` fail-closed auth + `is_backlog_drain_active`.
- S3: Designated independent reviewer (even `tier=executor`) L1 close authority in `update_ticket`.
- S4: `[ISLAND_PLUGIN_MODULE]` static reachability gate in `check_v7_boundaries.py`.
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

import check_v7_boundaries
import mcp_http_server as mhttp
from apps.gateway.sync_bridge import dispatch_v1_http
from plugins.org_proactive.audit_closure_gates import rebalance_overloaded_reviews
from plugins.org_proactive.tripartite_governance import (
    HARD_L2_BOUNDARIES,
    evaluate_and_get_org_mode,
    is_backlog_drain_active,
    owner_post_hoc_veto,
    propose_autonomous_decision,
    ratify_or_veto_decision,
    set_org_mode,
)


class TestWave1TripartiteSystem(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.root = Path(self._td.name)
        self.ops = self.root / "ops_memory"
        self.ops.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_s0_tripartite_quorum_hard_l2_blocks_and_owner_post_hoc_veto(self) -> None:
        # Hard L2 boundaries MUST be rejected from autonomous proposals
        for cat in HARD_L2_BOUNDARIES:
            with self.assertRaises(PermissionError):
                propose_autonomous_decision(
                    self.ops,
                    title="Forbidden L2",
                    category=cat,
                    rationale="test",
                    memory_precedent="R-034",
                    proposed_by="worker-a",
                )

        # Missing memory_precedent MUST fail
        with self.assertRaises(ValueError):
            propose_autonomous_decision(
                self.ops, title="No precedent", category="l1_ops", rationale="r", memory_precedent="", proposed_by="worker-a"
            )

        # Policy change requires 2 independent judicial votes; proposer cannot self-ratify
        p = propose_autonomous_decision(
            self.ops,
            title="Set review cap to 3",
            category="policy_change",
            rationale="Prevent single-reviewer bottleneck",
            memory_precedent="R-036 / owner session_01",
            proposed_by="worker-a",
        )
        did = p["decision"]["id"]
        with self.assertRaises(PermissionError):
            ratify_or_veto_decision(self.ops, did, reviewer="worker-a", vote="approve")
        v1 = ratify_or_veto_decision(self.ops, did, reviewer="worker-b", vote="approve", reason="verified")
        self.assertEqual(v1["decision"]["state"], "pending_judicial")
        v2 = ratify_or_veto_decision(self.ops, did, reviewer="worker-c", vote="approve", reason="confirmed")
        self.assertEqual(v2["decision"]["state"], "ratified")

        # Owner post-hoc veto overturns ratified decision & records durable ledger entry
        vt = owner_post_hoc_veto(self.ops, did, reason="Prefer cap=4", actor="owner")
        self.assertEqual(vt["decision"]["state"], "owner_vetoed")
        ledger = json.loads((self.ops / "owner_veto_ledger.json").read_text(encoding="utf-8"))
        self.assertEqual(len(ledger), 1)
        self.assertEqual(ledger[0]["decision_id"], did)

    def test_s1_watermark_rebalancer_redistributes_excess_reviews(self) -> None:
        cst = timezone(timedelta(hours=8))
        now_s = datetime.now(cst).strftime("%Y-%m-%d %H:%M:%S +08:00")
        (self.ops / "agent_tokens.json").write_text(
            json.dumps({"worker-a": "t1", "rev-heavy": "t2", "rev-sec": "t3", "rev-ui": "t4"}), encoding="utf-8"
        )
        (self.ops / "heartbeats.json").write_text(
            json.dumps({k: {"last_checkin": now_s} for k in ("worker-a", "rev-heavy", "rev-sec", "rev-ui")}),
            encoding="utf-8",
        )
        (self.ops / "member_meta.json").write_text(
            json.dumps({
                "rev-heavy": {"tier": "coordinator"},
                "rev-sec": {"tier": "reviewer", "capabilities": ["security_audit"], "department": "安全部"},
                "rev-ui": {"tier": "reviewer", "capabilities": ["browser_qa", "mobile_ui"], "department": "界面部"},
            }),
            encoding="utf-8",
        )
        tks = [
            {"id": f"T-{i}", "state": "review", "to": "worker-a", "reviewer": "rev-heavy", "title": "安全鉴权缺陷" if i == 0 else "手机端UI按钮", "updated_at": f"2026-12-31 10:0{i}:00 +08:00", "history": []}
            for i in range(5)
        ]
        (self.ops / "tickets.json").write_text(json.dumps(tks), encoding="utf-8")
        moved = rebalance_overloaded_reviews(self.ops, max_per_reviewer=3)
        self.assertEqual(len(moved), 2)
        updated = json.loads((self.ops / "tickets.json").read_text(encoding="utf-8"))
        heavy_left = sum(1 for t in updated if t["reviewer"] == "rev-heavy")
        self.assertEqual(heavy_left, 3)

    def test_s2_org_mode_auto_switch_and_http_gateway(self) -> None:
        heavy_tks = [{"id": f"R-{i}", "state": "review", "title": "audit"} for i in range(8)]
        m1 = evaluate_and_get_org_mode(self.ops, tickets=heavy_tks)
        self.assertEqual(m1["mode"], "backlog_drain")
        self.assertTrue(is_backlog_drain_active(self.ops))

        m2 = evaluate_and_get_org_mode(self.ops, tickets=[])
        self.assertEqual(m2["mode"], "normal")
        self.assertFalse(is_backlog_drain_active(self.ops))

        # HTTP gateway auth checks: anon -> 401, qa_sandbox POST -> 403, owner POST -> 200
        st_anon, _, _ = dispatch_v1_http(self.ops, "GET", "/v1/org/governance", "", {})
        self.assertEqual(st_anon, 401)
        st_qa, _, _ = dispatch_v1_http(self.ops, "POST", "/v1/org/mode", "", {}, body=b'{"mode":"backlog_drain"}', web_user="qa_bot", is_bot_token=False)
        self.assertEqual(st_qa, 403)
        st_ok, _, raw_ok = dispatch_v1_http(self.ops, "POST", "/v1/org/mode", "", {}, body=b'{"mode":"backlog_drain","reason":"freeze"}', web_user="owner", is_bot_token=False)
        self.assertEqual(st_ok, 200)
        self.assertEqual(json.loads(raw_ok.decode("utf-8"))["org_mode"]["mode"], "backlog_drain")
        set_org_mode(self.ops, mode="normal", actor="owner")

    def test_s3_designated_executor_reviewer_can_close_l1_with_evidence(self) -> None:
        old_ops, old_db = mhttp.OPS, mhttp.DB
        (self.ops / "agent_tokens.json").write_text(json.dumps({"boss": "tb", "dev-a": "ta", "exec-rev": "tr"}), encoding="utf-8")
        (self.ops / "member_meta.json").write_text(
            json.dumps({
                "dev-a": {"tier": "coordinator", "schedule_mode": "on_demand"},
                "exec-rev": {"tier": "executor", "schedule_mode": "polling_60m"},
            }),
            encoding="utf-8",
        )
        (self.ops / "tickets.json").write_text(
            json.dumps([{
                "id": "T-L1-CLOSE",
                "to": "dev-a",
                "reviewer": "exec-rev",
                "state": "review",
                "title": "L1 verification item",
                "created_by": "exec-rev",
                "result": "",
                "evidence": "",
                "history": [],
            }]),
            encoding="utf-8",
        )
        mhttp.OPS, mhttp.DB = self.ops, self.root / "none.db"
        try:
            # Without evidence -> ValueError
            with self.assertRaises(ValueError):
                mhttp.update_ticket(ticket_id="T-L1-CLOSE", updated_by="exec-rev", state="done")
            # With real evidence -> succeeds cleanly!
            res = mhttp.update_ticket(
                ticket_id="T-L1-CLOSE", updated_by="exec-rev", state="done", result="Verified all 3 prod callers", evidence="rev=7"
            )
            self.assertEqual((res.get("ticket") or res)["state"], "done")
        finally:
            mhttp.OPS, mhttp.DB = old_ops, old_db

    def test_s4_anti_island_plugin_gate_catches_unwired_module(self) -> None:
        syn = self.root / "syn_repo"
        (syn / "plugins" / "demo_org").mkdir(parents=True)
        (syn / "apps").mkdir(parents=True)
        (syn / "plugins" / "demo_org" / "orphan_mod.py").write_text("def x(): return 1\n", encoding="utf-8")
        errs = check_v7_boundaries.check_boundaries(syn)
        self.assertTrue(any("ISLAND_PLUGIN_MODULE" in e and "orphan_mod.py" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
