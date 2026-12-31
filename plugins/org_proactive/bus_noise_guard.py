#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Bus Broadcast Anti-Spam & Daily Workspace Auto-Bridge (plugins/org_proactive/bus_noise_guard.py).

Implements Wave 3 S9 system capabilities (ORCA [R-000] <=500 lines, zero hardcoding):
1. Bus broadcast hourly rate limit (max 2 full-team >=8-recipient broadcasts per hour per non-owner sender).
2. 2-hour duplicate / zero-change patrol collapse -> silent append to `ops_memory/bus_quiet_log.jsonl`.
3. Automatic workspace `daily/YYYY-MM-DD.md` -> `ops_memory/daily_reports.json` bridge.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import secrets
from pathlib import Path
from typing import Any

from plugins.org_proactive.daily_checkin_board import submit_daily_report

_CST = dt.timezone(dt.timedelta(hours=8))
_QUIET_LOG = "bus_quiet_log.jsonl"
_DAILY_RE = re.compile(r"^daily/(\d{4}-\d{2}-\d{2})\.md$", re.IGNORECASE)
_ZERO_CHANGE_MARKERS: tuple[str, ...] = (
    "零变化",
    "无新增变化",
    "本轮无变化",
    "巡检无变化",
    "心跳正常",
    "空转零变更",
    "无变化",
    "0 新增",
    "no change",
    "zero change",
)


def _now_cst() -> str:
    return dt.datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _is_zero_change(topic: str, message: str) -> bool:
    hay = _norm_text(f"{topic} {message}")
    return any(m in hay for m in _ZERO_CHANGE_MARKERS)


def _fingerprint(sender_norm: str, recipients: list[str], topic: str, message: str) -> str:
    key = f"{sender_norm}|{','.join(sorted(recipients))}|{_norm_text(topic)}|{_norm_text(message)[:400]}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _append_quiet_log(ops_dir: Path, entry: dict[str, Any]) -> None:
    try:
        p = Path(ops_dir) / _QUIET_LOG
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def evaluate_bus_noise_guard(
    ops_dir: Path,
    *,
    sender_norm: str,
    expanded_to: list[str],
    intent: str,
    topic: str,
    message: str,
    events: list[dict[str, Any]],
    now_ts: float,
    max_broadcasts_per_hour: int = 2,
    dedup_window_seconds: int = 7200,
) -> dict[str, Any] | None:
    """Return a suppressed quiet-log response dict if event is broadcast spam or 2h dup/zero-change; else None."""
    if sender_norm in ("boss", "master", "owner") or str(intent or "").lower() == "escalate":
        return None

    is_broadcast = (len(expanded_to) >= 8) or ("all" in expanded_to)
    reason = ""

    if is_broadcast:
        recent_bcasts = 0
        for ev in reversed(events):
            if now_ts - float(ev.get("created_epoch") or 0) > 3600:
                break
            if str(ev.get("verified_from") or ev.get("from") or "").strip().lower() != sender_norm:
                continue
            ev_to = ev.get("to") if isinstance(ev.get("to"), list) else []
            if len(ev_to) >= 8 or "all" in ev_to:
                recent_bcasts += 1
        if recent_bcasts >= max(1, int(max_broadcasts_per_hour)):
            reason = f"broadcast_hourly_limit_exceeded ({recent_bcasts}>={max_broadcasts_per_hour}/h)"

    if not reason:
        fp = _fingerprint(sender_norm, expanded_to, topic, message)
        cur_zero = _is_zero_change(topic, message)
        for ev in reversed(events):
            if now_ts - float(ev.get("created_epoch") or 0) > dedup_window_seconds:
                break
            if str(ev.get("verified_from") or ev.get("from") or "").strip().lower() != sender_norm:
                continue
            ev_to = [str(x).strip().lower() for x in (ev.get("to") or [])]
            pl = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
            ev_topic = str(pl.get("topic") or "")
            ev_msg = str(pl.get("message") or "")
            if _fingerprint(sender_norm, ev_to, ev_topic, ev_msg) == fp:
                reason = "duplicate_within_2h_collapsed"
                break
            if cur_zero and _is_zero_change(ev_topic, ev_msg):
                reason = "zero_change_patrol_collapsed"
                break

    if not reason:
        return None

    qid = f"quiet_{secrets.token_hex(4)}"
    now_s = _now_cst()
    envelope = {
        "event_id": qid,
        "thread_id": "",
        "seq": 0,
        "hop": 1,
        "from": sender_norm,
        "verified_from": sender_norm,
        "to": expanded_to,
        "intent": str(intent or "notify"),
        "triggers_wake": False,
        "payload": {"topic": topic[:120], "message": message[:240], "context": "", "expected_output": "", "attachments": []},
        "state": "suppressed_quiet_log",
        "circuit_broken": False,
        "suppressed": True,
        "collapsed_reason": reason,
        "created_at": now_s,
    }
    rec = {
        "ok": True,
        "event_id": qid,
        "suppressed": True,
        "collapsed_reason": reason,
        "from": sender_norm,
        "to": expanded_to,
        "topic": topic[:120],
        "message": message[:240],
        "state": "suppressed_quiet_log",
        "created_at": now_s,
        "event": envelope,
        "note": f"已由总线防刷屏网关静默折叠（{reason}），未向全员重复唤醒，完整记录见 ops_memory/bus_quiet_log.jsonl。",
    }
    _append_quiet_log(ops_dir, {k: v for k, v in rec.items() if k != "event"})
    return rec


def bridge_daily_workspace_note(
    ops_dir: Path,
    *,
    owner: str,
    rel_path: str,
    content: str,
) -> dict[str, Any] | None:
    """Automatically mirror `daily/YYYY-MM-DD.md` workspace writes into unified `daily_reports.json`."""
    m = _DAILY_RE.match(str(rel_path or "").strip())
    if not m or not owner or owner in ("_public", "boss", "owner"):
        return None
    day = m.group(1)
    lines: list[str] = []
    for ln in str(content or "").splitlines():
        s = re.sub(r"^[#>\-\*\s]+", "", ln).strip()
        if not s:
            continue
        lines.append(s)
        if sum(len(x) for x in lines) >= 420:
            break
    summary = "；".join(lines)[:480].strip() or f"已提交子仓日报 {rel_path}"
    try:
        return submit_daily_report(ops_dir, agent=owner, done_today=summary, date_str=day)
    except Exception:
        return None
