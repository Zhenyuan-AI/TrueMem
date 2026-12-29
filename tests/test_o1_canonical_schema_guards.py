#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for O1 canonical_schema_guards.py."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import threading
import unittest

from plugins.storage_tenant.canonical_schema_guards import (
    AuditAppendError,
    append_audit,
    connect,
)

LEDGER = (
    "INSERT INTO usage_ledger(tenant_id,member_id,meter,delta,"
    "balance_after,idem_key,request_hash,created_at)"
    " VALUES(?,?,?,?,?,?,?,?)"
)
AUDIT = (
    "INSERT INTO audit_log(tenant_id,actor,action,prev_hash,"
    "entry_hash,created_at) VALUES(?,?,?,?,?,?)"
)
EVENT = (
    "INSERT INTO usage_events(tenant_id,event_id,agent,day_str,"
    "tool_name,recorded_at) VALUES(?,?,?,?,?,?)"
)
TS = "2026-12-27T12:00:00+08:00"


class TestO1CanonicalSchemaGuards(unittest.TestCase):
    def setUp(self) -> None:
        self.c = connect()

    def tearDown(self) -> None:
        self.c.close()

    def post(
        self,
        delta=100,
        bal=100,
        meter="credit_minor",
        idem="k1",
        rh="h1",
        tenant="t1",
        member="m1",
    ) -> None:
        self.c.execute(LEDGER, (tenant, member, meter, delta, bal, idem, rh, TS))

    def test_positive_posting(self) -> None:
        self.post()
        self.post(-40, 60, idem="k2", rh="h2")
        self.assertEqual(self.c.execute("SELECT count(*) FROM usage_ledger").fetchone()[0], 2)

    def test_float_and_meter_guards(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            self.post(delta=1.5, bal=1.5)
        with self.assertRaises(sqlite3.IntegrityError):
            self.post(delta=1, bal=1.5)
        self.c.execute("UPDATE usage_meters SET active=0 WHERE meter='credit_minor'")
        with self.assertRaises(sqlite3.IntegrityError):
            self.post()
        with self.assertRaises(sqlite3.IntegrityError):
            self.post(meter="no_such_meter")

    def test_audit_chain_and_append_only(self) -> None:
        self.post()
        self.c.execute(EVENT, ("t1", "e1", "agent-o1", "2026-12-27", "tool", TS))
        self.c.execute(AUDIT, ("t1", "a", "x", "", "hash1", TS))
        self.c.execute(AUDIT, ("t1", "a", "y", "hash1", "hash2", TS))
        with self.assertRaises(sqlite3.IntegrityError):
            self.c.execute(AUDIT, ("t1", "a", "z", "BOGUS", "hash3", TS))
        for sql in (
            "UPDATE usage_ledger SET delta=1",
            "DELETE FROM usage_ledger",
            "UPDATE usage_events SET agent='x'",
            "DELETE FROM usage_events",
            "UPDATE audit_log SET actor='x'",
            "DELETE FROM audit_log",
        ):
            with self.assertRaises(sqlite3.IntegrityError):
                self.c.execute(sql)

    def test_unicode_blank_hashes_rejected(self) -> None:
        blanks = [
            "", " ", "\t", "\n", "\u3000", "\u00a0", "\u2003", "\u202f",
            "\u1680", "\u200b", "\ufeff", "\u0085", "\u2028", "\u2029", " h1", "h1\ufeff",
        ]
        for i, rh in enumerate(blanks):
            with self.assertRaises(sqlite3.IntegrityError, msg=repr(rh)):
                self.post(idem=f"kb{i}", rh=rh)
            with self.assertRaises(sqlite3.IntegrityError, msg=repr(rh)):
                self.c.execute(AUDIT, (f"tb{i}", "a", "x", "", rh, TS))
        self.post(idem="kok", rh="9f86d081884c7d659a2feaa0c55ad015")
        append_audit(self.c, "t1", "a", "x", "hash-ok", TS)

    def test_append_audit_savepoint_and_concurrency(self) -> None:
        self.c.execute("BEGIN")
        self.c.execute(EVENT, ("t1", "e1", "agent-o1", "2026-12-27", "tool", TS))
        with self.assertRaises(sqlite3.IntegrityError):
            append_audit(self.c, "t1", "a", "x", "  ", TS)
        self.assertTrue(self.c.in_transaction)
        append_audit(self.c, "t1", "a", "x", "hash1", TS)
        self.c.execute("COMMIT")
        self.assertEqual(self.c.execute("SELECT count(*) FROM usage_events").fetchone()[0], 1)
        self.assertEqual(self.c.execute("SELECT count(*) FROM audit_log").fetchone()[0], 1)

        fd, path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        try:
            connect(path).close()
            barrier = threading.Barrier(2)
            errors: list[Exception] = []

            def worker(eh: str) -> None:
                con = sqlite3.connect(path, timeout=5.0, isolation_level=None)
                try:
                    barrier.wait(timeout=5)
                    append_audit(con, "t1", "a", "x", eh, TS)
                except Exception as exc:
                    errors.append(exc)
                finally:
                    con.close()

            threads = [threading.Thread(target=worker, args=(f"hash{i}",)) for i in (1, 2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertEqual(errors, [])
            con = sqlite3.connect(path)
            rows = con.execute("SELECT prev_hash, entry_hash FROM audit_log ORDER BY entry_id").fetchall()
            con.close()
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0][0], "")
            self.assertEqual(rows[1][0], rows[0][1])

            holder = sqlite3.connect(path, timeout=5.0, isolation_level=None)
            holder.execute("BEGIN IMMEDIATE")
            con2 = sqlite3.connect(path, timeout=0.1, isolation_level=None)
            with self.assertRaises(AuditAppendError):
                append_audit(con2, "t1", "a", "x", "hash3", TS, max_retries=1, busy_timeout_ms=100)
            con2.close()
            holder.execute("ROLLBACK")
            holder.close()
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
