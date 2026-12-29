#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O3-S1 五行引擎 Conformance 验收测试（覆盖 C1–C6）。"""

from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

from core.contracts.wuxing import BirthInput, IWuxingEngine, RevisionRequest, WuxingContractError
from plugins.wuxing_diagnosis.engine.reference_engine import FIXTURE_PATH, ReferenceWuxingEngine, is_wuxing_enabled
from plugins.wuxing_diagnosis.engine.t04_day_pillar import day_pillar_from_iso, ganzhi_name


class TestO3WuxingConformance(unittest.TestCase):
    def test_c1_t04_golden_18_cases_and_wrong_formula_contrast(self) -> None:
        raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        cases = raw["cases"]
        self.assertEqual(len(cases), 18)
        for c in cases:
            got = day_pillar_from_iso(c["input"], day_boundary=c["day_boundary"])
            self.assertEqual(got["effective_date"], c["effective_date"], c)
            self.assertEqual(got["jdn"], c["jdn"], c)
            self.assertEqual(got["index0"], c["index0"], c)
            self.assertEqual(got["ganzhi"], c["ganzhi"], c)
        # Contrast: wrong formula (jdn - 1) % 60 gave 癸未 on 2026-12-25 (jdn=2461400), production gives 癸酉
        self.assertEqual(ganzhi_name((2461400 - 1) % 60), "癸未")
        self.assertEqual(day_pillar_from_iso("2026-12-25T12:00")["ganzhi"], "癸酉")

    def test_c2_determinism_output_hash_stable_across_runs(self) -> None:
        eng = ReferenceWuxingEngine()
        self.assertIsInstance(eng, IWuxingEngine)
        b1 = BirthInput(birth_local_iso="2024-01-01T00:30", time_zone="Asia/Shanghai")
        hashes = [eng.compute_natal_chart(b1).provenance.output_hash for _ in range(3)]
        self.assertEqual(len(set(hashes)), 1)
        self.assertEqual(len(hashes[0]), 64)

    def test_c3_readonly_capabilities_and_no_write_methods(self) -> None:
        eng = ReferenceWuxingEngine()
        caps = eng.capabilities()
        self.assertTrue(caps["deterministic"])
        self.assertFalse(caps["network"])
        self.assertFalse(caps["writes"])
        public_methods = [m for m in dir(eng) if not m.startswith("_")]
        for forbidden in ("write", "delete", "approve", "grant", "execute"):
            self.assertFalse(any(forbidden in m for m in public_methods), public_methods)

    def test_c4_missing_tz_propagates_approx_certainty(self) -> None:
        eng = ReferenceWuxingEngine()
        b = BirthInput(birth_local_iso="2026-12-26T12:00")
        chart = eng.compute_natal_chart(b)
        self.assertTrue(chart.certainty.tz_assumed)
        self.assertNotEqual(chart.certainty.level, "exact")
        ts = eng.compute_transit(chart, "2026-12-27T01:00")
        self.assertNotEqual(ts.certainty.level, "exact")

    def test_c5_advisory_only_across_effective_and_advice(self) -> None:
        eng = ReferenceWuxingEngine()
        chart = eng.compute_natal_chart(BirthInput(birth_local_iso="2000-01-01T00:30", time_zone="Asia/Shanghai"))
        self.assertTrue(chart.advisory_only)
        eff = eng.propose_effective(chart, RevisionRequest(reason="test", proposed_delta={"water": 0.1}))
        self.assertTrue(eff.advisory_only)
        advice = eng.advise(chart, "planning")
        self.assertTrue(len(advice) >= 1)
        self.assertTrue(all(a.advisory_only for a in advice))
        conf = eng.conformance()
        self.assertEqual(conf["t04"]["passed"], 18)
        self.assertEqual(conf["t04"]["total"], 18)

    def test_c6_wuxing_enabled_zero_fail_closed(self) -> None:
        eng = ReferenceWuxingEngine()
        with mock.patch.dict(os.environ, {"WUXING_ENABLED": "0"}):
            self.assertFalse(is_wuxing_enabled())
            self.assertFalse(eng.capabilities()["enabled"])
            with self.assertRaises(WuxingContractError):
                eng.compute_natal_chart(BirthInput(birth_local_iso="2024-01-01T00:30", time_zone="Asia/Shanghai"))


if __name__ == "__main__":
    unittest.main()
