#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for SQLite WAL hot-read pagination, 1-RTT /v1/bootstrap ETag, and inbox sentinel hardening."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from apps.gateway.sync_bridge import dispatch_v1_http
from plugins.org_proactive.cloud_inbox_queue import get_sentinel_health, poll_cloud_dev_inbox
from plugins.storage_tenant.hot_read_pagination import (
    query_alumni_page,
    query_bus_page,
    query_personas_page,
    query_tickets_page,
)


class TestBootstrapPaginationAndInbox(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.ops = Path(self._td.name)
        tickets = []
        for i in range(1, 66):
            st = "open" if i <= 40 else ("review" if i <= 55 else "done")
            tickets.append({
                "id": f"T-{i:04d}",
                "title": f"Task item {i}" if i != 3 else "[Bug] Missing audience verification",
                "state": st,
                "priority": "high" if i % 5 == 0 else "normal",
                "to": "coordinator" if i <= 10 else "worker-a",
                "created_by": "qa-bot",
                "reviewer": "rev-bot" if st == "done" else "",
                "ticket_ref": "intel-22" if i == 3 else "",
                "updated_at": f"2026-12-29 10:{i // 60:02d}:{i % 60:02d} +08:00",
                "created_at": f"2026-12-29 09:00:{i % 60:02d} +08:00",
            })
        (self.ops / "tickets.json").write_text(json.dumps({"tickets": tickets}, ensure_ascii=False), encoding="utf-8")
        (self.ops / "member_meta.json").write_text(
            json.dumps({
                "members": {
                    "coordinator": {"tier": "coordinator", "department": "Core", "role": "Lead"},
                    "worker-a": {"tier": "worker", "department": "QA", "capabilities": ["browser_qa", "code_audit"]},
                    "rev-bot": {"tier": "reviewer", "department": "Audit", "capabilities": ["peer_review_audit"]},
                }
            }, ensure_ascii=False),
            encoding="utf-8",
        )
        (self.ops / "org_ecology.json").write_text(
            json.dumps({"personas": {"worker-a": {"bio": "QA specialist", "specialties": ["browser_qa"]}}, "merit": {}}, ensure_ascii=False),
            encoding="utf-8",
        )
        (self.ops / "alumni_archive.json").write_text(
            json.dumps({"alumni": {"ex-worker-1": {"archived_at": "2026-12-28", "merit": {"done": 9, "reviews": 2, "credit": 49}, "bio": "Former QA"}}}, ensure_ascii=False),
            encoding="utf-8",
        )
        (self.ops / "agent_bus_events.json").write_text(
            json.dumps({
                "events": [
                    {"seq": 1, "ts": "2026-12-29 10:00:00", "from": "worker-a", "to": ["coordinator"], "body": "已ack"},
                    {"seq": 2, "ts": "2026-12-29 10:05:00", "from": "worker-a", "to": ["coordinator"], "body": "Found concrete layout overflow on 390px viewport"},
                ]
            }, ensure_ascii=False),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_tickets_cursor_pagination_and_wal_sync(self) -> None:
        p1 = query_tickets_page(self.ops, state="active", limit=25)
        self.assertTrue(p1["ok"])
        self.assertEqual(p1["source"], "sqlite_wal")
        self.assertEqual(len(p1["items"]), 25)
        self.assertEqual(p1["total_matched"], 55)
        self.assertTrue(p1["has_more"])
        self.assertTrue(p1["next_cursor"])

        p2 = query_tickets_page(self.ops, state="active", limit=25, cursor=p1["next_cursor"])
        self.assertEqual(len(p2["items"]), 25)
        self.assertTrue(p2["has_more"])
        self.assertEqual(set(x["id"] for x in p1["items"]) & set(x["id"] for x in p2["items"]), set())

        p3 = query_tickets_page(self.ops, state="active", limit=25, cursor=p2["next_cursor"])
        self.assertEqual(len(p3["items"]), 5)
        self.assertFalse(p3["has_more"])

    def test_personas_alumni_and_bus_pagination(self) -> None:
        pers = query_personas_page(self.ops, limit=10)
        self.assertTrue(pers["ok"])
        self.assertEqual(pers["total"], 3)
        by_h = {x["handle"]: x for x in pers["items"]}
        self.assertEqual(by_h["worker-a"]["done_count"], 10)
        self.assertEqual(by_h["worker-a"]["grade"], "A")
        self.assertIn("真机浏览器QA", by_h["worker-a"]["tags"])

        alum = query_alumni_page(self.ops, limit=10)
        self.assertEqual(alum["total"], 1)
        self.assertEqual(alum["items"][0]["handle"], "ex-worker-1")

        bus_clean = query_bus_page(self.ops, hide_ack=True)
        self.assertEqual(bus_clean["total"], 1)
        self.assertIn("layout overflow", bus_clean["items"][0]["body"])

    def test_bootstrap_1rtt_and_etag_304(self) -> None:
        res1 = dispatch_v1_http(self.ops, "GET", "/v1/bootstrap", "ticket_limit=20", {}, b"", web_user="owner", is_bot_token=False)
        self.assertIsNotNone(res1)
        st1, hdrs1, body1 = res1
        self.assertEqual(st1, 200)
        data = json.loads(body1.decode("utf-8"))
        self.assertEqual(data["schema"], "truemem.bootstrap.v1")
        self.assertEqual(len(data["tickets_page"]["items"]), 20)
        self.assertEqual(data["sentinel_health"]["status"], "never_polled")
        etag = dict((k.lower(), v) for k, v in hdrs1).get("etag", "")
        self.assertTrue(etag.startswith('W/"'))

        res2 = dispatch_v1_http(self.ops, "GET", "/v1/bootstrap", "ticket_limit=20", {"If-None-Match": etag}, b"", web_user="owner", is_bot_token=False)
        self.assertIsNotNone(res2)
        self.assertEqual(res2[0], 304)

    def test_cloud_inbox_catches_direct_dev_bug_and_records_heartbeat(self) -> None:
        h0 = get_sentinel_health(self.ops)
        self.assertTrue(h0["alert"])
        self.assertEqual(h0["status"], "never_polled")

        polled = poll_cloud_dev_inbox(self.ops, polled_by="local_sentinel", record_heartbeat=True)
        self.assertTrue(polled["has_new"])
        self.assertIn("direct:T-0003", polled["item_keys"])
        self.assertEqual(polled["sentinel_health"]["status"], "online")
        self.assertFalse(polled["sentinel_health"]["alert"])


if __name__ == "__main__":
    unittest.main()
