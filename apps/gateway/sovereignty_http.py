#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Owner-Only Data Sovereignty HTTP Gateway (apps/gateway/sovereignty_http.py).

Production ASGI gateway wiring `plugins.memory_chain.data_sovereignty`:
- GET  /v1/sovereignty/export-manifest  (owner-only cryptographic integrity manifest)
- POST /v1/sovereignty/true-delete      (owner-only 2-step challenge / execute true delete)

Strictly fail-closed: rejects anonymous, worker, coordinator, and qa_sandbox roles with 403
using authenticated gateway role (`x-truemem-role == "owner"`), never trusting user-supplied actor strings.
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

from plugins.memory_chain.data_sovereignty import (
    build_sovereign_export_manifest,
    execute_owner_true_delete,
    issue_true_delete_challenge,
)
from plugins.memory_chain.team_session_sync import sync_agent_sessions_incremental


def _hget(scope: dict[str, Any], name: bytes) -> str:
    low = name.lower()
    for k, v in scope.get("headers") or ():
        if k.lower() == low:
            return v.decode("utf-8", errors="ignore").strip()
    return ""


async def _read_body(receive: Any) -> bytes:
    chunks: list[bytes] = []
    while True:
        msg = await receive()
        if msg.get("body"):
            chunks.append(msg["body"])
        if not msg.get("more_body"):
            break
    return b"".join(chunks)


async def _send_json(send: Any, status: int, obj: Any) -> None:
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(body)).encode("ascii")),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body, "more_body": False})


class SovereigntyGatewayApp:
    def __init__(self, ops_dir: Path, *, internal_token: str) -> None:
        self.ops_dir = Path(ops_dir)
        self.root_dir = self.ops_dir.parent
        self.db_path = self.root_dir / "knowledge" / "lossless_archive.db"
        self.workspaces_dir = self.root_dir / "workspaces"
        self.internal_token = str(internal_token or "")

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            return
        auth_h = _hget(scope, b"authorization")
        tok = auth_h[7:].strip() if auth_h.lower().startswith("bearer ") else _hget(scope, b"x-truemem-internal-token")
        if not self.internal_token or not tok or not secrets.compare_digest(tok, self.internal_token):
            await _send_json(send, 401, {"ok": False, "error": "unauthorized"})
            return
        role = _hget(scope, b"x-truemem-role").lower()
        if role != "owner":
            await _send_json(send, 403, {"ok": False, "error": "owner role required for data sovereignty operations"})
            return

        method = str(scope.get("method") or "GET").upper()
        path = str(scope.get("path") or "").rstrip("/")

        if method == "GET" and path == "/v1/sovereignty/export-manifest":
            mf = build_sovereign_export_manifest(self.db_path, self.ops_dir, self.workspaces_dir)
            await _send_json(send, 200, {"ok": True, "manifest": mf})
            return

        if method == "POST" and path == "/v1/sovereignty/team-sync":
            raw = await _read_body(receive)
            try:
                req = json.loads(raw.decode("utf-8") or "{}")
                res = sync_agent_sessions_incremental(
                    self.db_path,
                    self.ops_dir,
                    agent=str(req.get("agent") or "owner"),
                    sessions=req.get("sessions") if isinstance(req.get("sessions"), list) else [],
                )
                await _send_json(send, 200, res)
            except Exception as exc:
                await _send_json(send, 400, {"ok": False, "error": str(exc)})
            return

        if method == "POST" and path == "/v1/sovereignty/true-delete":
            raw = await _read_body(receive)
            try:
                req = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                await _send_json(send, 400, {"ok": False, "error": "invalid json"})
                return
            action = str(req.get("action") or "challenge").strip().lower()
            sid = str(req.get("session_id") or "").strip()
            try:
                if action == "challenge":
                    res = issue_true_delete_challenge(
                        self.ops_dir,
                        session_id=sid,
                        actor="owner",
                        ttl_seconds=int(req.get("ttl_seconds") or 300),
                    )
                elif action == "execute":
                    res = execute_owner_true_delete(
                        self.db_path,
                        self.ops_dir,
                        session_id=sid,
                        actor="owner",
                        confirmation_token=str(req.get("confirmation_token") or ""),
                        reason=str(req.get("reason") or ""),
                    )
                else:
                    await _send_json(send, 400, {"ok": False, "error": f"unknown action: {action}"})
                    return
                await _send_json(send, 200, res)
            except PermissionError as exc:
                await _send_json(send, 403, {"ok": False, "error": str(exc)})
            except ValueError as exc:
                await _send_json(send, 400, {"ok": False, "error": str(exc)})
            return

        await _send_json(send, 404, {"ok": False, "error": "not found"})
