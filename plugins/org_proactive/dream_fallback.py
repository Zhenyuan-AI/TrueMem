#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OpenRouter Live Self-Healing Fallback & Dream Bus Receipt Helper
(plugins/org_proactive/dream_fallback.py).

Keeps legacy `scripts/dream_agent.py` strictly under its ORCA [R-000] line ratchet
while providing:
1. Resilient HTTP 429/502/503/404 model fallback combining curated defaults with
   live discovery from `GET https://openrouter.ai/api/v1/models` (10-min TTL cache),
   so OpenRouter `:free` slug rotations never silently break nightly dreams;
2. Non-waking bus receipt emission (`emit_dream_commit_bus_receipt`) that attaches
   a verifiable `bus_event_id` to dream output & `handoff_cards.json`.
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

OPENROUTER_FREE_FALLBACK_CHAIN: tuple[str, ...] = (
    "openrouter/free",
    "z-ai/glm-5.3:free",
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "prime-intellect/intellect-4:free",
    "google/gemma-3-27b-it:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "qwen/qwen-2.5-72b-instruct:free",
    "deepseek/deepseek-r1-0528:free",
)

_RETRYABLE_HTTP_CODES = ("HTTP 404", "HTTP 429", "HTTP 502", "HTTP 503", "HTTP 400")
_LIVE_CACHE: dict[str, Any] = {"ts": 0.0, "models": []}
_LIVE_TTL_SEC = 600.0
_CST = dt.timezone(dt.timedelta(hours=8))


def discover_live_openrouter_free_models(
    *,
    timeout_sec: float = 10.0,
    prefer_tools: bool = True,
    max_models: int = 8,
) -> list[str]:
    """Query OpenRouter public `/api/v1/models` for currently active `:free` models (cached 10m)."""
    now = time.time()
    if _LIVE_CACHE["models"] and (now - float(_LIVE_CACHE["ts"])) < _LIVE_TTL_SEC:
        return list(_LIVE_CACHE["models"])[:max_models]
    try:
        req = urllib.request.Request(
            "https://openrouter.ai/api/v1/models",
            headers={"User-Agent": "TrueMem-DreamFallback/7.0"},
        )
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            rows = json.loads(resp.read().decode("utf-8")).get("data") or []
    except Exception:
        return []

    tool_free: list[str] = []
    other_free: list[str] = []
    for m in rows:
        if not isinstance(m, dict):
            continue
        mid = str(m.get("id") or "").strip()
        if not mid.endswith(":free") or mid.startswith("~"):
            continue
        params = m.get("supported_parameters") or []
        if "tools" in params:
            tool_free.append(mid)
        else:
            other_free.append(mid)

    picked = (tool_free + other_free) if prefer_tools else (other_free + tool_free)
    if picked:
        _LIVE_CACHE["ts"] = now
        _LIVE_CACHE["models"] = picked[:16]
    return picked[:max_models]


def openrouter_fallback_models(
    url: str,
    current_model: str,
    error_text: str,
    *,
    live_discovery: bool = True,
) -> list[str]:
    """Return ordered fallback OpenRouter models when a free/router model fails with 429/404/502/503."""
    if "openrouter.ai" not in str(url or "").lower():
        return []
    cur = str(current_model or "").strip()
    if not (cur == "openrouter/free" or cur.endswith(":free")):
        return []
    err_s = str(error_text or "")
    if not any(code in err_s for code in _RETRYABLE_HTTP_CODES):
        return []

    ordered: list[str] = []
    if live_discovery:
        for m in discover_live_openrouter_free_models():
            if m != cur and m not in ordered:
                ordered.append(m)
    for m in OPENROUTER_FREE_FALLBACK_CHAIN:
        if m != cur and m not in ordered:
            ordered.append(m)
    return ordered


def post_with_openrouter_fallback(
    post_fn: Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]],
    *,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    current_model: str,
) -> dict[str, Any]:
    """Execute OpenAI-compatible POST with live-discovered OpenRouter free-tier fallback chain."""
    try:
        return post_fn(url, headers, payload)
    except RuntimeError as first_exc:
        candidates = openrouter_fallback_models(url, current_model, str(first_exc))
        if not candidates:
            raise
        last_exc: RuntimeError = first_exc
        for fb_model in candidates:
            fb_payload = dict(payload)
            fb_payload["model"] = fb_model
            try:
                return post_fn(url, headers, fb_payload)
            except RuntimeError as exc:
                last_exc = exc
        raise last_exc


def emit_dream_commit_bus_receipt(
    ops_dir: Path,
    *,
    episode_id: str,
    model: str,
    summary: str,
    rules_count: int = 0,
) -> str:
    """Emit a non-waking bus receipt after a successful dream commit and link it into handoff_cards.json."""
    ops = Path(ops_dir)
    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))
    ev_id = ""
    try:
        import agent_bus as abus  # type: ignore

        toks_p = ops / "agent_tokens.json"
        known = list(json.loads(toks_p.read_text(encoding="utf-8")).keys()) if toks_p.is_file() else None
        res = abus.send_bus_event(
            ops,
            sender="owner",
            to=["coordinator"],
            intent="notify",
            topic=f"[夜间做梦完成] {episode_id} ({rules_count} 条热规则)",
            message=f"做梦巩固已成功落盘并保留历史热规则（model={model}，episode={episode_id}）：{str(summary or '')[:240]}",
            known_members=known,
            fire_webhooks=False,
        )
        ev_id = str((res.get("event") or {}).get("event_id") or res.get("event_id") or "")
    except Exception:
        ev_id = ""

    if ev_id:
        cards_p = ops / "engine" / "handoff_cards.json"
        try:
            cards_p.parent.mkdir(parents=True, exist_ok=True)
            data = json.loads(cards_p.read_text(encoding="utf-8")) if cards_p.is_file() else {"cards": []}
            cards = data.get("cards") if isinstance(data, dict) and isinstance(data.get("cards"), list) else []
            now_s = dt.datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S")
            cards.insert(
                0,
                {
                    "card_id": f"dream_receipt_{episode_id}",
                    "domain": "dream_consolidation",
                    "title": f"夜间做梦巩固回执 ({episode_id})",
                    "summary": str(summary or "已完成增量做梦并更新热规则")[:280],
                    "status": "adopted",
                    "bus_event_id": ev_id,
                    "created_at": now_s,
                    "updated_at": now_s,
                },
            )
            cards_p.write_text(json.dumps({"cards": cards[:120]}, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
    return ev_id
