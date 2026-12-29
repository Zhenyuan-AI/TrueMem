#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unified Production Organ Runtime Wiring (apps/gateway/organ_runtime.py).

Connects Stage-1 detachable organ plugins into live TrueMem runtime traffic:
- O1: canonical_schema_guards SQLite append-only hash-chained audit_log.
- O2: SoulBlock tamper-evident hash chain (ops_memory/soul_chain.json).
- O3: Optional verified solar_terms_pillar table lookup for ReferenceWuxingEngine.
- O4: Zero-waiver PermissionGate receipt issuance & verification for owner actions.

Write-path hardening: the soul chain is appended through soul_block.append_to_chain_file
(cross-process file lock + verify-before-append + unique-temp atomic replace). A corrupt
chain file is quarantined and the append is refused (fail-closed, history kept). The
chain head is anchored OUT of the chain file in canonical_guards.db
(soul_head_anchor), so truncation / full-history rewrite is detectable by
verify_soul_ledger.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from plugins.memory_chain.soul_block import (
    ChainCorruptError,
    append_to_chain_file,
    load_chain,
    verify_chain,
)
from plugins.prescription_gate.permission_gate import ApprovalReceipt, PermissionGate
from plugins.storage_tenant.canonical_schema_guards import DDL as GUARDS_DDL, SEED_METERS, append_audit
from plugins.wuxing_diagnosis.engine.solar_terms_pillar import (
    SolarTermTable,
    load_solar_terms_table,
    to_utc_seconds,
    year_month_pillars,
)

_CST = timezone(timedelta(hours=8))
_RUNTIME_LOCK = threading.Lock()
_GATES: dict[str, PermissionGate] = {}
_SOLAR_CACHE: dict[str, tuple[int, SolarTermTable | None]] = {}
_SOUL_ANCHOR_DDL = (
    "CREATE TABLE IF NOT EXISTS soul_head_anchor("
    "id INTEGER PRIMARY KEY CHECK(id=1), count INTEGER NOT NULL, "
    "head_hash TEXT NOT NULL, updated_at TEXT NOT NULL)"
)


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def _ensure_guards_db(db_path: Path) -> sqlite3.Connection:
    is_new = not db_path.is_file()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db_path), timeout=5.0, isolation_level=None)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=5000")
    if is_new:
        con.executescript(GUARDS_DDL)
        con.execute("BEGIN IMMEDIATE")
        con.executemany(
            "INSERT OR IGNORE INTO usage_meters(meter,unit_name,unit_scale,active,note) VALUES(?,?,?,?,?)",
            SEED_METERS,
        )
        con.execute("COMMIT")
    return con


def _read_soul_anchor(ops_dir: Path) -> dict[str, Any] | None:
    """Read the out-of-chain soul head anchor (canonical_guards.db), None when absent."""
    db = Path(ops_dir) / "canonical_guards.db"
    if not db.is_file():
        return None
    con = sqlite3.connect(str(db), timeout=5.0)
    try:
        row = con.execute("SELECT count, head_hash FROM soul_head_anchor WHERE id=1").fetchone()
    except sqlite3.Error:
        return None
    finally:
        con.close()
    if not row:
        return None
    return {"count": int(row[0]), "head_hash": str(row[1])}


def _write_soul_anchor(ops_dir: Path, *, count: int, head_hash: str, updated_at: str) -> None:
    """Persist the chain head checkpoint outside soul_chain.json (different store/format)."""
    con = _ensure_guards_db(Path(ops_dir) / "canonical_guards.db")
    try:
        con.execute(_SOUL_ANCHOR_DDL)
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "INSERT INTO soul_head_anchor(id,count,head_hash,updated_at) VALUES(1,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET count=excluded.count, head_hash=excluded.head_hash, "
            "updated_at=excluded.updated_at",
            (int(count), str(head_hash), str(updated_at)),
        )
        con.execute("COMMIT")
    finally:
        con.close()


def record_organ_audit_and_soul(
    ops_dir: Path,
    *,
    actor: str,
    action: str,
    payload: dict[str, Any],
    tenant_id: str = "default",
    record_soul: bool = False,
    visibility: str = "private",
) -> dict[str, Any]:
    """Append hash-chained O1 SQLite audit row and optionally append O2 SoulBlock."""
    ops = Path(ops_dir)
    ts = _now_cst()
    payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload_hash = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
    nonce = uuid.uuid4().hex[:12]

    out: dict[str, Any] = {"audit_entry_id": 0, "soul_seq": None, "soul_head_hash": None}
    with _RUNTIME_LOCK:
        con = _ensure_guards_db(ops / "canonical_guards.db")
        try:
            row = con.execute(
                "SELECT entry_hash FROM audit_log WHERE tenant_id=? ORDER BY rowid DESC LIMIT 1",
                (tenant_id,),
            ).fetchone()
            prev_hash = str(row[0]) if row and row[0] else "GENESIS"
            entry_seed = f"{prev_hash}|{tenant_id}|{actor}|{action}|{ts}|{payload_hash}|{nonce}"
            entry_hash = hashlib.sha256(entry_seed.encode("utf-8")).hexdigest()
            eid = append_audit(
                con,
                tenant_id=tenant_id,
                actor=str(actor or "system")[:64],
                action=str(action or "event")[:64],
                entry_hash=entry_hash,
                created_at=ts,
                payload_hash=payload_hash,
            )
            out["audit_entry_id"] = int(eid)
        finally:
            con.close()

        if record_soul:
            chain_p = ops / "soul_chain.json"
            anchor = _read_soul_anchor(ops)
            blk, _chain = append_to_chain_file(
                chain_p,
                ts=ts,
                author=str(actor or "system"),
                kind=str(action or "memory"),
                payload=payload,
                visibility=visibility,
                anchor=anchor,
                on_committed=lambda block, chain: _write_soul_anchor(
                    ops, count=len(chain), head_hash=str(block["block_hash"]), updated_at=ts),
            )
            out["soul_seq"] = blk["seq"]
            out["soul_head_hash"] = blk["block_hash"]
    return out


def verify_soul_ledger(ops_dir: Path) -> dict[str, Any]:
    """Verify O2 SoulBlock chain on disk, cross-checked against the out-of-chain head anchor.

    Detects empty-chain rollback, tail truncation and full-history rewrite as long as
    the anchor in canonical_guards.db is intact.
    """
    ops = Path(ops_dir)
    chain_p = ops / "soul_chain.json"
    anchor = _read_soul_anchor(ops)
    if not chain_p.is_file():
        return verify_chain([], anchor=anchor)
    try:
        chain = load_chain(chain_p, verify=False, quarantine_on_error=False)
    except ChainCorruptError as exc:
        return {"ok": False, "count": 0, "head_hash": None,
                "errors": [{"seq": None, "reason": str(exc)}],
                "anchor_checked": anchor is not None}
    return verify_chain(chain, anchor=anchor)


def get_permission_gate(ops_dir: Path) -> PermissionGate:
    """Return per-ops_dir O4 PermissionGate bound to local bus signing key."""
    ops = Path(ops_dir)
    key = str(ops)
    gate = _GATES.get(key)
    if gate is None:
        sk_p = ops / ".bus_signing_key"
        sec = sk_p.read_text(encoding="utf-8").strip() if sk_p.is_file() else None
        gate = PermissionGate(signing_secret=sec or None)
        _GATES[key] = gate
    return gate


def issue_and_verify_owner_gate(
    ops_dir: Path,
    *,
    approved_by: str,
    action_scope: str,
    target_descriptor: str,
    tenant_id: str = "default",
) -> ApprovalReceipt:
    """Issue and immediately verify a single-use O4 ApprovalReceipt for an authenticated owner."""
    gate = get_permission_gate(ops_dir)
    receipt = gate.issue_receipt(
        tenant_id=tenant_id,
        approved_by=approved_by,
        action_scope=action_scope,
        target_descriptor=target_descriptor,
    )
    gate.verify_and_consume(
        receipt,
        expected_tenant_id=tenant_id,
        expected_scope=action_scope,
        expected_target_descriptor=target_descriptor,
    )
    return receipt


def try_solar_terms_pillars(ops_dir: Path, iso_with_tz: str) -> dict[str, Any] | None:
    """If ops_memory/solar_terms_table.json exists and is valid, compute exact O3-S4 year/month pillars."""
    tp = Path(ops_dir) / "solar_terms_table.json"
    if not tp.is_file():
        return None
    try:
        st = tp.stat()
        key = str(tp)
        hit = _SOLAR_CACHE.get(key)
        if hit and hit[0] == st.st_mtime_ns:
            tbl = hit[1]
        else:
            tbl = load_solar_terms_table(tp)
            _SOLAR_CACHE[key] = (st.st_mtime_ns, tbl)
        if tbl is None:
            return None
        t_utc = to_utc_seconds(iso_with_tz)
        return year_month_pillars(tbl, t_utc)
    except Exception:
        return None
