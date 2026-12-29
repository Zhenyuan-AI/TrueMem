#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O6 apps/gateway 五行 HTTP 最小实现单测（契约 v0.2）：ASGI 直调 + 桩引擎，零第三方依赖。"""

from __future__ import annotations

import asyncio
import json
import sys
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from apps.gateway.wuxing_http import CONTRACT_VERSION, WuxingGatewayApp
from core.contracts.wuxing import (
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

TOKENS = {"tok-full": ["wuxing:read", "wuxing:compute"], "tok-read": ["wuxing:read"], "tok-bad": []}


def _chart(advisory_only: bool = True) -> NatalChart:
    slot = PillarSlot(gan_zhi="甲子", index0=0)
    return NatalChart(
        natal_chart_id="nc_test000000000000",
        pillars=Pillars(year=slot, month=slot, day=slot, hour=slot),
        day_master=DayMaster(stem="甲", element="wood", yin_yang="yang"),
        natal_wuxing_scores=WuxingScores(wood=0.4, fire=0.1, earth=0.2, metal=0.1, water=0.2),
        yin_yang_vector=YinYangVector(polarity=0.25, temperature=-0.1, density=0.2, velocity=0.2),
        certainty=Certainty(level="approx", reasons=["year_month_approx_pending_s2_solar_terms"], tz_assumed=False),
        provenance=Provenance(engine_id="fake", engine_version="0.0.1", input_hash="a" * 64, output_hash="b" * 64),
        congenital_tendency="wood_yang",
        advisory_only=advisory_only,
    )


class FakeEngine:
    engine_id = "fake-gateway-stub"
    engine_version = "0.0.1"
    contract_version = CONTRACT_VERSION

    def __init__(self) -> None:
        self.fail: Exception | None = None
        self.passed = 18
        self.advisory = True

    def _maybe_fail(self) -> None:
        if self.fail is not None:
            raise self.fail

    def capabilities(self) -> dict[str, Any]:
        self._maybe_fail()
        return {"modules": ["natal", "transit", "effective", "diagnosis", "advice"],
                "deterministic": True, "network": False, "writes": False, "enabled": True}

    def conformance(self) -> dict[str, Any]:
        return {"t04": {"passed": self.passed, "total": 18, "golden_sha256": "0" * 64},
                "determinism": True, "contract_version": CONTRACT_VERSION}

    def compute_natal_chart(self, birth: BirthInput) -> NatalChart:
        self._maybe_fail()
        birth.validate()
        return _chart(advisory_only=self.advisory)

    def compute_transit(self, natal: NatalChart, at_local_iso: str) -> TransitState:
        self._maybe_fail()
        natal.validate()
        return TransitState(
            at_local_iso=at_local_iso,
            day_pillar=PillarSlot(gan_zhi="甲戌", index0=10),
            flow={"wood": 0.5, "fire": 0.0, "earth": 0.0, "metal": 0.0, "water": 0.5},
            certainty=Certainty(level="approx", reasons=list(natal.certainty.reasons)),
            provenance=Provenance(engine_id="fake", engine_version="0.0.1"),
            advisory_only=self.advisory,
        )

    def propose_effective(self, natal: NatalChart, req: RevisionRequest) -> EffectiveChart:
        self._maybe_fail()
        natal.validate()
        req.validate()
        return EffectiveChart(natal_chart_id=natal.natal_chart_id, revision=1,
                              effective_wuxing_scores={k: 0.2 for k in ("wood", "fire", "earth", "metal", "water")},
                              advisory_only=self.advisory)

    def diagnose(self, natal: NatalChart, effective: EffectiveChart | None = None) -> WuxingDiagnosis:
        self._maybe_fail()
        return WuxingDiagnosis(labels=["dominant_wood", "weak_fire"],
                               scores={k: 0.2 for k in ("wood", "fire", "earth", "metal", "water")},
                               certainty=natal.certainty)

    def advise(self, natal: NatalChart, question: str, context: dict[str, Any] | None = None) -> list[SoftAdvice]:
        self._maybe_fail()
        return [SoftAdvice(advice_id="adv_1", text="advisory only", rank=1, tiers=["harmonize_pivot"],
                           advisory_only=self.advisory)]


def _call(app: WuxingGatewayApp, method: str, path: str, body: Any = None, token: str | None = "tok-full",
          headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], Any]:
    raw = b"" if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode("utf-8"))
    hdrs: list[tuple[bytes, bytes]] = [(b"content-type", b"application/json")]
    if token is not None:
        hdrs.append((b"authorization", f"Bearer {token}".encode("utf-8")))
    for k, v in (headers or {}).items():
        hdrs.append((k.lower().encode("latin-1"), v.encode("latin-1")))
    scope = {"type": "http", "method": method, "path": path, "query_string": b"", "headers": hdrs,
             "http_version": "1.1", "scheme": "http", "server": ("test", 80), "client": ("test", 1)}
    sent: list[dict[str, Any]] = []
    state = {"done": False}

    async def receive() -> dict[str, Any]:
        if not state["done"]:
            state["done"] = True
            return {"type": "http.request", "body": raw, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(msg: dict[str, Any]) -> None:
        sent.append(msg)

    asyncio.run(app(scope, receive, send))
    status = sent[0]["status"]
    head = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in sent[0]["headers"]}
    payload = b"".join(m.get("body", b"") for m in sent[1:])
    return status, head, json.loads(payload.decode("utf-8"))


class TestO6GatewayWuxingHttp(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = FakeEngine()
        self.app = WuxingGatewayApp(engine_factory=lambda: self.engine, token_store=dict(TOKENS),
                                    rate_limit_per_min=100)

    def test_01_capabilities_headers_and_timing(self) -> None:
        status, head, body = _call(self.app, "GET", "/v1/wuxing/capabilities")
        self.assertEqual(status, 200)
        self.assertEqual(head["x-contract-version"], CONTRACT_VERSION)
        self.assertTrue(head["x-request-id"])
        self.assertIn("total;dur=", head["server-timing"])
        self.assertIn("wuxing;dur=", head["server-timing"])
        self.assertEqual(body["engine_id"], "fake-gateway-stub")
        self.assertTrue(body["deterministic"])
        self.assertFalse(body["writes"])

    def test_02_auth_401_and_scope_403_keep_timing(self) -> None:
        status, head, body = _call(self.app, "GET", "/v1/wuxing/capabilities", token=None)
        self.assertEqual(status, 401)
        self.assertEqual(body["error"]["code"], "UNAUTHENTICATED")
        self.assertIn("total;dur=", head["server-timing"])
        self.assertEqual(head["x-contract-version"], CONTRACT_VERSION)
        self.assertNotIn("wuxing;dur=", head["server-timing"])
        status, _, body = _call(self.app, "GET", "/v1/wuxing/capabilities", token="tok-bad")
        self.assertEqual(status, 403)  # 已知令牌但无 scope
        status, _, body = _call(self.app, "POST", "/v1/wuxing/natal", {"birth_local_iso": "2024-01-01T00:30+08:00"},
                                token="tok-read")
        self.assertEqual(status, 403)
        self.assertEqual(body["error"]["code"], "FORBIDDEN")

    def test_03_contract_version_mismatch_409_and_unknown_route_404(self) -> None:
        status, _, body = _call(self.app, "GET", "/v1/wuxing/capabilities",
                                headers={"X-Contract-Version": "0.9.0"})
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "CONTRACT_VERSION_MISMATCH")
        status, _, body = _call(self.app, "GET", "/v1/wuxing/nope")
        self.assertEqual(status, 404)
        self.assertEqual(body["error"]["code"], "NOT_FOUND")

    def test_04_natal_requires_offset_and_returns_chart(self) -> None:
        status, head, body = _call(self.app, "POST", "/v1/wuxing/natal", {"birth_local_iso": "2024-01-01T00:30"})
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["code"], "WUXING_CONTRACT_ERROR")
        self.assertEqual(body["error"]["field"], "birth_local_iso")
        self.assertNotIn("wuxing;dur=", head["server-timing"])
        status, head, body = _call(self.app, "POST", "/v1/wuxing/natal",
                                   {"birth_local_iso": "2024-01-01T00:30:00+08:00", "time_zone": "Asia/Shanghai"})
        self.assertEqual(status, 200)
        self.assertTrue(body["advisory_only"])
        self.assertEqual(body["pillars"]["day"]["gan_zhi"], "甲子")
        self.assertEqual(body["certainty"]["level"], "approx")
        self.assertIn("wuxing;dur=", head["server-timing"])

    def test_05_wuxing_disabled_maps_to_503_not_422(self) -> None:
        self.engine.fail = WuxingContractError("WUXING_ENABLED=0: wuxing engine is disabled")
        status, head, body = _call(self.app, "POST", "/v1/wuxing/natal",
                                   {"birth_local_iso": "2024-01-01T00:30:00+08:00"})
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["code"], "ENGINE_UNAVAILABLE")
        self.assertIn("wuxing;dur=", head["server-timing"])

    def test_06_engine_contract_error_maps_422_with_field(self) -> None:
        self.engine.fail = WuxingContractError("BirthInput.day_boundary='noon' not in ('zi_chu', 'midnight')")
        status, _, body = _call(self.app, "POST", "/v1/wuxing/natal",
                                {"birth_local_iso": "2024-01-01T00:30:00+08:00", "day_boundary": "noon"})
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["field"], "BirthInput.day_boundary")

    def test_07_transit_normalizes_at_utc_and_echoes_local(self) -> None:
        natal = json.loads(json.dumps(_chart().__dict__, default=lambda o: o.__dict__))
        status, head, body = _call(self.app, "POST", "/v1/wuxing/transit",
                                   {"natal": natal, "at_local_iso": "2026-12-27T00:00:00+08:00"})
        self.assertEqual(status, 200)
        self.assertEqual(head["x-at-utc"], "2026-12-26T16:00:00Z")
        self.assertEqual(body["at_local_iso"], "2026-12-27T00:00:00+08:00")
        self.assertEqual(body["day_pillar"]["gan_zhi"], "甲戌")
        status, _, body = _call(self.app, "POST", "/v1/wuxing/transit",
                                {"natal": natal, "at_local_iso": "2026-12-27T00:00:00"})
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["field"], "at_local_iso")

    def test_08_propose_effective_rejects_bool_delta(self) -> None:
        natal = json.loads(json.dumps(_chart().__dict__, default=lambda o: o.__dict__))
        status, _, body = _call(self.app, "POST", "/v1/wuxing/propose-effective",
                                {"natal": natal, "request": {"reason": "t", "proposed_delta": {"water": True}}})
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["field"], "request.proposed_delta[water]")
        status, _, body = _call(self.app, "POST", "/v1/wuxing/propose-effective",
                                {"natal": natal, "request": {"reason": "t", "proposed_delta": {"water": 0.1}}})
        self.assertEqual(status, 200)
        self.assertTrue(body["advisory_only"])

    def test_09_diagnose_and_advise(self) -> None:
        natal = json.loads(json.dumps(_chart().__dict__, default=lambda o: o.__dict__))
        status, _, body = _call(self.app, "POST", "/v1/wuxing/diagnose", {"natal": natal})
        self.assertEqual(status, 200)
        self.assertEqual(body["labels"], ["dominant_wood", "weak_fire"])
        status, _, body = _call(self.app, "POST", "/v1/wuxing/advise", {"natal": natal, "question": "planning"})
        self.assertEqual(status, 200)
        self.assertIsInstance(body, list)
        self.assertTrue(body[0]["advisory_only"])
        status, _, body = _call(self.app, "POST", "/v1/wuxing/advise", {"natal": natal, "question": ""})
        self.assertEqual(status, 422)
        self.assertEqual(body["error"]["field"], "question")

    def test_10_advisory_boundary_violation_is_502(self) -> None:
        self.engine.advisory = False
        status, _, body = _call(self.app, "POST", "/v1/wuxing/natal",
                                {"birth_local_iso": "2024-01-01T00:30:00+08:00"})
        self.assertEqual(status, 502)
        self.assertEqual(body["error"]["code"], "ADVISORY_BOUNDARY_VIOLATION")
        self.assertNotIn("pillars", json.dumps(body))  # 不回传任何盘面数据
        self.assertEqual(set(body.keys()), {"error"})

    def test_11_conformance_not_green_blocks_compute(self) -> None:
        self.engine.passed = 17
        status, _, body = _call(self.app, "GET", "/v1/wuxing/conformance")
        self.assertEqual(status, 503)
        self.assertEqual(body["error"]["code"], "ENGINE_UNAVAILABLE")
        status, _, body = _call(self.app, "POST", "/v1/wuxing/natal",
                                {"birth_local_iso": "2024-01-01T00:30:00+08:00"})
        self.assertEqual(status, 503)

    def test_12_rate_limit_429_has_integer_retry_after(self) -> None:
        app = WuxingGatewayApp(engine_factory=lambda: self.engine, token_store=dict(TOKENS),
                               rate_limit_per_min=2)
        self.assertEqual(_call(app, "GET", "/v1/wuxing/capabilities")[0], 200)
        self.assertEqual(_call(app, "GET", "/v1/wuxing/capabilities")[0], 200)
        status, head, body = _call(app, "GET", "/v1/wuxing/capabilities")
        self.assertEqual(status, 429)
        self.assertEqual(body["error"]["code"], "RATE_LIMITED")
        self.assertTrue(head["retry-after"].isdigit())
        self.assertGreaterEqual(int(head["retry-after"]), 1)
        self.assertIn("total;dur=", head["server-timing"])

    def test_13_bad_json_and_oversize_body_400(self) -> None:
        status, _, body = _call(self.app, "POST", "/v1/wuxing/natal", b"{not json")
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["code"], "BAD_REQUEST")
        big = b'{"x":"' + b"a" * (64 * 1024 + 8) + b'"}'
        status, _, body = _call(self.app, "POST", "/v1/wuxing/natal", big)
        self.assertEqual(status, 400)
        self.assertEqual(body["error"]["field"], "body")

    def test_14_server_timing_two_decimals_and_wuxing_le_total(self) -> None:
        status, head, _ = _call(self.app, "POST", "/v1/wuxing/natal",
                                {"birth_local_iso": "2024-01-01T00:30:00+08:00"})
        self.assertEqual(status, 200)
        segs = dict(part.strip().split(";dur=") for part in head["server-timing"].split(","))
        for key in ("total", "wuxing"):
            self.assertRegex(segs[key], r"^\d+\.\d{2}$")
        self.assertLessEqual(float(segs["wuxing"]), float(segs["total"]))

    def test_15_gateway_file_within_500_lines(self) -> None:
        text = (ROOT / "apps" / "gateway" / "wuxing_http.py").read_text(encoding="utf-8")
        self.assertLessEqual(len(text.splitlines()), 500)

    def test_16_real_reference_engine_end_to_end(self) -> None:
        try:
            from plugins.wuxing_diagnosis.engine.reference_engine import ReferenceWuxingEngine
        except Exception as exc:  # noqa: BLE001 - 无引擎环境则跳过
            self.skipTest(f"reference engine not importable: {exc}")
        app = WuxingGatewayApp(engine_factory=ReferenceWuxingEngine, token_store=dict(TOKENS),
                               rate_limit_per_min=100)
        status, _, conf = _call(app, "GET", "/v1/wuxing/conformance")
        self.assertEqual(status, 200)
        self.assertEqual(conf["t04"]["total"], 18)
        self.assertEqual(conf["t04"]["passed"], 18)
        status, _, chart = _call(app, "POST", "/v1/wuxing/natal",
                                 {"birth_local_iso": "2024-01-01T00:30:00+08:00", "time_zone": "Asia/Shanghai"})
        self.assertEqual(status, 200)
        self.assertEqual(chart["pillars"]["day"]["gan_zhi"], "甲子")
        self.assertEqual(chart["certainty"]["level"], "approx")
        status, head, ts = _call(app, "POST", "/v1/wuxing/transit",
                                 {"natal": chart, "at_local_iso": "2026-12-27T00:00:00+08:00"})
        self.assertEqual(status, 200)
        self.assertEqual(ts["day_pillar"]["gan_zhi"], "乙亥")
        self.assertEqual(head["x-at-utc"], "2026-12-26T16:00:00Z")
        status, _, adv = _call(app, "POST", "/v1/wuxing/advise", {"natal": chart, "question": "planning"})
        self.assertEqual(status, 200)
        self.assertTrue(adv and adv[0]["advisory_only"])
        status, _, c2 = _call(app, "POST", "/v1/wuxing/natal", {"birth_local_iso": "2026-12-26T23:00:00+08:00"})
        self.assertEqual(status, 200)
        self.assertEqual(c2["pillars"]["day"]["gan_zhi"], "乙亥")
        self.assertTrue(c2["certainty"]["tz_assumed"])


if __name__ == "__main__":
    unittest.main()
