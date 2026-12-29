#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Part 1B 独立台架单测 (tests/test_archive_store.py)
验证：CJK 2字/N字/中英混排 FTS5 毫秒检索、contentless 删除幂等、分页防爆 Token、敏感路径轨迹拦截与全库防泄漏审计。
"""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from archive_store import ArchiveStore, build_fts_query, cjk_space_tokenize  # noqa: E402


class TestArchiveStore(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "test_archive.db"
        self.store = ArchiveStore(self.db_path)

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def test_cjk_2char_and_mixed_fts5_search(self) -> None:
        self.store.upsert_session(
            session_id="s_cjk_1",
            source_platform="DeepSeek",
            source_bucket="DeepSeek",
            date_str="2026-03-17",
            title="双字检索与索引方案讨论",
        )
        self.store.replace_session_messages(
            "s_cjk_1",
            [
                {"turn_no": 1, "role": "user", "ts": "2026-03-17 10:00:00", "content": "我想做星云检索项目，结合索引体系与架构盲测。"},
                {"turn_no": 2, "role": "assistant", "ts": "2026-03-17 10:01:00", "content": "已按 mcpvault 与 SKILL.md 规范设计脱敏链路。"},
            ],
        )
        self.store.commit()

        # 验证 2 字中文、中英混排、英文前缀全部 100% 命中且 < 50ms
        for q in ("星云", "索引", "盲测", "脱敏链路", "SKILL", "mcp*"):
            t0 = time.perf_counter()
            res = self.store.search_verbatim(q)
            ms = (time.perf_counter() - t0) * 1000
            self.assertGreaterEqual(len(res), 1, f"Query failed to match: {q} (fts={build_fts_query(q)})")
            self.assertLess(ms, 50.0, f"Query too slow: {q} took {ms:.2f}ms")
            # 确保返回片段是原汁原味中文，而非插了空格的 "星 云"
            if q == "星云":
                self.assertIn("星云检索", res[0]["snippet"])

    def test_idempotent_replace_and_contentless_delete(self) -> None:
        self.store.upsert_session(
            session_id="s_upd",
            source_platform="WorkBuddy",
            source_bucket="WorkBuddy",
            date_str="2026-12-10",
            title="更新测试",
        )
        self.store.replace_session_messages("s_upd", [{"turn_no": 1, "role": "user", "content": "旧关键词凤凰台"}])
        self.store.commit()
        self.assertEqual(len(self.store.search_verbatim("凤凰台")), 1)

        # 覆盖更新后，旧关键词在 contentless FTS5 中必须彻底消失，绝无幽灵命中
        self.store.replace_session_messages("s_upd", [{"turn_no": 1, "role": "user", "content": "新关键词麒麟阁"}])
        self.store.commit()
        self.assertEqual(len(self.store.search_verbatim("凤凰台")), 0)
        self.assertEqual(len(self.store.search_verbatim("麒麟阁")), 1)

    def test_pagination_prevents_token_bomb(self) -> None:
        self.store.upsert_session(
            session_id="s_big",
            source_platform="Codex Desktop",
            source_bucket="Codex",
            date_str="2026-12-14",
            title="超长会话测试",
            turn_count=30,
        )
        msgs = [{"turn_no": i, "role": "user" if i % 2 else "assistant", "content": f"第{i}轮 " + ("数据" * 200)} for i in range(1, 31)]
        self.store.replace_session_messages("s_big", msgs)
        self.store.commit()

        outline = self.store.get_session_outline("s_big", max_turns=10)
        self.assertIsNotNone(outline)
        self.assertEqual(outline["total_messages_stored"], 30)
        self.assertEqual(len(outline["outline"]), 10)

        page1 = self.store.get_turn_range("s_big", start_turn=1, limit=20, max_chars=2000)
        self.assertTrue(page1["has_more"])
        self.assertTrue(page1["truncated_by_budget"])
        self.assertLess(page1["returned_turns"], 20)
        self.assertIsNotNone(page1["next_turn"])

    def test_sensitive_trace_metadata_only_and_db_audit(self) -> None:
        self.store.upsert_session(
            session_id="s_sec",
            source_platform="Antigravity",
            source_bucket="Antigravity",
            date_str="2026-12-16",
            title="安全测试",
        )
        self.store.replace_session_messages(
            "s_sec",
            [{"turn_no": 1, "role": "user", "content": "密钥 sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz123456 手机号 13912345678"}],
        )
        self.store.replace_session_traces(
            "s_sec",
            [
                {
                    "seq": 1,
                    "trace_kind": "tool_call",
                    "tool_name": "read_file",
                    "target_path": "/repo/.env.production",
                    "args_preview": "SECRET_KEY=super_real_value_12345",
                    "error_preview": "failed reading secret",
                    "is_error": 1,
                },
                {
                    "seq": 2,
                    "trace_kind": "skill_read",
                    "tool_name": "read_file",
                    "target_path": "skills/test/SKILL.md",
                    "skill_name": "test",
                    "is_error": 0,
                },
            ],
        )
        self.store.commit()

        traces = self.store.get_agent_traces("s_sec")
        self.assertEqual(traces[0]["args_preview"], "[SENSITIVE_PATH_METADATA_ONLY]")
        self.assertEqual(traces[1]["skill_name"], "test")

        audit = self.store.audit_db_for_leaks()
        self.assertTrue(audit["passed"], f"Unexpected leaks: {audit}")

    def test_checkpoints_vault_nodes_and_dream_state(self) -> None:
        self.store.set_checkpoint("wb:a.jsonl", file_path="a.jsonl", file_size=1024, last_byte_offset=512)
        self.store.set_vault_node("rec_1", "04_AI对话原生节点/DeepSeek/a.md", "sha256_abc")
        self.store.log_rule_usage("RULE_01", ide_name="Antigravity", session_id="s1")
        self.store.log_rule_usage("RULE_01", ide_name="WorkBuddy", session_id="s2")
        self.store.set_dream_state("last_dream_at", "2026-12-16T02:00:00")
        self.store.commit()

        self.assertEqual(self.store.get_checkpoint("wb:a.jsonl")["last_byte_offset"], 512)
        self.assertEqual(self.store.get_vault_node("rec_1")["content_sha256"], "sha256_abc")
        self.assertEqual(self.store.get_rule_usage_counts(7)["RULE_01"], 2)
        self.assertEqual(self.store.get_dream_state("last_dream_at"), "2026-12-16T02:00:00")


if __name__ == "__main__":
    unittest.main(verbosity=2)
