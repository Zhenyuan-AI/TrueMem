#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Public base URL resolver (core/public_url.py).

Eliminates hardcoded `http://127.0.0.1:8765` leaks in production links (QA SSO,
bot connection guides, release download URLs) while preserving local-dev ergonomics.
"""
from __future__ import annotations

import os
from typing import Mapping
from urllib.parse import urlparse

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]", "0.0.0.0"})


def _is_local_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").strip().lower()
    except Exception:
        return True
    return (not host) or (host in _LOCAL_HOSTS)


def _normalize_http_origin(raw: str) -> str:
    val = str(raw or "").strip().rstrip("/")
    if not val:
        return ""
    parsed = urlparse(val)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}".rstrip("/")


def resolve_public_base_url(
    explicit: str = "",
    req_headers: Mapping[str, str] | None = None,
    *,
    require_public: bool = True,
    allow_local_default: bool = False,
) -> str:
    """Resolve the canonical external origin for generated links.

    Priority:
      1. Explicit caller-provided URL (validated http/https).
      2. `TRUEMEM_PUBLIC_URL` environment variable.
      3. Request `X-Forwarded-Proto` + `X-Forwarded-Host` / `Host` headers.
      4. Local default ONLY when `require_public=False` and `allow_local_default=True`,
         or when `TRUEMEM_ALLOW_LOCALHOST_URL=1` is explicitly opted in.
    """
    cand = _normalize_http_origin(explicit)
    if not cand:
        cand = _normalize_http_origin(os.environ.get("TRUEMEM_PUBLIC_URL") or "")
    if not cand and req_headers:
        low = {str(k).lower(): str(v).strip() for k, v in req_headers.items()}
        host = (low.get("x-forwarded-host") or low.get("host") or "").split(",")[0].strip()
        proto = (low.get("x-forwarded-proto") or "https").split(",")[0].strip().lower()
        if proto not in ("http", "https"):
            proto = "https"
        if host and "\r" not in host and "\n" not in host and "/" not in host:
            cand = _normalize_http_origin(f"{proto}://{host}")

    allow_local = os.environ.get("TRUEMEM_ALLOW_LOCALHOST_URL", "").strip().lower() in ("1", "true", "yes")
    if cand:
        if require_public and _is_local_url(cand) and not allow_local:
            raise RuntimeError("TRUEMEM_PUBLIC_URL 未配置有效公网域名，拒绝回退本地回环地址")
        return cand

    if require_public and not allow_local:
        raise RuntimeError("TRUEMEM_PUBLIC_URL 未配置，拒绝回退本地回环地址")
    if allow_local_default:
        port = str(os.environ.get("TRUEMEM_UI_PORT") or "8765").strip() or "8765"
        return f"http://127.0.0.1:{port}"
    return ""
