#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O2 Sidecar Detachable WuXing Memory Index (plugins/memory_chain/wuxing_memory_index.py).

Stores 5-element classification metadata for memory documents in a non-invasive sidecar
index (ops_memory/wuxing_memory_index.json) without modifying raw memory text or SoulBlocks.
Supports complementary retrieval:
- specialize: match a Bot's dominant element to deepen domain expertise;
- complement: match a Bot's weakest element to fill blind spots ("不及则补缺").

Write-path hardening: a corrupted index file is never treated as an empty index on the
write path. `upsert_memory_tag` loads with strict=True (corrupt => quarantine copy +
MemoryIndexCorruptError, fail-closed, nothing overwritten), runs the read-modify-write
under a cross-process file lock, and saves via a unique temp file + fsync + os.replace.
Read-only queries stay non-destructive (strict=False => []).
"""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from core.contracts.teams import EcologyTag
from core.contracts.wuxing import WUXING_KEYS
from plugins.memory_chain.soul_block import file_lock, quarantine_file


class MemoryIndexCorruptError(ValueError):
    """五行记忆索引文件损坏；已隔离副本，写入路径 fail-closed。"""


def _is_enabled() -> bool:
    raw = str(os.environ.get("WUXING_ENABLED", "1")).strip().lower()
    return raw not in ("0", "false", "off", "no")


def _index_path(ops_dir: Path) -> Path:
    return Path(ops_dir) / "wuxing_memory_index.json"


def load_memory_index(ops_dir: Path, *, strict: bool = False) -> dict[str, dict[str, Any]]:
    """Load the sidecar index.

    strict=False (read path): corrupt file => {} (never modifies the file).
    strict=True  (write path): corrupt file => quarantine copy + MemoryIndexCorruptError.
    """
    if not _is_enabled():
        return {}
    fp = _index_path(ops_dir)
    if not fp.is_file():
        return {}
    try:
        data = json.loads(fp.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("root must be a JSON object")
        items = data.get("entries", data) if isinstance(data, dict) else None
        if not isinstance(items, dict):
            raise ValueError("entries must be a JSON object")
        return items
    except Exception as exc:
        if strict:
            bak = quarantine_file(fp, reason="corrupt")
            raise MemoryIndexCorruptError(
                f"wuxing_memory_index.json corrupted (quarantined to {bak.name}): {exc}") from exc
        return {}


def upsert_memory_tag(
    ops_dir: Path,
    *,
    doc_id: str,
    title: str,
    tag: EcologyTag | None,
    source_path: str = "",
) -> dict[str, Any] | None:
    """Index or update one memory document's 5-element sidecar metadata.

    Fail-closed on a corrupted index; serialized across processes by a lock file.
    """
    if not _is_enabled() or tag is None:
        return None
    did = str(doc_id or "").strip()
    if not did:
        raise ValueError("doc_id is required")
    fp = _index_path(ops_dir)
    fp.parent.mkdir(parents=True, exist_ok=True)
    rec = {
        "doc_id": did,
        "title": str(title or "")[:140],
        "source_path": str(source_path or "")[:200],
        "primary_element": tag.primary_element,
        "scores": {k: round(float(tag.scores.get(k, 0.2)), 4) for k in WUXING_KEYS},
        "confidence": round(float(tag.confidence), 4),
        "advisory_only": True,
    }
    with file_lock(fp.with_name(fp.name + ".lock")):
        entries = load_memory_index(ops_dir, strict=True)
        entries[did] = rec
        tmp = fp.with_name(f".{fp.name}.{os.getpid()}.{uuid.uuid4().hex[:10]}.tmp")
        payload = json.dumps({"entries": entries}, ensure_ascii=False, indent=2)
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, fp)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
    return rec


def query_complementary_memories(
    ops_dir: Path,
    *,
    dominant_element: str,
    weak_element: str,
    limit: int = 4,
) -> list[dict[str, Any]]:
    """Return balanced memory pointers: half matching dominant (专攻), half matching weak (补缺)."""
    if not _is_enabled():
        return []
    entries = list(load_memory_index(ops_dir).values())
    if not entries:
        return []
    dom = str(dominant_element or "earth")
    weak = str(weak_element or "water")
    half = max(1, int(limit) // 2)

    by_dom = sorted(entries, key=lambda e: float((e.get("scores") or {}).get(dom, 0.0)), reverse=True)
    by_weak = sorted(entries, key=lambda e: float((e.get("scores") or {}).get(weak, 0.0)), reverse=True)

    picked: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in by_dom[:half]:
        did = str(item.get("doc_id"))
        if did and did not in seen:
            seen.add(did)
            picked.append({**item, "match_reason": "specialize"})
    for item in by_weak:
        if len(picked) >= limit:
            break
        did = str(item.get("doc_id"))
        if did and did not in seen:
            seen.add(did)
            picked.append({**item, "match_reason": "complement"})
    return picked[:limit]
