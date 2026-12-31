#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TTL Cache for archive_get_my_work Ecology & WuXing Profile (plugins/org_proactive/my_work_ecology_cache.py).

Avoids recomputing 16+ solar-term WuXing profiles and dispatch plans on every
`archive_get_my_work` call, keeping hot reads well below the 200ms P50 redline while
auto-invalidating on day change or ops_memory file `(mtime_ns, size)` mutation.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_CST = timezone(timedelta(hours=8))
_CACHE_LOCK = threading.Lock()
_CACHE: dict[str, tuple[float, str, dict[str, Any]]] = {}
_TTL_SEC = 45.0


def _ops_sig(ops_dir: Path) -> str:
    day = datetime.now(_CST).strftime("%Y-%m-%d")
    parts = [day]
    for fn in ("member_meta.json", "tickets.json", "org_ecology.json", "wuxing_memory_index.json"):
        try:
            st = (ops_dir / fn).stat()
            parts.append(f"{fn}:{st.st_mtime_ns}:{st.st_size}")
        except OSError:
            parts.append(f"{fn}:0:0")
    return "|".join(parts)


def build_cached_bot_live_profile(ops_dir: Path, agent: str, prof: dict[str, Any]) -> dict[str, Any] | None:
    """Compute or return cached `bot_live_profile` for `archive_get_my_work`."""
    ops = Path(ops_dir)
    ag = str(agent or "").strip()
    ag_low = ag.lower()
    if not ag_low:
        return None
    now_m = time.monotonic()
    sig = _ops_sig(ops)
    cache_key = f"{ops.resolve()}::{ag_low}"
    with _CACHE_LOCK:
        hit = _CACHE.get(cache_key)
        if hit and (now_m - hit[0]) < _TTL_SEC and hit[1] == sig:
            return dict(hit[2])

    from plugins.memory_chain.wuxing_memory_index import query_complementary_memories
    from plugins.org_proactive.ecology_dispatcher import build_dispatch_plan
    from plugins.wuxing_diagnosis.engine.bot_ecology_driver import compute_bot_live_profile
    from plugins.wuxing_diagnosis.engine.ecology_matcher import recommend_handoff_peers, recommend_review_peers

    live_wx = compute_bot_live_profile(ops, ag)
    if not live_wx:
        return None

    peer_profs: list[dict[str, Any]] = []
    for pm in (prof.get("connected_bots") or [])[:12]:
        if pm and pm != "*" and str(pm).lower() != ag_low:
            pp = compute_bot_live_profile(ops, str(pm), persist_birth=False)
            if pp:
                peer_profs.append(pp)
    if not peer_profs and (ops / "member_meta.json").is_file():
        mm = json.loads((ops / "member_meta.json").read_text(encoding="utf-8"))
        md = mm.get("members", mm) if isinstance(mm, dict) else {}
        for pn in sorted(md.keys())[:15]:
            if str(pn).lower() != ag_low and str(pn) not in ("boss", "_public"):
                pp = compute_bot_live_profile(ops, str(pn), persist_birth=False)
                if pp:
                    peer_profs.append(pp)

    comp_mem = query_complementary_memories(
        ops,
        dominant_element=live_wx["dominant_element"],
        weak_element=live_wx["weak_element"],
        limit=4,
    )
    dplan = build_dispatch_plan(ops, limit=6)
    my_matches = [
        p for p in (dplan.get("proposals") or [])
        if str(p.get("recommended_bot") or "").lower() == ag_low
        or str(p.get("recommended_reviewer") or "").lower() == ag_low
    ][:3]
    out = {
        "birth_local_iso": live_wx["birth_local_iso"],
        "day_master": live_wx["day_master"],
        "today_day_pillar": live_wx["today_day_pillar"],
        "dominant_element_zh": live_wx["dominant_element_zh"],
        "daily_stance": live_wx["daily_stance"],
        "suggested_handoff_peers": recommend_handoff_peers(live_wx, peer_profs, limit=2),
        "suggested_review_peers": recommend_review_peers(live_wx, peer_profs, limit=2),
        "complementary_memories": comp_mem,
        "matched_dispatch_proposals": my_matches,
        "advisory_only": True,
    }
    with _CACHE_LOCK:
        if len(_CACHE) > 256:
            _CACHE.clear()
        _CACHE[cache_key] = (now_m, sig, out)
    return dict(out)


_WS_SUMMARY_CACHE: dict[str, tuple[float, int, dict[str, Any]]] = {}
_COV_CACHE: dict[str, tuple[float, str, dict[str, Any]]] = {}
_SWEEP_LAST_TS: dict[str, float] = {}


def get_cached_workspace_summary(
    workspaces_dir: Path,
    ops_dir: Path,
    agent_low: str,
    builder_fn: Any,
    *,
    ttl_sec: float = 30.0,
) -> dict[str, Any]:
    """Cache workspace directory scan by dir mtime_ns + short TTL to keep hot reads <200ms."""
    ws_dir = Path(workspaces_dir) / agent_low
    try:
        mtime_ns = ws_dir.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    ckey = f"{ws_dir}::{agent_low}"
    now_m = time.monotonic()
    with _CACHE_LOCK:
        hit = _WS_SUMMARY_CACHE.get(ckey)
        if hit and (now_m - hit[0]) < ttl_sec and hit[1] == mtime_ns:
            return dict(hit[2])
    val = builder_fn(workspaces_dir, ops_dir, agent_low)
    with _CACHE_LOCK:
        if len(_WS_SUMMARY_CACHE) > 256:
            _WS_SUMMARY_CACHE.clear()
        _WS_SUMMARY_CACHE[ckey] = (now_m, mtime_ns, dict(val) if isinstance(val, dict) else {})
    return val


def get_cached_release_coverage(
    ops_dir: Path,
    server_version: str,
    builder_fn: Any,
    *,
    ttl_sec: float = 60.0,
) -> dict[str, Any]:
    """Cache release coverage computation keyed by tickets.json (mtime_ns, size)."""
    tp = Path(ops_dir) / "tickets.json"
    try:
        st = tp.stat()
        sig = f"{server_version}:{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        sig = f"{server_version}:0:0"
    ckey = f"{Path(ops_dir).resolve()}::{server_version}"
    now_m = time.monotonic()
    with _CACHE_LOCK:
        hit = _COV_CACHE.get(ckey)
        if hit and (now_m - hit[0]) < ttl_sec and hit[1] == sig:
            return dict(hit[2])
    val = builder_fn()
    with _CACHE_LOCK:
        if len(_COV_CACHE) > 64:
            _COV_CACHE.clear()
        _COV_CACHE[ckey] = (now_m, sig, dict(val) if isinstance(val, dict) else {})
    return val


def maybe_run_throttled_stale_review_sweep(ops_dir: Path, *, min_interval_sec: float = 600.0) -> list[dict[str, Any]]:
    """Run >24h stale review reassignment AND watermark load rebalancing at most once per `min_interval_sec`."""
    key = str(Path(ops_dir).resolve())
    now_m = time.monotonic()
    with _CACHE_LOCK:
        last = _SWEEP_LAST_TS.get(key, 0.0)
        if (now_m - last) < min_interval_sec:
            return []
        _SWEEP_LAST_TS[key] = now_m
    from plugins.org_proactive.audit_closure_gates import auto_reassign_stale_reviews, rebalance_overloaded_reviews
    moved = auto_reassign_stale_reviews(ops_dir, stale_hours=24.0)
    moved.extend(rebalance_overloaded_reviews(ops_dir, max_per_reviewer=3))
    return moved


def format_server_timing(timing_ms: dict[str, float]) -> str:
    """Build standard HTTP Server-Timing header string from stage durations."""
    parts = [f"{k};dur={round(float(v), 1)}" for k, v in timing_ms.items() if isinstance(v, (int, float))]
    return ", ".join(parts)

