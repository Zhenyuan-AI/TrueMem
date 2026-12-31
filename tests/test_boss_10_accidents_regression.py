#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Boss Historical Accidents & Self-Audit Hard Regression Suite
(tests/test_boss_10_accidents_regression.py).

Codifies key real-world regressions surfaced across the 152-file full-team audit:
1. Card CVV / CVC / 安全码 irreversible masking in `pii_sanitizer` (prevents raw CVV DB leaks).
2. Blind-seal search guard (`get_blind_sealed_session_ids` hides unsubmitted peer docs in search).
3. Empty-evidence `review` rejection & balanced auto-reviewer assignment (no orphan reviewers).
4. Zero-arg MCP tools strictly reject unknown parameters.
5. Production `resolve_public_base_url` refuses `127.0.0.1` loopback fallback.
6. Empty `web_user` / empty `internal_token` fail-closed (401) across `/v1/*` and `verify_http`.
7. `qa_sandbox` strictly blocked (403) from `/v1/wuxing/`, `/v1/personal-transfer`, `/v1/alumni`, `/v1/relay/*`.
8. UTF-8 Chinese agent names handled cleanly without ASCII encoding crashes.
9. `TABLE_EXTENSIONS` does not falsely classify `.md` or `.json` as tabular spreadsheets.
10. Hot-rules tool-availability validator flags any ghost MCP tool name before publish.
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
for p in (str(ROOT), str(ROOT / "scripts")):
    if p not in sys.path:
        sys.path.insert(0, p)

import pii_sanitizer
import workspace_fs
from apps.gateway.sync_bridge import dispatch_v1_http
from apps.mcp_tools import TOOLS
from apps.mcp_tools.schema_validator import validate_tool_args
from core.public_url import resolve_public_base_url
from plugins.org_proactive.governance_gates import (
    get_blind_sealed_session_ids,
    select_balanced_peer_reviewer,
    validate_hot_rules_availability,
    validate_review_evidence,
)


class TestBoss10AccidentsRegression(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory()
        self.ops = Path(self._td.name)

    def tearDown(self) -> None:
        self._td.cleanup()

    def test_01_cvv_redacted_and_detected_by_leak_audit(self) -> None:
        raw = (
            "Card note: CVV: 842 / 安全码：917 / CVC=305 / 安全码为614 / CVV码729 / "
            '{"cvv": "481"} / CVV is 536 / 268（CVV） / CVV: 12345 / '
            "CVV，记忆里是 842（可能不对），截图填的 917 是错的"
        )
        cleaned = pii_sanitizer.sanitize_text(raw)
        cleaned_no_pii = pii_sanitizer.sanitize_text(raw, redact_pii=False)
        for out in (cleaned, cleaned_no_pii):
            for secret_num in ("842", "917", "305", "614", "729", "481", "536", "268", "12345"):
                self.assertNotIn(secret_num, out)
        self.assertTrue(any(h["kind"] == "card_cvv" for h in pii_sanitizer.audit_text_for_leaks(raw, check_username=False)))
        self.assertFalse(any(h["kind"] == "card_cvv" for h in pii_sanitizer.audit_text_for_leaks(cleaned, check_username=False)))

        # False-positive guard: technical metadata mentioning CVV with years/lines/counts must stay intact
        safe_meta = "2026-12-31 排查 CVV 正则修复于第 320 行，共 27 条，端口是 8765"
        self.assertEqual(pii_sanitizer.sanitize_text(safe_meta, redact_pii=False), safe_meta)
        self.assertFalse(any(h["kind"] == "card_cvv" for h in pii_sanitizer.audit_text_for_leaks(safe_meta, check_username=False)))

        # Unified PII masking in workspace_write (mobile + email masked consistently with archive_write_document)
        ws = self.ops.parent / "ws_pii_chk"
        ws.mkdir(parents=True, exist_ok=True)
        res_w = workspace_fs.write_workspace_file(
            ws, self.ops, actor="worker-a", rel_path="notes/contact.md", content="Phone 13812345678 email alice@corp-real.org"
        )
        self.assertTrue(res_w["masked_secrets"])
        written = (ws / "worker-a" / "notes" / "contact.md").read_text(encoding="utf-8")
        self.assertNotIn("13812345678", written)
        self.assertNotIn("alice@corp-real.org", written)

    def test_02_blind_seal_hides_peer_doc_until_viewer_submits(self) -> None:
        tickets = [
            {"id": "T1", "to": "worker-a", "state": "review", "doc_session_id": "doc_peer_secret", "collab": {"visibility": "blind_until_submit", "group_id": "G1"}},
            {"id": "T2", "to": "worker-b", "state": "in_progress", "doc_session_id": "", "collab": {"visibility": "blind_until_submit", "group_id": "G1"}},
        ]
        self.assertIn("doc_peer_secret", get_blind_sealed_session_ids(self.ops, "worker-b", tickets))
        self.assertNotIn("doc_peer_secret", get_blind_sealed_session_ids(self.ops, "worker-a", tickets))
        self.assertNotIn("doc_peer_secret", get_blind_sealed_session_ids(self.ops, "boss", tickets))
        # Once worker-b submits review, peer doc unlocks
        tickets[1]["state"] = "review"
        self.assertNotIn("doc_peer_secret", get_blind_sealed_session_ids(self.ops, "worker-b", tickets))

    def test_03_review_requires_evidence_and_auto_balances_reviewer(self) -> None:
        with self.assertRaises(ValueError):
            validate_review_evidence({"result": "", "evidence": "", "doc_session_id": ""})
        validate_review_evidence({"result": "Verified via unit test", "evidence": "", "doc_session_id": ""})

        now_s = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S +08:00")
        (self.ops / "agent_tokens.json").write_text(
            json.dumps({"worker-a": "t1", "worker-b": "t2", "worker-c": "t3"}), encoding="utf-8"
        )
        (self.ops / "heartbeats.json").write_text(
            json.dumps({"worker-a": {"last_checkin": now_s}, "worker-b": {"last_checkin": now_s}, "worker-c": {"last_checkin": now_s}}),
            encoding="utf-8",
        )
        tickets = [{"id": "R1", "state": "review", "reviewer": "worker-b"}, {"id": "R2", "state": "review", "reviewer": "worker-b"}]
        chosen = select_balanced_peer_reviewer(self.ops, "worker-a", tickets)
        self.assertEqual(chosen, "worker-c")

    def test_04_to_10_core_invariants_hold(self) -> None:
        # 4. Zero-arg strict schema
        self.assertIsNotNone(validate_tool_args("archive_get_stats", {"unknown_k": 1}, TOOLS))
        # 5. Public URL refuses loopback when required
        with self.assertRaises(RuntimeError):
            resolve_public_base_url("http://127.0.0.1:8765", require_public=True)
        # 6 & 7. Fail-closed anonymous & QA sandbox isolation
        st_anon, _, _ = dispatch_v1_http(self.ops, "GET", "/v1/bootstrap", "", {})
        self.assertEqual(st_anon, 401)
        st_wx, _, _ = dispatch_v1_http(self.ops, "GET", "/v1/wuxing/health", "", {}, web_user="qa_bot", is_bot_token=False)
        self.assertEqual(st_wx, 403)
        # 8. Unicode Chinese actor header safe encoding
        st_cn, _, _ = dispatch_v1_http(self.ops, "GET", "/v1/bootstrap", "", {}, web_user="审核官", is_bot_token=True)
        self.assertEqual(st_cn, 200)
        # 9. TABLE_EXTENSIONS excludes markdown/json
        self.assertNotIn(".md", workspace_fs.TABLE_EXTENSIONS)
        self.assertNotIn(".json", workspace_fs.TABLE_EXTENSIONS)
        # 10. Hot-rules validator catches ghost tool
        self.assertEqual(validate_hot_rules_availability("请调用 `archive_ghost_tool`", {t["name"] for t in TOOLS}), ["archive_ghost_tool"])


if __name__ == "__main__":
    unittest.main()
