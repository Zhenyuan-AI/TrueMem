#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O6 apps/gateway 五行 HTTP 接口最小实现（契约 v0.2 · 纯 ASGI 3.0 · 零第三方依赖）。

路由（/v1/wuxing/*）：
- GET  capabilities / conformance                              （scope: wuxing:read）
- POST natal / transit / propose-effective / diagnose / advise （scope: wuxing:compute）

响应头：X-Contract-Version、Server-Timing（total 必有；进入引擎才带 wuxing）、X-Request-Id；
transit 另带 X-At-Utc（网关把带偏移的 at_local_iso 归一化为 UTC 瞬时；引擎仍收本地串以保证日历正确）。
错误信封：{"error": {"code", "message", "field"?, "request_id"}}。
硬边界：advisory_only !== True → 502；X-Contract-Version 不符 → 409；无偏移时间 → 422；
限流 60 req/min/令牌、并发 4 → 429 且必带 Retry-After；引擎未加载或 conformance 不绿 → 503。
"""

from __future__ import annotations

import importlib
import json
import math
import os
import time
import uuid
from datetime import timezone
from typing import Any, Callable

from apps.gateway.wuxing_payload import (
    as_dict,
    effective_from_dict,
    json_body,
    natal_from_dict,
    reject_bool_numbers,
    require_advisory,
    require_offset,
)
from core.contracts.wuxing import (
    CONTRACT_VERSION,
    BirthInput,
    RevisionRequest,
    WuxingContractError,
)

MAX_BODY_BYTES = 64 * 1024
RATE_LIMIT_PER_MIN = 60
MAX_CONCURRENCY = 4
SCOPE_READ = "wuxing:read"
SCOPE_COMPUTE = "wuxing:compute"
DEFAULT_ENGINE_SPEC = "plugins.wuxing_diagnosis.engine.reference_engine:ReferenceWuxingEngine"

_ROUTES: dict[tuple[str, str], tuple[str, str]] = {
    ("GET", "/v1/wuxing/capabilities"): (SCOPE_READ, "capabilities"),
    ("GET", "/v1/wuxing/conformance"): (SCOPE_READ, "conformance"),
    ("POST", "/v1/wuxing/natal"): (SCOPE_COMPUTE, "natal"),
    ("POST", "/v1/wuxing/transit"): (SCOPE_COMPUTE, "transit"),
    ("POST", "/v1/wuxing/propose-effective"): (SCOPE_COMPUTE, "propose_effective"),
    ("POST", "/v1/wuxing/diagnose"): (SCOPE_COMPUTE, "diagnose"),
    ("POST", "/v1/wuxing/advise"): (SCOPE_COMPUTE, "advise"),
}


class GatewayError(Exception):
    """网关层错误：status/code/message/field 与契约 v0.2 §4 对齐。"""

    def __init__(self, status: int, code: str, message: str, field: str | None = None,
                 headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.field = field
        self.extra_headers = dict(headers or {})
        self.wuxing_ms: float | None = None


def load_token_store_from_env() -> dict[str, list[str]]:
    """TRUEMEM_GATEWAY_TOKENS = JSON {"<token>": ["wuxing:read", ...]}；仅部署侧注入，代码不落明文。"""
    raw = str(os.environ.get("TRUEMEM_GATEWAY_TOKENS", "") or "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): [str(s) for s in (v or [])] for k, v in data.items()}


def default_engine_factory() -> Any:
    spec = str(os.environ.get("TRUEMEM_WUXING_ENGINE", DEFAULT_ENGINE_SPEC) or DEFAULT_ENGINE_SPEC)
    mod_name, _, attr = spec.partition(":")
    try:
        module = importlib.import_module(mod_name)
        return getattr(module, attr)()
    except Exception as exc:  # noqa: BLE001 - 统一 fail-closed 为 503
        raise GatewayError(503, "ENGINE_UNAVAILABLE", f"wuxing engine load failed: {type(exc).__name__}") from exc


class WuxingGatewayApp:
    """纯 ASGI 3.0 应用：uvicorn apps.gateway.wuxing_http:app 可直接起服务。"""

    def __init__(self, engine_factory: Callable[[], Any] | None = None,
                 token_store: dict[str, list[str]] | None = None,
                 rate_limit_per_min: int = RATE_LIMIT_PER_MIN,
                 max_concurrency: int = MAX_CONCURRENCY,
                 clock: Callable[[], float] = time.perf_counter,
                 wall: Callable[[], float] = time.time) -> None:
        self._engine_factory = engine_factory or default_engine_factory
        self._token_store = token_store
        self._rate_limit = int(rate_limit_per_min)
        self._max_conc = int(max_concurrency)
        self._clock = clock
        self._wall = wall
        self._engine: Any = None
        self._conformance: dict[str, Any] | None = None
        self._windows: dict[str, list[float]] = {}
        self._inflight: dict[str, int] = {}

    # ---- 基础设施 ----
    def _tokens(self) -> dict[str, list[str]]:
        if self._token_store is None:
            self._token_store = load_token_store_from_env()
        return self._token_store

    def _get_engine(self) -> Any:
        if self._engine is None:
            self._engine = self._engine_factory()
        return self._engine

    def _require_conformant(self, engine: Any) -> None:
        if self._conformance is None:
            try:
                conf = engine.conformance()
            except Exception as exc:  # noqa: BLE001
                raise GatewayError(503, "ENGINE_UNAVAILABLE",
                                   f"conformance call failed: {type(exc).__name__}") from exc
            t04 = (conf or {}).get("t04") or {}
            ok = bool(t04.get("total")) and t04.get("passed") == t04.get("total")
            self._conformance = {"ok": ok, "value": conf}
        if not self._conformance["ok"]:
            raise GatewayError(503, "ENGINE_UNAVAILABLE", "conformance not green")

    def _auth(self, headers: dict[str, str], scope_needed: str) -> str:
        raw = headers.get("authorization", "")
        if not raw.lower().startswith("bearer "):
            raise GatewayError(401, "UNAUTHENTICATED", "missing Authorization: Bearer <token>")
        token = raw[7:].strip()
        scopes = self._tokens().get(token) if token else None
        if scopes is None:
            raise GatewayError(401, "UNAUTHENTICATED", "unknown access token")
        if scope_needed not in scopes and "*" not in scopes:
            raise GatewayError(403, "FORBIDDEN", f"token lacks scope {scope_needed}")
        return token

    def _check_rate(self, token: str) -> None:
        now = self._wall()
        win = [t for t in self._windows.get(token, []) if now - t < 60.0]
        if len(win) >= self._rate_limit:
            retry = max(1, int(math.ceil(60.0 - (now - win[0]))))
            self._windows[token] = win
            raise GatewayError(429, "RATE_LIMITED", "rate limit exceeded",
                               headers={"Retry-After": str(retry)})
        win.append(now)
        self._windows[token] = win
        if self._inflight.get(token, 0) >= self._max_conc:
            raise GatewayError(429, "RATE_LIMITED", "too many concurrent requests", headers={"Retry-After": "1"})
        self._inflight[token] = self._inflight.get(token, 0) + 1

    def _run_engine(self, fn: Callable[..., Any], *args: Any) -> tuple[Any, float]:
        t0 = self._clock()
        try:
            result = fn(*args)
        except WuxingContractError as exc:
            raise self._contract_error(str(exc), (self._clock() - t0) * 1000.0) from exc
        except GatewayError:
            raise
        except Exception as exc:  # noqa: BLE001 - 引擎异常统一 fail-closed
            err = GatewayError(503, "ENGINE_UNAVAILABLE", f"engine error: {type(exc).__name__}")
            err.wuxing_ms = (self._clock() - t0) * 1000.0
            raise err from exc
        return result, (self._clock() - t0) * 1000.0

    @staticmethod
    def _contract_error(message: str, elapsed_ms: float | None = None) -> GatewayError:
        if message.startswith("WUXING_ENABLED"):
            err = GatewayError(503, "ENGINE_UNAVAILABLE", "wuxing engine disabled (WUXING_ENABLED=0)")
        else:
            head = message.split(" ", 1)[0].split("=", 1)[0]
            field = head if ("." in head or "[" in head) else None
            err = GatewayError(422, "WUXING_CONTRACT_ERROR", message, field=field)
        err.wuxing_ms = elapsed_ms
        return err

    # ---- 端点 ----
    def _dispatch(self, name: str, data: dict[str, Any] | None) -> tuple[Any, dict[str, str], float | None]:
        if name == "capabilities":
            engine = self._get_engine()
            caps, ms = self._run_engine(engine.capabilities)
            out = {"engine_id": getattr(engine, "engine_id", ""),
                   "engine_version": getattr(engine, "engine_version", ""),
                   "contract_version": getattr(engine, "contract_version", CONTRACT_VERSION)}
            out.update(caps or {})
            return out, {}, ms
        if name == "conformance":
            engine = self._get_engine()
            conf, ms = self._run_engine(engine.conformance)
            t04 = (conf or {}).get("t04") or {}
            if not t04.get("total") or t04.get("passed") != t04.get("total"):
                raise GatewayError(503, "ENGINE_UNAVAILABLE", "conformance not green")
            self._conformance = {"ok": True, "value": conf}
            return conf, {}, ms

        payload = data or {}
        engine = self._get_engine()

        if name == "natal":
            require_offset(payload.get("birth_local_iso"), "birth_local_iso", GatewayError)
            if "modules" in payload and not isinstance(payload["modules"], list):
                raise GatewayError(422, "WUXING_CONTRACT_ERROR", "modules must be a list", field="modules")
            kwargs = {k: payload[k] for k in ("birth_local_iso", "time_zone", "longitude", "gender",
                                              "day_boundary", "modules") if k in payload}
            try:
                birth = BirthInput(**kwargs)
            except TypeError as exc:
                raise GatewayError(422, "WUXING_CONTRACT_ERROR", f"BirthInput: {exc}", field="BirthInput") from exc
            self._require_conformant(engine)
            chart, ms = self._run_engine(engine.compute_natal_chart, birth)
            require_advisory(chart, GatewayError)
            return as_dict(chart), {}, ms

        if name == "transit":
            at_local = payload.get("at_local_iso")
            dt = require_offset(at_local, "at_local_iso", GatewayError)
            natal = natal_from_dict(payload.get("natal"), GatewayError)
            self._require_conformant(engine)
            ts, ms = self._run_engine(engine.compute_transit, natal, str(at_local).strip())
            require_advisory(ts, GatewayError)
            at_utc = dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return as_dict(ts), {"X-At-Utc": at_utc}, ms

        if name == "propose_effective":
            natal = natal_from_dict(payload.get("natal"), GatewayError)
            req = payload.get("request")
            if not isinstance(req, dict):
                raise GatewayError(422, "WUXING_CONTRACT_ERROR", "request must be a RevisionRequest object",
                                   field="request")
            delta = req.get("proposed_delta") or {}
            reject_bool_numbers(delta, "request.proposed_delta", GatewayError)
            if not isinstance(delta, dict):
                raise GatewayError(422, "WUXING_CONTRACT_ERROR", "proposed_delta must be an object",
                                   field="request.proposed_delta")
            revision = RevisionRequest(reason=str(req.get("reason", "")), proposed_delta=dict(delta))
            self._require_conformant(engine)
            eff, ms = self._run_engine(engine.propose_effective, natal, revision)
            require_advisory(eff, GatewayError)
            return as_dict(eff), {}, ms

        if name == "diagnose":
            natal = natal_from_dict(payload.get("natal"), GatewayError)
            effective = None
            if payload.get("effective") is not None:
                effective = effective_from_dict(payload.get("effective"), GatewayError)
                require_advisory(effective, GatewayError)
            self._require_conformant(engine)
            diag, ms = self._run_engine(engine.diagnose, natal, effective)
            return as_dict(diag), {}, ms

        if name == "advise":
            natal = natal_from_dict(payload.get("natal"), GatewayError)
            question = payload.get("question")
            if not isinstance(question, str) or not question.strip():
                raise GatewayError(422, "WUXING_CONTRACT_ERROR", "question must be a non-empty string",
                                   field="question")
            context = payload.get("context")
            if context is not None and not isinstance(context, dict):
                raise GatewayError(422, "WUXING_CONTRACT_ERROR", "context must be an object", field="context")
            self._require_conformant(engine)
            items, ms = self._run_engine(engine.advise, natal, question, context)
            items = list(items or [])
            require_advisory(items, GatewayError)
            return [as_dict(x) for x in items], {}, ms

        raise GatewayError(404, "NOT_FOUND", f"unknown endpoint {name}")

    # ---- ASGI ----
    async def _lifespan(self, receive: Callable[[], Any], send: Callable[[dict], Any]) -> None:
        while True:
            msg = await receive()
            if msg["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif msg["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return

    async def _read_body(self, receive: Callable[[], Any]) -> bytes:
        chunks: list[bytes] = []
        total = 0
        while True:
            msg = await receive()
            if msg["type"] != "http.request":
                continue
            chunk = msg.get("body", b"") or b""
            total += len(chunk)
            if total > MAX_BODY_BYTES:
                raise GatewayError(400, "BAD_REQUEST", f"request body exceeds {MAX_BODY_BYTES} bytes", field="body")
            chunks.append(chunk)
            if not msg.get("more_body"):
                break
        return b"".join(chunks)

    async def __call__(self, scope: dict[str, Any], receive: Callable[[], Any],
                       send: Callable[[dict], Any]) -> None:
        if scope.get("type") == "lifespan":
            await self._lifespan(receive, send)
            return
        if scope.get("type") != "http":
            return

        t_start = self._clock()
        req_id = uuid.uuid4().hex[:16]
        in_headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "/")).rstrip("/") or "/"
        token: str | None = None
        counted = False
        wuxing_ms: float | None = None
        status = 200
        payload: Any = None
        extra: dict[str, str] = {}

        try:
            asked = (in_headers.get("x-contract-version") or "").strip()
            if asked and asked != CONTRACT_VERSION:
                raise GatewayError(409, "CONTRACT_VERSION_MISMATCH",
                                   f"client contract {asked} != gateway {CONTRACT_VERSION}")
            route = _ROUTES.get((method, path))
            if route is None:
                raise GatewayError(404, "NOT_FOUND", f"no route for {method} {path}")
            scope_needed, name = route
            token = self._auth(in_headers, scope_needed)
            self._check_rate(token)
            counted = True
            data = json_body(await self._read_body(receive), GatewayError) if method == "POST" else None
            payload, extra, wuxing_ms = self._dispatch(name, data)
        except GatewayError as err:
            status = err.status
            extra = dict(err.extra_headers)
            if err.wuxing_ms is not None:
                wuxing_ms = err.wuxing_ms
            body: dict[str, Any] = {"error": {"code": err.code, "message": err.message, "request_id": req_id}}
            if err.field:
                body["error"]["field"] = err.field
            payload = body
        except Exception as exc:  # noqa: BLE001 - 兜底不透传堆栈
            status = 500
            payload = {"error": {"code": "INTERNAL_ERROR", "message": type(exc).__name__, "request_id": req_id}}
        finally:
            if counted and token:
                self._inflight[token] = max(0, self._inflight.get(token, 1) - 1)

        total_ms = max(0.0, (self._clock() - t_start) * 1000.0)
        segments = [f"total;dur={total_ms:.2f}"]
        if wuxing_ms is not None:
            segments.append(f"wuxing;dur={min(max(0.0, wuxing_ms), total_ms):.2f}")
        out_headers = {
            "content-type": "application/json; charset=utf-8",
            "x-contract-version": CONTRACT_VERSION,
            "x-request-id": req_id,
            "server-timing": ", ".join(segments),
            "cache-control": "no-store",
        }
        for k, v in extra.items():
            out_headers[k.lower()] = v
        await send({"type": "http.response.start", "status": status,
                    "headers": [(k.encode("latin-1"), v.encode("latin-1")) for k, v in out_headers.items()]})
        await send({"type": "http.response.body",
                    "body": json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")})


def create_app(**kwargs: Any) -> WuxingGatewayApp:
    return WuxingGatewayApp(**kwargs)


app = WuxingGatewayApp()
