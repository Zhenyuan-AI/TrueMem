#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
System-Level 6-Layer Bot Offboarding & Lossless Alumni Archival Circuit
(plugins/org_proactive/bot_offboard_hook.py).

Triggered automatically whenever an owner revokes a Bot (/api/bots/revoke or /api/v1/members/revoke):
1. Snapshots full historical merit ledger, persona, member_meta, and last heartbeat;
2. Cleans active heartbeats.json so Task Hall attendance strip & KPI never show ghost/overdue bots;
3. Cleans active teams.json (archiving empty teams), workspace_grants.json, and org_ecology.json;
4. Reassigns or disables recurring task_schedules.json targeting the departed Bot;
5. Rebalances tickets.json (open/in_progress/review/blocked assignee -> coordinator; review tickets
   where reviewer == departed Bot -> coordinator; routine version-verify tickets -> closed);
6. Expires pending triggers for the departed Bot in agent_bus_events.json, emits a signed TBP v1
   handover notice, and writes the immutable record to ops_memory/alumni_archive.json (preserving
   workspaces/<bot>/ and completed historical tickets 100% lossless).
"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

TZ_CST = dt.timezone(dt.timedelta(hours=8))


def _now_cst() -> str:
    return dt.datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _ensure_scripts_path() -> None:
    scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _atomic_write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=f".{path.stem}_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def _resolve_coordinator(ops_dir: Path, exclude_lows: set[str]) -> str:
    raw = _load_json(ops_dir / "member_meta.json", {})
    members = raw.get("members", raw) if isinstance(raw, dict) else {}
    toks = _load_json(ops_dir / "agent_tokens.json", {})
    active_toks = {str(k).strip().lower() for k in toks.keys()} if isinstance(toks, dict) and toks else set()
    if isinstance(members, dict):
        for handle, info in members.items():
            h_low = str(handle or "").strip().lower()
            if not h_low or h_low in exclude_lows or h_low in ("boss", "master"):
                continue
            if active_toks and h_low not in active_toks:
                continue
            if isinstance(info, dict) and str(info.get("tier") or "").strip().lower() == "coordinator":
                return str(handle).strip()
    return "coordinator"


def _pop_heartbeat(ops_dir: Path, revoked_low: str) -> dict[str, Any]:
    hp = ops_dir / "heartbeats.json"
    hbs = _load_json(hp, {})
    snap: dict[str, Any] = {}
    if isinstance(hbs, dict):
        changed = False
        for k in list(hbs.keys()):
            if str(k).strip().lower() == revoked_low:
                val = hbs.pop(k)
                if isinstance(val, dict):
                    snap = val
                changed = True
        if changed:
            _atomic_write_json(hp, hbs)
    return snap


def _cleanup_teams(ops_dir: Path, revoked_low: str) -> int:
    tp = ops_dir / "teams.json"
    raw = _load_json(tp, {})
    teams = raw.get("teams", []) if isinstance(raw, dict) else []
    updated = 0
    for tm in teams:
        if not isinstance(tm, dict):
            continue
        members = tm.get("members") or []
        kept = [m for m in members if str(m or "").strip().lower() != revoked_low]
        if len(kept) != len(members):
            tm["members"] = kept
            if not kept:
                tm["active"] = False
                tm["status"] = "archived"
            updated += 1
    if updated:
        raw["updated_at"] = _now_cst()
        _atomic_write_json(tp, raw)
    return updated


def _cleanup_grants(ops_dir: Path, revoked_low: str) -> int:
    gp = ops_dir / "workspace_grants.json"
    raw = _load_json(gp, None)
    if not isinstance(raw, list):
        return 0
    kept = []
    removed = 0
    for g in raw:
        if not isinstance(g, dict):
            kept.append(g)
            continue
        grantee = str(g.get("grantee") or "").strip().lower()
        target = str(g.get("target_bot") or g.get("bot") or "").strip().lower()
        if grantee == revoked_low or target == revoked_low:
            removed += 1
            continue
        kept.append(g)
    if removed:
        _atomic_write_json(gp, kept)
    return removed


def _cleanup_schedules(ops_dir: Path, revoked_low: str, coord: str) -> int:
    sp = ops_dir / "task_schedules.json"
    raw = _load_json(sp, None)
    items = raw.get("schedules", raw) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return 0
    updated = 0
    for sc in items:
        if not isinstance(sc, dict):
            continue
        to_low = str(sc.get("to") or sc.get("assignee") or "").strip().lower()
        if to_low == revoked_low and sc.get("enabled", True):
            sc["to"] = coord
            sc["updated_at"] = _now_cst()
            updated += 1
    if updated:
        _atomic_write_json(sp, raw)
    return updated


def _rebalance_tickets(ops_dir: Path, revoked_name: str, revoked_low: str, coord: str) -> tuple[int, int, int]:
    tf = ops_dir / "tickets.json"
    raw = _load_json(tf, None)
    tickets = raw.get("tickets", raw) if isinstance(raw, dict) else raw
    if not isinstance(tickets, list):
        return 0, 0, 0
    now_s = _now_cst()
    reassigned = 0
    closed = 0
    reviewer_moved = 0
    for t in tickets:
        if not isinstance(t, dict):
            continue
        st = str(t.get("state") or "").strip().lower()
        if st not in ("open", "in_progress", "review", "blocked"):
            continue
        to_low = str(t.get("to") or t.get("assignee") or "").strip().lower()
        rev_low = str(t.get("reviewer") or "").strip().lower()
        if to_low == revoked_low:
            title = str(t.get("title") or "")
            if "核验工单" in title or "升级核验" in title:
                t["state"] = "done"
                t["updated_at"] = now_s
                t["result"] = f"成员 {revoked_name} 已退场归档，系统自动关闭其版本核验单。"
                closed += 1
            else:
                t["to"] = coord
                t["assignee"] = coord
                if st == "blocked":
                    t["state"] = "open"
                t["updated_at"] = now_s
                t["result"] = f"成员 {revoked_name} 已退场归档，系统自动转交协调席 {coord} 承接。"
                reassigned += 1
        elif rev_low == revoked_low:
            t["reviewer"] = coord
            t["updated_at"] = now_s
            reviewer_moved += 1
    if reassigned or closed or reviewer_moved:
        _atomic_write_json(tf, raw)
    return reassigned, closed, reviewer_moved


def _expire_bus_triggers(ops_dir: Path, revoked_low: str) -> int:
    bp = ops_dir / "agent_bus_events.json"
    raw = _load_json(bp, None)
    if not isinstance(raw, dict) or not isinstance(raw.get("events"), list):
        return 0
    expired = 0
    for ev in raw["events"]:
        if not isinstance(ev, dict):
            continue
        rs_map = ev.get("recipient_states")
        if isinstance(rs_map, dict):
            rec = rs_map.get(revoked_low)
            if isinstance(rec, dict) and rec.get("state") in ("queued", "delivered"):
                rec["state"] = "expired"
                rec["note"] = "recipient_offboarded"
                expired += 1
    if expired:
        _atomic_write_json(bp, raw)
    return expired


def _compute_merit_snapshot(ops_dir: Path, revoked_low: str) -> dict[str, Any]:
    try:
        _ensure_scripts_path()
        import org_ecology  # type: ignore

        all_merit = org_ecology.compute_merit_ledger(ops_dir, active_only=False)
        return dict(all_merit.get(revoked_low) or {})
    except Exception:
        return {}


def _archive_ecology_and_alumni(
    ops_dir: Path,
    revoked_name: str,
    revoked_low: str,
    meta_snapshot: dict[str, Any] | None,
    hb_snapshot: dict[str, Any],
    merit_snapshot: dict[str, Any],
    handover: dict[str, Any],
) -> bool:
    eco_p = ops_dir / "org_ecology.json"
    eco_snapshot: dict[str, Any] = {}
    eco = _load_json(eco_p, None)
    if isinstance(eco, dict):
        eco_changed = False
        for section in ("personas", "members", "profiles", "credit_ledger", "merit_bonuses"):
            bucket = eco.get(section)
            if isinstance(bucket, dict):
                for k in list(bucket.keys()):
                    if str(k).strip().lower() == revoked_low:
                        eco_snapshot[section] = bucket.pop(k)
                        eco_changed = True
        if eco_changed:
            eco["updated_at"] = _now_cst()
            _atomic_write_json(eco_p, eco)

    alumni_p = ops_dir / "alumni_archive.json"
    store = _load_json(alumni_p, {"version": 1, "updated_at": "", "alumni": []})
    if not isinstance(store, dict) or not isinstance(store.get("alumni"), list):
        store = {"version": 1, "updated_at": "", "alumni": []}
    prev = next(
        (a for a in store["alumni"] if isinstance(a, dict) and str(a.get("handle") or "").strip().lower() == revoked_low),
        {},
    )
    record = {
        "handle": revoked_name,
        "archived_at": _now_cst(),
        "status": "alumni_archived",
        "workspace_preserved": f"workspaces/{revoked_name}",
        "member_meta": meta_snapshot if isinstance(meta_snapshot, dict) and meta_snapshot else prev.get("member_meta", {}),
        "last_heartbeat": hb_snapshot or prev.get("last_heartbeat", {}),
        "merit_ledger": merit_snapshot or prev.get("merit_ledger", {}),
        "ecology_snapshot": eco_snapshot or prev.get("ecology_snapshot", {}),
        "handover": handover,
    }
    alumni_list = [
        a for a in store["alumni"]
        if not (isinstance(a, dict) and str(a.get("handle") or "").strip().lower() == revoked_low)
    ]
    alumni_list.append(record)
    store["updated_at"] = _now_cst()
    store["alumni"] = alumni_list
    _atomic_write_json(alumni_p, store)
    return True


def _notify_bus(ops_dir: Path, revoked_name: str, coord: str, reassigned: int, closed: int) -> bool:
    try:
        _ensure_scripts_path()
        import agent_bus  # type: ignore

        res = agent_bus.send_bus_event(
            ops_dir,
            sender="boss",
            to=["all"],
            intent="notify",
            topic=f"【系统自动退场归档】成员 {revoked_name} 已转入历史伙伴档案",
            message=(
                f"系统已完成 {revoked_name} 全链路退场归档：画像、履约信用账本与考勤已完整存入 alumni_archive.json，"
                f"历史子仓无损保留；已移出在役考勤/团队/生态，关闭 {closed} 张核验单并将 {reassigned} 张工单转交 {coord}。"
            ),
            fire_webhooks=False,
        )
        return bool(res.get("ok"))
    except Exception:
        return False


def on_bot_revoked(
    ops_dir: Path | str,
    revoked_name: str,
    *,
    meta_snapshot: dict[str, Any] | None = None,
    emit_bus: bool = True,
) -> dict[str, Any]:
    """Execute the full 6-layer lossless offboarding & alumni archival circuit."""
    ops = Path(ops_dir)
    name = str(revoked_name or "").strip()
    low = name.lower()
    if not low or low in ("boss", "master"):
        return {"ok": False, "skipped": True}
    merit_snap = _compute_merit_snapshot(ops, low)
    hb_snap = _pop_heartbeat(ops, low)
    coord = _resolve_coordinator(ops, {low})
    teams_updated = _cleanup_teams(ops, low)
    grants_revoked = _cleanup_grants(ops, low)
    schedules_moved = _cleanup_schedules(ops, low, coord)
    reassigned, closed, reviewer_moved = _rebalance_tickets(ops, name, low, coord)
    bus_expired = _expire_bus_triggers(ops, low)
    handover = {
        "coordinator": coord,
        "teams_updated": teams_updated,
        "grants_revoked": grants_revoked,
        "schedules_moved": schedules_moved,
        "tickets_reassigned": reassigned,
        "tickets_closed": closed,
        "reviewer_reassigned": reviewer_moved,
        "bus_triggers_expired": bus_expired,
    }
    alumni_archived = _archive_ecology_and_alumni(ops, name, low, meta_snapshot, hb_snap, merit_snap, handover)
    bus_ok = _notify_bus(ops, name, coord, reassigned, closed) if emit_bus else False
    return {
        "ok": True,
        "revoked_bot": name,
        "alumni_archived": alumni_archived,
        **handover,
        "bus_notified": bus_ok,
    }
