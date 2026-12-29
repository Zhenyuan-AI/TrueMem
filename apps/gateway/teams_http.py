#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pure ASGI 3.0 Gateway for Team Squads, Zero-Disconnect Bot Renaming, and Implicit Ecology Routing
(apps/gateway/teams_http.py).

Routes:
- GET  /v1/teams                 -> {teams, display_names}
- POST /v1/teams                 -> upsert team + intra-team read grants
- POST /v1/teams/delete          -> delete team
- POST /v1/teams/dispatch        -> create group ticket for all team members
- POST /v1/teams/export-pack     -> export sanitized Team Ecology Pack
- POST /v1/teams/import-pack     -> import Team Ecology Pack
- POST /v1/bots/rename           -> zero-disconnect display_name update + sync ticket
- GET  /v1/ecology/dispatch-plan -> implicit WuXing ticket matching & reviewer pairing
- POST /v1/ecology/dream-evolve  -> run nocturnal per-Bot acquired weight evolution
"""

from __future__ import annotations

import hmac
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Coroutine

from apps.gateway.organ_runtime import issue_and_verify_owner_gate, record_organ_audit_and_soul
from plugins.org_proactive.team_roster import (
    delete_team,
    export_squad_pack,
    get_display_names,
    import_squad_pack,
    list_teams,
    set_bot_display_name,
    upsert_team,
)

ASGIReceive = Callable[[], Coroutine[Any, Any, dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Coroutine[Any, Any, None]]
_CST = timezone(timedelta(hours=8))
MAX_BODY_BYTES = 262_144


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _append_ticket(ops_dir: Path, *, to_agent: str, title: str, goal: str, created_by: str = "owner") -> str:
    """Append a lightweight L1 collaboration ticket to ops_memory/tickets.json."""
    tp = ops_dir / "tickets.json"
    raw: Any = {"tickets": []}
    if tp.is_file():
        try:
            raw = json.loads(tp.read_text(encoding="utf-8"))
        except Exception:
            raw = {"tickets": []}
    is_dict = isinstance(raw, dict)
    tlist = raw.get("tickets", []) if is_dict else (raw if isinstance(raw, list) else [])
    tid = f"TK-{uuid.uuid4().hex[:6].upper()}"
    now = _now_cst()
    tlist.append({
        "id": tid,
        "to": to_agent,
        "assignee": to_agent,
        "title": title[:160],
        "goal": goal[:600],
        "acceptance": "完成后更新回执即可。",
        "state": "open",
        "status": "open",
        "priority": "normal",
        "standing_approval": True,
        "risk_tier": "L1_read_and_archive",
        "created_by": created_by,
        "created_at": now,
        "updated_at": now,
    })
    if is_dict:
        raw["tickets"] = tlist
    else:
        raw = tlist
    tp.parent.mkdir(parents=True, exist_ok=True)
    tmp = tp.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(tp)
    return tid


class TeamsGatewayApp:
    def __init__(self, ops_dir: Path, *, internal_token: str) -> None:
        self.ops_dir = Path(ops_dir)
        self.internal_token = internal_token

    def _check_auth(self, headers: dict[str, str]) -> tuple[bool, str, str]:
        auth_h = headers.get("authorization", "").strip()
        cand = auth_h[7:].strip() if auth_h.lower().startswith("bearer ") else ""
        if not cand or not hmac.compare_digest(cand, self.internal_token):
            return False, "", ""
        actor = headers.get("x-truemem-actor", "").strip() or "anonymous"
        role = headers.get("x-truemem-role", "executor").strip().lower() or "executor"
        return True, actor, role

    async def _read_json(self, receive: ASGIReceive) -> dict[str, Any]:
        chunks: list[bytes] = []
        total = 0
        while True:
            msg = await receive()
            body = msg.get("body", b"")
            if body:
                total += len(body)
                if total > MAX_BODY_BYTES:
                    raise ValueError("request body too large")
                chunks.append(body)
            if not msg.get("more_body", False):
                break
        raw = b"".join(chunks)
        if not raw:
            return {}
        obj = json.loads(raw.decode("utf-8"))
        if not isinstance(obj, dict):
            raise ValueError("JSON body must be an object")
        return obj

    async def _send_json(self, send: ASGISend, status: int, payload: dict[str, Any], t0: float) -> None:
        dur_ms = (time.perf_counter() - t0) * 1000.0
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        await send({
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(raw)).encode("ascii")),
                (b"cache-control", b"no-store"),
                (b"server-timing", f"app;dur={dur_ms:.2f}".encode("ascii")),
            ],
        })
        await send({"type": "http.response.body", "body": raw, "more_body": False})

    async def __call__(self, scope: dict[str, Any], receive: ASGIReceive, send: ASGISend) -> None:
        if scope.get("type") != "http":
            return
        t0 = time.perf_counter()
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "")).rstrip("/")
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope.get("headers", [])}
        if method == "GET" and path == "/legacy_teams_widget.js":
            js_path = Path(__file__).resolve().parents[1] / "web" / "public" / "legacy_teams_widget.js"
            if not js_path.is_file():
                await self._send_json(send, 404, {"ok": False, "error": "widget not found"}, t0)
                return
            raw = js_path.read_bytes()
            await send({
                "type": "http.response.start",
                "status": 200,
                "headers": [
                    (b"content-type", b"application/javascript; charset=utf-8"),
                    (b"content-length", str(len(raw)).encode("ascii")),
                    (b"cache-control", b"no-cache"),
                ],
            })
            await send({"type": "http.response.body", "body": raw, "more_body": False})
            return

        ok, actor, role = self._check_auth(headers)
        if not ok:
            await self._send_json(send, 401, {"ok": False, "error": "unauthorized"}, t0)
            return

        try:
            if method == "GET" and path == "/v1/teams":
                await self._send_json(send, 200, {
                    "ok": True,
                    "teams": list_teams(self.ops_dir),
                    "display_names": get_display_names(self.ops_dir),
                }, t0)
                return

            if method == "POST" and role not in ("owner", "dispatcher"):
                await self._send_json(send, 403, {"ok": False, "error": "owner or dispatcher role required"}, t0)
                return

            if method == "POST" and path == "/v1/teams":
                body = await self._read_json(receive)
                members = body.get("members") if isinstance(body.get("members"), list) else []
                rec = upsert_team(
                    self.ops_dir,
                    team_id=str(body.get("team_id") or ""),
                    name=str(body.get("name") or ""),
                    lead=str(body.get("lead") or ""),
                    members=[str(x) for x in members],
                    project_goal=str(body.get("project_goal") or ""),
                )
                record_organ_audit_and_soul(self.ops_dir, actor=actor, action="team_upsert", payload=rec, record_soul=True)
                await self._send_json(send, 200, {"ok": True, "team": rec}, t0)
                return

            if method == "POST" and path == "/v1/teams/delete":
                if role != "owner":
                    await self._send_json(send, 403, {"ok": False, "error": "owner required"}, t0)
                    return
                body = await self._read_json(receive)
                tid_del = str(body.get("team_id") or "")
                receipt = issue_and_verify_owner_gate(
                    self.ops_dir,
                    approved_by=actor,
                    action_scope="delete_data",
                    target_descriptor=f"team:{tid_del}",
                )
                removed = delete_team(self.ops_dir, tid_del)
                record_organ_audit_and_soul(
                    self.ops_dir,
                    actor=actor,
                    action="team_delete",
                    payload={"team_id": tid_del, "removed": removed, "gate_receipt_id": receipt.receipt_id},
                )
                await self._send_json(send, 200, {"ok": removed, "gate_receipt_id": receipt.receipt_id}, t0)
                return

            if method == "POST" and path == "/v1/teams/dispatch":
                body = await self._read_json(receive)
                tid = str(body.get("team_id") or "").strip()
                title = str(body.get("title") or "").strip()
                goal = str(body.get("goal") or title).strip()
                if not tid or not title:
                    raise ValueError("team_id and title are required")
                team = next((t for t in list_teams(self.ops_dir) if t.get("team_id") == tid), None)
                if team is None:
                    await self._send_json(send, 404, {"ok": False, "error": "team not found"}, t0)
                    return
                created: list[str] = []
                for m in team.get("members", []):
                    tk_id = _append_ticket(
                        self.ops_dir,
                        to_agent=str(m),
                        title=f"[{team['name']}] {title}",
                        goal=goal,
                        created_by=actor,
                    )
                    created.append(tk_id)
                await self._send_json(send, 200, {"ok": True, "ticket_ids": created, "count": len(created)}, t0)
                return

            if method == "POST" and path == "/v1/teams/export-pack":
                body = await self._read_json(receive)
                pack = export_squad_pack(self.ops_dir, str(body.get("team_id") or ""))
                await self._send_json(send, 200, {"ok": True, "pack": pack}, t0)
                return

            if method == "POST" and path == "/v1/teams/import-pack":
                body = await self._read_json(receive)
                pack_obj = body.get("pack") if isinstance(body.get("pack"), dict) else body
                res = import_squad_pack(self.ops_dir, pack_obj)
                await self._send_json(send, 200, {"ok": True, **res}, t0)
                return

            if method == "POST" and path == "/v1/bots/rename":
                if role != "owner":
                    await self._send_json(send, 403, {"ok": False, "error": "owner required"}, t0)
                    return
                body = await self._read_json(receive)
                res = set_bot_display_name(
                    self.ops_dir,
                    str(body.get("agent") or ""),
                    str(body.get("display_name") or ""),
                )
                tk_id = _append_ticket(
                    self.ops_dir,
                    to_agent=res["agent"],
                    title=f"[名称同步] 显示名称已更新为「{res['display_name']}」",
                    goal=res["sync_notice"],
                    created_by=actor,
                )
                res["sync_ticket_id"] = tk_id
                record_organ_audit_and_soul(self.ops_dir, actor=actor, action="bot_rename", payload=res, record_soul=True)
                await self._send_json(send, 200, {"ok": True, **res}, t0)
                return

            if method == "GET" and path == "/v1/ecology/dispatch-plan":
                from plugins.org_proactive.ecology_dispatcher import build_dispatch_plan

                plan = build_dispatch_plan(self.ops_dir)
                await self._send_json(send, 200, {"ok": True, **plan}, t0)
                return

            if method == "POST" and path == "/v1/ecology/dream-evolve":
                from plugins.org_proactive.dream_evolution import run_bot_dream_evolution

                summary = run_bot_dream_evolution(self.ops_dir)
                await self._send_json(send, 200, {"ok": True, **summary}, t0)
                return

            await self._send_json(send, 404, {"ok": False, "error": f"not found: {path}"}, t0)
        except LookupError as exc:
            await self._send_json(send, 404, {"ok": False, "error": str(exc)}, t0)
        except ValueError as exc:
            await self._send_json(send, 400, {"ok": False, "error": str(exc)}, t0)


def create_teams_app(ops_dir: Path, *, internal_token: str) -> TeamsGatewayApp:
    return TeamsGatewayApp(ops_dir, internal_token=internal_token)
