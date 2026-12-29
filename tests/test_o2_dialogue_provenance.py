#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O2 对话存证核单测：上链字段、只读验真、篡改检出负向、近 7 天统计与门禁自检。"""
from __future__ import annotations

import ast
import json
import multiprocessing
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.memory_chain.dialogue_provenance import (  # noqa: E402
    ChainCorruptError,
    SessionConflictError,
    anchor_dialogue,
    content_sha256,
    count_boss_dialogue_submissions,
    normalize_session_id,
    resolve_chain_path,
    verify_dialogue_chain,
    verify_session,
)
from plugins.memory_chain.soul_block import GENESIS_PREV, append_block  # noqa: E402

MODULE_PATH = ROOT / "plugins" / "memory_chain" / "dialogue_provenance.py"
HTTP_PATH = ROOT / "apps" / "gateway" / "verify_http.py"
BANNED_RE = re.compile(
    "muse-\\d|cloude-\\d|\u9752\u7b80|mylifeos\\.cv|TK-[0-9A-F]{6}|\u5171\u4eab"
    "|\u9ec4\u946b\u540d|\u9ec4\u8d1e\u5143|\u8d1e\u5143"
)

BOSS_TEXT = "老板：真忆的初心是什么？\nAI：真实对话不可伪造存证。"


def _anchor_worker(args: tuple[str, str, int, int]) -> int:
    ops, bot, start, count = args
    for i in range(start, start + count):
        anchor_dialogue(Path(ops), session_id=f"{bot}-{i}", bot=bot, content=f"{bot}:{i}")
    return count


class TestO2DialogueProvenance(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.ops = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _chain_file(self) -> Path:
        return resolve_chain_path(self.ops)

    def _load_chain(self) -> list[dict]:
        return json.loads(self._chain_file().read_text(encoding="utf-8"))

    def _write_txt(self, session_id: str, text: str) -> Path:
        base = self.ops / "ops_memory" / "dialogue_transcripts"
        base.mkdir(parents=True, exist_ok=True)
        fp = base / f"{session_id}.txt"
        fp.write_text(text, encoding="utf-8")
        return fp

    def _write_json(self, session_id: str, content: object) -> Path:
        base = self.ops / "ops_memory" / "dialogue_transcripts"
        base.mkdir(parents=True, exist_ok=True)
        fp = base / f"{session_id}.json"
        fp.write_text(json.dumps({"content": content}, ensure_ascii=False), encoding="utf-8")
        return fp

    def test_anchor_appends_soulblock_with_required_fields(self) -> None:
        ev = anchor_dialogue(self.ops, session_id="sess-001", bot="bot-a",
                             content=BOSS_TEXT, ts="2026-12-27T20:00:00+08:00")
        self.assertEqual(ev["session_id"], "sess-001")
        self.assertEqual(ev["bot"], "bot-a")
        self.assertEqual(ev["ts"], "2026-12-27T20:00:00+08:00")
        self.assertEqual(ev["prev_hash"], GENESIS_PREV)
        self.assertEqual(len(ev["block_hash"]), 64)
        self.assertEqual(ev["content_sha256"], content_sha256(BOSS_TEXT))
        self.assertFalse(ev["duplicate"])
        raw = self._chain_file().read_text(encoding="utf-8")
        self.assertNotIn("老板：真忆的初心", raw)  # 链上不落原文
        chain = self._load_chain()
        self.assertEqual(chain[0]["kind"], "dialogue_with_boss")
        self.assertEqual(chain[0]["author"], "bot-a")
        self.assertEqual(chain[0]["payload"]["content_sha256"], ev["content_sha256"])
        self.assertNotIn("content", chain[0]["payload"])
        check = verify_dialogue_chain(self.ops)
        self.assertTrue(check["ok"], check)
        self.assertEqual((check["count"], check["dialogue_blocks"], check["sessions"]), (1, 1, 1))

    def test_second_anchor_links_prev_hash_and_seq(self) -> None:
        ev1 = anchor_dialogue(self.ops, session_id="sess-001", bot="bot-a", content="one",
                              ts="2026-12-27T20:00:00+08:00")
        ev2 = anchor_dialogue(self.ops, session_id="sess-002", bot="bot-b", content="two",
                              ts="2026-12-27T20:01:00+08:00")
        self.assertEqual(ev2["prev_hash"], ev1["block_hash"])
        self.assertEqual(ev2["seq"], 1)
        self.assertTrue(verify_dialogue_chain(self.ops)["ok"])

    def test_verbatim_digest_sensitivity(self) -> None:
        self.assertNotEqual(content_sha256("abc"), content_sha256("abc "))
        self.assertNotEqual(content_sha256("abc"), content_sha256("ABC"))
        self.assertEqual(content_sha256("对话"), content_sha256("对话".encode("utf-8")))
        self.assertEqual(content_sha256({"a": 1, "b": 2}), content_sha256({"b": 2, "a": 1}))

    def test_idempotent_duplicate_and_conflict_rejection(self) -> None:
        ev1 = anchor_dialogue(self.ops, session_id="sess-001", bot="bot-a", content="same",
                              ts="2026-12-27T20:00:00+08:00")
        ev2 = anchor_dialogue(self.ops, session_id="sess-001", bot="bot-a", content="same",
                              ts="2026-12-27T20:05:00+08:00")
        self.assertTrue(ev2["duplicate"])
        self.assertEqual(ev2["block_hash"], ev1["block_hash"])
        self.assertEqual(len(self._load_chain()), 1)
        before = self._chain_file().read_bytes()
        with self.assertRaises(SessionConflictError):
            anchor_dialogue(self.ops, session_id="sess-001", bot="bot-a", content="rewritten")
        self.assertEqual(self._chain_file().read_bytes(), before)
        self.assertEqual(len(self._load_chain()), 1)

    def test_verify_session_verified_with_evidence_and_no_content(self) -> None:
        anchor_dialogue(self.ops, session_id="sess-001", bot="bot-a", content=BOSS_TEXT,
                        ts="2026-12-27T20:00:00+08:00")
        self._write_txt("sess-001", BOSS_TEXT)
        res = verify_session(self.ops, "sess-001")
        self.assertEqual(res["status"], "verified")
        self.assertTrue(res["verified"])
        self.assertTrue(res["chain_ok"])
        self.assertEqual(res["recomputed_sha256"], res["on_chain_sha256"])
        ev = res["evidence"][0]
        self.assertEqual(ev["session_id"], "sess-001")
        self.assertEqual(ev["bot"], "bot-a")
        self.assertEqual(ev["ts"], "2026-12-27T20:00:00+08:00")
        self.assertEqual(len(ev["prev_hash"]), 64)
        self.assertEqual(len(ev["block_hash"]), 64)
        self.assertNotIn("老板：真忆的初心", json.dumps(res, ensure_ascii=False))

    def test_verify_session_json_transcript_dict_content(self) -> None:
        content = {"messages": [{"role": "boss", "text": "逐字原文"}]}
        anchor_dialogue(self.ops, session_id="sess-json", bot="bot-a", content=content)
        self._write_json("sess-json", content)
        res = verify_session(self.ops, "sess-json")
        self.assertEqual(res["status"], "verified")
        self.assertTrue(res["verified"])

    def test_tamper_original_content_detected(self) -> None:
        anchor_dialogue(self.ops, session_id="sess-001", bot="bot-a", content=BOSS_TEXT,
                        ts="2026-12-27T20:00:00+08:00")
        self._write_txt("sess-001", BOSS_TEXT.replace("不可伪造", "可以伪造"))
        res = verify_session(self.ops, "sess-001")
        self.assertEqual(res["status"], "tampered")
        self.assertFalse(res["verified"])
        self.assertNotEqual(res["recomputed_sha256"], res["on_chain_sha256"])
        self.assertTrue(res["errors"])

    def test_tamper_chain_digest_with_rewritten_content_detected(self) -> None:
        anchor_dialogue(self.ops, session_id="sess-001", bot="bot-a", content=BOSS_TEXT,
                        ts="2026-12-27T20:00:00+08:00")
        forged_text = "被改写的对话"
        chain = self._load_chain()
        chain[0]["payload"]["content_sha256"] = content_sha256(forged_text)
        self._chain_file().write_text(json.dumps(chain, ensure_ascii=False), encoding="utf-8")
        self._write_txt("sess-001", forged_text)
        res = verify_session(self.ops, "sess-001")
        self.assertEqual(res["status"], "tampered")  # 摘要被同步改写，但 block_hash 复算不过
        self.assertFalse(res["chain_ok"])
        check = verify_dialogue_chain(self.ops)
        self.assertFalse(check["ok"])
        self.assertTrue(any("block_hash" in e["reason"] for e in check["errors"]))

    def test_chain_truncation_detected(self) -> None:
        for i in range(3):
            anchor_dialogue(self.ops, session_id=f"sess-{i}", bot="bot-a", content=f"msg-{i}",
                            ts=f"2026-12-27T20:0{i}:00+08:00")
        chain = self._load_chain()
        self._chain_file().write_text(json.dumps([chain[0], chain[2]], ensure_ascii=False), encoding="utf-8")
        check = verify_dialogue_chain(self.ops)
        self.assertFalse(check["ok"])
        self.assertTrue(check["errors"])
        self.assertEqual(verify_session(self.ops, "sess-1", content="msg-1")["status"], "unanchored")
        self.assertEqual(verify_session(self.ops, "sess-2", content="msg-2")["status"], "tampered")

    def test_corrupt_chain_file_quarantined_not_reset(self) -> None:
        self._chain_file().parent.mkdir(parents=True, exist_ok=True)
        self._chain_file().write_text("{not valid json", encoding="utf-8")
        check = verify_dialogue_chain(self.ops)
        self.assertFalse(check["ok"])
        self.assertIn("corrupted", check["errors"][0]["reason"])
        self.assertEqual(verify_session(self.ops, "sess-001", content="x")["status"], "tampered")
        with self.assertRaises(ChainCorruptError):
            anchor_dialogue(self.ops, session_id="sess-001", bot="bot-a", content="x")
        self.assertEqual(self._chain_file().read_text(encoding="utf-8"), "{not valid json")
        backups = list(self._chain_file().parent.glob("dialogue_soul_chain.json.corrupt.*.bak"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{not valid json")

    def test_unanchored_and_source_missing(self) -> None:
        res = verify_session(self.ops, "never-anchored", content="x")
        self.assertEqual(res["status"], "unanchored")
        self.assertFalse(res["verified"])
        self.assertEqual(res["evidence"], [])
        anchor_dialogue(self.ops, session_id="sess-nosrc", bot="bot-a", content="hidden")
        res2 = verify_session(self.ops, "sess-nosrc")
        self.assertEqual(res2["status"], "source_missing")
        self.assertFalse(res2["verified"])
        self.assertEqual(len(res2["evidence"]), 1)

    def test_conflicting_anchors_detected(self) -> None:
        chain: list[dict] = []
        append_block(chain, "2026-12-27T20:00:00+08:00", "bot-a", "dialogue_with_boss",
                     {"session_id": "sess-x", "bot": "bot-a", "source": "dialogue_with_boss",
                      "content_sha256": content_sha256("v1"), "content_bytes": 2})
        append_block(chain, "2026-12-27T20:01:00+08:00", "bot-a", "dialogue_with_boss",
                     {"session_id": "sess-x", "bot": "bot-a", "source": "dialogue_with_boss",
                      "content_sha256": content_sha256("v2"), "content_bytes": 2})
        self._chain_file().parent.mkdir(parents=True, exist_ok=True)
        self._chain_file().write_text(json.dumps(chain, ensure_ascii=False), encoding="utf-8")
        check = verify_dialogue_chain(self.ops)
        self.assertFalse(check["ok"])
        self.assertEqual(check["conflicts"], ["sess-x"])
        res = verify_session(self.ops, "sess-x", content="v1")
        self.assertEqual(res["status"], "tampered")

    def test_count_recent_boss_dialogue_submissions(self) -> None:
        anchor_dialogue(self.ops, session_id="s1", bot="bot-a", content="a1", ts="2026-12-27T10:00:00+08:00")
        anchor_dialogue(self.ops, session_id="s2", bot="bot-a", content="a2", ts="2026-12-26T10:00:00+08:00")
        anchor_dialogue(self.ops, session_id="s3", bot="bot-b", content="b1", ts="2026-12-25T10:00:00+08:00")
        anchor_dialogue(self.ops, session_id="s4", bot="bot-c", content="c1", ts="2026-12-15T10:00:00+08:00")
        stats = count_boss_dialogue_submissions(
            self.ops, days=7, now="2026-12-27T21:00:00+08:00",
            expected_bots=["bot-a", "bot-b", "bot-c", "bot-missing"])
        self.assertEqual(stats["by_bot"], {"bot-a": 2, "bot-b": 1})
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["expected_missing"], ["bot-c", "bot-missing"])
        self.assertEqual(stats["window_days"], 7)
        with self.assertRaises(ValueError):
            count_boss_dialogue_submissions(self.ops, days=0)

    def test_session_id_and_input_validation(self) -> None:
        self.assertEqual(normalize_session_id(" abc-123_x.y "), "abc-123_x.y")
        for bad in ("../evil", "a/b", "", "x" * 129, "a b"):
            with self.assertRaises(ValueError):
                normalize_session_id(bad)
        with self.assertRaises(ValueError):
            anchor_dialogue(self.ops, session_id="../evil", bot="bot-a", content="x")
        with self.assertRaises(ValueError):
            verify_session(self.ops, "bad id", content="x")
        with self.assertRaises(ValueError):
            anchor_dialogue(self.ops, session_id="ok-1", bot="", content="x")
        with self.assertRaises(ValueError):
            anchor_dialogue(self.ops, session_id="ok-1", bot="bot-a", content="x", source="unknown")

    def test_native_session_source_supported(self) -> None:
        ev = anchor_dialogue(self.ops, session_id="sess-native", bot="bot-a", content="native",
                             source="native_session")
        self.assertEqual(ev["source"], "native_session")
        self.assertEqual(ev["session_id"], "sess-native")

    def test_multiprocess_append_keeps_chain_consistent(self) -> None:
        ctx = multiprocessing.get_context("fork") if "fork" in multiprocessing.get_all_start_methods() \
            else multiprocessing.get_context()
        jobs = [(str(self.ops), f"bot-{b}", 0, 5) for b in range(4)]
        with ctx.Pool(4) as pool:
            self.assertEqual(sum(pool.map(_anchor_worker, jobs)), 20)
        chain = self._load_chain()
        self.assertEqual(len(chain), 20)
        check = verify_dialogue_chain(self.ops)
        self.assertTrue(check["ok"], check)
        self.assertEqual(check["sessions"], 20)
        self.assertEqual(list(self._chain_file().parent.glob("*.tmp")), [])

    def test_env_override_for_chain_path(self) -> None:
        custom = self.ops / "custom" / "chain.json"
        old = os.environ.get("TRUEMEM_DIALOGUE_CHAIN_PATH")
        os.environ["TRUEMEM_DIALOGUE_CHAIN_PATH"] = str(custom)
        try:
            self.assertEqual(resolve_chain_path(self.ops), custom)
            anchor_dialogue(self.ops, session_id="sess-env", bot="bot-a", content="env")
            self.assertTrue(custom.is_file())
        finally:
            if old is None:
                os.environ.pop("TRUEMEM_DIALOGUE_CHAIN_PATH", None)
            else:
                os.environ["TRUEMEM_DIALOGUE_CHAIN_PATH"] = old

    def test_module_line_limits_boundaries_and_hygiene(self) -> None:
        self.assertLessEqual(len(MODULE_PATH.read_text(encoding="utf-8").splitlines()), 280)
        self.assertLessEqual(len(HTTP_PATH.read_text(encoding="utf-8").splitlines()), 220)
        for fp in (MODULE_PATH, HTTP_PATH):
            text = fp.read_text(encoding="utf-8")
            self.assertIsNone(BANNED_RE.search(text), f"banned token in {fp.name}")
        tree = ast.parse(MODULE_PATH.read_text(encoding="utf-8"))
        imports: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imports.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.append(node.module)
        self.assertFalse(any(m.split(".")[0] == "apps" for m in imports), imports)
        http_tree = ast.parse(HTTP_PATH.read_text(encoding="utf-8"))
        http_imports = []
        for node in ast.walk(http_tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                http_imports.append(node.module)
        self.assertIn("plugins.memory_chain.dialogue_provenance", http_imports)


if __name__ == "__main__":
    unittest.main(verbosity=2)
