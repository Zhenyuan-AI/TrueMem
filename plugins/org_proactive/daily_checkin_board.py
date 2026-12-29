#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unified Team Daily Check-In & Token Efficiency Board
(plugins/org_proactive/daily_checkin_board.py).

Implements a single shared daily ledger so every Bot submits ONE compact record
per day (done / blocked / tomorrow + optional polling & quota efficiency stats)
instead of writing separate long per-workspace daily reports.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

TZ_CST = dt.timezone(dt.timedelta(hours=8))
STORE_FILENAME = "daily_reports.json"


def _sanitize_full(text: str) -> str:
    scripts_dir = str(Path(__file__).resolve().parents[2] / "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import pii_sanitizer  # type: ignore
    return pii_sanitizer.sanitize_text(text)


def _today_cst() -> str:
    return dt.datetime.now(TZ_CST).strftime("%Y-%m-%d")


def _now_cst() -> str:
    return dt.datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _clean_text(val: Any, max_len: int = 400) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    return _sanitize_full(s)[:max_len]


def _safe_nonneg_int(val: Any) -> int:
    try:
        n = int(val or 0)
        return max(0, min(n, 10000))
    except Exception:
        return 0


def _safe_pct(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        f = float(val)
        return round(max(0.0, min(f, 100.0)), 1)
    except Exception:
        return None


def _load_store(ops_dir: Path) -> dict[str, Any]:
    fp = Path(ops_dir) / STORE_FILENAME
    if not fp.is_file():
        return {"version": 1, "updated_at": "", "entries": []}
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("entries"), list):
            return raw
    except Exception:
        pass
    return {"version": 1, "updated_at": "", "entries": []}


def _atomic_save(ops_dir: Path, payload: dict[str, Any]) -> None:
    ops = Path(ops_dir)
    ops.mkdir(parents=True, exist_ok=True)
    target = ops / STORE_FILENAME
    fd, tmp_path = tempfile.mkstemp(prefix=".daily_reports_", suffix=".tmp", dir=str(ops))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp_path, target)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def submit_daily_report(
    ops_dir: Path,
    *,
    agent: str,
    done_today: str,
    blocked_on: str = "",
    next_tomorrow: str = "",
    date_str: str = "",
    poll_rounds: int = 0,
    idle_rounds: int = 0,
    productive_rounds: int = 0,
    quota_used_pct: float | None = None,
) -> dict[str, Any]:
    """Upsert one compact daily record for (agent, date) with efficiency metrics."""
    ag = _clean_text(agent, 80)
    if not ag:
        raise ValueError("agent is required")
    done_clean = _clean_text(done_today, 500)
    if not done_clean:
        raise ValueError("done_today is required")

    day = str(date_str or "").strip() or _today_cst()
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
        raise ValueError("date_str must be YYYY-MM-DD")

    polls = _safe_nonneg_int(poll_rounds)
    idles = _safe_nonneg_int(idle_rounds)
    prods = _safe_nonneg_int(productive_rounds)
    if polls < (idles + prods):
        polls = idles + prods
    eff_pct = round((prods / polls) * 100.0, 1) if polls > 0 else None
    idle_pct = round((idles / polls) * 100.0, 1) if polls > 0 else None

    entry: dict[str, Any] = {
        "date": day,
        "agent": ag,
        "done_today": done_clean,
        "blocked_on": _clean_text(blocked_on, 300),
        "next_tomorrow": _clean_text(next_tomorrow, 300),
        "efficiency": {
            "poll_rounds": polls,
            "idle_rounds": idles,
            "productive_rounds": prods,
            "effective_pct": eff_pct,
            "idle_pct": idle_pct,
            "quota_used_pct": _safe_pct(quota_used_pct),
        },
        "updated_at": _now_cst(),
    }

    store = _load_store(ops_dir)
    entries = [
        e for e in store.get("entries", [])
        if isinstance(e, dict)
        and not (str(e.get("date")) == day and str(e.get("agent", "")).lower() == ag.lower())
    ]
    entries.append(entry)

    # Lossless retention: never delete historical daily reports
    entries.sort(key=lambda e: (str(e.get("date", "")), str(e.get("agent", "")).lower()), reverse=True)

    store["updated_at"] = _now_cst()
    store["entries"] = entries
    _atomic_save(ops_dir, store)
    return {"ok": True, "entry": entry, "total_entries": len(entries)}


def query_daily_reports(
    ops_dir: Path,
    *,
    date_str: str = "",
    agent: str = "",
    days: int = 7,
) -> dict[str, Any]:
    """Query unified daily reports with optional date/agent filter and team summary."""
    store = _load_store(ops_dir)
    entries = [e for e in store.get("entries", []) if isinstance(e, dict)]

    day_filter = str(date_str or "").strip()
    ag_filter = str(agent or "").strip().lower()
    if day_filter:
        entries = [e for e in entries if str(e.get("date")) == day_filter]
    elif days > 0:
        cutoff = (dt.datetime.now(TZ_CST) - dt.timedelta(days=max(1, min(int(days), 90)))).strftime("%Y-%m-%d")
        entries = [e for e in entries if str(e.get("date", "")) >= cutoff]

    if ag_filter:
        entries = [e for e in entries if str(e.get("agent", "")).lower() == ag_filter]

    eff_vals = [
        float(e["efficiency"]["effective_pct"])
        for e in entries
        if isinstance(e.get("efficiency"), dict) and e["efficiency"].get("effective_pct") is not None
    ]
    blocked_cnt = sum(1 for e in entries if str(e.get("blocked_on") or "").strip() not in ("", "无", "none", "-"))

    return {
        "ok": True,
        "date_filter": day_filter or f"last_{days}_days",
        "agent_filter": ag_filter or "all",
        "summary": {
            "submitted_count": len(entries),
            "unique_agents": len({str(e.get("agent", "")).lower() for e in entries}),
            "blocked_count": blocked_cnt,
            "avg_effective_pct": round(sum(eff_vals) / len(eff_vals), 1) if eff_vals else None,
        },
        "entries": entries,
    }
