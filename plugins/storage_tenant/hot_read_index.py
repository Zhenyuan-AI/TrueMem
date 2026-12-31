#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O1 SQLite WAL hot-read index adapter for tickets and usage_events.

Preserves DualWriteAdapter's 11-column `tickets` table via sidecar `ticket_payloads`,
serves indexed reads with smooth JSON fallback on switch-off/missing DB/timeout/error,
and enforces zero hardcoded tenants, paths, or secrets.

Transactional hardening: the cross-tenant ticket_id guard is no longer a bare
read-then-write precheck. DualWriteAdapter.write_ticket checks ownership inside its
BEGIN IMMEDIATE transaction before touching the JSON primary, and the adapter-less
path guards + writes JSON inside one `_rw_tx()` as well. A JSON-only legacy record
(no SQLite row yet) is protected through the optional `json_ticket_owner(ticket_id)`
reader, consulted inside the same transaction and before warm/migration writes.
"""
from __future__ import annotations

import contextlib, json, os, sqlite3, threading, time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, Optional

from plugins.storage_tenant.dual_write_adapter import (
    PATH_ENV, DualWriteAdapter, _hash, _require, switch_enabled as dw_enabled,
)
from plugins.storage_tenant.schema import (
    SCHEMA_FLAVOR_DUAL_WRITE, assert_o1_schema_flavor, record_o1_schema_flavor,
)

HOT_READ_SWITCH_ENV = "TRUEMEM_SQLITE_HOT_READ"
WAL_WARN_BYTES_ENV = "TRUEMEM_WAL_WARN_BYTES"
READ_TIMEOUT_MS_ENV = "TRUEMEM_HOT_READ_TIMEOUT_MS"
BUSY_TIMEOUT_MS_ENV = "TRUEMEM_SQLITE_BUSY_TIMEOUT_MS"
_TRUE = {"1", "true", "on", "yes"}; _CKPT_MODES = {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}
_TCOLS = "t.ticket_id,t.tenant_id,t.assignee,t.reviewer,t.state,t.priority,t.ticket_ref,t.doc_id,t.created_at,t.updated_at"
_TJOIN = "tickets t LEFT JOIN ticket_payloads p ON p.ticket_id=t.ticket_id AND p.tenant_id=t.tenant_id"
_UPSERT_T = "INSERT INTO tickets VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(ticket_id) DO UPDATE SET assignee=excluded.assignee,reviewer=excluded.reviewer,state=excluded.state,priority=excluded.priority,ticket_ref=excluded.ticket_ref,doc_id=excluded.doc_id,payload_hash=excluded.payload_hash,updated_at=excluded.updated_at WHERE excluded.updated_at>=tickets.updated_at"
_UPSERT_P = "INSERT INTO ticket_payloads(ticket_id,tenant_id,payload_json,payload_hash,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(ticket_id) DO UPDATE SET tenant_id=excluded.tenant_id,payload_json=excluded.payload_json,payload_hash=excluded.payload_hash,updated_at=excluded.updated_at WHERE excluded.updated_at>=ticket_payloads.updated_at"
_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS tickets(ticket_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,assignee TEXT,reviewer TEXT,state TEXT NOT NULL,priority TEXT NOT NULL DEFAULT 'normal',ticket_ref TEXT,doc_id TEXT,payload_hash TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS ticket_payloads(ticket_id TEXT PRIMARY KEY,tenant_id TEXT NOT NULL,payload_json TEXT NOT NULL,payload_hash TEXT NOT NULL,updated_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS ix_tickets_assignee ON tickets(tenant_id,assignee,state)",
    "CREATE INDEX IF NOT EXISTS ix_tickets_state_upd ON tickets(tenant_id,state,updated_at DESC)",
    "CREATE INDEX IF NOT EXISTS ix_tickets_rev_state ON tickets(tenant_id,reviewer,state)",
    "CREATE INDEX IF NOT EXISTS ix_ticket_payloads_tenant ON ticket_payloads(tenant_id,updated_at DESC)",
    "CREATE TABLE IF NOT EXISTS usage_events(id INTEGER PRIMARY KEY AUTOINCREMENT,tenant_id TEXT NOT NULL,event_id TEXT NOT NULL,agent TEXT NOT NULL,day_str TEXT NOT NULL,tool_name TEXT NOT NULL,duration_ms REAL NOT NULL DEFAULT 0.0 CHECK(duration_ms>=0),tokens_est INTEGER NOT NULL DEFAULT 0 CHECK(tokens_est>=0),recorded_at TEXT NOT NULL,UNIQUE(tenant_id,event_id))",
    "CREATE INDEX IF NOT EXISTS idx_usage_events_tenant_day ON usage_events(tenant_id,day_str,agent)",
    "CREATE INDEX IF NOT EXISTS idx_usage_events_tenant_tool ON usage_events(tenant_id,tool_name,day_str)",
    "CREATE TRIGGER IF NOT EXISTS trg_usage_events_no_update BEFORE UPDATE ON usage_events BEGIN SELECT RAISE(ABORT,'append_only'); END",
    "CREATE TRIGGER IF NOT EXISTS trg_usage_events_no_delete BEFORE DELETE ON usage_events BEGIN SELECT RAISE(ABORT,'append_only'); END",
)

class HotReadError(RuntimeError): pass
class SnapshotConflictError(HotReadError): pass
class TenantConflictError(HotReadError): pass

@dataclass
class ReadResult:
    data: Any; source: str; fallback_reason: str = ""; latency_ms: float = 0.0
@dataclass
class WriteResult:
    written: bool; json_written: bool; sqlite_written: bool
    duplicate: bool = False; deduplicated: bool = False; entry_id: int = 0; detail: str = ""; conflict: bool = False
@dataclass
class WalStatus:
    wal_path: str; wal_bytes: int; warn_threshold_bytes: int; warning: bool
    checkpoint_busy: int = 0; checkpoint_log: int = 0; checkpoint_done: int = 0

def hot_read_enabled(env: Optional[Mapping[str, str]] = None) -> bool:
    return (os.environ if env is None else env).get(HOT_READ_SWITCH_ENV, "0").strip().lower() in _TRUE

def _env_int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = env.get(key)
    return max(1, int(str(raw).strip())) if raw is not None and str(raw).strip() else default

def _req_tenant(tenant_id: str) -> str:
    tid = str(tenant_id or "").strip()
    if not tid: raise ValueError("tenant_id must be non-empty")
    return tid

def _where(tenant_id: str, pairs: tuple[tuple[str, Any], ...]) -> tuple[str, list[Any]]:
    conds, params = [f"{pairs[0][0]}=?"], [tenant_id]
    for col, val in pairs[1:]:
        if val is not None: conds.append(f"{col}=?"); params.append(val)
    return " AND ".join(conds), params

def _decode(row: sqlite3.Row) -> dict[str, Any]:
    return json.loads(row["payload_json"]) if row["payload_json"] else {k: row[k] for k in row.keys() if k != "payload_json"}

def _undo(con: sqlite3.Connection, nested: bool) -> None:
    with contextlib.suppress(sqlite3.Error):
        if nested: con.execute("ROLLBACK TO hot_audit_sp"); con.execute("RELEASE hot_audit_sp")
        elif con.in_transaction: con.execute("ROLLBACK")

def json_ticket_owner_from_file(tickets_json_path: str | Path) -> Callable[[str], Optional[str]]:
    """Build a cross-tenant JSON ownership reader over the primary tickets.json file.

    Accepts either a JSON array of records or {"tickets": [...]}; each record is
    matched on "ticket_id" (hot-read shape) or "id" (archive shape) and its
    "tenant_id" is returned. Unreadable/absent file -> None (unknown, fail-open
    only for this JSON-side check; the SQLite guard still applies).
    """
    path = Path(tickets_json_path)

    def _reader(ticket_id: str) -> Optional[str]:
        try:
            if not path.is_file(): return None
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        rows = raw.get("tickets", raw) if isinstance(raw, dict) else raw
        if not isinstance(rows, list): return None
        for item in rows:
            if not isinstance(item, dict): continue
            if str(item.get("ticket_id") or item.get("id") or "") == str(ticket_id):
                tid = item.get("tenant_id")
                return str(tid) if tid not in (None, "") else None
        return None

    return _reader

def safe_append_audit(con: sqlite3.Connection, tenant_id: str, actor: str, action: str, entry_hash: str, created_at: str,
                      target_type: str = "", target_id: str = "", payload_hash: str = "", max_retries: int = 5, busy_timeout_ms: int = 5000) -> tuple[int, bool]:
    """Append to audit_log -> (entry_id, deduplicated); fast-fail stale snapshot & restore busy_timeout."""
    tid = _req_tenant(tenant_id)
    prev_bt = int(con.execute("PRAGMA busy_timeout").fetchone()[0])
    last: Optional[Exception] = None
    try:
        for _ in range(max_retries + 1):
            nested = con.in_transaction
            try:
                if nested: con.execute("SAVEPOINT hot_audit_sp")
                else: con.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}"); con.execute("BEGIN IMMEDIATE")
                head = con.execute("SELECT entry_hash FROM audit_log WHERE tenant_id=? ORDER BY entry_id DESC LIMIT 1", (tid,)).fetchone()
                cur = con.execute(
                    "INSERT INTO audit_log(tenant_id,actor,action,target_type,target_id,payload_hash,prev_hash,entry_hash,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    (tid, actor, action, target_type, target_id, payload_hash, head[0] if head else "", entry_hash, created_at))
                con.execute("RELEASE hot_audit_sp" if nested else "COMMIT")
                return int(cur.lastrowid or 0), False
            except sqlite3.IntegrityError as exc:
                last = exc; _undo(con, nested)
                dup = con.execute("SELECT entry_id FROM audit_log WHERE tenant_id=? AND entry_hash=?", (tid, entry_hash)).fetchone()
                if dup is not None:
                    return int(dup[0]), True
                if not any(k in str(exc).lower() for k in ("prev_hash", "audit_chain_fork")):
                    raise
            except sqlite3.OperationalError as exc:
                last = exc; _undo(con, nested)
                msg = str(exc).lower()
                if nested and (getattr(exc, "sqlite_errorcode", None) == 517 or any(k in msg for k in ("snapshot", "locked", "busy"))):
                    raise SnapshotConflictError("stale deferred snapshot; ROLLBACK and reopen BEGIN IMMEDIATE") from exc
                if nested or not any(k in msg for k in ("locked", "busy")):
                    raise
        raise HotReadError(f"audit append failed after {max_retries + 1} attempts: {last}")
    finally:
        if not con.in_transaction:
            con.execute(f"PRAGMA busy_timeout={prev_bt}")

@dataclass
class HotReadIndex:
    sqlite_path: Optional[str] = None; enabled: Optional[bool] = None
    dual_write_enabled: Optional[bool] = None; dual_write_adapter: Optional[DualWriteAdapter] = None
    json_writer: Optional[Callable[[str, Mapping[str, Any]], None]] = None
    json_ticket_reader: Optional[Callable[[str, str], Optional[dict[str, Any]]]] = None
    json_tickets_lister: Optional[Callable[..., list[dict[str, Any]]]] = None
    json_usage_lister: Optional[Callable[..., list[dict[str, Any]]]] = None
    json_ticket_owner: Optional[Callable[[str], Optional[str]]] = None
    env: Mapping[str, str] = field(default_factory=lambda: os.environ)
    wal_warn_bytes: Optional[int] = None; read_timeout_ms: Optional[int] = None; busy_timeout_ms: Optional[int] = None
    _wlock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _mlock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _local: threading.local = field(default_factory=threading.local, repr=False)
    _conns: list[sqlite3.Connection] = field(default_factory=list, repr=False)
    _schema_ready: bool = field(default=False, repr=False)
    _metrics: dict[str, Any] = field(default_factory=lambda: {"sqlite_reads": 0, "fallback_reads": 0, "read_errors": 0, "fallback_reasons": {}}, repr=False)

    @property
    def hot_read_active(self) -> bool:
        return hot_read_enabled(self.env) if self.enabled is None else bool(self.enabled)
    @property
    def dual_write_active(self) -> bool:
        if self.dual_write_enabled is not None:
            return bool(self.dual_write_enabled)
        return self.dual_write_adapter.active if self.dual_write_adapter else dw_enabled(self.env)
    def _path(self) -> str:
        p = self.sqlite_path or (self.dual_write_adapter.sqlite_path if self.dual_write_adapter else None) or self.env.get(PATH_ENV, "")
        if not p: raise ValueError(f"sqlite path not configured ({PATH_ENV})")
        return p
    def _ms(self, val: Optional[int], key: str, default: int) -> int:
        return max(1, int(val)) if val is not None else _env_int(self.env, key, default)
    def _bump(self, key: str, reason: str = "") -> None:
        with self._mlock:
            self._metrics[key] = self._metrics.get(key, 0) + 1
            if reason: self._metrics["fallback_reasons"][reason] = self._metrics["fallback_reasons"].get(reason, 0) + 1
    def snapshot_metrics(self) -> dict[str, Any]:
        with self._mlock:
            return {**self._metrics, "fallback_reasons": dict(self._metrics["fallback_reasons"])}

    @contextlib.contextmanager
    def _rw_tx(self, *, init_wal: bool = False) -> Iterator[sqlite3.Connection]:
        bt = self._ms(self.busy_timeout_ms, BUSY_TIMEOUT_MS_ENV, 5000)
        p = Path(self._path()); p.parent.mkdir(parents=True, exist_ok=True)
        with self._wlock:
            con = sqlite3.connect(str(p), timeout=bt / 1000.0, isolation_level=None)
            con.row_factory = sqlite3.Row
            try:
                con.execute("PRAGMA foreign_keys=ON"); con.execute(f"PRAGMA busy_timeout={bt}")
                if init_wal:
                    con.execute("PRAGMA journal_mode=WAL"); con.execute("PRAGMA synchronous=FULL")
                con.execute("BEGIN IMMEDIATE"); yield con; con.execute("COMMIT")
            except Exception:
                if con.in_transaction: con.execute("ROLLBACK")
                raise
            finally: con.close()

    def _get_ro(self) -> sqlite3.Connection:
        con = getattr(self._local, "ro", None)
        if con is None:
            bt = self._ms(self.busy_timeout_ms, BUSY_TIMEOUT_MS_ENV, 5000)
            con = sqlite3.connect(self._path(), timeout=bt / 1000.0, isolation_level=None)
            con.row_factory = sqlite3.Row
            for pragma in ("PRAGMA query_only=ON", "PRAGMA temp_store=MEMORY", f"PRAGMA busy_timeout={bt}"):
                con.execute(pragma)
            self._local.ro = con
            with self._mlock: self._conns.append(con)
        return con

    def close(self) -> None:
        with self._mlock: conns, self._conns = self._conns, []
        self._local = threading.local()
        for con in conns:
            with contextlib.suppress(sqlite3.Error): con.close()

    def ensure_schema(self) -> None:
        if self._schema_ready and Path(self._path()).is_file(): return
        with self._rw_tx(init_wal=True) as con:
            assert_o1_schema_flavor(con, SCHEMA_FLAVOR_DUAL_WRITE)
            for stmt in _SCHEMA: con.execute(stmt)
            record_o1_schema_flavor(con, SCHEMA_FLAVOR_DUAL_WRITE)
        self._schema_ready = True

    def _ticket_conflict(self, ticket_id: str, tenant_id: str) -> bool:
        """Fast read-only precheck (advisory only; the authoritative guard runs in-tx)."""
        try:
            if not Path(self._path()).is_file(): return False
            con = self._get_ro()
            tbls = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name IN('tickets','ticket_payloads')")]
            return any((r := con.execute(f"SELECT tenant_id FROM {t} WHERE ticket_id=?", (ticket_id,)).fetchone()) is not None and r[0] != tenant_id for t in tbls)
        except (ValueError, sqlite3.Error): return False

    def _json_foreign_owner(self, ticket_id: str, tenant_id: str) -> Optional[str]:
        if self.json_ticket_owner is None: return None
        owner = self.json_ticket_owner(ticket_id)
        return str(owner) if owner is not None and str(owner) != str(tenant_id) else None

    def _upsert_ticket(self, con: sqlite3.Connection, rec: Mapping[str, Any], *, write_meta: bool) -> bool:
        for tbl in ("tickets", "ticket_payloads"):
            row = con.execute(f"SELECT tenant_id FROM {tbl} WHERE ticket_id=?", (rec["ticket_id"],)).fetchone()
            if row is not None and row[0] != rec["tenant_id"]: raise TenantConflictError(f"ticket_id {rec['ticket_id']} owned by another tenant")
        h = _hash(rec)
        if write_meta:
            c = con.execute(_UPSERT_T, (rec["ticket_id"], rec["tenant_id"], rec.get("assignee"), rec.get("reviewer"), rec["state"], rec.get("priority") or "normal", rec.get("ticket_ref"), rec.get("doc_id"), h, rec["created_at"], rec["updated_at"]))
            if c.rowcount == 0: return False
        return con.execute(_UPSERT_P, (rec["ticket_id"], rec["tenant_id"], json.dumps(rec, sort_keys=True, ensure_ascii=False, default=str), h, rec["updated_at"])).rowcount > 0

    def write_ticket(self, record: Mapping[str, Any]) -> WriteResult:
        _require(record, "ticket_id", "tenant_id", "state", "created_at", "updated_at")
        has_dw = self.dual_write_adapter is not None
        if has_dw:
            dw = self.dual_write_adapter
            if getattr(dw, "json_owner_reader", None) is None and self.json_ticket_owner is not None:
                dw.json_owner_reader = self.json_ticket_owner
            res = dw.write_ticket(record)
            if getattr(res, "conflict", False):
                return WriteResult(False, False, False, detail=res.detail or "tenant conflict: ticket_id owned by another tenant", conflict=True)
            jw = bool(res.json_written)
            if not res.sqlite_written:
                return WriteResult(not res.duplicate, jw, False, res.duplicate, res.duplicate, 0, res.detail)
        elif self.dual_write_active:
            # Guard, primary JSON write and SQLite upsert share one BEGIN IMMEDIATE tx:
            # a conflicting writer never reaches the JSON store.
            self.ensure_schema()
            try:
                with self._rw_tx() as con:
                    ok = self._upsert_ticket(con, record, write_meta=True)
                    if self.json_writer: self.json_writer("tickets", record)
                    jw = self.json_writer is not None
            except TenantConflictError:
                return WriteResult(False, False, False, detail="tenant conflict: ticket_id owned by another tenant", conflict=True)
            return WriteResult(ok, jw, ok, not ok, not ok, 0, "" if ok else "stale update ignored")
        else:
            owner = self._json_foreign_owner(record["ticket_id"], record["tenant_id"])
            if owner is not None:
                return WriteResult(False, False, False, detail=f"tenant conflict: ticket_id owned by tenant {owner!r} (json)", conflict=True)
            if self.json_writer: self.json_writer("tickets", record)
            return WriteResult(True, self.json_writer is not None, False, False, False, 0, "switch off: JSON only")
        self.ensure_schema()
        try:
            with self._rw_tx() as con: ok = self._upsert_ticket(con, record, write_meta=not has_dw)
        except TenantConflictError: return WriteResult(False, False, False, detail="tenant conflict: ticket_id owned by another tenant", conflict=True)
        return WriteResult(ok, jw, ok, not ok, not ok, 0, "" if ok else "stale update ignored")

    def warm_tickets(self, tenant_id: str, records: list[Mapping[str, Any]]) -> int:
        tid = _req_tenant(tenant_id); self.ensure_schema(); count = 0
        with self._rw_tx() as con:
            for rec in records:
                if rec.get("tenant_id") == tid:
                    _require(rec, "ticket_id", "tenant_id", "state", "created_at", "updated_at")
                    owner = self._json_foreign_owner(rec["ticket_id"], tid)
                    if owner is not None:
                        raise TenantConflictError(f"ticket_id {rec['ticket_id']} owned by tenant {owner!r} in JSON")
                    count += int(self._upsert_ticket(con, rec, write_meta=True))
        return count

    def record_usage_event(self, record: Mapping[str, Any]) -> WriteResult:
        _require(record, "tenant_id", "event_id", "agent", "day_str", "tool_name", "recorded_at")
        dur, toks = record.get("duration_ms", 0.0), record.get("tokens_est", 0)
        if isinstance(dur, bool) or isinstance(toks, bool):
            raise ValueError("duration_ms and tokens_est must be numeric, not bool")
        if not self.dual_write_active:
            if self.json_writer: self.json_writer("usage_events", record)
            return WriteResult(True, self.json_writer is not None, False, False, False, 0, "switch off: JSON only")
        self.ensure_schema()
        with self._rw_tx() as con:
            seen = con.execute("SELECT id FROM usage_events WHERE tenant_id=? AND event_id=?", (record["tenant_id"], record["event_id"])).fetchone()
            if seen is not None:
                return WriteResult(False, False, False, True, True, int(seen[0]), "duplicate_event_id")
            cur = con.execute("INSERT INTO usage_events(tenant_id,event_id,agent,day_str,tool_name,duration_ms,tokens_est,recorded_at) VALUES(?,?,?,?,?,?,?,?)",
                              (record["tenant_id"], record["event_id"], record["agent"], record["day_str"], record["tool_name"], float(dur), int(toks), record["recorded_at"]))
            if self.json_writer: self.json_writer("usage_events", record)
            return WriteResult(True, self.json_writer is not None, True, False, False, int(cur.lastrowid or 0))

    def _run_ro(self, fn: Callable[[sqlite3.Connection], Any], fallback: Callable[[], Any]) -> ReadResult:
        t0 = time.perf_counter()
        try: p = self._path()
        except ValueError: p = ""
        if not self.hot_read_active or not p or not Path(p).is_file():
            reason = "switch_off" if not self.hot_read_active else "sqlite_missing"
            self._bump("fallback_reads", reason)
            return ReadResult(fallback(), "json_fallback", reason, (time.perf_counter() - t0) * 1000)
        deadline = time.monotonic() + self._ms(self.read_timeout_ms, READ_TIMEOUT_MS_ENV, 500) / 1000.0
        con: Optional[sqlite3.Connection] = None
        try:
            con = self._get_ro()
            con.set_progress_handler(lambda: 1 if time.monotonic() >= deadline else 0, 2000)
            data = fn(con); self._bump("sqlite_reads")
            return ReadResult(data, "sqlite", "", (time.perf_counter() - t0) * 1000)
        except sqlite3.Error as exc:
            self._bump("read_errors")
            reason = "read_timeout" if "interrupt" in str(exc).lower() else f"sqlite_error:{type(exc).__name__}"
            self._bump("fallback_reads", reason)
            return ReadResult(fallback(), "json_fallback", reason, (time.perf_counter() - t0) * 1000)
        finally:
            if con is not None:
                with contextlib.suppress(sqlite3.Error): con.set_progress_handler(None, 0)

    def get_ticket(self, tenant_id: str, ticket_id: str, *, fallback_on_miss: bool = False) -> ReadResult:
        tid = _req_tenant(tenant_id)
        fb = lambda: self.json_ticket_reader(tid, ticket_id) if self.json_ticket_reader else None
        res = self._run_ro(lambda c: c.execute(f"SELECT {_TCOLS},p.payload_json FROM {_TJOIN} WHERE t.tenant_id=? AND t.ticket_id=?", (tid, ticket_id)).fetchone(), fb)
        if res.source != "sqlite": return res
        if res.data is None:
            if fallback_on_miss and self.json_ticket_reader:
                self._bump("fallback_reads", "index_miss")
                return ReadResult(fb(), "json_fallback", "index_miss", res.latency_ms)
            return res
        meta_only = not res.data["payload_json"]; res.data = _decode(res.data)
        if meta_only: res.fallback_reason = "metadata_only"
        return res

    def list_tickets(self, tenant_id: str, *, assignee: Optional[str] = None, reviewer: Optional[str] = None,
                     state: Optional[str] = None, priority: Optional[str] = None, limit: int = 50, offset: int = 0) -> ReadResult:
        tid = _req_tenant(tenant_id)
        w, params = _where(tid, (("t.tenant_id", tid), ("t.assignee", assignee), ("t.reviewer", reviewer), ("t.state", state), ("t.priority", priority)))
        sql = f"SELECT {_TCOLS},p.payload_json FROM {_TJOIN} WHERE {w} ORDER BY t.updated_at DESC LIMIT ? OFFSET ?"
        params.extend([max(1, int(limit)), max(0, int(offset))])
        fb = lambda: self.json_tickets_lister(tid, assignee=assignee, reviewer=reviewer, state=state, priority=priority, limit=limit, offset=offset) if self.json_tickets_lister else []
        return self._run_ro(lambda c: [_decode(r) for r in c.execute(sql, params).fetchall()], fb)

    def count_tickets_by_state(self, tenant_id: str, *, assignee: Optional[str] = None) -> ReadResult:
        tid = _req_tenant(tenant_id); w, params = _where(tid, (("tenant_id", tid), ("assignee", assignee)))
        def fb() -> dict[str, int]:
            out: dict[str, int] = {}
            for x in (self.json_tickets_lister(tid, assignee=assignee, limit=100000) if self.json_tickets_lister else []):
                k = str(x.get("state") or ""); out[k] = out.get(k, 0) + 1
            return out
        return self._run_ro(lambda c: {r["state"]: int(r["cnt"]) for r in c.execute(f"SELECT state,COUNT(*) AS cnt FROM tickets WHERE {w} GROUP BY state", params).fetchall()}, fb)

    def list_usage_events(self, tenant_id: str, *, day_str: Optional[str] = None, agent: Optional[str] = None,
                          tool_name: Optional[str] = None, limit: int = 100, offset: int = 0) -> ReadResult:
        tid = _req_tenant(tenant_id); w, params = _where(tid, (("tenant_id", tid), ("day_str", day_str), ("agent", agent), ("tool_name", tool_name)))
        sql = f"SELECT id,tenant_id,event_id,agent,day_str,tool_name,duration_ms,tokens_est,recorded_at FROM usage_events WHERE {w} ORDER BY id DESC LIMIT ? OFFSET ?"
        params.extend([max(1, int(limit)), max(0, int(offset))])
        fb = lambda: self.json_usage_lister(tid, day_str=day_str, agent=agent, tool_name=tool_name, limit=limit, offset=offset) if self.json_usage_lister else []
        return self._run_ro(lambda c: [dict(r) for r in c.execute(sql, params).fetchall()], fb)

    def summarize_usage_events(self, tenant_id: str, *, day_str: Optional[str] = None, agent: Optional[str] = None) -> ReadResult:
        tid = _req_tenant(tenant_id); w, params = _where(tid, (("tenant_id", tid), ("day_str", day_str), ("agent", agent)))
        sql = f"SELECT COUNT(*) AS calls,COALESCE(SUM(duration_ms),0.0) AS ms,COALESCE(SUM(tokens_est),0) AS tok FROM usage_events WHERE {w}"
        def fb() -> dict[str, Any]:
            rows = self.json_usage_lister(tid, day_str=day_str, agent=agent, limit=100000) if self.json_usage_lister else []
            return {"tenant_id": tid, "calls": len(rows), "total_ms": round(sum(float(r.get("duration_ms", 0.0)) for r in rows), 2), "total_tokens": sum(int(r.get("tokens_est", 0)) for r in rows)}
        return self._run_ro(lambda c: (lambda r: {"tenant_id": tid, "calls": int(r["calls"]), "total_ms": round(float(r["ms"]), 2), "total_tokens": int(r["tok"])})(c.execute(sql, params).fetchone()), fb)

    def wal_status(self) -> WalStatus:
        wp = Path(f"{self._path()}-wal"); sz = wp.stat().st_size if wp.is_file() else 0
        thr = max(1, int(self.wal_warn_bytes)) if self.wal_warn_bytes is not None else _env_int(self.env, WAL_WARN_BYTES_ENV, 4 * 1024 * 1024)
        return WalStatus(str(wp), sz, thr, sz >= thr)

    def checkpoint_wal(self, mode: str = "PASSIVE") -> WalStatus:
        m = str(mode or "PASSIVE").strip().upper()
        if m not in _CKPT_MODES: raise ValueError(f"unsupported checkpoint mode: {mode!r}")
        con = sqlite3.connect(self._path(), timeout=self._ms(self.busy_timeout_ms, BUSY_TIMEOUT_MS_ENV, 5000) / 1000.0, isolation_level=None)
        try: busy, log_p, done = con.execute(f"PRAGMA wal_checkpoint({m})").fetchone()
        finally: con.close()
        st = self.wal_status(); st.checkpoint_busy, st.checkpoint_log, st.checkpoint_done = int(busy), int(log_p), int(done)
        return st
