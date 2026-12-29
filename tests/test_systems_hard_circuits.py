#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for Systems Engineering Hard Circuits:
1. Unverified forwarded-authority ticket downgrade guard
2. MCP Bearer token audience (aud) & resource binding guard
3. Reported-issue anti-self-loop routing
4. Global rules_version & stale-alignment sync ledger
"""

from __future__ import annotations

import base64
import json
import tempfile
import unittest
from pathlib import Path

from apps.gateway.issue_router import route_reported_issue
from plugins.org_proactive.rules_sync import check_agent_rules_sync, compute_rules_version, record_rules_ack
from plugins.org_proactive.ticket_governance_guard import (
    enforce_initial_ticket_state,
    enforce_origin_trust_directive,
)
from plugins.org_proactive.token_audience_guard import verify_token_audience


def _fake_jwt(payload: dict) -> str:
    hdr = base64.urlsafe_b64encode(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()).decode().rstrip("=")
    pay = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{hdr}.{pay}.sigplaceholder"


class TestSystemsHardCircuits(unittest.TestCase):
    def test_unverified_forwarded_authority_forced_downgrade(self) -> None:
        trust = {
            "grade": "C",
            "execution_ceiling": "L1_read_only_or_discuss",
            "unverified_authority_claim": True,
        }
        tier, standing, downgraded = enforce_origin_trust_directive(trust, "L1_read_and_archive", True)
        self.assertTrue(downgraded)
        self.assertEqual(tier, "L2_owner_decision")
        self.assertFalse(standing)

        st_init, routed = enforce_initial_ticket_state(trust, "open")
        self.assertTrue(routed)
        self.assertEqual(st_init, "needs_boss")

        # Verified owner ticket stays untouched
        ok_trust = {"grade": "A", "execution_ceiling": "L2_full", "unverified_authority_claim": False}
        tier2, standing2, downgraded2 = enforce_origin_trust_directive(ok_trust, "L1_read_and_archive", True)
        self.assertFalse(downgraded2)
        self.assertEqual(tier2, "L1_read_and_archive")
        self.assertTrue(standing2)

    def test_mcp_bearer_token_audience_guard(self) -> None:
        origin = "https://vault.example.com"
        # Foreign service JWT MUST be rejected
        foreign_jwt = _fake_jwt({"sub": "u1", "aud": "https://other-service.example.org/mcp"})
        ok, reason = verify_token_audience(foreign_jwt, expected_origin=origin)
        self.assertFalse(ok)
        self.assertEqual(reason, "jwt_audience_mismatch")

        # JWT missing aud MUST be rejected
        no_aud_jwt = _fake_jwt({"sub": "u1"})
        ok2, reason2 = verify_token_audience(no_aud_jwt, expected_origin=origin)
        self.assertFalse(ok2)
        self.assertEqual(reason2, "jwt_missing_audience")

        # Matching aud passes
        good_jwt = _fake_jwt({"sub": "u1", "aud": "https://vault.example.com/mcp"})
        ok3, reason3 = verify_token_audience(good_jwt, expected_origin=origin)
        self.assertTrue(ok3)
        self.assertEqual(reason3, "jwt_audience_ok")

        # OAuth token bound to another resource MUST be rejected
        oauth_st = {"tokens": {"tm_oauth_1": {"resource": "https://evil.example.net"}}}
        ok4, reason4 = verify_token_audience("tm_oauth_1", expected_origin=origin, oauth_state=oauth_st)
        self.assertFalse(ok4)
        self.assertEqual(reason4, "oauth_resource_mismatch")

    def test_issue_router_prevents_coordinator_self_loop(self) -> None:
        # Coordinator escalating an issue MUST route to boss/needs_boss, never back to self
        to, st, _, _ = route_reported_issue(
            "Escalation needing owner decision",
            "Routine severity but raised by coordinator",
            coordinator_handle="coord_lead",
            reporter_handle="coord_lead",
            severity="normal",
        )
        self.assertEqual(to, "boss")
        self.assertEqual(st, "needs_boss")

        # Non-coordinator routine technical issue still triages to coordinator
        to2, st2, _, _ = route_reported_issue(
            "Read-only mirror path mismatch",
            "Static file check failed on mirror",
            coordinator_handle="coord_lead",
            reporter_handle="qa_worker",
            severity="normal",
        )
        self.assertEqual(to2, "coord_lead")
        self.assertEqual(st2, "open")

    def test_global_rules_version_sync_and_stale_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td)
            (ops / "HOT_RULES.md").write_text("# Rules v1\nZero hardcoding.\n", encoding="utf-8")
            v1 = compute_rules_version(ops)["rules_version"]
            self.assertEqual(len(v1), 12)

            s1 = check_agent_rules_sync(ops, "worker_1")
            self.assertTrue(s1["rules_stale"])

            record_rules_ack(ops, "worker_1")
            s2 = check_agent_rules_sync(ops, "worker_1")
            self.assertFalse(s2["rules_stale"])
            self.assertEqual(s2["acked_version"], v1)

            # Updating global rules mechanically marks all agents stale again
            (ops / "HOT_RULES.md").write_text("# Rules v2\nZero hardcoding + mobile first.\n", encoding="utf-8")
            s3 = check_agent_rules_sync(ops, "worker_1")
            self.assertTrue(s3["rules_stale"])
            self.assertNotEqual(s3["rules_version"], v1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
