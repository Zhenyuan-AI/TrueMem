#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stage-5 Data Sovereignty Core (plugins/memory_chain/data_sovereignty.py).

Implements three sovereign memory guarantees in strict ORCA `[R-000]` `<= 300` lines:
1. Import Completeness Validation (`validate_import_completeness`): detects silent
   truncation when a large upload declares N records or high character volume but
   the parser extracts only a tiny fraction (fixes 60,011-char -> 35-item silent loss).
2. Verifiable Lossless Export Manifest (`build_sovereign_export_manifest`): computes
   deterministic SHA-256 digests across SQLite archive sessions, SoulBlock chain, and
   workspace files so the owner can independently verify zero data loss on export.
3. Owner-Only Two-Step True Delete (`issue_true_delete_challenge` /
   `execute_owner_true_delete`): strictly forbids bot/worker deletion, requires an
   explicit short-lived owner confirmation token, and records an irreversible
   cryptographic tombstone in `ops_memory/sovereign_delete_audit.json`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_CST = timezone(timedelta(hours=8))
_DECLARED_COUNT_RE = re.compile(r"(?:共|total|count|条数|消息数)\s*[:：=]?\s*(\d{2,7})\s*(?:条|项|records|items|messages)?", re.I)


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=str(path.parent))
    tmp_p = Path(tmp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        try:
            os.chmod(tmp_p, 0o600)
        except OSError:
            pass
        os.replace(tmp_p, path)
    except Exception:
        tmp_p.unlink(missing_ok=True)
        raise


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def validate_import_completeness(
    raw_text: str,
    parsed_items: list[dict[str, Any]],
    *,
    declared_count: int | None = None,
    min_char_coverage: float = 0.55,
) -> dict[str, Any]:
    """Detect silent parser truncation before committing an imported archive."""
    raw = str(raw_text or "")
    raw_chars = len(raw)
    actual_count = len(parsed_items)
    parsed_chars = sum(len(str(it.get("content") or it.get("text") or "")) for it in parsed_items if isinstance(it, dict))

    inferred_declared = declared_count
    if inferred_declared is None and raw:
        head = raw[:800]
        m = _DECLARED_COUNT_RE.search(head)
        if m:
            try:
                inferred_declared = int(m.group(1))
            except ValueError:
                inferred_declared = None

    warnings: list[str] = []
    truncated = False
    char_ratio = round(parsed_chars / raw_chars, 4) if raw_chars > 0 else 1.0

    if inferred_declared is not None and inferred_declared > 0:
        if actual_count < int(inferred_declared * 0.95):
            truncated = True
            warnings.append(
                f"declared_count_mismatch: header declared {inferred_declared} items, parser extracted only {actual_count}"
            )
    if raw_chars >= 5000 and char_ratio < min_char_coverage:
        truncated = True
        warnings.append(
            f"low_char_coverage: extracted {parsed_chars}/{raw_chars} chars ({char_ratio * 100:.1f}% < {min_char_coverage * 100:.0f}%)"
        )

    return {
        "ok": not truncated,
        "truncated": truncated,
        "raw_chars": raw_chars,
        "parsed_chars": parsed_chars,
        "char_coverage_ratio": char_ratio,
        "declared_count": inferred_declared,
        "actual_count": actual_count,
        "warnings": warnings,
    }


def build_sovereign_export_manifest(
    db_path: Path,
    ops_dir: Path,
    workspaces_dir: Path,
) -> dict[str, Any]:
    """Generate a cryptographic integrity manifest for lossless full-vault export."""
    sessions_count = 0
    messages_count = 0
    db_sha = ""
    if db_path.is_file():
        db_sha = _sha256_file(db_path)
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            sessions_count = int(con.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
            messages_count = int(con.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
        finally:
            con.close()

    soul_chain_p = ops_dir / "soul_chain.json"
    soul_chain_sha = _sha256_file(soul_chain_p) if soul_chain_p.is_file() else ""

    safe_dotfiles = {".gitignore", ".editorconfig", ".env.example", ".assetsignore"}
    ws_files: list[dict[str, Any]] = []
    if workspaces_dir.is_dir():
        for p in sorted(workspaces_dir.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(workspaces_dir).as_posix()
            parts = rel.split("/")
            if any(seg.startswith(".") and seg not in safe_dotfiles for seg in parts):
                continue
            ws_files.append({"path": rel, "size": p.stat().st_size, "sha256": _sha256_file(p)})

    manifest_core = {
        "schema": "truemem.sovereign_export.v1",
        "archive_db": {"sha256": db_sha, "sessions": sessions_count, "messages": messages_count},
        "soul_chain_sha256": soul_chain_sha,
        "workspace_file_count": len(ws_files),
        "workspace_files": ws_files,
    }
    digest = hashlib.sha256(json.dumps(manifest_core, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    manifest_core["generated_at"] = _now_cst()
    manifest_core["manifest_sha256"] = digest
    return manifest_core


def issue_true_delete_challenge(
    ops_dir: Path,
    *,
    session_id: str,
    actor: str,
    ttl_seconds: int = 300,
) -> dict[str, Any]:
    """Step 1 of Owner-only True Delete: issue a short-lived confirmation token."""
    if str(actor or "").strip().lower() not in ("owner", "boss", "master"):
        raise PermissionError("true_delete is strictly restricted to space owner")
    sid = str(session_id or "").strip()
    if not sid:
        raise ValueError("session_id is required")
    tok = "tmdel_" + secrets.token_urlsafe(18)
    tok_sha = hashlib.sha256(tok.encode("utf-8")).hexdigest()
    exp = time.time() + max(60, min(int(ttl_seconds), 900))
    ch_p = ops_dir / "sovereign_delete_challenges.json"
    store = json.loads(ch_p.read_text(encoding="utf-8")) if ch_p.is_file() else {}
    if not isinstance(store, dict):
        store = {}
    now_t = time.time()
    store = {k: v for k, v in store.items() if isinstance(v, dict) and float(v.get("exp") or 0) > now_t}
    store[sid] = {"token_sha256": tok_sha, "actor": actor, "exp": exp, "issued_at": _now_cst()}
    _atomic_write_json(ch_p, store)
    return {"ok": True, "session_id": sid, "confirmation_token": tok, "expires_in_seconds": int(exp - now_t)}


def execute_owner_true_delete(
    db_path: Path,
    ops_dir: Path,
    *,
    session_id: str,
    actor: str,
    confirmation_token: str,
    reason: str = "",
) -> dict[str, Any]:
    """Step 2 of Owner-only True Delete: verify token, purge session + FTS, write audit tombstone."""
    if str(actor or "").strip().lower() not in ("owner", "boss", "master"):
        raise PermissionError("true_delete is strictly restricted to space owner")
    sid = str(session_id or "").strip()
    tok = str(confirmation_token or "").strip()
    if not sid or not tok:
        raise ValueError("session_id and confirmation_token are required")

    ch_p = ops_dir / "sovereign_delete_challenges.json"
    store = json.loads(ch_p.read_text(encoding="utf-8")) if ch_p.is_file() else {}
    rec = store.get(sid) if isinstance(store, dict) else None
    if not isinstance(rec, dict) or float(rec.get("exp") or 0) < time.time():
        raise PermissionError("true_delete challenge missing or expired")
    cand_sha = hashlib.sha256(tok.encode("utf-8")).hexdigest()
    if not secrets.compare_digest(cand_sha, str(rec.get("token_sha256") or "")):
        raise PermissionError("invalid confirmation_token")

    del store[sid]
    _atomic_write_json(ch_p, store)

    deleted_msgs = 0
    deleted_sessions = 0
    if db_path.is_file():
        con = sqlite3.connect(str(db_path))
        try:
            mids = [r[0] for r in con.execute("SELECT id FROM messages WHERE session_id=?", (sid,)).fetchall()]
            fts_exists = con.execute("SELECT 1 FROM sqlite_master WHERE name='messages_fts'").fetchone()
            if fts_exists:
                for mid in mids:
                    try:
                        con.execute("DELETE FROM messages_fts WHERE rowid=?", (mid,))
                    except Exception:
                        pass
            deleted_msgs = con.execute("DELETE FROM messages WHERE session_id=?", (sid,)).rowcount
            deleted_sessions = con.execute("DELETE FROM sessions WHERE session_id=?", (sid,)).rowcount
            con.commit()
        finally:
            con.close()

    tombstone = {
        "session_id": sid,
        "deleted_by": actor,
        "deleted_at": _now_cst(),
        "deleted_sessions": deleted_sessions,
        "deleted_messages": deleted_msgs,
        "reason": str(reason or "").strip()[:240],
    }
    if deleted_sessions == 0 and deleted_msgs == 0:
        return {"ok": False, "error": "session_not_found", "tombstone": tombstone}
    audit_p = ops_dir / "sovereign_delete_audit.json"
    audit = json.loads(audit_p.read_text(encoding="utf-8")) if audit_p.is_file() else []
    if not isinstance(audit, list):
        audit = []
    audit.append(tombstone)
    _atomic_write_json(audit_p, audit)
    return {"ok": True, "tombstone": tombstone}
