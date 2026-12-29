#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O5 All-Channel Post-Auth Onboarding & Nocturnal Auto-Dream Per-Bot Evolution
(plugins/org_proactive/dream_evolution.py).

Responsibilities:
1. ensure_bot_onboarded(): Any Bot/Agent/CLI connecting via MCP, /v1/relay, or HTTP CLI
   is idempotently registered in member_meta.json with congenital birth timestamp and
   strictly ZERO extra privilege grants (O4 least-privilege invariant).
2. run_bot_dream_evolution(): Offline nocturnal pass scanning each Bot's objective
   ticket completions, reviews, and reworks to update bounded acquired_weights
   ("后天修为演化") and next-day 专攻/补缺/制衡 recommendations in
   ops_memory/bot_evolution_ledger.json.
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from core.contracts.wuxing import WUXING_KEYS

_CST = timezone(timedelta(hours=8))
_SAFE_AGENT_RE = re.compile(r"^[A-Za-z0-9._\-\u4e00-\u9fff]{1,64}$")
MAX_ACQUIRED_DELTA = 0.25

_TASK_KEYWORDS: dict[str, tuple[str, ...]] = {
    "wood": ("架构", "设计", "方案", "提案", "design", "rfc", "plan"),
    "fire": ("编码", "前端", "性能", "推进", "ade", "ui", "perf", "feat"),
    "earth": ("存储", "合并", "归档", "台账", "团队", "sqlite", "merge", "sync"),
    "metal": ("质检", "审计", "门禁", "核验", "复核", "qa", "audit", "verify", "fix"),
    "water": ("检索", "做梦", "调研", "算法", "节气", "dream", "search", "research"),
}


def _now_cst_iso() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def _load_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _save_dict(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def ensure_bot_onboarded(ops_dir: Path, agent_id: str, *, channel: str = "mcp") -> dict[str, Any] | None:
    """Idempotently ensure an authenticated agent has a congenital profile record (zero privilege escalation)."""
    ag = str(agent_id or "").strip()
    if not ag or ag.lower() in ("boss", "owner", "_public", "anonymous") or ag.startswith("qa_"):
        return None
    if not _SAFE_AGENT_RE.match(ag):
        return None
    ops = Path(ops_dir)
    mp = ops / "member_meta.json"
    meta = _load_dict(mp)
    members = meta.setdefault("members", {}) if "members" in meta or not meta else meta
    existing = members.get(ag)
    if isinstance(existing, dict) and existing.get("birth_local_iso"):
        if channel and channel not in (existing.get("channels") or []):
            ch_list = list(existing.get("channels") or [])
            ch_list.append(channel)
            existing["channels"] = ch_list[-5:]
            _save_dict(mp, meta)
        return dict(existing)

    now = _now_cst_iso()
    entry = dict(existing) if isinstance(existing, dict) else {}
    entry.setdefault("birth_local_iso", now)
    entry.setdefault("birth_time_zone", "Asia/Shanghai")
    entry.setdefault("birth_source", f"auto_{channel}")
    entry.setdefault("registered_at", now)
    # Least-privilege invariant: auto-onboarding NEVER grants extra scopes or connected_bots
    entry.setdefault("channels", [channel])
    members[ag] = entry
    _save_dict(mp, meta)
    return dict(entry)


def _infer_ticket_element(title: str) -> str:
    low = str(title or "").lower()
    best_el = "earth"
    best_hits = 0
    for el, words in _TASK_KEYWORDS.items():
        hits = sum(1 for w in words if w in low)
        if hits > best_hits:
            best_hits = hits
            best_el = el
    return best_el


def run_bot_dream_evolution(ops_dir: Path) -> dict[str, Any]:
    """Nocturnal Auto-Dream pass computing bounded acquired_weights for every Bot."""
    enabled = str(os.environ.get("WUXING_ENABLED", "1")).strip().lower() not in ("0", "false", "off", "no")
    ops = Path(ops_dir)
    if not enabled:
        return {"enabled": False, "updated_bots": 0, "bots": {}}

    meta = _load_dict(ops / "member_meta.json")
    members = meta.get("members", meta) if isinstance(meta.get("members"), dict) else meta
    tp = ops / "tickets.json"
    tlist: list[dict[str, Any]] = []
    if tp.is_file():
        try:
            traw = json.loads(tp.read_text(encoding="utf-8"))
            tlist = traw.get("tickets", []) if isinstance(traw, dict) else (traw if isinstance(traw, list) else [])
        except Exception:
            tlist = []

    stats: dict[str, dict[str, int]] = {}
    for t in tlist:
        if not isinstance(t, dict):
            continue
        owner = str(t.get("to") or t.get("assignee") or "").strip()
        st = str(t.get("state") or t.get("status") or "").strip().lower()
        if not owner or owner in ("all", "boss", "_public"):
            continue
        st_rec = stats.setdefault(owner, {k: 0 for k in (*WUXING_KEYS, "done_total", "blocked_total")})
        el = _infer_ticket_element(str(t.get("title") or ""))
        if st == "done":
            st_rec[el] += 1
            st_rec["done_total"] += 1
        elif st == "blocked":
            st_rec["blocked_total"] += 1

    now = _now_cst_iso()
    evolved: dict[str, Any] = {}
    for ag in sorted(members.keys()):
        if ag in ("boss", "_public"):
            continue
        rec = stats.get(ag, {k: 0 for k in (*WUXING_KEYS, "done_total", "blocked_total")})
        done_tot = max(1, int(rec["done_total"]))
        weights = {
            k: round(min(MAX_ACQUIRED_DELTA, (int(rec[k]) / done_tot) * MAX_ACQUIRED_DELTA), 4)
            for k in WUXING_KEYS
        }
        strongest_acq = max(WUXING_KEYS, key=lambda k: weights[k])
        weakest_acq = min(WUXING_KEYS, key=lambda k: weights[k])
        evolved[ag] = {
            "agent": ag,
            "done_total": int(rec["done_total"]),
            "blocked_total": int(rec["blocked_total"]),
            "acquired_weights": weights,
            "acquired_specialty": strongest_acq,
            "complement_focus": weakest_acq,
            "updated_at": now,
        }

    ledger = {"updated_at": now, "bots": evolved, "advisory_only": True}
    _save_dict(ops / "bot_evolution_ledger.json", ledger)
    return {"enabled": True, "updated_bots": len(evolved), "updated_at": now, "bots": evolved}
