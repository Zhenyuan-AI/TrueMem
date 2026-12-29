#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TK-7E4695 加固回归：SoulBlock/五行索引 损坏 fail-closed、跨进程并发不分叉、
篡改/枚举/锚点可检出（纯标准库 + subprocess 真双进程样本）。
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.contracts.teams import EcologyTag  # noqa: E402
from plugins.memory_chain import wuxing_memory_index as wmi  # noqa: E402
from plugins.memory_chain.soul_block import (  # noqa: E402
    GENESIS_PREV,
    ChainCorruptError,
    ChainIntegrityError,
    append_block,
    append_to_chain_file,
    compute_hash,
    load_chain,
    make_block,
    save_chain_atomic,
    verify_chain,
)

_TAG = EcologyTag(primary_element="wood",
                  scores={"wood": 0.9, "fire": 0.1, "earth": 0.1, "metal": 0.1, "water": 0.1},
                  confidence=0.8)

_APPEND_CHILD = """
import sys
sys.path.insert(0, sys.argv[1])
from plugins.memory_chain.soul_block import append_to_chain_file
path, tag, n = sys.argv[2], sys.argv[3], int(sys.argv[4])
for i in range(n):
    append_to_chain_file(path, ts="2026-12-27T10:00:%02d+08:00" % i, author=tag,
                         kind="note", payload={"who": tag, "i": i})
"""

_WUXING_CHILD = """
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from core.contracts.teams import EcologyTag
from plugins.memory_chain.wuxing_memory_index import upsert_memory_tag
ops, tag, n = Path(sys.argv[2]), sys.argv[3], int(sys.argv[4])
scores = {"wood": 0.9, "fire": 0.1, "earth": 0.1, "metal": 0.1, "water": 0.1}
for i in range(n):
    upsert_memory_tag(ops, doc_id="%s-doc%02d" % (tag, i), title="t",
                      tag=EcologyTag(primary_element="wood", scores=scores, confidence=0.8))
"""


def _spawn(code: str, *args: str) -> subprocess.Popen:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.Popen([sys.executable, "-c", code, str(ROOT), *args],
                            cwd=str(ROOT), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def _chain3() -> list[dict]:
    chain: list[dict] = []
    append_block(chain, "2026-12-27T06:00:00+08:00", "bot-a", "note", {"text": "first"})
    append_block(chain, "2026-12-27T06:01:00+08:00", "bot-a", "note", {"text": "second"}, visibility="team")
    append_block(chain, "2026-12-27T06:02:00+08:00", "bot-b", "decision", {"text": "third"})
    return chain


class TestSoulBlockHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.ops = Path(self._tmp.name) / "ops_memory"
        self.ops.mkdir(parents=True)
        self.chain_p = self.ops / "soul_chain.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    # -- 1. 损坏文件 fail-closed：保留副本、不覆写、不把损坏当空链 ----------
    def test_corrupt_chain_fail_closed_and_quarantined(self) -> None:
        broken = b'[{"seq": 0, "block_hash": "deadbeef"'  # 截断 JSON
        self.chain_p.write_bytes(broken)
        with self.assertRaises(ChainCorruptError):
            load_chain(self.chain_p)
        baks = list(self.ops.glob("soul_chain.json.corrupt.*.bak"))
        self.assertEqual(len(baks), 1, "corrupt copy must be kept")
        self.assertEqual(baks[0].read_bytes(), broken)
        self.assertEqual(self.chain_p.read_bytes(), broken, "corrupt original must not be overwritten")
        # 追加被拒（fail-closed），不会把损坏文件当空链重写创世块
        with self.assertRaises(ChainCorruptError):
            append_to_chain_file(self.chain_p, ts="2026-12-27T07:00:00+08:00",
                                 author="bot-a", kind="note", payload={"text": "x"})
        self.assertEqual(self.chain_p.read_bytes(), broken)
        # 根不是数组同样按损坏处理
        self.chain_p.write_text('{"blocks": []}', encoding="utf-8")
        with self.assertRaises(ChainCorruptError):
            load_chain(self.chain_p)

    # -- 2. 追加前验链：篡改链被拒绝续签 --------------------------------
    def test_append_refuses_tampered_chain(self) -> None:
        chain = _chain3()
        save_chain_atomic(self.chain_p, chain)
        forged = copy.deepcopy(chain)
        forged[1]["payload"]["text"] = "rewritten"       # 篡改 payload，哈希不再匹配
        save_chain_atomic(self.chain_p, forged)
        before = self.chain_p.read_bytes()
        with self.assertRaises(ChainIntegrityError):
            append_to_chain_file(self.chain_p, ts="2026-12-27T07:00:00+08:00",
                                 author="bot-a", kind="note", payload={"text": "resign"})
        self.assertEqual(self.chain_p.read_bytes(), before, "tampered chain must not be re-signed")
        with self.assertRaises(ChainIntegrityError):
            append_block(copy.deepcopy(forged), "2026-12-27T07:00:00+08:00", "bot-a", "note", {"text": "y"})

    # -- 3. verify 枚举/未知字段/版本校验 -------------------------------
    def test_verify_rejects_unknown_field_version_visibility(self) -> None:
        chain = _chain3()
        self.assertTrue(verify_chain(chain)["ok"])

        unknown = copy.deepcopy(chain)
        unknown[1]["admin_override"] = True              # 未知字段（原实现忽略）
        res = verify_chain(unknown)
        self.assertFalse(res["ok"])
        self.assertTrue(any("unknown field" in e["reason"] for e in res["errors"]), res)

        ver = copy.deepcopy(chain)
        ver[1]["version"] = 999                          # 伪造 version 并重算哈希
        ver[1]["block_hash"] = compute_hash(ver[1])
        ver[2]["prev_hash"] = ver[1]["block_hash"]
        ver[2]["block_hash"] = compute_hash(ver[2])
        res = verify_chain(ver)
        self.assertFalse(res["ok"])
        self.assertTrue(any("unsupported version" in e["reason"] for e in res["errors"]), res)

        vis = copy.deepcopy(chain)
        vis[0]["visibility"] = "secret"
        vis[0]["block_hash"] = compute_hash(vis[0])
        vis[1]["prev_hash"] = vis[0]["block_hash"]
        vis[1]["block_hash"] = compute_hash(vis[1])
        res = verify_chain(vis)
        self.assertFalse(res["ok"])
        self.assertTrue(any("invalid visibility" in e["reason"] for e in res["errors"]), res)

    # -- 4. 外部锚点检出空链/尾截断/整史重算 ------------------------------
    def test_anchor_detects_truncation_empty_and_rewrite(self) -> None:
        chain = _chain3()
        anchor = {"count": len(chain), "head_hash": chain[-1]["block_hash"]}
        self.assertTrue(verify_chain(chain, anchor=anchor)["ok"])

        # 尾截断
        res = verify_chain(chain[:2], anchor=anchor)
        self.assertFalse(res["ok"])
        self.assertTrue(any("tail truncated" in e["reason"] for e in res["errors"]), res)
        # 空链（整体清零）
        res = verify_chain([], anchor=anchor)
        self.assertFalse(res["ok"])
        self.assertTrue(any("tail truncated" in e["reason"] for e in res["errors"]), res)
        # 整史重算：同长度、逐块哈希自洽，但锚点 head 不符
        rewritten: list[dict] = []
        append_block(rewritten, "2026-12-27T06:00:00+08:00", "bot-a", "note", {"text": "first"})
        append_block(rewritten, "2026-12-27T06:01:00+08:00", "bot-a", "note", {"text": "rewritten"}, visibility="team")
        append_block(rewritten, "2026-12-27T06:02:00+08:00", "bot-b", "decision", {"text": "third"})
        self.assertTrue(verify_chain(rewritten)["ok"])
        res = verify_chain(rewritten, anchor=anchor)
        self.assertFalse(res["ok"])
        self.assertTrue(any("anchor mismatch" in e["reason"] for e in res["errors"]), res)
        # 锚点超前于链（加载时验链 fail-closed）
        save_chain_atomic(self.chain_p, chain[:2])
        with self.assertRaises(ChainIntegrityError):
            load_chain(self.chain_p, anchor=anchor)

    # -- 5. 双进程并发追加：不分叉、不丢块 ---------------------------------
    def test_two_process_concurrent_append_no_fork(self) -> None:
        n = 15
        p1 = _spawn(_APPEND_CHILD, str(self.chain_p), "procA", str(n))
        p2 = _spawn(_APPEND_CHILD, str(self.chain_p), "procB", str(n))
        out1, err1 = p1.communicate(timeout=120)
        out2, err2 = p2.communicate(timeout=120)
        self.assertEqual(p1.returncode, 0, err1[-2000:])
        self.assertEqual(p2.returncode, 0, err2[-2000:])
        chain = load_chain(self.chain_p)
        self.assertEqual(len(chain), 2 * n, "no block lost")
        self.assertEqual([b["seq"] for b in chain], list(range(2 * n)), "no seq fork/dup")
        self.assertTrue(verify_chain(chain)["ok"])
        for tag in ("procA", "procB"):
            idxs = [b["payload"]["i"] for b in chain if b["payload"]["who"] == tag]
            self.assertEqual(idxs, list(range(n)), f"{tag} blocks must all survive in order")


class TestWuxingIndexHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.ops = Path(self._tmp.name) / "ops_memory"
        self.ops.mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_corrupt_index_fail_closed_keeps_history(self) -> None:
        wmi.upsert_memory_tag(self.ops, doc_id="doc1", title="first", tag=_TAG)
        fp = self.ops / "wuxing_memory_index.json"
        self.assertIn("doc1", wmi.load_memory_index(self.ops))

        corrupt = b'{"entries": {"doc1": {"doc_id": "doc1"'  # 截断
        fp.write_bytes(corrupt)
        with self.assertRaises(wmi.MemoryIndexCorruptError):
            wmi.upsert_memory_tag(self.ops, doc_id="doc2", title="second", tag=_TAG)
        self.assertEqual(fp.read_bytes(), corrupt, "corrupt index must not be overwritten with only doc2")
        baks = list(self.ops.glob("wuxing_memory_index.json.corrupt.*.bak"))
        self.assertEqual(len(baks), 1)
        self.assertEqual(baks[0].read_bytes(), corrupt)
        # 读路径降级为空但不改文件
        self.assertEqual(wmi.load_memory_index(self.ops), {})
        self.assertEqual(wmi.query_complementary_memories(self.ops, dominant_element="wood", weak_element="water"), [])
        self.assertEqual(fp.read_bytes(), corrupt)

        # 人工恢复后 doc1 仍在，新增 doc2 不丢旧条目
        fp.write_text(json.dumps({"entries": {"doc1": {"doc_id": "doc1", "scores": {"wood": 0.9}}}}),
                      encoding="utf-8")
        wmi.upsert_memory_tag(self.ops, doc_id="doc2", title="second", tag=_TAG)
        entries = wmi.load_memory_index(self.ops)
        self.assertEqual(sorted(entries), ["doc1", "doc2"])

    def test_two_process_upsert_keeps_all_docs(self) -> None:
        n = 12
        p1 = _spawn(_WUXING_CHILD, str(self.ops), "A", str(n))
        p2 = _spawn(_WUXING_CHILD, str(self.ops), "B", str(n))
        _, err1 = p1.communicate(timeout=120)
        _, err2 = p2.communicate(timeout=120)
        self.assertEqual(p1.returncode, 0, err1[-2000:])
        self.assertEqual(p2.returncode, 0, err2[-2000:])
        entries = wmi.load_memory_index(self.ops)
        expected = sorted([f"A-doc{i:02d}" for i in range(n)] + [f"B-doc{i:02d}" for i in range(n)])
        self.assertEqual(sorted(entries), expected, "concurrent upserts must not lose entries")


class TestOrganRuntimeAnchor(unittest.TestCase):
    """organ_runtime 接线层：锚点写 canonical_guards.db，verify_soul_ledger 检出截断/重写/损坏。"""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.ops = Path(self._tmp.name) / "ops_memory"
        self.ops.mkdir(parents=True)
        from apps.gateway import organ_runtime
        self.rt = organ_runtime

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_anchor_and_verify(self) -> None:
        rt = self.rt
        for i in range(3):
            out = rt.record_organ_audit_and_soul(self.ops, actor="bot-a", action="note",
                                                 payload={"i": i}, record_soul=True)
            self.assertEqual(out["soul_seq"], i)
        res = rt.verify_soul_ledger(self.ops)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["anchor_checked"])
        self.assertEqual(res["count"], 3)
        chain_p = self.ops / "soul_chain.json"
        chain = load_chain(chain_p)
        anchor = rt._read_soul_anchor(self.ops)
        self.assertEqual(anchor, {"count": 3, "head_hash": chain[-1]["block_hash"]})

        # 尾截断：删掉最后一块
        save_chain_atomic(chain_p, chain[:2])
        res = rt.verify_soul_ledger(self.ops)
        self.assertFalse(res["ok"])
        self.assertTrue(any("tail truncated" in e["reason"] for e in res["errors"]), res)

        # 整体清零：空链
        save_chain_atomic(chain_p, [])
        res = rt.verify_soul_ledger(self.ops)
        self.assertFalse(res["ok"])
        self.assertTrue(any("tail truncated" in e["reason"] for e in res["errors"]), res)

        # 整史重算：同长度全新链，锚点不符
        fresh: list[dict] = []
        append_block(fresh, "2026-12-28T00:00:00+08:00", "attacker", "note", {"i": 0})
        append_block(fresh, "2026-12-28T00:01:00+08:00", "attacker", "note", {"i": 1})
        append_block(fresh, "2026-12-28T00:02:00+08:00", "attacker", "note", {"i": 2})
        save_chain_atomic(chain_p, fresh)
        res = rt.verify_soul_ledger(self.ops)
        self.assertFalse(res["ok"])
        self.assertTrue(any("anchor mismatch" in e["reason"] for e in res["errors"]), res)

        # 损坏文件：verify 报错（不静默 ok），追加 fail-closed 且保留副本
        chain_p.write_text("{broken", encoding="utf-8")
        res = rt.verify_soul_ledger(self.ops)
        self.assertFalse(res["ok"])
        with self.assertRaises(ChainCorruptError):
            rt.record_organ_audit_and_soul(self.ops, actor="bot-a", action="note",
                                           payload={"i": 9}, record_soul=True)
        self.assertEqual(chain_p.read_text(encoding="utf-8"), "{broken")
        self.assertEqual(len(list(self.ops.glob("soul_chain.json.corrupt.*.bak"))), 1)


if __name__ == "__main__":
    unittest.main()
