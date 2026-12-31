#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression suite for v6.14.1 audit fixes:
1. O1 storage fail-closed schema flavor validation (OpsRepository vs DualWriteAdapter/HotReadIndex);
2. HOT_RULES active MCP tool reference verifier;
3. Canonical public release mirror (.gitignore inclusion, manifest metadata, README sync);
4. Cloud-to-local dev inbox routing (exclude cloud organ coordinators & standing audit duties,
   resolve #BUG-<PROJECT>-<TAG> prefix, dynamic project aliases without hardcoding).
"""

from __future__ import annotations

import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from plugins.org_proactive.cloud_inbox_queue import _dev_inbox_handles, poll_cloud_dev_inbox
from plugins.org_proactive.release_hub import register_release_bundle
from plugins.org_proactive.rules_sync import validate_hot_rules_tool_refs
from plugins.storage_tenant.dual_write_adapter import DualWriteAdapter
from plugins.storage_tenant.hot_read_index import HotReadIndex
from plugins.storage_tenant.repository import OpsRepository
from plugins.storage_tenant.schema import SchemaMismatchError


class TestV6141AuditFixes(unittest.TestCase):
    def test_o1_fail_closed_when_ops_and_dual_write_share_same_db(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "shared.db"
            repo = OpsRepository(db_path)
            try:
                repo.upsert_ticket("t1", {"id": "ID-1", "to": "w1", "state": "open"})
            finally:
                repo.close()

            dw = DualWriteAdapter(json_writer=lambda k, r: None, sqlite_path=str(db_path), enabled=True)
            with self.assertRaises(SchemaMismatchError):
                dw.write_ticket({
                    "ticket_id": "ID-2",
                    "tenant_id": "t1",
                    "state": "open",
                    "created_at": "2026-12-30T00:00:00+08:00",
                    "updated_at": "2026-12-30T00:00:00+08:00",
                })

            hr = HotReadIndex(sqlite_path=str(db_path), enabled=True, dual_write_enabled=True)
            with self.assertRaises(SchemaMismatchError):
                hr.ensure_schema()

    def test_o1_fail_closed_reverse_order_dual_write_then_ops(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "mirror.db"
            dw = DualWriteAdapter(json_writer=lambda k, r: None, sqlite_path=str(db_path), enabled=True)
            res = dw.write_ticket({
                "ticket_id": "ID-10",
                "tenant_id": "t1",
                "state": "open",
                "created_at": "2026-12-30T00:00:00+08:00",
                "updated_at": "2026-12-30T00:00:00+08:00",
            })
            self.assertTrue(res.sqlite_written)
            with self.assertRaises(SchemaMismatchError):
                OpsRepository(db_path)

    def test_hot_rules_tool_ref_validator_catches_dead_tools_and_allows_retired_notes(self) -> None:
        live_tools = {"archive_write_memory", "archive_write_document", "archive_import_batch", "bus_poll"}
        bad_rules = "## [R-001]\n请调用 `archive_ingest_dialogue` 与 `archive_write_memory` 提交原文。\n"
        r_bad = validate_hot_rules_tool_refs(bad_rules, live_tools)
        self.assertFalse(r_bad["ok"])
        self.assertEqual([m["tool"] for m in r_bad["missing"]], ["archive_ingest_dialogue"])

        good_rules = (
            "## [R-001]\n"
            "请调用 `archive_write_memory` 或 `archive_write_document` 提交原文。\n"
            "（历史旧名 `archive_ingest_dialogue` 已退役，勿调用。）\n"
        )
        r_good = validate_hot_rules_tool_refs(good_rules, live_tools)
        self.assertTrue(r_good["ok"])
        self.assertEqual(r_good["missing"], [])

    def test_release_mirror_includes_gitignore_and_refreshes_readme(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ops = root / "ops_memory"
            ws = root / "workspaces"
            ops.mkdir()
            ws.mkdir()
            tar_p = root / "bundle.tar.gz"
            src_dir = root / "src"
            (src_dir / "templates").mkdir(parents=True)
            (src_dir / "templates" / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
            (src_dir / "scripts").mkdir(parents=True)
            (src_dir / "scripts" / "truemem_ui.py").write_text("# " + ("x" * 600_000) + "\n", encoding="utf-8")
            (src_dir / "VERSION").write_text("6.14.3\n", encoding="utf-8")
            (src_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
            with tarfile.open(tar_p, "w:gz") as tf:
                for fp in sorted(src_dir.rglob("*")):
                    if fp.is_file():
                        tf.add(fp, arcname=fp.relative_to(src_dir).as_posix())

            register_release_bundle(
                ops,
                project_id="demo_core",
                manifest={"project_id": "demo_core", "version": "6.14.3", "display_name": "Demo Core"},
                bundle_bytes=tar_p.read_bytes(),
            )
            mirror_dir = ws / "_public" / "代码仓" / "demo_core"
            self.assertTrue((mirror_dir / "templates" / ".gitignore").is_file())
            self.assertTrue((mirror_dir / "scripts" / "truemem_ui.py").is_file())
            manifest = json.loads((mirror_dir / "_MANIFEST.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["mirror_role"], "canonical_release_mirror")
            self.assertIn("templates/.gitignore", manifest["files"])
            self.assertIn("scripts/truemem_ui.py", manifest["files"])
            self.assertTrue(manifest.get("excluded_policy"))
            self.assertIsInstance(manifest.get("excluded_files"), list)
            readme = (ws / "_public" / "代码仓" / "README.md").read_text(encoding="utf-8")
            self.assertIn("demo_core", readme)
            self.assertIn("canonical_release_mirror", readme)

    def test_pr_pipeline_oversize_message_matches_1mb_constant(self) -> None:
        from scripts import pr_pipeline
        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "workspaces"
            (ws / "_public" / "代码仓" / "Demo").mkdir(parents=True)
            pr_dir = ws / "worker-a" / "pr" / "Demo" / "huge_pr"
            pr_dir.mkdir(parents=True)
            (pr_dir / "PR_DESC.md").write_text("# test\n", encoding="utf-8")
            (pr_dir / "huge.py").write_text("x" * (pr_pipeline.MAX_MIRROR_FILE_BYTES + 10), encoding="utf-8")
            res = pr_pipeline.validate_pr_submission(ws, bot="worker-a", project_name="Demo", pr_name="huge_pr")
            self.assertFalse(res["ok"])
            joined = " ".join(res.get("issues") or [])
            self.assertIn("1MB", joined)
            self.assertNotIn("512KB", joined)

    def test_cloud_inbox_queue_excludes_cloud_coordinators_and_resolves_bug_prefix_and_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops = Path(td)
            (ops / "member_meta.json").write_text(
                json.dumps({
                    "local_coord": {"tier": "coordinator", "department": "K0-底盘与总装合并部", "role": "总装架构师"},
                    "cloud_o3": {"tier": "coordinator", "department": "O3-诊断与审计部", "role": "审计组长"},
                    "cloud_exec": {"tier": "executor", "department": "O1-存储部", "role": "开发"},
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (ops / "release_projects.json").write_text(
                json.dumps({
                    "version": 1,
                    "projects": {
                        "truemem": {"project_id": "truemem", "display_name": "Core Hub"},
                        "search_node": {"project_id": "search_node", "display_name": "Search Node", "aliases": ["search_mcp", "spider_edge"]},
                    },
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            dev_handles = _dev_inbox_handles(ops)
            self.assertIn("local_coord", dev_handles)
            self.assertNotIn("cloud_o3", dev_handles)

            tickets = [
                # Standing audit assigned to cloud coordinator MUST NOT bounce to local dev
                {
                    "id": "T-AUD-1",
                    "ticket_ref": "#AUDIT-LONG-TERM-LOCAL",
                    "title": "[长期本地透明审计] 排查漏洞",
                    "state": "open",
                    "to": "cloud_o3",
                    "created_by": "boss",
                    "is_persistent_duty": True,
                },
                # Sub-tagged #BUG-TRUEMEM-AUDIT MUST resolve to registered project 'truemem'
                {
                    "id": "T-BUG-1",
                    "ticket_ref": "#BUG-TRUEMEM-AUDIT",
                    "title": "[审计漏洞] 假闭环",
                    "state": "open",
                    "to": "local_coord",
                    "created_by": "cloud_o3",
                },
                # Executor bug peer-verified by cloud_o3 (done, NOT local_coord) MUST route to truemem!
                {
                    "id": "T-BUG-2",
                    "ticket_ref": "#BUG-TRUEMEM",
                    "title": "[审计漏洞] O1双表冲突",
                    "state": "done",
                    "to": "local_coord",
                    "created_by": "cloud_exec",
                    "reviewer": "cloud_o3",
                    "updated_by": "cloud_o3",
                    "result": "独立复现成立，待本地处理",
                },
                # Dynamic alias routing without hardcoded project names
                {
                    "id": "T-IDEA-1",
                    "ticket_ref": "#IDEA-OPS",
                    "title": "升级 spider_edge 采集通道",
                    "state": "open",
                    "to": "local_coord",
                    "created_by": "cloud_o3",
                },
            ]
            (ops / "tickets.json").write_text(json.dumps(tickets, ensure_ascii=False), encoding="utf-8")
            res = poll_cloud_dev_inbox(ops)
            by_proj = res["by_project"]
            self.assertNotIn("truemem-audit", by_proj)
            tm_ids = [tid for it in by_proj.get("truemem", []) for tid in (it.get("ticket_ids") or [it.get("ticket_id")])]
            self.assertIn("T-BUG-1", tm_ids)
            self.assertIn("T-BUG-2", tm_ids)
            self.assertNotIn("T-AUD-1", tm_ids)
            sn_ids = [it.get("ticket_id") for it in by_proj.get("search_node", [])]
            self.assertIn("T-IDEA-1", sn_ids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
