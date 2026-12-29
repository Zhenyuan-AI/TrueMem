#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TrueMem v6.6.0 原生母仓 PR 协同流水线全链路端到端自测（镜像 -> PR 提交 -> 安全拦截 -> Diff 校验 -> 干跑与真合并 -> 目标仓单测）。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import pr_pipeline as prp  # noqa: E402
import truemem_ui as tmui  # noqa: E402
import workspace_fs as wfs  # noqa: E402


class TestPRPipeline(unittest.TestCase):
    def test_end_to_end_mirror_validate_security_gate_and_apply(self):
        with tempfile.TemporaryDirectory(prefix="truemem_pr_test_") as td:
            tmp = Path(td)
            repo = tmp / "demo-site"
            ws = tmp / "workspaces"
            ops = tmp / "ops_memory"
            repo.mkdir(parents=True)
            ws.mkdir(parents=True)
            ops.mkdir(parents=True)

            # 1. Seed sample repo with normal files + a secret .env + dotdir + personal gmail in README
            (repo / "index.html").write_text("<h1>Hello V1</h1>\n", encoding="utf-8")
            (repo / "README.md").write_text("Contact private@gmail.com or hello@mylifeosai.xyz\n", encoding="utf-8")
            (repo / ".env").write_text("SECRET_KEY=sk-live-never-mirror-12345678901234567890\n", encoding="utf-8")
            (repo / ".github" / "workflows").mkdir(parents=True)
            (repo / ".github" / "workflows" / "ci.yml").write_text("name: CI\n", encoding="utf-8")

            mir = prp.mirror_repo_to_public(repo, "demo-site", ws)
            self.assertTrue(mir["ok"])
            pub_dir = ws / "_public" / "代码仓" / "demo-site"
            self.assertTrue((pub_dir / "index.html").exists())
            self.assertTrue((pub_dir / "_MANIFEST.json").exists())
            self.assertFalse((pub_dir / ".env").exists(), ".env must NEVER be mirrored!")
            self.assertFalse((pub_dir / ".github").exists(), "dotdirs must not be mirrored so Bots never hit hidden-path 403!")
            mir_readme = (pub_dir / "README.md").read_text(encoding="utf-8")
            self.assertNotIn("private@gmail.com", mir_readme)
            self.assertIn("hello@mylifeosai.xyz", mir_readme)

            # Verify regular cloud Bot (muse-1) can list & read ALL mirrored files, but CANNOT overwrite _public/代码仓/
            pub_list = wfs.list_workspace(ws, ops, viewer="muse-1", target_bot="_public", folder="代码仓/demo-site", recursive=True)
            listed_names = {e["name"] for e in pub_list["entries"]}
            self.assertIn("index.html", listed_names)
            self.assertIn("_MANIFEST.json", listed_names)
            pub_read = wfs.read_workspace_file(ws, ops, viewer="muse-1", target_bot="_public", rel_path="代码仓/demo-site/index.html")
            self.assertIn("Hello V1", pub_read["content"])
            with self.assertRaises(PermissionError):
                wfs.write_workspace_file(ws, ops, actor="muse-1", target_bot="_public", rel_path="代码仓/demo-site/hack.txt", content="nope")

            # 2. Bot submits a BAD PR containing a plaintext API key -> security gate MUST block!
            wfs.write_workspace_file(ws, ops, actor="muse-2", rel_path="pr/demo-site/bad-pr/PR_DESC.md", content="# Bad PR\n")
            wfs.write_workspace_file(
                ws, ops, actor="muse-2",
                rel_path="pr/demo-site/bad-pr/app.js",
                content="const token = 'eyJhIjoiMGUwMzcwMDhhM2U3NmZiZDZlZjVmNjRkN2I5ZGFkMjUi';\n",
            )
            bad_val = prp.validate_pr_submission(ws, bot="muse-2", project_name="demo-site", pr_name="bad-pr")
            self.assertFalse(bad_val["ok"])
            self.assertTrue(any("Tunnel Token" in x for x in bad_val["issues"]), f"Expected token block, got: {bad_val['issues']}")

            # 3. Bot submits a CLEAN PR updating index.html -> MUST pass, produce unified diff, dry-run zero mutation, execute updates repo!
            wfs.write_workspace_file(ws, ops, actor="muse-2", rel_path="pr/demo-site/fix-hero/PR_DESC.md", content="# Fix Hero\nUpdated heading to V2.\n")
            wfs.write_workspace_file(ws, ops, actor="muse-2", rel_path="pr/demo-site/fix-hero/index.html", content="<h1>Hello V2</h1>\n")
            listing = prp.list_pr_submissions(ws)
            self.assertEqual(listing["pr_count"], 2)
            good_val = prp.validate_pr_submission(ws, bot="muse-2", project_name="demo-site", pr_name="fix-hero")
            self.assertTrue(good_val["ok"], f"Clean PR failed: {good_val}")
            self.assertIn("-<h1>Hello V1</h1>", good_val["diffs"]["index.html"])
            self.assertIn("+<h1>Hello V2</h1>", good_val["diffs"]["index.html"])

            # 4. TrueMemBackend API methods + QA sandbox guard
            be = tmui.TrueMemBackend(
                db_path=tmp / "test.db",
                vault_dir=tmp / "vault",
                ops_memory_dir=ops,
                workspaces_dir=ws,
            )
            mb = be.mirror_pr_batch(
                {
                    "readme": "# Code Mirror Index\n",
                    "projects": [{"project": "batch-demo", "files": {"README.md": "Mail user@gmail.com\n", ".env": "skip"}}],
                },
                actor="boss",
            )
            self.assertTrue(mb["ok"])
            self.assertEqual(mb["projects"], ["batch-demo"])
            self.assertFalse((ws / "_public" / "代码仓" / "batch-demo" / ".env").exists())
            self.assertNotIn("user@gmail.com", (ws / "_public" / "代码仓" / "batch-demo" / "README.md").read_text(encoding="utf-8"))
            be_list = be.list_pr_submissions()
            self.assertGreaterEqual(len(be_list["mirrored_projects"]), 2)
            be_val = be.validate_pr_submission({"bot": "muse-2", "project": "demo-site", "pr_name": "fix-hero"})
            self.assertTrue(be_val["ok"])
            sb_code, sb_res = be.handle_qa_sandbox_post("/api/pr/mirror-batch", {}, "qa_sandbox")
            self.assertEqual(int(sb_code), 403)
            self.assertFalse(sb_res["ok"])

            # Dry-run MUST NOT modify target repo
            dry = prp.apply_pr_submission(ws, bot="muse-2", project_name="demo-site", pr_name="fix-hero", target_repo_dir=repo, dry_run=True)
            self.assertTrue(dry["ok"] and dry["dry_run"])
            self.assertEqual((repo / "index.html").read_text(encoding="utf-8"), "<h1>Hello V1</h1>\n")

            # Real apply updates target repo cleanly
            real = prp.apply_pr_submission(ws, bot="muse-2", project_name="demo-site", pr_name="fix-hero", target_repo_dir=repo, dry_run=False)
            self.assertTrue(real["ok"] and not real["dry_run"])
            self.assertEqual((repo / "index.html").read_text(encoding="utf-8"), "<h1>Hello V2</h1>\n")

    def test_v661_test_ticket_l1_risk_and_live_coverage_sync(self):
        import mcp_http_server as mhttp

        # 1) #TEST-* tickets mentioning "零明文密钥" / "发布" MUST stay L1_read_and_archive (fixes muse-4 TK-653033)
        tk = {
            "id": "TK-653033",
            "to": "muse-4",
            "state": "open",
            "ticket_ref": "#TEST-V660",
            "title": "[v6.6.0 全员独立复测] 验证母仓 PR 流程发布",
            "goal": "确认零明文密钥直写子仓",
        }
        tier, standing = mhttp._classify_ticket_risk(tk)
        self.assertEqual(tier, "L1_read_and_archive")
        self.assertTrue(standing)

        # Boss-targeted ticket still remains L2
        tier_b, standing_b = mhttp._classify_ticket_risk({"to": "boss", "state": "open", "ticket_ref": "#TEST-V660", "title": "t"})
        self.assertEqual(tier_b, "L2_owner_decision")
        self.assertFalse(standing_b)

        # v6.6.2 (TK-8F3505): review/done tickets retain risk_tier & standing_approval
        rev_out = mhttp._attach_execution_directive({"id": "TK-1", "to": "muse-3", "state": "review", "ticket_ref": "#TEST-V662", "title": "test"})
        self.assertEqual(rev_out["risk_tier"], "L1_read_and_archive")
        self.assertTrue(rev_out["standing_approval"])
        self.assertEqual(rev_out["workflow_hint"], "awaiting_review")

    def test_v662_chinese_qa_sso_cookie_and_short_tm_masking(self):
        import pii_sanitizer

        # 1) TK-5CC14B: Chinese QA username cookie MUST be pure ASCII (latin-1 header safe) and round-trip cleanly
        with tempfile.TemporaryDirectory(prefix="truemem_cookie_test_") as td:
            tmp = Path(td)
            be = tmui.TrueMemBackend(db_path=tmp / "t.db", vault_dir=tmp / "v", ops_memory_dir=tmp / "ops", workspaces_dir=tmp / "ws")
            for uname in ("qa_青简", "qa_muse-7-安卓pk110", "boss"):
                cval = be.issue_session_cookie_value(uname, ttl_sec=3600)
                cval.encode("latin-1")  # MUST NOT raise UnicodeEncodeError!
                self.assertEqual(be.verify_session_cookie_value(cval), uname)

        # 2) TK-02AB73: Short tm_ and tg_admin_ fake keys MUST be masked by pii_sanitizer
        s1 = pii_sanitizer.sanitize_text("token=tm_fake_123456 and tg_admin_98765432", redact_pii=False, fix_homophone=False)
        self.assertNotIn("tm_fake_123456", s1)
        self.assertNotIn("tg_admin_98765432", s1)
        self.assertIn("****", s1)

    def test_v663_crlf_normalized_diff_and_new_file_body_preview(self):
        with tempfile.TemporaryDirectory(prefix="truemem_diff_v663_") as td:
            tmp = Path(td)
            ws = tmp / "ws"
            ops = tmp / "ops"
            base = ws / "_public" / "代码仓" / "demo"
            base.mkdir(parents=True)
            (base / "index.html").write_bytes(b"line1\r\nline2\r\nline3\r\n")
            wfs.write_workspace_file(ws, ops, actor="muse-2", rel_path="pr/demo/p1/PR_DESC.md", content="# desc\n")
            wfs.write_workspace_file(ws, ops, actor="muse-2", rel_path="pr/demo/p1/index.html", content="line1\nline2-fixed\nline3\n")
            wfs.write_workspace_file(ws, ops, actor="muse-2", rel_path="pr/demo/p1/new.md", content="hello added line\n")
            res = prp.validate_pr_submission(ws, bot="muse-2", project_name="demo", pr_name="p1")
            self.assertTrue(res["ok"])
            # CRLF vs LF must NOT diff unchanged line1/line3!
            self.assertNotIn("-line1", res["diffs"]["index.html"])
            self.assertIn("-line2", res["diffs"]["index.html"])
            self.assertIn("+line2-fixed", res["diffs"]["index.html"])
            # Added file MUST include real + content line!
            self.assertIn("+hello added line", res["diffs"]["new.md"])
            lst = prp.list_pr_submissions(ws)
            self.assertEqual(lst["prs"][0]["code_file_count"], 2)

    def test_v664_reviewer_closure_hard_guardrails(self):
        import mcp_http_server as mhttp

        with tempfile.TemporaryDirectory(prefix="truemem_rev_v664_") as td:
            tmp = Path(td)
            ops = tmp / "ops"
            ws = tmp / "ws"
            db = tmp / "t.db"
            ops.mkdir(parents=True)
            ws.mkdir(parents=True)
            (ops / "member_meta.json").write_text(
                json.dumps(
                    {
                        "muse-4": {"tier": "reviewer", "connected_bots": ["*"]},
                        "muse-3": {"tier": "reviewer", "connected_bots": ["*"]},
                        "muse-2": {"tier": "executor", "connected_bots": ["*"]},
                    }
                ),
                encoding="utf-8",
            )
            orig = (mhttp.OPS, mhttp.WORKSPACES, mhttp.DB)
            mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = ops, ws, db
            try:
                # 1) Reviewer (muse-4) CAN close another teammate's L1 review ticket
                t_ok = mhttp.create_ticket(created_by="boss", to="muse-2", title="L1 站点进度", goal="归档", acceptance="有证据", reviewer="muse-4")
                mhttp.update_ticket(ticket_id=t_ok["id"], updated_by="muse-2", state="review", result="已归档")
                closed = mhttp.update_ticket(ticket_id=t_ok["id"], updated_by="muse-4", state="done", result="核实通过")
                self.assertEqual(closed["state"], "done")

                # 2) Reviewer CANNOT close Boss L2 / needs_boss ticket
                t_boss = mhttp.create_ticket(created_by="muse-2", to="boss", title="请老板拍板付费", goal="确认预算", acceptance="老板决定")
                with self.assertRaises(PermissionError):
                    mhttp.update_ticket(ticket_id=t_boss["id"], updated_by="muse-4", state="done", result="越权")

                # 3) Reviewer CANNOT close to=antigravity dev / #PR-MERGE ticket
                t_pr = mhttp.create_ticket(created_by="muse-2", to="antigravity", title="S02 PR", goal="合并", acceptance="上线", ticket_ref="#PR-MERGE")
                with self.assertRaises(PermissionError):
                    mhttp.update_ticket(ticket_id=t_pr["id"], updated_by="muse-4", state="done", result="越权")

                # 4) Reviewer CANNOT self-close their own ticket -> auto-routes to review for peer reviewer muse-3!
                t_self = mhttp.create_ticket(created_by="boss", to="muse-4", title="muse-4 自己任务", goal="交付", acceptance="互审", reviewer="muse-3")
                self_res = mhttp.update_ticket(ticket_id=t_self["id"], updated_by="muse-4", state="done", result="尝试自关")
                self.assertEqual(self_res["state"], "review")
                peer_done = mhttp.update_ticket(ticket_id=t_self["id"], updated_by="muse-3", state="done", result="muse-3 互审通过")
                self.assertEqual(peer_done["state"], "done")

                # 5) Plain executor CANNOT close someone else's ticket
                t_other = mhttp.create_ticket(created_by="boss", to="muse-3", title="他人任务", goal="交付", acceptance="核实")
                with self.assertRaises(PermissionError):
                    mhttp.update_ticket(ticket_id=t_other["id"], updated_by="muse-2", state="done", result="越权")
            finally:
                mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = orig


if __name__ == "__main__":
    unittest.main()
