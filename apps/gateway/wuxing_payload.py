#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O6 apps/gateway 五行 HTTP 入参校验与反序列化（契约 v0.2 §3/§4），与 wuxing_http.py 配套。"""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime
from typing import Any

from core.contracts.wuxing import (
    WUXING_KEYS,
    Certainty,
    DayMaster,
    EffectiveChart,
    NatalChart,
    Pillars,
    PillarSlot,
    Provenance,
    WuxingScores,
    YinYangVector,
)

_PROV_FIELDS = {f.name for f in dataclasses.fields(Provenance)}
_DM_FIELDS = {f.name for f in dataclasses.fields(DayMaster)}
_YY_FIELDS = {f.name for f in dataclasses.fields(YinYangVector)}
_CERT_FIELDS = {f.name for f in dataclasses.fields(Certainty)}


def as_dict(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    if isinstance(obj, list):
        return [as_dict(x) for x in obj]
    return obj


def require_advisory(obj: Any, error_cls: type[Exception]) -> None:
    """硬边界：advisory_only 不为 True 的输出一律不透传（调用方映射 502）。"""
    items = obj if isinstance(obj, list) else [obj]
    for it in items:
        if dataclasses.is_dataclass(it) and getattr(it, "advisory_only", None) is not True:
            raise error_cls(502, "ADVISORY_BOUNDARY_VIOLATION",
                            f"{type(it).__name__}.advisory_only is not True; response withheld")


def require_offset(value: Any, field: str, error_cls: type[Exception]) -> datetime:
    """时间必须带 UTC 偏移（v0.2 §3）；返回带时区的 datetime。"""
    if not isinstance(value, str) or not value.strip():
        raise error_cls(422, "WUXING_CONTRACT_ERROR",
                        f"{field} must be a non-empty ISO-8601 string with UTC offset", field=field)
    raw = value.strip()
    probe = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
    try:
        dt = datetime.fromisoformat(probe)
    except ValueError as exc:
        raise error_cls(422, "WUXING_CONTRACT_ERROR", f"{field}={value!r} is not ISO-8601", field=field) from exc
    if dt.tzinfo is None:
        raise error_cls(422, "WUXING_CONTRACT_ERROR",
                        f"{field}={value!r} is missing UTC offset (e.g. +08:00)", field=field)
    return dt


def _slot(d: Any, field: str, error_cls: type[Exception]) -> PillarSlot:
    if not isinstance(d, dict) or "gan_zhi" not in d or "index0" not in d:
        raise error_cls(422, "WUXING_CONTRACT_ERROR", f"{field} must be {{gan_zhi, index0}}", field=field)
    if isinstance(d["index0"], bool):
        raise error_cls(422, "WUXING_CONTRACT_ERROR", f"{field}.index0 must be int, not bool", field=field)
    return PillarSlot(gan_zhi=d["gan_zhi"], index0=d["index0"])


def natal_from_dict(d: Any, error_cls: type[Exception]) -> NatalChart:
    """把请求体里的 NatalChart JSON 还原为 dataclass（validate 由引擎调用，违规转 422）。"""
    if not isinstance(d, dict):
        raise error_cls(422, "WUXING_CONTRACT_ERROR", "natal must be a NatalChart object", field="natal")
    try:
        pillars = d["pillars"]
        return NatalChart(
            natal_chart_id=d["natal_chart_id"],
            pillars=Pillars(year=_slot(pillars["year"], "pillars.year", error_cls),
                            month=_slot(pillars["month"], "pillars.month", error_cls),
                            day=_slot(pillars["day"], "pillars.day", error_cls),
                            hour=_slot(pillars["hour"], "pillars.hour", error_cls)),
            day_master=DayMaster(**{k: d["day_master"][k] for k in _DM_FIELDS}),
            natal_wuxing_scores=WuxingScores(**{k: d["natal_wuxing_scores"][k] for k in WUXING_KEYS}),
            yin_yang_vector=YinYangVector(**{k: d["yin_yang_vector"][k] for k in _YY_FIELDS}),
            certainty=Certainty(**{k: d["certainty"][k] for k in _CERT_FIELDS if k in d["certainty"]}),
            provenance=Provenance(**{k: v for k, v in d["provenance"].items() if k in _PROV_FIELDS}),
            ten_gods_profile=dict(d.get("ten_gods_profile") or {}),
            congenital_tendency=str(d.get("congenital_tendency", "")),
            transcendence_alpha=d.get("transcendence_alpha", 0.15),
            advisory_only=d.get("advisory_only", True),
        )
    except (KeyError, TypeError, AttributeError) as exc:
        raise error_cls(422, "WUXING_CONTRACT_ERROR",
                        f"malformed natal chart: {type(exc).__name__}: {exc}", field="natal") from exc


def effective_from_dict(d: Any, error_cls: type[Exception]) -> EffectiveChart:
    if not isinstance(d, dict):
        raise error_cls(422, "WUXING_CONTRACT_ERROR", "effective must be an EffectiveChart object",
                        field="effective")
    try:
        return EffectiveChart(
            natal_chart_id=d["natal_chart_id"],
            revision=d["revision"],
            effective_wuxing_scores=dict(d["effective_wuxing_scores"]),
            approval_receipt_ref=str(d.get("approval_receipt_ref", "")),
            advisory_only=d.get("advisory_only", True),
        )
    except (KeyError, TypeError) as exc:
        raise error_cls(422, "WUXING_CONTRACT_ERROR",
                        f"malformed effective chart: {type(exc).__name__}", field="effective") from exc


def reject_bool_numbers(mapping: Any, field: str, error_cls: type[Exception]) -> None:
    """bool 是 int 子类：契约数值字段不接受 true/false（网关侧先拦）。"""
    if not isinstance(mapping, dict):
        return
    for k, v in mapping.items():
        if isinstance(v, bool):
            raise error_cls(422, "WUXING_CONTRACT_ERROR", f"{field}[{k}] must be a number, not bool",
                            field=f"{field}[{k}]")


def json_body(raw: bytes, error_cls: type[Exception]) -> dict[str, Any]:
    if not raw.strip():
        raise error_cls(400, "BAD_REQUEST", "empty request body", field="body")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise error_cls(400, "BAD_REQUEST", "body is not valid UTF-8 JSON", field="body") from exc
    if not isinstance(data, dict):
        raise error_cls(400, "BAD_REQUEST", "body must be a JSON object", field="body")
    return data
