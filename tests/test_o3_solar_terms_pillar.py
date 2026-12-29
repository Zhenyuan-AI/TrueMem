#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for O3-S4 solar_terms_pillar.py and bot_ecology_driver live cache."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from plugins.wuxing_diagnosis.engine.bot_ecology_driver import (
    clear_live_profile_cache,
    compute_bot_live_profile,
    set_bot_birth_iso,
)
from plugins.wuxing_diagnosis.engine.solar_terms_pillar import (
    TERM_SPECS,
    SolarTermsError,
    five_tigers_month_pillar,
    five_tigers_yin_stem,
    load_solar_terms_table,
    month_index_from_instant,
    month_pillar,
    solar_term_at,
    to_utc_seconds,
    year_month_pillars,
    year_pillar,
)


def _make_synthetic_terms(years: list[int]) -> list[dict]:
    """Generate a valid synthetic 24-term-per-year table spaced ~15.2 days apart."""
    rows = []
    for y in years:
        base = datetime(y, 1, 5, 12, 0, 0, tzinfo=timezone.utc)
        for idx, (name, lon, kind) in enumerate(TERM_SPECS):
            dt = base + timedelta(seconds=int(idx * 15.218 * 86400))
            if dt.year != y:
                dt = datetime(y, 12, 31, 23, 0, 0, tzinfo=timezone.utc)
            rows.append({
                "name": name,
                "lon_deg": lon,
                "kind": kind,
                "at_utc": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            })
    return rows


class TestO3SolarTermsPillar(unittest.TestCase):
    def setUp(self) -> None:
        self._old_env = os.environ.get("WUXING_ENABLED")
        os.environ["WUXING_ENABLED"] = "1"
        self.rows = _make_synthetic_terms([2024, 2025, 2026])
        self.raw_bytes = json.dumps({"terms": self.rows, "range": [2024, 2026]}).encode("utf-8")
        self.sha = hashlib.sha256(self.raw_bytes).hexdigest()
        self.table = load_solar_terms_table(self.raw_bytes, {"sha256": self.sha, "range": [2024, 2026]})

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("WUXING_ENABLED", None)
        else:
            os.environ["WUXING_ENABLED"] = self._old_env

    def test_load_and_sha256_verify(self) -> None:
        self.assertEqual(len(self.table), 72)
        self.assertEqual(self.table.range_years, (2024, 2026))
        with self.assertRaises(SolarTermsError):
            load_solar_terms_table(self.raw_bytes, {"sha256": "0" * 64})
        with self.assertRaises(SolarTermsError):
            load_solar_terms_table({"terms": self.rows}, {"sha256": self.sha})

    def test_bad_calendar_date_raises_solar_terms_error(self) -> None:
        bad = [dict(r) for r in self.rows]
        bad[0]["at_utc"] = "2024-02-30T12:00:00Z"
        with self.assertRaises(SolarTermsError):
            load_solar_terms_table(bad)

    def test_cyclic_order_violation_rejected(self) -> None:
        bad = [dict(r) for r in self.rows]
        bad[0]["at_utc"], bad[1]["at_utc"] = bad[1]["at_utc"], bad[0]["at_utc"]
        with self.assertRaises(SolarTermsError):
            load_solar_terms_table(bad)

    def test_lichun_year_switch_and_60s_symmetry(self) -> None:
        lc_2025 = solar_term_at(self.table, "立春", 2025)
        before = year_pillar(self.table, lc_2025 - 1)
        exact = year_pillar(self.table, lc_2025)
        after_30 = year_pillar(self.table, lc_2025 + 30)
        before_30 = year_pillar(self.table, lc_2025 - 30)
        self.assertEqual(before["year"], 2024)
        self.assertEqual(before["gan_zhi"], "甲辰")
        self.assertEqual(exact["year"], 2025)
        self.assertEqual(exact["gan_zhi"], "乙巳")
        self.assertTrue(before["boundary_within_60s"])
        self.assertTrue(before_30["boundary_within_60s"])
        self.assertTrue(exact["boundary_within_60s"])
        self.assertTrue(after_30["boundary_within_60s"])

    def test_year_pillar_fail_closed_without_next_lichun(self) -> None:
        lc_2026 = solar_term_at(self.table, "立春", 2026)
        with self.assertRaises(SolarTermsError):
            year_pillar(self.table, lc_2026)
        with self.assertRaises(SolarTermsError):
            year_pillar(self.table, solar_term_at(self.table, "立春", 2024) - 1)

    def test_month_pillar_and_five_tigers(self) -> None:
        self.assertEqual(five_tigers_yin_stem(0), 2)  # 甲 -> 丙
        self.assertEqual(five_tigers_month_pillar(0, 0)["gan_zhi"], "丙寅")
        lc_2025 = solar_term_at(self.table, "立春", 2025)
        mp = month_pillar(self.table, lc_2025)
        self.assertEqual(mp["month_index"], 0)
        self.assertEqual(mp["gan_zhi"], "戊寅")  # 乙巳年 -> 戊寅月
        self.assertEqual(month_index_from_instant(self.table, lc_2025), 0)
        res = year_month_pillars(self.table, lc_2025 + 3600)
        self.assertEqual(res["year"]["gan_zhi"], "乙巳")
        self.assertEqual(res["month"]["gan_zhi"], "戊寅")
        self.assertTrue(res["provenance"]["tz_independent"])

    def test_timezone_independence(self) -> None:
        t1 = to_utc_seconds("2025-03-01T08:00:00+08:00")
        t2 = to_utc_seconds("2025-03-01T00:00:00Z")
        self.assertEqual(t1, t2)
        with self.assertRaises(SolarTermsError):
            to_utc_seconds("2025-03-01T08:00:00")

    def test_wuxing_disabled_zero_participation(self) -> None:
        os.environ["WUXING_ENABLED"] = "0"
        with self.assertRaises(SolarTermsError):
            load_solar_terms_table(self.rows)
        with self.assertRaises(SolarTermsError):
            year_pillar(self.table, solar_term_at(self.table, "立春", 2025))

    def test_bot_live_profile_cache_and_invalidation(self) -> None:
        clear_live_profile_cache()
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td)
            p1 = compute_bot_live_profile(ops, "bot-cache-demo", now_local_iso="2026-12-27T12:00:00+08:00")
            p2 = compute_bot_live_profile(ops, "bot-cache-demo", now_local_iso="2026-12-27T12:00:00+08:00")
            self.assertIsNotNone(p1)
            self.assertEqual(p1, p2)
            # Updating birth time must invalidate cache and reflect new birth_local_iso
            set_bot_birth_iso(ops, "bot-cache-demo", "2024-06-15T10:30:00+08:00")
            p3 = compute_bot_live_profile(ops, "bot-cache-demo", now_local_iso="2026-12-27T12:00:00+08:00")
            self.assertIsNotNone(p3)
            self.assertEqual(p3["birth_local_iso"], "2024-06-15T10:30:00+08:00")
            self.assertEqual(p3["birth_source"], "boss_set")


if __name__ == "__main__":
    unittest.main()
