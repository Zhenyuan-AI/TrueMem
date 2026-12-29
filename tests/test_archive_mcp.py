#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立台架单测：m2_archive_mcp.py（Windows 二进制 LF 帧协议、notification 静默、分页检索、--blind-mode 硬拦截、规则命中日志）。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
MCP_SCRIPT = SCRIPTS_DIR / "m2_archive_mcp.py"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402


class TestArchiveMCP(unittest.TestCase):
    def _seed_env(self, root: Path) -> tuple[Path, Path]:
        db_path = root / "archive.db"
        ops_dir = root / "ops_memory"
        ops_dir.mkdir(parents=True, exist_ok=True)
        (ops_dir / "HOT_RULES.md").write_text(
            "# Active Hot Rules\n\n- [R-001] Always check schema first.\n- [R-002] Never write Dream notes inside vault.\n",
            encoding="utf-8",
        )
        with astore.ArchiveStore(db_path) as st:
            st.upsert_session(
                session_id="mcp_s1",
                source_platform="Antigravity",
                source_bucket="Antigravity",
                date_str="2026-12-16",
                title="原型硬件验证会话",
                turn_count=2,
            )
            st.replace_session_messages(
                "mcp_s1",
                [
                    {"turn_no": 1, "role": "user", "ts": "2026-12-16 10:00:00", "content": "请复核原型硬件规格"},
                    {"turn_no": 2, "role": "assistant", "ts": "2026-12-16 10:00:10", "content": "已确认硬件原型方案"},
                ],
            )
            st.replace_session_traces(
                "mcp_s1",
                [{"seq": 1, "trace_kind": "tool_error", "tool_name": "run_command", "is_error": True, "error_preview": "exit 1"}],
            )
            st.commit()
        return db_path, ops_dir

    def _run_rpc_batch(self, db_path: Path, ops_dir: Path, requests: list[dict], blind_mode: bool = False) -> tuple[bytes, list[dict]]:
        cmd = [sys.executable, "-u", "-X", "utf8", str(MCP_SCRIPT), "--db-path", str(db_path), "--ops-memory-dir", str(ops_dir)]
        if blind_mode:
            cmd.append("--blind-mode")
        payload = ("\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n").encode("utf-8")
        proc = subprocess.run(cmd, input=payload, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 0, msg=proc.stderr.decode("utf-8", "replace"))
        # Windows 二进制 stdout 严禁注入 \r\n
        self.assertNotIn(b"\r\n", proc.stdout)
        lines = [ln for ln in proc.stdout.decode("utf-8").split("\n") if ln.strip()]
        return proc.stdout, [json.loads(ln) for ln in lines]

    def test_stdio_protocol_tools_and_rule_usage_log(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path, ops_dir = self._seed_env(Path(td))
            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},  # notification: 绝不能回包
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "archive_search_verbatim", "arguments": {"query": "原型"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "archive_get_turns", "arguments": {"session_id": "mcp_s1", "start_turn": 1, "limit": 5}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "archive_get_hot_rules", "arguments": {"ide_name": "antigravity"}}},
            ]
            _, resps = self._run_rpc_batch(db_path, ops_dir, reqs, blind_mode=False)
            # 6 条输入含 1 条 notification -> 必须精确返回 5 条响应
            self.assertEqual(len(resps), 5)
            self.assertEqual([r["id"] for r in resps], [1, 2, 3, 4, 5])

            tool_names = [t["name"] for t in resps[1]["result"]["tools"]]
            self.assertIn("archive_search_verbatim", tool_names)
            self.assertIn("archive_get_hot_rules", tool_names)

            search_body = json.loads(resps[2]["result"]["content"][0]["text"])
            self.assertEqual(search_body["count"], 2)

            turns_body = json.loads(resps[3]["result"]["content"][0]["text"])
            self.assertEqual(turns_body["returned_turns"], 2)

            hot_body = json.loads(resps[4]["result"]["content"][0]["text"])
            self.assertEqual(hot_body["logged_rules"], ["R-001", "R-002"])

            with astore.ArchiveStore(db_path, read_only=True) as st:
                counts = st.get_rule_usage_counts(days=7)
                self.assertEqual(counts.get("R-001"), 1)
                self.assertEqual(counts.get("R-002"), 1)

    def test_blind_mode_hides_and_blocks_hot_rules(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path, ops_dir = self._seed_env(Path(td))
            reqs = [
                {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "archive_get_hot_rules", "arguments": {}}},
            ]
            _, resps = self._run_rpc_batch(db_path, ops_dir, reqs, blind_mode=True)
            tool_names = [t["name"] for t in resps[0]["result"]["tools"]]
            self.assertNotIn("archive_get_hot_rules", tool_names)
            self.assertIn("error", resps[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
