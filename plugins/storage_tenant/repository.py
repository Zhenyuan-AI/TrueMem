#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O1 血液存储与多租户部 — 多租户 SQLite WAL 仓库与 JSON→SQLite 双写对账器（plugins/storage_tenant/repository.py）。
提供：
1) 严格 tenant_id 隔离的工单、总线事件、心跳、append-only 用量账本读写；
2) 零停机 JSON → SQLite 幂等迁移与对账（reconcile_from_json）。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from plugins.storage_tenant.schema import init_ops_db


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _require_tenant(tenant_id: str) -> str:
    tid = str(tenant_id or "").strip()
    if not tid:
        raise ValueError("tenant_id must be non-empty")
    return tid


class OpsRepository:
    """Tenant-isolated SQLite WAL repository for TrueMem ops state."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.con: sqlite3.Connection = init_ops_db(self.db_path)
        self.con.row_factory = sqlite3.Row

    def close(self) -> None:
        try:
            self.con.close()
        except Exception:
            pass

    def upsert_ticket(self, tenant_id: str, ticket: dict[str, Any]) -> None:
        tid = _require_tenant(tenant_id)
        ticket_id = str(ticket.get("id") or "").strip()
        if not ticket_id:
            raise ValueError("ticket.id is required")
        assignee = str(ticket.get("to") or ticket.get("assignee") or "").strip()
        state = str(ticket.get("state") or "open").strip()
        priority = str(ticket.get("priority") or "normal").strip()
        ticket_ref = str(ticket.get("ticket_ref") or "").strip()
        created_by = str(ticket.get("created_by") or "").strip()
        reviewer = str(ticket.get("reviewer") or "").strip()
        updated_at = str(ticket.get("updated_at") or _now_iso()).strip()
        payload = json.dumps(ticket, ensure_ascii=False)
        self.con.execute(
            """
            INSERT INTO tickets(tenant_id, id, assignee, state, priority, ticket_ref, created_by, reviewer, updated_at, payload_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tenant_id, id) DO UPDATE SET
                assignee=excluded.assignee,
                state=excluded.state,
                priority=excluded.priority,
                ticket_ref=excluded.ticket_ref,
                created_by=excluded.created_by,
                reviewer=excluded.reviewer,
                updated_at=excluded.updated_at,
                payload_json=excluded.payload_json
            """,
            (tid, ticket_id, assignee, state, priority, ticket_ref, created_by, reviewer, updated_at, payload),
        )
        self.con.commit()

    def get_ticket(self, tenant_id: str, ticket_id: str) -> dict[str, Any] | None:
        tid = _require_tenant(tenant_id)
        row = self.con.execute(
            "SELECT payload_json FROM tickets WHERE tenant_id = ? AND id = ?",
            (tid, str(ticket_id)),
        ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def list_tickets(
        self,
        tenant_id: str,
        *,
        state: str | None = None,
        assignee: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        tid = _require_tenant(tenant_id)
        sql = "SELECT payload_json FROM tickets WHERE tenant_id = ?"
        params: list[Any] = [tid]
        if state:
            sql += " AND state = ?"
            params.append(str(state))
        if assignee:
            sql += " AND assignee = ?"
            params.append(str(assignee))
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, int(limit)))
        rows = self.con.execute(sql, params).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def append_bus_event(self, tenant_id: str, event: dict[str, Any]) -> None:
        tid = _require_tenant(tenant_id)
        seq = int(event.get("seq") or 0)
        ev_id = str(event.get("event_id") or f"evt_{seq}").strip()
        sender = str(event.get("from") or event.get("sender") or "").strip()
        intent = str(event.get("intent") or "notify").strip()
        thread_id = str(event.get("thread_id") or "").strip()
        created_at = str(event.get("created_at") or _now_iso()).strip()
        payload = json.dumps(event, ensure_ascii=False)
        self.con.execute(
            """
            INSERT OR IGNORE INTO bus_events(tenant_id, seq, event_id, sender, intent, thread_id, created_at, payload_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (tid, seq, ev_id, sender, intent, thread_id, created_at, payload),
        )
        self.con.commit()

    def poll_bus_events(self, tenant_id: str, *, after_seq: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        tid = _require_tenant(tenant_id)
        rows = self.con.execute(
            "SELECT payload_json FROM bus_events WHERE tenant_id = ? AND seq > ? ORDER BY seq ASC LIMIT ?",
            (tid, int(after_seq), max(1, int(limit))),
        ).fetchall()
        return [json.loads(r["payload_json"]) for r in rows]

    def append_usage(
        self,
        tenant_id: str,
        *,
        agent: str,
        day_str: str,
        tool_name: str,
        duration_ms: float,
        tokens_est: int = 0,
        recorded_at: str = "",
    ) -> int:
        tid = _require_tenant(tenant_id)
        cur = self.con.execute(
            """
            INSERT INTO usage_ledger(tenant_id, agent, day_str, tool_name, duration_ms, tokens_est, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (tid, str(agent), str(day_str), str(tool_name), float(duration_ms), int(tokens_est), recorded_at or _now_iso()),
        )
        self.con.commit()
        return int(cur.lastrowid or 0)

    def summarize_usage(self, tenant_id: str, *, day_str: str | None = None) -> dict[str, Any]:
        tid = _require_tenant(tenant_id)
        sql = "SELECT COUNT(*) AS calls, COALESCE(SUM(duration_ms), 0) AS total_ms, COALESCE(SUM(tokens_est), 0) AS total_tokens FROM usage_ledger WHERE tenant_id = ?"
        params: list[Any] = [tid]
        if day_str:
            sql += " AND day_str = ?"
            params.append(str(day_str))
        row = self.con.execute(sql, params).fetchone()
        return {
            "tenant_id": tid,
            "calls": int(row["calls"]) if row else 0,
            "total_ms": round(float(row["total_ms"]), 2) if row else 0.0,
            "total_tokens": int(row["total_tokens"]) if row else 0,
        }

    def reconcile_from_json(self, tenant_id: str, ops_dir: Path) -> dict[str, Any]:
        """Idempotently sync legacy tickets.json & agent_bus_events.json into SQLite and verify counts."""
        tid = _require_tenant(tenant_id)
        ops = Path(ops_dir)
        t_json = 0
        b_json = 0

        tp = ops / "tickets.json"
        if tp.is_file():
            raw_t = json.loads(tp.read_text(encoding="utf-8"))
            t_list = raw_t.get("tickets", raw_t) if isinstance(raw_t, dict) else raw_t
            if isinstance(t_list, list):
                for item in t_list:
                    if isinstance(item, dict) and item.get("id"):
                        self.upsert_ticket(tid, item)
                        t_json += 1

        bp = ops / "agent_bus_events.json"
        if bp.is_file():
            raw_b = json.loads(bp.read_text(encoding="utf-8"))
            b_list = raw_b.get("events", raw_b) if isinstance(raw_b, dict) else raw_b
            if isinstance(b_list, list):
                for ev in b_list:
                    if isinstance(ev, dict) and ev.get("seq") is not None:
                        self.append_bus_event(tid, ev)
                        b_json += 1

        t_db = int(self.con.execute("SELECT COUNT(*) FROM tickets WHERE tenant_id = ?", (tid,)).fetchone()[0])
        b_db = int(self.con.execute("SELECT COUNT(*) FROM bus_events WHERE tenant_id = ?", (tid,)).fetchone()[0])
        return {
            "tenant_id": tid,
            "tickets_json": t_json,
            "tickets_db": t_db,
            "bus_json": b_json,
            "bus_db": b_db,
            "tickets_match": t_db >= t_json,
            "bus_match": b_db >= b_json,
        }
