#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for Configurable Rollout Sampling Engine (plugins/org_proactive/rollout_policy.py)."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from plugins.org_proactive.department_roster import assign_members_to_department, upsert_department
from plugins.org_proactive.rollout_policy import load_rollout_policy, save_rollout_policy, select_rollout_verifiers

_CST = timezone(timedelta(hours=8))


class TestRolloutPolicy(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ops = Path(self._tmp.name)
        now = datetime.now(_CST)
        (self.ops / "agent_tokens.json").write_text(
            json.dumps({
                "audit_fast": "t1",
                "audit_slow": "t2",
                "qa_primary": "t3",
                "qa_secondary": "t4",
                "eng_ondemand": "t5",
            }),
            encoding="utf-8",
        )
        (self.ops / "member_meta.json").write_text(
            json.dumps({
                "eng_ondemand": {"schedule_mode": "on_demand"},
            }),
            encoding="utf-8",
        )
        (self.ops / "heartbeats.json").write_text(
            json.dumps({
                "audit_fast": {"last_checkin": (now - timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M:%S +08:00")},
                "audit_slow": {"last_checkin": (now - timedelta(hours=5)).strftime("%Y-%m-%d %H:%M:%S +08:00")},
                "qa_primary": {"last_checkin": (now - timedelta(minutes=15)).strftime("%Y-%m-%d %H:%M:%S +08:00")},
                "qa_secondary": {"last_checkin": (now - timedelta(minutes=40)).strftime("%Y-%m-%d %H:%M:%S +08:00")},
            }),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_sampled_by_function_and_frontend_extra_qa(self) -> None:
        d_audit = upsert_department(self.ops, name="Audit Dept", functions=["peer_review_audit"])["department"]["dept_id"]
        d_qa = upsert_department(self.ops, name="QA Dept", functions=["qa_testing"])["department"]["dept_id"]
        assign_members_to_department(self.ops, dept_id=d_audit, members=["audit_fast", "audit_slow"])
        assign_members_to_department(self.ops, dept_id=d_qa, members=["qa_primary", "qa_secondary"])

        candidates = ["audit_slow", "audit_fast", "qa_secondary", "qa_primary", "eng_ondemand"]
        picked = select_rollout_verifiers(self.ops, candidates)
        self.assertEqual(picked, ["audit_fast", "qa_primary"])

        # Frontend change adds extra QA seat
        picked_fe = select_rollout_verifiers(self.ops, candidates, changed_paths=["apps/web/public/bots_view_compact.js"])
        self.assertEqual(picked_fe, ["audit_fast", "qa_primary", "qa_secondary"])

    def test_graceful_fallback_without_departments_and_excludes_on_demand(self) -> None:
        candidates = ["audit_slow", "audit_fast", "qa_primary", "eng_ondemand"]
        picked = select_rollout_verifiers(self.ops, candidates)
        self.assertEqual(len(picked), 2)
        self.assertEqual(picked, ["audit_fast", "qa_primary"])
        self.assertNotIn("eng_ondemand", picked)

    def test_all_active_mode_and_policy_persistence(self) -> None:
        saved = save_rollout_policy(self.ops, {"mode": "all_active", "fallback_sample_count": 3})
        self.assertEqual(saved["mode"], "all_active")
        reloaded = load_rollout_policy(self.ops)
        self.assertEqual(reloaded["mode"], "all_active")
        self.assertEqual(reloaded["fallback_sample_count"], 3)

        candidates = ["audit_fast", "qa_primary", "eng_ondemand"]
        picked = select_rollout_verifiers(self.ops, candidates)
        self.assertEqual(picked, ["audit_fast", "qa_primary"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
