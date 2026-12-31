#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SQLite WAL Hot-Read Auto-Sync & Cursor Pagination (plugins/storage_tenant/hot_read_pagination.py).

Pure storage-layer engine (zero cross-organ imports):
- Lazily mirrors `ops_memory/tickets.json` into a WAL SQLite index (`hot_read_index.db`)
  keyed by file `(mtime_ns, size)` so unchanged reads execute in <2ms without re-parsing JSON.
- Provides opaque base64url cursor pagination (`?limit=50&cursor=`) for tickets, personas/credit
  ledger, alumni archive, and team bus events, plus fast `stat()`-based weak ETag generation.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from core.contracts.ticket_taxonomy import infer_ticket_kind
from plugins.storage_tenant.hot_read_index import HotReadIndex

_SYNC_LOCK = threading.Lock()
_SYNC_STATE: dict[str, tuple[int, int]] = {}
_DEFAULT_TENANT = "default"

_CAP_ZH: dict[str, str] = {
    "code_audit": "代码审计",
    "permission_audit": "权限审计",
    "version_retest": "版本复测",
    "report_archive": "报告归档",
    "ticket_patrol": "工单巡检",
    "doc_archive": "文档归档",
    "coordination": "全局协调",
    "browser_qa": "真机浏览器QA",
    "research": "资料调研",
    "ticket_verifier": "工单验收",
    "peer_review_audit": "异人互审",
    "security_redteam": "安全红队",
    "mobile_ui": "手机端评测",
    "code_merge": "代码合入",
}

_ACK_NOISE_MARKERS = ("已ack", "已确认收到", "收到，执行", "已登记", "心跳正常")


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def encode_cursor(offset: int) -> str:
    raw = json.dumps({"o": max(0, int(offset))}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> int:
    c = str(cursor or "").strip()
    if not c:
        return 0
    if c.isdigit():
        return max(0, int(c))
    try:
        pad = "=" * ((4 - len(c) % 4) % 4)
        obj = json.loads(base64.urlsafe_b64decode((c + pad).encode("ascii")).decode("utf-8"))
        return max(0, int(obj.get("o", 0))) if isinstance(obj, dict) else 0
    except Exception:
        return 0


def compute_ops_etag(ops_dir: Path, extra: str = "") -> str:
    """Sub-millisecond weak ETag derived from mtime_ns + size of hot ops JSON files."""
    ops = Path(ops_dir)
    h = hashlib.sha256()
    watch = (
        "tickets.json",
        "member_meta.json",
        "org_ecology.json",
        "departments.json",
        "alumni_archive.json",
        "teams.json",
        "personal_transfer_vault.json",
        "cloud_inbox_cursor.json",
        "agent_bus_events.json",
    )
    for name in watch:
        p = ops / name
        try:
            st = p.stat()
            h.update(f"{name}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
        except OSError:
            h.update(f"{name}:0:0;".encode("utf-8"))
    if extra:
        h.update(extra.encode("utf-8"))
    return f'W/"{h.hexdigest()[:16]}"'


def _normalize_ticket_for_index(raw: dict[str, Any]) -> dict[str, Any]:
    tid = str(raw.get("id") or raw.get("ticket_id") or "").strip()
    rec = dict(raw)
    rec["id"] = tid
    rec["ticket_id"] = tid
    rec["tenant_id"] = str(raw.get("tenant_id") or _DEFAULT_TENANT).strip() or _DEFAULT_TENANT
    rec["assignee"] = str(raw.get("to") or raw.get("assignee") or "").strip()
    rec["reviewer"] = str(raw.get("reviewer") or "").strip()
    rec["state"] = str(raw.get("state") or raw.get("status") or "open").strip().lower()
    rec["priority"] = str(raw.get("priority") or "normal").strip().lower()
    rec["ticket_ref"] = str(raw.get("ticket_ref") or "").strip()
    rec["doc_id"] = str(raw.get("doc_session_id") or raw.get("doc_id") or "").strip()
    now_iso = "1970-01-01 00:00:00 +08:00"
    rec["created_at"] = str(raw.get("created_at") or now_iso)
    rec["updated_at"] = str(raw.get("updated_at") or rec["created_at"])
    return rec


def ensure_tickets_wal_synced(ops_dir: Path) -> Path:
    """Keep `ops_dir/hot_read_index.db` synchronized with `tickets.json` via stat() check."""
    ops = Path(ops_dir).resolve()
    tpath = ops / "tickets.json"
    db_path = ops / "hot_read_index.db"
    try:
        st = tpath.stat()
        sig = (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        sig = (0, 0)

    key = str(ops)
    with _SYNC_LOCK:
        if _SYNC_STATE.get(key) == sig and db_path.is_file():
            return db_path
        idx = HotReadIndex(sqlite_path=str(db_path), enabled=True, dual_write_enabled=True)
        try:
            idx.ensure_schema()
            raw = _load_json(tpath, [])
            tlist = raw.get("tickets") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            recs = [_normalize_ticket_for_index(t) for t in (tlist or []) if isinstance(t, dict) and (t.get("id") or t.get("ticket_id"))]
            with idx._rw_tx() as con:
                con.execute("DELETE FROM tickets WHERE tenant_id=?", (_DEFAULT_TENANT,))
                con.execute("DELETE FROM ticket_payloads WHERE tenant_id=?", (_DEFAULT_TENANT,))
            if recs:
                idx.warm_tickets(_DEFAULT_TENANT, recs)
        finally:
            idx.close()
        _SYNC_STATE[key] = sig
    return db_path


def query_tickets_page(
    ops_dir: Path,
    *,
    state: str = "",
    assignee: str = "",
    priority: str = "",
    kind: str = "",
    q: str = "",
    limit: int = 50,
    cursor: str = "",
) -> dict[str, Any]:
    """Return cursor-paginated tickets from SQLite WAL hot-read index."""
    t0 = time.perf_counter()
    lim = max(1, min(int(limit or 50), 200))
    offset = decode_cursor(cursor)
    st_f, asg_f, pri_f, kind_f, q_f = (
        str(state or "").strip().lower(),
        str(assignee or "").strip(),
        str(priority or "").strip().lower(),
        str(kind or "").strip().lower(),
        str(q or "").strip(),
    )

    db_path = ensure_tickets_wal_synced(ops_dir)
    con = sqlite3.connect(str(db_path), timeout=3.0)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only=ON")
        counts_rows = con.execute(
            "SELECT state, COUNT(*) AS cnt FROM tickets WHERE tenant_id=? GROUP BY state",
            (_DEFAULT_TENANT,),
        ).fetchall()
        state_counts = {str(r["state"]): int(r["cnt"]) for r in counts_rows}

        conds = ["t.tenant_id=?"]
        params: list[Any] = [_DEFAULT_TENANT]
        if st_f and st_f != "all":
            if st_f == "active":
                conds.append("t.state NOT IN ('done','closed','cancelled','rejected','superseded','archived')")
            else:
                conds.append("t.state=?")
                params.append(st_f)
        if asg_f and asg_f != "all":
            conds.append("t.assignee=?")
            params.append(asg_f)
        if pri_f and pri_f != "all":
            conds.append("t.priority=?")
            params.append(pri_f)
        if q_f:
            like = f"%{q_f}%"
            conds.append("(t.ticket_id LIKE ? OR t.assignee LIKE ? OR t.ticket_ref LIKE ? OR p.payload_json LIKE ?)")
            params.extend([like, like, like, like])

        where_sql = " AND ".join(conds)
        join_sql = "tickets t LEFT JOIN ticket_payloads p ON p.ticket_id=t.ticket_id AND p.tenant_id=t.tenant_id"
        if kind_f and kind_f != "all":
            all_rows = con.execute(
                f"SELECT p.payload_json FROM {join_sql} WHERE {where_sql} ORDER BY t.updated_at DESC, t.ticket_id DESC",
                params,
            ).fetchall()
            matched_objs = [
                obj for r in all_rows if r["payload_json"]
                for obj in (json.loads(r["payload_json"]),)
                if (infer_ticket_kind(obj) != "standing" if kind_f == "sprint" else infer_ticket_kind(obj) == kind_f)
            ]
            total_matched = len(matched_objs)
            page_objs = matched_objs[offset : offset + lim]
            has_more = (offset + lim) < total_matched
        else:
            total_matched = int(con.execute(f"SELECT COUNT(*) FROM {join_sql} WHERE {where_sql}", params).fetchone()[0])
            rows = con.execute(
                f"SELECT p.payload_json FROM {join_sql} WHERE {where_sql} ORDER BY t.updated_at DESC, t.ticket_id DESC LIMIT ? OFFSET ?",
                [*params, lim + 1, offset],
            ).fetchall()
            has_more = len(rows) > lim
            page_objs = [json.loads(r["payload_json"]) for r in rows[:lim] if r["payload_json"]]
        items = [{
            "id": o.get("id") or o.get("ticket_id") or "", "title": o.get("title") or "",
            "state": o.get("state") or "open", "priority": o.get("priority") or "normal",
            "ticket_kind": infer_ticket_kind(o), "parent_id": str(o.get("parent_id") or ""),
            "depends_on": o.get("depends_on") if isinstance(o.get("depends_on"), list) else [],
            "to": o.get("to") or o.get("assignee") or "", "created_by": o.get("created_by") or "",
            "reviewer": o.get("reviewer") or "", "ticket_ref": o.get("ticket_ref") or "",
            "needs_boss": bool(o.get("needs_boss")), "risk_tier": o.get("risk_tier") or "",
            "updated_at": o.get("updated_at") or "", "created_at": o.get("created_at") or "",
            "status_text": str(o.get("status_text") or "")[:300], "result": str(o.get("result") or "")[:300],
        } for o in page_objs]
        next_cursor = encode_cursor(offset + lim) if has_more else ""
        return {
            "ok": True,
            "source": "sqlite_wal",
            "items": items,
            "limit": lim,
            "offset": offset,
            "total_matched": total_matched,
            "has_more": has_more,
            "next_cursor": next_cursor,
            "state_counts": state_counts,
            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }
    finally:
        con.close()


def _grade_for_score(score: int) -> str:
    if score >= 100:
        return "S"
    if score >= 40:
        return "A"
    if score >= 15:
        return "B"
    return "C"


def query_personas_page(
    ops_dir: Path,
    *,
    q: str = "",
    dept: str = "",
    grade: str = "",
    limit: int = 20,
    cursor: str = "",
) -> dict[str, Any]:
    """Return SQLite-backed paginated member personas & objective credit ledger."""
    ops = Path(ops_dir)
    lim = max(1, min(int(limit or 20), 100))
    offset = decode_cursor(cursor)
    q_low = str(q or "").strip().lower()
    dept_f = str(dept or "").strip().lower()
    grade_f = str(grade or "").strip().upper()

    db_path = ensure_tickets_wal_synced(ops)
    done_by: dict[str, int] = {}
    rev_by: dict[str, int] = {}
    con = sqlite3.connect(str(db_path), timeout=3.0)
    try:
        con.execute("PRAGMA query_only=ON")
        for ag, cnt in con.execute("SELECT assignee, COUNT(*) FROM tickets WHERE tenant_id=? AND state='done' GROUP BY assignee", (_DEFAULT_TENANT,)):
            if ag:
                done_by[str(ag)] = int(cnt)
        for rv, cnt in con.execute("SELECT reviewer, COUNT(*) FROM tickets WHERE tenant_id=? AND state='done' AND reviewer!='' GROUP BY reviewer", (_DEFAULT_TENANT,)):
            if rv:
                rev_by[str(rv)] = int(cnt)
    finally:
        con.close()

    eco = _load_json(ops / "org_ecology.json", {})
    personas = eco.get("personas") if isinstance(eco, dict) and isinstance(eco.get("personas"), dict) else {}
    merit = eco.get("merit") if isinstance(eco, dict) and isinstance(eco.get("merit"), dict) else {}
    meta_raw = _load_json(ops / "member_meta.json", {})
    members = meta_raw.get("members") if isinstance(meta_raw, dict) and isinstance(meta_raw.get("members"), dict) else (meta_raw if isinstance(meta_raw, dict) else {})

    handles = sorted({*personas.keys(), *members.keys()} - {"", "boss", "_public", "owner"})
    rows: list[dict[str, Any]] = []
    for h in handles:
        p = personas.get(h) if isinstance(personas.get(h), dict) else {}
        m = members.get(h) if isinstance(members.get(h), dict) else {}
        mr = merit.get(h) if isinstance(merit.get(h), dict) else {}
        done_c = max(int(mr.get("done", 0) or 0), done_by.get(h, 0))
        rev_c = max(int(mr.get("reviews", 0) or 0), rev_by.get(h, 0))
        score = max(int(mr.get("credit", 0) or 0), done_c * 5 + rev_c * 2)
        grd = _grade_for_score(score)
        dept_val = str(m.get("department") or p.get("department") or "").strip()
        raw_tags = p.get("specialties") or m.get("capabilities") or []
        tags = [_CAP_ZH.get(str(t).strip().lower(), str(t).strip()) for t in raw_tags if str(t).strip()]
        bio = str(p.get("bio") or p.get("persona") or m.get("role") or "").strip()
        dn = str(m.get("display_name") or h).strip()
        if dept_f and dept_f not in dept_val.lower():
            continue
        if grade_f and grd != grade_f:
            continue
        if q_low:
            hay = f"{h} {dn} {dept_val} {bio} {' '.join(tags)}".lower()
            if q_low not in hay:
                continue
        rows.append({
            "handle": h,
            "display_name": dn,
            "department": dept_val or "未分组",
            "role": str(m.get("role") or "协作伙伴"),
            "bio": bio,
            "tags": tags[:12],
            "done_count": done_c,
            "review_count": rev_c,
            "credit_score": score,
            "grade": grd,
            "updated_at": str(p.get("updated_at") or ""),
        })

    rows.sort(key=lambda x: (-x["credit_score"], -x["done_count"], x["handle"]))
    page = rows[offset : offset + lim]
    has_more = (offset + lim) < len(rows)
    return {
        "ok": True,
        "items": page,
        "total": len(rows),
        "limit": lim,
        "offset": offset,
        "has_more": has_more,
        "next_cursor": encode_cursor(offset + lim) if has_more else "",
    }


def query_alumni_page(ops_dir: Path, *, q: str = "", limit: int = 20, cursor: str = "") -> dict[str, Any]:
    """Return cursor-paginated offboarded alumni dossiers (supports list & dict alumni_archive.json)."""
    raw = _load_json(Path(ops_dir) / "alumni_archive.json", {})
    raw_al = raw.get("alumni") if isinstance(raw, dict) else None
    if isinstance(raw_al, list):
        pairs = [(str(r.get("handle") or r.get("id") or "").strip(), r) for r in raw_al if isinstance(r, dict) and str(r.get("handle") or r.get("id") or "").strip()]
    elif isinstance(raw_al, dict):
        pairs = [(str(k), v) for k, v in raw_al.items() if isinstance(v, dict)]
    else:
        pairs = [(str(k), v) for k, v in (raw.items() if isinstance(raw, dict) else []) if isinstance(v, dict)]
    q_low, lim, offset = str(q or "").strip().lower(), max(1, min(int(limit or 20), 100)), decode_cursor(cursor)
    rows: list[dict[str, Any]] = []
    for h, rec in pairs:
        bio = str((rec.get("persona") or {}).get("bio") if isinstance(rec.get("persona"), dict) else rec.get("bio") or "")
        dept = str((rec.get("meta") or {}).get("department") if isinstance(rec.get("meta"), dict) else rec.get("department") or "")
        if q_low and q_low not in f"{h} {dept} {bio}".lower():
            continue
        merit = rec.get("merit") if isinstance(rec.get("merit"), dict) else (rec.get("merit_ledger") if isinstance(rec.get("merit_ledger"), dict) else {})
        rows.append({
            "handle": h, "department": dept or "历史编组", "archived_at": str(rec.get("archived_at") or ""),
            "done_count": int(merit.get("done", merit.get("done_tickets", 0)) or 0),
            "review_count": int(merit.get("reviews", merit.get("reviewed_tickets", 0)) or 0),
            "credit_score": int(merit.get("credit", merit.get("merit_score", 0)) or 0),
            "bio": bio[:500], "workspace_path": str(rec.get("workspace_path") or f"workspaces/{h}"),
        })
    rows.sort(key=lambda x: (-x["credit_score"], x["handle"]))
    page, has_more = rows[offset : offset + lim], (offset + lim) < len(rows)
    return {"ok": True, "items": page, "total": len(rows), "limit": lim, "offset": offset, "has_more": has_more, "next_cursor": encode_cursor(offset + lim) if has_more else ""}


def query_bus_page(
    ops_dir: Path,
    *,
    recipient: str = "",
    hide_ack: bool = True,
    limit: int = 40,
    cursor: str = "",
) -> dict[str, Any]:
    """Return cursor-paginated team bus messages (newest first)."""
    raw = _load_json(Path(ops_dir) / "agent_bus_events.json", {})
    events = raw.get("events") if isinstance(raw, dict) and isinstance(raw.get("events"), list) else (raw if isinstance(raw, list) else [])
    rec_f = str(recipient or "").strip().lower()
    lim = max(1, min(int(limit or 40), 100))
    offset = decode_cursor(cursor)
    rows: list[dict[str, Any]] = []
    for ev in reversed(events):
        if not isinstance(ev, dict):
            continue
        body = str(ev.get("body") or ev.get("message") or ev.get("content") or "").strip()
        if hide_ack and len(body) < 40 and any(m in body.lower() for m in _ACK_NOISE_MARKERS):
            continue
        frm = str(ev.get("from") or ev.get("sender") or "")
        to_raw = ev.get("to") or ev.get("recipients") or []
        to_list = [str(x) for x in to_raw] if isinstance(to_raw, list) else ([str(to_raw)] if to_raw else [])
        if rec_f and rec_f != "all":
            if rec_f != frm.lower() and all(rec_f != t.lower() for t in to_list):
                continue
        rows.append({
            "seq": ev.get("seq") or ev.get("id") or "",
            "ts": str(ev.get("ts") or ev.get("created_at") or ""),
            "from": frm,
            "to": to_list,
            "body": body[:1200],
            "kind": str(ev.get("kind") or "message"),
        })
    page = rows[offset : offset + lim]
    has_more = (offset + lim) < len(rows)
    return {
        "ok": True,
        "items": page,
        "total": len(rows),
        "limit": lim,
        "offset": offset,
        "has_more": has_more,
        "next_cursor": encode_cursor(offset + lim) if has_more else "",
    }


def query_rings_summary(ops_dir: Path, *, max_months: int = 12) -> dict[str, Any]:
    """Sub-5ms SQLite WAL summary of Time-Rings monthly density + latest sessions for 1-RTT Mother Vault home."""
    ops = Path(ops_dir).resolve()
    db_path = ops.parent / "knowledge" / "lossless_archive.db"
    if not db_path.is_file():
        return {"total_sessions": 0, "total_messages": 0, "native_sessions": 0, "months": [], "recent_sessions": []}
    con = sqlite3.connect(str(db_path), timeout=2.0)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA query_only=ON")
        tot_s = int(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
        tot_m = int(con.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
        nat_s = int(
            con.execute(
                "SELECT COUNT(*) FROM sessions WHERE is_external_upload=0 AND COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash')"
            ).fetchone()[0]
        )
        m_rows = con.execute(
            """
            SELECT substr(date_str,1,7) AS ym, COUNT(*) AS cnt, MAX(title) AS sample_title
            FROM sessions
            WHERE date_str GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
              AND is_external_upload=0
              AND COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash')
            GROUP BY ym
            ORDER BY ym DESC
            LIMIT ?
            """,
            (max(1, min(int(max_months), 24)),),
        ).fetchall()
        months = [{"ym": str(r["ym"]), "count": int(r["cnt"]), "highlight": str(r["sample_title"] or "")[:80]} for r in reversed(m_rows)]
        rec_rows = con.execute(
            """
            SELECT session_id, source_platform, date_str, title, turn_count, summary
            FROM sessions
            WHERE is_external_upload=0
              AND COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash')
            ORDER BY date_str DESC, rowid DESC
            LIMIT 8
            """
        ).fetchall()
        recent = [
            {
                "session_id": str(r["session_id"]),
                "platform": str(r["source_platform"] or ""),
                "date": str(r["date_str"] or ""),
                "title": str(r["title"] or "未命名记忆")[:100],
                "turns": int(r["turn_count"] or 0),
                "summary": str(r["summary"] or "")[:180],
            }
            for r in rec_rows
        ]
        return {
            "total_sessions": tot_s,
            "total_messages": tot_m,
            "native_sessions": nat_s,
            "months": months,
            "recent_sessions": recent,
        }
    except sqlite3.Error:
        return {"total_sessions": 0, "total_messages": 0, "native_sessions": 0, "months": [], "recent_sessions": []}
    finally:
        con.close()
