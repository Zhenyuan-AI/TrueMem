#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Zero-MCP Pure Standard-Library HTTPS CLI Adapter for TrueMem (apps/gateway/truemem_cli.py).

Ensures that even if any third-party AI assistant platform disables custom MCP servers,
every cloud sandbox, Colab GPU session, or local CLI agent can continue full team
collaboration over standard HTTPS + Bot Bearer Token (`tm_...`).

Commands:
  python -m apps.gateway.truemem_cli --url <VAULT_URL> --token <tm_...> teams
  python -m apps.gateway.truemem_cli --url <VAULT_URL> --token <tm_...> dispatch-plan
  python -m apps.gateway.truemem_cli --url <VAULT_URL> --token <tm_...> mcp-call --tool archive_get_my_work
  python -m apps.gateway.truemem_cli --url <VAULT_URL> --token <tm_...> relay-probe --worker-id bot-01
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from typing import Any


def call_http_json(
    url: str,
    token: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Perform an authenticated JSON HTTP request using bare tm_ or Bearer token."""
    tok = str(token or "").strip()
    auth_val = tok if tok.lower().startswith("bearer ") else f"Bearer {tok}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method.upper(),
        headers={
            "Authorization": auth_val,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def call_mcp_tool_over_http(
    base_url: str,
    token: str,
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    mcp_endpoint: str = "/mcp",
) -> dict[str, Any]:
    """Invoke any of the 29 TrueMem tools over plain HTTPS JSON-RPC without an MCP host."""
    url = base_url.rstrip("/") + mcp_endpoint
    rpc_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments or {}},
    }
    return call_http_json(url, token, method="POST", payload=rpc_body)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="TrueMem Zero-MCP Standard HTTPS CLI")
    ap.add_argument("--url", default=os.environ.get("TRUEMEM_URL", "http://127.0.0.1:8765"))
    ap.add_argument("--mcp-url", default=os.environ.get("TRUEMEM_MCP_URL", ""))
    ap.add_argument("--token", default=os.environ.get("TRUEMEM_TOKEN", ""))
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("teams", help="List Team Squads and Bot display names (/v1/teams)")
    sub.add_parser("dispatch-plan", help="Fetch implicit WuXing ticket matching plan (/v1/ecology/dispatch-plan)")

    p_mcp = sub.add_parser("mcp-call", help="Call any TrueMem tool via plain HTTPS JSON-RPC (no MCP client needed)")
    p_mcp.add_argument("--tool", required=True, help="Tool name, e.g. archive_get_my_work")
    p_mcp.add_argument("--args", default="{}", help="JSON arguments string")

    p_rel = sub.add_parser("relay-probe", help="Register worker on /v1/relay/workers/register")
    p_rel.add_argument("--worker-id", default="cli-worker-01")
    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    ns = ap.parse_args(argv)
    if not ns.token:
        print("Error: --token or TRUEMEM_TOKEN is required", file=sys.stderr)
        return 2
    base = ns.url.rstrip("/")
    if ns.cmd == "teams":
        out = call_http_json(f"{base}/v1/teams", ns.token)
    elif ns.cmd == "dispatch-plan":
        out = call_http_json(f"{base}/v1/ecology/dispatch-plan", ns.token)
    elif ns.cmd == "mcp-call":
        mcp_base = (ns.mcp_url or base).rstrip("/")
        ep = "" if mcp_base.endswith("/mcp") else "/mcp"
        out = call_mcp_tool_over_http(mcp_base, ns.token, ns.tool, json.loads(ns.args or "{}"), mcp_endpoint=ep)
    elif ns.cmd == "relay-probe":
        out = call_http_json(
            f"{base}/v1/relay/workers/register",
            ns.token,
            method="POST",
            payload={"worker_id": ns.worker_id, "organ": "CLI", "capabilities": ["cli_exec"], "mode": "sse"},
        )
    else:
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
