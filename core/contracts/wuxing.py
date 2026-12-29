#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem v7.0 冻结五行发动机标准卡口 v1.0.0（core/contracts/wuxing.py）。
按 O3 冻结卡口 v1.0.0 逐项对齐（Python 端统一 snake_case，与 Core contracts 1.0.0 一致）：
- 边界 1：所有输出强制 advisory_only=True（只进建议/软层，不参与授权/删数据/额度裁决）；
- 边界 2：T-04 日柱定值要求每柱携带 index0 (0..59)；
- 边界 3：fail-closed，显式携带 certainty (exact|approx|unknown) 与 9 字段 provenance；
- 边界 4：缺失 time_zone 默认 Asia/Shanghai 并标记 tz_assumed=True。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

CONTRACT_VERSION = "1.0.0"
WUXING_KEYS = ("wood", "fire", "earth", "metal", "water")
WUXING_MODULES = ("natal", "transit", "effective", "diagnosis", "advice")
TEN_GODS = (
    "zheng_yin", "pian_yin", "bi_jian", "jie_cai", "shi_shen",
    "shang_guan", "zheng_cai", "pian_cai", "zheng_guan", "qi_sha",
)
DAY_BOUNDARIES = ("zi_chu", "midnight")
YIN_YANG_SIDES = ("yin", "yang")
CERTAINTY_LEVELS = ("exact", "approx", "unknown")
ADVICE_TIERS = ("gentle_disperse", "harmonize_pivot", "heavy_assault_compound")
DOCTRINE_LICENSES = ("inner", "public", "licensed")
DOCTRINE_MODES = ("rule_weighted_rag", "finetuned_llm")


class WuxingContractError(ValueError):
    """Raised when a WuXing contract payload violates frozen v1.0.0 bounds."""


def _check_range(name: str, val: float, lo: float, hi: float) -> None:
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not (lo <= float(val) <= hi):
        raise WuxingContractError(f"{name}={val!r} out of range [{lo}, {hi}]")


@dataclass
class BirthInput:
    """排盘标准输入（缺失 time_zone 默认 Asia/Shanghai 并自动标记 tz_assumed=True）。"""
    birth_local_iso: str
    time_zone: str = ""
    longitude: float | None = None
    gender: str = "unknown"  # male | female | unknown
    day_boundary: str = "zi_chu"
    modules: list[str] = field(default_factory=list)
    tz_assumed: bool = False

    def __post_init__(self) -> None:
        if not str(self.time_zone or "").strip():
            self.time_zone = "Asia/Shanghai"
            self.tz_assumed = True

    def validate(self) -> None:
        if not str(self.birth_local_iso or "").strip():
            raise WuxingContractError("BirthInput.birth_local_iso must be non-empty")
        if self.day_boundary not in DAY_BOUNDARIES:
            raise WuxingContractError(f"BirthInput.day_boundary={self.day_boundary!r} not in {DAY_BOUNDARIES}")
        if self.longitude is not None:
            _check_range("BirthInput.longitude", self.longitude, -180.0, 180.0)
        if self.gender not in ("male", "female", "unknown"):
            raise WuxingContractError(f"BirthInput.gender={self.gender!r} invalid")
        for m in self.modules:
            if m not in WUXING_MODULES:
                raise WuxingContractError(f"BirthInput.modules contains unknown module {m!r}")


@dataclass
class PillarSlot:
    """单柱干支与 60 甲子零基索引（T-04 要求 index0 in [0, 59]）。"""
    gan_zhi: str
    index0: int

    def validate(self) -> None:
        if not str(self.gan_zhi or "").strip():
            raise WuxingContractError("PillarSlot.gan_zhi must be non-empty")
        if isinstance(self.index0, bool) or not isinstance(self.index0, int) or not (0 <= self.index0 <= 59):
            raise WuxingContractError(f"PillarSlot.index0={self.index0!r} out of [0, 59]")


Pillar = PillarSlot


@dataclass
class Pillars:
    year: PillarSlot
    month: PillarSlot
    day: PillarSlot
    hour: PillarSlot

    def validate(self) -> None:
        self.year.validate()
        self.month.validate()
        self.day.validate()
        self.hour.validate()


@dataclass
class DayMaster:
    stem: str
    element: str
    yin_yang: str

    def validate(self) -> None:
        if not str(self.stem or "").strip():
            raise WuxingContractError("DayMaster.stem must be non-empty")
        if self.element not in WUXING_KEYS:
            raise WuxingContractError(f"DayMaster.element={self.element!r} not in {WUXING_KEYS}")
        if self.yin_yang not in YIN_YANG_SIDES:
            raise WuxingContractError(f"DayMaster.yin_yang={self.yin_yang!r} not in {YIN_YANG_SIDES}")


@dataclass
class YinYangVector:
    """四维阴阳状态张量，各轴范围 [-1.0, +1.0]。"""
    polarity: float = 0.0
    temperature: float = 0.0
    density: float = 0.0
    velocity: float = 0.0

    def validate(self) -> None:
        for k in ("polarity", "temperature", "density", "velocity"):
            _check_range(f"YinYangVector.{k}", getattr(self, k), -1.0, 1.0)


@dataclass
class WuxingScores:
    """归一化五行能量分布，每项 [0.0, 1.0] 且总和归一到 1.0（容差 1e-3）。"""
    wood: float = 0.2
    fire: float = 0.2
    earth: float = 0.2
    metal: float = 0.2
    water: float = 0.2

    def validate(self) -> None:
        total = 0.0
        for k in WUXING_KEYS:
            v = getattr(self, k)
            _check_range(f"WuxingScores.{k}", v, 0.0, 1.0)
            total += float(v)
        if abs(total - 1.0) > 1e-3:
            raise WuxingContractError(f"WuxingScores sum={total:.6f} must be normalized to 1.0")


@dataclass
class Certainty:
    """显式不确定性元数据（exact | approx | unknown，fail-closed 向上传播）。"""
    level: str = "exact"
    reasons: list[str] = field(default_factory=list)
    tz_assumed: bool = False

    def validate(self) -> None:
        if self.level not in CERTAINTY_LEVELS:
            raise WuxingContractError(f"Certainty.level={self.level!r} not in {CERTAINTY_LEVELS}")


@dataclass
class Provenance:
    """可溯源计算元信息（与 O3 卡口 v1.0.0 §3 完整字段对齐）。"""
    engine_id: str
    engine_version: str
    contract_version: str = CONTRACT_VERSION
    algorithm_version: str = "t04-v1.0"
    day_boundary: str = "zi_chu"
    t04_fixture: str = "t04_day_pillar_golden_v1@10becdc4"
    computed_at: str = ""
    input_hash: str = ""
    output_hash: str = ""
    calendar_table_version: str = ""
    calendar_table_sha256: str = ""
    doctrine_version: str = ""
    doctrine_sha256: str = ""

    def validate(self) -> None:
        if not str(self.engine_id or "").strip() or not str(self.engine_version or "").strip():
            raise WuxingContractError("Provenance.engine_id and engine_version are required")
        if self.day_boundary not in DAY_BOUNDARIES:
            raise WuxingContractError(f"Provenance.day_boundary={self.day_boundary!r} invalid")


@dataclass
class NatalChart:
    """先天出厂本命盘（强制 advisory_only=True）。"""
    natal_chart_id: str
    pillars: Pillars
    day_master: DayMaster
    natal_wuxing_scores: WuxingScores
    yin_yang_vector: YinYangVector
    certainty: Certainty
    provenance: Provenance
    ten_gods_profile: dict[str, float] = field(default_factory=dict)
    congenital_tendency: str = ""
    transcendence_alpha: float = 0.15
    advisory_only: bool = True

    def validate(self) -> None:
        if not str(self.natal_chart_id or "").strip():
            raise WuxingContractError("NatalChart.natal_chart_id must be non-empty")
        if self.advisory_only is not True:
            raise WuxingContractError("NatalChart.advisory_only must be True")
        self.pillars.validate()
        self.day_master.validate()
        self.natal_wuxing_scores.validate()
        self.yin_yang_vector.validate()
        self.certainty.validate()
        self.provenance.validate()
        _check_range("NatalChart.transcendence_alpha", self.transcendence_alpha, 0.0, 1.0)
        for k in self.ten_gods_profile:
            if k not in TEN_GODS:
                raise WuxingContractError(f"unknown ten_god key: {k!r}")


@dataclass
class TransitState:
    """动态周期状态（含流日 day_pillar、流转 flow、certainty 与 provenance）。"""
    at_local_iso: str
    day_pillar: PillarSlot
    flow: dict[str, float]
    certainty: Certainty
    provenance: Provenance
    da_yun: str = ""
    liu_nian: str = ""
    advisory_only: bool = True

    def validate(self) -> None:
        if not str(self.at_local_iso or "").strip():
            raise WuxingContractError("TransitState.at_local_iso must be non-empty")
        if self.advisory_only is not True:
            raise WuxingContractError("TransitState.advisory_only must be True")
        self.day_pillar.validate()
        self.certainty.validate()
        self.provenance.validate()
        for k in self.flow:
            if k not in WUXING_KEYS:
                raise WuxingContractError(f"unknown wuxing key in flow: {k!r}")


@dataclass
class RevisionRequest:
    """后天盘修订建议输入（引擎只产建议稿，不直接写库）。"""
    reason: str
    proposed_delta: dict[str, float] = field(default_factory=dict)

    def validate(self) -> None:
        if not str(self.reason or "").strip():
            raise WuxingContractError("RevisionRequest.reason must be non-empty")
        for k, v in self.proposed_delta.items():
            if k not in WUXING_KEYS:
                raise WuxingContractError(f"unknown wuxing key in proposed_delta: {k!r}")
            _check_range(f"RevisionRequest.proposed_delta[{k}]", v, -1.0, 1.0)


@dataclass
class EffectiveChart:
    """后天生效盘建议稿（强制 advisory_only=True）。"""
    natal_chart_id: str
    revision: int
    effective_wuxing_scores: dict[str, float]
    approval_receipt_ref: str = ""
    advisory_only: bool = True

    def validate(self) -> None:
        if not str(self.natal_chart_id or "").strip():
            raise WuxingContractError("EffectiveChart.natal_chart_id must be non-empty")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int) or self.revision < 0:
            raise WuxingContractError("EffectiveChart.revision must be non-negative int")
        if self.advisory_only is not True:
            raise WuxingContractError("EffectiveChart.advisory_only must be True")
        for k, v in self.effective_wuxing_scores.items():
            if k not in WUXING_KEYS:
                raise WuxingContractError(f"unknown wuxing key in effective_wuxing_scores: {k!r}")
            _check_range(f"EffectiveChart.effective_wuxing_scores[{k}]", v, 0.0, 1.0)


@dataclass
class WuxingDiagnosis:
    """五行辩证诊断输出。"""
    labels: list[str]
    scores: dict[str, float]
    certainty: Certainty

    def validate(self) -> None:
        self.certainty.validate()


@dataclass
class SoftAdvice:
    """软层建议条（无剂量/方名/执行指令字段，强制 advisory_only=True）。"""
    advice_id: str
    text: str
    rank: int
    tiers: list[str]
    doctrine_refs: list[str] = field(default_factory=list)
    advisory_only: bool = True

    def validate(self) -> None:
        if not str(self.advice_id or "").strip() or not str(self.text or "").strip():
            raise WuxingContractError("SoftAdvice.advice_id and text must be non-empty")
        if self.advisory_only is not True:
            raise WuxingContractError("SoftAdvice.advisory_only must be True")
        for t in self.tiers:
            if t not in ADVICE_TIERS:
                raise WuxingContractError(f"SoftAdvice.tiers contains invalid tier {t!r}")


@dataclass
class DoctrineRecord:
    """师门心法与知识条款记录（生效后不可覆盖）。"""
    doctrine_id: str
    source: str
    text: str
    tags: list[str]
    weight: float
    license: str
    version: str
    updated_at: str

    def validate(self) -> None:
        if not str(self.doctrine_id or "").strip():
            raise WuxingContractError("DoctrineRecord.doctrine_id must be non-empty")
        _check_range("DoctrineRecord.weight", self.weight, 0.0, 1.0)
        if self.license not in DOCTRINE_LICENSES:
            raise WuxingContractError(f"DoctrineRecord.license={self.license!r} not in {DOCTRINE_LICENSES}")


@dataclass
class DoctrineQuery:
    text: str = ""
    tags: list[str] = field(default_factory=list)
    wuxing: list[str] = field(default_factory=list)
    top_k: int = 10
    max_weight: float | None = None


@dataclass
class DoctrineHit:
    record: DoctrineRecord
    score: float
    matched_rules: list[str] = field(default_factory=list)
    excerpt: str = ""


@dataclass
class DoctrineManifest:
    provider_id: str
    doctrine_version: str
    corpus_sha256: str
    record_count: int
    schema_version: str = CONTRACT_VERSION
    built_at: str = ""
    signer: str = ""


@runtime_checkable
class IWuxingEngine(Protocol):
    """热插拔五行发动机标准卡口 v1.0.0。"""
    engine_id: str
    engine_version: str
    contract_version: str

    def capabilities(self) -> dict[str, Any]: ...
    def compute_natal_chart(self, birth: BirthInput) -> NatalChart: ...
    def compute_transit(self, natal: NatalChart, at_local_iso: str) -> TransitState: ...
    def propose_effective(self, natal: NatalChart, req: RevisionRequest) -> EffectiveChart: ...
    def diagnose(self, natal: NatalChart, effective: EffectiveChart | None = None) -> WuxingDiagnosis: ...
    def advise(self, natal: NatalChart, question: str, context: dict[str, Any] | None = None) -> list[SoftAdvice]: ...
    def conformance(self) -> dict[str, Any]: ...


@runtime_checkable
class IDoctrineProvider(Protocol):
    """师门心法与私有知识包热插拔卡口 v1.0.0（支持原子 reload 与确定性检索）。"""
    provider_id: str
    provider_version: str
    contract_version: str

    def mode(self) -> str: ...
    def manifest(self) -> DoctrineManifest: ...
    def health(self) -> dict[str, Any]: ...
    def get(self, doctrine_id: str) -> DoctrineRecord | None: ...
    def search(self, q: DoctrineQuery) -> list[DoctrineHit]: ...
    def reload(self, path: str | None = None) -> DoctrineManifest: ...
    def close(self) -> None: ...
