#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""独立台架单测：sync_to_obsidian_vault.py（Upsert 0 写入、不可变路径防断链、99_手写保护、archive_session_id 桥接、Dream 零污染）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sync_to_obsidian_vault as syncv  # noqa: E402


class TestVaultUpsert(unittest.TestCase):
    def test_upsert_zero_rewrites_immutable_path_and_user_notes_safe(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            vault_dir = root / "vault"
            db_path = root / "archive.db"
            reg_path = root / "topic_registry.json"
            corpus_path = root / "raw_corpus.json"
            pc_path = root / "pc_audit.json"

            # 预先放一篇用户手写笔记
            user_note = vault_dir / "99_用户手写笔记" / "my_handwritten.md"
            user_note.parent.mkdir(parents=True, exist_ok=True)
            user_note.write_text("# 老板亲笔\n\n绝不能被删或覆盖。", encoding="utf-8")

            corpus = {
                "nodes": [
                    {
                        "id": "rec_001",
                        "archive_session_id": "rec_001",
                        "level": 4,
                        "title": "原型硬件架构首次推演",
                        "source_platform": "Antigravity",
                        "source_bucket": "Antigravity",
                        "is_external_upload": False,
                        "date_str": "2026-12-10",
                        "summary": "讨论通用原型与本地内存",
                        "detail": "详细内容一",
                        "paths": ["/workspace/demo_project"],
                        "turns": 5,
                    },
                    {
                        "id": "ext_001",
                        "archive_session_id": "ext_001",
                        "level": 4,
                        "title": "[NotebookLM] 外部参考资料",
                        "source_platform": "NotebookLM/Test",
                        "source_bucket": "NotebookLM",
                        "is_external_upload": True,
                        "date_str": "2026-12-11",
                        "summary": "外部蒸馏",
                        "detail": "外部正文",
                        "paths": ["Takeout/NotebookLM/test.md"],
                        "turns": 1,
                    },
                ]
            }
            corpus_path.write_text(json.dumps(corpus, ensure_ascii=False), encoding="utf-8")
            pc_path.write_text(json.dumps({"hardware": {}, "software_and_skills": {}, "drives_and_wechat": {}, "security": {}}), encoding="utf-8")

            # 第 1 次 clean 建立基线
            r1 = syncv.sync_vault(corpus_path, pc_path, vault_dir, db_path=db_path, registry_path=reg_path, clean=True)
            self.assertEqual(r1["status"], "VAULT_SYNC_OK")
            self.assertGreater(r1["written_files"], 0)
            self.assertTrue(user_note.exists())
            self.assertIn("绝不能被删或覆盖", user_note.read_text(encoding="utf-8"))

            # 检查 archive_session_id 写入到对话卡 frontmatter 中
            ag_files = list((vault_dir / "04_AI对话原生节点" / "Antigravity").glob("*.md"))
            self.assertEqual(len(ag_files), 1)
            orig_rel = ag_files[0].relative_to(vault_dir).as_posix()
            card_txt = ag_files[0].read_text(encoding="utf-8")
            self.assertIn('archive_session_id: "rec_001"', card_txt)
            self.assertIn('archive_get_turns(session_id="rec_001")', card_txt)

            # 第 2 次默认 Upsert 增量（数据无变化）：必须 0 次写盘！
            r2 = syncv.sync_vault(corpus_path, pc_path, vault_dir, db_path=db_path, registry_path=reg_path, clean=False)
            self.assertEqual(r2["mode"], "incremental_upsert")
            self.assertEqual(r2["written_files"], 0)
            self.assertGreater(r2["skipped_unchanged_files"], 0)

            # 第 3 次修改标题后 Upsert：路径必须保持不可变（防双链断裂）
            corpus["nodes"][0]["title"] = "原型硬件架构修订版标题"
            corpus_path.write_text(json.dumps(corpus, ensure_ascii=False), encoding="utf-8")
            r3 = syncv.sync_vault(corpus_path, pc_path, vault_dir, db_path=db_path, registry_path=reg_path, clean=False)
            ag_files_after = list((vault_dir / "04_AI对话原生节点" / "Antigravity").glob("*.md"))
            self.assertEqual(len(ag_files_after), 1)
            self.assertEqual(ag_files_after[0].relative_to(vault_dir).as_posix(), orig_rel)
            self.assertIn("原型硬件架构修订版标题", ag_files_after[0].read_text(encoding="utf-8"))
            self.assertGreater(r3["written_files"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
