#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O2 对话存证核（plugins/memory_chain/dialogue_provenance.py）。

老板与各 Bot 真实对话 session 原文摘要（逐字 SHA-256）自动上 SoulBlock 哈希链：
1) anchor_dialogue：追加 kind="dialogue_with_boss" 块（含 session_id/bot/ts/prev_hash/block_hash），只存摘要不落原文，同 session 同摘要幂等、异摘要拒绝覆盖；
2) verify_session：实时重算原文哈希比对链上记录，返回 verified/tampered/unanchored（原文缺失为 source_missing）；
3) verify_dialogue_chain：全链完整性校验；4) count_boss_dialogue_submissions：各 Bot 近 N 天逐字提交数。
纯标准库，复用 plugins.memory_chain.soul_block；不依赖 apps、HTTP 或外部存储。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from plugins.memory_chain.soul_block import append_block, verify_chain

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback uses thread lock only
    fcntl = None  # type: ignore[assignment]

_CST = timezone(timedelta(hours=8))
_TS_FMT = "%Y-%m-%dT%H:%M:%S+08:00"
CHAIN_RELPATH = "ops_memory/dialogue_soul_chain.json"
TRANSCRIPT_DIR_RELPATH = "ops_memory/dialogue_transcripts"
CHAIN_PATH_ENV, TRANSCRIPT_DIR_ENV = "TRUEMEM_DIALOGUE_CHAIN_PATH", "TRUEMEM_DIALOGUE_TRANSCRIPT_DIR"
KIND_BOSS_DIALOGUE = SOURCE_BOSS_DIALOGUE = "dialogue_with_boss"
SOURCE_NATIVE_SESSION = "native_session"
SOURCES = (SOURCE_BOSS_DIALOGUE, SOURCE_NATIVE_SESSION)
VISIBILITY = "private"
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
TRANSCRIPT_SUFFIXES = (".json", ".txt")
_THREAD_LOCK = threading.Lock()

class ChainCorruptError(ValueError):
    """链文件不可解析或结构非法：拒绝静默清零，交由调用方告警/隔离。"""

class SessionConflictError(ValueError):
    """同一 session_id 已锚定不同原文摘要：拒绝覆盖，视为篡改/重放信号。"""

def normalize_session_id(session_id: Any) -> str:
    sid = str(session_id or "").strip()
    if not SESSION_ID_RE.match(sid):
        raise ValueError("invalid session_id (allowed: ^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$)")
    return sid

def _canonical_bytes(content: Any) -> bytes:
    """逐字字节：str 按 UTF-8 原样；bytes 原样；dict/list 用确定性 JSON。"""
    if isinstance(content, str): return content.encode("utf-8")
    if isinstance(content, (bytes, bytearray)): return bytes(content)
    return json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")

def content_sha256(content: Any) -> str: return hashlib.sha256(_canonical_bytes(content)).hexdigest()
def _resolve(ops_dir: Any, override: Any, env_name: str, relpath: str) -> Path:
    if override: return Path(override)
    env = os.environ.get(env_name, "").strip()
    return Path(env) if env else Path(ops_dir) / relpath
def resolve_chain_path(ops_dir: Any, chain_path: Any = None) -> Path: return _resolve(ops_dir, chain_path, CHAIN_PATH_ENV, CHAIN_RELPATH)
def resolve_transcript_dir(ops_dir: Any, transcript_dir: Any = None) -> Path: return _resolve(ops_dir, transcript_dir, TRANSCRIPT_DIR_ENV, TRANSCRIPT_DIR_RELPATH)

def _load_chain(path: Path, *, quarantine: bool = False) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, list) or not all(isinstance(b, dict) for b in data):
            raise ValueError("root must be a JSON array of blocks")
        return data
    except Exception as exc:
        if quarantine:
            stamp = datetime.now(_CST).strftime("%Y%m%d%H%M%S%f")
            bak = path.with_name(f"{path.name}.corrupt.{stamp}.bak")
            try:
                bak.write_bytes(path.read_bytes())
            except OSError:
                pass
        raise ChainCorruptError(f"dialogue chain corrupted at {path.name}: {exc}") from exc

@contextmanager
def _chain_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with _THREAD_LOCK, open(path.with_name(path.name + ".lock"), "a+", encoding="utf-8") as fh:
        if fcntl is not None: fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        elif os.name == "nt":
            import msvcrt, time
            while True:
                try: fh.seek(0); msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1); break
                except OSError: time.sleep(0.01)
        try: yield
        finally:
            if fcntl is not None: fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            elif os.name == "nt":
                import msvcrt
                try: fh.seek(0); msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
                except OSError: pass

def _payload(block: dict[str, Any]) -> dict[str, Any]:
    return block["payload"] if isinstance(block.get("payload"), dict) else {}

def _evidence(block: dict[str, Any]) -> dict[str, Any]:
    p = _payload(block)
    return {"session_id": p.get("session_id"), "bot": p.get("bot") or block.get("author"),
            "source": p.get("source"), "ts": block.get("ts"), "seq": block.get("seq"),
            "prev_hash": block.get("prev_hash"), "block_hash": block.get("block_hash"),
            "content_sha256": p.get("content_sha256")}

def anchor_dialogue(ops_dir: Any, *, session_id: Any, bot: str, content: Any,
                    source: str = SOURCE_BOSS_DIALOGUE, ts: str | None = None,
                    chain_path: Any = None) -> dict[str, Any]:
    """对话入仓钩子：计算原文 SHA-256 并追加 SoulBlock，返回链上证据。"""
    sid = normalize_session_id(session_id)
    bot_name = str(bot or "").strip()
    if not bot_name: raise ValueError("bot is required")
    if source not in SOURCES:
        raise ValueError(f"source must be one of {SOURCES}")
    raw = _canonical_bytes(content)
    digest = hashlib.sha256(raw).hexdigest()
    path = resolve_chain_path(ops_dir, chain_path)
    with _chain_lock(path):
        chain = _load_chain(path, quarantine=True)
        for blk in chain:
            if blk.get("kind") != KIND_BOSS_DIALOGUE:
                continue
            p = _payload(blk)
            if p.get("session_id") != sid:
                continue
            if p.get("content_sha256") != digest:
                raise SessionConflictError(f"session {sid} already anchored with a different digest")
            return {**_evidence(blk), "duplicate": True}
        payload = {"session_id": sid, "bot": bot_name, "source": source,
                   "content_sha256": digest, "content_bytes": len(raw)}
        blk = append_block(chain, ts=str(ts) if ts else datetime.now(_CST).strftime(_TS_FMT),
                           author=bot_name, kind=KIND_BOSS_DIALOGUE, payload=payload, visibility=VISIBILITY)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(chain, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    return {**_evidence(blk), "duplicate": False}

def make_transcript_loader(ops_dir: Any, transcript_dir: Any = None) -> Callable[[str], Any]:
    """默认原文读取器：<transcript_dir>/<session_id>.json（{"content": ...}）或 .txt 原文。"""
    base = resolve_transcript_dir(ops_dir, transcript_dir)

    def load(session_id: str) -> Any:
        sid = normalize_session_id(session_id)
        for suffix in TRANSCRIPT_SUFFIXES:
            fp = base / f"{sid}{suffix}"
            if not fp.is_file():
                continue
            if suffix == ".txt":
                return fp.read_text(encoding="utf-8")
            obj = json.loads(fp.read_text(encoding="utf-8"))
            return obj["content"] if isinstance(obj, dict) and "content" in obj else obj
        raise FileNotFoundError(f"transcript not found for session {sid}")

    return load

def _parse_ts(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=_CST)
    text = str(value).strip()
    if text.endswith("Z"): text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=_CST)

def verify_session(ops_dir: Any, session_id: Any, *, content: Any = None,
                   transcript_loader: Callable[[str], Any] | None = None,
                   transcript_dir: Any = None, chain_path: Any = None) -> dict[str, Any]:
    """只读验真：实时重算原文哈希并与链上记录比对，不返回原文。"""
    sid = normalize_session_id(session_id)
    path = resolve_chain_path(ops_dir, chain_path)
    out: dict[str, Any] = {"session_id": sid, "status": "unanchored", "verified": False,
                           "evidence": [], "chain_ok": None, "chain_count": 0,
                           "chain_head_hash": None, "chain_errors": [], "errors": []}
    try:
        chain = _load_chain(path)
    except ChainCorruptError as exc:
        out.update(status="tampered", chain_ok=False, errors=[{"reason": str(exc)}])
        return out
    check = verify_chain(chain)
    out.update(chain_ok=check["ok"], chain_count=check["count"],
               chain_head_hash=check["head_hash"], chain_errors=check["errors"])
    matches = [b for b in chain if b.get("kind") == KIND_BOSS_DIALOGUE
               and _payload(b).get("session_id") == sid]
    if not matches: return out
    evidence = [_evidence(b) for b in matches]
    out["evidence"] = evidence
    if len({e.get("content_sha256") for e in evidence}) > 1:
        out.update(status="tampered", errors=[{"reason": "conflicting anchors for the same session"}])
        return out
    if content is None:
        loader = transcript_loader or make_transcript_loader(ops_dir, transcript_dir)
        try:
            content = loader(sid)
        except Exception as exc:
            out.update(status="source_missing", errors=[{"reason": f"transcript unavailable: {exc}"}])
            return out
    recomputed = content_sha256(content)
    on_chain = str(evidence[0].get("content_sha256") or "")
    out["recomputed_sha256"], out["on_chain_sha256"] = recomputed, on_chain
    if recomputed != on_chain:
        out.update(status="tampered", errors=[{"reason": "recomputed digest differs from chain record"}])
        return out
    if not check["ok"]:
        out.update(status="tampered", errors=[{"reason": "soul chain integrity check failed"}])
        return out
    out.update(status="verified", verified=True)
    return out

def verify_dialogue_chain(ops_dir: Any, *, chain_path: Any = None) -> dict[str, Any]:
    """全链完整性校验：seq 连续、prev_hash 链接、block_hash 可复算、同 session 摘要不冲突。"""
    path = resolve_chain_path(ops_dir, chain_path)
    empty = {"ok": True, "count": 0, "head_hash": None, "errors": [],
             "dialogue_blocks": 0, "sessions": 0, "conflicts": []}
    if not path.is_file(): return empty
    try:
        chain = _load_chain(path)
    except ChainCorruptError as exc:
        return {**empty, "ok": False, "errors": [{"seq": None, "reason": str(exc)}]}
    res = verify_chain(chain)
    seen: dict[str, set[str]] = {}; dialogue_blocks = 0
    for blk in chain:
        if blk.get("kind") != KIND_BOSS_DIALOGUE:
            continue
        dialogue_blocks += 1
        p = _payload(blk)
        sid = p.get("session_id")
        if sid:
            seen.setdefault(str(sid), set()).add(str(p.get("content_sha256") or ""))
    conflicts = sorted(sid for sid, ds in seen.items() if len(ds) > 1)
    errors = list(res["errors"]) + [
        {"seq": None, "reason": f"conflicting anchors for session {sid}"} for sid in conflicts]
    return {"ok": res["ok"] and not conflicts, "count": res["count"], "head_hash": res["head_hash"],
            "errors": errors, "dialogue_blocks": dialogue_blocks, "sessions": len(seen),
            "conflicts": conflicts}

def count_boss_dialogue_submissions(ops_dir: Any, *, days: int = 7, now: Any = None,
                                    expected_bots: Iterable[str] | None = None,
                                    chain_path: Any = None) -> dict[str, Any]:
    """各 Bot 近 N 天「老板对话逐字提交数」：按 session_id 去重，并回报零提交的 expected_bots。"""
    if int(days) <= 0:
        raise ValueError("days must be > 0")
    until = _parse_ts(now) if now is not None else datetime.now(_CST); since = until - timedelta(days=int(days))
    path = resolve_chain_path(ops_dir, chain_path)
    chain = _load_chain(path) if path.is_file() else []
    by_bot: dict[str, int] = {}
    seen: set[str] = set()
    for blk in chain:
        if blk.get("kind") != KIND_BOSS_DIALOGUE:
            continue
        p = _payload(blk)
        sid = p.get("session_id")
        if not sid or sid in seen:
            continue
        try:
            stamp = _parse_ts(blk.get("ts"))
        except Exception:
            continue
        if not (since <= stamp <= until):
            continue
        seen.add(sid)
        bot = str(p.get("bot") or blk.get("author") or "unknown")
        by_bot[bot] = by_bot.get(bot, 0) + 1
    expected = [str(b) for b in (expected_bots or [])]
    return {"window_days": int(days), "since": since.isoformat(timespec="seconds"),
            "until": until.isoformat(timespec="seconds"), "total": sum(by_bot.values()),
            "by_bot": dict(sorted(by_bot.items())),
            "expected_missing": sorted({b for b in expected if by_bot.get(b, 0) == 0})}
