#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Organization Governance & Tripartite Autonomy HTTP Gateway
(apps/gateway/org_governance_http.py).

Production ASGI endpoints wiring `plugins.org_proactive.tripartite_governance`
and `plugins.org_proactive.audit_closure_gates`:
- GET  /v1/org/governance          (live org_mode, backlog pressure, recent decisions, 4 L2 walls)
- POST /v1/org/mode                (owner/coordinator mode toggle: normal | backlog_drain | auto_mode)
- POST /v1/org/governance/propose  (executive autonomous decision proposal grounded in owner memory)
- POST /v1/org/governance/vote     (judicial independent ratify / veto)
- POST /v1/org/governance/veto     (owner-only 1-click Post-hoc Veto)
"""

from __future__ import annotations

import json
import secrets
from pathlib import Path
from typing import Any

from plugins.org_proactive.audit_closure_gates import rebalance_overloaded_reviews
from plugins.org_proactive.ticket_lifecycle_engine import (
    scan_stale_blocked_tickets,
    split_compound_ticket,
    summarize_owner_attention,
    supersede_stale_release_tests,
)
from plugins.org_proactive.tripartite_governance import (
    evaluate_and_get_org_mode,
    list_recent_decisions,
    owner_post_hoc_veto,
    propose_autonomous_decision,
    ratify_or_veto_decision,
    set_org_mode,
)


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


class OrgGovernanceGatewayApp:
    def __init__(self, ops_dir: Path, *, internal_token: str) -> None:
        self.ops_dir = Path(ops_dir)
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
        actor = _hget(scope, b"x-truemem-actor") or role or "unknown"
        if role == "anonymous" or not role:
            await _send_json(send, 401, {"ok": False, "error": "unauthorized"})
            return

        method = str(scope.get("method") or "GET").upper()
        path = str(scope.get("path") or "").rstrip("/")

        if method == "GET" and path == "/v1/org/governance":
            tp = self.ops_dir / "tickets.json"
            tks = json.loads(tp.read_text(encoding="utf-8")) if tp.is_file() else []
            tlist = tks if isinstance(tks, list) else (tks.get("tickets") if isinstance(tks, dict) else [])
            mode_info = evaluate_and_get_org_mode(self.ops_dir, tickets=tlist if isinstance(tlist, list) else None)
            await _send_json(
                send,
                200,
                {
                    "ok": True,
                    "org_mode": mode_info,
                    "recent_decisions": list_recent_decisions(self.ops_dir, limit=15),
                    "owner_attention": summarize_owner_attention(tlist if isinstance(tlist, list) else []),
                    "stale_blocked": scan_stale_blocked_tickets(self.ops_dir)[:15],
                },
            )
            return

        if method == "POST":
            if role == "qa_sandbox":
                await _send_json(send, 403, {"ok": False, "qa_sandbox": True, "error": "qa_sandbox is read-only"})
                return
            raw = await _read_body(receive)
            try:
                req = json.loads(raw.decode("utf-8") or "{}")
            except Exception:
                await _send_json(send, 400, {"ok": False, "error": "invalid json"})
                return
            try:
                if path == "/v1/org/mode":
                    if role not in ("owner", "coordinator"):
                        await _send_json(send, 403, {"ok": False, "error": "owner or coordinator required"})
                        return
                    res = set_org_mode(
                        self.ops_dir,
                        mode=str(req.get("mode") or "normal"),
                        auto_mode=req.get("auto_mode"),
                        drain_enter_threshold=req.get("drain_enter_threshold"),
                        reason=str(req.get("reason") or ""),
                        actor=actor,
                    )
                    await _send_json(send, 200, {"ok": True, "org_mode": res})
                    return
                if path == "/v1/org/rebalance":
                    if role not in ("owner", "coordinator"):
                        await _send_json(send, 403, {"ok": False, "error": "owner or coordinator required"})
                        return
                    moved = rebalance_overloaded_reviews(self.ops_dir, max_per_reviewer=int(req.get("max_per_reviewer") or 3))
                    await _send_json(send, 200, {"ok": True, "moved": moved, "moved_count": len(moved)})
                    return
                if path == "/v1/org/governance/propose":
                    res = propose_autonomous_decision(
                        self.ops_dir,
                        title=str(req.get("title") or ""),
                        category=str(req.get("category") or "l1_ops"),
                        rationale=str(req.get("rationale") or ""),
                        memory_precedent=str(req.get("memory_precedent") or ""),
                        proposed_by=actor,
                        payload=req.get("payload") if isinstance(req.get("payload"), dict) else None,
                    )
                    await _send_json(send, 200, res)
                    return
                if path == "/v1/org/governance/vote":
                    res = ratify_or_veto_decision(
                        self.ops_dir,
                        str(req.get("decision_id") or ""),
                        reviewer=actor,
                        vote=str(req.get("vote") or ""),
                        reason=str(req.get("reason") or ""),
                    )
                    await _send_json(send, 200, res)
                    return
                if path == "/v1/org/tickets/split":
                    if role not in ("owner", "coordinator"):
                        await _send_json(send, 403, {"ok": False, "error": "owner or coordinator required"})
                        return
                    res = split_compound_ticket(
                        self.ops_dir,
                        str(req.get("parent_id") or ""),
                        child_title=str(req.get("child_title") or ""),
                        child_to=str(req.get("child_to") or ""),
                        child_goal=str(req.get("child_goal") or ""),
                        child_acceptance=str(req.get("child_acceptance") or ""),
                        child_state=str(req.get("child_state") or "blocked"),
                        child_reason=str(req.get("child_reason") or ""),
                        child_depends_on=req.get("child_depends_on") if isinstance(req.get("child_depends_on"), list) else None,
                        actor=actor,
                        advance_parent_state=str(req.get("advance_parent_state") or ""),
                        parent_result=str(req.get("parent_result") or ""),
                    )
                    await _send_json(send, 200, res)
                    return
                if path == "/v1/org/tickets/cleanup-stale-releases":
                    if role not in ("owner", "coordinator"):
                        await _send_json(send, 403, {"ok": False, "error": "owner or coordinator required"})
                        return
                    res = supersede_stale_release_tests(
                        self.ops_dir,
                        str(req.get("project_id") or ""),
                        str(req.get("new_version") or ""),
                        actor=actor,
                    )
                    await _send_json(send, 200, res)
                    return
                if path == "/v1/org/governance/veto":
                    if role != "owner":
                        await _send_json(send, 403, {"ok": False, "error": "owner role required for post-hoc veto"})
                        return
                    res = owner_post_hoc_veto(
                        self.ops_dir,
                        str(req.get("decision_id") or ""),
                        reason=str(req.get("reason") or ""),
                        actor="owner",
                    )
                    await _send_json(send, 200, res)
                    return
            except PermissionError as exc:
                await _send_json(send, 403, {"ok": False, "error": str(exc)})
                return
            except LookupError as exc:
                await _send_json(send, 404, {"ok": False, "error": str(exc)})
                return
            except ValueError as exc:
                await _send_json(send, 400, {"ok": False, "error": str(exc)})
                return

        await _send_json(send, 404, {"ok": False, "error": "not found"})
