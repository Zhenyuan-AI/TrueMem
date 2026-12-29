#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for TrueMem V4.0 Universal Connectors (18 local AI tools + multi-format upload parser)
and TrueMemBackend commercial cold-start resilience.
All test fixtures use strictly generic synthetic strings (zero personal/business/drive hardcoding).
"""

from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import truemem_ui as tui  # noqa: E402
import universal_connectors as uconn  # noqa: E402


class TestUniversalConnectors(unittest.TestCase):
    def test_catalog_has_18_mainstream_tools(self) -> None:
        specs = uconn.get_connector_specs()
        self.assertEqual(len(specs), 18)
        ids = {s["id"] for s in specs}
        for must_have in (
            "workbuddy",
            "antigravity",
            "codex",
            "dsh",
            "openclaw",
            "memorysql",
            "claude_code",
            "cursor",
            "windsurf",
            "vscode_copilot",
            "cline",
            "roo_code",
            "gemini_cli",
            "aider",
            "continue_dev",
            "opencode",
            "trae",
            "lm_studio",
        ):
            self.assertIn(must_have, ids)

    def test_claude_code_and_cursor_vscdb_and_copilot_and_aider(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"
            with astore.ArchiveStore(db_path) as st:
                # 1. Claude Code JSONL with tool_use & tool_result error
                cc_dir = root / "cc_projects" / "demo_proj"
                cc_dir.mkdir(parents=True)
                cc_file = cc_dir / "sess_alpha.jsonl"
                cc_lines = [
                    json.dumps(
                        {
                            "type": "user",
                            "timestamp": "2026-06-15T10:00:00Z",
                            "cwd": "/workspace/sample_app",
                            "message": {"role": "user", "content": "Please inspect my API key sk-proj-1234567890abcdef123456"},
                        }
                    ),
                    json.dumps(
                        {
                            "type": "assistant",
                            "timestamp": "2026-06-15T10:00:05Z",
                            "message": {
                                "role": "assistant",
                                "content": [
                                    {"type": "text", "text": "Checking the configuration file now."},
                                    {"type": "tool_use", "name": "read_file", "input": {"path": "config.json"}},
                                    {"type": "tool_result", "is_error": True, "content": "File not found"},
                                ],
                            },
                        }
                    ),
                ]
                cc_file.write_text("\n".join(cc_lines), encoding="utf-8")
                r_cc = uconn.ingest_claude_code_jsonl(st, root / "cc_projects", full=True)
                self.assertEqual(r_cc["kept"], 1)

                # 2. Cursor state.vscdb SQLite
                cur_dir = root / "cursor_ws" / "abc123"
                cur_dir.mkdir(parents=True)
                vdb = cur_dir / "state.vscdb"
                c_conn = sqlite3.connect(str(vdb))
                c_conn.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
                chat_payload = {
                    "tabs": [
                        {
                            "tabId": "tab_001",
                            "chatTitle": "Refactor cache layer",
                            "createdAt": 1781517600000,
                            "bubbles": [
                                {"type": "user", "text": "How should we structure the local cache?"},
                                {"type": "ai", "text": "Use an LRU cache with explicit invalidation."},
                            ],
                        }
                    ]
                }
                c_conn.execute(
                    "INSERT INTO ItemTable (key, value) VALUES (?, ?)",
                    ("workbench.panel.aichat.view.aichat.chatdata", json.dumps(chat_payload)),
                )
                c_conn.commit()
                c_conn.close()
                r_cur = uconn._extract_vscdb_chats(vdb, "Cursor", "Cursor/state.vscdb", st, full=True)
                self.assertEqual(r_cur["kept"], 1)

                # 3. VS Code Copilot Chat JSON
                cop_dir = root / "vscode_ws" / "ws_01" / "chatSessions"
                cop_dir.mkdir(parents=True)
                (cop_dir / "session_01.json").write_text(
                    json.dumps(
                        {
                            "creationDate": 1781604000000,
                            "requests": [
                                {
                                    "timestamp": 1781604001000,
                                    "message": {"text": "Write a unit test for the parser."},
                                    "response": [{"value": "Here is a clean unittest class."}],
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                r_cop = uconn.ingest_vscode_copilot_json(st, root / "vscode_ws", full=True)
                self.assertEqual(r_cop["kept"], 1)

                # 4. Aider Markdown history
                aider_md = root / ".aider.chat.history.md"
                aider_md.write_text(
                    "# aider chat started at 2026-06-18 09:30:00\n\n#### Add retry backoff\n\nImplemented exponential backoff cleanly.\n",
                    encoding="utf-8",
                )
                r_aid = uconn.ingest_aider_markdown(st, aider_md, full=True)
                self.assertEqual(r_aid["kept"], 1)

                # Verify PII masking on Claude Code secret
                hits = st.search_verbatim("sk-proj-1234567890abcdef123456")
                self.assertEqual(len(hits), 0)
                stats = st.get_stats()
                self.assertEqual(stats["sessions"], 4)
                self.assertGreaterEqual(stats["agent_traces"], 2)

    def test_upload_chatgpt_claude_and_markdown_exports(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"

            # 1. ChatGPT official export ZIP (mapping tree)
            cgpt_zip = root / "chatgpt_export.zip"
            cgpt_data = [
                {
                    "id": "conv_cgpt_01",
                    "title": "Distributed Consensus Notes",
                    "create_time": 1781700000,
                    "current_node": "n2",
                    "mapping": {
                        "n0": {"id": "n0", "parent": None, "children": ["n1"], "message": None},
                        "n1": {
                            "id": "n1",
                            "parent": "n0",
                            "children": ["n2"],
                            "message": {
                                "author": {"role": "user"},
                                "create_time": 1781700010,
                                "content": {"parts": ["Explain Raft leader election concisely."]},
                            },
                        },
                        "n2": {
                            "id": "n2",
                            "parent": "n1",
                            "children": [],
                            "message": {
                                "author": {"role": "assistant"},
                                "create_time": 1781700020,
                                "content": {"parts": ["Followers start an election after a randomized timeout."]},
                            },
                        },
                    },
                }
            ]
            with zipfile.ZipFile(cgpt_zip, "w") as zf:
                zf.writestr("conversations.json", json.dumps(cgpt_data))

            res1 = uconn.ingest_uploaded_file(cgpt_zip, db_path=db_path)
            self.assertTrue(res1["ok"])
            self.assertIn("ChatGPT", res1["detected_format"])
            self.assertEqual(res1["sessions_imported"], 1)
            self.assertEqual(res1["messages_imported"], 2)

            # 2. Claude.ai official export ZIP (chat_messages)
            clai_zip = root / "claude_export.zip"
            clai_data = [
                {
                    "uuid": "conv_claude_01",
                    "name": "Architecture Review Checklist",
                    "created_at": "2026-06-19T08:00:00Z",
                    "chat_messages": [
                        {"sender": "human", "text": "Review our modular plugin boundary.", "created_at": "2026-06-19T08:00:01Z"},
                        {"sender": "assistant", "text": "Keep core storage decoupled from transport adapters.", "created_at": "2026-06-19T08:00:08Z"},
                    ],
                }
            ]
            with zipfile.ZipFile(clai_zip, "w") as zf:
                zf.writestr("conversations.json", json.dumps(clai_data))

            res2 = uconn.ingest_uploaded_file(clai_zip, db_path=db_path)
            self.assertTrue(res2["ok"])
            self.assertIn("Claude.ai", res2["detected_format"])
            self.assertEqual(res2["sessions_imported"], 1)

            # 3. Markdown external upload note
            ext_md = root / "reading_notes_2026-06-20.md"
            ext_md.write_text("# Systems Design Notes\n\nEvent sourcing keeps an immutable log of state transitions.\n", encoding="utf-8")
            res3 = uconn.ingest_uploaded_file(ext_md, db_path=db_path, is_external_upload=True)
            self.assertTrue(res3["ok"])
            self.assertEqual(res3["sessions_imported"], 1)

            with astore.ArchiveStore(db_path, read_only=True) as st:
                self.assertEqual(st.get_stats()["sessions"], 3)
                ext_cnt = st.conn.execute("SELECT COUNT(*) FROM sessions WHERE is_external_upload = 1").fetchone()[0]
                self.assertEqual(ext_cnt, 1)

    def test_commercial_cold_start_empty_directory_and_upload(self) -> None:
        """Brand-new user directory with NO database must boot cleanly and accept immediate drag-and-drop uploads."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            backend = tui.TrueMemBackend(
                db_path=root / "knowledge" / "lossless_archive.db",
                vault_dir=root / "vault",
                ops_memory_dir=root / "ops_memory",
                pc_audit_json=root / "knowledge" / "pc_audit.json",
                registry_json=root / "knowledge" / "registry.json",
                portable_mcp_json=root / "output" / "mcp.json",
                inbox_dir=root / "inbox",
                custom_dirs_file=root / "knowledge" / "custom_dirs.json",
            )

            ov = backend.get_overview()
            self.assertTrue(ov["cold_start"])
            self.assertEqual(ov["stats"]["sessions"], 0)

            rings = backend.get_timeline_rings()
            self.assertEqual(rings["total_items"], 0)

            snaps = backend.list_snapshots()
            self.assertEqual(snaps["total"], 0)

            srch = backend.search_verbatim("anything")
            self.assertEqual(srch["count"], 0)

            det = backend.get_connectors_detect()
            self.assertEqual(det["total_supported_local_tools"], 18)

            # Drag-and-drop upload a generic conversation JSON directly on cold start
            sample_json = json.dumps(
                {
                    "title": "First Cold-Start Conversation",
                    "messages": [
                        {"role": "user", "content": "Hello local memory archive!"},
                        {"role": "assistant", "content": "Welcome aboard, stored 100% locally."},
                    ],
                }
            ).encode("utf-8")
            up = backend.upload_and_ingest_file("first_chat.json", sample_json, is_external_upload=False)
            self.assertTrue(up["ok"])
            self.assertEqual(up["sessions_imported"], 1)

            ov2 = backend.get_overview()
            self.assertFalse(ov2["cold_start"])
            self.assertEqual(ov2["stats"]["sessions"], 1)

            # Custom directory add & remove
            cdir = root / "my_notes"
            cdir.mkdir()
            add_r = backend.manage_custom_dir("add", str(cdir))
            self.assertTrue(add_r["ok"])
            self.assertEqual(len(add_r["custom_dirs"]), 1)
            rm_r = backend.manage_custom_dir("remove", add_r["custom_dirs"][0])
            self.assertTrue(rm_r["ok"])
            self.assertEqual(len(rm_r["custom_dirs"]), 0)


if __name__ == "__main__":
    unittest.main()
