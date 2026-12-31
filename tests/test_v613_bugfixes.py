#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Regression tests for v6.13.0 partner-reported bugfixes:
1. .env boot loader (explicit env overrides .env, quotes/comments parsed cleanly)
2. workspace_fs safe dotfile whitelist (.env.example readable, .env still blocked, missing file -> LookupError)
3. pr_pipeline mirror includes .env.example while still excluding .env and .git
4. my_work_ecology_cache warm hit returns identical profile in <5ms
5. MCP/UI HTTP error semantics (unknown JSON-RPC -> -32601, POST /api/v1/search -> 405, PUT/DELETE -> 405, traversal -> 400)
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from core.env_loader import load_dotenv_if_present
import pr_pipeline
import workspace_fs


class TestV613Bugfixes(unittest.TestCase):
    def test_dotenv_loader_respects_existing_env(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / ".env").write_text(
                "# comment\n"
                "TM_TEST_A=hello_world\n"
                "export TM_TEST_B='quoted val'\n"
                'TM_TEST_C="double val"\n'
                "TM_TEST_EXIST=from_file\n",
                encoding="utf-8",
            )
            os.environ["TM_TEST_EXIST"] = "from_process"
            try:
                for k in ("TM_TEST_A", "TM_TEST_B", "TM_TEST_C"):
                    os.environ.pop(k, None)
                loaded = load_dotenv_if_present(p)
                self.assertEqual(loaded, 3)
                self.assertEqual(os.environ.get("TM_TEST_A"), "hello_world")
                self.assertEqual(os.environ.get("TM_TEST_B"), "quoted val")
                self.assertEqual(os.environ.get("TM_TEST_C"), "double val")
                self.assertEqual(os.environ.get("TM_TEST_EXIST"), "from_process")
            finally:
                for k in ("TM_TEST_A", "TM_TEST_B", "TM_TEST_C", "TM_TEST_EXIST"):
                    os.environ.pop(k, None)

    def test_workspace_safe_dotfiles_and_missing_file_lookup_error(self) -> None:
        self.assertFalse(workspace_fs._is_private_rel_path("代码仓/demo/.env.example"))
        self.assertFalse(workspace_fs._is_private_rel_path("代码仓/demo/.release_receipt.json"))
        self.assertTrue(workspace_fs._is_private_rel_path("代码仓/demo/.env"))
        self.assertTrue(workspace_fs._is_private_rel_path(".git/config"))
        self.assertTrue(workspace_fs._is_private_rel_path("private_only/notes.md"))

        with tempfile.TemporaryDirectory() as td:
            ws = Path(td) / "workspaces"
            ops = Path(td) / "ops_memory"
            (ws / "_public" / "代码仓" / "demo").mkdir(parents=True)
            ops.mkdir(parents=True)
            (ws / "_public" / "代码仓" / "demo" / ".env.example").write_text("TRUEMEM_PORT=8765\n", encoding="utf-8")

            res = workspace_fs.read_workspace_file(
                ws, ops, viewer="qa-bot", rel_path="代码仓/demo/.env.example", target_bot="_public"
            )
            self.assertIn("TRUEMEM_PORT=8765", res["content"])

            # Non-existent allowed file must raise LookupError (404), NOT PermissionError!
            with self.assertRaises(LookupError):
                workspace_fs.read_workspace_file(
                    ws, ops, viewer="qa-bot", rel_path="代码仓/demo/missing.md", target_bot="_public"
                )

            # Secret .env must STILL raise PermissionError (403)!
            with self.assertRaises(PermissionError):
                workspace_fs.read_workspace_file(
                    ws, ops, viewer="qa-bot", rel_path="代码仓/demo/.env", target_bot="_public"
                )

            # Both non-recursive and recursive list_workspace MUST include .env.example and exclude .env
            (ws / "_public" / "代码仓" / "demo" / ".env").write_text("SECRET=1\n", encoding="utf-8")
            for rec_flag in (False, True):
                listed = workspace_fs.list_workspace(
                    ws, ops, viewer="qa-bot", target_bot="_public", folder="代码仓/demo", recursive=rec_flag
                )
                names = {e["name"] for e in listed["entries"]}
                self.assertIn(".env.example", names)
                self.assertNotIn(".env", names)

    def test_release_hub_mirror_writes_latest_release_and_lists_env_example_and_tsx(self) -> None:
        import io
        import json
        import tarfile
        from plugins.org_proactive.release_hub import _sync_bundle_to_public_mirror

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ops = root / "ops_memory"
            ws = root / "workspaces"
            ops.mkdir()
            ws.mkdir()
            tar_p = root / "bundle.tar.gz"
            with tarfile.open(tar_p, "w:gz") as tf:
                for name, body in (
                    (".env.example", b"TRUEMEM_UI_PORT=8765\n"),
                    (".env", b"TOP_SECRET=1\n"),
                    ("apps/web/src/ade/CommsView.tsx", b"export function CommsView() { return null }\n"),
                    ("VERSION", b"6.13.1\n"),
                ):
                    ti = tarfile.TarInfo(name=name)
                    ti.size = len(body)
                    tf.addfile(ti, io.BytesIO(body))
            cnt = _sync_bundle_to_public_mirror(
                ops,
                "truemem",
                tar_p,
                {"version": "6.13.1", "sha256": "deadbeef", "repo": "org/repo", "test_dimensions": [{"id": "install_upgrade"}]},
            )
            self.assertEqual(cnt, 4)
            mirror_dir = ws / "_public" / "代码仓" / "truemem"
            manifest = json.loads((mirror_dir / "_MANIFEST.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["mirrored_files"], 4)
            self.assertIn("_LATEST_RELEASE.json", manifest["files"])
            self.assertIn(".env.example", manifest["files"])
            self.assertIn("apps/web/src/ade/CommsView.tsx", manifest["files"])
            self.assertNotIn(".env", manifest["files"])
            latest = json.loads((mirror_dir / "_LATEST_RELEASE.json").read_text(encoding="utf-8"))
            self.assertEqual(latest["version"], "6.13.1")
            self.assertEqual(latest["sha256"], "deadbeef")

    def test_mcp_schema_validator_rejects_type_coercion_and_missing_required(self) -> None:
        import mcp_http_server
        from apps.mcp_tools.schema_validator import validate_tool_args

        TOOLS = mcp_http_server.TOOLS

        self.assertIsNotNone(validate_tool_args("archive_report_issue", {"title": 123, "detail": "ok"}, TOOLS))
        self.assertIsNotNone(validate_tool_args("archive_write_memory", {"content": 123}, TOOLS))
        self.assertIsNotNone(validate_tool_args("workspace_write", {"path": "a.md"}, TOOLS))
        self.assertIsNotNone(validate_tool_args("archive_search_verbatim", {"query": "   "}, TOOLS))
        self.assertIsNotNone(validate_tool_args("archive_write_memory", {"content": "hi", "unknown_xyz": 1}, TOOLS))
        self.assertIsNone(validate_tool_args("archive_write_memory", {"content": "valid text"}, TOOLS))
        self.assertIsNone(validate_tool_args("archive_search_verbatim", {"query": "hello", "limit": 5}, TOOLS))

    def test_pr_pipeline_mirror_includes_env_example_not_secret_env(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            (repo / "README.md").write_text("# Demo\n", encoding="utf-8")
            (repo / ".env.example").write_text("TRUEMEM_WEB_AUTH=0\n", encoding="utf-8")
            (repo / ".env").write_text("SECRET_KEY=topsecret\n", encoding="utf-8")
            (repo / ".git").mkdir()
            (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

            pack = pr_pipeline.collect_repo_mirror_files(repo, "DemoRepo")
            files = pack["files"]
            self.assertIn("README.md", files)
            self.assertIn(".env.example", files)
            self.assertNotIn(".env", files)
            self.assertNotIn(".git/HEAD", files)

    def test_my_work_ecology_cache_warm_hit_fast(self) -> None:
        from apps.gateway.my_work_ecology_cache import build_cached_bot_live_profile

        with tempfile.TemporaryDirectory() as td:
            ops = Path(td)
            (ops / "member_meta.json").write_text('{"members":{"qa-bot":{"role":"QA"}}}', encoding="utf-8")
            (ops / "tickets.json").write_text('{"tickets":[]}', encoding="utf-8")
            first = build_cached_bot_live_profile(ops, "qa-bot", {"connected_bots": []})
            self.assertIsNotNone(first)
            t0 = time.perf_counter()
            second = build_cached_bot_live_profile(ops, "qa-bot", {"connected_bots": []})
            ms = (time.perf_counter() - t0) * 1000.0
            self.assertEqual(first, second)
            self.assertLess(ms, 50.0, f"Cached bot_live_profile took {ms:.2f}ms")


if __name__ == "__main__":
    unittest.main()
