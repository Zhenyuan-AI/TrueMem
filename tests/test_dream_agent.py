#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立台架单测：TrueMem ReAct 单 Agent Dream 引擎（三轨自省、沙箱硬门控打回自纠偏、死循环断路器、人类仲裁主权）。"""

from __future__ import annotations

import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import dream_agent as dagent  # noqa: E402


class _MockReActLLM:
    """确定性模拟 LLM：按预设剧本依次执行 Orient -> Gather -> 故意违规触发硬门控 -> 自纠偏落盘。"""

    def __init__(self, turns: list[dict[str, Any]]) -> None:
        self.turns = list(turns)
        self.calls: list[list[dict[str, Any]]] = []
        self.model = "mock-react-v1"
        self.protocol = "mock"

    def chat_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        self.calls.append(list(messages))
        if not self.turns:
            return {"thought": "done", "tool_calls": [], "final_text": "done", "usage": {"prompt_tokens": 10, "completion_tokens": 5}, "elapsed_ms": 5}
        return self.turns.pop(0)


class TestDreamReActAgent(unittest.TestCase):
    def _seed_db(self, db_path: Path) -> str:
        today = dt.date.today().strftime("%Y-%m-%d")
        with astore.ArchiveStore(db_path) as st:
            st.upsert_session(
                session_id="wb_react001",
                source_platform="WorkBuddy/JSONL",
                source_bucket="WorkBuddy",
                date_str=today,
                title="界面与导航交互复盘",
                turn_count=4,
                tool_call_count=3,
                error_count=3,
                summary="用户要求按钮固定零跳动并只保留主视图",
            )
            st.replace_session_messages(
                "wb_react001",
                [
                    {"turn_no": 1, "role": "user", "ts": f"{today} 10:00:00", "content": "不要再让按钮跳动了，必须固定在底部"},
                    {"turn_no": 2, "role": "assistant", "ts": f"{today} 10:00:05", "content": "已锁定按钮固定几何"},
                    {"turn_no": 3, "role": "user", "ts": f"{today} 10:02:00", "content": "拍板只保留光阴年轮主屏，取消冗余看板"},
                    {"turn_no": 4, "role": "assistant", "ts": f"{today} 10:02:08", "content": "已收敛为单一光阴年轮主控台"},
                ],
            )
            st.replace_session_traces(
                "wb_react001",
                [
                    {"seq": 1, "trace_kind": "tool_error", "tool_name": "Edit", "is_error": True, "error_preview": "Target not found"},
                    {"seq": 2, "trace_kind": "tool_error", "tool_name": "Edit", "is_error": True, "error_preview": "Target not found"},
                    {"seq": 3, "trace_kind": "tool_error", "tool_name": "Edit", "is_error": True, "error_preview": "Target not found"},
                ],
            )
            st.commit()
        return today

    def test_react_self_correction_on_hard_gate_and_human_arbitration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"
            vault_dir = root / "vault"
            ops_dir = root / "ops_memory"
            vault_dir.mkdir()
            ops_dir.mkdir()
            today = self._seed_db(db_path)

            mock_llm = _MockReActLLM(
                [
                    # Step 1: Orient
                    {
                        "thought": "先盘点证据包与用户纠偏/拍板信号",
                        "tool_calls": [
                            {"id": "c1", "name": "read_evidence_pack", "arguments": {"section": "user_corrections"}},
                            {"id": "c2", "name": "read_current_memory", "arguments": {}},
                        ],
                        "usage": {"prompt_tokens": 120, "completion_tokens": 40},
                        "elapsed_ms": 12,
                    },
                    # Step 2: Gather verbatim
                    {
                        "thought": "下钻 wb_react001 核实原话与报错轨迹",
                        "tool_calls": [
                            {"id": "c3", "name": "inspect_session_turns", "arguments": {"session_id": "wb_react001", "start_turn": 1, "limit": 4}},
                        ],
                        "usage": {"prompt_tokens": 180, "completion_tokens": 35},
                        "elapsed_ms": 15,
                    },
                    # Step 3: Intentionally submit INVALID draft (relative date "昨天" + fake session_id) to prove sandbox rejection!
                    {
                        "thought": "提交初版草稿（含违规词测试沙箱硬门控拦截）",
                        "tool_calls": [
                            {
                                "id": "c4",
                                "name": "commit_dream_memory",
                                "arguments": {
                                    "rules": [
                                        {
                                            "id": "R-001",
                                            "track": "USER_PREFS",
                                            "title": "交互按钮零跳动",
                                            "body": "昨天用户要求按钮必须固定在底部不跳动。",
                                            "derived_from": ["wb_nonexistent_fake"],
                                            "verified_date": today,
                                        }
                                    ],
                                    "health_summary": "首版草稿测试",
                                },
                            }
                        ],
                        "usage": {"prompt_tokens": 220, "completion_tokens": 80},
                        "elapsed_ms": 18,
                    },
                    # Step 4: Self-correct after hard-gate error observation -> clean 3-track commit!
                    {
                        "thought": "收到沙箱硬门控打回，立刻移除相对时间词并替换为经核实的 wb_react001 重新提交",
                        "tool_calls": [
                            {
                                "id": "c5",
                                "name": "commit_dream_memory",
                                "arguments": {
                                    "rules": [
                                        {
                                            "id": "R-001",
                                            "track": "USER_PREFS",
                                            "title": "交互按钮定高零跳动",
                                            "body": "高频翻页/步进按钮必须锚定在固定几何坐标，禁止随上方标题行数变化而跳动。",
                                            "derived_from": ["wb_react001"],
                                            "verified_date": today,
                                        },
                                        {
                                            "id": "R-002",
                                            "track": "ACTIVE_DECISIONS",
                                            "title": "聚焦单一光阴年轮主屏",
                                            "body": f"{today} 明确拍板仅保留光阴年轮单一主控台，取消冗余多视图看板。",
                                            "derived_from": ["wb_react001"],
                                            "verified_date": today,
                                        },
                                        {
                                            "id": "R-003",
                                            "track": "AGENT_GUARDRAILS",
                                            "title": "Edit 连续报错两次立刻重读原文件",
                                            "body": "同一文件 Edit 连续出现 Target not found 超过 2 次时必须停止盲试并重新读取原文。",
                                            "derived_from": ["wb_react001"],
                                            "verified_date": today,
                                        },
                                    ],
                                    "health_summary": f"{today} 本轮三轨巩固完成，已核验全部原话与报错。",
                                },
                            }
                        ],
                        "usage": {"prompt_tokens": 260, "completion_tokens": 130},
                        "elapsed_ms": 20,
                    },
                ]
            )

            agent = dagent.DreamReActAgent(
                db_path=db_path,
                vault_dir=vault_dir,
                ops_memory_dir=ops_dir,
                pc_audit_json=root / "none.json",
                llm_client=mock_llm,
            )
            res = agent.run(force=True, max_steps=8)
            self.assertTrue(res["committed"])
            self.assertEqual(res["status"], "completed")
            # Confirm step 3 was rejected by hard gate and step 4 self-corrected & committed
            obs_list = [s["observation_preview"] for s in res["steps"]]
            self.assertTrue(any("门控打回自纠偏" in o for o in obs_list))
            self.assertTrue(any("硬门控通过" in o for o in obs_list))
            self.assertTrue((ops_dir / "HOT_RULES.md").exists())
            self.assertTrue((ops_dir / "last_dream_run.json").exists())

            parsed = dagent.parse_hot_rules_file(ops_dir / "HOT_RULES.md")
            self.assertEqual({r["track"] for r in parsed}, {"USER_PREFS", "ACTIVE_DECISIONS", "AGENT_GUARDRAILS"})

            # Human sovereignty arbitration: approve R-001, reject R-003
            a1 = dagent.apply_arbitration(ops_dir, rule_id="R-001", decision="approve")
            self.assertTrue(a1["ok"])
            a2 = dagent.apply_arbitration(ops_dir, rule_id="R-003", decision="reject", note="测试驳回")
            self.assertTrue(a2["ok"])

            parsed_after = dagent.parse_hot_rules_file(ops_dir / "HOT_RULES.md")
            self.assertNotIn("R-003", [r["id"] for r in parsed_after])
            arb = dagent.load_arbitration(ops_dir)
            self.assertIn("R-001", arb["approved"])
            self.assertIn("R-003", arb["rejected"])

    def test_config_masking_and_loop_breaker(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops_dir = Path(td) / "ops_memory"
            saved = dagent.save_dream_config(
                ops_dir,
                {"provider": "deepseek", "model": "deepseek-chat", "base_url": "https://api.deepseek.com/v1", "api_key": "sk-test1234567890abcd"},
            )
            self.assertTrue(saved["has_api_key"])
            self.assertNotIn("test1234567890", saved["api_key_masked"])
            self.assertIn("****", saved["api_key_masked"])

            # Verify blank key preserves existing saved key
            saved2 = dagent.save_dream_config(ops_dir, {"provider": "deepseek", "model": "deepseek-reasoner", "api_key": ""})
            self.assertTrue(saved2["has_api_key"])
            raw = dagent.load_dream_config(ops_dir)
            self.assertEqual(raw["api_key"], "sk-test1234567890abcd")
            self.assertEqual(raw["model"], "deepseek-reasoner")

    def test_v3_episode_filmstrip_gate_snapshot_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"
            vault_dir = root / "vault"
            ops_dir = root / "ops_memory"
            vault_dir.mkdir()
            ops_dir.mkdir()
            today = self._seed_db(db_path)

            # Pre-seed an initial HOT_RULES.md so baseline snapshot is captured before V3 commit
            initial_md = f"# Initial\n- **[R-001] 初始基线规则**: 基线测试规则 `derived_from: wb_react001` (verified: {today})\n"
            (ops_dir / "HOT_RULES.md").write_text(initial_md, encoding="utf-8")

            mock_llm = _MockReActLLM(
                [
                    # Step 1: Reject bad episode with fake session_id + relative date
                    {
                        "thought": "提交含假 session_id 的梦境胶片验证硬门控拦截",
                        "tool_calls": [
                            {
                                "id": "e1",
                                "name": "commit_dream_memory",
                                "arguments": {
                                    "rules": [
                                        {
                                            "id": "R-002",
                                            "track": "USER_PREFS",
                                            "title": "极简无跳动交互",
                                            "body": "按钮固定零跳动。",
                                            "derived_from": ["wb_react001"],
                                            "verified_date": today,
                                        }
                                    ],
                                    "episode": {
                                        "title": "测试违规胶片",
                                        "anchor_bottleneck": "昨天出现的跳动卡点",
                                        "filmstrip": [
                                            {
                                                "frame_no": 1,
                                                "session_id": "wb_fake_999",
                                                "role": "起锚卡点",
                                                "scene_title": "假现场",
                                                "key_quote": "昨天不行",
                                                "link_reason": "测试",
                                            }
                                        ],
                                        "hidden_connections": "测试关联",
                                        "morning_insight": "测试启发",
                                    },
                                },
                            }
                        ],
                        "usage": {"prompt_tokens": 100, "completion_tokens": 50},
                        "elapsed_ms": 10,
                    },
                    # Step 2: Clean valid episode + rules -> commit, create baseline & post snapshot!
                    {
                        "thought": "修正为经核实的 wb_react001 并去除相对时间词",
                        "tool_calls": [
                            {
                                "id": "e2",
                                "name": "commit_dream_memory",
                                "arguments": {
                                    "rules": [
                                        {
                                            "id": "R-002",
                                            "track": "USER_PREFS",
                                            "title": "极简零跳动交互",
                                            "body": "主屏交互按钮必须锚定在固定几何坐标，禁止随文案跳动。",
                                            "derived_from": ["wb_react001"],
                                            "verified_date": today,
                                        }
                                    ],
                                    "episode": {
                                        "title": "从多看板收敛到单一固定年轮",
                                        "anchor_bottleneck": "多视图切换与按钮位置跳动打断检索心流",
                                        "filmstrip": [
                                            {
                                                "frame_no": 1,
                                                "session_id": "wb_react001",
                                                "role": "起锚卡点",
                                                "scene_title": "拍板固定按钮与单主屏架构",
                                                "key_quote": "不要再让按钮跳动了，拍板只保留光阴年轮主屏",
                                                "link_reason": "本场梦境聚焦交互稳定性与减法决策",
                                            }
                                        ],
                                        "hidden_connections": f"{today} 的交互稳定性要求与架构收敛决策本质同源：减少视觉切换噪音。",
                                        "morning_insight": "后续新增功能优先作为主屏内部轻控件，不再新开平行看板。",
                                    },
                                },
                            }
                        ],
                        "usage": {"prompt_tokens": 130, "completion_tokens": 90},
                        "elapsed_ms": 12,
                    },
                ]
            )

            agent = dagent.DreamReActAgent(
                db_path=db_path,
                vault_dir=vault_dir,
                ops_memory_dir=ops_dir,
                pc_audit_json=root / "none.json",
                llm_client=mock_llm,
            )
            res = agent.run(force=True, trigger_mode="auto_night")
            self.assertTrue(res["committed"])

            # Verify Episode saved with DB-enriched date/bucket & star/dismiss API
            eps = dagent.list_dream_episodes(ops_dir)
            self.assertEqual(len(eps), 1)
            ep = eps[0]
            self.assertEqual(ep["title"], "从多看板收敛到单一固定年轮")
            self.assertEqual(ep["filmstrip"][0]["date"], today)
            self.assertEqual(ep["filmstrip"][0]["bucket"], "WorkBuddy")
            self.assertTrue(dagent.update_episode_status(ops_dir, ep["episode_id"], "starred")["ok"])
            self.assertEqual(dagent.list_dream_episodes(ops_dir)[0]["status"], "starred")

            # Verify Baseline + Post-Commit Snapshots & One-Click Rollback!
            snaps = dagent.list_memory_snapshots(ops_dir)
            self.assertGreaterEqual(len(snaps), 2)
            baseline = next(s for s in snaps if s["trigger_mode"] == "baseline")
            rb = dagent.rollback_memory_snapshot(ops_dir, baseline["snapshot_id"])
            self.assertTrue(rb["ok"])
            restored_txt = (ops_dir / "HOT_RULES.md").read_text(encoding="utf-8")
            self.assertIn("初始基线规则", restored_txt)

    def test_v3_sleep_daemon_trigger_and_cooldown(self) -> None:
        cfg = dict(dagent.DEFAULT_SLEEP_CONFIG)
        # Active user during daytime -> should NOT sleep
        day_dt = dt.datetime(2026, 12, 17, 14, 30)
        t1 = dagent.evaluate_sleep_daemon_trigger(cfg, idle_sec=60, now_dt=day_dt)
        self.assertFalse(t1["should_sleep"])
        # Idle >= 20 min during daytime -> SHOULD sleep (auto_idle)
        t2 = dagent.evaluate_sleep_daemon_trigger(cfg, idle_sec=1300, now_dt=day_dt)
        self.assertTrue(t2["should_sleep"])
        self.assertEqual(t2["trigger_mode"], "auto_idle")
        # Night window + 4 min idle -> SHOULD sleep (auto_night)
        night_dt = dt.datetime(2026, 12, 17, 23, 45)
        t3 = dagent.evaluate_sleep_daemon_trigger(cfg, idle_sec=240, now_dt=night_dt)
        self.assertTrue(t3["should_sleep"])
        self.assertEqual(t3["trigger_mode"], "auto_night")
        # Within cooldown window -> should NOT sleep
        cfg_cool = {**cfg, "last_auto_sleep_at": "2026-12-17T23:00:00"}
        t4 = dagent.evaluate_sleep_daemon_trigger(cfg_cool, idle_sec=1500, now_dt=night_dt)
        self.assertFalse(t4["should_sleep"])
        self.assertIn("cooldown", t4["reason"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
