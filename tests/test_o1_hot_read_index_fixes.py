#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for muse-6 review: tenant conflict guard (P1) and P2 fixes."""
from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.storage_tenant.dual_write_adapter import DualWriteAdapter, DualWriteResult
from plugins.storage_tenant.hot_read_index import HotReadIndex, TenantConflictError


def _ticket(tenant_id: str, idx: int, *, state: str = "open", ts: str = "2026-12-27T10:00:00+08:00") -> dict[str, Any]:
    return {
        "ticket_id": f"TK-X-{idx:04d}", "tenant_id": tenant_id, "assignee": "a", "reviewer": "r",
        "state": state, "priority": "normal", "ticket_ref": "", "doc_id": "",
        "title": "t", "extra_note": f"payload-{idx}", "created_at": ts, "updated_at": ts,
    }


class TestHotReadIndexFixes(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = str(Path(self._tmp.name) / "fixes.db")
        self.json_tickets: dict[str, dict[str, Any]] = {}
        self._jlock = threading.Lock()

    def tearDown(self) -> None:
        import gc
        gc.collect()
        self._tmp.cleanup()

    def _json_write(self, kind: str, rec: dict[str, Any]) -> None:
        with self._jlock:
            if kind == "tickets":
                self.json_tickets[rec["ticket_id"]] = dict(rec)

    def _json_get(self, tid: str, ticket_id: str) -> dict[str, Any] | None:
        with self._jlock:
            row = self.json_tickets.get(ticket_id)
            return dict(row) if row and row.get("tenant_id") == tid else None

    def _json_list(self, tid: str, *, limit: int = 50, offset: int = 0, **kw: Any) -> list[dict[str, Any]]:
        with self._jlock:
            rows = [dict(r) for r in self.json_tickets.values() if r.get("tenant_id") == tid]
        return rows[offset: offset + limit]

    def _index(self, *, adapter: Any = None) -> HotReadIndex:
        return HotReadIndex(
            sqlite_path=self.db_path, enabled=True, dual_write_enabled=True,
            dual_write_adapter=adapter, json_writer=None if adapter else self._json_write,
            json_ticket_reader=self._json_get, json_tickets_lister=self._json_list,
            json_usage_lister=lambda tid, **kw: [],
        )

    def test_cross_tenant_ticket_id_conflict_guard(self) -> None:
        adapter = DualWriteAdapter(json_writer=self._json_write, sqlite_path=self.db_path, enabled=True)
        idx = self._index(adapter=adapter)
        try:
            t_a = _ticket("tA", 500, state="open", ts="2026-12-27T09:00:00+08:00")
            self.assertTrue(idx.write_ticket(t_a).sqlite_written)
            t_b = dict(_ticket("tA", 500, state="closed", ts="2026-12-27T10:00:00+08:00"), tenant_id="tB")
            wr_b = idx.write_ticket(t_b)
            self.assertTrue(wr_b.conflict)
            self.assertFalse(wr_b.written)
            self.assertFalse(wr_b.json_written)
            self.assertFalse(wr_b.sqlite_written)
            self.assertIn("tenant conflict", wr_b.detail)
            ra = idx.get_ticket("tA", "TK-X-0500")
            self.assertEqual(ra.source, "sqlite")
            self.assertEqual(ra.fallback_reason, "")
            self.assertEqual(ra.data["tenant_id"], "tA")
            self.assertEqual(ra.data["state"], "open")
            self.assertEqual(ra.data["extra_note"], "payload-500")
            self.assertIsNone(idx.get_ticket("tB", "TK-X-0500").data)
            self.assertEqual(self._json_get("tA", "TK-X-0500")["tenant_id"], "tA")
            with self.assertRaises(TenantConflictError):
                idx.warm_tickets("tB", [t_b])
            self.assertEqual(idx.get_ticket("tA", "TK-X-0500").data["state"], "open")
        finally:
            idx.close()

    def test_stale_payload_and_json_written_flag(self) -> None:
        class _StubDW:
            active = True
            sqlite_path = self.db_path

            def write_ticket(self, record: dict[str, Any]) -> DualWriteResult:
                return DualWriteResult(json_written=False, sqlite_written=True)

        idx = self._index(adapter=_StubDW())
        try:
            t_new = _ticket("t1", 600, state="open", ts="2026-12-27T10:00:00+08:00")
            idx.warm_tickets("t1", [t_new])
            wr_new = idx.write_ticket(_ticket("t1", 601, state="open", ts="2026-12-27T10:00:00+08:00"))
            self.assertTrue(wr_new.sqlite_written)
            self.assertFalse(wr_new.json_written)
            t_stale = _ticket("t1", 600, state="closed", ts="2026-12-27T08:00:00+08:00")
            wr_stale = idx.write_ticket(t_stale)
            self.assertFalse(wr_stale.written)
            self.assertFalse(wr_stale.sqlite_written)
            self.assertTrue(wr_stale.duplicate)
            self.assertEqual(wr_stale.detail, "stale update ignored")
            self.assertEqual(idx.get_ticket("t1", "TK-X-0600").data["state"], "open")
        finally:
            idx.close()

    def test_missing_sqlite_path_falls_back(self) -> None:
        idx = HotReadIndex(
            sqlite_path=None, enabled=True, dual_write_enabled=True, env={},
            json_ticket_reader=self._json_get, json_tickets_lister=self._json_list,
            json_usage_lister=lambda tid, **kw: [],
        )
        try:
            t = _ticket("t1", 700)
            self._json_write("tickets", t)
            rr = idx.get_ticket("t1", t["ticket_id"])
            self.assertEqual(rr.source, "json_fallback")
            self.assertEqual(rr.fallback_reason, "sqlite_missing")
            self.assertEqual(rr.data["ticket_id"], t["ticket_id"])
            ru = idx.list_usage_events("t1")
            self.assertEqual(ru.source, "json_fallback")
            self.assertEqual(ru.fallback_reason, "sqlite_missing")
            self.assertEqual(ru.data, [])
        finally:
            idx.close()


if __name__ == "__main__":
    unittest.main()
