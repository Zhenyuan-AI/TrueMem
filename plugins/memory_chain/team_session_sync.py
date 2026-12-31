#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Incremental Team Session & Tool-Trace Sync (plugins/memory_chain/team_session_sync.py).

Ingests sanitized multi-agent verbatim session messages and tool-call traces incrementally
into `lossless_archive.db` so team sessions appear automatically on the Year-Ring while
maintaining per-agent watermarks in `ops_memory/team_session_sync_state.json`.
Zero hardcoding, PII/CVV sanitized, ORCA [R-000] <=500 lines.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(_ROOT / "scripts"))

import archive_store  # noqa: E402
import pii_sanitizer  # noqa: E402

_CST = timezone(timedelta(hours=8))
_STATE_FILE = "team_session_sync_state.json"


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _load_state(ops_dir: Path) -> dict[str, Any]:
    fp = Path(ops_dir) / _STATE_FILE
    if not fp.is_file():
        return {"agents": {}, "updated_at": ""}
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {"agents": {}, "updated_at": ""}
    except Exception:
        return {"agents": {}, "updated_at": ""}


def _save_state(ops_dir: Path, state: dict[str, Any]) -> None:
    fp = Path(ops_dir) / _STATE_FILE
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sync_agent_sessions_incremental(
    db_path: Path,
    ops_dir: Path,
    *,
    agent: str,
    sessions: list[dict[str, Any]],
) -> dict[str, Any]:
    """Incrementally upsert sanitized agent verbatim sessions + tool traces into `lossless_archive.db`."""
    ag = str(agent or "").strip().lower()
    if not ag:
        raise ValueError("agent is required")
    state = _load_state(ops_dir)
    agents_map = state.setdefault("agents", {})
    ag_state = agents_map.setdefault(ag, {"session_hashes": {}, "synced_sessions": 0, "last_sync_at": ""})
    seen_hashes: dict[str, str] = ag_state.setdefault("session_hashes", {})

    ingested = 0
    skipped_unchanged = 0
    traces_written = 0
    messages_written = 0

    with archive_store.ArchiveStore(Path(db_path)) as store:
        for item in sessions:
            if not isinstance(item, dict):
                continue
            sid = str(item.get("session_id") or "").strip()
            if not sid:
                continue
            raw_msgs = item.get("messages") if isinstance(item.get("messages"), list) else []
            raw_traces = item.get("traces") if isinstance(item.get("traces"), list) else []
            digest = hashlib.sha256(
                json.dumps({"t": item.get("title"), "m": raw_msgs, "tr": raw_traces}, ensure_ascii=False, sort_keys=True).encode("utf-8")
            ).hexdigest()[:16]
            if seen_hashes.get(sid) == digest:
                skipped_unchanged += 1
                continue

            clean_title = pii_sanitizer.sanitize_text(str(item.get("title") or sid)[:160])
            clean_summary = pii_sanitizer.sanitize_text(str(item.get("summary") or clean_title)[:400])
            date_str = str(item.get("date_str") or item.get("started_at") or _now_cst()[:10])[:10]
            updated_at = str(item.get("updated_at") or _now_cst()[:19])

            clean_msgs: list[dict[str, Any]] = []
            for idx, m in enumerate(raw_msgs, start=1):
                if not isinstance(m, dict):
                    continue
                clean_msgs.append(
                    {
                        "turn_no": int(m.get("turn_no") or idx),
                        "role": str(m.get("role") or "assistant")[:24],
                        "content": pii_sanitizer.sanitize_text(str(m.get("content") or "")),
                        "ts": str(m.get("ts") or updated_at),
                    }
                )

            store.upsert_session(
                session_id=sid,
                source_platform=ag,
                source_bucket="team_sync",
                date_str=date_str,
                title=clean_title,
                summary=clean_summary,
                is_external_upload=False,
                turn_count=len(clean_msgs),
                tool_call_count=len(raw_traces),
            )
            store.replace_session_messages(sid, clean_msgs)
            messages_written += len(clean_msgs)

            if raw_traces and hasattr(store, "replace_session_traces"):
                clean_traces = []
                for idx, tr in enumerate(raw_traces, start=1):
                    if not isinstance(tr, dict):
                        continue
                    clean_traces.append(
                        {
                            "seq": int(tr.get("seq") or idx),
                            "tool_name": str(tr.get("tool_name") or "unknown")[:80],
                            "status": str(tr.get("status") or "ok")[:32],
                            "summary": pii_sanitizer.sanitize_text(str(tr.get("summary") or ""))[:300],
                            "ts": str(tr.get("ts") or updated_at),
                        }
                    )
                store.replace_session_traces(sid, clean_traces)
                traces_written += len(clean_traces)

            seen_hashes[sid] = digest
            ingested += 1

        store.commit()
        row = store.conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE lower(trim(source_platform)) = ? AND coalesce(source_bucket,'') NOT IN ('relay','ticket','trash')",
            (ag,),
        ).fetchone()
        year_ring_total = int(row[0] if row else 0)

    ag_state["synced_sessions"] = len(seen_hashes)
    ag_state["last_sync_at"] = _now_cst()
    state["updated_at"] = ag_state["last_sync_at"]
    _save_state(ops_dir, state)
    return {
        "ok": True,
        "agent": ag,
        "ingested_sessions": ingested,
        "skipped_unchanged": skipped_unchanged,
        "messages_written": messages_written,
        "traces_written": traces_written,
        "year_ring_visible_sessions": year_ring_total,
    }
