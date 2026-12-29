#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立台架单测：Dream 双阶段管道（24h+5会话自动门控、.dream.lock 进程锁、硬门控校验器抓错与放行）。"""

from __future__ import annotations

import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import dream_extract as dext  # noqa: E402
import dream_validate as dval  # noqa: E402


class TestDreamPipeline(unittest.TestCase):
    def _seed_sessions(self, db_path: Path, count: int) -> None:
        with astore.ArchiveStore(db_path) as st:
            for i in range(1, count + 1):
                sid = f"codex_sess{i:03d}"
                st.upsert_session(
                    session_id=sid,
                    source_platform="Codex Desktop",
                    source_bucket="Codex",
                    date_str="2026-12-16",
                    title=f"测试会话 {i}",
                    turn_count=4,
                    error_count=3 if i == 1 else 0,
                    compaction_count=1 if i == 1 else 0,
                    interrupted_count=2 if i == 1 else 0,
                )
                st.replace_session_messages(sid, [{"turn_no": 1, "role": "user", "ts": "2026-12-16", "content": f"测试消息 {i}"}])
                if i == 1:
                    st.replace_session_traces(
                        sid,
                        [
                            {"seq": 1, "trace_kind": "tool_error", "tool_name": "commandExecution", "is_error": True, "error_preview": "exit 1"},
                            {"seq": 2, "trace_kind": "tool_error", "tool_name": "commandExecution", "is_error": True, "error_preview": "exit 1"},
                            {"seq": 3, "trace_kind": "tool_error", "tool_name": "commandExecution", "is_error": True, "error_preview": "exit 1"},
                        ],
                    )
            st.commit()

    def test_auto_dream_gate_and_file_lock(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"
            lock_path = root / "ops_memory" / ".dream.lock"
            self._seed_sessions(db_path, 3)

            # 1. 文件锁互斥测试
            with dext.DreamFileLock(lock_path):
                self.assertTrue(lock_path.exists())
                second = dext.DreamFileLock(lock_path)
                self.assertFalse(second.acquire())
            self.assertFalse(lock_path.exists())

            # 2. 双条件门控测试 (24h && 5 new sessions)
            t0 = dt.datetime(2026, 12, 16, 10, 0, 0)
            with astore.ArchiveStore(db_path) as st:
                # 首次无记录 -> 放行
                g0 = dext.evaluate_dream_gate(st, now_dt=t0)
                self.assertTrue(g0["should_run"])
                self.assertEqual(g0["reason"], "initial_bootstrap")

                # 写入基线：3 条会话
                st.set_dream_state("last_dream_at", t0.strftime("%Y-%m-%dT%H:%M:%S"))
                st.set_dream_state("last_dream_session_count", "3")
                st.commit()

                # 10 小时后即使加了 5 条会话 -> 拦截
                self._seed_sessions(db_path, 8)
                g1 = dext.evaluate_dream_gate(st, now_dt=t0 + dt.timedelta(hours=10))
                self.assertFalse(g1["should_run"])

                # 25 小时后但只有 2 条新会话 -> 拦截
                st.set_dream_state("last_dream_session_count", "6")
                st.commit()
                g2 = dext.evaluate_dream_gate(st, now_dt=t0 + dt.timedelta(hours=25))
                self.assertFalse(g2["should_run"])

                # 25 小时后且新增 5 条会话 -> 放行
                st.set_dream_state("last_dream_session_count", "3")
                st.commit()
                g3 = dext.evaluate_dream_gate(st, now_dt=t0 + dt.timedelta(hours=25))
                self.assertTrue(g3["should_run"])
                self.assertEqual(g3["reason"], "gate_passed")

    def test_dream_validator_hard_gates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"
            ops_dir = root / "ops_memory"
            vault_dir = root / "vault"
            ops_dir.mkdir()
            vault_dir.mkdir()
            self._seed_sessions(db_path, 2)

            # 1. 合法产出应通过校验
            hot = ops_dir / "HOT_RULES.md"
            hot.write_text(
                "# Active Hot Rules (2026-12-16)\n\n"
                "- **[R-001]** Avoid repeating failed shell commands >2x without checking exit code. "
                "`derived_from: codex_sess001` (verified: 2026-12-16)\n",
                encoding="utf-8",
            )
            ok_res = dval.validate_dream_outputs(ops_dir, db_path, vault_dir)
            self.assertTrue(ok_res["passed"], msg=ok_res)

            # 2. 相对日期词必须拦截
            hot.write_text(
                "# Active Hot Rules\n- [R-001] 昨天踩过的坑 `derived_from: codex_sess001`\n",
                encoding="utf-8",
            )
            rel_res = dval.validate_dream_outputs(ops_dir, db_path, vault_dir)
            self.assertFalse(rel_res["passed"])
            self.assertGreater(rel_res["checks"]["relative_date_hits"], 0)

            # 3. 捏造的 session_id 必须拦截
            hot.write_text(
                "# Active Hot Rules\n- [R-001] 2026-12-16 rule `derived_from: codex_nonexistent999`\n",
                encoding="utf-8",
            )
            sid_res = dval.validate_dream_outputs(ops_dir, db_path, vault_dir)
            self.assertFalse(sid_res["passed"])
            self.assertIn("codex_nonexistent999", sid_res["checks"]["invalid_session_ids"])

            # 4. 超过 100 行必须拦截
            hot.write_text("\n".join([f"- [R-{i:03d}] line `codex_sess001`" for i in range(105)]), encoding="utf-8")
            len_res = dval.validate_dream_outputs(ops_dir, db_path, vault_dir)
            self.assertFalse(len_res["passed"])

            # 5. Dream 文件泄漏进 vault/ 必须拦截
            hot.write_text("# Hot\n- [R-001] 2026-12-16 `codex_sess001`\n", encoding="utf-8")
            (vault_dir / "07_Dream").mkdir()
            iso_res = dval.validate_dream_outputs(ops_dir, db_path, vault_dir)
            self.assertFalse(iso_res["passed"])
            self.assertFalse(iso_res["checks"]["vault_physical_isolation_ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
