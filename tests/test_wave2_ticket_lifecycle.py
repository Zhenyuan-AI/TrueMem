#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for Wave 2 Built-In System Capabilities (S5-S8)."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apps.gateway.org_governance_http import OrgGovernanceGatewayApp
from core.contracts.ticket_taxonomy import classify_hard_l2_boundary, infer_ticket_kind
from plugins.org_proactive.ticket_lifecycle_engine import (
    compute_parent_progress,
    scan_stale_blocked_tickets,
    split_compound_ticket,
    summarize_owner_attention,
    supersede_stale_release_tests,
)
from plugins.storage_tenant.hot_read_pagination import query_tickets_page


def _run_asgi(app, method: str, path: str, *, headers: dict[str, str], body: dict | None = None) -> tuple[int, dict]:
    raw = json.dumps(body or {}, ensure_ascii=False).encode("utf-8") if method == "POST" else b""
    sent = {"done": False}
    out = {"status": 0, "body": b""}

    async def receive():
        if sent["done"]:
            return {"type": "http.request", "body": b"", "more_body": False}
        sent["done"] = True
        return {"type": "http.request", "body": raw, "more_body": False}

    async def send(msg):
        if msg["type"] == "http.response.start":
            out["status"] = int(msg["status"])
        elif msg["type"] == "http.response.body":
            out["body"] += msg.get("body") or b""

    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "headers": [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in headers.items()],
        "query_string": b"",
    }
    asyncio.run(app(scope, receive, send))
    return out["status"], json.loads(out["body"].decode("utf-8") or "{}")


class TestWave2TicketLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.ops = Path(self._td.name) / "ops_memory"
        self.ops.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_s5_supersede_open_and_blocked_old_release_tests_and_stale_scan(self) -> None:
        tickets = [
            {
                "id": "T-OLD-OPEN",
                "title": "[demoapp v1.0.0 实测·api] API check",
                "ticket_ref": "#RELTEST-DEMOAPP-V100",
                "project_id": "demoapp",
                "release_version": "1.0.0",
                "state": "open",
                "updated_at": "2026-12-20 08:00:00 +08:00",
            },
            {
                "id": "T-OLD-BLK",
                "title": "[demoapp v1.0.1 实测·ui] UI check",
                "ticket_ref": "#RELTEST-DEMOAPP-V101",
                "state": "blocked",
                "updated_at": "2026-12-21 08:00:00 +08:00",
            },
            {
                "id": "T-CUR-OPEN",
                "title": "[demoapp v1.1.0 实测·api] Current release",
                "ticket_ref": "#RELTEST-DEMOAPP-V110",
                "project_id": "demoapp",
                "release_version": "1.1.0",
                "state": "open",
                "updated_at": "2026-12-31 20:00:00 +08:00",
            },
            {
                "id": "T-NORM-BLK",
                "title": "External dependency blocked task",
                "state": "blocked",
                "updated_at": "2026-12-20 08:00:00 +08:00",
            },
        ]
        (self.ops / "tickets.json").write_text(json.dumps(tickets, ensure_ascii=False), encoding="utf-8")

        res = supersede_stale_release_tests(self.ops, "demoapp", "1.1.0")
        self.assertEqual(res["count"], 2)
        self.assertEqual(set(res["superseded_ids"]), {"T-OLD-OPEN", "T-OLD-BLK"})

        saved = {t["id"]: t for t in json.loads((self.ops / "tickets.json").read_text(encoding="utf-8"))}
        self.assertEqual(saved["T-OLD-OPEN"]["state"], "superseded")
        self.assertEqual(saved["T-OLD-BLK"]["state"], "superseded")
        self.assertEqual(saved["T-CUR-OPEN"]["state"], "open")
        self.assertEqual(saved["T-NORM-BLK"]["state"], "blocked")

        stale = scan_stale_blocked_tickets(self.ops, stale_hours=72.0)
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0]["id"], "T-NORM-BLK")
        self.assertEqual(stale[0]["recommendation"], "split_or_archive")

    def test_s6_ticket_kind_inference_and_paginated_kind_filter(self) -> None:
        tickets = [
            {"id": "T-STAND", "title": "常驻提案官与每日打卡巡检", "state": "in_progress", "updated_at": "2026-12-31 10:00:00 +08:00"},
            {"id": "T-BUG", "title": "[BUG] Login error", "ticket_ref": "#BUG-V1", "state": "open", "updated_at": "2026-12-31 11:00:00 +08:00"},
            {"id": "T-REL", "title": "[app v2.0.0 实测]", "ticket_ref": "#RELTEST-APP-V200", "state": "open", "updated_at": "2026-12-31 12:00:00 +08:00"},
            {"id": "T-ONE", "title": "Implement parser module", "state": "in_progress", "updated_at": "2026-12-31 13:00:00 +08:00"},
        ]
        self.assertEqual(infer_ticket_kind(tickets[0]), "standing")
        self.assertEqual(infer_ticket_kind(tickets[1]), "bug")
        self.assertEqual(infer_ticket_kind(tickets[2]), "release_test")
        self.assertEqual(infer_ticket_kind(tickets[3]), "one_off")

        (self.ops / "tickets.json").write_text(json.dumps(tickets, ensure_ascii=False), encoding="utf-8")
        sprint = query_tickets_page(self.ops, state="active", kind="sprint")
        self.assertEqual({x["id"] for x in sprint["items"]}, {"T-BUG", "T-REL", "T-ONE"})
        standing = query_tickets_page(self.ops, state="active", kind="standing")
        self.assertEqual([x["id"] for x in standing["items"]], ["T-STAND"])
        self.assertEqual(standing["items"][0]["ticket_kind"], "standing")

    def test_s7_split_compound_ticket_and_progress_rollup(self) -> None:
        tickets = [
            {
                "id": "T-COMP",
                "title": "Compound 3-item delivery",
                "to": "dev-a",
                "reviewer": "rev-b",
                "state": "in_progress",
                "updated_at": "2026-12-31 10:00:00 +08:00",
            }
        ]
        (self.ops / "tickets.json").write_text(json.dumps(tickets, ensure_ascii=False), encoding="utf-8")

        res = split_compound_ticket(
            self.ops,
            "T-COMP",
            child_title="External site login item",
            child_to="ops-ext",
            child_state="blocked",
            child_depends_on=["EXT-SITE-01"],
            advance_parent_state="review",
            parent_result="2/3 core items verified; external item split out",
        )
        self.assertTrue(res["ok"])
        self.assertEqual(res["parent_state"], "review")
        cid = res["child_ticket"]["id"]
        self.assertEqual(res["child_ticket"]["parent_id"], "T-COMP")
        self.assertEqual(res["child_ticket"]["depends_on"], ["EXT-SITE-01"])
        self.assertEqual(res["progress"]["total_children"], 1)
        self.assertEqual(res["progress"]["blocked_children"], 1)
        self.assertFalse(res["progress"]["all_done"])

        # Mark child done -> rollup all_done=True
        saved = json.loads((self.ops / "tickets.json").read_text(encoding="utf-8"))
        for t in saved:
            if t["id"] == cid:
                t["state"] = "done"
        prog = compute_parent_progress(saved, "T-COMP")
        self.assertTrue(prog["all_done"])

    def test_s8_owner_attention_filters_only_4_hard_l2_walls_and_gateway(self) -> None:
        tickets = [
            {"id": "T-INTERNAL", "title": "Internal refactor approval", "needs_boss": True, "state": "needs_boss"},
            {"id": "T-PAY", "title": "Approve Stripe billing subscription payment", "needs_boss": True, "state": "needs_boss"},
            {"id": "T-DEL", "title": "物理真删历史用户库表", "risk_tier": "L2", "state": "open"},
            {"id": "T-STAND", "title": "常驻巡检哨", "state": "in_progress"},
        ]
        self.assertEqual(classify_hard_l2_boundary(tickets[0]), "")
        self.assertEqual(classify_hard_l2_boundary(tickets[1]), "money_payment")
        self.assertEqual(classify_hard_l2_boundary(tickets[2]), "irreversible_data_delete")

        summary = summarize_owner_attention(tickets)
        self.assertEqual(summary["hard_l2_count"], 2)
        self.assertEqual({x["id"] for x in summary["hard_l2_tickets"]}, {"T-PAY", "T-DEL"})
        self.assertEqual(summary["standing_active_count"], 1)

        (self.ops / "tickets.json").write_text(json.dumps(tickets, ensure_ascii=False), encoding="utf-8")
        app = OrgGovernanceGatewayApp(self.ops, internal_token="tok-w2")
        st, body = _run_asgi(app, "GET", "/v1/org/governance", headers={"authorization": "Bearer tok-w2", "x-truemem-role": "owner"})
        self.assertEqual(st, 200)
        self.assertEqual(body["owner_attention"]["hard_l2_count"], 2)

        st2, body2 = _run_asgi(
            app,
            "POST",
            "/v1/org/tickets/split",
            headers={"authorization": "Bearer tok-w2", "x-truemem-role": "coordinator", "x-truemem-actor": "coord"},
            body={"parent_id": "T-INTERNAL", "child_title": "Split sub-item", "child_to": "dev-x", "child_state": "blocked"},
        )
        self.assertEqual(st2, 200)
        self.assertTrue(body2["ok"])


if __name__ == "__main__":
    unittest.main()
