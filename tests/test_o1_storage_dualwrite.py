#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O1 多租户 SQLite WAL 仓库与 JSON→SQLite 双写对账单测。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.storage_tenant.repository import OpsRepository


class TestO1StorageDualWrite(unittest.TestCase):
    def test_01_strict_tenant_isolation_for_tickets_bus_and_usage(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = OpsRepository(Path(td) / "truemem_ops.db")
            try:
                repo.upsert_ticket("tenant-a", {"id": "T-1", "to": "w1", "state": "open", "title": "A task"})
                repo.upsert_ticket("tenant-b", {"id": "T-1", "to": "w2", "state": "done", "title": "B task"})
                self.assertEqual(repo.get_ticket("tenant-a", "T-1")["title"], "A task")
                self.assertEqual(repo.get_ticket("tenant-b", "T-1")["title"], "B task")
                self.assertEqual(len(repo.list_tickets("tenant-a", state="open")), 1)
                self.assertEqual(len(repo.list_tickets("tenant-b", state="open")), 0)

                repo.append_bus_event("tenant-a", {"seq": 1, "event_id": "e1", "from": "w1", "intent": "notify"})
                repo.append_bus_event("tenant-b", {"seq": 1, "event_id": "e1", "from": "w2", "intent": "notify"})
                self.assertEqual(repo.poll_bus_events("tenant-a")[0]["from"], "w1")
                self.assertEqual(repo.poll_bus_events("tenant-b")[0]["from"], "w2")

                repo.append_usage("tenant-a", agent="w1", day_str="2026-12-27", tool_name="t1", duration_ms=12.5, tokens_est=100)
                self.assertEqual(repo.summarize_usage("tenant-a")["calls"], 1)
                self.assertEqual(repo.summarize_usage("tenant-b")["calls"], 0)
            finally:
                repo.close()

    def test_02_reconcile_from_json_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td) / "ops"
            ops.mkdir()
            (ops / "tickets.json").write_text(
                json.dumps([
                    {"id": "T-10", "to": "w1", "state": "open"},
                    {"id": "T-11", "to": "w2", "state": "done"},
                ]),
                encoding="utf-8",
            )
            (ops / "agent_bus_events.json").write_text(
                json.dumps({"events": [{"seq": 1, "event_id": "ev1", "from": "w1"}, {"seq": 2, "event_id": "ev2", "from": "w2"}]}),
                encoding="utf-8",
            )
            repo = OpsRepository(Path(td) / "ops.db")
            try:
                r1 = repo.reconcile_from_json("t0", ops)
                self.assertTrue(r1["tickets_match"])
                self.assertTrue(r1["bus_match"])
                self.assertEqual(r1["tickets_db"], 2)
                self.assertEqual(r1["bus_db"], 2)
                # Re-running reconcile must remain idempotent
                r2 = repo.reconcile_from_json("t0", ops)
                self.assertEqual(r2["tickets_db"], 2)
                self.assertEqual(r2["bus_db"], 2)
            finally:
                repo.close()


if __name__ == "__main__":
    unittest.main()
