#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O5 Implicit WuXing Ticket Matcher & Dedicated Ecology Dispatch Squad Engine
(plugins/org_proactive/ecology_dispatcher.py).

Implements:
- Hard-capability + workload filtering first, then 5-element scoring:
  * 强项专攻 (specialize): high combined congenital + acquired weight on task element;
  * 太过制衡 (balance): pairs a high-intensity author with an overcoming/restraining reviewer;
  * 不及补缺 (complement): recommends growth tasks when workload is light.
- O7 Three-Guard Safety Invariants:
  1. Anti-loop circuit breaker: >=3 dispatch hops without progress -> circuit_tripped=True;
  2. Anti-skew workload cap: skips Bots already holding >= MAX_ACTIVE_LOAD in-progress tickets;
  3. Zero privilege escalation: never dispatches needs_boss / L2 tickets; advisory_only=True;
     cleanly degrades to neutral load-balanced order when WUXING_ENABLED=0.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from core.contracts.teams import DispatchProposal
from core.contracts.wuxing import WUXING_KEYS

MAX_DISPATCH_HOPS = 3
MAX_ACTIVE_LOAD = 4

# Overcoming cycle (相克制衡): author dominant element -> restraining reviewer element
OVERCOMING_REVIEWER_MAP: dict[str, str] = {
    "wood": "metal",   # 金克木：收敛发散分支
    "fire": "water",   # 水克火：冷静复核冲刺代码
    "earth": "wood",   # 木克土：打破过度保守
    "metal": "fire",   # 火克金：推进落地防苛责卡死
    "water": "earth",  # 土克水：收束调研落盘交付
}

_TASK_EL_WORDS: dict[str, tuple[str, ...]] = {
    "wood": ("架构", "设计", "方案", "提案", "design", "rfc", "plan"),
    "fire": ("编码", "前端", "界面", "性能", "推进", "ade", "ui", "perf", "feat"),
    "earth": ("存储", "数据库", "合并", "归档", "团队", "sqlite", "merge", "team"),
    "metal": ("质检", "审计", "门禁", "安全", "复核", "核验", "qa", "audit", "verify", "fix"),
    "water": ("检索", "做梦", "调研", "算法", "节气", "dream", "search", "research"),
}


def _is_enabled() -> bool:
    raw = str(os.environ.get("WUXING_ENABLED", "1")).strip().lower()
    return raw not in ("0", "false", "off", "no")


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def is_dispatch_squad_member(ops_dir: Path, agent_id: str) -> bool:
    """Check whether agent_id belongs to the authorized Ecology Dispatch Squad."""
    ag = str(agent_id or "").strip().lower()
    if not ag:
        return False
    ops = Path(ops_dir)
    meta = _load_json(ops / "member_meta.json", {})
    members = meta.get("members", meta) if isinstance(meta, dict) else {}
    info = members.get(ag) or members.get(agent_id) or {}
    if isinstance(info, dict) and (info.get("dispatch_squad") is True or str(info.get("tier")).lower() in ("coordinator", "owner")):
        return True
    teams_raw = _load_json(ops / "teams.json", {})
    teams = teams_raw.get("teams", []) if isinstance(teams_raw, dict) else []
    for t in teams:
        if isinstance(t, dict) and ("派单" in str(t.get("name", "")) or t.get("is_dispatch_squad") is True):
            if ag in [str(m).lower() for m in (t.get("members") or [])]:
                return True
    return False


def _deterministic_base_profile(agent_id: str, birth_iso: str) -> dict[str, float]:
    """Fast deterministic 5-element baseline from congenital birth timestamp + handle."""
    digest = hashlib.sha256(f"{agent_id}|{birth_iso}".encode("utf-8")).digest()
    raw = {k: 0.15 + (digest[i] / 255.0) * 0.35 for i, k in enumerate(WUXING_KEYS)}
    tot = sum(raw.values()) or 1.0
    return {k: round(raw[k] / tot, 4) for k in WUXING_KEYS}


def _classify_ticket_element(ticket: dict[str, Any]) -> str:
    txt = f"{ticket.get('title', '')} {ticket.get('goal', '')}".lower()
    best_el = "earth"
    best_hits = 0
    for el, words in _TASK_EL_WORDS.items():
        hits = sum(1 for w in words if w in txt)
        if hits > best_hits:
            best_hits = hits
            best_el = el
    return best_el


def build_dispatch_plan(ops_dir: Path, *, limit: int = 15) -> dict[str, Any]:
    """Compute implicit WuXing ticket-to-Bot + balancing-reviewer proposals with O7 3-guard protection."""
    ops = Path(ops_dir)
    wuxing_on = _is_enabled()
    meta_raw = _load_json(ops / "member_meta.json", {})
    members = meta_raw.get("members", meta_raw) if isinstance(meta_raw, dict) else {}
    evo_raw = _load_json(ops / "bot_evolution_ledger.json", {})
    evo_bots = evo_raw.get("bots", {}) if isinstance(evo_raw, dict) else {}
    tks_raw = _load_json(ops / "tickets.json", {"tickets": []})
    tlist = tks_raw.get("tickets", []) if isinstance(tks_raw, dict) else (tks_raw if isinstance(tks_raw, list) else [])

    candidates = [
        ag for ag in sorted(members.keys())
        if ag not in ("boss", "_public") and not ag.startswith("qa_")
    ]
    if not candidates:
        return {"wuxing_enabled": wuxing_on, "proposals": [], "candidate_count": 0}

    # Count active in-progress load per Bot (Anti-skew guard)
    active_load: dict[str, int] = {ag: 0 for ag in candidates}
    open_pool: list[dict[str, Any]] = []
    for t in tlist:
        if not isinstance(t, dict):
            continue
        st = str(t.get("state") or t.get("status") or "").strip().lower()
        owner = str(t.get("to") or t.get("assignee") or "").strip()
        if st == "in_progress" and owner in active_load:
            active_load[owner] += 1
        elif st == "open":
            # Never auto-dispatch L2 / needs_boss / owner-only tickets (Zero privilege escalation guard)
            if owner.lower() in ("boss", "master") or not bool(t.get("standing_approval", True)):
                continue
            rt_low = str(t.get("risk_tier") or "").strip().lower()
            if "l2" in rt_low or "owner" in rt_low or "boss" in rt_low or bool(t.get("needs_boss")):
                continue
            if owner.lower() in ("", "all", "全体", "public"):
                open_pool.append(t)

    # Precompute blended scores per candidate Bot
    bot_scores: dict[str, dict[str, float]] = {}
    bot_dom: dict[str, str] = {}
    for ag in candidates:
        info = members.get(ag) if isinstance(members.get(ag), dict) else {}
        base = _deterministic_base_profile(ag, str(info.get("birth_local_iso") or "2026-01-01"))
        acq = (evo_bots.get(ag) or {}).get("acquired_weights") or {}
        blended = {k: base[k] + float(acq.get(k, 0.0)) for k in WUXING_KEYS}
        tot = sum(blended.values()) or 1.0
        norm = {k: round(blended[k] / tot, 4) for k in WUXING_KEYS}
        bot_scores[ag] = norm
        bot_dom[ag] = max(WUXING_KEYS, key=lambda k: norm[k])

    proposals: list[dict[str, Any]] = []
    sim_load = dict(active_load)
    for t in open_pool[: max(1, int(limit))]:
        tid = str(t.get("id") or "")
        hops = int(t.get("dispatch_hops") or 0)
        if hops >= MAX_DISPATCH_HOPS:
            proposals.append(
                DispatchProposal(
                    ticket_id=tid,
                    recommended_bot="",
                    match_mode="circuit_breaker",
                    rationale=f"流转已达 {hops} 次未推进，触发防死循环熔断，转人工协调。",
                    circuit_tripped=True,
                ).to_dict()
            )
            continue

        req_cap = str(t.get("required_capability") or "").strip().lower()
        cap_pool = candidates
        if req_cap:
            cap_pool = [
                ag for ag in candidates
                if req_cap in {str(c).strip().lower() for c in ((members.get(ag) or {}).get("capabilities") or [])}
            ]
            if not cap_pool:
                proposals.append(
                    DispatchProposal(
                        ticket_id=tid,
                        recommended_bot="",
                        match_mode="capability_unmet",
                        rationale=f"无候选 Bot 满足硬能力要求 `{req_cap}`，暂不自动派发。",
                        circuit_tripped=True,
                    ).to_dict()
                )
                continue

        eligible = [ag for ag in cap_pool if sim_load.get(ag, 0) < MAX_ACTIVE_LOAD]
        if not eligible:
            proposals.append(
                DispatchProposal(
                    ticket_id=tid,
                    recommended_bot="",
                    match_mode="load_capped",
                    rationale=f"全部候选 Bot 当前负载均已达上限（{MAX_ACTIVE_LOAD}），触发防偏斜保护暂缓派发。",
                    circuit_tripped=True,
                ).to_dict()
            )
            continue

        if not wuxing_on:
            chosen = min(eligible, key=lambda ag: (sim_load.get(ag, 0), ag))
            rev_pool = [ag for ag in eligible if ag != chosen]
            reviewer = rev_pool[0] if rev_pool else ""
            sim_load[chosen] = sim_load.get(chosen, 0) + 1
            proposals.append(
                DispatchProposal(
                    ticket_id=tid,
                    recommended_bot=chosen,
                    recommended_reviewer=reviewer,
                    match_mode="neutral",
                    score=0.5,
                    rationale="中性负载均衡推荐（隐性引擎已关闭）。",
                ).to_dict()
            )
            continue

        tk_el = _classify_ticket_element(t)
        ranked = sorted(
            eligible,
            key=lambda ag: float(bot_scores[ag].get(tk_el, 0.2)) - 0.06 * sim_load.get(ag, 0),
            reverse=True,
        )
        chosen = ranked[0]
        chosen_dom = bot_dom[chosen]
        restrain_el = OVERCOMING_REVIEWER_MAP.get(chosen_dom, "metal")
        rev_candidates = [ag for ag in candidates if ag != chosen]
        reviewer = (
            max(rev_candidates, key=lambda ag: float(bot_scores[ag].get(restrain_el, 0.2)))
            if rev_candidates
            else ""
        )
        mode = "specialize" if chosen_dom == tk_el else "complement"
        score = float(bot_scores[chosen].get(tk_el, 0.2))
        sim_load[chosen] = sim_load.get(chosen, 0) + 1
        proposals.append(
            DispatchProposal(
                ticket_id=tid,
                recommended_bot=chosen,
                recommended_reviewer=reviewer,
                match_mode=mode,
                score=score,
                rationale=f"任务属性偏{tk_el}，匹配执行人 {chosen}（{mode}）并配制衡复核人 {reviewer or '无'}。",
                extra={"ticket_element": tk_el},
            ).to_dict()
        )

    return {
        "wuxing_enabled": wuxing_on,
        "candidate_count": len(candidates),
        "open_evaluated": len(proposals),
        "proposals": proposals,
        "advisory_only": True,
    }
