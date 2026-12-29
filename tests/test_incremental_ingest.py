#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立台架单测：M2 真增量摄取引擎（断点续读、截断重置、snapshot过滤、UUID合并、坏包容错、契约桥接）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import export_to_contracts as exp  # noqa: E402
import ingest_raw_sources as ing  # noqa: E402


class TestIncrementalIngest(unittest.TestCase):
    def test_workbuddy_append_partial_line_truncate_and_snapshot_skip(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wb_dir = root / "wb" / "projA"
            wb_dir.mkdir(parents=True)
            db_path = root / "archive.db"
            jl = wb_dir / "sess001.jsonl"

            lines1 = [
                json.dumps({"type": "ai-title", "aiTitle": "测试增量会话", "cwd": "/projA"}),
                json.dumps({"type": "file-history-snapshot", "files": [{"path": "fake/SKILL.md", "content": "should be skipped"}]}),
                json.dumps({"type": "message", "role": "user", "timestamp": 1765000000000, "content": "第一句讨论本地架构"}),
                json.dumps({"type": "function_call", "name": "read_file", "callId": "c1", "arguments": json.dumps({"path": "skills/demo/SKILL.md"})}),
                json.dumps({"type": "function_call_result", "callId": "c1", "status": "incomplete", "output": "permission denied"}),
                json.dumps({"type": "resend-fork-notice", "timestamp": 1765000002000}),
                json.dumps({"type": "message", "role": "assistant", "timestamp": 1765000003000, "content": "收到，开始排查"}),
            ]
            jl.write_text("\n".join(lines1) + "\n", encoding="utf-8")

            with astore.ArchiveStore(db_path) as store:
                st1 = {"raw": 0, "kept": 0, "filtered": 0, "skipped": 0, "appended": 0, "snapshots_skipped": 0}
                ing.ingest_workbuddy_jsonl(store, root / "wb", False, st1)
                self.assertEqual(st1["kept"], 1)
                self.assertEqual(st1["snapshots_skipped"], 1)

                sessions = store.iter_all_sessions()
                self.assertEqual(len(sessions), 1)
                sid = sessions[0]["id"]
                self.assertEqual(sessions[0]["turns"], 2)
                self.assertEqual(sessions[0]["error_count"], 1)
                self.assertEqual(sessions[0]["skill_read_count"], 1)
                self.assertEqual(sessions[0]["interrupted_count"], 1)

                # 第二次无变化：100% 跳过且 SSOT 记录不丢
                st2 = {"raw": 0, "kept": 0, "filtered": 0, "skipped": 0, "appended": 0, "snapshots_skipped": 0}
                ing.ingest_workbuddy_jsonl(store, root / "wb", False, st2)
                self.assertEqual(st2["skipped"], 1)
                self.assertEqual(st2["raw"], 0)
                self.assertEqual(len(store.iter_all_sessions()), 1)

                # 第三次追加 1 行完整消息 + 1 行未换行半截尾部
                with jl.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"type": "message", "role": "user", "timestamp": 1765000010000, "content": "追加的八字排盘需求"}) + "\n")
                    fh.write('{"type":"message","role":"assistant","content":"half-written')

                st3 = {"raw": 0, "kept": 0, "filtered": 0, "skipped": 0, "appended": 0, "snapshots_skipped": 0}
                ing.ingest_workbuddy_jsonl(store, root / "wb", False, st3)
                self.assertEqual(st3["appended"], 1)
                outline = store.get_session_outline(sid)
                self.assertEqual(outline["total_messages_stored"], 3)
                self.assertEqual(len(store.search_verbatim("八字")), 1)

                # 第四次文件截断轮转：自动重置并干净替换
                jl.write_text(
                    json.dumps({"type": "message", "role": "user", "timestamp": 1765000020000, "content": "全新轮转后的唯一消息"}) + "\n",
                    encoding="utf-8",
                )
                st4 = {"raw": 0, "kept": 0, "filtered": 0, "skipped": 0, "appended": 0, "snapshots_skipped": 0}
                ing.ingest_workbuddy_jsonl(store, root / "wb", False, st4)
                self.assertEqual(st4["appended"], 0)
                self.assertEqual(store.get_session_outline(sid)["total_messages_stored"], 1)
                self.assertEqual(len(store.search_verbatim("八字")), 0)
                self.assertEqual(len(store.search_verbatim("轮转")), 1)

    def test_openclaw_merge_antigravity_full_corrupt_zip_and_contract_bridge(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"

            # 1. OpenClaw 同 UUID 合并 (.jsonl + .trajectory.jsonl)
            oc_dir = root / "openclaw" / "sessions"
            oc_dir.mkdir(parents=True)
            (oc_dir / "uuid-abc.jsonl").write_text(
                json.dumps({"type": "message", "ts": "2026-03-15T10:00:00Z", "message": {"role": "user", "content": "检查小龙虾自驱技能"}}) + "\n"
                + json.dumps({"type": "message", "ts": "2026-03-15T10:00:05Z", "message": {"role": "assistant", "content": [{"type": "toolCall", "name": "read", "arguments": {"path": "skills/memory/SKILL.md"}}, {"type": "text", "text": "已加载记忆框架"}]}}) + "\n",
                encoding="utf-8",
            )
            (oc_dir / "uuid-abc.trajectory.jsonl").write_text(
                json.dumps({"ts": "2026-03-15T10:00:06Z", "terminalError": "timeout 504", "context": {"compiled": {"systemPrompt": "Use skills/dream/SKILL.md"}}}) + "\n",
                encoding="utf-8",
            )

            # 2. Antigravity 优先选 transcript_full.jsonl
            ag_logs = root / "ag" / "conv-12345678" / ".system_generated" / "logs"
            ag_logs.mkdir(parents=True)
            (ag_logs / "transcript.jsonl").write_text(
                json.dumps({"type": "USER_INPUT", "created_at": "2026-12-10", "content": "<USER_REQUEST>旧截断版</USER_REQUEST>"}) + "\n",
                encoding="utf-8",
            )
            (ag_logs / "transcript_full.jsonl").write_text(
                json.dumps({"type": "USER_INPUT", "created_at": "2026-12-10", "content": "<USER_REQUEST>完整版无损测试提问</USER_REQUEST>"}) + "\n"
                + json.dumps({"type": "PLANNER_RESPONSE", "created_at": "2026-12-10", "content": "完整回应", "tool_calls": [{"name": "read_file", "args": {"Path": "AGENTS.md"}}]}) + "\n"
                + json.dumps({"type": "ERROR_MESSAGE", "created_at": "2026-12-10", "error": "mock tool crash"}) + "\n",
                encoding="utf-8",
            )

            # 3. 坏 ZIP 容错
            inbox = root / "inbox"
            inbox.mkdir()
            (inbox / "takeout-corrupt.zip").write_bytes(b"NOT_A_VALID_ZIP_HEADER")

            with astore.ArchiveStore(db_path) as store:
                st_oc = {"raw": 0, "kept": 0, "filtered": 0, "skipped": 0}
                st_ag = {"raw": 0, "kept": 0, "filtered": 0, "skipped": 0, "appended": 0}
                st_tk = {"archives": [], "kept": 0, "skipped": 0}
                ing.ingest_openclaw_local(store, root / "openclaw", False, st_oc)
                ing.ingest_antigravity_local(store, root / "ag", False, st_ag)
                ing.ingest_google_takeout_all(store, inbox, False, st_tk)

                self.assertEqual(st_tk.get("corrupted"), 1)
                payload = ing.materialize_raw_corpus_json(store, root / "raw_corpus.json", {})
                self.assertEqual(len(payload["nodes"]), 2)

                # 验证 OpenClaw 合并结果：1 条会话包含 terminal_error + skill_inject + skill_read
                oc_node = next(n for n in payload["nodes"] if n["source_bucket"] == "OpenClaw")
                self.assertEqual(oc_node["turns"], 2)
                self.assertEqual(oc_node["error_count"], 1)
                self.assertGreaterEqual(oc_node["skill_read_count"], 2)

                # 验证 Antigravity 读到了 transcript_full.jsonl
                self.assertEqual(len(store.search_verbatim("完整版无损")), 1)
                self.assertEqual(len(store.search_verbatim("旧截断版")), 0)

                # 验证 export_to_contracts 正确挂载 archive_session_id 与 archive_uri
                events, _ = exp.build_raw_events(payload, [])
                self.assertEqual(len(events), 2)
                for ev in events:
                    self.assertIn("archive_session_id", ev["metrics"])
                    self.assertTrue(ev["metrics"]["archive_uri"].startswith("archive://session/"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
