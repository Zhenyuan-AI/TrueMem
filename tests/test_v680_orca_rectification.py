#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Comprehensive verification suite for TrueMem v6.8.0 Orca Rectification."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from apps.gateway.organ_runtime import (
    issue_and_verify_owner_gate,
    record_organ_audit_and_soul,
    verify_soul_ledger,
)
from apps.gateway.sync_bridge import call_relay_asgi_sync, call_teams_asgi_sync
from apps.gateway.truemem_cli import build_parser
from plugins.memory_chain.wuxing_memory_index import (
    query_complementary_memories,
    upsert_memory_tag,
)
from plugins.org_proactive.dream_evolution import (
    ensure_bot_onboarded,
    run_bot_dream_evolution,
)
from plugins.org_proactive.ecology_dispatcher import build_dispatch_plan
from plugins.prescription_gate.permission_gate import PermissionGateError
from plugins.wuxing_diagnosis.engine.wuxing_classifier import classify_text_wuxing


class TestV680OrcaRectification(unittest.TestCase):
    def setUp(self) -> None:
        self._old_wx = os.environ.get("WUXING_ENABLED")
        os.environ["WUXING_ENABLED"] = "1"

    def tearDown(self) -> None:
        if self._old_wx is None:
            os.environ.pop("WUXING_ENABLED", None)
        else:
            os.environ["WUXING_ENABLED"] = self._old_wx

    def test_relay_worker_scope_isolation_and_bounded_stream(self) -> None:
        # Worker token can register itself
        reg_body = json.dumps({
            "worker_id": "gpu-node-a",
            "organ": "GPU",
            "capabilities": ["gpu_compute"],
            "mode": "sse",
        }).encode("utf-8")
        st, _, _ = call_relay_asgi_sync(
            "POST", "/v1/relay/workers/register", "", {}, reg_body,
            actor_role="worker", worker_id="gpu-node-a",
        )
        self.assertIn(st, (200, 201))

        # Worker MUST NOT escalate to /v1/relay/dispatch (403 INSUFFICIENT_SCOPE)
        disp_body = json.dumps({"worker_id": "gpu-node-a", "payload": {"kind": "probe"}}).encode("utf-8")
        st_d, _, body_d = call_relay_asgi_sync(
            "POST", "/v1/relay/dispatch", "", {}, disp_body,
            actor_role="worker", worker_id="gpu-node-a",
        )
        self.assertEqual(st_d, 403, body_d)

        # Worker MUST NOT read another worker's /stream (403 WORKER_MISMATCH)
        st_m, _, _ = call_relay_asgi_sync(
            "GET", "/v1/relay/workers/other-node/stream", "timeout=0.05", {},
            actor_role="worker", worker_id="gpu-node-a",
        )
        self.assertEqual(st_m, 403)

        # Owner CAN dispatch, and bounded /stream returns immediately without hanging
        st_o, _, _ = call_relay_asgi_sync(
            "POST", "/v1/relay/dispatch", "", {}, disp_body,
            actor_role="owner",
        )
        self.assertIn(st_o, (200, 201, 202))
        st_s, _, stream_bytes = call_relay_asgi_sync(
            "GET", "/v1/relay/workers/gpu-node-a/stream", "timeout=0.05", {},
            actor_role="worker", worker_id="gpu-node-a",
        )
        self.assertEqual(st_s, 200)
        self.assertIn(b"event: task", stream_bytes)

    def test_teams_gateway_rename_dispatch_and_pack_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td)
            # Worker cannot mutate teams or rename bots
            st_forbid, _, _ = call_teams_asgi_sync(
                ops, "POST", "/v1/bots/rename", "", {},
                json.dumps({"agent": "bot-alpha", "display_name": "Alpha"}).encode("utf-8"),
                actor="bot-alpha", actor_role="worker",
            )
            self.assertEqual(st_forbid, 403)

            # Owner renames display_name -> zero-disconnect + sync ticket created
            st_rn, _, rn_raw = call_teams_asgi_sync(
                ops, "POST", "/v1/bots/rename", "", {},
                json.dumps({"agent": "bot-alpha", "display_name": "架构先锋A1"}).encode("utf-8"),
                actor="owner", actor_role="owner",
            )
            self.assertEqual(st_rn, 200)
            rn = json.loads(rn_raw.decode("utf-8"))
            self.assertEqual(rn["display_name"], "架构先锋A1")
            self.assertTrue(rn["sync_ticket_id"].startswith("TK-"))

            # Owner creates Team Squad -> intra-team workspace grants + group dispatch + pack export
            st_tm, _, tm_raw = call_teams_asgi_sync(
                ops, "POST", "/v1/teams", "", {},
                json.dumps({
                    "name": "ADE攻坚小队",
                    "project_goal": "打造极简顺畅桌面",
                    "members": ["bot-alpha", "bot-beta"],
                }).encode("utf-8"),
                actor="owner", actor_role="owner",
            )
            self.assertEqual(st_tm, 200)
            team_id = json.loads(tm_raw.decode("utf-8"))["team"]["team_id"]
            grants = json.loads((ops / "workspace_grants.json").read_text(encoding="utf-8"))
            self.assertEqual(len(grants), 2)

            st_dp, _, dp_raw = call_teams_asgi_sync(
                ops, "POST", "/v1/teams/dispatch", "", {},
                json.dumps({"team_id": team_id, "title": "提交首轮组件拆分"}).encode("utf-8"),
                actor="owner", actor_role="owner",
            )
            self.assertEqual(st_dp, 200)
            self.assertEqual(json.loads(dp_raw.decode("utf-8"))["count"], 2)

            st_ex, _, ex_raw = call_teams_asgi_sync(
                ops, "POST", "/v1/teams/export-pack", "", {},
                json.dumps({"team_id": team_id}).encode("utf-8"),
                actor="owner", actor_role="owner",
            )
            self.assertEqual(st_ex, 200)
            self.assertEqual(json.loads(ex_raw.decode("utf-8"))["pack"]["team_meta"]["member_count"], 2)

            # Verify O1 SQLite audit + O2 SoulBlock chain were recorded live
            soul_check = verify_soul_ledger(ops)
            self.assertTrue(soul_check["ok"])
            self.assertGreaterEqual(soul_check["count"], 2)

    def test_organ_runtime_permission_gate_single_use(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td)
            rec = issue_and_verify_owner_gate(
                ops,
                approved_by="owner",
                action_scope="delete_data",
                target_descriptor="team:demo",
            )
            self.assertTrue(rec.receipt_id.startswith("APR-"))
            # Replaying same receipt must fail-closed
            from apps.gateway.organ_runtime import get_permission_gate

            gate = get_permission_gate(ops)
            with self.assertRaises(PermissionGateError):
                gate.verify_and_consume(
                    rec,
                    expected_tenant_id="default",
                    expected_scope="delete_data",
                    expected_target_descriptor="team:demo",
                )
            res = record_organ_audit_and_soul(
                ops, actor="owner", action="gate_test", payload={"k": 1}, record_soul=True
            )
            self.assertGreater(res["audit_entry_id"], 0)
            self.assertEqual(res["soul_seq"], 0)

    def test_implicit_wuxing_closed_loop_and_flag_off_degradation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td)
            # 1. All-channel post-auth onboarding grants zero extra privileges
            p_a = ensure_bot_onboarded(ops, "bot-coder", channel="mcp")
            p_b = ensure_bot_onboarded(ops, "bot-auditor", channel="http_v1")
            self.assertIsNotNone(p_a)
            self.assertIsNotNone(p_b)
            self.assertNotIn("scopes", p_a or {})

            # 2. Classify & index memories in sidecar index
            t_fire = classify_text_wuxing("前端 ADE 界面性能提速与渲染优化", "vite react ui perf")
            t_metal = classify_text_wuxing("权限门禁红队安全审计与边界复核", "qa security audit gate")
            self.assertIsNotNone(t_fire)
            self.assertIsNotNone(t_metal)
            upsert_memory_tag(ops, doc_id="doc_1", title="ADE 提速", tag=t_fire)
            upsert_memory_tag(ops, doc_id="doc_2", title="红队审计", tag=t_metal)
            comp = query_complementary_memories(ops, dominant_element="fire", weak_element="metal", limit=2)
            self.assertEqual(len(comp), 2)
            self.assertEqual({c["match_reason"] for c in comp}, {"specialize", "complement"})

            # 3. Seed tickets (1 done for evolution, 1 open normal, 1 loop-tripped, 1 L2 excluded)
            (ops / "tickets.json").write_text(
                json.dumps({
                    "tickets": [
                        {"id": "T-DONE-1", "to": "bot-coder", "title": "前端 ADE 编码", "state": "done"},
                        {"id": "T-OPEN-1", "to": "all", "title": "前端性能优化 PR", "state": "open", "standing_approval": True},
                        {"id": "T-LOOP-1", "to": "all", "title": "卡住的单", "state": "open", "dispatch_hops": 3, "standing_approval": True},
                        {"id": "T-L2-1", "to": "all", "title": "外部决策", "state": "open", "standing_approval": False, "risk_tier": "L2_owner_decision"},
                    ]
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            evo = run_bot_dream_evolution(ops)
            self.assertTrue(evo["enabled"])
            self.assertGreater(evo["bots"]["bot-coder"]["acquired_weights"]["fire"], 0.0)

            plan = build_dispatch_plan(ops)
            self.assertEqual(plan["open_evaluated"], 2)  # L2 ticket strictly excluded
            by_id = {p["ticket_id"]: p for p in plan["proposals"]}
            self.assertNotIn("T-L2-1", by_id)
            self.assertTrue(by_id["T-LOOP-1"]["circuit_tripped"])
            self.assertIn(by_id["T-OPEN-1"]["recommended_bot"], ("bot-coder", "bot-auditor"))
            self.assertNotEqual(by_id["T-OPEN-1"]["recommended_bot"], by_id["T-OPEN-1"]["recommended_reviewer"])

            # 4. Flag-off WUXING_ENABLED=0 degrades cleanly
            os.environ["WUXING_ENABLED"] = "0"
            self.assertIsNone(classify_text_wuxing("架构方案"))
            self.assertEqual(query_complementary_memories(ops, dominant_element="fire", weak_element="metal"), [])
            off_plan = build_dispatch_plan(ops)
            self.assertFalse(off_plan["wuxing_enabled"])
            self.assertEqual(off_plan["proposals"][0]["match_mode"], "neutral")

    def test_zero_mcp_cli_parser(self) -> None:
        ap = build_parser()
        ns = ap.parse_args(["--url", "http://127.0.0.1:8765", "--token", "tm_demo", "mcp-call", "--tool", "archive_get_my_work"])
        self.assertEqual(ns.cmd, "mcp-call")
        self.assertEqual(ns.tool, "archive_get_my_work")


if __name__ == "__main__":
    unittest.main()
