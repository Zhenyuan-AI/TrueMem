#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O2 SoulBlock 哈希记忆链核单测（纯标准库）。"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.memory_chain.soul_block import (  # noqa: E402
    GENESIS_PREV,
    append_block,
    compute_hash,
    export_chain,
    import_chain,
    reconcile,
    verify_chain,
)


def _chain() -> list[dict]:
    chain: list[dict] = []
    append_block(chain, "2026-12-27T06:00:00+08:00", "bot-a", "note",
                 {"text": "first"}, visibility="private")
    append_block(chain, "2026-12-27T06:01:00+08:00", "bot-a", "note",
                 {"text": "second"}, visibility="team")
    append_block(chain, "2026-12-27T06:02:00+08:00", "bot-b", "decision",
                 {"text": "third", "tags": ["x", "y"]}, visibility="private")
    return chain


class TestO2SoulBlock(unittest.TestCase):
    def test_genesis_and_linkage(self) -> None:
        chain = _chain()
        self.assertEqual(chain[0]["prev_hash"], GENESIS_PREV)
        self.assertEqual(chain[1]["prev_hash"], chain[0]["block_hash"])
        self.assertEqual([b["seq"] for b in chain], [0, 1, 2])
        result = verify_chain(chain)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["head_hash"], chain[-1]["block_hash"])

    def test_tamper_payload_detected(self) -> None:
        chain = _chain()
        forged = copy.deepcopy(chain)
        forged[1]["payload"]["text"] = "rewritten"
        result = verify_chain(forged)
        self.assertFalse(result["ok"])
        self.assertTrue(any(e["seq"] == 1 for e in result["errors"]))

    def test_tamper_visibility_detected(self) -> None:
        # 改权限字段同样断链：visibility 在哈希覆盖范围内。
        chain = _chain()
        forged = copy.deepcopy(chain)
        forged[0]["visibility"] = "public"
        self.assertFalse(verify_chain(forged)["ok"])
        self.assertNotEqual(compute_hash(forged[0]), forged[0]["block_hash"])

    def test_export_reimport_reconcile(self) -> None:
        chain = _chain()
        text = export_chain(chain)
        self.assertEqual(text, export_chain(chain))  # 确定性导出
        restored = import_chain(text)
        self.assertEqual([b["block_hash"] for b in restored],
                         [b["block_hash"] for b in chain])
        report = reconcile(chain, text)
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["count"], 3)

    def test_reorder_and_truncate_detected(self) -> None:
        chain = _chain()
        swapped = [chain[0], chain[2], chain[1]]
        self.assertFalse(verify_chain(swapped)["ok"])
        report = reconcile(chain, export_chain(chain[:2]))
        self.assertFalse(report["ok"])


if __name__ == "__main__":
    unittest.main()
