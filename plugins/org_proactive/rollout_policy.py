#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Configurable Rollout Sampling & Cost-Governance Policy Engine (plugins/org_proactive/rollout_policy.py).

Selects release verification seats by functional department (e.g., 1 audit + 1 QA,
plus 1 extra QA when frontend assets changed) instead of broadcasting to every bot,
saving ~80% rollout verification tokens while keeping zero member-name hardcoding.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_CST = timezone(timedelta(hours=8))

DEFAULT_POLICY: dict[str, Any] = {
    "mode": "sampled_by_function",
    "sample_per_function": {
        "peer_review_audit": 1,
        "qa_testing": 1,
    },
    "frontend_extra_qa": 1,
    "fallback_sample_count": 2,
}

_FRONTEND_EXTS = (".js", ".jsx", ".ts", ".tsx", ".css", ".html", ".svg")


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def load_rollout_policy(ops_dir: Path) -> dict[str, Any]:
    raw = _load_json(Path(ops_dir) / "rollout_policy.json", {})
    if not isinstance(raw, dict):
        raw = {}
    mode = str(raw.get("mode") or DEFAULT_POLICY["mode"]).strip()
    if mode not in ("sampled_by_function", "all_active"):
        mode = "sampled_by_function"
    spf_raw = raw.get("sample_per_function")
    spf = dict(DEFAULT_POLICY["sample_per_function"])
    if isinstance(spf_raw, dict):
        spf = {str(k).strip().lower(): max(0, int(v)) for k, v in spf_raw.items() if str(k).strip()}
    return {
        "mode": mode,
        "sample_per_function": spf,
        "frontend_extra_qa": max(0, int(raw.get("frontend_extra_qa", DEFAULT_POLICY["frontend_extra_qa"]))),
        "fallback_sample_count": max(1, int(raw.get("fallback_sample_count", DEFAULT_POLICY["fallback_sample_count"]))),
    }


def save_rollout_policy(ops_dir: Path, patch: dict[str, Any]) -> dict[str, Any]:
    cur = load_rollout_policy(ops_dir)
    if isinstance(patch, dict):
        if "mode" in patch:
            m = str(patch["mode"]).strip()
            if m not in ("sampled_by_function", "all_active"):
                raise ValueError("mode must be 'sampled_by_function' or 'all_active'")
            cur["mode"] = m
        if isinstance(patch.get("sample_per_function"), dict):
            cur["sample_per_function"] = {
                str(k).strip().lower(): max(0, int(v))
                for k, v in patch["sample_per_function"].items()
                if str(k).strip()
            }
        if "frontend_extra_qa" in patch:
            cur["frontend_extra_qa"] = max(0, int(patch["frontend_extra_qa"]))
        if "fallback_sample_count" in patch:
            cur["fallback_sample_count"] = max(1, int(patch["fallback_sample_count"]))
    cur["updated_at"] = datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")
    _atomic_write_json(Path(ops_dir) / "rollout_policy.json", cur)
    return cur


def _parse_ts(val: Any) -> float:
    s = str(val or "").strip()
    if not s:
        return 0.0
    for fmt in ("%Y-%m-%d %H:%M:%S %z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=_CST)
            return dt.timestamp()
        except ValueError:
            continue
    return 0.0


def _heartbeat_scores(ops_dir: Path) -> dict[str, float]:
    raw = _load_json(Path(ops_dir) / "heartbeats.json", {})
    if not isinstance(raw, dict):
        return {}
    bots = raw.get("bots") if isinstance(raw.get("bots"), dict) else raw
    scores: dict[str, float] = {}
    for k, v in bots.items():
        if isinstance(v, dict):
            scores[str(k)] = _parse_ts(v.get("last_checkin") or v.get("ts") or v.get("updated_at"))
        else:
            scores[str(k)] = _parse_ts(v)
    return scores


def _has_frontend_changes(changed_paths: list[str] | None) -> bool:
    for p in (changed_paths or []):
        low = str(p or "").strip().lower().replace("\\", "/")
        if low.startswith("apps/web/") or any(low.endswith(ext) for ext in _FRONTEND_EXTS):
            return True
    return False


def select_rollout_verifiers(
    ops_dir: Path,
    active_agents: list[str],
    *,
    changed_paths: list[str] | None = None,
) -> list[str]:
    """Select release verification targets according to rollout_policy.json and department functions."""
    ops = Path(ops_dir)
    policy = load_rollout_policy(ops)
    meta_raw = _load_json(ops / "member_meta.json", {})
    members_map = meta_raw.get("members") if isinstance(meta_raw, dict) and isinstance(meta_raw.get("members"), dict) else (meta_raw if isinstance(meta_raw, dict) else {})

    eligible: list[str] = []
    seen: set[str] = set()
    for ag in (active_agents or []):
        name = str(ag or "").strip()
        if not name or name in seen or name.lower() == "boss":
            continue
        ent = members_map.get(name) if isinstance(members_map.get(name), dict) else {}
        if str(ent.get("schedule_mode") or "").strip().lower() == "on_demand":
            continue
        seen.add(name)
        eligible.append(name)

    if not eligible:
        return []
    if policy["mode"] == "all_active":
        return eligible

    hb = _heartbeat_scores(ops)
    now_ts = datetime.now(_CST).timestamp()
    cutoff_24h = now_ts - 86400.0

    def _rank_key(agent: str) -> tuple[int, float, str]:
        ts = hb.get(agent, 0.0)
        recent = 1 if ts >= cutoff_24h else 0
        return (-recent, -ts, agent)

    ranked = sorted(eligible, key=_rank_key)

    # Map each eligible agent to function tags via departments.json + member_meta.json
    depts_raw = _load_json(ops / "departments.json", {})
    dept_funcs_by_id: dict[str, list[str]] = {}
    dept_funcs_by_name: dict[str, list[str]] = {}
    dept_members_funcs: dict[str, set[str]] = {}
    for d in (depts_raw.get("departments") if isinstance(depts_raw, dict) else []) or []:
        if not isinstance(d, dict) or str(d.get("status") or "active") != "active":
            continue
        fns = [str(x).strip().lower() for x in (d.get("functions") or []) if str(x).strip()]
        if d.get("dept_id"):
            dept_funcs_by_id[str(d["dept_id"])] = fns
        if d.get("name"):
            dept_funcs_by_name[str(d["name"])] = fns
        for m in (d.get("members") or []):
            dept_members_funcs.setdefault(str(m).strip(), set()).update(fns)

    agent_funcs: dict[str, set[str]] = {}
    for ag in ranked:
        fns: set[str] = set(dept_members_funcs.get(ag, set()))
        ent = members_map.get(ag) if isinstance(members_map.get(ag), dict) else {}
        for f in (ent.get("function_tags") or []):
            if str(f).strip():
                fns.add(str(f).strip().lower())
        did = str(ent.get("department_id") or "").strip()
        dname = str(ent.get("department") or "").strip()
        if did in dept_funcs_by_id:
            fns.update(dept_funcs_by_id[did])
        if dname in dept_funcs_by_name:
            fns.update(dept_funcs_by_name[dname])
        agent_funcs[ag] = fns

    quotas = dict(policy["sample_per_function"])
    if _has_frontend_changes(changed_paths) and policy["frontend_extra_qa"] > 0:
        quotas["qa_testing"] = quotas.get("qa_testing", 0) + policy["frontend_extra_qa"]

    chosen: list[str] = []
    chosen_set: set[str] = set()
    for fn, count in quotas.items():
        if count <= 0:
            continue
        picked = 0
        for ag in ranked:
            if ag in chosen_set:
                continue
            if fn in agent_funcs.get(ag, set()):
                chosen.append(ag)
                chosen_set.add(ag)
                picked += 1
                if picked >= count:
                    break

    if not chosen:
        return ranked[: policy["fallback_sample_count"]]
    return chosen
