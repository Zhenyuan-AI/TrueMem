#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""v6.7.5 单元测试：v7.0 架构边界门禁（单文件<=500行、单向依赖、禁跨器官直引）与 6 大器官物理包。"""

from __future__ import annotations

import importlib
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import check_v7_boundaries as cb


class TestV675BoundariesAndOrgans(unittest.TestCase):
    def test_repo_passes_v7_boundary_gate(self) -> None:
        errs = cb.check_boundaries(ROOT)
        self.assertEqual(errs, [], f"v7 boundary violations: {errs}")

    def test_all_six_organ_plugins_and_kernel_importable(self) -> None:
        import core.kernel  # noqa: F401
        for mod in (
            "plugins.storage_tenant",
            "plugins.connectors",
            "plugins.memory_chain",
            "plugins.wuxing_diagnosis",
            "plugins.prescription_gate",
            "plugins.org_proactive",
        ):
            m = importlib.import_module(mod)
            self.assertTrue(hasattr(m, "ORGAN_ID"), f"{mod} missing ORGAN_ID")
        self.assertTrue((ROOT / "apps" / "web" / "README.md").exists())
        self.assertTrue((ROOT / "apps" / "gateway" / "README.md").exists())
        self.assertTrue((ROOT / "releases" / "V7_DEVFLOW_AND_ORGAN_SLOTS_SOP.md").exists())

    def test_boundary_gate_blocks_reverse_cross_and_oversized_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            (tmp / "core" / "kernel").mkdir(parents=True)
            (tmp / "plugins" / "storage_tenant").mkdir(parents=True)
            (tmp / "plugins" / "wuxing_diagnosis").mkdir(parents=True)

            # 1. core importing plugins -> REVERSE_DEP
            (tmp / "core" / "kernel" / "bad.py").write_text("import plugins.storage_tenant\n", encoding="utf-8")
            # 2. cross-organ import -> CROSS_ORGAN_DEP
            (tmp / "plugins" / "wuxing_diagnosis" / "bad_cross.py").write_text(
                "from plugins.storage_tenant import db\n", encoding="utf-8"
            )
            # 3. >500 lines -> MAX_LINES
            (tmp / "plugins" / "storage_tenant" / "huge.py").write_text("x = 1\n" * 505, encoding="utf-8")

            errs = cb.check_boundaries(tmp)
            joined = "\n".join(errs)
            self.assertIn("[REVERSE_DEP]", joined)
            self.assertIn("[CROSS_ORGAN_DEP]", joined)
            self.assertIn("[MAX_LINES]", joined)


if __name__ == "__main__":
    unittest.main()
