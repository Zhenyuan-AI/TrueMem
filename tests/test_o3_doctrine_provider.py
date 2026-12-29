#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O3-S7 IDoctrineProvider 原子热加载、幂等与 C7/C8 机密剥离单测。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.contracts.wuxing import DoctrineQuery, IDoctrineProvider, WuxingContractError
from plugins.wuxing_diagnosis.providers.doctrine_provider import FileDoctrineProvider, strip_private_for_external


def _make_pack(records: list[dict], version: str = "1.0.0", bad_sha: str = "") -> dict:
    pack = {"doctrine_version": version, "schema_version": "1.0.0", "records": records}
    if bad_sha:
        pack["corpus_sha256"] = bad_sha
    return pack


class TestO3DoctrineProvider(unittest.TestCase):
    def test_c7_atomic_reload_idempotent_and_corrupt_pack_preserves_old(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p1 = Path(td) / "pack_v1.json"
            p1.write_text(
                json.dumps(
                    _make_pack([
                        {"doctrine_id": "WX-0002", "source": "vol1", "text": "wood balance guidance", "tags": ["wood"], "weight": 0.8, "license": "public", "version": "1.0.0", "updated_at": "2026-12-27"},
                        {"doctrine_id": "WX-0001", "source": "vol1", "text": "wood inner CANARY_SECRET_TEXT", "tags": ["wood"], "weight": 0.8, "license": "inner", "version": "1.0.0", "updated_at": "2026-12-27"},
                    ]),
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            prov = FileDoctrineProvider(p1)
            self.assertIsInstance(prov, IDoctrineProvider)
            self.assertEqual(prov.mode(), "rule_weighted_rag")
            self.assertEqual(prov.health()["reload_count"], 1)

            # Deterministic tie-breaking: same score -> WX-0001 before WX-0002
            hits = prov.search(DoctrineQuery(text="wood", tags=["wood"], top_k=5))
            self.assertEqual([h.record.doctrine_id for h in hits], ["WX-0001", "WX-0002"])

            # C8 canary gate: inner record text/excerpt stripped for external gateway
            ext_inner = strip_private_for_external(hits[0])
            ext_pub = strip_private_for_external(hits[1])
            self.assertTrue(ext_inner["redacted"])
            self.assertNotIn("CANARY_SECRET_TEXT", ext_inner["text"])
            self.assertNotIn("CANARY_SECRET_TEXT", ext_inner["excerpt"])
            self.assertFalse(ext_pub["redacted"])
            self.assertIn("wood balance", ext_pub["text"])

            # Idempotent reload with same SHA does not increment reload_count
            prov.reload(str(p1))
            self.assertEqual(prov.health()["reload_count"], 1)

            # Corrupt pack (bad SHA) is rejected and preserves v1 records
            p_bad = Path(td) / "pack_bad.json"
            p_bad.write_text(json.dumps(_make_pack([], version="2.0.0", bad_sha="deadbeef")), encoding="utf-8")
            with self.assertRaises(WuxingContractError):
                prov.reload(str(p_bad))
            self.assertEqual(prov.manifest().doctrine_version, "1.0.0")
            self.assertIsNotNone(prov.get("WX-0001"))


if __name__ == "__main__":
    unittest.main()
