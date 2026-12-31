#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-Token Cloud-to-Local R&D Direct Inbox Queue
(plugins/org_proactive/cloud_inbox_queue.py).

Collects two classes of actionable upstream R&D items from `ops_memory/tickets.json`
without invoking any LLM:
1. Owner phone-chat feature/improvement ideas submitted via any cloud partner
   (`ticket_ref` starting with `#IDEA`, `#REQ`, or `#FEAT`, excluding L2/owner-gated items);
2. Peer-verified release defects (`#BUG-<PROJECT>*` that passed independent reproduction).

Groups unacknowledged items by `project_id` for deterministic routing to local dedicated
developer windows, and records delivery acknowledgements in `ops_memory/cloud_inbox_cursor.json`.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from plugins.org_proactive.release_feedback_digest import _bug_fingerprint, _is_peer_verified_bug
from plugins.org_proactive.release_hub import list_release_projects

_CST = timezone(timedelta(hours=8))
_IDEA_PREFIXES = ("#IDEA", "#REQ", "#FEAT")
_NOISE_TITLE_TOKENS = ("每日打卡", "巡检汇总", "挂起池", "自生成", "计数口径", "实测·", "升级核验")
_REJECT_MARKERS = ("打回", "退回", "驳回", "未过", "未通过", "不通过", "补齐后重交", "重交review")


def _latest_rejection_sig(ticket: dict[str, Any], dev_handles: set[str]) -> str:
    """Return a versioned rejection timestamp when an independent reviewer pushed a dev ticket back."""
    st = str(ticket.get("state") or "").strip().lower()
    if st not in ("in_progress", "open"):
        return ""
    hist = ticket.get("history") if isinstance(ticket.get("history"), list) else []
    for h in reversed(hist):
        if not isinstance(h, dict):
            continue
        by_l = str(h.get("by") or "").strip().lower()
        hst = str(h.get("state") or "").strip().lower()
        if by_l and by_l not in dev_handles and hst in ("in_progress", "open"):
            return str(h.get("ts") or ticket.get("updated_at") or "rev")[:19].replace(" ", "T")
        if by_l in dev_handles and hst == "review":
            break
    res = str(ticket.get("result") or "")
    if st == "in_progress" and any(m in res for m in _REJECT_MARKERS):
        return str(ticket.get("updated_at") or "rev")[:19].replace(" ", "T")
    return ""


def _dev_inbox_handles(ops_dir: Path) -> set[str]:
    """Derive local R&D coordinator handles dynamically from member_meta.json (zero hardcoded IDs).

    Explicitly excludes cloud business-organ coordinators (e.g. O1~O7 departments) so:
    1) Outbound audit/QA tickets assigned to cloud coordinators never bounce back to local dev;
    2) Cloud coordinators peer-verifying executor bug tickets are not misclassified as local dev closers.
    """
    meta_raw = _load_json(Path(ops_dir) / "member_meta.json", {})
    members = (
        meta_raw.get("members")
        if isinstance(meta_raw, dict) and isinstance(meta_raw.get("members"), dict)
        else (meta_raw if isinstance(meta_raw, dict) else {})
    )
    out: set[str] = {"coordinator"}
    for h, ent in members.items():
        if not isinstance(ent, dict):
            continue
        tier = str(ent.get("tier") or "").strip().lower()
        caps = {str(c).strip().lower() for c in (ent.get("capabilities") or [])}
        role_txt = str(ent.get("role") or "").lower()
        dept_txt = str(ent.get("department") or "").strip().lower()
        is_cloud_organ = bool(re.match(r"^o\d+", dept_txt))
        is_local_chassis = dept_txt.startswith("k0") or "总装" in role_txt or "底盘" in role_txt
        if (
            tier == "dev_coordinator"
            or "dev_inbox_owner" in caps
            or "local_dev" in caps
            or (tier == "coordinator" and (is_local_chassis or (not is_cloud_organ and "总管协调" in role_txt)))
        ):
            out.add(str(h).strip().lower())
    return out


def _parse_cst_ts(raw: str) -> datetime | None:
    s = str(raw or "").strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            dt = datetime.strptime(s, fmt)
            return dt if dt.tzinfo else dt.replace(tzinfo=_CST)
        except ValueError:
            continue
    return None


def get_sentinel_health(ops_dir: Path, *, stale_minutes: int = 45) -> dict[str, Any]:
    """Check whether the local sentinel has polled the cloud inbox within `stale_minutes`."""
    cursor_raw = _load_json(Path(ops_dir) / "cloud_inbox_cursor.json", {})
    last_polled = str(cursor_raw.get("last_polled_at") or "").strip() if isinstance(cursor_raw, dict) else ""
    last_by = str(cursor_raw.get("last_polled_by") or "").strip() if isinstance(cursor_raw, dict) else ""
    dt = _parse_cst_ts(last_polled)
    if dt is None:
        return {
            "status": "never_polled",
            "alert": True,
            "last_polled_at": "",
            "last_polled_by": last_by,
            "minutes_since_poll": None,
            "stale_threshold_minutes": int(stale_minutes),
        }
    mins = max(0.0, (datetime.now(_CST) - dt.astimezone(_CST)).total_seconds() / 60.0)
    is_stale = mins > float(stale_minutes)
    return {
        "status": "stale" if is_stale else "online",
        "alert": is_stale,
        "last_polled_at": last_polled,
        "last_polled_by": last_by,
        "minutes_since_poll": round(mins, 1),
        "stale_threshold_minutes": int(stale_minutes),
    }


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _infer_project_id(ticket: dict[str, Any], known_projects: dict[str, dict[str, Any]]) -> str:
    explicit = str(ticket.get("project_id") or "").strip().lower()
    if explicit and re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,39}", explicit):
        return explicit

    known_sorted = sorted(known_projects.keys(), key=len, reverse=True)
    tref = str(ticket.get("ticket_ref") or "").strip().upper()
    unregistered_cand = ""
    m = re.match(r"^#(?:IDEA|REQ|FEAT|BUG)-([A-Z0-9_-]+?)(?:-V[0-9A-Z._+-]+)?$", tref)
    if m:
        cand = m.group(1).strip().lower()
        if cand in known_projects:
            return cand
        for pid in known_sorted:
            if cand.startswith(f"{pid}-") or cand.startswith(f"{pid}_"):
                return pid
        if re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,39}", cand):
            unregistered_cand = cand

    hay = f"{ticket.get('title', '')} {ticket.get('goal', '')} {ticket.get('status_text', '')}".lower()
    for pid in known_sorted:
        if pid == "truemem":
            continue
        pinfo = known_projects.get(pid) or {}
        dname = str(pinfo.get("display_name") or "").lower()
        aliases = [str(a).strip().lower() for a in (pinfo.get("aliases") or []) if str(a).strip()]
        if pid in hay or (dname and dname in hay) or any(al in hay for al in aliases):
            return pid
    if unregistered_cand and not known_projects:
        return unregistered_cand
    return "truemem"


def _is_l2_gated(ticket: dict[str, Any]) -> bool:
    if bool(ticket.get("needs_boss")):
        return True
    st = str(ticket.get("state") or "").strip().lower()
    if st in ("needs_boss", "blocked"):
        return True
    to_low = str(ticket.get("to") or ticket.get("assignee") or "").strip().lower()
    if to_low in ("boss", "owner", "master"):
        return True
    rt = str(ticket.get("risk_tier") or "").strip().lower()
    return any(k in rt for k in ("l2", "boss", "owner"))


def _triager_handles(ops_dir: Path) -> set[str]:
    meta_raw = _load_json(Path(ops_dir) / "member_meta.json", {})
    members = meta_raw.get("members") if isinstance(meta_raw, dict) and isinstance(meta_raw.get("members"), dict) else (meta_raw if isinstance(meta_raw, dict) else {})
    out: set[str] = {"owner", "coordinator"}
    for h, ent in members.items():
        if not isinstance(ent, dict):
            continue
        tier = str(ent.get("tier") or "").strip().lower()
        caps = {str(c).strip().lower() for c in (ent.get("capabilities") or [])}
        ftags = {str(f).strip().lower() for f in (ent.get("function_tags") or [])}
        if tier in ("reviewer", "coordinator", "owner") or "ticket_verifier" in caps or "peer_review_audit" in ftags:
            out.add(str(h).strip().lower())
    return out


def poll_cloud_dev_inbox(
    ops_dir: Path,
    *,
    polled_by: str = "",
    record_heartbeat: bool = False,
) -> dict[str, Any]:
    """Return unacknowledged `#IDEA-*`, verified `#BUG-*`, `#PR-*`, and direct-assigned dev tickets grouped by `project_id`."""
    ops = Path(ops_dir)
    projs_list = list_release_projects(ops)
    known_projects = {str(p.get("project_id") or ""): p for p in projs_list if p.get("project_id")}
    triagers = _triager_handles(ops)
    dev_handles = _dev_inbox_handles(ops)

    cursor_p = ops / "cloud_inbox_cursor.json"
    cursor_raw = _load_json(cursor_p, {"version": 1, "acked": {}})
    if not isinstance(cursor_raw, dict):
        cursor_raw = {"version": 1, "acked": {}}
    acked_map = cursor_raw.get("acked") if isinstance(cursor_raw.get("acked"), dict) else {}
    now_str = _now_cst()
    if record_heartbeat:
        cursor_raw.setdefault("version", 1)
        cursor_raw.setdefault("acked", acked_map)
        cursor_raw["last_polled_at"] = now_str
        if polled_by:
            cursor_raw["last_polled_by"] = str(polled_by).strip()[:48]
        _atomic_write_json(cursor_p, cursor_raw)

    tks_raw = _load_json(ops / "tickets.json", [])
    tlist = tks_raw.get("tickets") if isinstance(tks_raw, dict) else (tks_raw if isinstance(tks_raw, list) else [])

    by_project: dict[str, list[dict[str, Any]]] = {}
    bug_dedup: dict[str, dict[str, Any]] = {}
    item_keys: list[str] = []
    handled_tids: set[str] = set()

    for t in (tlist or []):
        if not isinstance(t, dict):
            continue
        tid = str(t.get("id") or "").strip()
        if not tid:
            continue
        tref = str(t.get("ticket_ref") or "").strip().upper()
        st = str(t.get("state") or "open").strip().lower()
        if st in ("closed", "cancelled", "superseded"):
            continue

        # 1. Owner phone-chat idea / requirement tickets (#IDEA-*, #REQ-*, #FEAT-*)
        if any(tref.startswith(pfx) for pfx in _IDEA_PREFIXES):
            if st == "done" or _is_l2_gated(t):
                continue
            ikey = f"idea:{tid}"
            if ikey in acked_map:
                continue
            pid = _infer_project_id(t, known_projects)
            item = {
                "item_key": ikey,
                "kind": "owner_idea",
                "project_id": pid,
                "ticket_id": tid,
                "ticket_ref": tref,
                "submitted_via_bot": str(t.get("created_by") or ""),
                "title": str(t.get("title") or "").strip(),
                "summary": str(t.get("status_text") or "").strip()[:800],
                "goal": str(t.get("goal") or "").strip()[:1000],
                "acceptance": str(t.get("acceptance") or "").strip()[:600],
                "priority": str(t.get("priority") or "high"),
                "created_at": str(t.get("created_at") or ""),
            }
            by_project.setdefault(pid, []).append(item)
            item_keys.append(ikey)
            continue

        # 2. Peer-verified OR reviewer/coordinator-triaged release defects (#BUG-*)
        creator_low = str(t.get("created_by") or "").strip().lower()
        is_triaged_open_bug = (
            tref.startswith("#BUG")
            and st in ("open", "in_progress")
            and creator_low in triagers
            and not _is_l2_gated(t)
        )
        res_txt = str(t.get("result") or "")
        res_low = res_txt.lower()
        closer_low = str(t.get("closed_by") or t.get("updated_by") or "").strip().lower()
        hist_entries = t.get("history") if isinstance(t.get("history"), list) else []
        dev_submitted_review = any(
            isinstance(h, dict)
            and str(h.get("by") or "").strip().lower() in dev_handles
            and str(h.get("state") or "").strip().lower() in ("review", "done")
            for h in hist_entries
        )
        already_fixed_done = st in ("done", "review") and (
            closer_low in dev_handles
            or dev_submitted_review
            or any(
                k in res_low
                for k in (
                    "已修复",
                    "已闭环",
                    "已上线",
                    "已同步公开开源仓",
                    "复核通过",
                    "关单 done",
                    "核验通过",
                    "验收通过",
                    "fixed",
                    "resolved",
                    "published",
                    "patched",
                    "merged",
                    "commit ",
                )
            )
        )
        if tref.startswith("#BUG") and not already_fixed_done and (_is_peer_verified_bug(t) or is_triaged_open_bug):
            handled_tids.add(tid)
            pid = _infer_project_id(t, known_projects)
            fp = _bug_fingerprint(pid, str(t.get("title") or ""))
            ikey = f"bug:{pid}:{fp}"
            if ikey in acked_map:
                continue
            grp = bug_dedup.get(ikey)
            if grp is None:
                grp = {
                    "item_key": ikey,
                    "kind": "verified_bug",
                    "project_id": pid,
                    "fingerprint": fp,
                    "version": str(t.get("release_version") or "").strip(),
                    "ticket_ids": [tid],
                    "submitted_via_bot": str(t.get("created_by") or ""),
                    "verified_by": str(t.get("verified_by") or t.get("reviewer") or ""),
                    "title": str(t.get("title") or "").strip(),
                    "summary": str(t.get("status_text") or "").strip()[:800],
                    "goal": str(t.get("goal") or "").strip()[:1000],
                    "verification_result": str(t.get("result") or "").strip()[:600],
                    "priority": str(t.get("priority") or "normal"),
                }
                bug_dedup[ikey] = grp
                by_project.setdefault(pid, []).append(grp)
                item_keys.append(ikey)
            elif tid not in grp["ticket_ids"]:
                grp["ticket_ids"].append(tid)

        # 3. Cloud partner code PR submissions (#PR-MERGE) ready for local review & merge
        if tref.startswith("#PR-") and st in ("open", "in_progress", "review") and not _is_l2_gated(t):
            ikey = f"pr:{tid}"
            if ikey in acked_map:
                continue
            pid = _infer_project_id(t, known_projects)
            item = {
                "item_key": ikey,
                "kind": "partner_pr",
                "project_id": pid,
                "ticket_id": tid,
                "ticket_ref": tref,
                "submitted_via_bot": str(t.get("created_by") or ""),
                "title": str(t.get("title") or "").strip(),
                "summary": str(t.get("status_text") or "").strip()[:800],
                "goal": str(t.get("goal") or "").strip()[:1000],
                "acceptance": str(t.get("acceptance") or "").strip()[:600],
                "priority": str(t.get("priority") or "normal"),
                "created_at": str(t.get("created_at") or ""),
            }
            by_project.setdefault(pid, []).append(item)
            item_keys.append(ikey)
            continue

        # 4. Reviewer-rejected dev tickets (versioned key so re-rejections ALWAYS re-wake local dev)
        to_low = str(t.get("to") or t.get("assignee") or "").strip().lower()
        rev_low = str(t.get("reviewer") or "").strip().lower()
        title_str = str(t.get("title") or "").strip()
        is_standing = (
            bool(t.get("is_persistent_duty"))
            or str(t.get("ticket_kind") or "").strip().lower() == "standing"
            or tref.startswith(("#LONG-TERM", "#PMO", "#SITE-OWN", "#RELTEST", "#TEST-"))
            or any(m in title_str for m in ("长期", "常驻"))
        )
        rej_sig = _latest_rejection_sig(t, dev_handles) if (to_low in dev_handles and not is_standing and not _is_l2_gated(t)) else ""
        if rej_sig:
            ikey = f"rejected:{tid}:{rej_sig}"
            if ikey not in acked_map:
                pid = _infer_project_id(t, known_projects)
                by_project.setdefault(pid, []).append({
                    "item_key": ikey, "kind": "reviewer_rejected", "project_id": pid, "ticket_id": tid,
                    "ticket_ref": tref, "submitted_via_bot": str(t.get("reviewer") or t.get("created_by") or ""),
                    "title": title_str, "summary": str(t.get("result") or t.get("status_text") or "")[:800],
                    "goal": str(t.get("goal") or "")[:800], "priority": "high", "created_at": str(t.get("updated_at") or ""),
                })
                item_keys.append(ikey)
            continue

        # 5. Catch-all for direct dev-assigned actionable bug/PR/audit/fix tickets (closes executor-#BUG & #AUDIT cracks)
        if (
            tid not in handled_tids
            and not tref.startswith("#PR-")
            and not is_standing
            and to_low in dev_handles
            and st in ("open", "review")
            and not _is_l2_gated(t)
            and not any(nt in title_str for nt in _NOISE_TITLE_TOKENS)
            and (
                tref.startswith("#BUG")
                or any(k in title_str.lower() for k in ("bug", "缺陷", "漏洞", "口径不符", "[pr", "pr-merge", "修复", "竞态", "加固", "校验", "回归"))
            )
        ):
            ikey = f"direct:{tid}"
            if ikey in acked_map:
                continue
            pid = _infer_project_id(t, known_projects)
            by_project.setdefault(pid, []).append({
                "item_key": ikey, "kind": "direct_dev_ticket", "project_id": pid, "ticket_id": tid,
                "ticket_ref": tref, "submitted_via_bot": str(t.get("created_by") or ""), "title": title_str,
                "summary": str(t.get("status_text") or "").strip()[:800], "goal": str(t.get("goal") or "").strip()[:1000],
                "acceptance": str(t.get("acceptance") or "").strip()[:600], "priority": str(t.get("priority") or "normal"),
                "created_at": str(t.get("created_at") or ""),
            })
            item_keys.append(ikey)
            continue

        # 6. Partner submissions awaiting independent review by local dev (reviewer in dev_handles)
        if st == "review" and rev_low in dev_handles and to_low not in dev_handles and not is_standing and not _is_l2_gated(t):
            upd_sig = str(t.get("updated_at") or "rev")[:19].replace(" ", "T")
            ikey = f"review_for_dev:{tid}:{upd_sig}"
            if ikey not in acked_map:
                pid = _infer_project_id(t, known_projects)
                by_project.setdefault(pid, []).append({
                    "item_key": ikey, "kind": "pending_dev_review", "project_id": pid, "ticket_id": tid,
                    "ticket_ref": tref, "submitted_via_bot": str(t.get("to") or t.get("created_by") or ""),
                    "title": title_str, "summary": str(t.get("result") or t.get("status_text") or "")[:800],
                    "goal": str(t.get("acceptance") or t.get("goal") or "")[:800], "priority": str(t.get("priority") or "normal"),
                    "created_at": str(t.get("updated_at") or ""),
                })
                item_keys.append(ikey)
            continue

    return {
        "ok": True,
        "has_new": len(item_keys) > 0,
        "total_new": len(item_keys),
        "project_count": len(by_project),
        "item_keys": item_keys,
        "by_project": by_project,
        "polled_at": now_str,
        "sentinel_health": get_sentinel_health(ops),
    }


def ack_cloud_dev_inbox(
    ops_dir: Path,
    item_keys: list[str],
    *,
    dispatched_by: str = "local_gate",
) -> dict[str, Any]:
    """Mark `item_keys` as delivered to local developer windows so subsequent polls skip them."""
    ops = Path(ops_dir)
    cursor_p = ops / "cloud_inbox_cursor.json"
    raw = _load_json(cursor_p, {"version": 1, "acked": {}})
    if not isinstance(raw, dict) or not isinstance(raw.get("acked"), dict):
        raw = {"version": 1, "acked": {}}

    now = _now_cst()
    newly_acked: list[str] = []
    for k in (item_keys or []):
        ks = str(k or "").strip()
        if not ks or len(ks) > 120:
            continue
        if ks not in raw["acked"]:
            newly_acked.append(ks)
        raw["acked"][ks] = {"acked_at": now, "dispatched_by": str(dispatched_by or "local_gate")[:48]}

    raw["updated_at"] = now
    _atomic_write_json(cursor_p, raw)
    return {
        "ok": True,
        "newly_acked_count": len(newly_acked),
        "newly_acked": newly_acked,
        "total_acked_ledger": len(raw["acked"]),
        "updated_at": now,
    }
