#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for Department & Function Roster, DepartmentsGatewayApp, and Alumni Export."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from apps.gateway.alumni_http import AlumniGatewayApp
from apps.gateway.departments_http import DepartmentsGatewayApp
from plugins.org_proactive.department_roster import (
    archive_department,
    assign_members_to_department,
    list_departments,
    upsert_department,
)


def _asgi_call(app, method: str, path: str, *, query: str = "", body: dict | None = None, role: str = "owner", token: str = "sec"):
    raw_body = json.dumps(body).encode("utf-8") if body is not None else b""
    sent = {"done": False}

    async def receive():
        if not sent["done"]:
            sent["done"] = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.request", "body": b"", "more_body": False}

    resp = {"status": 0, "headers": {}, "body": b""}

    async def send(msg):
        if msg["type"] == "http.response.start":
            resp["status"] = msg["status"]
            resp["headers"] = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in msg.get("headers", [])}
        elif msg["type"] == "http.response.body":
            resp["body"] += msg.get("body", b"")

    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": query.encode("utf-8"),
        "headers": [
            (b"authorization", f"Bearer {token}".encode("latin-1")),
            (b"x-truemem-role", role.encode("latin-1")),
        ],
    }
    asyncio.run(app(scope, receive, send))
    return resp["status"], resp["headers"], json.loads(resp["body"].decode("utf-8"))


class TestDepartmentRoster(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ops = Path(self._tmp.name)
        (self.ops / "agent_tokens.json").write_text(
            json.dumps({"worker_a": "tok_a", "worker_b": "tok_b", "worker_c": "tok_c", "boss": "tok_boss"}),
            encoding="utf-8",
        )
        (self.ops / "member_meta.json").write_text(
            json.dumps({
                "worker_a": {
                    "role": "QA Specialist",
                    "birth_local_iso": "2026-01-10T09:00:00+08:00",
                    "birth_time_zone": "Asia/Shanghai",
                    "scopes": ["memory:read"],
                },
                "worker_b": {"role": "Audit Lead"},
            }),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_crud_assign_preserves_wuxing_meta_and_soft_archive(self) -> None:
        created = upsert_department(
            self.ops,
            name="Quality Assurance",
            functions=["qa_testing"],
            description="End-to-end verification",
        )
        did = created["department"]["dept_id"]
        self.assertTrue(did.startswith("dept_"))

        assigned = assign_members_to_department(self.ops, dept_id=did, members=["worker_a", "worker_b"])
        self.assertEqual(assigned["assigned"], ["worker_a", "worker_b"])

        # Verify member_meta sync preserved natal/WuXing birth fields and scopes
        meta = json.loads((self.ops / "member_meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["worker_a"]["department"], "Quality Assurance")
        self.assertEqual(meta["worker_a"]["function_tags"], ["qa_testing"])
        self.assertEqual(meta["worker_a"]["birth_local_iso"], "2026-01-10T09:00:00+08:00")
        self.assertEqual(meta["worker_a"]["scopes"], ["memory:read"])

        listed = list_departments(self.ops)
        self.assertEqual(listed["departments"][0]["member_count"], 2)
        self.assertEqual(listed["unassigned_members"], ["worker_c"])

        # Rename updates member_meta automatically
        upsert_department(self.ops, dept_id=did, name="Product QA", functions=["qa_testing", "peer_review_audit"])
        meta2 = json.loads((self.ops / "member_meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta2["worker_a"]["department"], "Product QA")
        self.assertEqual(meta2["worker_a"]["function_tags"], ["qa_testing", "peer_review_audit"])

        # Soft archive keeps record without deleting
        archived = archive_department(self.ops, did)
        self.assertEqual(archived["department"]["status"], "archived")
        raw_store = json.loads((self.ops / "departments.json").read_text(encoding="utf-8"))
        self.assertEqual(len(raw_store["departments"]), 1)

    def test_departments_http_gateway_and_rbac(self) -> None:
        app = DepartmentsGatewayApp(self.ops, internal_token="sec")
        st, _, data = _asgi_call(app, "POST", "/v1/departments", body={"name": "Core Eng", "functions": ["engineering"]})
        self.assertEqual(st, 200)
        did = data["department"]["dept_id"]

        st2, _, _ = _asgi_call(app, "POST", "/v1/departments/assign", body={"dept_id": did, "members": ["worker_c"]})
        self.assertEqual(st2, 200)

        # Coordinator cannot archive (owner only)
        st3, _, _ = _asgi_call(app, "POST", "/v1/departments/archive", body={"dept_id": did}, role="coordinator")
        self.assertEqual(st3, 403)

        st4, _, gdata = _asgi_call(app, "GET", "/v1/departments")
        self.assertEqual(st4, 200)
        self.assertIn("rollout_policy", gdata)
        self.assertEqual(gdata["departments"][0]["members"], ["worker_c"])

    def test_alumni_export_endpoint(self) -> None:
        (self.ops / "alumni_archive.json").write_text(
            json.dumps({
                "version": 1,
                "updated_at": "2026-12-28 12:00:00 +08:00",
                "alumni": [
                    {
                        "handle": "partner_retired_1",
                        "archived_at": "2026-12-28 12:00:00 +08:00",
                        "merit_ledger": {"completed_done": 12, "merit_score": 88},
                        "member_meta": {"department": "Engineering"},
                        "workspace_preserved": "workspaces/partner_retired_1",
                    }
                ],
            }),
            encoding="utf-8",
        )
        app = AlumniGatewayApp(self.ops, internal_token="sec")
        st, hdrs, body = _asgi_call(app, "GET", "/v1/alumni/export", query="handle=partner_retired_1")
        self.assertEqual(st, 200)
        self.assertIn("attachment; filename=\"alumni_partner_retired_1.json\"", hdrs.get("content-disposition", ""))
        self.assertEqual(body["record"]["merit_ledger"]["merit_score"], 88)

        st404, _, _ = _asgi_call(app, "GET", "/v1/alumni/export", query="handle=missing_partner")
        self.assertEqual(st404, 404)

        st400, _, _ = _asgi_call(app, "GET", "/v1/alumni/export")
        self.assertEqual(st400, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
