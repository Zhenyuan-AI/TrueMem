import os, sqlite3, sys, tempfile, threading, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from plugins.storage_tenant.dual_write_adapter import DualWriteAdapter, switch_enabled

T = {"ticket_id": "TK-1", "tenant_id": "t-a", "assignee": "muse-6",
     "state": "open", "created_at": "2026-12-27T00:00:00+09:00",
     "updated_at": "2026-12-27T00:00:00+09:00"}
B = {"event_id": "evt-1", "tenant_id": "t-a", "thread_id": "th-1",
     "from_member": "muse-6", "intent": "reply", "payload": {"x": 1},
     "recipients": ["muse-3"], "created_at": "2026-12-27T00:00:00+09:00"}
U = {"tenant_id": "t-a", "member_id": "muse-6", "meter": "tokens", "delta": 10,
     "idem_key": "k1", "created_at": "2026-12-27T00:00:00+09:00"}

class DualWriteTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(); self.db = os.path.join(self.dir, "ops.db")
        self.json = []
        self.a = DualWriteAdapter(lambda k, r: self.json.append((k, dict(r))),
                                  sqlite_path=self.db, enabled=True)
    def rows(self, sql):
        with sqlite3.connect(self.db) as c: return c.execute(sql).fetchall()
    def test_switch_env(self):
        self.assertTrue(switch_enabled({"TRUEMEM_SQLITE_DUAL_WRITE": "1"}))
        self.assertFalse(switch_enabled({}))
    def test_switch_off_json_only_no_sqlite_file(self):
        a = DualWriteAdapter(lambda k, r: None, sqlite_path=self.db, enabled=False)
        self.assertFalse(a.write_ticket(T).sqlite_written)
        self.assertFalse(os.path.exists(self.db))
    def test_ticket_bus_mirror_and_compare(self):
        self.a.write_ticket(T); self.a.write_bus_event(B)
        self.assertEqual(self.a.compare_ticket(T), [])
        self.assertEqual(self.rows("SELECT count(*) FROM bus_recipients"), [(1,)])
        self.assertTrue(self.a.write_bus_event(B).duplicate)
        self.assertEqual(self.rows("SELECT count(*) FROM bus_events"), [(1,)])
    def test_stale_ticket_update_ignored(self):
        self.a.write_ticket({**T, "state": "review",
                             "updated_at": "2026-12-27T01:00:00+09:00"})
        r = self.a.write_ticket(T)
        self.assertTrue(r.duplicate)
        self.assertEqual(self.rows("SELECT state FROM tickets"), [("review",)])
    def test_usage_idempotent_and_append_only(self):
        self.a.append_usage(U)
        self.assertTrue(self.a.append_usage(U).duplicate)
        self.assertEqual(self.rows("SELECT delta,balance_after FROM usage_ledger"), [(10, 10)])
        with sqlite3.connect(self.db) as c:
            with self.assertRaises(sqlite3.Error):
                c.execute("UPDATE usage_ledger SET delta=0")
            with self.assertRaises(sqlite3.Error):
                c.execute("DELETE FROM usage_ledger")
    def test_usage_negative_rejected(self):
        before = len(self.json)
        with self.assertRaises(ValueError):
            self.a.append_usage({**U, "delta": -5, "idem_key": "k-neg"})
        self.assertEqual(self.rows("SELECT count(*) FROM usage_ledger"), [(0,)])
        self.assertEqual(len(self.json), before)
        with self.assertRaises(ValueError):
            self.a.append_usage({**U, "delta": True, "idem_key": "k-bool"})

    def test_usage_json_writer_failure_rolls_back_sqlite_for_retry(self):
        calls = {"n": 0}
        written = []
        def flaky(kind, rec):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("disk full simulated")
            written.append((kind, dict(rec)))
        adapter = DualWriteAdapter(flaky, sqlite_path=self.db, enabled=True)
        with self.assertRaises(OSError):
            adapter.append_usage({**U, "idem_key": "k-retry"})
        self.assertEqual(self.rows("SELECT count(*) FROM usage_ledger"), [(0,)])
        res = adapter.append_usage({**U, "idem_key": "k-retry"})
        self.assertTrue(res.json_written and res.sqlite_written and not res.duplicate)
        self.assertEqual(len(written), 1)
        self.assertEqual(self.rows("SELECT count(*) FROM usage_ledger"), [(1,)])
    def test_concurrent_idempotent_writes(self):
        threads = [threading.Thread(target=self.a.write_bus_event, args=(B,))
                   for _ in range(8)]
        threads += [threading.Thread(target=self.a.append_usage, args=(U,))
                    for _ in range(8)]
        [t.start() for t in threads]; [t.join() for t in threads]
        self.assertEqual(self.rows("SELECT count(*) FROM bus_events"), [(1,)])
        self.assertEqual(self.rows("SELECT count(*) FROM usage_ledger"), [(1,)])
    def test_missing_tenant_rejected(self):
        with self.assertRaises(ValueError):
            self.a.write_ticket({k: v for k, v in T.items() if k != "tenant_id"})

if __name__ == "__main__":
    unittest.main()
