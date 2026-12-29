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
