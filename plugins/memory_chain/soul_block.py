#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O2 可插拔 SoulBlock 哈希记忆链核（plugins/memory_chain/soul_block.py）。

纯标准库、零耦合存储/HTTP 层，可拆卸可替换：
1) 前驱哈希链：每块含 prev_hash，创世块 prev_hash 为全零常量；
2) 防篡改校验 verify_chain：重算每块哈希并核对 seq/prev 链接，校验
   version / visibility 枚举与未知字段，并可用外部锚点（anchor）检出
   空链/尾截断/整史重算；
3) 确定性导出/重导对账：canonical JSON 序列化，导出再导入哈希逐块一致；
4) 落盘硬化：跨进程文件锁 file_lock、唯一临时名原子写
   save_chain_atomic、损坏文件隔离（quarantine）后 fail-closed 的 load_chain
   与 append_to_chain_file，追加前先验链，拒绝在断链/篡改链上续签。

哈希覆盖全部权限相关字段（含 visibility），改权限而不断链不成立。
调用方负责持久化与授权裁决，本模块只做链的构造与校验。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional

GENESIS_PREV = "0" * 64
BLOCK_VERSION = 1
VALID_VISIBILITIES = frozenset({"private", "team", "public"})
_HASH_FIELDS = ("version", "seq", "prev_hash", "ts", "author", "kind",
                "visibility", "payload")
ALLOWED_FIELDS = frozenset(_HASH_FIELDS) | {"block_hash"}


class ChainCorruptError(ValueError):
    """链文件无法解析（JSON 损坏/根不是数组）；已隔离副本，调用方须 fail-closed。"""


class ChainIntegrityError(ValueError):
    """链校验失败（篡改/断链/锚点不符/枚举非法），拒绝在其上追加。"""


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def compute_hash(block: dict[str, Any]) -> str:
    """对块的全部签名字段做 canonical SHA-256（不含 block_hash 本身）。"""
    signed = {k: block.get(k) for k in _HASH_FIELDS}
    return hashlib.sha256(_canonical(signed).encode("utf-8")).hexdigest()


def _valid_visibilities() -> frozenset[str]:
    extra = {v.strip() for v in os.environ.get("TRUEMEM_SOUL_VISIBILITIES", "").split(",") if v.strip()}
    return VALID_VISIBILITIES | extra


def _is_hex64(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def make_block(seq: int, prev_hash: str, ts: str, author: str, kind: str,
               payload: Any, visibility: str = "private") -> dict[str, Any]:
    """构造一个已封印的 SoulBlock。ts 由调用方传入，保证确定性可复算。"""
    if isinstance(seq, bool) or int(seq) < 0:
        raise ValueError("seq must be >= 0")
    vis = str(visibility)
    if vis not in _valid_visibilities():
        raise ValueError(f"invalid visibility: {visibility!r} (allowed: {sorted(_valid_visibilities())})")
    block: dict[str, Any] = {
        "version": BLOCK_VERSION,
        "seq": int(seq),
        "prev_hash": str(prev_hash),
        "ts": str(ts),
        "author": str(author),
        "kind": str(kind),
        "visibility": vis,
        "payload": payload,
    }
    block["block_hash"] = compute_hash(block)
    return block


def verify_chain(blocks: Iterable[dict[str, Any]], *,
                 anchor: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """校验整链：seq 连续、prev 链接正确、每块哈希可重算一致、枚举与字段合法。

    anchor={"count": n, "head_hash": h} 为外部锚点（链外异地保存的前缀检查点）：
    count > 链长 => 尾截断；count>0 且第 count 块的 block_hash != h => 锚点之后
    的历史被重写（整史重算可检出）；链为空但锚点 count>0 同样报错。

    返回 {"ok": bool, "count": int, "head_hash": str|None, "errors": [...],
    "anchor_checked": bool}，errors 每项含 seq 与 reason，便于定位首个断点。
    """
    items = list(blocks)
    errors: list[dict[str, Any]] = []
    valid_vis = _valid_visibilities()
    prev_hash = GENESIS_PREV
    for idx, block in enumerate(items):
        if not isinstance(block, dict):
            errors.append({"seq": None, "reason": f"block #{idx} is not an object"})
            prev_hash = ""
            continue
        seq = block.get("seq")
        unknown = sorted(set(block) - ALLOWED_FIELDS)
        if unknown:
            errors.append({"seq": seq, "reason": f"unknown field(s): {unknown}"})
        version = block.get("version")
        if isinstance(version, bool) or version != BLOCK_VERSION:
            errors.append({"seq": seq, "reason": f"unsupported version: {version!r}"})
        if block.get("visibility") not in valid_vis:
            errors.append({"seq": seq, "reason": f"invalid visibility: {block.get('visibility')!r}"})
        if isinstance(seq, bool) or not isinstance(seq, int) or seq != idx:
            errors.append({"seq": seq, "reason": f"seq gap: expect {idx}"})
        if block.get("prev_hash") != prev_hash:
            errors.append({"seq": seq, "reason": "prev_hash link broken"})
        if not _is_hex64(block.get("block_hash")):
            errors.append({"seq": seq, "reason": "block_hash malformed"})
        elif compute_hash(block) != block.get("block_hash"):
            errors.append({"seq": seq, "reason": "block_hash mismatch (tampered)"})
        prev_hash = str(block.get("block_hash") or "")
    anchor_checked = anchor is not None
    if anchor is not None:
        acount = anchor.get("count", 0) if isinstance(anchor, Mapping) else None
        ahead = str(anchor.get("head_hash") or "") if isinstance(anchor, Mapping) else ""
        if isinstance(acount, bool) or not isinstance(acount, int) or acount < 0:
            errors.append({"seq": None, "reason": f"malformed anchor: {anchor!r}"})
        elif acount > len(items):
            errors.append({"seq": None,
                           "reason": f"tail truncated: anchor count {acount} > chain count {len(items)}"})
        elif acount > 0:
            tail = items[acount - 1]
            got = tail.get("block_hash") if isinstance(tail, dict) else None
            if str(got or "") != ahead:
                errors.append({"seq": acount - 1,
                               "reason": "anchor mismatch: anchored head_hash not found at anchor count (history rewritten)"})
    return {
        "ok": not errors,
        "count": len(items),
        "head_hash": items[-1].get("block_hash") if items and isinstance(items[-1], dict) else None,
        "errors": errors,
        "anchor_checked": anchor_checked,
    }


def append_block(chain: list[dict[str, Any]], ts: str, author: str,
                 kind: str, payload: Any,
                 visibility: str = "private") -> dict[str, Any]:
    """在链尾追加一块并返回新块（不修改入参链对象本身的已有块）。

    追加前先 verify_chain：断链/篡改链/非法枚举/未知字段一律拒绝续签，
    抛 ChainIntegrityError，不改动入参链。
    """
    if chain:
        res = verify_chain(chain)
        if not res["ok"]:
            raise ChainIntegrityError(
                f"refusing to append to broken chain: {res['errors'][:3]}")
        last = chain[-1]
        seq, prev = int(last["seq"]) + 1, str(last["block_hash"])
    else:
        seq, prev = 0, GENESIS_PREV
    block = make_block(seq, prev, ts, author, kind, payload, visibility)
    chain.append(block)
    return block


def export_chain(blocks: Iterable[dict[str, Any]]) -> str:
    """确定性导出：canonical JSON 数组，同链多次导出逐字一致。"""
    return _canonical(list(blocks))


def import_chain(text: str) -> list[dict[str, Any]]:
    """重导导出文本；格式非法抛 ValueError，不静默吞错。"""
    data = json.loads(text)
    if not isinstance(data, list) or not all(isinstance(b, dict) for b in data):
        raise ValueError("export payload must be a JSON array of blocks")
    return data


def reconcile(blocks: Iterable[dict[str, Any]], exported_text: str) -> dict[str, Any]:
    """导出/重导对账：逐块比对 block_hash 与整链校验结果。"""
    original = list(blocks)
    restored = import_chain(exported_text)
    mismatches = [
        {"seq": a.get("seq"), "expected": a.get("block_hash"),
         "actual": b.get("block_hash")}
        for a, b in zip(original, restored)
        if a.get("block_hash") != b.get("block_hash")
    ]
    if len(original) != len(restored):
        mismatches.append({"seq": None,
                           "reason": f"count {len(original)} != {len(restored)}"})
    check = verify_chain(restored)
    return {
        "ok": not mismatches and check["ok"],
        "count": len(original),
        "head_hash": original[-1].get("block_hash") if original else None,
        "mismatches": mismatches,
        "verify": check,
    }


# -- 落盘硬化：跨进程锁 / 损坏隔离 / 原子写 / 带验链的追加 ------------------

@contextlib.contextmanager
def file_lock(lock_path: str | Path, *, timeout: float = 15.0,
              poll: float = 0.02) -> Iterator[None]:
    """跨进程排他文件锁（POSIX fcntl.flock / Windows msvcrt.locking），超时抛 TimeoutError。"""
    path = Path(lock_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
    deadline = time.monotonic() + float(timeout)
    locked = False
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locked = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"could not acquire lock {path} within {timeout}s")
                time.sleep(poll)
        yield
    finally:
        if locked:
            with contextlib.suppress(OSError):
                if os.name == "nt":
                    import msvcrt
                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def quarantine_file(path: str | Path, *, reason: str = "corrupt") -> Path:
    """把损坏/可疑文件复制一份留证（不改动原文件），返回副本路径。"""
    p = Path(path)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    bak = p.with_name(f"{p.name}.{reason}.{stamp}.{os.getpid()}.{uuid.uuid4().hex[:6]}.bak")
    bak.write_bytes(p.read_bytes())
    return bak


def save_chain_atomic(path: str | Path, blocks: Iterable[Mapping[str, Any]]) -> Path:
    """唯一临时名 + fsync + os.replace 原子落盘（避免固定 tmp 名多进程互踩）。"""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{uuid.uuid4().hex[:10]}.tmp")
    data = json.dumps(list(blocks), ensure_ascii=False, indent=2)
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, p)
    finally:
        with contextlib.suppress(OSError):
            if tmp.exists():
                tmp.unlink()
    if os.name != "nt":
        with contextlib.suppress(OSError):
            dfd = os.open(str(p.parent), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
    return p


def load_chain(path: str | Path, *, verify: bool = True,
               anchor: Optional[Mapping[str, Any]] = None,
               quarantine_on_error: bool = True) -> list[dict[str, Any]]:
    """读取链文件。文件不存在返回 []；损坏 => 隔离副本后抛 ChainCorruptError；
    验链失败 => 抛 ChainIntegrityError。绝不把损坏文件当空链返回。"""
    p = Path(path)
    if not p.is_file():
        return []
    try:
        loaded = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(loaded, list):
            raise ValueError("soul_chain.json root must be a JSON array")
    except Exception as exc:
        bak = quarantine_file(p, reason="corrupt") if quarantine_on_error else None
        raise ChainCorruptError(
            f"{p.name} corrupted (quarantined to {bak.name if bak else 'n/a'}): {exc}") from exc
    if verify:
        res = verify_chain(loaded, anchor=anchor)
        if not res["ok"]:
            raise ChainIntegrityError(f"{p.name} failed verification: {res['errors'][:3]}")
    return loaded


def append_to_chain_file(path: str | Path, *, ts: str, author: str, kind: str,
                         payload: Any, visibility: str = "private",
                         lock_path: Optional[str | Path] = None,
                         anchor: Optional[Mapping[str, Any]] = None,
                         on_committed: Optional[Any] = None,
                         lock_timeout: float = 15.0) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """跨进程锁内：加载并验链（含锚点，fail-closed）→ 追加 → 原子写 → 可选锚点回调。

    on_committed(block, chain) 在链文件已原子替换后调用（如更新异地 head 锚点）。
    返回 (新块, 新链)。
    """
    p = Path(path)
    lp = Path(lock_path) if lock_path else p.with_name(p.name + ".lock")
    with file_lock(lp, timeout=lock_timeout):
        chain = load_chain(p, verify=True, anchor=anchor)
        block = append_block(chain, ts, author, kind, payload, visibility)
        save_chain_atomic(p, chain)
        if on_committed is not None:
            on_committed(block, chain)
    return block, chain
