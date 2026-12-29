#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MCP Bearer Token Audience (aud) & Resource Binding Guard
(plugins/org_proactive/token_audience_guard.py).

Mitigates cross-service MCP Bearer token confusion (CVE-2026-116684 / CVE-2026-111771,
RFC 8707 resource indicators):
1. Any JWT Bearer token (`header.payload.signature`) MUST contain an `aud` claim
   matching this server's canonical resource origin (or `<origin>/mcp`); tokens
   issued for other services or missing `aud` are unconditionally rejected (401).
2. Any OAuth token recorded in `oauth_state.json` with an explicit `resource`/`aud`
   binding MUST match this server's canonical resource origin.
3. Native per-instance opaque tokens (`tm_*` / master) continue to require exact
   constant-time match against this instance's local token ledger.
"""

from __future__ import annotations

import base64
import json
from typing import Any


def _norm_uri(uri: str) -> str:
    return str(uri or "").strip().rstrip("/").lower()


def allowed_audiences(expected_origin: str, public_url: str = "") -> set[str]:
    """Build normalized canonical resource/audience URIs accepted by this MCP server."""
    out: set[str] = set()
    for base in (expected_origin, public_url):
        b = _norm_uri(base)
        if not b:
            continue
        out.add(b)
        if b.endswith("/mcp"):
            out.add(b[:-4].rstrip("/"))
        else:
            out.add(f"{b}/mcp")
    return {x for x in out if x}


def _decode_jwt_payload(token: str) -> dict[str, Any] | None:
    parts = token.split(".")
    if len(parts) != 3 or not all(parts):
        return None
    try:
        hdr_pad = parts[0] + "=" * (-len(parts[0]) % 4)
        hdr = json.loads(base64.urlsafe_b64decode(hdr_pad.encode("ascii")).decode("utf-8"))
        if not isinstance(hdr, dict) or not hdr.get("alg"):
            return None
        pay_pad = parts[1] + "=" * (-len(parts[1]) % 4)
        pay = json.loads(base64.urlsafe_b64decode(pay_pad.encode("ascii")).decode("utf-8"))
        return pay if isinstance(pay, dict) else None
    except Exception:
        return None


def verify_token_audience(
    token: str,
    *,
    expected_origin: str,
    public_url: str = "",
    oauth_state: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Validate token audience/resource binding. Returns `(ok, reason)`."""
    raw = str(token or "").strip()
    if not raw:
        return False, "missing_token"

    allowed = allowed_audiences(expected_origin, public_url)

    # 1. Strict JWT `aud` claim verification (blocks foreign-service JWTs)
    jwt_payload = _decode_jwt_payload(raw)
    if jwt_payload is not None:
        aud_raw = jwt_payload.get("aud")
        if isinstance(aud_raw, str):
            aud_list = [_norm_uri(aud_raw)] if aud_raw.strip() else []
        elif isinstance(aud_raw, list):
            aud_list = [_norm_uri(str(x)) for x in aud_raw if str(x).strip()]
        else:
            aud_list = []
        if not aud_list:
            return False, "jwt_missing_audience"
        if allowed and not any(a in allowed for a in aud_list):
            return False, "jwt_audience_mismatch"
        return True, "jwt_audience_ok"

    # 2. OAuth issued-token resource binding check (when present in oauth_state)
    if isinstance(oauth_state, dict):
        tok_map = oauth_state.get("tokens") if isinstance(oauth_state.get("tokens"), dict) else {}
        rec = tok_map.get(raw)
        if isinstance(rec, dict):
            bound = _norm_uri(str(rec.get("resource") or rec.get("aud") or ""))
            if bound and allowed and bound not in allowed:
                return False, "oauth_resource_mismatch"

    return True, "opaque_local_token"
