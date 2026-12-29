#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dedicated Colab GPU Dream LLM Runner (apps/gateway/colab_dream_runner.py).

Pairs Google Colab Pro GPUs (L4 24GB / A100 40GB+ / T4 16GB) with a local Ollama
OpenAI-compatible inference server so TrueMem scheduled Dream distillation runs on
dedicated GPU compute without external API disconnects or rate limits.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434/v1"
_MIB_RE = re.compile(r"(\d+(?:\.\d+)?)\s*MiB", re.IGNORECASE)
_GIB_RE = re.compile(r"(\d+(?:\.\d+)?)\s*GiB", re.IGNORECASE)


def parse_vram_gb(gpu_info: dict[str, Any] | None) -> float:
    """Parse maximum GPU VRAM in GB from detect_gpu_info() output."""
    if not isinstance(gpu_info, dict) or not gpu_info.get("available"):
        return 0.0
    max_gb = 0.0
    for line in gpu_info.get("gpus") or []:
        text = str(line)
        m_mib = _MIB_RE.search(text)
        if m_mib:
            gb = float(m_mib.group(1)) / 1024.0
            if gb > max_gb:
                max_gb = gb
            continue
        m_gib = _GIB_RE.search(text)
        if m_gib:
            gb = float(m_gib.group(1))
            if gb > max_gb:
                max_gb = gb
    return round(max_gb, 2)


def recommend_dream_model(gpu_info: dict[str, Any] | None) -> str:
    """Select the strongest open Qwen2.5 model that fits comfortably in detected VRAM."""
    override = str(os.environ.get("TRUEMEM_OLLAMA_MODEL") or "").strip()
    if override:
        return override
    vram_gb = parse_vram_gb(gpu_info)
    if vram_gb >= 38.0:
        return "qwen2.5:32b"
    if vram_gb >= 20.0:
        return "qwen2.5:14b"
    if vram_gb >= 10.0:
        return "qwen2.5:7b"
    return "qwen2.5:3b"


def ollama_chat_completion(
    messages: list[dict[str, str]],
    *,
    model: str,
    base_url: str = "",
    temperature: float = 0.2,
    max_tokens: int = 2048,
    timeout: float = 180.0,
    retries: int = 2,
) -> dict[str, Any]:
    """Call local Ollama OpenAI-compatible /v1/chat/completions endpoint."""
    endpoint = (base_url or os.environ.get("TRUEMEM_OLLAMA_URL") or DEFAULT_OLLAMA_BASE_URL).rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint = f"{endpoint}/chat/completions"

    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "temperature": float(temperature),
            "max_tokens": int(max_tokens),
            "stream": False,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    last_err = ""
    for attempt in range(max(1, int(retries) + 1)):
        req = urllib.request.Request(
            endpoint,
            data=body,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
            choices = data.get("choices") or []
            content = ""
            if choices and isinstance(choices[0], dict):
                msg = choices[0].get("message") or {}
                content = str(msg.get("content") or "")
            return {
                "ok": True,
                "model": str(data.get("model") or model),
                "content": content,
                "usage": data.get("usage") if isinstance(data.get("usage"), dict) else {},
            }
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            last_err = str(exc)
            if attempt < retries:
                time.sleep(min(2.0 * (attempt + 1), 5.0))
    return {"ok": False, "model": model, "error": f"ollama request failed: {last_err}"}


def run_dream_llm_task(payload: dict[str, Any], gpu_info: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Execute one dream_llm_chat job on the local Colab GPU Ollama server."""
    raw_messages = payload.get("messages")
    messages: list[dict[str, str]] = []
    if isinstance(raw_messages, list):
        for item in raw_messages[:32]:
            if isinstance(item, dict) and item.get("role") and item.get("content") is not None:
                messages.append({"role": str(item["role"]), "content": str(item["content"])})
    else:
        sys_prompt = str(payload.get("system_prompt") or "").strip()
        user_prompt = str(payload.get("prompt") or "").strip()
        if sys_prompt:
            messages.append({"role": "system", "content": sys_prompt})
        if user_prompt:
            messages.append({"role": "user", "content": user_prompt})

    if not messages:
        return "failed", {"error": "dream_llm_chat requires non-empty messages or prompt"}

    model = str(payload.get("model") or "").strip() or recommend_dream_model(gpu_info)
    temperature = float(payload.get("temperature", 0.2))
    max_tokens = min(int(payload.get("max_tokens", 2048)), 8192)
    res = ollama_chat_completion(
        messages,
        model=model,
        base_url=str(payload.get("ollama_url") or ""),
        temperature=temperature,
        max_tokens=max_tokens,
    )
    res["gpu"] = gpu_info
    res["vram_gb"] = parse_vram_gb(gpu_info)
    return ("done" if res.get("ok") else "failed"), res
