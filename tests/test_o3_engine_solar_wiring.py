#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Engine-level wiring checks for checksum-verified solar-term tables."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from core.contracts.wuxing import BirthInput, WuxingContractError
from plugins.wuxing_diagnosis.engine import reference_engine
from plugins.wuxing_diagnosis.engine.reference_engine import ReferenceWuxingEngine
from plugins.wuxing_diagnosis.engine.solar_terms_pillar import (
    TERM_SPECS,
    load_solar_terms_table,
    solar_term_at,
    year_pillar,
)


def _make_synthetic_terms(years: list[int]) -> list[dict]:
    """Build deterministic test-only rows; they are not an ephemeris source."""
    rows = []
    for year in years:
        base = datetime(year, 1, 5, 12, 0, 0, tzinfo=timezone.utc)
        for idx, (name, longitude, kind) in enumerate(TERM_SPECS):
            dt = base + timedelta(seconds=int(idx * 15.218 * 86400))
            if dt.year != year:
                dt = datetime(year, 12, 31, 23, 0, 0, tzinfo=timezone.utc)
            rows.append({
                "name": name,
                "lon_deg": longitude,
                "kind": kind,
                "at_utc": dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            })
    return rows


def _test_table():
    rows = _make_synthetic_terms([2024, 2025, 2026])
    raw = json.dumps({"terms": rows, "range": [2024, 2026]}, ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    return load_solar_terms_table(raw, {"sha256": digest, "range": [2024, 2026]})


def _birth_iso(utc_seconds: int) -> str:
    local = datetime.fromtimestamp(utc_seconds, timezone.utc).astimezone(ZoneInfo("Asia/Shanghai"))
    return local.isoformat(timespec="seconds")


class TestO3EngineSolarWiring(unittest.TestCase):
    def setUp(self) -> None:
        self.old_enabled = os.environ.get("WUXING_ENABLED")
        self.old_data = os.environ.get("WUXING_SOLAR_TERMS_PATH")
        self.old_manifest = os.environ.get("WUXING_SOLAR_TERMS_MANIFEST")
        os.environ["WUXING_ENABLED"] = "1"
        os.environ.pop("WUXING_SOLAR_TERMS_PATH", None)
        os.environ.pop("WUXING_SOLAR_TERMS_MANIFEST", None)
        self.table = _test_table()
        reference_engine._clear_solar_pillar_cache()

    def tearDown(self) -> None:
        for key, value in (
            ("WUXING_ENABLED", self.old_enabled),
            ("WUXING_SOLAR_TERMS_PATH", self.old_data),
            ("WUXING_SOLAR_TERMS_MANIFEST", self.old_manifest),
        ):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        reference_engine._clear_solar_pillar_cache()

    def test_lichun_year_switch_one_minute_each_side(self) -> None:
        engine = ReferenceWuxingEngine(solar_terms_table=self.table)
        boundary = solar_term_at(self.table, "立春", 2025)
        before = engine.compute_natal_chart(BirthInput(_birth_iso(boundary - 60), time_zone="Asia/Shanghai"))
        after = engine.compute_natal_chart(BirthInput(_birth_iso(boundary + 60), time_zone="Asia/Shanghai"))
        self.assertEqual(before.pillars.year.index0, year_pillar(self.table, boundary - 60)["index0"])
        self.assertEqual(after.pillars.year.index0, year_pillar(self.table, boundary + 60)["index0"])
        self.assertNotEqual(before.pillars.year.index0, after.pillars.year.index0)
        self.assertEqual(before.certainty.reasons, ["solar_terms_table_provisional_standard_pending_k0_receipt"])
        self.assertEqual(before.provenance.calendar_table_sha256, self.table.manifest["sha256"])

    def test_unconfigured_engine_preserves_approximate_path(self) -> None:
        chart = ReferenceWuxingEngine().compute_natal_chart(
            BirthInput("2025-02-04T12:00:00+08:00", time_zone="Asia/Shanghai")
        )
        self.assertEqual(chart.certainty.reasons, ["year_month_approx_pending_s2_solar_terms"])
        self.assertEqual(chart.provenance.calendar_table_sha256, "")

    def test_operator_files_require_matching_sha256(self) -> None:
        rows = _make_synthetic_terms([2024, 2025, 2026])
        raw = json.dumps({"terms": rows, "range": [2024, 2026]}, ensure_ascii=False).encode("utf-8")
        digest = hashlib.sha256(raw).hexdigest()
        with tempfile.TemporaryDirectory() as temp_dir:
            data_path = Path(temp_dir) / "terms.json"
            manifest_path = Path(temp_dir) / "manifest.json"
            data_path.write_bytes(raw)
            manifest_path.write_text(json.dumps({"sha256": digest, "range": [2024, 2026]}), encoding="utf-8")
            os.environ["WUXING_SOLAR_TERMS_PATH"] = str(data_path)
            os.environ["WUXING_SOLAR_TERMS_MANIFEST"] = str(manifest_path)
            engine = ReferenceWuxingEngine()
            chart = engine.compute_natal_chart(BirthInput("2025-02-04T12:00:00+08:00", time_zone="Asia/Shanghai"))
            self.assertEqual(chart.provenance.calendar_table_sha256, digest)
            manifest_path.write_text(json.dumps({"sha256": "0" * 64, "range": [2024, 2026]}), encoding="utf-8")
            with self.assertRaises(WuxingContractError):
                ReferenceWuxingEngine()

    def test_disabled_engine_does_not_call_solar_calculation(self) -> None:
        engine = ReferenceWuxingEngine(solar_terms_table=self.table)
        os.environ["WUXING_ENABLED"] = "0"
        with patch.object(reference_engine, "year_month_pillars", side_effect=AssertionError("solar call while disabled")) as solar_call:
            with self.assertRaises(WuxingContractError):
                engine.compute_natal_chart(BirthInput("2025-02-04T12:00:00+08:00", time_zone="Asia/Shanghai"))
        solar_call.assert_not_called()

    def test_same_instant_cache_hit_and_millisecond_path(self) -> None:
        engine = ReferenceWuxingEngine(solar_terms_table=self.table)
        instant = solar_term_at(self.table, "立春", 2025) + 3600
        birth = BirthInput(_birth_iso(instant), time_zone="Asia/Shanghai")
        reference_engine._clear_solar_pillar_cache()
        with patch.object(reference_engine, "year_month_pillars", wraps=reference_engine.year_month_pillars) as calculation:
            first = engine.compute_natal_chart(birth)
            started = time.perf_counter()
            for _ in range(100):
                again = engine.compute_natal_chart(birth)
            elapsed = time.perf_counter() - started
        calculation.assert_called_once()
        self.assertEqual(first.provenance.output_hash, again.provenance.output_hash)
        self.assertLess(elapsed / 100, 0.001)


if __name__ == "__main__":
    unittest.main()
