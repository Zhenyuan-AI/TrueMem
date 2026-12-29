#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O3 隐性 Bot 五行生态驱动引擎单测（自动入驻定盘、Boss 设定出厂时间、流日动态变化与开关隔离）。"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.wuxing_diagnosis.engine.bot_ecology_driver import (
    compute_bot_live_profile,
    resolve_bot_birth_info,
    set_bot_birth_iso,
)


class TestO3BotEcologyDriver(unittest.TestCase):
    def test_01_auto_birth_persists_and_boss_override_recomputes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td)
            (ops / "heartbeats.json").write_text(
                json.dumps({"worker-x": {"last_checkin": "2026-12-25 12:00:00 +08:00"}}),
                encoding="utf-8",
            )
            b1 = resolve_bot_birth_info(ops, "worker-x", persist=True)
            self.assertEqual(b1["birth_local_iso"], "2026-12-25T12:00:00+08:00")
            p1 = compute_bot_live_profile(ops, "worker-x", now_local_iso="2026-12-27T05:00:00+08:00")
            self.assertIsNotNone(p1)
            self.assertEqual(p1["pillars"]["day"]["gan_zhi"], "癸酉")
            self.assertEqual(p1["today_day_pillar"]["gan_zhi"], "乙亥")
            self.assertTrue(p1["advisory_only"])

            # Boss overrides factory birth timestamp
            set_bot_birth_iso(ops, "worker-x", "2024-01-01T00:30:00+08:00")
            p2 = compute_bot_live_profile(ops, "worker-x", now_local_iso="2026-12-27T05:00:00+08:00")
            self.assertEqual(p2["birth_source"], "boss_set")
            self.assertEqual(p2["pillars"]["day"]["gan_zhi"], "甲子")

            # Different day shifts live transit dynamically
            p3 = compute_bot_live_profile(ops, "worker-x", now_local_iso="2026-12-26T12:00:00+08:00")
            self.assertEqual(p3["today_day_pillar"]["gan_zhi"], "甲戌")
            self.assertNotEqual(p2["live_scores"], p3["live_scores"])

    def test_02_wuxing_disabled_returns_none(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            with mock.patch.dict(os.environ, {"WUXING_ENABLED": "0"}):
                self.assertIsNone(compute_bot_live_profile(Path(td), "worker-x"))


if __name__ == "__main__":
    unittest.main()
