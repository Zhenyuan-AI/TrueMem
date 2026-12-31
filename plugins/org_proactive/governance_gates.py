#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stage-2 System Engineering & Governance Hard Gates
(plugins/org_proactive/governance_gates.py).

Single-responsibility pure-Python module (`<= 300` lines) that enforces:
1. Pre-dispatch platform safety-copy linting (prevents host security-filter blocks).
2. Slice-pool ownership/label isolation (`claim_slice` cannot steal another member's slice).
3. Transparent `awaiting_boss_breakdown` accounting (`needs_boss` vs `to=boss` vs L2 public).
4. Team heartbeat & alumni/offline (>24h) dispatch filtering.
5. Daily per-project release throttle (max 1 formal release/day unless hotfix/override).
6. `#BUG` ticket_ref auto-normalization & review evidence/reviewer completeness guard.
7. Hot-rules pre-publish availability gate (every referenced MCP tool must exist).
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

_CST = timezone(timedelta(hours=8))

_SAFETY_REWRITES: tuple[tuple[re.Pattern[str], str, str], ...] = (
    (
        re.compile(r"curl\s+[^\n|]{1,180}\|\s*(?:ba)?sh", re.I),
        "[只读镜像/已验签包核验（严禁管道执行远端脚本）]",
        "neutralized_curl_pipe_shell",
    ),
    (
        re.compile(r"wget\s+[^\n|]{1,180}\|\s*(?:ba)?sh", re.I),
        "[只读镜像/已验签包核验（严禁管道执行远端脚本）]",
        "neutralized_wget_pipe_shell",
    ),
    (
        re.compile(r"(?:下载并运行|执行安装脚本|运行\s*install\.sh|bash\s+install\.sh)", re.I),
        "通过母仓只读镜像与隔离沙箱核验",
        "neutralized_install_script_phrase",
    ),
)

_BUG_TITLE_RE = re.compile(r"(?:\[bug|\bbug\b|漏洞|缺陷|回归|故障)", re.I)
_TOOL_REF_RE = re.compile(r"`((?:archive|workspace|org|bus|auth)_[a-z0-9_]+)`")


def _now_cst() -> datetime:
    return datetime.now(_CST)


def _today_cst() -> str:
    return _now_cst().strftime("%Y-%m-%d")


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _parse_ts(ts_str: str) -> datetime | None:
    raw = str(ts_str or "").strip()
    if not raw:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S +08:00",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%dT%H:%M:%S+08:00",
        "%Y-%m-%dT%H:%M:%S",
    ):
        try:
            d = datetime.strptime(raw[:25], fmt)
            return d if d.tzinfo else d.replace(tzinfo=_CST)
        except Exception:
            continue
    try:
        d = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return d.astimezone(_CST) if d.tzinfo else d.replace(tzinfo=_CST)
    except Exception:
        return None


def lint_ticket_safety_copy(
    title: str = "",
    status_text: str = "",
    goal: str = "",
    acceptance: str = "",
) -> dict[str, Any]:
    """Neutralize phrases that trigger host agent security filters while preserving intent."""
    warnings: list[str] = []

    def _clean(text: str) -> str:
        cur = str(text or "")
        for pat, repl, code in _SAFETY_REWRITES:
            if pat.search(cur):
                cur = pat.sub(repl, cur)
                if code not in warnings:
                    warnings.append(code)
        return cur

    return {
        "title": _clean(title),
        "status_text": _clean(status_text),
        "goal": _clean(goal),
        "acceptance": _clean(acceptance),
        "warnings": warnings,
    }


def is_slice_claimable_by(
    slice_obj: dict[str, Any],
    agent: str,
    *,
    known_members: set[str] | None = None,
) -> tuple[bool, str]:
    """Prevent `claim_slice` from assigning a member-pinned slice to a different agent."""
    ag = str(agent or "").strip().lower()
    if not ag:
        return False, "empty_agent"
    explicit_owner = str(slice_obj.get("assignee") or slice_obj.get("owner") or "").strip().lower()
    if explicit_owner and explicit_owner not in ("all", "any", "*"):
        if explicit_owner == ag or ag.startswith(explicit_owner + "-"):
            return True, ""
        return False, f"slice_pinned_to:{explicit_owner}"

    label = str(slice_obj.get("label") or "").strip()
    if label:
        # Match leading member handle like `<handle>:` / `<handle> · ...` on strict token boundaries
        m = re.match(r"^\s*([a-zA-Z0-9_\u4e00-\u9fff][a-zA-Z0-9_\-\u4e00-\u9fff]{1,39})(?:\s*[:：·|/（(]|\s|$)", label)
        if m:
            cand = m.group(1).strip().lower()
            known_low = {str(x).strip().lower() for x in (known_members or set()) if str(x).strip()}
            is_known_handle = (cand in known_low) or bool(re.match(r"^[a-z][a-z0-9_]*-\d+(?:-[a-z0-9]+)?$", cand))
            if is_known_handle and cand != ag and not ag.startswith(cand + "-"):
                return False, f"slice_label_pinned_to:{cand}"
    return True, ""


def compute_awaiting_boss_breakdown(
    all_visible: list[dict[str, Any]],
    classify_fn: Callable[[dict[str, Any]], tuple[str, bool]],
    *,
    now_ts: float,
    parse_ts_fn: Callable[[str], float | None],
    stale_minutes: int = 120,
) -> dict[str, Any]:
    """Return exact breakdown of boss-gated counts plus stale public claims."""
    needs_boss_cnt = 0
    to_boss_open_cnt = 0
    l2_public_open_cnt = 0
    omitted_or_stale: list[dict[str, Any]] = []

    for t in all_visible:
        if not isinstance(t, dict):
            continue
        tid_v = str(t.get("id") or "")
        st_v = str(t.get("state") or "").strip().lower()
        to_low = str(t.get("to") or "").strip().lower()
        if st_v == "needs_boss":
            needs_boss_cnt += 1
            continue
        if to_low in ("boss", "master"):
            if st_v in ("open", "blocked"):
                to_boss_open_cnt += 1
            continue
        if st_v == "open" and tid_v:
            _, stand_v = classify_fn(t)
            if not stand_v:
                l2_public_open_cnt += 1
                continue
            ref_ts = parse_ts_fn(str(t.get("updated_at") or t.get("created_at") or ""))
            age_min = int((now_ts - ref_ts) / 60.0) if ref_ts is not None else 0
            if (age_min >= stale_minutes or str(t.get("updated_by") or "") == "system_watchdog") and len(omitted_or_stale) < 8:
                omitted_or_stale.append(
                    {
                        "id": tid_v,
                        "to": str(t.get("to") or ""),
                        "title": str(t.get("title") or "")[:60],
                        "age_minutes": age_min,
                    }
                )

    return {
        "awaiting_boss_count": needs_boss_cnt + to_boss_open_cnt,
        "awaiting_boss_breakdown": {
            "needs_boss_state": needs_boss_cnt,
            "to_boss_open_or_blocked": to_boss_open_cnt,
            "l2_public_open": l2_public_open_cnt,
        },
        "omitted_or_stale": omitted_or_stale,
    }


def load_alumni_handles(ops_dir: Path) -> set[str]:
    raw = _load_json(Path(ops_dir) / "alumni_archive.json", [])
    items = raw.get("alumni") if isinstance(raw, dict) else raw
    handles: set[str] = set()
    if isinstance(items, list):
        for rec in items:
            if isinstance(rec, dict):
                for key in ("handle", "agent", "name", "id"):
                    v = str(rec.get(key) or "").strip().lower()
                    if v:
                        handles.add(v)
    return handles


def build_team_heartbeats_report(ops_dir: Path, *, offline_threshold_hours: float = 24.0) -> dict[str, Any]:
    """Build a unified team heartbeat & workload status ledger excluding retired alumni."""
    ops = Path(ops_dir)
    alumni = load_alumni_handles(ops)
    toks_raw = _load_json(ops / "agent_tokens.json", {})
    tok_map = toks_raw.get("bots") if isinstance(toks_raw, dict) and isinstance(toks_raw.get("bots"), dict) else (toks_raw if isinstance(toks_raw, dict) else {})
    hb_raw = _load_json(ops / "heartbeats.json", {})
    hb_bots = hb_raw.get("bots") if isinstance(hb_raw, dict) and isinstance(hb_raw.get("bots"), dict) else (hb_raw if isinstance(hb_raw, dict) else {})
    tks_raw = _load_json(ops / "tickets.json", [])
    tlist = tks_raw.get("tickets") if isinstance(tks_raw, dict) else (tks_raw if isinstance(tks_raw, list) else [])

    open_cnt: dict[str, int] = {}
    rev_cnt: dict[str, int] = {}
    for t in (tlist or []):
        if not isinstance(t, dict):
            continue
        st = str(t.get("state") or "").lower()
        to_l = str(t.get("to") or "").strip().lower()
        rv_l = str(t.get("reviewer") or "").strip().lower()
        if st in ("open", "in_progress") and to_l:
            open_cnt[to_l] = open_cnt.get(to_l, 0) + 1
        if st == "review" and rv_l:
            rev_cnt[rv_l] = rev_cnt.get(rv_l, 0) + 1

    now = _now_cst()
    rows: list[dict[str, Any]] = []
    for ag in sorted(str(k).strip() for k in tok_map.keys() if str(k).strip()):
        agl = ag.lower()
        if agl in ("owner", "boss", "master", "_public") or agl.startswith("qa_") or agl in alumni:
            continue
        hb_rec = hb_bots.get(ag) or hb_bots.get(agl) or {}
        last_ts = ""
        if isinstance(hb_rec, dict):
            last_ts = str(hb_rec.get("last_checkin") or hb_rec.get("last_seen") or hb_rec.get("ts") or hb_rec.get("updated_at") or "")
        elif isinstance(hb_rec, str):
            last_ts = hb_rec
        dt_last = _parse_ts(last_ts)
        age_h = round((now - dt_last).total_seconds() / 3600.0, 2) if dt_last else None
        if age_h is None:
            status = "never_seen"
        elif age_h <= 2.0:
            status = "online"
        elif age_h <= offline_threshold_hours:
            status = "idle"
        else:
            status = "offline"
        rows.append(
            {
                "agent": ag,
                "status": status,
                "last_checkin": last_ts,
                "age_hours": age_h,
                "open_or_in_progress": open_cnt.get(agl, 0),
                "review_queue": rev_cnt.get(agl, 0),
            }
        )

    online_n = sum(1 for r in rows if r["status"] in ("online", "idle"))
    offline_n = sum(1 for r in rows if r["status"] == "offline")
    return {
        "ok": True,
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S +08:00"),
        "offline_threshold_hours": offline_threshold_hours,
        "active_members": len(rows),
        "online_or_idle": online_n,
        "offline": offline_n,
        "alumni_excluded": len(alumni),
        "members": rows,
    }


def filter_active_online_candidates(
    ops_dir: Path,
    candidates: list[str],
    *,
    offline_hours: float = 24.0,
) -> tuple[list[str], list[str]]:
    """Exclude retired alumni and seats offline > `offline_hours` (when heartbeat records exist)."""
    ops = Path(ops_dir)
    alumni = load_alumni_handles(ops)
    hb_raw = _load_json(ops / "heartbeats.json", {})
    hb_bots = hb_raw.get("bots") if isinstance(hb_raw, dict) and isinstance(hb_raw.get("bots"), dict) else (hb_raw if isinstance(hb_raw, dict) else {})
    now = _now_cst()

    kept: list[str] = []
    skipped: list[str] = []
    for ag in candidates:
        agl = str(ag or "").strip().lower()
        if not agl or agl in alumni:
            skipped.append(f"{ag}:alumni")
            continue
        hb_rec = hb_bots.get(ag) or hb_bots.get(agl)
        if hb_rec:
            last_ts = str(hb_rec.get("last_checkin") or hb_rec.get("last_seen") or hb_rec.get("ts") or hb_rec.get("updated_at") or "") if isinstance(hb_rec, dict) else str(hb_rec)
            dt_last = _parse_ts(last_ts)
            if dt_last is not None:
                age_h = (now - dt_last).total_seconds() / 3600.0
                if age_h > offline_hours:
                    skipped.append(f"{ag}:offline_{age_h:.1f}h")
                    continue
        kept.append(ag)
    return kept, skipped


def check_daily_release_throttle(
    ops_dir: Path,
    project_id: str,
    version: str,
    *,
    max_per_day: int = 1,
    force: bool = False,
) -> tuple[bool, str]:
    """Enforce max 1 formal release test dispatch per project per day (CST) unless forced/hotfix."""
    if force or os.environ.get("TRUEMEM_ALLOW_MULTI_RELEASE_DAY", "").strip().lower() in ("1", "true", "yes"):
        return True, ""
    state = _load_json(Path(ops_dir) / "release_test_dispatches.json", {})
    dispatches = state.get("dispatches") if isinstance(state, dict) and isinstance(state.get("dispatches"), dict) else {}
    today = _today_cst()
    pid_l = str(project_id or "").strip().lower()
    today_versions: list[str] = []
    for dkey, rec in dispatches.items():
        if not isinstance(rec, dict):
            continue
        if str(rec.get("project_id") or "").strip().lower() != pid_l:
            continue
        if str(rec.get("version") or "").strip() == str(version or "").strip():
            continue
        if str(rec.get("dispatched_at") or "").startswith(today):
            today_versions.append(str(rec.get("version") or dkey))
    if len(today_versions) >= max(1, int(max_per_day)):
        return False, f"daily_release_throttle:{pid_l} already dispatched {today_versions} today ({today}); pass force_dispatch=True for P0 hotfix"
    return True, ""


def normalize_bug_ticket_ref(title: str, ticket_ref: str) -> str:
    """Auto-populate `#BUG-AUTO` when a bug/defect ticket omits `ticket_ref`."""
    tref = str(ticket_ref or "").strip()
    if tref:
        return tref
    if _BUG_TITLE_RE.search(str(title or "")):
        return "#BUG-AUTO"
    return ""


def validate_hot_rules_availability(rules_text: str, available_tool_names: set[str]) -> list[str]:
    """Pre-publish gate: return sorted list of MCP tool names cited in HOT_RULES that do not exist."""
    cited = set(_TOOL_REF_RE.findall(str(rules_text or "")))
    return sorted(t for t in cited if t not in available_tool_names)


def get_blind_sealed_session_ids(
    ops_dir: Path,
    viewer: str,
    tickets: list[dict[str, Any]] | None = None,
) -> set[str]:
    """Return teammate `doc_session_id`s that must stay hidden from `viewer` during active blind-seal campaigns."""
    v_low = str(viewer or "").strip().lower()
    if not v_low or v_low in ("owner", "boss", "master"):
        return set()
    if tickets is None:
        raw = _load_json(Path(ops_dir) / "tickets.json", [])
        tickets = raw.get("tickets") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    if not isinstance(tickets, list):
        return set()

    # Group blind_until_submit tickets by group_id (or ticket_ref fallback)
    groups: dict[str, list[dict[str, Any]]] = {}
    for t in tickets:
        if not isinstance(t, dict):
            continue
        collab = t.get("collab")
        if not isinstance(collab, dict) or collab.get("visibility") != "blind_until_submit":
            continue
        key = str(collab.get("group_id") or "").strip() or f"ref:{str(t.get('ticket_ref') or '').strip()}"
        if key and key != "ref:":
            groups.setdefault(key, []).append(t)

    sealed: set[str] = set()
    for peers in groups.values():
        my_tk = next((x for x in peers if str(x.get("to") or "").strip().lower() == v_low), None)
        if my_tk is None or str(my_tk.get("state") or "").strip().lower() in ("review", "done"):
            continue
        for p in peers:
            if str(p.get("to") or "").strip().lower() == v_low:
                continue
            dsid = str(p.get("doc_session_id") or "").strip()
            if dsid:
                sealed.add(dsid)
    return sealed


def select_balanced_peer_reviewer(
    ops_dir: Path,
    assignee: str,
    tickets: list[dict[str, Any]],
) -> str:
    """Pick the least-loaded active online peer (`!= assignee`) to prevent empty-reviewer orphans & single-seat bottlenecks."""
    ops = Path(ops_dir)
    asg_low = str(assignee or "").strip().lower()
    toks_raw = _load_json(ops / "agent_tokens.json", {})
    tok_map = toks_raw.get("bots") if isinstance(toks_raw, dict) and isinstance(toks_raw.get("bots"), dict) else (toks_raw if isinstance(toks_raw, dict) else {})
    cands = [
        str(k).strip()
        for k in tok_map.keys()
        if str(k).strip()
        and str(k).strip().lower() not in ("owner", "boss", "master", "_public", asg_low)
        and not str(k).strip().lower().startswith("qa_")
    ]
    online, _ = filter_active_online_candidates(ops, cands, offline_hours=24.0)
    pool = online or cands
    if not pool:
        return ""

    rev_load: dict[str, int] = {}
    for t in tickets:
        if isinstance(t, dict) and str(t.get("state") or "").lower() == "review":
            rv = str(t.get("reviewer") or "").strip().lower()
            if rv:
                rev_load[rv] = rev_load.get(rv, 0) + 1
    pool.sort(key=lambda a: (rev_load.get(a.lower(), 0), a.lower()))
    return pool[0]


def validate_review_evidence(target: dict[str, Any], *, is_admin: bool = False) -> None:
    """Require non-empty result or evidence when submitting a ticket to `review`."""
    if is_admin:
        return
    res = str(target.get("result") or "").strip()
    ev = str(target.get("evidence") or "").strip()
    dsid = str(target.get("doc_session_id") or "").strip()
    if not (res or ev or dsid):
        raise ValueError("提交 review 必须附带 result、evidence 或 doc_session_id 实证记录（禁止空证交卷）")

