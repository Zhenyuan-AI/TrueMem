#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O2 可插拔 SoulBlock 哈希记忆链核（plugins/memory_chain/soul_block.py）。

纯标准库、零耦合存储/HTTP 层，可拆卸可替换：
1) 前驱哈希链：每块含 prev_hash，创世块 prev_hash 为全零常量；
2) 防篡改校验 verify_chain：重算每块哈希并核对 seq/prev 链接；
3) 确定性导出/重导对账：canonical JSON 序列化，导出再导入哈希逐块一致。

哈希覆盖全部权限相关字段（含 visibility），改权限而不断链不成立。
调用方负责持久化与授权裁决，本模块只做链的构造与校验。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

GENESIS_PREV = "0" * 64
BLOCK_VERSION = 1
_HASH_FIELDS = ("version", "seq", "prev_hash", "ts", "author", "kind",
                "visibility", "payload")


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def compute_hash(block: dict[str, Any]) -> str:
    """对块的全部签名字段做 canonical SHA-256（不含 block_hash 本身）。"""
    signed = {k: block.get(k) for k in _HASH_FIELDS}
    return hashlib.sha256(_canonical(signed).encode("utf-8")).hexdigest()


def make_block(seq: int, prev_hash: str, ts: str, author: str, kind: str,
               payload: Any, visibility: str = "private") -> dict[str, Any]:
    """构造一个已封印的 SoulBlock。ts 由调用方传入，保证确定性可复算。"""
    if int(seq) < 0:
        raise ValueError("seq must be >= 0")
    block: dict[str, Any] = {
        "version": BLOCK_VERSION,
        "seq": int(seq),
        "prev_hash": str(prev_hash),
        "ts": str(ts),
        "author": str(author),
        "kind": str(kind),
        "visibility": str(visibility),
        "payload": payload,
    }
    block["block_hash"] = compute_hash(block)
    return block


def append_block(chain: list[dict[str, Any]], ts: str, author: str,
                 kind: str, payload: Any,
                 visibility: str = "private") -> dict[str, Any]:
    """在链尾追加一块并返回新块（不修改入参链对象本身的已有块）。"""
    if chain:
        last = chain[-1]
        seq, prev = int(last["seq"]) + 1, str(last["block_hash"])
    else:
        seq, prev = 0, GENESIS_PREV
    block = make_block(seq, prev, ts, author, kind, payload, visibility)
    chain.append(block)
    return block


def verify_chain(blocks: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """校验整链：seq 连续、prev 链接正确、每块哈希可重算一致。

    返回 {"ok": bool, "count": int, "head_hash": str|None, "errors": [...]}，
    errors 每项含 seq 与 reason，便于定位首个断点。
    """
    items = list(blocks)
    errors: list[dict[str, Any]] = []
    prev_hash = GENESIS_PREV
    for idx, block in enumerate(items):
        seq = block.get("seq")
        if seq != idx:
            errors.append({"seq": seq, "reason": f"seq gap: expect {idx}"})
        if block.get("prev_hash") != prev_hash:
            errors.append({"seq": seq, "reason": "prev_hash link broken"})
        if compute_hash(block) != block.get("block_hash"):
            errors.append({"seq": seq, "reason": "block_hash mismatch (tampered)"})
        prev_hash = str(block.get("block_hash") or "")
    return {
        "ok": not errors,
        "count": len(items),
        "head_hash": items[-1].get("block_hash") if items else None,
        "errors": errors,
    }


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
