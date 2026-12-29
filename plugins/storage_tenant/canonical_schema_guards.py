#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O1 canonical SQLite schema guards for usage_meters, usage_ledger, usage_events, and audit_log.

Guards enforced:
 1. typeof(delta/balance_after)='integer' CHECK (no float postings).
 2. Posting requires usage_meters.active=1 (trigger).
 3. audit_log prev_hash must equal same-tenant previous entry_hash ('' for first row).
 4. Append-only triggers instantiated per table (3 tables x UPDATE/DELETE).
 5. request_hash and entry_hash reject empty or Unicode leading/trailing whitespace.
 6. audit_log UNIQUE(tenant_id, prev_hash) backstop plus append_audit() retry loop.
 7. append_audit() inside a caller transaction uses SAVEPOINT so failures roll back
    only the savepoint without discarding caller rows.
"""

from __future__ import annotations

import sqlite3

DDL = """
CREATE TABLE usage_meters(
 meter TEXT PRIMARY KEY, unit_name TEXT NOT NULL,
 unit_scale INTEGER NOT NULL CHECK(unit_scale>0),
 active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
 note TEXT NOT NULL DEFAULT '');
CREATE TABLE usage_ledger(
 entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
 tenant_id TEXT NOT NULL, member_id TEXT NOT NULL DEFAULT '',
 meter TEXT NOT NULL REFERENCES usage_meters(meter),
 delta INTEGER NOT NULL CHECK(delta<>0) CHECK(typeof(delta)='integer'),
 balance_after INTEGER NOT NULL CHECK(balance_after>=0)
   CHECK(typeof(balance_after)='integer'),
 idem_key TEXT NOT NULL,
 request_hash TEXT NOT NULL CHECK(length(request_hash)>0)
   CHECK(request_hash=trim(request_hash,char(32)||char(9)||char(10)||char(13)||char(11)||char(12)||char(133)||char(160)||char(5760)||char(8192)||char(8193)||char(8194)||char(8195)||char(8196)||char(8197)||char(8198)||char(8199)||char(8200)||char(8201)||char(8202)||char(8203)||char(8232)||char(8233)||char(8239)||char(8287)||char(12288)||char(65279))),
 reversal_of INTEGER REFERENCES usage_ledger(entry_id),
 reason TEXT, created_at TEXT NOT NULL,
 UNIQUE(tenant_id,member_id,meter,idem_key));
CREATE UNIQUE INDEX ux_usage_ledger_reversal_once
 ON usage_ledger(reversal_of) WHERE reversal_of IS NOT NULL;
CREATE INDEX ix_usage_ledger_chain
 ON usage_ledger(tenant_id,member_id,meter,entry_id);
CREATE TRIGGER trg_usage_ledger_guard BEFORE INSERT ON usage_ledger
BEGIN
 SELECT RAISE(ABORT,'meter_inactive_or_unknown')
 WHERE NOT EXISTS(SELECT 1 FROM usage_meters
   WHERE meter=NEW.meter AND active=1);
 SELECT RAISE(ABORT,'balance_chain_mismatch')
 WHERE NEW.balance_after <>
   COALESCE((SELECT balance_after FROM usage_ledger
     WHERE tenant_id=NEW.tenant_id AND member_id=NEW.member_id
       AND meter=NEW.meter
     ORDER BY entry_id DESC LIMIT 1),0) + NEW.delta;
 SELECT RAISE(ABORT,'reversal_target_invalid')
 WHERE NEW.reversal_of IS NOT NULL AND NOT EXISTS(
   SELECT 1 FROM usage_ledger o WHERE o.entry_id=NEW.reversal_of
     AND o.tenant_id=NEW.tenant_id AND o.member_id=NEW.member_id
     AND o.meter=NEW.meter AND o.reversal_of IS NULL
     AND NEW.delta = -o.delta);
END;
CREATE TABLE usage_events(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 tenant_id TEXT NOT NULL, event_id TEXT NOT NULL, agent TEXT NOT NULL,
 day_str TEXT NOT NULL, tool_name TEXT NOT NULL,
 duration_ms REAL NOT NULL DEFAULT 0.0 CHECK(duration_ms>=0),
 tokens_est INTEGER NOT NULL DEFAULT 0 CHECK(tokens_est>=0),
 recorded_at TEXT NOT NULL, UNIQUE(tenant_id,event_id));
CREATE INDEX idx_usage_events_tenant_day ON usage_events(tenant_id,day_str,agent);
CREATE TABLE audit_log(
 entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
 tenant_id TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
 target_type TEXT NOT NULL DEFAULT '', target_id TEXT NOT NULL DEFAULT '',
 payload_hash TEXT NOT NULL DEFAULT '', prev_hash TEXT NOT NULL DEFAULT '',
 entry_hash TEXT NOT NULL CHECK(length(entry_hash)>0)
   CHECK(entry_hash=trim(entry_hash,char(32)||char(9)||char(10)||char(13)||char(11)||char(12)||char(133)||char(160)||char(5760)||char(8192)||char(8193)||char(8194)||char(8195)||char(8196)||char(8197)||char(8198)||char(8199)||char(8200)||char(8201)||char(8202)||char(8203)||char(8232)||char(8233)||char(8239)||char(8287)||char(12288)||char(65279))),
 created_at TEXT NOT NULL,
 UNIQUE(tenant_id,entry_hash), UNIQUE(tenant_id,prev_hash));
CREATE INDEX ix_audit_log_tenant ON audit_log(tenant_id,entry_id);
CREATE TRIGGER trg_audit_log_chain BEFORE INSERT ON audit_log
BEGIN
 SELECT RAISE(ABORT,'audit_chain_fork')
 WHERE NEW.prev_hash <>
   COALESCE((SELECT entry_hash FROM audit_log
     WHERE tenant_id=NEW.tenant_id
     ORDER BY entry_id DESC LIMIT 1),'');
END;
CREATE TRIGGER trg_usage_ledger_no_update BEFORE UPDATE ON usage_ledger
BEGIN SELECT RAISE(ABORT,'append_only'); END;
CREATE TRIGGER trg_usage_ledger_no_delete BEFORE DELETE ON usage_ledger
BEGIN SELECT RAISE(ABORT,'append_only'); END;
CREATE TRIGGER trg_usage_events_no_update BEFORE UPDATE ON usage_events
BEGIN SELECT RAISE(ABORT,'append_only'); END;
CREATE TRIGGER trg_usage_events_no_delete BEFORE DELETE ON usage_events
BEGIN SELECT RAISE(ABORT,'append_only'); END;
CREATE TRIGGER trg_audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT,'append_only'); END;
CREATE TRIGGER trg_audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT,'append_only'); END;
"""

SEED_METERS = [
    ("credit_minor", "fen", 100, 1, ""),
    ("token_milli", "milli_token", 1000, 1, ""),
    ("request_count", "count", 1, 1, ""),
]


class AuditAppendError(RuntimeError):
    """Fail-closed: audit append did not land within max_retries."""


def append_audit(
    con: sqlite3.Connection,
    tenant_id: str,
    actor: str,
    action: str,
    entry_hash: str,
    created_at: str,
    target_type: str = "",
    target_id: str = "",
    payload_hash: str = "",
    max_retries: int = 5,
    busy_timeout_ms: int = 5000,
) -> int:
    """Append one audit row chained to the current tenant head."""
    last: Exception | None = None
    for _ in range(max_retries + 1):
        nested = con.in_transaction
        try:
            if nested:
                con.execute("SAVEPOINT append_audit_sp")
            else:
                con.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
                con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT entry_hash FROM audit_log WHERE tenant_id=?"
                " ORDER BY entry_id DESC LIMIT 1",
                (tenant_id,),
            ).fetchone()
            prev = row[0] if row else ""
            cur = con.execute(
                "INSERT INTO audit_log(tenant_id,actor,action,target_type,"
                "target_id,payload_hash,prev_hash,entry_hash,created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    tenant_id,
                    actor,
                    action,
                    target_type,
                    target_id,
                    payload_hash,
                    prev,
                    entry_hash,
                    created_at,
                ),
            )
            con.execute("RELEASE append_audit_sp" if nested else "COMMIT")
            return int(cur.lastrowid or 0)
        except (sqlite3.OperationalError, sqlite3.IntegrityError) as exc:
            last = exc
            if nested:
                con.execute("ROLLBACK TO append_audit_sp")
                con.execute("RELEASE append_audit_sp")
            elif con.in_transaction:
                con.execute("ROLLBACK")
            msg = str(exc).lower()
            retryable = any(k in msg for k in ("locked", "busy", "prev_hash", "audit_chain_fork"))
            if not retryable:
                raise
    raise AuditAppendError(f"audit append failed after {max_retries + 1} attempts: {last}")


def connect(path: str = ":memory:") -> sqlite3.Connection:
    con = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=5000")
    con.executescript(DDL)
    con.execute("BEGIN IMMEDIATE")
    con.executemany(
        "INSERT INTO usage_meters(meter,unit_name,unit_scale,active,note)"
        " VALUES(?,?,?,?,?)",
        SEED_METERS,
    )
    con.execute("COMMIT")
    return con
