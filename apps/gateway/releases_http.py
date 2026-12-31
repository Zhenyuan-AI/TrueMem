#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Multi-Project Release Distribution, Test Dispatch & GitHub Issue Sync HTTP Gateway
(apps/gateway/releases_http.py).

Pure ASGI 3.0 endpoints mounted at /v1/releases*:
- GET  /v1/releases                              -> list all registered projects
- GET  /v1/releases/<project>/latest             -> latest release manifest + install command
- GET  /v1/releases/<project>/manifest/<version> -> specific version manifest
- GET  /v1/releases/<project>/install.sh         -> universal POSIX install & upgrade script
- GET  /v1/releases/<project>/update.sh          -> alias for universal upgrade script
- GET  /v1/releases/<project>/download/<version> -> binary .tar.gz download (Bearer protected)
- GET  /v1/releases/<project>/digest             -> verified bug digest & dimension coverage
- POST /v1/releases/<project>/announce           -> upload release + dispatch tests (owner/coordinator)
- POST /v1/releases/<project>/dispatch-tests     -> trigger dimension test tickets (owner/coordinator)
- POST /v1/releases/<project>/sync-issues        -> sync verified bugs to GitHub Issues (owner/coordinator)
"""

from __future__ import annotations

import base64
import hmac
import json
from pathlib import Path
from typing import Any, Callable, Coroutine
from urllib.parse import parse_qs

from plugins.org_proactive.cloud_inbox_queue import (
    ack_cloud_dev_inbox,
    poll_cloud_dev_inbox,
)
from plugins.org_proactive.release_feedback_digest import (
    build_release_feedback_digest,
    sync_verified_bugs_to_github,
)
from plugins.org_proactive.release_hub import (
    get_release_manifest,
    get_release_tarball_path,
    list_release_projects,
    register_release_bundle,
    validate_project_id,
)
from plugins.org_proactive.release_installer_tpl import render_client_install_script
from plugins.org_proactive.release_test_dispatcher import dispatch_project_release_tests

ASGIReceive = Callable[[], Coroutine[Any, Any, dict[str, Any]]]
ASGISend = Callable[[dict[str, Any]], Coroutine[Any, Any, None]]


class ReleasesGatewayApp:
    def __init__(self, ops_dir: Any, *, internal_token: str | None = None) -> None:
        self.ops_dir = Path(ops_dir)
        self.internal_token = (internal_token or "").strip() or None

    def _authorized(self, headers: dict[str, str]) -> bool:
        if not self.internal_token:
            return False
        auth_h = headers.get("authorization", "").strip()
        cand = auth_h[7:].strip() if auth_h.lower().startswith("bearer ") else ""
        return bool(cand) and hmac.compare_digest(cand, self.internal_token)

    async def _read_json(self, receive: ASGIReceive) -> dict[str, Any]:
        chunks: list[bytes] = []
        while True:
            msg = await receive()
            body = msg.get("body", b"")
            if body:
                chunks.append(body)
            if not msg.get("more_body", False):
                break
        raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
        if not raw:
            return {}
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    async def _send_bytes(
        self,
        send: ASGISend,
        status: int,
        raw: bytes,
        content_type: str,
        extra_headers: list[tuple[bytes, bytes]] | None = None,
    ) -> None:
        hdrs: list[tuple[bytes, bytes]] = [
            (b"content-type", content_type.encode("ascii")),
            (b"content-length", str(len(raw)).encode("ascii")),
            (b"cache-control", b"no-store"),
        ]
        if extra_headers:
            hdrs.extend(extra_headers)
        await send({"type": "http.response.start", "status": status, "headers": hdrs})
        await send({"type": "http.response.body", "body": raw, "more_body": False})

    async def _send_json(self, send: ASGISend, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        await self._send_bytes(send, status, raw, "application/json; charset=utf-8")

    async def __call__(self, scope: dict[str, Any], receive: ASGIReceive, send: ASGISend) -> None:
        if scope.get("type") != "http":
            return
        method = str(scope.get("method", "GET")).upper()
        path = str(scope.get("path", "")).rstrip("/")
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        if not self._authorized(headers):
            await self._send_json(send, 401, {"ok": False, "error": "unauthorized"})
            return

        role = headers.get("x-truemem-role", "").strip().lower() or "worker"
        actor = headers.get("x-truemem-actor", "").strip() or "anonymous"
        base_url = headers.get("x-truemem-base-url", "").strip().rstrip("/")
        qs = parse_qs(bytes(scope.get("query_string") or b"").decode("utf-8", errors="replace"))

        try:
            if path == "/v1/releases":
                if method != "GET":
                    await self._send_json(send, 405, {"ok": False, "error": "method not allowed"})
                    return
                projs = list_release_projects(self.ops_dir)
                await self._send_json(send, 200, {"ok": True, "count": len(projs), "projects": projs})
                return

            if path == "/v1/releases/inbox-poll":
                if method != "GET":
                    await self._send_json(send, 405, {"ok": False, "error": "method not allowed"})
                    return
                if role not in ("owner", "coordinator", "dispatcher"):
                    await self._send_json(send, 403, {"ok": False, "error": "owner or coordinator role required"})
                    return
                await self._send_json(send, 200, poll_cloud_dev_inbox(self.ops_dir, polled_by=actor, record_heartbeat=True))
                return

            if path == "/v1/releases/inbox-ack":
                if method != "POST":
                    await self._send_json(send, 405, {"ok": False, "error": "method not allowed"})
                    return
                if role not in ("owner", "coordinator", "dispatcher"):
                    await self._send_json(send, 403, {"ok": False, "error": "owner or coordinator role required"})
                    return
                body_ack = await self._read_json(receive)
                keys = body_ack.get("item_keys") if isinstance(body_ack.get("item_keys"), list) else []
                res_ack = ack_cloud_dev_inbox(self.ops_dir, [str(x) for x in keys], dispatched_by=actor)
                await self._send_json(send, 200, res_ack)
                return

            prefix = "/v1/releases/"
            if not path.startswith(prefix):
                await self._send_json(send, 404, {"ok": False, "error": "not found"})
                return

            parts = [p for p in path[len(prefix):].split("/") if p]
            if len(parts) < 2:
                await self._send_json(send, 404, {"ok": False, "error": "missing release sub-action"})
                return

            pid = validate_project_id(parts[0])
            action = parts[1]

            if method == "GET":
                if action == "latest" and len(parts) == 2:
                    rec = get_release_manifest(self.ops_dir, pid, "latest", hub_base_url=base_url)
                    await self._send_json(send, 200, {"ok": True, "release": rec})
                    return

                if action == "manifest" and len(parts) == 3:
                    rec = get_release_manifest(self.ops_dir, pid, parts[2], hub_base_url=base_url)
                    await self._send_json(send, 200, {"ok": True, "release": rec})
                    return

                if action in ("install.sh", "update.sh") and len(parts) == 2:
                    script_txt = render_client_install_script(pid, base_url)
                    await self._send_bytes(
                        send,
                        200,
                        script_txt.encode("utf-8"),
                        "text/x-shellscript; charset=utf-8",
                    )
                    return

                if action == "download" and len(parts) == 3:
                    ver_arg = parts[2]
                    if ver_arg.endswith(".tar.gz"):
                        ver_arg = ver_arg[:-7]
                    if ver_arg.startswith(f"{pid}-v"):
                        ver_arg = ver_arg[len(pid) + 2:]
                    tar_p, rec = get_release_tarball_path(self.ops_dir, pid, ver_arg)
                    raw_tar = tar_p.read_bytes()
                    fname = rec.get("bundle_filename") or f"{pid}-v{rec['version']}.tar.gz"
                    extra = [
                        (b"content-disposition", f'attachment; filename="{fname}"'.encode("ascii")),
                        (b"x-release-sha256", str(rec["sha256"]).encode("ascii")),
                        (b"x-release-version", str(rec["version"]).encode("ascii")),
                    ]
                    await self._send_bytes(send, 200, raw_tar, "application/gzip", extra)
                    return

                if action == "digest" and len(parts) == 2:
                    ver_q = str((qs.get("version") or ["latest"])[0]).strip() or "latest"
                    dig = build_release_feedback_digest(self.ops_dir, pid, ver_q)
                    await self._send_json(send, 200, dig)
                    return

                await self._send_json(send, 404, {"ok": False, "error": "unknown release GET endpoint"})
                return

            if method != "POST":
                await self._send_json(send, 405, {"ok": False, "error": "method not allowed"})
                return

            if role not in ("owner", "coordinator", "dispatcher"):
                await self._send_json(send, 403, {"ok": False, "error": "owner or coordinator role required"})
                return

            body = await self._read_json(receive)

            if action == "announce" and len(parts) == 2:
                manifest_in = body.get("manifest") if isinstance(body.get("manifest"), dict) else dict(body)
                b64_str = str(body.get("bundle_b64") or "").strip()
                bundle_bytes = base64.b64decode(b64_str) if b64_str else None
                eff_base = str(body.get("hub_base_url") or base_url).strip().rstrip("/")
                rec = register_release_bundle(
                    self.ops_dir,
                    project_id=pid,
                    manifest=manifest_in,
                    bundle_bytes=bundle_bytes,
                    published_by=actor,
                )
                disp: dict[str, Any] = {"skipped": True}
                if bool(body.get("auto_dispatch", True)):
                    disp = dispatch_project_release_tests(
                        self.ops_dir,
                        pid,
                        rec["version"],
                        hub_base_url=eff_base,
                        force_dispatch=bool(body.get("force_dispatch", False)),
                    )
                await self._send_json(send, 200, {"ok": True, "release": rec, "dispatch": disp})
                return

            if action == "dispatch-tests" and len(parts) == 2:
                ver_in = str(body.get("version") or "latest").strip() or "latest"
                eff_base = str(body.get("hub_base_url") or base_url).strip().rstrip("/")
                disp = dispatch_project_release_tests(
                    self.ops_dir,
                    pid,
                    ver_in,
                    hub_base_url=eff_base,
                    force_dispatch=bool(body.get("force_dispatch", False)),
                )
                await self._send_json(send, 200, disp)
                return

            if action == "sync-issues" and len(parts) == 2:
                ver_in = str(body.get("version") or "latest").strip() or "latest"
                res = sync_verified_bugs_to_github(
                    self.ops_dir,
                    pid,
                    ver_in,
                    repo_override=str(body.get("repo") or "").strip(),
                    dry_run=bool(body.get("dry_run", False)),
                )
                await self._send_json(send, 200, res)
                return

            await self._send_json(send, 404, {"ok": False, "error": "unknown release POST endpoint"})
        except KeyError as exc:
            await self._send_json(send, 404, {"ok": False, "error": str(exc)})
        except ValueError as exc:
            await self._send_json(send, 400, {"ok": False, "error": str(exc)})
