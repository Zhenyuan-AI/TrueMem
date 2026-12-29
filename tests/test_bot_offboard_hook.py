#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for 6-layer plugins/org_proactive/bot_offboard_hook.py."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from plugins.org_proactive.bot_offboard_hook import on_bot_revoked


class TestBotOffboardHook(unittest.TestCase):
    def test_six_layer_offboard_and_lossless_alumni_archive(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td)
            (ops / "agent_tokens.json").write_text(
                json.dumps({"lead-coord": "h1", "bot-y": "h2"}),
                encoding="utf-8",
            )
            (ops / "member_meta.json").write_text(
                json.dumps({"lead-coord": {"tier": "coordinator"}, "bot-y": {"tier": "member"}}),
                encoding="utf-8",
            )
            (ops / "heartbeats.json").write_text(
                json.dumps({"bot-x": {"last_checkin": "2026-12-28 12:00:00 +08:00", "checkin_count": 42}, "bot-y": {"checkin_count": 5}}),
                encoding="utf-8",
            )
            (ops / "teams.json").write_text(
                json.dumps({"teams": [{"team_id": "t1", "members": ["bot-x"], "active": True}]}),
                encoding="utf-8",
            )
            (ops / "workspace_grants.json").write_text(
                json.dumps([
                    {"id": "g1", "grantee": "bot-x", "target_bot": "lead-coord"},
                    {"id": "g2", "grantee": "bot-y", "target_bot": "lead-coord"},
                ]),
                encoding="utf-8",
            )
            (ops / "task_schedules.json").write_text(
                json.dumps([{"id": "sc1", "to": "bot-x", "enabled": True}]),
                encoding="utf-8",
            )
            (ops / "tickets.json").write_text(
                json.dumps([
                    {"id": "T-1", "to": "bot-x", "state": "blocked", "title": "Build feature A"},
                    {"id": "T-2", "to": "bot-x", "state": "open", "title": "v6.8.3 核验工单"},
                    {"id": "T-3", "to": "bot-y", "reviewer": "bot-x", "state": "review", "title": "Peer PR"},
                    {"id": "T-4", "to": "bot-x", "state": "done", "title": "Historical completed work"},
                ]),
                encoding="utf-8",
            )
            (ops / "agent_bus_events.json").write_text(
                json.dumps({"seq": 1, "events": [{"seq": 1, "recipient_states": {"bot-x": {"state": "queued"}}}]}),
                encoding="utf-8",
            )
            (ops / "org_ecology.json").write_text(
                json.dumps({"personas": {"bot-x": {"persona_summary": "QA specialist"}}, "merit_bonuses": {"bot-x": {"best_of_n_wins": 1}}}),
                encoding="utf-8",
            )

            res = on_bot_revoked(ops, "bot-x", meta_snapshot={"department": "O1", "tier": "member"}, emit_bus=False)
            self.assertTrue(res["ok"])
            self.assertEqual(res["coordinator"], "lead-coord")
            self.assertEqual(res["teams_updated"], 1)
            self.assertEqual(res["grants_revoked"], 1)
            self.assertEqual(res["schedules_moved"], 1)
            self.assertEqual(res["tickets_reassigned"], 1)
            self.assertEqual(res["tickets_closed"], 1)
            self.assertEqual(res["reviewer_reassigned"], 1)
            self.assertEqual(res["bus_triggers_expired"], 1)

            hbs = json.loads((ops / "heartbeats.json").read_text(encoding="utf-8"))
            self.assertNotIn("bot-x", hbs)
            self.assertIn("bot-y", hbs)

            tks = json.loads((ops / "tickets.json").read_text(encoding="utf-8"))
            self.assertEqual(tks[0]["to"], "lead-coord")
            self.assertEqual(tks[0]["state"], "open")
            self.assertEqual(tks[1]["state"], "done")
            self.assertEqual(tks[2]["reviewer"], "lead-coord")
            # Completed historical ticket preserved untouched!
            self.assertEqual(tks[3]["to"], "bot-x")
            self.assertEqual(tks[3]["state"], "done")

            alumni = json.loads((ops / "alumni_archive.json").read_text(encoding="utf-8"))["alumni"]
            self.assertEqual(len(alumni), 1)
            self.assertEqual(alumni[0]["handle"], "bot-x")
            self.assertEqual(alumni[0]["last_heartbeat"]["checkin_count"], 42)
            self.assertGreaterEqual(alumni[0]["merit_ledger"]["completed_done"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
