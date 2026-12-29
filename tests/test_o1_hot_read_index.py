#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests, muse-6 adversarial cases 1/4/9, and P95 latency benchmark for HotReadIndex."""
from __future__ import annotations

import ast
import json
import multiprocessing
import os
import re
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.storage_tenant import canonical_schema_guards as guards
from plugins.storage_tenant.dual_write_adapter import DualWriteAdapter
from plugins.storage_tenant.hot_read_index import (
    HOT_READ_SWITCH_ENV,
    HotReadIndex,
    SnapshotConflictError,
    hot_read_enabled,
    safe_append_audit,
)


def _make_ticket(tid: str, idx: int, *, state: str = "open", assignee: str = "agent_a",
                 reviewer: str = "rev_a", priority: str = "normal", ts: str = "2026-12-27T10:00:00+08:00") -> dict[str, Any]:
    return {
        "ticket_id": f"TK-{tid}-{idx:04d}",
        "tenant_id": tid,
        "assignee": assignee,
        "reviewer": reviewer,
        "state": state,
        "priority": priority,
        "ticket_ref": f"#REF-{idx}",
        "doc_id": f"doc_{idx:04d}",
        "title": f"Sample task {idx}",
        "extra_note": f"payload-{idx}",
        "created_at": ts,
        "updated_at": ts,
    }


def _make_usage(tid: str, idx: int, *, day: str = "2026-12-27", agent: str = "agent_a",
                tool: str = "read_file", dur: float = 12.5, tok: int = 120) -> dict[str, Any]:
    return {
        "tenant_id": tid,
        "event_id": f"evt-{tid}-{idx:05d}",
        "agent": agent,
        "day_str": day,
        "tool_name": tool,
        "duration_ms": dur,
        "tokens_est": tok,
        "recorded_at": f"{day}T10:00:00+08:00",
    }


def _proc_init_schema(db_path: str, q: multiprocessing.Queue) -> None:
    idx = HotReadIndex(sqlite_path=db_path, enabled=True, dual_write_enabled=True)
    try:
        idx.ensure_schema()
        idx.write_ticket(_make_ticket("tenant_mp", os.getpid()))
        q.put(("ok", os.getpid()))
    except Exception as exc:  # pragma: no cover
        q.put(("err", f"{type(exc).__name__}: {exc}"))
    finally:
        idx.close()


def _pct(samples: list[float], p: float) -> float:
    s = sorted(samples)
    k = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return s[k]


class TestHotReadIndex(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.db_path = str(Path(self._tmp.name) / "truemem_o1.db")
        self.json_tickets: dict[str, dict[str, Any]] = {}
        self.json_usage: list[dict[str, Any]] = []
        self._jlock = threading.Lock()

    def tearDown(self) -> None:
        import gc
        gc.collect()
        self._tmp.cleanup()

    def _json_write(self, kind: str, rec: dict[str, Any]) -> None:
        with self._jlock:
            if kind == "tickets":
                self.json_tickets[rec["ticket_id"]] = dict(rec)
            elif kind == "usage_events":
                self.json_usage.append(dict(rec))

    def _json_get_ticket(self, tid: str, ticket_id: str) -> dict[str, Any] | None:
        with self._jlock:
            row = self.json_tickets.get(ticket_id)
            return dict(row) if row and row.get("tenant_id") == tid else None

    def _json_list_tickets(self, tid: str, *, assignee: str | None = None, reviewer: str | None = None,
                           state: str | None = None, priority: str | None = None,
                           limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        with self._jlock:
            rows = [dict(r) for r in self.json_tickets.values() if r.get("tenant_id") == tid]
        if assignee is not None:
            rows = [r for r in rows if r.get("assignee") == assignee]
        if reviewer is not None:
            rows = [r for r in rows if r.get("reviewer") == reviewer]
        if state is not None:
            rows = [r for r in rows if r.get("state") == state]
        if priority is not None:
            rows = [r for r in rows if r.get("priority") == priority]
        rows.sort(key=lambda r: r.get("updated_at", ""), reverse=True)
        return rows[offset: offset + limit]

    def _json_list_usage(self, tid: str, *, day_str: str | None = None, agent: str | None = None,
                         tool_name: str | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        with self._jlock:
            rows = [dict(r) for r in self.json_usage if r.get("tenant_id") == tid]
        if day_str is not None:
            rows = [r for r in rows if r.get("day_str") == day_str]
        if agent is not None:
            rows = [r for r in rows if r.get("agent") == agent]
        if tool_name is not None:
            rows = [r for r in rows if r.get("tool_name") == tool_name]
        rows.reverse()
        return rows[offset: offset + limit]

    def _make_index(self, *, enabled: bool = True, dw: bool = True,
                    with_adapter: bool = False, **kw: Any) -> HotReadIndex:
        adapter = DualWriteAdapter(json_writer=self._json_write, sqlite_path=self.db_path, enabled=dw) if with_adapter else None
        return HotReadIndex(
            sqlite_path=self.db_path,
            enabled=enabled,
            dual_write_enabled=None if with_adapter else dw,
            dual_write_adapter=adapter,
            json_writer=None if with_adapter else self._json_write,
            json_ticket_reader=self._json_get_ticket,
            json_tickets_lister=self._json_list_tickets,
            json_usage_lister=self._json_list_usage,
            **kw,
        )

    def test_switch_rollback_and_fallbacks(self) -> None:
        self.assertFalse(hot_read_enabled({}))
        self.assertTrue(hot_read_enabled({HOT_READ_SWITCH_ENV: "1"}))
        self.assertFalse(hot_read_enabled({HOT_READ_SWITCH_ENV: "0"}))

        # Switch off -> JSON only write and JSON fallback read
        off = self._make_index(enabled=False, dw=False)
        try:
            t1 = _make_ticket("tA", 1)
            wr = off.write_ticket(t1)
            self.assertTrue(wr.json_written)
            self.assertFalse(wr.sqlite_written)
            self.assertFalse(Path(self.db_path).exists())
            rr = off.get_ticket("tA", t1["ticket_id"])
            self.assertEqual(rr.source, "json_fallback")
            self.assertEqual(rr.fallback_reason, "switch_off")
            self.assertEqual(rr.data["ticket_id"], t1["ticket_id"])
        finally:
            off.close()

        # Switch on, missing SQLite DB -> graceful fallback
        miss = self._make_index(enabled=True, dw=True)
        try:
            rr = miss.get_ticket("tA", "TK-tA-0001")
            self.assertEqual(rr.source, "json_fallback")
            self.assertEqual(rr.fallback_reason, "sqlite_missing")
        finally:
            miss.close()

        # Simulated SQLite error (drop table) -> graceful fallback
        idx = self._make_index(enabled=True, dw=True)
        try:
            idx.write_ticket(_make_ticket("tA", 2))
            con = sqlite3.connect(self.db_path)
            con.execute("DROP TABLE tickets")
            con.commit()
            con.close()
            rr = idx.list_tickets("tA")
            self.assertEqual(rr.source, "json_fallback")
            self.assertTrue(rr.fallback_reason.startswith("sqlite_error:"))
            metrics = idx.snapshot_metrics()
            self.assertGreaterEqual(metrics["read_errors"], 1)
        finally:
            idx.close()

    def test_dual_write_adapter_compat_and_metadata_only(self) -> None:
        # 1. DualWriteAdapter writes 11-column row without ticket_payloads
        dw = DualWriteAdapter(json_writer=self._json_write, sqlite_path=self.db_path, enabled=True)
        t_old = _make_ticket("t1", 10, state="open", ts="2026-12-27T09:00:00+08:00")
        dw.write_ticket(t_old)

        # Verify column count unchanged (11 positional cols)
        con = sqlite3.connect(self.db_path)
        cols = [r[1] for r in con.execute("PRAGMA table_info(tickets)").fetchall()]
        con.close()
        self.assertEqual(len(cols), 11)

        idx = self._make_index(enabled=True, dw=True, with_adapter=True)
        try:
            idx.ensure_schema()
            rr = idx.get_ticket("t1", t_old["ticket_id"])
            self.assertEqual(rr.source, "sqlite")
            self.assertEqual(rr.fallback_reason, "metadata_only")
            self.assertEqual(rr.data["state"], "open")

            # 2. Newer write via HotReadIndex+DualWriteAdapter populates full payload
            t_new = _make_ticket("t1", 10, state="review", ts="2026-12-27T10:00:00+08:00")
            wr = idx.write_ticket(t_new)
            self.assertTrue(wr.sqlite_written)
            self.assertEqual(idx.get_ticket("t1", t_new["ticket_id"]).data["extra_note"], "payload-10")

            # 3. Stale update ignored cleanly
            t_stale = _make_ticket("t1", 10, state="closed", ts="2026-12-27T08:00:00+08:00")
            wr_stale = idx.write_ticket(t_stale)
            self.assertFalse(wr_stale.sqlite_written)
            self.assertTrue(wr_stale.duplicate)
            self.assertEqual(idx.get_ticket("t1", t_new["ticket_id"]).data["state"], "review")

            # 4. Warm tickets + tenant isolation + empty tenant rejection
            idx.warm_tickets("t1", [_make_ticket("t1", 11, state="open"), _make_ticket("t2", 99, state="open")])
            self.assertIsNone(idx.get_ticket("t1", "TK-t2-0099").data)
            with self.assertRaises(ValueError):
                idx.get_ticket("", "TK-t1-0010")

            # 5. fallback_on_miss returns JSON row when index lacks record
            self._json_write("tickets", _make_ticket("t1", 77, state="open"))
            rr_miss = idx.get_ticket("t1", "TK-t1-0077", fallback_on_miss=True)
            self.assertEqual(rr_miss.source, "json_fallback")
            self.assertEqual(rr_miss.fallback_reason, "index_miss")
            self.assertEqual(rr_miss.data["ticket_id"], "TK-t1-0077")
        finally:
            idx.close()

    def test_usage_events_case1_and_append_only(self) -> None:
        idx = self._make_index(enabled=True, dw=True)
        try:
            u1 = _make_usage("t1", 1, dur=10.5, tok=100)
            w1 = idx.record_usage_event(u1)
            self.assertTrue(w1.sqlite_written)
            self.assertGreater(w1.entry_id, 0)

            # Case 1: duplicate (tenant_id, event_id) returns deduplicated=True + existing entry_id (never silent 0)
            w2 = idx.record_usage_event(u1)
            self.assertFalse(w2.sqlite_written)
            self.assertTrue(w2.duplicate)
            self.assertTrue(w2.deduplicated)
            self.assertEqual(w2.entry_id, w1.entry_id)

            # Bool rejected
            bad = dict(u1, event_id="evt-bad", duration_ms=True)
            with self.assertRaises(ValueError):
                idx.record_usage_event(bad)

            # Summary and listing match
            idx.record_usage_event(_make_usage("t1", 2, dur=19.5, tok=200))
            idx.record_usage_event(_make_usage("t2", 1, dur=99.0, tok=999))
            sm = idx.summarize_usage_events("t1", day_str="2026-12-27")
            self.assertEqual(sm.source, "sqlite")
            self.assertEqual(sm.data, {"tenant_id": "t1", "calls": 2, "total_ms": 30.0, "total_tokens": 300})
            self.assertEqual(len(idx.list_usage_events("t1").data), 2)

            # Append-only trigger enforced
            con = sqlite3.connect(self.db_path)
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("UPDATE usage_events SET tokens_est=0")
            with self.assertRaises(sqlite3.IntegrityError):
                con.execute("DELETE FROM usage_events")
            con.close()
        finally:
            idx.close()

    def test_read_timeout_fallback(self) -> None:
        idx = self._make_index(enabled=True, dw=True, read_timeout_ms=1)
        try:
            idx.ensure_schema()
            self._json_write("tickets", _make_ticket("t_to", 1))
            # Use recursive CTE query via _run_ro to reliably trigger progress handler timeout
            def slow_query(con: sqlite3.Connection) -> int:
                return con.execute(
                    "WITH RECURSIVE cnt(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM cnt WHERE x<20000000) "
                    "SELECT MAX(x) FROM cnt"
                ).fetchone()[0]
            rr = idx._run_ro(slow_query, lambda: "fallback_ok")
            self.assertEqual(rr.source, "json_fallback")
            self.assertEqual(rr.fallback_reason, "read_timeout")
            self.assertEqual(rr.data, "fallback_ok")
        finally:
            idx.close()

    def test_muse6_case1_and_case4_audit_chain(self) -> None:
        audit_db = str(Path(self._tmp.name) / "audit_canon.db")
        c1 = guards.connect(audit_db)
        c1.execute("PRAGMA journal_mode=WAL")
        c1.execute("PRAGMA busy_timeout=1234")
        c2 = sqlite3.connect(audit_db, timeout=5.0, isolation_level=None)
        try:
            # Case 1: same-second duplicate event -> deduplicated=True with original entry_id
            eid1, dedup1 = safe_append_audit(c1, "t1", "bot_a", "write", "hash_same_sec_1", "2026-12-27T12:00:00+08:00")
            self.assertGreater(eid1, 0)
            self.assertFalse(dedup1)
            self.assertEqual(int(c1.execute("PRAGMA busy_timeout").fetchone()[0]), 1234)

            eid1_dup, dedup1_dup = safe_append_audit(c1, "t1", "bot_a", "write", "hash_same_sec_1", "2026-12-27T12:00:00+08:00")
            self.assertTrue(dedup1_dup)
            self.assertEqual(eid1_dup, eid1)

            # Distinct event in same second writes a new row
            eid2, dedup2 = safe_append_audit(c1, "t1", "bot_a", "write", "hash_same_sec_2", "2026-12-27T12:00:00+08:00")
            self.assertFalse(dedup2)
            self.assertGreater(eid2, eid1)

            # Case 4: deferred BEGIN read snapshot conflict -> fast-fail SnapshotConflictError
            c1.execute("BEGIN")
            _ = c1.execute("SELECT COUNT(*) FROM audit_log").fetchone()
            eid3, _ = safe_append_audit(c2, "t1", "bot_b", "write", "hash_other_conn_3", "2026-12-27T12:00:01+08:00")
            self.assertGreater(eid3, eid2)

            with self.assertRaises(SnapshotConflictError):
                safe_append_audit(c1, "t1", "bot_a", "write", "hash_after_conflict_4", "2026-12-27T12:00:01+08:00")

            # Caller rolls back and reopens BEGIN IMMEDIATE -> succeeds cleanly
            c1.execute("ROLLBACK")
            c1.execute("BEGIN IMMEDIATE")
            eid4, dedup4 = safe_append_audit(c1, "t1", "bot_a", "write", "hash_after_conflict_4", "2026-12-27T12:00:01+08:00")
            c1.execute("COMMIT")
            self.assertFalse(dedup4)
            self.assertGreater(eid4, eid3)
            self.assertEqual(int(c1.execute("PRAGMA busy_timeout").fetchone()[0]), 1234)
        finally:
            c1.close()
            c2.close()

    def test_muse6_case9_long_reader_wal_pressure_and_checkpoint(self) -> None:
        idx = self._make_index(enabled=True, dw=True, wal_warn_bytes=64 * 1024)
        try:
            idx.ensure_schema()
            idx.record_usage_event(_make_usage("t_wal", 0))

            # Hold a long read snapshot open while writing 5000 rows
            reader = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
            reader.execute("BEGIN")
            _ = reader.execute("SELECT COUNT(*) FROM usage_events").fetchone()

            writer = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
            writer.execute("BEGIN IMMEDIATE")
            writer.executemany(
                "INSERT INTO usage_events(tenant_id,event_id,agent,day_str,tool_name,duration_ms,tokens_est,recorded_at) VALUES(?,?,?,?,?,?,?,?)",
                [("t_wal", f"bulk-{i:05d}", "bot_w", "2026-12-27", "exec", 1.5, 10, "2026-12-27T12:00:00+08:00") for i in range(1, 5001)],
            )
            writer.execute("COMMIT")
            writer.close()

            st_before = idx.wal_status()
            self.assertTrue(st_before.warning, f"expected WAL warning above 64KB, got {st_before.wal_bytes}")
            self.assertGreater(st_before.wal_bytes, 64 * 1024)

            # Close long reader and run PASSIVE checkpoint
            # Keep HotReadIndex's RO connection open first so closing `reader` doesn't trigger last-conn auto-checkpoint
            self.assertEqual(idx.summarize_usage_events("t_wal").source, "sqlite")
            reader.execute("COMMIT")
            reader.close()
            st_mid = idx.wal_status()
            self.assertGreater(st_mid.wal_bytes, 64 * 1024)
            st_after = idx.checkpoint_wal("PASSIVE")
            self.assertEqual(st_after.checkpoint_busy, 0)
            self.assertGreater(st_after.checkpoint_log, 0)
            self.assertEqual(st_after.checkpoint_done, st_after.checkpoint_log)
            self.assertEqual(idx.summarize_usage_events("t_wal").data["calls"], 5001)
        finally:
            idx.close()

    def test_concurrent_threads_and_multiprocess_init(self) -> None:
        idx = self._make_index(enabled=True, dw=True)
        errors: list[Exception] = []
        stop = threading.Event()
        try:
            idx.warm_tickets("tc", [_make_ticket("tc", i) for i in range(50)])

            def writer(wid: int) -> None:
                try:
                    for i in range(40):
                        idx.write_ticket(_make_ticket("tc", 100 + wid * 100 + i))
                        idx.record_usage_event(_make_usage("tc", wid * 100 + i))
                except Exception as exc:
                    errors.append(exc)

            def reader() -> None:
                try:
                    while not stop.is_set():
                        self.assertEqual(idx.list_tickets("tc", limit=20).source, "sqlite")
                        self.assertEqual(idx.summarize_usage_events("tc").source, "sqlite")
                except Exception as exc:
                    errors.append(exc)

            readers = [threading.Thread(target=reader) for _ in range(4)]
            writers = [threading.Thread(target=writer, args=(w,)) for w in range(2)]
            for th in readers + writers:
                th.start()
            for th in writers:
                th.join()
            stop.set()
            for th in readers:
                th.join()
            self.assertEqual(errors, [])
            self.assertEqual(idx.summarize_usage_events("tc").data["calls"], 80)
        finally:
            idx.close()

        # Multi-process concurrent first-start schema init
        mp_db = str(Path(self._tmp.name) / "mp_init.db")
        q: multiprocessing.Queue = multiprocessing.Queue()
        procs = [multiprocessing.Process(target=_proc_init_schema, args=(mp_db, q)) for _ in range(4)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=15)
        results = [q.get(timeout=5) for _ in procs]
        self.assertTrue(all(r[0] == "ok" for r in results), results)

    def test_boundaries_and_zero_hardcoding(self) -> None:
        target = ROOT / "plugins" / "storage_tenant" / "hot_read_index.py"
        src = target.read_text(encoding="utf-8")
        lines = src.splitlines()
        self.assertLessEqual(len(lines), 350, f"hot_read_index.py has {len(lines)} lines (>350)")

        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                self.assertFalse(node.module.startswith("apps"), node.module)
                if node.module.startswith("plugins."):
                    self.assertTrue(node.module.startswith("plugins.storage_tenant"), node.module)
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertFalse(alias.name.startswith("apps"), alias.name)
                    if alias.name.startswith("plugins."):
                        self.assertTrue(alias.name.startswith("plugins.storage_tenant"), alias.name)

        # No hardcoded secrets, personal emails, or absolute home paths
        self.assertIsNone(re.search(r"sk-[A-Za-z0-9]{16,}", src))
        self.assertIsNone(re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", src))
        self.assertIsNone(re.search(r"/home/|/Users/|C:\\", src))


def run_benchmark() -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmp:
        db = str(Path(tmp) / "bench.db")
        j_tickets: dict[str, dict[str, Any]] = {}
        j_usage: list[dict[str, Any]] = []

        def jw(kind: str, rec: dict[str, Any]) -> None:
            if kind == "tickets":
                j_tickets[rec["ticket_id"]] = dict(rec)
            else:
                j_usage.append(dict(rec))

        def j_get(tid: str, tk: str) -> dict[str, Any] | None:
            r = j_tickets.get(tk)
            return dict(r) if r and r.get("tenant_id") == tid else None

        def j_lt(tid: str, *, assignee: str | None = None, reviewer: str | None = None,
                 state: str | None = None, priority: str | None = None, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
            rows = [r for r in j_tickets.values() if r["tenant_id"] == tid and (assignee is None or r["assignee"] == assignee) and (state is None or r["state"] == state)]
            rows.sort(key=lambda r: r["updated_at"], reverse=True)
            return rows[offset: offset + limit]

        def j_lu(tid: str, *, day_str: str | None = None, agent: str | None = None,
                 tool_name: str | None = None, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
            rows = [r for r in j_usage if r["tenant_id"] == tid and (day_str is None or r["day_str"] == day_str) and (agent is None or r["agent"] == agent)]
            return rows[::-1][offset: offset + limit]

        idx = HotReadIndex(sqlite_path=db, enabled=True, dual_write_enabled=True, json_writer=jw,
                           json_ticket_reader=j_get, json_tickets_lister=j_lt, json_usage_lister=j_lu)
        try:
            tickets = [_make_ticket(f"t{i % 3}", i, state=["open", "in_progress", "review", "done"][i % 4],
                                    assignee=f"ag_{i % 8}", ts=f"2026-12-27T{i % 24:02d}:{i % 60:02d}:00+08:00")
                       for i in range(1200)]
            for t in tickets:
                jw("tickets", t)
            idx.warm_tickets("t0", tickets)
            idx.warm_tickets("t1", tickets)
            idx.warm_tickets("t2", tickets)

            idx.ensure_schema()
            con = sqlite3.connect(db, isolation_level=None)
            con.execute("BEGIN IMMEDIATE")
            rows_u = []
            for i in range(5000):
                u = _make_usage(f"t{i % 3}", i, day=f"2026-12-{20 + (i % 8):02d}", agent=f"ag_{i % 10}", dur=float((i % 50) + 1), tok=100 + (i % 400))
                j_usage.append(u)
                rows_u.append((u["tenant_id"], u["event_id"], u["agent"], u["day_str"], u["tool_name"], u["duration_ms"], u["tokens_est"], u["recorded_at"]))
            con.executemany("INSERT INTO usage_events(tenant_id,event_id,agent,day_str,tool_name,duration_ms,tokens_est,recorded_at) VALUES(?,?,?,?,?,?,?,?)", rows_u)
            con.execute("COMMIT")
            con.close()

            n = 200
            report: dict[str, Any] = {"dataset": {"tickets": 1200, "usage_events": 5000, "iterations": n}, "queries": {}}
            bench_cases = [
                ("get_ticket", lambda: idx.get_ticket("t0", "TK-t0-0600"), lambda: j_get("t0", "TK-t0-0600")),
                ("list_tickets", lambda: idx.list_tickets("t0", assignee="ag_0", state="open", limit=30), lambda: j_lt("t0", assignee="ag_0", state="open", limit=30)),
                ("count_tickets_by_state", lambda: idx.count_tickets_by_state("t0"), lambda: {}),
                ("list_usage_events", lambda: idx.list_usage_events("t1", day_str="2026-12-25", agent="ag_1", limit=50), lambda: j_lu("t1", day_str="2026-12-25", agent="ag_1", limit=50)),
                ("summarize_usage_events", lambda: idx.summarize_usage_events("t1", day_str="2026-12-25"), lambda: j_lu("t1", day_str="2026-12-25", limit=100000)),
            ]
            for name, fn_sql, fn_json in bench_cases:
                fn_sql()  # warmup
                sql_ms = []
                for _ in range(n):
                    t0 = time.perf_counter(); fn_sql(); sql_ms.append((time.perf_counter() - t0) * 1000)
                js_ms = []
                if name != "count_tickets_by_state":
                    for _ in range(n):
                        t0 = time.perf_counter(); fn_json(); js_ms.append((time.perf_counter() - t0) * 1000)
                else:
                    for _ in range(n):
                        t0 = time.perf_counter()
                        out: dict[str, int] = {}
                        for r in j_tickets.values():
                            if r["tenant_id"] == "t0":
                                out[r["state"]] = out.get(r["state"], 0) + 1
                        js_ms.append((time.perf_counter() - t0) * 1000)
                report["queries"][name] = {
                    "sqlite_p50_ms": round(_pct(sql_ms, 50), 4),
                    "sqlite_p95_ms": round(_pct(sql_ms, 95), 4),
                    "sqlite_p99_ms": round(_pct(sql_ms, 99), 4),
                    "sqlite_mean_ms": round(statistics.mean(sql_ms), 4),
                    "json_scan_p50_ms": round(_pct(js_ms, 50), 4),
                    "json_scan_p95_ms": round(_pct(js_ms, 95), 4),
                    "pass_p95_lt_50ms": _pct(sql_ms, 95) < 50.0,
                }
            return report
        finally:
            idx.close()


if __name__ == "__main__":
    if "--bench" in sys.argv:
        rep = run_benchmark()
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        assert all(v["pass_p95_lt_50ms"] for v in rep["queries"].values()), rep
    else:
        unittest.main()
