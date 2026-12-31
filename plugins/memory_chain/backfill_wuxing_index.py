#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Incremental WuXing Memory Index Backfill (plugins/memory_chain/backfill_wuxing_index.py).

Scans historical sessions from `lossless_archive.db` incrementally (checkpointed via
`ops_memory/wuxing_backfill_state.json`) and populates the non-invasive sidecar
`ops_memory/wuxing_memory_index.json` without modifying raw memory text or SoulBlocks.
Pure stdlib, zero LLM calls, zero cross-plugin imports (ORCA [R-000]).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from core.contracts.teams import EcologyTag
from core.contracts.wuxing import WUXING_KEYS
from plugins.memory_chain.wuxing_memory_index import load_memory_index, upsert_memory_tag

_CST = timezone(timedelta(hours=8))
_STATE_FILE = "wuxing_backfill_state.json"

_ELEMENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "wood": ("规划", "架构", "设计", "启动", "原型", "成长", "路线", "蓝图", "plan", "design", "roadmap", "growth"),
    "fire": ("发布", "展示", "界面", "前端", "移动端", "视觉", "体验", "交付", "launch", "ui", "ux", "render", "demo"),
    "earth": ("存储", "归档", "稳健", "记忆", "文档", "数据", "数据库", "同步", "backup", "sqlite", "archive", "vault"),
    "metal": ("审计", "安全", "门禁", "测试", "红队", "脱敏", "权限", "校验", "audit", "security", "test", "gate", "verify"),
    "water": ("排查", "复盘", "流转", "调度", "协议", "总线", "检索", "分析", "debug", "trace", "bus", "search", "flow"),
}


def classify_session_wuxing(title: str, summary: str) -> EcologyTag:
    """Deterministic lightweight 5-element classifier for historical memory sessions."""
    blob = f"{title or ''} {summary or ''}".lower()
    raw_hits: dict[str, float] = {}
    for elem in WUXING_KEYS:
        kws = _ELEMENT_KEYWORDS.get(elem, ())
        hits = sum(1 for kw in kws if kw in blob)
        raw_hits[elem] = 0.2 + float(hits)
    total = sum(raw_hits.values()) or 1.0
    scores = {k: round(raw_hits[k] / total, 4) for k in WUXING_KEYS}
    ranked = sorted(scores.items(), key=lambda x: (-x[1], x[0]))
    primary = ranked[0][0]
    confidence = round(min(0.95, max(0.25, ranked[0][1] - ranked[1][1] + 0.35)), 4)
    return EcologyTag(primary_element=primary, scores=scores, confidence=confidence)


def _load_state(ops_dir: Path) -> dict[str, Any]:
    fp = Path(ops_dir) / _STATE_FILE
    if not fp.is_file():
        return {"last_updated_at": "", "indexed_count": 0}
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {"last_updated_at": "", "indexed_count": 0}
    except Exception:
        return {"last_updated_at": "", "indexed_count": 0}


def _save_state(ops_dir: Path, state: dict[str, Any]) -> None:
    fp = Path(ops_dir) / _STATE_FILE
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def backfill_wuxing_index(
    db_path: Path,
    ops_dir: Path,
    *,
    limit: int = 500,
    full: bool = False,
) -> dict[str, Any]:
    """Incrementally backfill historical sessions from SQLite archive into WuXing sidecar index."""
    db_p = Path(db_path)
    ops_p = Path(ops_dir)
    if not db_p.is_file():
        return {"ok": False, "error": f"archive db not found: {db_p}", "processed": 0, "skipped": 0}

    existing = {} if full else load_memory_index(ops_p, strict=False)
    state = _load_state(ops_p)
    last_ts = "" if full else str(state.get("last_updated_at") or "")
    lim = max(1, min(int(limit), 5000))

    con = sqlite3.connect(f"file:{db_p}?mode=ro", uri=True)
    try:
        if last_ts:
            rows = con.execute(
                """
                SELECT session_id, title, summary, source_platform, coalesce(updated_at, date_str, '') AS ts
                FROM sessions
                WHERE coalesce(source_bucket, '') NOT IN ('relay', 'ticket', 'trash')
                  AND coalesce(updated_at, date_str, '') >= ?
                ORDER BY ts ASC
                LIMIT ?
                """,
                (last_ts, lim),
            ).fetchall()
        else:
            rows = con.execute(
                """
                SELECT session_id, title, summary, source_platform, coalesce(updated_at, date_str, '') AS ts
                FROM sessions
                WHERE coalesce(source_bucket, '') NOT IN ('relay', 'ticket', 'trash')
                ORDER BY ts ASC
                LIMIT ?
                """,
                (lim,),
            ).fetchall()
    finally:
        con.close()

    processed = 0
    skipped = 0
    max_ts = last_ts
    dist: dict[str, int] = {k: 0 for k in WUXING_KEYS}
    for sid, title, summary, platform, ts in rows:
        sid_s = str(sid or "").strip()
        if not sid_s:
            continue
        if (not full) and sid_s in existing:
            skipped += 1
        else:
            tag = classify_session_wuxing(str(title or ""), str(summary or ""))
            upsert_memory_tag(
                ops_p,
                doc_id=sid_s,
                title=str(title or sid_s),
                tag=tag,
                source_path=f"db://{platform or 'archive'}/{sid_s}",
            )
            dist[tag.primary_element] = dist.get(tag.primary_element, 0) + 1
            processed += 1
        ts_s = str(ts or "")
        if ts_s > max_ts:
            max_ts = ts_s

    new_state = {
        "last_updated_at": max_ts,
        "last_run_at": datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00"),
        "indexed_count": len(existing) + processed,
        "last_batch_processed": processed,
        "last_batch_skipped": skipped,
    }
    _save_state(ops_p, new_state)
    return {
        "ok": True,
        "processed": processed,
        "skipped": skipped,
        "total_indexed": new_state["indexed_count"],
        "element_distribution": dist,
        "watermark": max_ts,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Incremental WuXing sidecar index backfill for TrueMem archive DB.")
    ap.add_argument("--db", default="knowledge/lossless_archive.db", help="Path to lossless_archive.db")
    ap.add_argument("--ops-dir", default="ops_memory", help="Path to ops_memory directory")
    ap.add_argument("--limit", type=int, default=500, help="Max sessions per incremental batch")
    ap.add_argument("--full", action="store_true", help="Re-classify all sessions ignoring checkpoint")
    args = ap.parse_args(argv)
    res = backfill_wuxing_index(Path(args.db), Path(args.ops_dir), limit=args.limit, full=args.full)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
