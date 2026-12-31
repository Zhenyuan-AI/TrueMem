#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Built-In Ticket Lifecycle Engine (plugins/org_proactive/ticket_lifecycle_engine.py).

Implements Wave 2 system capabilities (ORCA [R-000] <=500 lines, zero hardcoding):
- S5: Full-state stale release-test auto-supersede (`open` + `blocked`) & >72h stale-blocked scanner.
- S6: Ticket taxonomy classification (`one_off` | `standing` | `bug` | `release_test`).
- S7: Native parent/child dependency (`parent_id`, `depends_on`) & `split_compound_ticket` with rollup.
- S8: Owner attention filter surfacing ONLY true 4-wall hard-L2 items.
"""

from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from core.contracts.ticket_taxonomy import classify_hard_l2_boundary, infer_ticket_kind

_CST = timezone(timedelta(hours=8))
_TERMINAL_STATES = frozenset({"done", "closed", "cancelled", "rejected", "superseded", "archived"})
_VER_RE = re.compile(r"\bv(\d+\.\d+\.\d+)\b", re.IGNORECASE)


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _parse_ts(ts_str: str) -> datetime | None:
    s = str(ts_str or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=_CST)
        except ValueError:
            continue
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=_CST)
    except ValueError:
        return None


def _load_tickets_doc(ops_dir: Path) -> tuple[Path, Any, bool, list[dict[str, Any]]]:
    tpath = Path(ops_dir) / "tickets.json"
    if not tpath.is_file():
        return tpath, [], False, []
    try:
        raw = json.loads(tpath.read_text(encoding="utf-8"))
    except Exception:
        return tpath, [], False, []
    if isinstance(raw, dict) and isinstance(raw.get("tickets"), list):
        return tpath, raw, True, raw["tickets"]
    if isinstance(raw, list):
        return tpath, raw, False, raw
    return tpath, [], False, []


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        with open(tmp, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _extract_release_project_and_ver(ticket: dict[str, Any]) -> tuple[str, str]:
    pid = str(ticket.get("project_id") or "").strip().lower()
    ver = str(ticket.get("release_version") or "").strip().lstrip("vV")
    tref = str(ticket.get("ticket_ref") or "").strip().upper()
    title = str(ticket.get("title") or "").strip()

    if not pid and tref.startswith("#RELTEST-"):
        parts = tref.split("-")
        if len(parts) >= 3:
            pid = parts[1].lower()
    if not pid:
        m = re.match(r"\[([a-z0-9_-]+)\s+v(\d+\.\d+\.\d+)", title, re.IGNORECASE)
        if m:
            pid = m.group(1).lower()
            ver = ver or m.group(2)
    if not ver:
        mv = _VER_RE.search(title)
        if mv:
            ver = mv.group(1)
    return pid, ver


def supersede_stale_release_tests(
    ops_dir: Path,
    project_id: str,
    new_version: str,
    *,
    actor: str = "system_release_dispatcher",
) -> dict[str, Any]:
    """Auto-supersede BOTH `open` AND `blocked` stale old-version release test tickets for `project_id`."""
    pid_norm = str(project_id or "").strip().lower()
    ver_norm = str(new_version or "").strip().lstrip("vV")
    if not pid_norm or not ver_norm:
        return {"ok": True, "superseded_ids": [], "count": 0}

    tpath, raw_doc, _wrapped, tlist = _load_tickets_doc(ops_dir)
    if not tlist:
        return {"ok": True, "superseded_ids": [], "count": 0}

    now = _now_cst()
    superseded_ids: list[str] = []
    for tk in tlist:
        if not isinstance(tk, dict):
            continue
        st = str(tk.get("state") or "").strip().lower()
        if st not in ("open", "blocked"):
            continue
        if infer_ticket_kind(tk) != "release_test":
            continue
        t_pid, t_ver = _extract_release_project_and_ver(tk)
        if t_pid != pid_norm:
            continue
        if t_ver and t_ver == ver_norm:
            continue
        prev_st = st
        tk["state"] = "superseded"
        tk["ticket_kind"] = "release_test"
        tk["superseded_by_version"] = ver_norm
        tk["updated_at"] = now
        note = f"自动替代：项目 {pid_norm} 已发布新版 v{ver_norm}，旧版({t_ver or 'unknown'}) {prev_st} 实测单自动关闭"
        tk["result"] = (f"{tk.get('result') or ''} | {note}").strip(" |")[:800]
        hist = tk.setdefault("history", [])
        if isinstance(hist, list):
            hist.append({"ts": now, "by": actor, "state": "superseded", "note": note})
        superseded_ids.append(str(tk.get("id") or ""))

    if superseded_ids:
        _atomic_write_json(tpath, raw_doc)
    return {"ok": True, "project_id": pid_norm, "new_version": ver_norm, "superseded_ids": superseded_ids, "count": len(superseded_ids)}


def scan_stale_blocked_tickets(
    ops_dir: Path,
    *,
    stale_hours: float = 72.0,
    now_dt: datetime | None = None,
) -> list[dict[str, Any]]:
    """Return blocked tickets older than `stale_hours` with age and remediation hint."""
    _tpath, _raw, _wrapped, tlist = _load_tickets_doc(ops_dir)
    ref_now = now_dt or datetime.now(_CST)
    stale: list[dict[str, Any]] = []
    for tk in tlist:
        if not isinstance(tk, dict):
            continue
        if str(tk.get("state") or "").strip().lower() != "blocked":
            continue
        dt = _parse_ts(str(tk.get("updated_at") or tk.get("created_at") or ""))
        if dt is None:
            continue
        age_h = round((ref_now - dt).total_seconds() / 3600.0, 1)
        if age_h >= float(stale_hours):
            kind = infer_ticket_kind(tk)
            stale.append(
                {
                    "id": str(tk.get("id") or ""),
                    "title": str(tk.get("title") or "")[:120],
                    "to": str(tk.get("to") or tk.get("assignee") or ""),
                    "ticket_kind": kind,
                    "age_hours": age_h,
                    "recommendation": "supersede_old_release" if kind == "release_test" else "split_or_archive",
                }
            )
    stale.sort(key=lambda x: -x["age_hours"])
    return stale


def split_compound_ticket(
    ops_dir: Path,
    parent_id: str,
    *,
    child_title: str,
    child_to: str,
    child_goal: str = "",
    child_acceptance: str = "",
    child_state: str = "blocked",
    child_reason: str = "",
    child_depends_on: list[str] | None = None,
    actor: str = "coordinator",
    advance_parent_state: str = "",
    parent_result: str = "",
) -> dict[str, Any]:
    """Split a blocked/external sub-item out of a compound ticket into a linked child ticket."""
    pid = str(parent_id or "").strip()
    ctitle = str(child_title or "").strip()[:140]
    cto = str(child_to or "").strip()[:64]
    cstate = str(child_state or "blocked").strip().lower()
    if not pid or not ctitle:
        raise ValueError("parent_id and child_title are required")
    if cstate not in ("open", "in_progress", "blocked", "needs_boss"):
        raise ValueError("child_state must be one of open|in_progress|blocked|needs_boss")

    tpath, raw_doc, _wrapped, tlist = _load_tickets_doc(ops_dir)
    parent = next((t for t in tlist if isinstance(t, dict) and str(t.get("id") or "") == pid), None)
    if parent is None:
        raise LookupError(f"parent ticket not found: {pid}")

    now = _now_cst()
    child_id = f"SUB-{secrets.token_hex(3).upper()}"
    deps = [str(x).strip() for x in (child_depends_on or []) if str(x).strip()]
    child: dict[str, Any] = {
        "id": child_id,
        "parent_id": pid,
        "depends_on": deps,
        "created_by": actor,
        "to": cto or str(parent.get("to") or ""),
        "assignee": cto or str(parent.get("to") or ""),
        "reviewer": str(parent.get("reviewer") or ""),
        "title": ctitle,
        "status_text": str(child_reason or f"从复合工单 {pid} 拆分出的独立追踪子项")[:800],
        "goal": str(child_goal or ctitle)[:800],
        "acceptance": str(child_acceptance or "依赖解除后完成验真并提交 review")[:600],
        "ticket_ref": str(parent.get("ticket_ref") or ""),
        "priority": str(parent.get("priority") or "normal"),
        "state": cstate,
        "created_at": now,
        "updated_at": now,
        "history": [{"ts": now, "by": actor, "state": cstate, "note": f"split_from:{pid}"}],
    }
    child["ticket_kind"] = infer_ticket_kind(child)
    tlist.append(child)

    subs = parent.setdefault("sub_ticket_ids", [])
    if isinstance(subs, list) and child_id not in subs:
        subs.append(child_id)
    parent["ticket_kind"] = infer_ticket_kind(parent)
    parent["updated_at"] = now
    p_adv = str(advance_parent_state or "").strip().lower()
    if p_adv in ("review", "in_progress", "open"):
        parent["state"] = p_adv
    if parent_result:
        parent["result"] = str(parent_result).strip()[:800]
    phist = parent.setdefault("history", [])
    if isinstance(phist, list):
        phist.append({"ts": now, "by": actor, "state": parent.get("state"), "note": f"split_child:{child_id}"})

    _atomic_write_json(tpath, raw_doc)
    progress = compute_parent_progress(tlist, pid)
    return {"ok": True, "parent_id": pid, "child_ticket": child, "parent_state": parent.get("state"), "progress": progress}


def compute_parent_progress(tickets: list[dict[str, Any]], parent_id: str) -> dict[str, Any]:
    """Compute child-ticket completion rollup for a parent ticket."""
    pid = str(parent_id or "").strip()
    children = [t for t in tickets if isinstance(t, dict) and str(t.get("parent_id") or "") == pid]
    total = len(children)
    done = sum(1 for c in children if str(c.get("state") or "").lower() in _TERMINAL_STATES)
    blocked = sum(1 for c in children if str(c.get("state") or "").lower() == "blocked")
    return {
        "parent_id": pid,
        "total_children": total,
        "done_children": done,
        "blocked_children": blocked,
        "all_done": total > 0 and done == total,
    }


def summarize_owner_attention(tickets: list[dict[str, Any]]) -> dict[str, Any]:
    """Surface ONLY true 4-wall hard-L2 items for the human owner + sprint/standing breakdown."""
    hard_l2: list[dict[str, Any]] = []
    standing_active = 0
    sprint_active = 0
    for tk in tickets:
        if not isinstance(tk, dict):
            continue
        st = str(tk.get("state") or "").strip().lower()
        if st in _TERMINAL_STATES:
            continue
        kind = infer_ticket_kind(tk)
        if kind == "standing":
            standing_active += 1
        else:
            sprint_active += 1
        boundary = classify_hard_l2_boundary(tk)
        if boundary:
            hard_l2.append(
                {
                    "id": str(tk.get("id") or ""),
                    "title": str(tk.get("title") or "")[:120],
                    "boundary": boundary,
                    "state": st,
                    "to": str(tk.get("to") or ""),
                    "updated_at": str(tk.get("updated_at") or ""),
                }
            )
    return {
        "hard_l2_tickets": hard_l2[:20],
        "hard_l2_count": len(hard_l2),
        "standing_active_count": standing_active,
        "sprint_active_count": sprint_active,
    }
