#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit & Integration Tests for Multi-Project Release Hub, Installer, Test Dispatch & GitHub Issue Sync."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from apps.gateway.sync_bridge import dispatch_v1_http
from plugins.org_proactive.release_feedback_digest import (
    build_release_feedback_digest,
    sync_verified_bugs_to_github,
)
from plugins.org_proactive.release_hub import register_release_bundle
from plugins.org_proactive.release_test_dispatcher import dispatch_project_release_tests
from scripts.build_release_bundle import build_clean_bundle


class TestMultiProjectReleaseLoop(unittest.TestCase):
    def _seed_ops_roster(self, ops_dir: Path) -> None:
        ops_dir.mkdir(parents=True, exist_ok=True)
        tokens = {f"tester_{i}": {"token": f"tok_{i}"} for i in range(1, 11)}
        tokens["auditor_1"] = {"token": "tok_aud_1"}
        tokens["local_coord"] = {"token": "tok_coord"}
        tokens["boss"] = {"token": "tok_boss"}
        (ops_dir / "agent_tokens.json").write_text(json.dumps(tokens), encoding="utf-8")

        meta = {
            "auditor_1": {"tier": "reviewer", "function_tags": ["peer_review_audit"], "capabilities": ["ticket_verifier"]},
            "local_coord": {"tier": "coordinator", "device_type": "local_pc", "schedule_mode": "on_demand"},
            "boss": {"tier": "owner"},
        }
        (ops_dir / "member_meta.json").write_text(json.dumps(meta), encoding="utf-8")
        from datetime import datetime, timedelta, timezone
        now_hb = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S +08:00")
        hb = {"bots": {f"tester_{i}": {"last_checkin": now_hb} for i in range(1, 11)}}
        hb["bots"]["auditor_1"] = {"last_checkin": now_hb}
        (ops_dir / "heartbeats.json").write_text(json.dumps(hb), encoding="utf-8")
        (ops_dir / "tickets.json").write_text("[]", encoding="utf-8")

    def test_clean_bundle_excludes_env_and_blocks_inline_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "proj"
            out = Path(td) / "out"
            root.mkdir()
            (root / "VERSION").write_text("1.2.0\n", encoding="utf-8")
            (root / ".env.example").write_text("PORT=8080\n", encoding="utf-8")
            (root / ".env").write_text("SECRET_REAL=do_not_pack\n", encoding="utf-8")
            (root / "GEMINI.md").write_text("local only\n", encoding="utf-8")
            (root / "ops_memory").mkdir()
            (root / "ops_memory" / "tokens.json").write_text("{}", encoding="utf-8")
            (root / "app.py").write_text("print('hello')\n", encoding="utf-8")
            (root / "release_manifest.json").write_text(
                json.dumps({"project_id": "alpha", "repo": "ExampleOrg/Alpha"}),
                encoding="utf-8",
            )

            res = build_clean_bundle(root, out)
            self.assertTrue(res["ok"])
            tar_p = Path(res["bundle_path"])
            self.assertTrue(tar_p.is_file())
            self.assertEqual(hashlib.sha256(tar_p.read_bytes()).hexdigest(), res["manifest"]["sha256"])

            with tarfile.open(tar_p, "r:gz") as tf:
                names = set(tf.getnames())
            self.assertIn("app.py", names)
            self.assertIn(".env.example", names)
            self.assertNotIn(".env", names)
            self.assertNotIn("GEMINI.md", names)
            self.assertFalse(any(n.startswith("ops_memory/") for n in names))

            # Verify inline secret guard rejects leaked private keys
            (root / "leak.py").write_text("KEY = 'ghp_" + ("A" * 36) + "'\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                build_clean_bundle(root, out)

    def test_simultaneous_multi_project_announce_download_and_non_overlapping_dispatch(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td) / "ops_memory"
            self._seed_ops_roster(ops)

            def _make_tar(content: str) -> tuple[bytes, str]:
                buf = io.BytesIO()
                with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                    raw = content.encode("utf-8")
                    ti = tarfile.TarInfo("README.md")
                    ti.size = len(raw)
                    tf.addfile(ti, io.BytesIO(raw))
                b = buf.getvalue()
                return b, hashlib.sha256(b).hexdigest()

            b_tm, sha_tm = _make_tar("TrueMem v6.9.0")
            b_ts, sha_ts = _make_tar("TrueSight v1.0.0")

            # Worker token must be blocked from announcing releases (403)
            st_forbid, _, _ = dispatch_v1_http(
                ops,
                "POST",
                "/v1/releases/truemem/announce",
                "",
                {"Host": "hub.example.org"},
                json.dumps({"manifest": {"version": "6.9.0"}}).encode("utf-8"),
                web_user="tester_1",
                is_bot_token=True,
            )  # type: ignore[misc]
            self.assertEqual(st_forbid, 403)

            # Owner announces Project 1 (5 dimensions) and Project 2 (4 dimensions) concurrently
            tm_payload = {
                "manifest": {
                    "project_id": "truemem",
                    "display_name": "TrueMem Hub",
                    "version": "6.9.0",
                    "repo": "ExampleOrg/TrueMem",
                    "sha256": sha_tm,
                    "test_dimensions": [
                        {"id": f"tm_dim_{i}", "title": f"TM Dimension {i}", "focus": "Test TM"}
                        for i in range(1, 6)
                    ],
                },
                "bundle_b64": base64.b64encode(b_tm).decode("ascii"),
            }
            st1, _, body1 = dispatch_v1_http(
                ops,
                "POST",
                "/v1/releases/truemem/announce",
                "",
                {"Host": "hub.example.org", "X-Forwarded-Proto": "https"},
                json.dumps(tm_payload).encode("utf-8"),
                web_user="owner",
                is_bot_token=False,
            )  # type: ignore[misc]
            self.assertEqual(st1, 200)
            r1 = json.loads(body1.decode("utf-8"))
            self.assertEqual(len(r1["dispatch"]["dispatched"]), 5)

            ts_payload = {
                "manifest": {
                    "project_id": "truesight",
                    "display_name": "TrueSight Search",
                    "version": "1.0.0",
                    "repo": "ExampleOrg/TrueSight",
                    "sha256": sha_ts,
                    "test_dimensions": [
                        {"id": "install_upgrade", "title": "Install & Update"},
                        {"id": "search_funnel", "title": "3-Tier Funnel"},
                        {"id": "security_isolation", "title": "SSRF & Isolation"},
                        {"id": "cache_perf", "title": "Cache & Metering"},
                    ],
                },
                "bundle_b64": base64.b64encode(b_ts).decode("ascii"),
            }
            st2, _, body2 = dispatch_v1_http(
                ops,
                "POST",
                "/v1/releases/truesight/announce",
                "",
                {"Host": "hub.example.org", "X-Forwarded-Proto": "https"},
                json.dumps(ts_payload).encode("utf-8"),
                web_user="owner",
                is_bot_token=False,
            )  # type: ignore[misc]
            self.assertEqual(st2, 200)
            r2 = json.loads(body2.decode("utf-8"))
            self.assertEqual(len(r2["dispatch"]["dispatched"]), 4)

            # Verify idempotency on repeat dispatch
            dup = dispatch_project_release_tests(ops, "truesight", "1.0.0")
            self.assertTrue(dup["idempotent_skip"])

            # Verify local_coord (on_demand) & boss were excluded, and reviewer != assignee on all 9 tickets
            all_dispatched = r1["dispatch"]["dispatched"] + r2["dispatch"]["dispatched"]
            self.assertEqual(len(all_dispatched), 9)
            for d in all_dispatched:
                self.assertNotIn(d["assignee"], ("boss", "local_coord"))
                self.assertNotEqual(d["assignee"], d["reviewer"])

            # Worker downloads install.sh and binary tarball for truesight using bot token
            st_sh, _, sh_bytes = dispatch_v1_http(
                ops,
                "GET",
                "/v1/releases/truesight/install.sh",
                "",
                {"Host": "hub.example.org", "X-Forwarded-Proto": "https"},
                b"",
                web_user="tester_2",
                is_bot_token=True,
            )  # type: ignore[misc]
            self.assertEqual(st_sh, 200)
            sh_txt = sh_bytes.decode("utf-8")
            self.assertIn('PROJECT_ID="${PROJECT_ID:-truesight}"', sh_txt)
            self.assertIn("https://hub.example.org", sh_txt)

            st_dl, hdrs_dl, dl_bytes = dispatch_v1_http(
                ops,
                "GET",
                "/v1/releases/truesight/download/1.0.0",
                "",
                {"Host": "hub.example.org"},
                b"",
                web_user="tester_2",
                is_bot_token=True,
            )  # type: ignore[misc]
            self.assertEqual(st_dl, 200)
            self.assertEqual(dl_bytes, b_ts)
            hdr_map = {k.lower(): v for k, v in hdrs_dl}
            self.assertEqual(hdr_map.get("x-release-sha256"), sha_ts)

    def test_verified_bug_dedup_and_multi_repo_github_issue_routing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td) / "ops_memory"
            self._seed_ops_roster(ops)

            raw_bytes = b"dummy-tar-content"
            sha = hashlib.sha256(raw_bytes).hexdigest()
            register_release_bundle(
                ops,
                project_id="truemem",
                manifest={"version": "6.9.0", "repo": "ExampleOrg/TrueMem", "sha256": sha},
                bundle_bytes=raw_bytes,
            )
            register_release_bundle(
                ops,
                project_id="truesight",
                manifest={"version": "1.0.0", "repo": "ExampleOrg/TrueSight", "sha256": sha},
                bundle_bytes=raw_bytes,
            )

            # Seed tickets:
            # 1) 2 duplicate peer-verified bugs for truesight -> must merge into 1 GitHub Issue on ExampleOrg/TrueSight
            # 2) 1 unverified open bug for truesight -> must NOT sync to GitHub
            # 3) 1 peer-verified bug for truemem -> must route ONLY to ExampleOrg/TrueMem
            tickets = [
                {
                    "id": "BUG-101",
                    "created_by": "tester_1",
                    "to": "coordinator",
                    "reviewer": "auditor_1",
                    "state": "done",
                    "ticket_ref": "#BUG-TRUESIGHT-V100",
                    "project_id": "truesight",
                    "release_version": "1.0.0",
                    "title": "[truesight v1.0.0] Redirect hop SSRF bypass on IPv6 mapped address",
                    "status_text": "302 redirect to ::ffff:127.0.0.1 was not re-checked",
                    "goal": "Re-validate resolved IP on every redirect hop",
                    "result": "Independently reproduced by auditor_1 on clean VM.",
                },
                {
                    "id": "BUG-102",
                    "created_by": "tester_3",
                    "to": "coordinator",
                    "reviewer": "auditor_1",
                    "state": "done",
                    "ticket_ref": "#BUG-TRUESIGHT-V100",
                    "project_id": "truesight",
                    "release_version": "1.0.0",
                    "title": "Redirect hop SSRF bypass on IPv6 mapped address!",
                    "status_text": "Same redirect issue confirmed on second node",
                    "goal": "Block mapped loopback on redirect",
                    "result": "Confirmed duplicate reproduction.",
                },
                {
                    "id": "BUG-103",
                    "created_by": "tester_4",
                    "to": "coordinator",
                    "reviewer": "auditor_1",
                    "state": "review",
                    "ticket_ref": "#BUG-TRUESIGHT-V100",
                    "project_id": "truesight",
                    "release_version": "1.0.0",
                    "title": "Unverified flaky timeout report",
                    "status_text": "Pending peer reproduction",
                    "goal": "Await review",
                },
                {
                    "id": "BUG-201",
                    "created_by": "tester_5",
                    "to": "coordinator",
                    "reviewer": "auditor_1",
                    "state": "done",
                    "ticket_ref": "#BUG-TRUEMEM-V690",
                    "project_id": "truemem",
                    "release_version": "6.9.0",
                    "title": "Drawer close animation jank on 390px viewport",
                    "status_text": "Minor CSS transition overlap",
                    "goal": "Smooth drawer close",
                    "result": "Reproduced on mobile viewport.",
                },
            ]
            (ops / "tickets.json").write_text(json.dumps(tickets), encoding="utf-8")

            ts_digest = build_release_feedback_digest(ops, "truesight", "1.0.0")
            self.assertEqual(ts_digest["verified_bugs_count"], 1)
            self.assertEqual(ts_digest["pending_review_bugs_count"], 1)
            self.assertEqual(ts_digest["verified_bugs"][0]["ticket_ids"], ["BUG-101", "BUG-102"])

            calls: list[tuple[str, str]] = []

            def _fake_gh_create(repo: str, token: str, title: str, body: str, labels: list[str]) -> dict:
                calls.append((repo, title))
                num = 10 + len(calls)
                return {"number": num, "html_url": f"https://github.com/{repo}/issues/{num}"}

            with patch("plugins.org_proactive.release_feedback_digest._create_github_issue", side_effect=_fake_gh_create):
                s_ts = sync_verified_bugs_to_github(ops, "truesight", "1.0.0", github_token="gh_tok_test")
                self.assertEqual(s_ts["mode"], "live")
                self.assertEqual(s_ts["created_count"], 1)
                self.assertEqual(s_ts["created"][0]["repo"], "ExampleOrg/TrueSight")

                # Re-running sync must be idempotent (0 new GitHub Issues created)
                s_ts_again = sync_verified_bugs_to_github(ops, "truesight", "1.0.0", github_token="gh_tok_test")
                self.assertEqual(s_ts_again["created_count"], 0)
                self.assertEqual(s_ts_again["already_synced_count"], 1)

                # Syncing truemem routes strictly to ExampleOrg/TrueMem
                s_tm = sync_verified_bugs_to_github(ops, "truemem", "6.9.0", github_token="gh_tok_test")
                self.assertEqual(s_tm["created_count"], 1)
                self.assertEqual(s_tm["created"][0]["repo"], "ExampleOrg/TrueMem")

            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[0][0], "ExampleOrg/TrueSight")
            self.assertEqual(calls[1][0], "ExampleOrg/TrueMem")

    def test_cloud_dev_inbox_poll_and_ack_routes_ideas_and_verified_bugs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td) / "ops_memory"
            self._seed_ops_roster(ops)
            tickets = [
                {
                    "id": "IDEA-01",
                    "created_by": "tester_2",
                    "to": "coordinator",
                    "state": "open",
                    "ticket_ref": "#IDEA-TRUESIGHT",
                    "title": "Add domain allowlist filter to web_search",
                    "goal": "Support optional allowed_domains array in web_search tool",
                },
                {
                    "id": "IDEA-L2",
                    "created_by": "tester_3",
                    "to": "boss",
                    "needs_boss": True,
                    "state": "needs_boss",
                    "ticket_ref": "#IDEA-TRUEMEM",
                    "title": "Purchase commercial proxy plan",
                    "goal": "Requires card payment",
                },
                {
                    "id": "BUG-301",
                    "created_by": "tester_4",
                    "to": "coordinator",
                    "reviewer": "auditor_1",
                    "state": "done",
                    "ticket_ref": "#BUG-TRUEMEM-V690",
                    "title": "Mobile filter badge wraps on 360px width",
                    "goal": "Keep badge single-line",
                    "result": "Reproduced by auditor_1",
                },
                {
                    "id": "BUG-UNVERIFIED",
                    "created_by": "tester_5",
                    "to": "coordinator",
                    "reviewer": "auditor_1",
                    "state": "open",
                    "ticket_ref": "#BUG-TRUEMEM-V690",
                    "title": "Unverified draft bug",
                    "goal": "Pending review",
                },
                {
                    "id": "BUG-FIXED-EN",
                    "created_by": "tester_2",
                    "to": "coordinator",
                    "reviewer": "auditor_1",
                    "state": "done",
                    "ticket_ref": "#BUG-TRUESIGHT-V110",
                    "title": "Cache TTL zero bug already fixed",
                    "goal": "Fix ttl=0",
                    "result": "Fixed in v1.1.2 (commit abc1234, 19/19 tests green) and published.",
                },
                {
                    "id": "IDEA-CANCELLED",
                    "created_by": "tester_2",
                    "to": "coordinator",
                    "state": "cancelled",
                    "ticket_ref": "#IDEA-TRUESIGHT",
                    "title": "Cancelled experiment",
                    "goal": "Do not dispatch",
                },
            ]
            (ops / "tickets.json").write_text(json.dumps(tickets), encoding="utf-8")

            st_p, _, b_p = dispatch_v1_http(
                ops, "GET", "/v1/releases/inbox-poll", "", {}, b"", web_user="local_coord", is_bot_token=True
            )  # type: ignore[misc]
            self.assertEqual(st_p, 200)
            doc = json.loads(b_p.decode("utf-8"))
            self.assertTrue(doc["has_new"])
            self.assertEqual(doc["total_new"], 2)
            self.assertEqual(len(doc["by_project"]["truesight"]), 1)
            self.assertEqual(doc["by_project"]["truesight"][0]["kind"], "owner_idea")
            self.assertEqual(len(doc["by_project"]["truemem"]), 1)
            self.assertEqual(doc["by_project"]["truemem"][0]["kind"], "verified_bug")

            # Ordinary worker cannot ACK inbox items (403)
            st_deny, _, _ = dispatch_v1_http(
                ops,
                "POST",
                "/v1/releases/inbox-ack",
                "",
                {},
                json.dumps({"item_keys": doc["item_keys"]}).encode("utf-8"),
                web_user="tester_1",
                is_bot_token=True,
            )  # type: ignore[misc]
            self.assertEqual(st_deny, 403)

            # Coordinator / owner ACKs delivered items -> next poll returns has_new=False (0-Token silent)
            st_ack, _, _ = dispatch_v1_http(
                ops,
                "POST",
                "/v1/releases/inbox-ack",
                "",
                {},
                json.dumps({"item_keys": doc["item_keys"]}).encode("utf-8"),
                web_user="owner",
                is_bot_token=False,
            )  # type: ignore[misc]
            self.assertEqual(st_ack, 200)

            _, _, b_p2 = dispatch_v1_http(
                ops, "GET", "/v1/releases/inbox-poll", "", {}, b"", web_user="owner", is_bot_token=False
            )  # type: ignore[misc]
            doc2 = json.loads(b_p2.decode("utf-8"))
            self.assertFalse(doc2["has_new"])
            self.assertEqual(doc2["total_new"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
