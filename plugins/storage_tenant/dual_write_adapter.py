"""O1 tickets/bus JSON->SQLite dual-write adapter.

Primary store stays JSON (caller-supplied writer). When the switch
TRUEMEM_SQLITE_DUAL_WRITE is on, the same record is mirrored into SQLite
in one transaction. Turning the switch off is the rollback: JSON writes
continue, SQLite is not touched. No tenant/member/price defaults are
baked in; identity comes from each record, paths/switch from config.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

SWITCH_ENV = "TRUEMEM_SQLITE_DUAL_WRITE"
PATH_ENV = "TRUEMEM_SQLITE_PATH"
_TRUE = {"1", "true", "on", "yes"}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets(
 ticket_id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL, assignee TEXT,
 reviewer TEXT, state TEXT NOT NULL, priority TEXT NOT NULL DEFAULT 'normal',
 ticket_ref TEXT, doc_id TEXT, payload_hash TEXT NOT NULL,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bus_events(
 seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL,
 tenant_id TEXT NOT NULL, thread_id TEXT, from_member TEXT NOT NULL,
 intent TEXT NOT NULL, payload_json TEXT NOT NULL, payload_hash TEXT NOT NULL,
 created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bus_recipients(
 event_id TEXT NOT NULL REFERENCES bus_events(event_id), recipient TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'delivered' CHECK(state IN('delivered','acked','replied')),
 acked_at TEXT, replied_at TEXT, PRIMARY KEY(event_id,recipient));
CREATE TABLE IF NOT EXISTS usage_ledger(
 entry_id INTEGER PRIMARY KEY AUTOINCREMENT, tenant_id TEXT NOT NULL,
 member_id TEXT, meter TEXT NOT NULL, delta INTEGER NOT NULL,
 balance_after INTEGER NOT NULL, idem_key TEXT NOT NULL,
 reversal_of INTEGER REFERENCES usage_ledger(entry_id), reason TEXT,
 created_at TEXT NOT NULL, UNIQUE(tenant_id,idem_key));
CREATE TRIGGER IF NOT EXISTS usage_no_update BEFORE UPDATE ON usage_ledger
 BEGIN SELECT RAISE(ABORT,'usage_ledger append-only'); END;
CREATE TRIGGER IF NOT EXISTS usage_no_delete BEFORE DELETE ON usage_ledger
 BEGIN SELECT RAISE(ABORT,'usage_ledger append-only'); END;
CREATE INDEX IF NOT EXISTS ix_tickets_assignee ON tickets(tenant_id,assignee,state);
CREATE INDEX IF NOT EXISTS ix_bus_thread ON bus_events(tenant_id,thread_id,seq);
"""


def switch_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    return (env or os.environ).get(SWITCH_ENV, "0").strip().lower() in _TRUE


def _hash(record: Mapping[str, Any]) -> str:
    blob = json.dumps(record, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _require(record: Mapping[str, Any], *keys: str) -> None:
    missing = [k for k in keys if record.get(k) in (None, "")]
    if missing:
        raise ValueError(f"missing required fields: {missing}")


@dataclass
class DualWriteResult:
    json_written: bool
    sqlite_written: bool
    duplicate: bool = False
    detail: str = ""


@dataclass
class DualWriteAdapter:
    """json_writer(kind, record) persists the primary JSON record."""

    json_writer: Callable[[str, Mapping[str, Any]], None]
    sqlite_path: Optional[str] = None
    enabled: Optional[bool] = None  # None -> read switch from env
    env: Mapping[str, str] = field(default_factory=lambda: os.environ)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def active(self) -> bool:
        return switch_enabled(self.env) if self.enabled is None else bool(self.enabled)

    def _path(self) -> str:
        path = self.sqlite_path or self.env.get(PATH_ENV, "")
        if not path:
            raise ValueError(f"sqlite path not configured ({PATH_ENV})")
        return path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path(), timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.executescript(_SCHEMA)
        return conn

    # -- writes ---------------------------------------------------------
    def write_ticket(self, record: Mapping[str, Any]) -> DualWriteResult:
        _require(record, "ticket_id", "tenant_id", "state", "created_at", "updated_at")
        self.json_writer("tickets", record)
        if not self.active:
            return DualWriteResult(True, False, detail="switch off: JSON only")
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                """INSERT INTO tickets VALUES(?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(ticket_id) DO UPDATE SET
                     assignee=excluded.assignee, reviewer=excluded.reviewer,
                     state=excluded.state, priority=excluded.priority,
                     ticket_ref=excluded.ticket_ref, doc_id=excluded.doc_id,
                     payload_hash=excluded.payload_hash, updated_at=excluded.updated_at
                   WHERE excluded.updated_at >= tickets.updated_at""",
                (record["ticket_id"], record["tenant_id"], record.get("assignee"),
                 record.get("reviewer"), record["state"],
                 record.get("priority") or "normal", record.get("ticket_ref"),
                 record.get("doc_id"), _hash(record),
                 record["created_at"], record["updated_at"]))
            conn.execute("COMMIT")
            return DualWriteResult(True, cur.rowcount > 0,
                                   duplicate=cur.rowcount == 0,
                                   detail="stale update ignored" if cur.rowcount == 0 else "")

    def write_bus_event(self, record: Mapping[str, Any]) -> DualWriteResult:
        _require(record, "event_id", "tenant_id", "from_member", "intent", "created_at")
        self.json_writer("bus_events", record)
        if not self.active:
            return DualWriteResult(True, False, detail="switch off: JSON only")
        payload = record.get("payload", {})
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            cur = conn.execute(
                "INSERT OR IGNORE INTO bus_events"
                "(event_id,tenant_id,thread_id,from_member,intent,payload_json,payload_hash,created_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (record["event_id"], record["tenant_id"], record.get("thread_id"),
                 record["from_member"], record["intent"],
                 json.dumps(payload, ensure_ascii=False, sort_keys=True),
                 _hash(record), record["created_at"]))
            dup = cur.rowcount == 0
            if not dup:
                for recipient in record.get("recipients", []):
                    conn.execute(
                        "INSERT OR IGNORE INTO bus_recipients(event_id,recipient) VALUES(?,?)",
                        (record["event_id"], recipient))
            conn.execute("COMMIT")
            return DualWriteResult(True, not dup, duplicate=dup)

    def append_usage(self, record: Mapping[str, Any]) -> DualWriteResult:
        """Append-only ledger; same (tenant,idem_key) replay is a no-op."""
        _require(record, "tenant_id", "meter", "idem_key", "created_at")
        delta = record.get("delta")
        if isinstance(delta, bool) or not isinstance(delta, int):
            raise ValueError("delta must be int")
        if not self.active:
            self.json_writer("usage_ledger", record)
            return DualWriteResult(True, False, detail="switch off: JSON only")
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            seen = conn.execute(
                "SELECT entry_id FROM usage_ledger WHERE tenant_id=? AND idem_key=?",
                (record["tenant_id"], record["idem_key"])).fetchone()
            if seen:
                conn.execute("COMMIT")
                return DualWriteResult(False, False, duplicate=True,
                                       detail=f"replay of entry {seen[0]}")
            prev = conn.execute(
                "SELECT balance_after FROM usage_ledger WHERE tenant_id=? AND meter=?"
                " ORDER BY entry_id DESC LIMIT 1",
                (record["tenant_id"], record["meter"])).fetchone()
            balance = (prev[0] if prev else 0) + delta
            if balance < 0 and not record.get("allow_negative"):
                conn.execute("ROLLBACK")
                raise ValueError("usage balance would go negative")
            try:
                conn.execute(
                    "INSERT INTO usage_ledger(tenant_id,member_id,meter,delta,balance_after,"
                    "idem_key,reversal_of,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (record["tenant_id"], record.get("member_id"), record["meter"],
                     delta, balance, record["idem_key"],
                     record.get("reversal_of"), record.get("reason"), record["created_at"]))
                self.json_writer("usage_ledger", record)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return DualWriteResult(True, True)

    # -- read consistency / fallback ------------------------------------
    def compare_ticket(self, json_record: Mapping[str, Any]) -> list[str]:
        """Return mismatch descriptions; empty list means consistent."""
        if not self.active:
            return ["switch off: sqlite not compared"]
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM tickets WHERE ticket_id=?",
                               (json_record.get("ticket_id"),)).fetchone()
        if row is None:
            return ["missing in sqlite"]
        diffs = []
        for key in ("tenant_id", "assignee", "reviewer", "state", "updated_at"):
            if (row[key] or None) != (json_record.get(key) or None):
                diffs.append(f"{key}: json={json_record.get(key)!r} sqlite={row[key]!r}")
        if row["payload_hash"] != _hash(json_record):
            diffs.append("payload_hash mismatch")
        return diffs

    def read_ticket(self, ticket_id: str,
                    json_reader: Callable[[str], Optional[dict]]) -> Optional[dict]:
        """JSON is primary; on any sqlite disagreement fall back to JSON."""
        primary = json_reader(ticket_id)
        if primary is None or not self.active:
            return primary
        try:
            return primary if self.compare_ticket(primary) else primary
        except sqlite3.Error:
            return primary
