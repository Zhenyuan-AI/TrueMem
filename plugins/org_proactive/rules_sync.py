#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Global Rules Version & Stale-Alignment Enforcement
(plugins/org_proactive/rules_sync.py).

Provides a deterministic constitution/rules version fingerprint from `ops_memory/HOT_RULES.md`
and tracks per-agent acknowledgements in `ops_memory/rules_ack_ledger.json` (0600, atomic).
Every agent calling `archive_get_my_work` mechanically sees `rules_version` and
`rules_stale=True` whenever global rules change from any channel, eliminating manual relaying.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_CST = timezone(timedelta(hours=8))


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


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
        tmp_path.unlink(missing_ok=True)
        raise


def _load_ledger(ops_dir: Path) -> dict[str, Any]:
    lp = Path(ops_dir) / "rules_ack_ledger.json"
    if not lp.is_file():
        return {"version": 1, "acks": {}}
    try:
        raw = json.loads(lp.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("acks"), dict):
            return raw
    except Exception:
        pass
    return {"version": 1, "acks": {}}


def compute_rules_version(ops_dir: Path) -> dict[str, str]:
    """Return deterministic 12-char SHA-256 fingerprint and mtime string for HOT_RULES.md."""
    fp = Path(ops_dir) / "HOT_RULES.md"
    if not fp.is_file():
        return {"rules_version": "", "updated_at": ""}
    raw = fp.read_bytes()
    ver = hashlib.sha256(raw).hexdigest()[:12]
    try:
        dt = datetime.fromtimestamp(fp.stat().st_mtime, tz=_CST)
        upd = dt.strftime("%Y-%m-%d %H:%M:%S +08:00")
    except OSError:
        upd = ""
    return {"rules_version": ver, "updated_at": upd}


def record_rules_ack(ops_dir: Path, agent: str) -> dict[str, Any]:
    """Record that `agent` read/synced the current global rules version."""
    ops = Path(ops_dir)
    ag = str(agent or "").strip()
    info = compute_rules_version(ops)
    ver = info["rules_version"]
    if not ag or not ver:
        return {"ok": True, "rules_version": ver, "acked": False}
    ledger = _load_ledger(ops)
    ledger["acks"][ag] = {"rules_version": ver, "acked_at": _now_cst()}
    _atomic_write_json(ops / "rules_ack_ledger.json", ledger)
    return {"ok": True, "agent": ag, "rules_version": ver, "acked": True}


def check_agent_rules_sync(ops_dir: Path, agent: str) -> dict[str, Any]:
    """Check whether `agent` has synced the latest global rules version."""
    ops = Path(ops_dir)
    ag = str(agent or "").strip()
    info = compute_rules_version(ops)
    ver = info["rules_version"]
    if not ver:
        return {"rules_version": "", "acked_version": "", "rules_stale": False, "updated_at": ""}
    ledger = _load_ledger(ops)
    rec = ledger.get("acks", {}).get(ag)
    acked = str(rec.get("rules_version") or "") if isinstance(rec, dict) else ""
    return {
        "rules_version": ver,
        "acked_version": acked,
        "rules_stale": acked != ver,
        "updated_at": info["updated_at"],
    }
