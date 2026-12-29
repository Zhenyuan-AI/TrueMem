#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O3-S1 最小可运行五行确定性参考引擎（plugins/wuxing_diagnosis/engine/reference_engine.py）。
严格实现 core.contracts.wuxing.IWuxingEngine：
- 纯函数确定性：同输入同版本跨进程 output_hash 一致；
- 零网络、零写入、全链路 advisory_only=True；
- 支持 WUXING_ENABLED=0 软层开关零参与隔离；
- 缺省时区自动标记 tz_assumed=True 并将 certainty.level 置为 approx（fail-closed）。
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from core.contracts.wuxing import (
    CONTRACT_VERSION,
    WUXING_KEYS,
    WUXING_MODULES,
    BirthInput,
    Certainty,
    DayMaster,
    EffectiveChart,
    NatalChart,
    Pillars,
    PillarSlot,
    Provenance,
    RevisionRequest,
    SoftAdvice,
    TransitState,
    WuxingContractError,
    WuxingDiagnosis,
    WuxingScores,
    YinYangVector,
)
from plugins.wuxing_diagnosis.engine.t04_day_pillar import (
    ALGORITHM_VERSION,
    BRANCH_ELEMENT,
    STEM_ELEMENT,
    day_pillar_from_iso,
    ganzhi_name,
    hour_pillar_from_day_stem,
    parse_local_iso,
)
from plugins.wuxing_diagnosis.engine.solar_terms_pillar import (
    ALGORITHM_VERSION as SOLAR_TERMS_ALGORITHM_VERSION,
    SCHEMA_VERSION as SOLAR_TERMS_SCHEMA_VERSION,
    SolarTermTable,
    SolarTermsError,
    load_solar_terms_table,
    to_utc_seconds,
    year_month_pillars,
)

FIXTURE_PATH = Path(__file__).resolve().parent.parent / "fixtures" / "t04_day_pillar_golden_v1.json"


def is_wuxing_enabled() -> bool:
    raw = str(os.environ.get("WUXING_ENABLED", "1")).strip().lower()
    return raw not in ("0", "false", "off", "no")


_SOLAR_CACHE_MAX = 512
_SOLAR_PILLAR_CACHE: OrderedDict[tuple[str, str, int], tuple[str, int, str, int]] = OrderedDict()
_SOLAR_PILLAR_CACHE_LOCK = RLock()


def _solar_table_identity(table: SolarTermTable) -> tuple[str, str]:
    manifest = table.manifest
    digest = str(manifest.get("sha256", "")).strip().lower()
    if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
        raise WuxingContractError("solar terms table requires a verified manifest.sha256")
    version = str(manifest.get("version") or manifest.get("table_version") or SOLAR_TERMS_SCHEMA_VERSION)
    return version, digest


def _load_configured_solar_terms_table() -> SolarTermTable | None:
    """Load an operator-provided, checksum-verified calendar; no bundled truth data exists."""
    if not is_wuxing_enabled():
        return None
    data_path = os.environ.get("WUXING_SOLAR_TERMS_PATH", "").strip()
    manifest_path = os.environ.get("WUXING_SOLAR_TERMS_MANIFEST", "").strip()
    if not data_path and not manifest_path:
        return None
    if not data_path or not manifest_path:
        raise WuxingContractError("configure both WUXING_SOLAR_TERMS_PATH and WUXING_SOLAR_TERMS_MANIFEST")
    try:
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError("calendar manifest must be a JSON object")
        table = load_solar_terms_table(data_path, manifest)
        _solar_table_identity(table)
        return table
    except (OSError, json.JSONDecodeError, ValueError, SolarTermsError) as exc:
        raise WuxingContractError(f"solar terms table unavailable or invalid: {exc}") from exc


def _birth_utc_seconds(birth: BirthInput) -> int:
    raw = str(birth.birth_local_iso or "").strip()
    try:
        dt = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw)
    except ValueError as exc:
        raise WuxingContractError("birth_local_iso is not a valid ISO datetime for solar terms") from exc
    if dt.tzinfo is None:
        try:
            zone = ZoneInfo(str(birth.time_zone or "Asia/Shanghai"))
        except ZoneInfoNotFoundError as exc:
            raise WuxingContractError(f"unknown birth time_zone: {birth.time_zone!r}") from exc
        aware = dt.replace(tzinfo=zone)
        if aware.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None) != dt:
            raise WuxingContractError("birth_local_iso falls in a nonexistent local-time interval")
        if dt.replace(tzinfo=zone, fold=1).utcoffset() != aware.utcoffset():
            raise WuxingContractError("birth_local_iso is ambiguous in the selected time_zone")
        dt = aware
    try:
        return to_utc_seconds(dt.isoformat())
    except SolarTermsError as exc:
        raise WuxingContractError(f"solar terms instant invalid: {exc}") from exc


def _cached_solar_year_month(
    table: SolarTermTable, table_sha256: str, t_utc: int
) -> tuple[str, int, str, int]:
    # Cache exact instants inside a UTC-day bucket; a day-only key would be wrong at a Jie boundary.
    utc_day = datetime.fromtimestamp(t_utc, timezone.utc).date().isoformat()
    key = (table_sha256, utc_day, t_utc)
    with _SOLAR_PILLAR_CACHE_LOCK:
        cached = _SOLAR_PILLAR_CACHE.get(key)
        if cached is not None:
            _SOLAR_PILLAR_CACHE.move_to_end(key)
            return cached
        result = year_month_pillars(table, t_utc)
        value = (
            str(result["year"]["gan_zhi"]), int(result["year"]["index0"]),
            str(result["month"]["gan_zhi"]), int(result["month"]["index0"]),
        )
        _SOLAR_PILLAR_CACHE[key] = value
        if len(_SOLAR_PILLAR_CACHE) > _SOLAR_CACHE_MAX:
            _SOLAR_PILLAR_CACHE.popitem(last=False)
        return value


def _clear_solar_pillar_cache() -> None:
    with _SOLAR_PILLAR_CACHE_LOCK:
        _SOLAR_PILLAR_CACHE.clear()


def _canonical_sha256(obj: Any) -> str:
    payload = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _approx_year_pillar(y: int, m: int, d: int) -> PillarSlot:
    """Baseline year pillar (Feb 4 LiChun approximation until S2 solar_terms_1900_2100 lands)."""
    eff_year = y - 1 if (m < 2 or (m == 2 and d < 4)) else y
    idx0 = (eff_year - 1984) % 60
    return PillarSlot(gan_zhi=ganzhi_name(idx0), index0=idx0)


def _approx_month_pillar(year_idx0: int, m: int, d: int) -> PillarSlot:
    """Baseline month pillar via Five-Tigers-Escape (五虎遁) with approx solar-term day."""
    # Month branch index: Feb->寅(2), Mar->卯(3), ..., Jan->丑(1)
    eff_m = m - 1 if d < 5 else m
    if eff_m <= 0:
        eff_m = 12
    month_order = (eff_m - 2) % 12  # 0=寅 .. 11=丑
    zhi_idx = (2 + month_order) % 12
    year_stem = year_idx0 % 10
    start_stem = ((year_stem % 5) * 2 + 2) % 10
    stem_idx = (start_stem + month_order) % 10
    idx0 = (6 * stem_idx - 5 * zhi_idx) % 60
    return PillarSlot(gan_zhi=ganzhi_name(idx0), index0=idx0)


def _scores_from_pillars(pillars: Pillars) -> tuple[WuxingScores, YinYangVector]:
    counts = {k: 0.0 for k in WUXING_KEYS}
    yang_cnt = 0.0
    for slot in (pillars.year, pillars.month, pillars.day, pillars.hour):
        s_el, yy = STEM_ELEMENT[slot.gan_zhi[0]]
        b_el = BRANCH_ELEMENT[slot.gan_zhi[1]]
        counts[s_el] += 1.0
        counts[b_el] += 1.0
        yang_cnt += 1.0 if yy == "yang" else -1.0
    total = sum(counts.values()) or 1.0
    norm = {k: round(counts[k] / total, 6) for k in WUXING_KEYS}
    # Adjust largest element by rounding residual so sum == 1.0
    residual = round(1.0 - sum(norm.values()), 6)
    max_k = max(WUXING_KEYS, key=lambda k: norm[k])
    norm[max_k] = round(norm[max_k] + residual, 6)
    scores = WuxingScores(**norm)
    yy_vec = YinYangVector(
        polarity=round(yang_cnt / 4.0, 4),
        temperature=round(norm["fire"] - norm["water"], 4),
        density=round(norm["earth"] + norm["metal"] - norm["wood"], 4),
        velocity=round(norm["wood"] + norm["fire"] - norm["earth"] - norm["metal"], 4),
    )
    return scores, yy_vec


class ReferenceWuxingEngine:
    """O3-S1 最小可运行参考实现（满足 IWuxingEngine 协议与 C1–C6 验收）。"""

    engine_id: str = "o3-reference-t04"
    engine_version: str = "0.1.0"
    contract_version: str = CONTRACT_VERSION
    def __init__(self, solar_terms_table: SolarTermTable | None = None) -> None:
        if solar_terms_table is None:
            solar_terms_table = _load_configured_solar_terms_table()
        elif not isinstance(solar_terms_table, SolarTermTable):
            raise WuxingContractError("solar_terms_table must be a validated SolarTermTable")
        self._solar_terms_table = solar_terms_table
        self._calendar_table_version = ""
        self._calendar_table_sha256 = ""
        if solar_terms_table is not None:
            self._calendar_table_version, self._calendar_table_sha256 = _solar_table_identity(solar_terms_table)
    def _require_enabled(self) -> None:
        if not is_wuxing_enabled():
            raise WuxingContractError("WUXING_ENABLED=0: wuxing engine is disabled")

    def capabilities(self) -> dict[str, Any]:
        return {
            "modules": list(WUXING_MODULES),
            "deterministic": True,
            "network": False,
            "writes": False,
            "enabled": is_wuxing_enabled(),
        }

    def compute_natal_chart(self, birth: BirthInput) -> NatalChart:
        self._require_enabled()
        birth.validate()
        y, m, d, hh, mm = parse_local_iso(birth.birth_local_iso)
        dp = day_pillar_from_iso(birth.birth_local_iso, day_boundary=birth.day_boundary)
        day_slot = PillarSlot(gan_zhi=dp["ganzhi"], index0=dp["index0"])
        solar_calendar_active = self._solar_terms_table is not None
        if solar_calendar_active:
            try:
                t_utc = _birth_utc_seconds(birth)
                year_gz, year_idx, month_gz, month_idx = _cached_solar_year_month(
                    self._solar_terms_table, self._calendar_table_sha256, t_utc
                )
            except SolarTermsError as exc:
                raise WuxingContractError(f"solar terms table cannot cover birth instant: {exc}") from exc
            year_slot = PillarSlot(gan_zhi=year_gz, index0=year_idx)
            month_slot = PillarSlot(gan_zhi=month_gz, index0=month_idx)
        else:
            year_slot = _approx_year_pillar(y, m, d)
            month_slot = _approx_month_pillar(year_slot.index0, m, d)
        h_gz, h_idx0 = hour_pillar_from_day_stem(day_slot.index0 % 10, hh)
        hour_slot = PillarSlot(gan_zhi=h_gz, index0=h_idx0)
        pillars = Pillars(year=year_slot, month=month_slot, day=day_slot, hour=hour_slot)

        dm_stem = day_slot.gan_zhi[0]
        dm_el, dm_yy = STEM_ELEMENT[dm_stem]
        day_master = DayMaster(stem=dm_stem, element=dm_el, yin_yang=dm_yy)
        scores, yy_vec = _scores_from_pillars(pillars)

        reasons: list[str] = (
            ["solar_terms_table_provisional_standard_pending_k0_receipt"]
            if solar_calendar_active else ["year_month_approx_pending_s2_solar_terms"]
        )
        if birth.tz_assumed:
            reasons.append("tz_assumed_asia_shanghai")
        certainty = Certainty(level="approx", reasons=reasons, tz_assumed=birth.tz_assumed)

        provenance_algorithm_version = ALGORITHM_VERSION
        in_payload = {
            "birth_local_iso": birth.birth_local_iso,
            "time_zone": birth.time_zone,
            "day_boundary": birth.day_boundary,
            "gender": birth.gender,
            "engine_id": self.engine_id,
            "engine_version": self.engine_version,
            "algorithm_version": ALGORITHM_VERSION,
        }
        if solar_calendar_active:
            provenance_algorithm_version = f"{ALGORITHM_VERSION}+{SOLAR_TERMS_ALGORITHM_VERSION}"
            in_payload["solar_terms"] = {
                "algorithm_version": SOLAR_TERMS_ALGORITHM_VERSION,
                "table_version": self._calendar_table_version,
                "table_sha256": self._calendar_table_sha256,
            }
        input_hash = _canonical_sha256(in_payload)
        out_payload = {
            "input_hash": input_hash,
            "pillars": {
                "year": [year_slot.gan_zhi, year_slot.index0],
                "month": [month_slot.gan_zhi, month_slot.index0],
                "day": [day_slot.gan_zhi, day_slot.index0],
                "hour": [hour_slot.gan_zhi, hour_slot.index0],
            },
            "scores": {k: getattr(scores, k) for k in WUXING_KEYS},
            "certainty_level": certainty.level,
        }
        if solar_calendar_active:
            out_payload["solar_terms"] = {
                "algorithm_version": SOLAR_TERMS_ALGORITHM_VERSION,
                "table_version": self._calendar_table_version,
                "table_sha256": self._calendar_table_sha256,
            }
        output_hash = _canonical_sha256(out_payload)
        prov = Provenance(
            engine_id=self.engine_id,
            engine_version=self.engine_version,
            contract_version=self.contract_version,
            algorithm_version=provenance_algorithm_version,
            day_boundary=birth.day_boundary,
            input_hash=input_hash,
            output_hash=output_hash,
            calendar_table_version=self._calendar_table_version if solar_calendar_active else "",
            calendar_table_sha256=self._calendar_table_sha256 if solar_calendar_active else "",
        )
        chart = NatalChart(
            natal_chart_id=f"nc_{input_hash[:16]}",
            pillars=pillars,
            day_master=day_master,
            natal_wuxing_scores=scores,
            yin_yang_vector=yy_vec,
            certainty=certainty,
            provenance=prov,
            congenital_tendency=f"{dm_el}_{dm_yy}",
            advisory_only=True,
        )
        chart.validate()
        return chart

    def compute_transit(self, natal: NatalChart, at_local_iso: str) -> TransitState:
        self._require_enabled()
        natal.validate()
        dp = day_pillar_from_iso(at_local_iso, day_boundary=natal.provenance.day_boundary)
        day_slot = PillarSlot(gan_zhi=dp["ganzhi"], index0=dp["index0"])
        s_el, _ = STEM_ELEMENT[day_slot.gan_zhi[0]]
        b_el = BRANCH_ELEMENT[day_slot.gan_zhi[1]]
        flow = {k: 0.0 for k in WUXING_KEYS}
        flow[s_el] = round(flow[s_el] + 0.5, 4)
        flow[b_el] = round(flow[b_el] + 0.5, 4)
        in_h = _canonical_sha256({"natal_chart_id": natal.natal_chart_id, "at_local_iso": at_local_iso})
        out_h = _canonical_sha256({"in": in_h, "day": [day_slot.gan_zhi, day_slot.index0], "flow": flow})
        prov = Provenance(
            engine_id=self.engine_id,
            engine_version=self.engine_version,
            contract_version=self.contract_version,
            algorithm_version=ALGORITHM_VERSION,
            day_boundary=natal.provenance.day_boundary,
            input_hash=in_h,
            output_hash=out_h,
        )
        ts = TransitState(
            at_local_iso=at_local_iso,
            day_pillar=day_slot,
            flow=flow,
            certainty=Certainty(level=natal.certainty.level, reasons=list(natal.certainty.reasons), tz_assumed=natal.certainty.tz_assumed),
            provenance=prov,
            advisory_only=True,
        )
        ts.validate()
        return ts

    def propose_effective(self, natal: NatalChart, req: RevisionRequest) -> EffectiveChart:
        self._require_enabled()
        natal.validate()
        req.validate()
        raw = {k: max(0.0, getattr(natal.natal_wuxing_scores, k) + float(req.proposed_delta.get(k, 0.0))) for k in WUXING_KEYS}
        total = sum(raw.values()) or 1.0
        eff_scores = {k: round(raw[k] / total, 6) for k in WUXING_KEYS}
        eff = EffectiveChart(
            natal_chart_id=natal.natal_chart_id,
            revision=1,
            effective_wuxing_scores=eff_scores,
            advisory_only=True,
        )
        eff.validate()
        return eff

    def diagnose(self, natal: NatalChart, effective: EffectiveChart | None = None) -> WuxingDiagnosis:
        self._require_enabled()
        natal.validate()
        scores = dict(effective.effective_wuxing_scores) if effective else {k: getattr(natal.natal_wuxing_scores, k) for k in WUXING_KEYS}
        dominant = max(WUXING_KEYS, key=lambda k: scores.get(k, 0.0))
        weakest = min(WUXING_KEYS, key=lambda k: scores.get(k, 0.0))
        diag = WuxingDiagnosis(
            labels=[f"dominant_{dominant}", f"weak_{weakest}"],
            scores=scores,
            certainty=natal.certainty,
        )
        diag.validate()
        return diag

    def advise(self, natal: NatalChart, question: str, context: dict[str, Any] | None = None) -> list[SoftAdvice]:
        self._require_enabled()
        diag = self.diagnose(natal)
        item = SoftAdvice(
            advice_id=f"adv_{natal.natal_chart_id[:8]}_1",
            text=f"Soft tendency observation ({', '.join(diag.labels)}): advisory only, no execution actions.",
            rank=1,
            tiers=["harmonize_pivot"],
            doctrine_refs=[],
            advisory_only=True,
        )
        item.validate()
        return [item]

    def conformance(self) -> dict[str, Any]:
        raw = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        cases = raw.get("cases", [])
        passed = 0
        for c in cases:
            got = day_pillar_from_iso(c["input"], day_boundary=c["day_boundary"])
            if (
                got["effective_date"] == c["effective_date"]
                and got["jdn"] == c["jdn"]
                and got["index0"] == c["index0"]
                and got["ganzhi"] == c["ganzhi"]
            ):
                passed += 1
        return {
            "t04": {
                "passed": passed,
                "total": len(cases),
                "golden_sha256": hashlib.sha256(FIXTURE_PATH.read_bytes()).hexdigest(),
            },
            "determinism": True,
            "contract_version": self.contract_version,
        }
