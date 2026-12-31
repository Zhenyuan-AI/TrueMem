#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for TrueMem V5.0 Personal Proactive Engine:
- Layer 3 zero-token deterministic hooks (proactive_hooks.py)
- Layer 2 declarative Markdown drivers (CRUD + neutral templates)
- Layer 1 runtime: handoff cards, real session_id grounding, 14-day expiration,
  button-as-trigger (decide / track / adopt_rule / dismiss), tracker loop, NOTES.md,
  and strict physical isolation outside vault/.
All fixtures use strictly generic synthetic data (zero personal/business/drive hardcoding).
"""

from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import proactive_engine as peng  # noqa: E402
import proactive_hooks as phooks  # noqa: E402


class _MockLLM:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.payload = payload
        self.calls = 0

    def chat_with_tools(self, system_prompt: str, messages: list[dict[str, Any]], tools: Any = None) -> dict[str, Any]:
        self.calls += 1
        return {"final_text": json.dumps(self.payload, ensure_ascii=False), "usage": {"prompt_tokens": 100, "completion_tokens": 50}}


class TestProactiveEngine(unittest.TestCase):
    def _seed_db(self, db_path: Path) -> None:
        with astore.ArchiveStore(db_path) as st:
            for idx in range(1, 5):
                sid = f"cc_demo_{idx:04d}"
                st.upsert_session(
                    session_id=sid,
                    source_platform="Claude Code/JSONL",
                    source_bucket="Claude Code",
                    date_str=f"2026-07-0{idx}",
                    title=f"Architecture choice #{idx}",
                    is_external_upload=False,
                    turn_count=4,
                    tool_call_count=3,
                    error_count=2 if idx == 4 else 0,
                    summary=f"Comparing option A vs option B for storage engine #{idx}",
                    detail_preview="Comparing local storage options.",
                )
                st.replace_session_messages(
                    sid,
                    [
                        {"turn_no": 1, "role": "user", "ts": "2026-07-01 10:00:00", "content": f"Should we pick SQLite or DuckDB for task #{idx}?"},
                        {"turn_no": 2, "role": "assistant", "ts": "2026-07-01 10:00:10", "content": "SQLite has zero dependencies and fits local-first apps."},
                    ],
                )
                if idx == 4:
                    st.replace_session_traces(
                        sid,
                        [
                            {"seq": 1, "ts": "2026-07-04 10:00:00", "trace_kind": "tool_error", "tool_name": "shell", "is_error": True, "error_preview": "timeout"},
                            {"seq": 2, "ts": "2026-07-04 10:00:05", "trace_kind": "tool_error", "tool_name": "shell", "is_error": True, "error_preview": "timeout"},
                        ],
                    )
            st.commit()

    def test_layer3_hooks_and_watermarks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"
            ops_dir = root / "ops_memory"
            edir = peng.ensure_engine_bootstrap(ops_dir)
            self._seed_db(db_path)

            # Set baseline lower to test new_sessions & error_spike & quiet_after_chat
            now_t = time.time()
            db_mtime = db_path.stat().st_mtime
            phooks.save_hooks_state(
                {
                    "last_seen_sessions": 1,
                    "last_seen_errors": 0,
                    "last_db_mtime": db_mtime,
                    "quiet_reviewed_for_mtime": db_mtime - 5000,
                    "last_pulse_slots": {},
                },
                edir,
            )
            # Simulate 25 minutes after last DB write
            probe = phooks.probe_all_hooks(
                db_path=db_path,
                engine_dir=edir,
                now_ts=db_mtime + 25 * 60,
                idle_seconds=60,
                quiet_minutes=15,
                new_session_threshold=3,
                error_spike_threshold=2,
                persist_activity=False,
            )
            self.assertTrue(probe["hooks"]["quiet_after_chat"]["triggered"])
            self.assertTrue(probe["hooks"]["new_sessions"]["triggered"])
            self.assertTrue(probe["hooks"]["error_spike"]["triggered"])
            self.assertFalse(probe["hooks"]["tracker_due"]["triggered"])

            # Acknowledge hooks and verify they go quiet (0-token protection)
            phooks.acknowledge_hook("new_sessions", db_path=db_path, engine_dir=edir)
            phooks.acknowledge_hook("error_spike", db_path=db_path, engine_dir=edir)
            phooks.acknowledge_hook("quiet_after_chat", db_path=db_path, engine_dir=edir)
            probe2 = phooks.probe_all_hooks(
                db_path=db_path,
                engine_dir=edir,
                now_ts=db_mtime + 30 * 60,
                idle_seconds=0,
                pulse_hours=(99,),
                persist_activity=False,
            )
            self.assertFalse(probe2["any_triggered"])

    def test_layer2_declarative_drivers_and_custom_crud(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops_dir = Path(td) / "ops_memory"
            drivers = peng.list_drivers(ops_dir)
            self.assertEqual(len(drivers), 5)
            self.assertTrue(all(d["builtin"] for d in drivers))

            # Create custom driver
            created = peng.save_driver(
                ops_dir,
                {
                    "name": "Weekly Review Driver",
                    "domain": "role",
                    "hook": "schedule_pulse",
                    "description": "Summarize weekly progress across roles",
                    "instructions": "Review the past 7 days and draft 1 concise role card.",
                },
            )
            self.assertTrue(created["ok"])
            cid = created["driver"]["id"]
            self.assertEqual(len(peng.list_drivers(ops_dir)), 6)

            # Builtin cannot be deleted, custom can be deleted
            self.assertFalse(peng.delete_driver(ops_dir, "01_decision_driver")["ok"])
            self.assertTrue(peng.delete_driver(ops_dir, cid)["ok"])
            self.assertEqual(len(peng.list_drivers(ops_dir)), 5)

    def test_end_to_end_driver_run_button_triggers_and_vault_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"
            ops_dir = root / "ops_memory"
            vault_dir = root / "vault"
            vault_dir.mkdir()
            self._seed_db(db_path)

            # 1. Run decision driver with mock LLM (including one fake session_id to test grounding)
            mock_dec = _MockLLM(
                {
                    "run_summary": "Found 1 pending architecture decision.",
                    "cards": [
                        {
                            "title": "Finalize local storage choice",
                            "role_tag": "主线事业与项目",
                            "summary": "You compared SQLite vs DuckDB across 4 recent sessions without locking a choice.",
                            "why_now": "Multiple recent sessions repeat the same tradeoff.",
                            "evidence_sessions": ["cc_demo_0001", "fake_nonexistent_999"],
                            "actions": [
                                {"label": "Lock SQLite", "action_type": "decide"},
                                {"label": "Track for 1 week", "action_type": "track"},
                            ],
                        }
                    ],
                }
            )
            res = peng.run_driver("01_decision_driver", db_path=db_path, ops_memory_dir=ops_dir, llm_client=mock_dec)
            self.assertTrue(res["ok"])
            self.assertEqual(res["cards_created"], 1)
            card = res["cards"][0]
            # Grounding filter must drop fake_nonexistent_999
            self.assertEqual(card["evidence_sessions"], ["cc_demo_0001"])

            # Re-running with same title must deduplicate (0 new duplicate cards!)
            res_dup = peng.run_driver("01_decision_driver", db_path=db_path, ops_memory_dir=ops_dir, llm_client=mock_dec)
            self.assertTrue(res_dup["ok"])
            self.assertEqual(res_dup["cards_created"], 0)

            # 2. Button-as-trigger: click 'track' -> automatically creates persistent tracker!
            act_trk = peng.apply_card_action(
                ops_dir,
                card_id=card["card_id"],
                action_type="track",
                option_label="Track for 1 week",
                db_path=db_path,
            )
            self.assertTrue(act_trk["ok"])
            self.assertIn("tracker", act_trk)
            tid = act_trk["tracker"]["tracker_id"]
            self.assertEqual(len(peng.load_trackers(ops_dir)), 1)

            # Run zero-token tracker check & complete
            chk = peng.apply_tracker_action(ops_dir, tracker_id=tid, action="check_now", db_path=db_path)
            self.assertTrue(chk["ok"])
            done = peng.apply_tracker_action(ops_dir, tracker_id=tid, action="complete", db_path=db_path)
            self.assertTrue(done["ok"])
            self.assertEqual(done["tracker"]["status"], "completed")

            # 3. AI Evolution driver -> adopt_rule writes HOT_RULES.md + SHA-256 snapshot!
            mock_ai = _MockLLM(
                {
                    "run_summary": "Detected recurring shell timeouts.",
                    "cards": [
                        {
                            "title": "Add timeout guard to shell commands",
                            "role_tag": "能力与认知成长",
                            "summary": "Shell tool timed out repeatedly in recent sessions.",
                            "why_now": "Error spike detected.",
                            "evidence_sessions": ["cc_demo_0004"],
                            "actions": [{"label": "Adopt rule for all AI", "action_type": "adopt_rule"}],
                            "rule_proposal": {
                                "track": "AGENT_GUARDRAILS",
                                "title": "Always pass explicit timeout on shell invocations",
                                "body": "Never run unbounded blocking shell commands; enforce explicit timeout.",
                            },
                        }
                    ],
                }
            )
            res_ai = peng.run_driver("04_ai_evolution_driver", db_path=db_path, ops_memory_dir=ops_dir, llm_client=mock_ai)
            self.assertTrue(res_ai["ok"])
            ai_card = res_ai["cards"][0]
            adopt = peng.apply_card_action(
                ops_dir,
                card_id=ai_card["card_id"],
                action_type="adopt_rule",
                option_label="Adopt rule for all AI",
                db_path=db_path,
            )
            self.assertTrue(adopt["ok"])
            self.assertTrue((ops_dir / "HOT_RULES.md").exists())
            self.assertIn("Always pass explicit timeout", (ops_dir / "HOT_RULES.md").read_text(encoding="utf-8"))

            # 4. NOTES.md audit trail populated & vault/ strictly untouched!
            notes = peng.read_notes_tail(ops_dir)
            self.assertGreaterEqual(len(notes), 4)
            self.assertEqual(list(vault_dir.rglob("*")), [])

    def test_dream_distillation_pipeline_runs_only_distill_drivers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db_path = root / "archive.db"
            ops_dir = root / "ops_memory"
            self._seed_db(db_path)

            class _UniqueCardLLM:
                def __init__(self) -> None:
                    self.calls = 0

                def chat_with_tools(self, system_prompt: str, messages: list[dict[str, Any]], tools: Any = None) -> dict[str, Any]:
                    self.calls += 1
                    payload = {
                        "run_summary": f"Distill pass {self.calls}",
                        "cards": [
                            {
                                "title": f"Generic decision item {self.calls}",
                                "role_tag": "主线事业与项目",
                                "summary": "Review pending tradeoff from recent generic sessions.",
                                "why_now": "Recurring topic across local sessions.",
                                "evidence_sessions": ["cc_demo_0001"],
                                "actions": [
                                    {"label": "Confirm", "action_type": "decide"},
                                    {"label": "Track", "action_type": "track"},
                                ],
                            }
                        ],
                    }
                    return {"final_text": json.dumps(payload, ensure_ascii=False), "usage": {"prompt_tokens": 50, "completion_tokens": 30}}

            mock = _UniqueCardLLM()
            res = peng.run_dream_distillation(
                db_path=db_path,
                ops_memory_dir=ops_dir,
                llm_client=mock,
                trigger_source="dream:manual",
            )
            self.assertTrue(res["ok"])
            self.assertGreaterEqual(res["cards_created"], 1)
            self.assertEqual(mock.calls, 4)
            cfg = peng.load_engine_config(ops_dir)
            last_runs = cfg.get("last_driver_runs") or {}
            self.assertNotIn("04_ai_evolution_driver", last_runs)
            self.assertIn("05_team_ops_driver", last_runs)
            self.assertIn("01_decision_driver", last_runs)
            self.assertIn("02_role_driver", last_runs)
            self.assertIn("03_ideas_driver", last_runs)

    def test_dream_l1_dispatch_defaults_enabled_cap_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ops_dir = Path(td) / "ops_memory"
            cfg = peng.load_engine_config(ops_dir)
            self.assertEqual(cfg["dream_dispatch_mode"], "auto_team")
            self.assertTrue(cfg["auto_dispatch_l1"])
            self.assertEqual(cfg["auto_dispatch_daily_cap"], 3)


if __name__ == "__main__":
    unittest.main()
