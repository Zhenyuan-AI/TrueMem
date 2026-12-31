#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OpenRouter / Multi-Profile Fallback Helper for Nightly Dream Agent
(plugins/org_proactive/dream_fallback.py).

Keeps legacy `scripts/dream_agent.py` strictly under its ORCA [R-000] line ratchet
while providing resilient HTTP 429/502/503/404 model fallback for OpenRouter free models.
"""

from __future__ import annotations

from typing import Any, Callable

OPENROUTER_FREE_FALLBACK_CHAIN: tuple[str, ...] = (
    "openrouter/free",
    "google/gemma-3-27b-it:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "qwen/qwen-2.5-72b-instruct:free",
    "deepseek/deepseek-r1-0528:free",
)

_RETRYABLE_HTTP_CODES = ("HTTP 404", "HTTP 429", "HTTP 502", "HTTP 503")


def openrouter_fallback_models(url: str, current_model: str, error_text: str) -> list[str]:
    """Return ordered fallback OpenRouter models when a free/router model fails with 429/404/502/503."""
    if "openrouter.ai" not in str(url or "").lower():
        return []
    cur = str(current_model or "").strip()
    if not (cur == "openrouter/free" or cur.endswith(":free")):
        return []
    err_s = str(error_text or "")
    if not any(code in err_s for code in _RETRYABLE_HTTP_CODES):
        return []
    return [m for m in OPENROUTER_FREE_FALLBACK_CHAIN if m != cur]


def post_with_openrouter_fallback(
    post_fn: Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]],
    *,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    current_model: str,
) -> dict[str, Any]:
    """Execute OpenAI-compatible POST with transparent OpenRouter free-tier fallback chain."""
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
