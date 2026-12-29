#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TK-8AAD30 回归单测：跨租户守卫并发竞态 + JSON-only 存量接管（O1 hot_read_index）。

两条验收场景：
1) 两租户同 ticket_id 并发 write_ticket：恰有一方成功，败者 conflict=True 且
   json_written=False 与事实一致，原租户 JSON 与 payload 均不被覆盖；
2) SQLite 为空、JSON 存量已有他租户同 ID：写入被拒（conflict），存量 JSON 不被改写，
   warm_tickets 迁移同样按 JSON 归属拦截。
"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.storage_tenant.dual_write_adapter import DualWriteAdapter  # noqa: E402
from plugins.storage_tenant.hot_read_index import HotReadIndex, TenantConflictError  # noqa: E402


def _ticket(tenant_id: str, ticket_id: str, *, state: str = "open",
            ts: str = "2026-12-27T10:00:00+08:00", note: str = "payload") -> dict[str, Any]:
    return {
        "ticket_id": ticket_id, "tenant_id": tenant_id, "assignee": "a", "reviewer": "r",
        "state": state, "priority": "normal", "ticket_ref": "", "doc_id": "",
        "title": "t", "extra_note": note, "created_at": ts, "updated_at": ts,
    }


class TestTenantGuardRace(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = str(Path(self._tmp.name) / "race.db")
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

    def _json_owner(self, ticket_id: str) -> str | None:
        with self._jlock:
            row = self.json_tickets.get(ticket_id)
            return row.get("tenant_id") if row else None

    def _json_get(self, tid: str, ticket_id: str) -> dict[str, Any] | None:
        with self._jlock:
            row = self.json_tickets.get(ticket_id)
            return dict(row) if row and row.get("tenant_id") == tid else None

    def _json_list(self, tid: str, *, limit: int = 50, offset: int = 0, **kw: Any) -> list[dict[str, Any]]:
        with self._jlock:
            rows = [dict(r) for r in self.json_tickets.values() if r.get("tenant_id") == tid]
        return rows[offset: offset + limit]

    def _index(self) -> HotReadIndex:
        adapter = DualWriteAdapter(json_writer=self._json_write, sqlite_path=self.db_path,
                                   enabled=True, json_owner_reader=self._json_owner)
        return HotReadIndex(
            sqlite_path=self.db_path, enabled=True, dual_write_enabled=True,
            dual_write_adapter=adapter, json_ticket_reader=self._json_get,
            json_tickets_lister=self._json_list, json_usage_lister=lambda tid, **kw: [],
            json_ticket_owner=self._json_owner,
        )

    def _sqlite_owner(self, ticket_id: str) -> str | None:
        if not Path(self.db_path).is_file():
            return None
        con = sqlite3.connect(self.db_path, timeout=5.0)
        try:
            try:
                row = con.execute("SELECT tenant_id FROM tickets WHERE ticket_id=?", (ticket_id,)).fetchone()
            except sqlite3.Error:
                row = None
        finally:
            con.close()
        return str(row[0]) if row else None

    def test_concurrent_two_tenants_same_ticket_id(self) -> None:
        """并发竞态：守卫下沉到 BEGIN IMMEDIATE 内后，败者不写 JSON、json_written 如实为 False。"""
        idx = self._index()
        try:
            for r in range(25):
                tid_id = f"TK-RACE-{r:03d}"
                barrier = threading.Barrier(2)
                results: dict[str, Any] = {}

                def worker(tenant: str, ts: str) -> None:
                    rec = _ticket(tenant, tid_id, state="open", ts=ts, note=f"{tenant}-{r}")
                    barrier.wait()
                    results[tenant] = idx.write_ticket(rec)

                threads = [
                    threading.Thread(target=worker, args=("tA", "2026-12-27T10:00:00+08:00")),
                    threading.Thread(target=worker, args=("tB", "2026-12-27T10:00:05+08:00")),
                ]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()

                wa, wb = results["tA"], results["tB"]
                self.assertEqual(int(wa.written) + int(wb.written), 1, (r, wa, wb))
                winner = "tA" if wa.written else "tB"
                loser = "tB" if winner == "tA" else "tA"
                loser_w = results[loser]
                self.assertTrue(loser_w.conflict, (r, loser_w))
                self.assertFalse(loser_w.written, (r, loser_w))
                self.assertFalse(loser_w.json_written, (r, loser_w))
                self.assertFalse(loser_w.sqlite_written, (r, loser_w))
                self.assertIn("tenant conflict", loser_w.detail)

                # 原租户（胜者）的 JSON 与 SQLite payload 均未被覆盖
                with self._jlock:
                    stored = dict(self.json_tickets[tid_id])
                self.assertEqual(stored["tenant_id"], winner, r)
                self.assertEqual(stored["extra_note"], f"{winner}-{r}", r)
                self.assertEqual(self._sqlite_owner(tid_id), winner, r)
                got = idx.get_ticket(winner, tid_id)
                self.assertEqual(got.source, "sqlite")
                self.assertEqual(got.data["tenant_id"], winner)
                self.assertEqual(got.data["extra_note"], f"{winner}-{r}")
                self.assertIsNone(idx.get_ticket(loser, tid_id).data)
        finally:
            idx.close()

    def test_json_only_legacy_record_cannot_be_taken_over(self) -> None:
        """JSON-only 存量：SQLite 为空、JSON 已有 tA 同 ID 时，tB 写入与 warm 均被拒。"""
        legacy = _ticket("tA", "TK-LEGACY-001", state="open", note="tA-legacy")
        self._json_write("tickets", legacy)
        self.assertFalse(Path(self.db_path).exists())
        idx = self._index()
        try:
            takeover = _ticket("tB", "TK-LEGACY-001", state="closed",
                               ts="2026-12-27T11:00:00+08:00", note="tB-takeover")
            w = idx.write_ticket(takeover)
            self.assertTrue(w.conflict, w)
            self.assertFalse(w.written)
            self.assertFalse(w.json_written)
            self.assertFalse(w.sqlite_written)
            self.assertIn("tenant conflict", w.detail)
            with self._jlock:
                stored = dict(self.json_tickets["TK-LEGACY-001"])
            self.assertEqual(stored["tenant_id"], "tA")
            self.assertEqual(stored["extra_note"], "tA-legacy")
            self.assertIn(self._sqlite_owner("TK-LEGACY-001"), (None, "tA"))

            # 迁移（warm）路径同样按 JSON 归属拦截
            with self.assertRaises(TenantConflictError):
                idx.warm_tickets("tB", [takeover])
            self.assertIn(self._sqlite_owner("TK-LEGACY-001"), (None, "tA"))

            # 原租户 tA 自己写入不受影响
            own = dict(legacy, state="review", updated_at="2026-12-27T12:00:00+08:00")
            w_own = idx.write_ticket(own)
            self.assertTrue(w_own.written, w_own)
            self.assertTrue(w_own.json_written)
            self.assertTrue(w_own.sqlite_written)
            self.assertEqual(idx.get_ticket("tA", "TK-LEGACY-001").data["state"], "review")
        finally:
            idx.close()

    def test_json_only_guard_without_adapter(self) -> None:
        """无 adapter（JSON-only 开关关闭双写）时同样按 JSON 归属拦截他租户接管。"""
        legacy = _ticket("tA", "TK-LEGACY-002", note="tA-legacy")
        self._json_write("tickets", legacy)
        idx = HotReadIndex(
            sqlite_path=self.db_path, enabled=True, dual_write_enabled=False,
            json_writer=self._json_write, json_ticket_reader=self._json_get,
            json_tickets_lister=self._json_list, json_usage_lister=lambda tid, **kw: [],
            json_ticket_owner=self._json_owner,
        )
        try:
            w = idx.write_ticket(_ticket("tB", "TK-LEGACY-002", state="closed", note="tB"))
            self.assertTrue(w.conflict, w)
            self.assertFalse(w.written)
            self.assertFalse(w.json_written)
            self.assertEqual(self._json_owner("TK-LEGACY-002"), "tA")
            self.assertEqual(self.json_tickets["TK-LEGACY-002"]["extra_note"], "tA-legacy")
        finally:
            idx.close()


if __name__ == "__main__":
    unittest.main()
