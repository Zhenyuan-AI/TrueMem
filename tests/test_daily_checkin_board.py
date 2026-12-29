#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for plugins/org_proactive/daily_checkin_board.py."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from plugins.org_proactive.daily_checkin_board import query_daily_reports, submit_daily_report


class TestDailyCheckinBoard(unittest.TestCase):
    def test_upsert_query_secret_masking_and_zero_deletion(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td)
            # Old record > 90 days ago must NEVER be deleted
            submit_daily_report(
                ops,
                agent="worker-a",
                done_today="Historical milestone",
                date_str="2025-01-01",
            )
            r1 = submit_daily_report(
                ops,
                agent="worker-a",
                done_today="Finished module X with token tm_secret_1234567890abcdef and AWS AKIA1234567890ABCDEF",
                blocked_on="无",
                next_tomorrow="Run integration tests",
                date_str="2026-12-28",
                poll_rounds=10,
                idle_rounds=2,
                productive_rounds=8,
                quota_used_pct=18.5,
            )
            self.assertTrue(r1["ok"])
            self.assertNotIn("tm_secret_1234567890abcdef", r1["entry"]["done_today"])
            self.assertNotIn("AKIA1234567890ABCDEF", r1["entry"]["done_today"])
            self.assertEqual(r1["entry"]["efficiency"]["effective_pct"], 80.0)
            self.assertEqual(r1["total_entries"], 2)

            q_all = query_daily_reports(ops, days=0)
            self.assertEqual(q_all["summary"]["submitted_count"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
