#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tripartite Self-Governance & Autonomous Organization Mode Engine
(plugins/org_proactive/tripartite_governance.py).

Implements TrueMem's built-in commercial self-governance system (ORCA [R-000] <=500 lines):
1. S0 — Three-Branch Checks-and-Balances grounded in Owner Memory:
   - Legislative: Owner memory (`lossless_archive.db`, `HOT_RULES.md`, `taste_profile.json`)
     serves as constitutional precedent (`memory_precedent` required on proposals).
   - Executive: Builders/coordinators propose & execute internal engineering/governance changes
     without interrupting the human owner, while strictly forbidden from self-ratification.
   - Judicial: Independent peer reviewers (`reviewer != proposed_by`) ratify internal ops
     (1 vote) or system policy changes (2 independent votes), or unilaterally veto with proof.
   - Owner Sovereignty: ONLY 4 irreversible external boundaries require pre-approval
     (`HARD_L2_BOUNDARIES`); everything else runs autonomously with 1-click Post-hoc Owner Veto.
2. S2 — Autonomous `org_mode` (`normal` vs `backlog_drain`):
   - Automatically switches to `backlog_drain` when active `review + bug_open` >= threshold,
     pausing new-feature auto-dispatch and promoting reviews to #1 priority in `get_my_work`.
   - Automatically returns to `normal` once `review + bug_open == 0`.
"""

from __future__ import annotations

import json
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_CST = timezone(timedelta(hours=8))
_DECISIONS_FILE = "tripartite_decisions.json"
_VETO_LEDGER_FILE = "owner_veto_ledger.json"
_ORG_MODE_FILE = "org_mode.json"

HARD_L2_BOUNDARIES: frozenset[str] = frozenset(
    {
        "money_payment",
        "external_legal_terms",
        "external_account_or_key",
        "irreversible_data_delete",
    }
)

_QUORUM_BY_CATEGORY: dict[str, int] = {
    "l1_ops": 1,
    "backlog_governance": 1,
    "policy_change": 2,
    "architecture_rule": 2,
}


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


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


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def propose_autonomous_decision(
    ops_dir: Path,
    *,
    title: str,
    category: str,
    rationale: str,
    memory_precedent: str,
    proposed_by: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Executive branch submits an internal governance/engineering decision grounded in owner memory."""
    cat = str(category or "l1_ops").strip().lower()
    if cat in HARD_L2_BOUNDARIES:
        raise PermissionError(f"category '{cat}' crosses a hard L2 irreversible boundary and requires explicit owner approval")
    ttl = str(title or "").strip()[:120]
    rat = str(rationale or "").strip()[:500]
    prec = str(memory_precedent or "").strip()[:240]
    prop_by = str(proposed_by or "").strip()[:48]
    if not ttl or not rat or not prop_by:
        raise ValueError("title, rationale, and proposed_by are required")
    if not prec:
        raise ValueError("memory_precedent (citing owner rule_id or session_id) is required for constitutional grounding")

    quorum = int(_QUORUM_BY_CATEGORY.get(cat, 2))
    did = f"dec_{secrets.token_hex(6)}"
    rec: dict[str, Any] = {
        "id": did,
        "title": ttl,
        "category": cat,
        "rationale": rat,
        "memory_precedent": prec,
        "proposed_by": prop_by,
        "payload": payload if isinstance(payload, dict) else {},
        "required_judicial_votes": quorum,
        "votes": [],
        "state": "pending_judicial",
        "created_at": _now_cst(),
        "updated_at": _now_cst(),
    }
    fp = Path(ops_dir) / _DECISIONS_FILE
    items = _load_json(fp, [])
    if not isinstance(items, list):
        items = []
    items.append(rec)
    _atomic_write_json(fp, items[-200:])
    return {"ok": True, "decision": rec}


def ratify_or_veto_decision(
    ops_dir: Path,
    decision_id: str,
    *,
    reviewer: str,
    vote: str,
    reason: str = "",
) -> dict[str, Any]:
    """Judicial branch independently ratifies or vetoes an executive proposal (`reviewer != proposed_by`)."""
    did = str(decision_id or "").strip()
    rev = str(reviewer or "").strip()[:48]
    v = str(vote or "").strip().lower()
    if v not in ("approve", "veto"):
        raise ValueError("vote must be 'approve' or 'veto'")
    if not rev:
        raise ValueError("reviewer is required")

    fp = Path(ops_dir) / _DECISIONS_FILE
    items = _load_json(fp, [])
    if not isinstance(items, list):
        raise LookupError("decision not found")
    target = next((x for x in items if isinstance(x, dict) and x.get("id") == did), None)
    if target is None:
        raise LookupError(f"decision not found: {did}")
    if target.get("state") in ("owner_vetoed", "vetoed"):
        raise ValueError(f"decision already terminated: {target.get('state')}")
    if rev.lower() == str(target.get("proposed_by") or "").strip().lower():
        raise PermissionError("judicial separation violation: proposer cannot ratify own decision")

    votes: list[dict[str, Any]] = target.setdefault("votes", [])
    votes = [x for x in votes if str(x.get("reviewer") or "").lower() != rev.lower()]
    votes.append({"reviewer": rev, "vote": v, "reason": str(reason or "").strip()[:300], "ts": _now_cst()})
    target["votes"] = votes
    target["updated_at"] = _now_cst()

    if v == "veto":
        target["state"] = "vetoed"
    else:
        approvals = sum(1 for x in votes if x.get("vote") == "approve")
        if approvals >= int(target.get("required_judicial_votes") or 1):
            target["state"] = "ratified"
            target["ratified_at"] = _now_cst()
    _atomic_write_json(fp, items)
    return {"ok": True, "decision": target}


def owner_post_hoc_veto(
    ops_dir: Path,
    decision_id: str,
    *,
    reason: str = "",
    actor: str = "owner",
) -> dict[str, Any]:
    """One-click Owner Post-hoc Veto: overturns any autonomous decision and records durable guardrail."""
    if str(actor or "").strip().lower() not in ("owner", "boss", "master"):
        raise PermissionError("post_hoc_veto is strictly restricted to space owner")
    did = str(decision_id or "").strip()
    fp = Path(ops_dir) / _DECISIONS_FILE
    items = _load_json(fp, [])
    target = next((x for x in items if isinstance(x, dict) and x.get("id") == did), None) if isinstance(items, list) else None
    if target is None:
        raise LookupError(f"decision not found: {did}")
    now_s = _now_cst()
    target["state"] = "owner_vetoed"
    target["owner_veto_reason"] = str(reason or "owner preference override").strip()[:300]
    target["updated_at"] = now_s
    _atomic_write_json(fp, items)

    ledger_p = Path(ops_dir) / _VETO_LEDGER_FILE
    ledger = _load_json(ledger_p, [])
    if not isinstance(ledger, list):
        ledger = []
    entry = {
        "decision_id": did,
        "title": target.get("title", ""),
        "category": target.get("category", ""),
        "reason": target["owner_veto_reason"],
        "vetoed_at": now_s,
    }
    ledger.append(entry)
    _atomic_write_json(ledger_p, ledger[-200:])
    return {"ok": True, "decision": target, "veto_entry": entry}


def list_recent_decisions(ops_dir: Path, *, limit: int = 12) -> list[dict[str, Any]]:
    items = _load_json(Path(ops_dir) / _DECISIONS_FILE, [])
    if not isinstance(items, list):
        return []
    return [x for x in items if isinstance(x, dict)][-max(1, min(int(limit), 50)) :][::-1]


def _default_org_mode() -> dict[str, Any]:
    return {
        "mode": "normal",
        "auto_mode": True,
        "drain_enter_threshold": 8,
        "review_backlog": 0,
        "bug_open": 0,
        "reason": "default",
        "updated_by": "system",
        "updated_at": _now_cst(),
    }


def _count_backlog(tickets: list[dict[str, Any]]) -> tuple[int, int]:
    rev = 0
    bug_open = 0
    for tk in tickets:
        st = str(tk.get("state") or "").strip().lower()
        if st == "review":
            rev += 1
        elif st in ("open", "in_progress"):
            tref = str(tk.get("ticket_ref") or "").upper()
            title = str(tk.get("title") or "").lower()
            if tref.startswith("#BUG") or "[bug" in title or "缺陷" in title:
                bug_open += 1
    return rev, bug_open


def evaluate_and_get_org_mode(
    ops_dir: Path,
    *,
    tickets: list[dict[str, Any]] | None = None,
    auto_switch: bool = True,
) -> dict[str, Any]:
    """Return active org mode (`normal` | `backlog_drain`), auto-transitioning on backlog thresholds."""
    fp = Path(ops_dir) / _ORG_MODE_FILE
    cfg = _default_org_mode()
    saved = _load_json(fp, {})
    if isinstance(saved, dict):
        cfg.update(saved)

    changed = False
    if tickets is not None:
        rev_cnt, bug_cnt = _count_backlog(tickets)
        if cfg.get("review_backlog") != rev_cnt or cfg.get("bug_open") != bug_cnt:
            cfg["review_backlog"] = rev_cnt
            cfg["bug_open"] = bug_cnt
            changed = True
        total_pressure = rev_cnt + bug_cnt
        thresh = max(1, int(cfg.get("drain_enter_threshold") or 8))
        if auto_switch and bool(cfg.get("auto_mode", True)):
            cur = str(cfg.get("mode") or "normal")
            if cur == "normal" and total_pressure >= thresh:
                cfg["mode"] = "backlog_drain"
                cfg["reason"] = f"auto_enter: review({rev_cnt})+bug_open({bug_cnt})={total_pressure} >= {thresh}"
                cfg["updated_by"] = "system_tripartite"
                cfg["updated_at"] = _now_cst()
                changed = True
            elif cur == "backlog_drain" and total_pressure == 0:
                cfg["mode"] = "normal"
                cfg["reason"] = "auto_recover: review+bug_open backlog cleared to 0"
                cfg["updated_by"] = "system_tripartite"
                cfg["updated_at"] = _now_cst()
                changed = True
        if changed:
            _atomic_write_json(fp, cfg)

    cfg["directive"] = (
        "当前处于封版清障模式（backlog_drain）：优先核验清零 my_review_tickets 与缺陷单，自动暂停新功能派单。"
        if cfg.get("mode") == "backlog_drain"
        else "正常运行模式（normal）：按优先级正常领单与推进。"
    )
    cfg["hard_l2_boundaries"] = sorted(HARD_L2_BOUNDARIES)
    return cfg


def set_org_mode(
    ops_dir: Path,
    *,
    mode: str,
    auto_mode: bool | None = None,
    drain_enter_threshold: int | None = None,
    reason: str = "",
    actor: str = "owner",
) -> dict[str, Any]:
    m = str(mode or "").strip().lower()
    if m not in ("normal", "backlog_drain"):
        raise ValueError("mode must be 'normal' or 'backlog_drain'")
    fp = Path(ops_dir) / _ORG_MODE_FILE
    cfg = _default_org_mode()
    saved = _load_json(fp, {})
    if isinstance(saved, dict):
        cfg.update(saved)
    cfg["mode"] = m
    if auto_mode is not None:
        cfg["auto_mode"] = bool(auto_mode)
    if drain_enter_threshold is not None:
        cfg["drain_enter_threshold"] = max(1, min(int(drain_enter_threshold), 100))
    cfg["reason"] = str(reason or f"set_by_{actor}").strip()[:240]
    cfg["updated_by"] = str(actor or "owner").strip()[:48]
    cfg["updated_at"] = _now_cst()
    _atomic_write_json(fp, cfg)
    return evaluate_and_get_org_mode(ops_dir, tickets=None, auto_switch=False)


def is_backlog_drain_active(ops_dir: Path) -> bool:
    fp = Path(ops_dir) / _ORG_MODE_FILE
    saved = _load_json(fp, {})
    return isinstance(saved, dict) and str(saved.get("mode") or "") == "backlog_drain"
