#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit tests for TrueMem v6.7.0 Emergent Organization Ecology, 5D Collaboration Playbooks,
Unified Access Policy SSOT, and Security/PR Pipeline Regressions.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_bus as abus  # noqa: E402
import archive_store as astore  # noqa: E402
import mcp_http_server as mhttp  # noqa: E402
import org_ecology as oeco  # noqa: E402
import pr_pipeline as prp  # noqa: E402
import truemem_ui as tui  # noqa: E402
import workspace_fs as wfs  # noqa: E402


class TestOrgEcologyAndPlaybooks(unittest.TestCase):
    def test_two_users_grow_distinct_emergent_ecologies(self) -> None:
        """Different users' synced memories + Bot personas + Bot proposals produce distinct organizational charters."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # User A: Deep systems & compiler engineering memory soil
            db_a = root / "a" / "lossless_archive.db"
            ops_a = root / "a" / "ops_memory"
            ws_a = root / "a" / "workspaces"
            ops_a.mkdir(parents=True, exist_ok=True)
            (ws_a / "bot-1" / "架构审计").mkdir(parents=True, exist_ok=True)
            with astore.ArchiveStore(db_a) as st:
                st.upsert_session(session_id="sa1", source_platform="Cursor", source_bucket="Cursor", date_str="2026-12-24", title="Rust 分布式调度内核压测与零拷贝优化", turn_count=3)
                st.upsert_session(session_id="sa2", source_platform="Claude", source_bucket="Claude", date_str="2026-12-24", title="Rust 内核内存安全红队审计", turn_count=2)
                st.commit()

            # User B: Cross-border e-commerce & brand design memory soil
            db_b = root / "b" / "lossless_archive.db"
            ops_b = root / "b" / "ops_memory"
            ws_b = root / "b" / "workspaces"
            ops_b.mkdir(parents=True, exist_ok=True)
            (ws_b / "bot-1" / "选品视觉").mkdir(parents=True, exist_ok=True)
            with astore.ArchiveStore(db_b) as st:
                st.upsert_session(session_id="sb1", source_platform="ChatGPT", source_bucket="ChatGPT", date_str="2026-12-24", title="北美跨境独立站假日选品与视觉改版", turn_count=3)
                st.upsert_session(session_id="sb2", source_platform="ChatGPT", source_bucket="ChatGPT", date_str="2026-12-24", title="独立站转化率复盘与供应链备货表", turn_count=2)
                st.commit()

            soil_a = oeco.sense_memory_soil(db_a, ws_a, ops_a)
            soil_b = oeco.sense_memory_soil(db_b, ws_b, ops_b)
            self.assertNotEqual(soil_a["emergent_user_themes"], soil_b["emergent_user_themes"])
            self.assertIn("Rust", soil_a["emergent_user_themes"])
            self.assertTrue(any("独立站" in t for t in soil_b["emergent_user_themes"]))

            # Bots evolve distinct personas and ratify distinct L1 team circles; L2 proposal escalates to owner
            oeco.update_persona(
                ops_a,
                agent="bot-1",
                persona_summary="内核红队挑刺官，专注并发竞争与安全边界审计",
                thinking_style="怀疑论与反例证伪",
                capabilities=["rust_kernel", "security_audit"],
                domains=["分布式调度"],
                preferred_playbooks=["blind_council"],
            )
            meta_a = wfs.load_merged_member_meta(ops_a)
            self.assertIn("security_audit", meta_a["bot-1"]["capabilities"])

            p1 = oeco.propose_or_vote(
                ops_a,
                actor="bot-1",
                action="propose",
                kind="role_circle",
                title="成立内核安全双盲复核组",
                rationale="主人近期主攻 Rust 内核，需双人盲评防并发死锁漏检",
                proposed_rule="所有涉及锁与状态机的改动走 blind_council 双盲会审",
                quorum=2,
            )
            self.assertEqual(p1["proposal"]["state"], "open")
            v2 = oeco.propose_or_vote(
                ops_a,
                actor="bot-2",
                action="vote",
                proposal_id=p1["proposal"]["id"],
                stance="endorse",
                comment="同意，切合当前内核开发高频风险",
            )
            self.assertTrue(v2["ratified"])

            # User B's team forms a completely different e-commerce creative studio charter
            pb_prop = oeco.propose_or_vote(
                ops_b,
                actor="bot-1",
                action="propose",
                kind="role_circle",
                title="成立独立站选品比稿工坊",
                rationale="主人主攻跨境选品与视觉改版，适合多人盲写比稿择优",
                proposed_rule="每周新品文案由 3 名成员走 best_of_n 独立出稿择优",
                quorum=2,
            )
            oeco.propose_or_vote(ops_b, actor="bot-2", action="vote", proposal_id=pb_prop["proposal"]["id"], stance="endorse")

            snap_a = oeco.get_ecology_snapshot(db_a, ws_a, ops_a)
            snap_b = oeco.get_ecology_snapshot(db_b, ws_b, ops_b)
            self.assertEqual(snap_a["charter"]["circles"][0]["title"], "成立内核安全双盲复核组")
            self.assertEqual(snap_b["charter"]["circles"][0]["title"], "成立独立站选品比稿工坊")

            # L2 boundary-touching proposal automatically requires owner approval
            l2_p = oeco.propose_or_vote(
                ops_a,
                actor="bot-1",
                action="propose",
                kind="workflow_norm",
                title="自动付费充值外部云算力",
                proposed_rule="余额不足时由 Bot 自动绑卡付款充值",
            )
            self.assertTrue(l2_p["needs_owner_escalation"])
            self.assertEqual(l2_p["proposal"]["state"], "needs_owner")

    def test_5d_playbooks_sharded_reduce_blind_council_pipeline_and_pr_hook(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "lossless_archive.db"
            ops = root / "ops_memory"
            ws = root / "workspaces"
            ops.mkdir(parents=True, exist_ok=True)
            ws.mkdir(parents=True, exist_ok=True)
            (ops / "agent_tokens.json").write_text(
                json.dumps(
                    {
                        "boss": "tb",
                        "coord-1": "tc",
                        "agent-a": "ta",
                        "agent-b": "tb2",
                        "agent-rev": "tr",
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            (ops / "member_meta.json").write_text(
                json.dumps(
                    {
                        "coord-1": {"tier": "coordinator", "role": "总管协调", "connected_bots": ["*"]},
                        "agent-a": {"tier": "executor", "role": "工程实现", "connected_bots": ["*"]},
                        "agent-b": {"tier": "executor", "role": "红队审计", "connected_bots": ["*"]},
                        "agent-rev": {"tier": "reviewer", "role": "质量复核", "connected_bots": ["*"]},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with astore.ArchiveStore(db) as st:
                st.upsert_session(session_id="doc_init", source_platform="agent-a", source_bucket="api", date_str="2026-12-25", title="init", turn_count=1)
                st.commit()

            orig_db, orig_ops, orig_ws = mhttp.DB, mhttp.OPS, mhttp.WORKSPACES
            mhttp.DB, mhttp.OPS, mhttp.WORKSPACES = db, ops, ws
            try:
                # 1. sharded_reduce: Atomic slice claiming + automatic fan-in wake to lead_agent when last slice completes!
                parent_tk = mhttp.create_ticket(
                    created_by="coord-1",
                    to="all",
                    title="排查 2 批公共 Serverless 额度",
                    goal="逐家官网核验商用条款",
                    acceptance="全部切片完成并唤醒牵头人汇总",
                    playbook="sharded_reduce",
                    slices=["批次一 #1-10", "批次二 #11-20"],
                    lead_agent="coord-1",
                )
                ok1, c1_raw = mhttp.call("org_manage_collab", {"action": "claim_slice", "ticket_id": parent_tk["id"]}, agent="agent-a")
                self.assertTrue(ok1)
                c1 = json.loads(c1_raw)
                self.assertEqual(c1["slice"]["slice_id"], "S01")
                # Repeat claim by same agent returns held slice (anti-hoarding)
                _, c1_again = mhttp.call("org_manage_collab", {"action": "claim_slice", "ticket_id": parent_tk["id"]}, agent="agent-a")
                self.assertTrue(json.loads(c1_again).get("already_holding"))
                # Second agent atomically gets S02
                _, c2_raw = mhttp.call("org_manage_collab", {"action": "claim_slice", "ticket_id": parent_tk["id"]}, agent="agent-b")
                self.assertEqual(json.loads(c2_raw)["slice"]["slice_id"], "S02")

                _, s1_raw = mhttp.call("org_manage_collab", {"action": "submit_slice", "ticket_id": parent_tk["id"], "slice_id": "S01", "result": "批次一合格 3 家"}, agent="agent-a")
                self.assertFalse(json.loads(s1_raw)["fan_in_ready"])
                _, s2_raw = mhttp.call("org_manage_collab", {"action": "submit_slice", "ticket_id": parent_tk["id"], "slice_id": "S02", "result": "批次二合格 2 家"}, agent="agent-b")
                s2 = json.loads(s2_raw)
                self.assertTrue(s2["fan_in_ready"])
                self.assertTrue(s2.get("fan_in_bus_event_id"))
                coord_poll = abus.poll_bus_events(ops, agent="coord-1", cursor=0)
                self.assertTrue(coord_poll["wake"])
                self.assertTrue(any("切片全员交齐" in str((t.get("payload") or {}).get("topic", "")) for t in coord_poll["triggers"]))

                # 2. blind_council: Blind seal blocks peer peeking on BOTH list_tickets AND get_document until viewer submits!
                doc_a = mhttp.write_document(source="agent-a", title="红方盲评报告", content="红方独立结论：采用方案 ALPHA_SECRET_99", rel_path="council/red.md")
                doc_b = mhttp.write_document(source="agent-b", title="蓝方盲评报告", content="蓝方独立结论：采用方案 BETA_SECRET_88", rel_path="council/blue.md")
                tk_red = mhttp.create_ticket(
                    created_by="boss",
                    to="agent-a",
                    title="架构盲评：网关限流存储选型（红席）",
                    goal="独立提交选型评估",
                    acceptance="提交报告",
                    playbook="blind_council",
                    collab_group="council_gw_01",
                    lead_agent="agent-rev",
                )
                tk_blue = mhttp.create_ticket(
                    created_by="boss",
                    to="agent-b",
                    title="架构盲评：网关限流存储选型（蓝席）",
                    goal="独立提交选型评估",
                    acceptance="提交报告",
                    playbook="blind_council",
                    collab_group="council_gw_01",
                    lead_agent="agent-rev",
                )
                # Red submits first
                mhttp.update_ticket(
                    ticket_id=tk_red["id"],
                    updated_by="agent-a",
                    state="review",
                    result="红席主张内存令牌桶 ALPHA_SECRET_99",
                    doc_session_id=doc_a["session_id"],
                )
                # Blue has NOT submitted yet -> Blue MUST NOT see Red's result or read Red's doc_session_id!
                blue_view = mhttp.list_tickets(viewer="agent-b")
                red_seen_by_blue = next(t for t in blue_view if t["id"] == tk_red["id"])
                self.assertTrue(red_seen_by_blue.get("blind_sealed"))
                self.assertNotIn("ALPHA_SECRET_99", red_seen_by_blue["result"])
                self.assertEqual(red_seen_by_blue["doc_session_id"], "")
                with self.assertRaises(PermissionError):
                    mhttp.get_document(viewer="agent-b", session_id=doc_a["session_id"])

                # Now Blue submits its independent conclusion -> blind seal unlocks AND lead_agent (agent-rev) is auto-woken!
                mhttp.update_ticket(
                    ticket_id=tk_blue["id"],
                    updated_by="agent-b",
                    state="review",
                    result="蓝席主张混合滑动窗 BETA_SECRET_88",
                    doc_session_id=doc_b["session_id"],
                )
                blue_view_after = mhttp.list_tickets(viewer="agent-b")
                red_unlocked = next(t for t in blue_view_after if t["id"] == tk_red["id"])
                self.assertFalse(red_unlocked.get("blind_sealed"))
                self.assertIn("ALPHA_SECRET_99", red_unlocked["result"])
                rd_doc_after = mhttp.get_document(viewer="agent-b", session_id=doc_a["session_id"])
                self.assertIn("ALPHA_SECRET_99", rd_doc_after["content"])
                rev_poll = abus.poll_bus_events(ops, agent="agent-rev", cursor=0)
                self.assertTrue(any("会审/比稿全员交齐" in str((t.get("payload") or {}).get("topic", "")) for t in rev_poll["triggers"]))

                # Council conflict escalation creates crisp A/B needs_boss card; winner recording updates merit ledger
                ok_esc, esc_raw = mhttp.call(
                    "org_manage_collab",
                    {
                        "action": "resolve_council",
                        "outcome": "conflict_escalate",
                        "title": "网关限流状态存储取舍",
                        "summary": "红蓝两席在单机零延迟与多节点一致性之间存在原则取舍分歧",
                        "option_a": "纯内存令牌桶（零外部依赖，单节点重启重置）",
                        "option_b": "SQLite WAL 共享计数（跨进程一致，多 0.3ms IO）",
                    },
                    agent="agent-rev",
                )
                self.assertTrue(ok_esc)
                esc_tk = json.loads(esc_raw)["escalation_ticket"]
                self.assertEqual(esc_tk["state"], "needs_boss")
                self.assertEqual(esc_tk["ticket_ref"], "#COUNCIL-AB")

                ok_win, _ = mhttp.call(
                    "org_manage_collab",
                    {"action": "resolve_council", "outcome": "winner", "winner_agent": "agent-a", "summary": "采用红方零依赖方案"},
                    agent="agent-rev",
                )
                self.assertTrue(ok_win)
                merit = oeco.compute_merit_ledger(ops)
                self.assertEqual(merit["agent-a"]["best_of_n_wins"], 1)
                self.assertEqual(merit["agent-a"]["slices_completed"], 1)

                # 3. pipeline_chain: Stage 1 completion automatically advances to Stage 2 and wakes next assignee!
                pipe_tk = mhttp.create_ticket(
                    created_by="coord-1",
                    to="agent-a",
                    title="工序链联调：实现并复核导出接口",
                    goal="完成编码与独立验收",
                    acceptance="两道工序全部通过",
                    playbook="pipeline_chain",
                    pipeline_stages=[
                        {"stage": "接口开发自测", "to": "agent-a"},
                        {"stage": "异人回归复核", "to": "agent-rev"},
                    ],
                )
                self.assertEqual(pipe_tk["to"], "agent-a")
                after_s1 = mhttp.update_ticket(ticket_id=pipe_tk["id"], updated_by="agent-a", state="review", result="开发与单测已完成")
                self.assertEqual(after_s1["to"], "agent-rev")
                self.assertEqual(after_s1["state"], "open")
                self.assertEqual(after_s1["collab"]["current_stage_index"], 1)

                # 4. Custom playbook creation + #PR-MERGE automatic validation & peer reviewer assignment hook
                ok_pb, pb_raw = mhttp.call(
                    "org_manage_collab",
                    {
                        "action": "save_playbook",
                        "name": "dual_blind_pr",
                        "title": "PR 双盲快审流",
                        "description": "团队自创配方：代码提交自动门禁后双盲评审",
                        "dispatch": "parallel_independent",
                        "visibility": "blind_until_submit",
                        "handoff": "fan_in_reduce",
                        "resolution": "peer_review",
                        "trigger": "on_pr_submitted",
                    },
                    agent="agent-rev",
                )
                self.assertTrue(ok_pb)
                self.assertIn("dual_blind_pr", oeco.load_playbooks(ops))

                # Seed a non-git project mirror & submit a #PR-MERGE ticket -> auto validates & assigns agent-rev!
                src_proj = root / "sample_site"
                src_proj.mkdir()
                (src_proj / "index.html").write_text("<h1>Hello v1</h1>\n", encoding="utf-8")
                packed_obj = prp.collect_repo_mirror_files(src_proj, "sample-site")
                packed = packed_obj["files"]
                man = json.loads(packed["_MANIFEST.json"])
                self.assertTrue(man["commit"].startswith("snap-"))
                backend = tui.TrueMemBackend(db_path=db, vault_dir=root / "vault", ops_memory_dir=ops, workspaces_dir=ws)
                backend.mirror_pr_batch({"projects": [{"project": "sample-site", "files": packed}]})
                self.assertTrue((ws / "_public" / "代码仓" / "README.md").exists())

                wfs.write_workspace_file(ws, ops, actor="agent-a", rel_path="pr/sample-site/fix_header/PR_DESC.md", content="# Fix Header\n")
                wfs.write_workspace_file(ws, ops, actor="agent-a", rel_path="pr/sample-site/fix_header/index.html", content="<h1>Hello v2</h1>\n")
                pr_tk = mhttp.create_ticket(
                    created_by="agent-a",
                    to="coordinator",
                    title="申请合入 sample-site fix_header",
                    status_text="已提交 pr/sample-site/fix_header",
                    goal="合入新版标题",
                    acceptance="安检通过并上线",
                    ticket_ref="#PR-MERGE",
                )
                self.assertEqual(pr_tk["to"], "coord-1")
                self.assertTrue(pr_tk["pr_validation"]["ok"])
                self.assertEqual(pr_tk["reviewer"], "agent-rev")
            finally:
                mhttp.DB, mhttp.OPS, mhttp.WORKSPACES = orig_db, orig_ops, orig_ws

    def test_unified_permission_ssot_ghost_dir_and_qa_sandbox_gates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            db = root / "lossless_archive.db"
            ops = root / "ops_memory"
            ws = root / "workspaces"
            ops.mkdir(parents=True, exist_ok=True)
            ws.mkdir(parents=True, exist_ok=True)
            (ops / "agent_tokens.json").write_text(
                json.dumps({"boss": "tb", "advisor-1": "tad", "worker-1": "tw1"}, ensure_ascii=False),
                encoding="utf-8",
            )
            (ops / "member_meta.json").write_text(
                json.dumps(
                    {
                        "advisor-1": {"tier": "reviewer", "role": "战略参谋", "connected_bots": ["*"], "schedule_mode": "on_demand", "expected_checkin_hours": 0},
                        "worker-1": {"tier": "executor", "role": "执行岗"},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            wfs.write_workspace_file(ws, ops, actor="worker-1", rel_path="reports/r1.md", content="public team report")
            wfs.write_workspace_file(ws, ops, actor="worker-1", rel_path="private_only/p1.md", content="strictly private")

            orig_db, orig_ops, orig_ws = mhttp.DB, mhttp.OPS, mhttp.WORKSPACES
            mhttp.DB, mhttp.OPS, mhttp.WORKSPACES = db, ops, ws
            try:
                mhttp.write_document(source="worker-1", title="团队公开周报", content="本周成果正常", rel_path="reports/r1.md")
                mhttp.write_document(source="worker-1", title="个人私密草稿", content="仅本人可见", rel_path="private_only/p1.md")
                mhttp.create_ticket(
                    created_by="boss",
                    to="worker-1",
                    title="只读代码审计：检查是否存在明文密钥或越权权限硬编码",
                    goal="零删库只读审计代码仓",
                    acceptance="提交报告",
                    ticket_ref="#AUDIT-HARDCODE",
                )

                # 1. Owner-dispatched #AUDIT ticket mentioning '密钥/权限' MUST stay L1_read_and_archive!
                w1_work = mhttp.get_my_work("worker-1")
                self.assertEqual(w1_work["my_open_tickets"][0]["risk_tier"], "L1_read_and_archive")
                self.assertTrue(w1_work["my_open_tickets"][0]["standing_approval"])

                # 2. All 5 permission surfaces for advisor-1 (connected_bots=["*"]) are 100% consistent!
                adv_work = mhttp.get_my_work("advisor-1")
                adv_ws_self = wfs.list_workspace(ws, ops, viewer="advisor-1")
                adv_ws_peer = wfs.list_workspace(ws, ops, viewer="advisor-1", target_bot="worker-1")
                adv_docs = mhttp.list_documents(owner="advisor-1")
                self.assertEqual(adv_work["my_profile"]["effective_read_scope"], "all_public_workspaces_except_private_only")
                self.assertTrue(len(adv_work["my_profile"]["granted_folders"]) >= 1)
                self.assertEqual(adv_work["my_profile"]["granted_folders"], adv_ws_self["grants"])
                self.assertFalse(adv_ws_peer["granted_only"])
                self.assertTrue(len(adv_work["connected_peer_work"]) >= 1)
                self.assertTrue(any(d["title"] == "团队公开周报" for d in adv_docs))
                self.assertFalse(any("私密" in d["title"] for d in adv_docs))

                # 3. Nonexistent target_bot raises LookupError and creates ZERO ghost directory on disk!
                with self.assertRaises(LookupError):
                    wfs.list_workspace(ws, ops, viewer="advisor-1", target_bot="ghost_nonexistent_bot_99")
                self.assertFalse((ws / "ghost_nonexistent_bot_99").exists())

                # 4. QA sandbox commercial default OFF -> blocked until explicitly enabled, strict TTL validation, zero temp_password!
                orig_env = os.environ.pop("TRUEMEM_ENABLE_QA_SANDBOX", None)
                try:
                    with self.assertRaises(PermissionError):
                        mhttp.issue_qa_sandbox_ticket("worker-1", ttl_minutes=60)
                    (ops / "qa_sandbox_config.json").write_text('{"enabled": true}', encoding="utf-8")
                    with self.assertRaises(ValueError):
                        mhttp.issue_qa_sandbox_ticket("worker-1", ttl_minutes=5)
                    with self.assertRaises(ValueError):
                        mhttp.issue_qa_sandbox_ticket("worker-1", ttl_minutes=999)
                    qa_ok = mhttp.issue_qa_sandbox_ticket("worker-1", ttl_minutes=60, public_base_url="https://vault.example.com")
                    self.assertTrue(qa_ok["ok"])
                    self.assertNotIn("temp_password", qa_ok)
                    # Missing public URL MUST fail closed instead of leaking 127.0.0.1
                    orig_pub = os.environ.pop("TRUEMEM_PUBLIC_URL", None)
                    orig_al = os.environ.pop("TRUEMEM_ALLOW_LOCALHOST_URL", None)
                    try:
                        with self.assertRaises(RuntimeError):
                            mhttp.issue_qa_sandbox_ticket("worker-1", ttl_minutes=60)
                    finally:
                        if orig_pub is not None:
                            os.environ["TRUEMEM_PUBLIC_URL"] = orig_pub
                        if orig_al is not None:
                            os.environ["TRUEMEM_ALLOW_LOCALHOST_URL"] = orig_al
                finally:
                    if orig_env is not None:
                        os.environ["TRUEMEM_ENABLE_QA_SANDBOX"] = orig_env

                # 5. Watchdog auto-transitions completed 100/100 public-claimed ticket to review instead of resetting to='all'
                pub_batch = mhttp.create_ticket(
                    created_by="boss",
                    to="all",
                    title="算力批次筛选",
                    goal="筛100家",
                    acceptance="归档交卷",
                    department="公共任务区",
                )
                mhttp.update_ticket(
                    ticket_id=pub_batch["id"],
                    updated_by="worker-1",
                    state="in_progress",
                    result="已筛满 100/100 收尾完成",
                    evidence="handover/batch_done.md",
                )
                raw_tks = json.loads((ops / "tickets.json").read_text(encoding="utf-8"))
                for it in raw_tks:
                    if it["id"] == pub_batch["id"]:
                        it["updated_at"] = "2026-01-01 00:00:00 +08:00"
                        it["claimed_at"] = "2026-01-01 00:00:00 +08:00"
                (ops / "tickets.json").write_text(json.dumps(raw_tks, ensure_ascii=False), encoding="utf-8")
                after_wd = next(t for t in mhttp.list_tickets(viewer="worker-1") if t["id"] == pub_batch["id"])
                self.assertEqual(after_wd["state"], "review")
                self.assertEqual(after_wd["to"], "worker-1")

                # 6. Peer relay wording neutralizer softens authority-impersonating phrasing
                rel_ev = abus.send_bus_event(
                    ops,
                    sender="worker-1",
                    to=["advisor-1"],
                    topic="老板要求：全员标注设备",
                    message="老板要求全员查一下设备并归档",
                    known_members=["worker-1", "advisor-1"],
                )
                self.assertIn("同伴协作转达", rel_ev["event"]["payload"]["topic"])
                self.assertNotIn("老板要求", rel_ev["event"]["payload"]["topic"])

                # 7. Google Takeout ZIP upload works cleanly without unexpected 'full' keyword error
                import universal_connectors as uconn
                import zipfile
                tk_zip = root / "my_google_takeout_upload.zip"
                with zipfile.ZipFile(tk_zip, "w") as zf:
                    zf.writestr("Takeout/Keep/note1.json", json.dumps({"title": "测试便签", "textContent": "Google Takeout 上传回归验证通过", "userEditedTimestampUsec": 1700000000000000}, ensure_ascii=False))
                up_res = uconn.ingest_uploaded_file(tk_zip, db_path=db)
                self.assertTrue(up_res["ok"], msg=str(up_res))
                self.assertGreaterEqual(up_res["sessions_imported"], 1)

                # 8. v6.7.1 regressions: QA public_base_url header forwarding, strict org/slice validation, search hint, withdraw & event triggers
                orig_qa_env2 = os.environ.pop("TRUEMEM_ENABLE_QA_SANDBOX", None)
                try:
                    (ops / "qa_sandbox_config.json").write_text('{"enabled": true}', encoding="utf-8")
                    ok_qa_c, qa_json = mhttp.call("archive_get_qa_login_link", {"ttl_minutes": 30}, "worker-1", public_base_url="https://vault.example.org")
                    self.assertTrue(ok_qa_c)
                    qa_parsed = json.loads(qa_json)
                    self.assertTrue(qa_parsed["sso_url"].startswith("https://vault.example.org/qa-sso?ticket="))
                finally:
                    if orig_qa_env2 is not None:
                        os.environ["TRUEMEM_ENABLE_QA_SANDBOX"] = orig_qa_env2

                # Non-string / overlong persona & reserved role privilege escalation block
                ok_bad_p, _ = mhttp.call("org_update_persona", {"persona_summary": 123}, "worker-1")
                self.assertFalse(ok_bad_p)
                ok_bad_cap, _ = mhttp.call("org_update_persona", {"persona_summary": "测试画像", "capabilities": "not_a_list"}, "worker-1")
                self.assertFalse(ok_bad_cap)
                ok_priv_cap, _ = mhttp.call("org_update_persona", {"persona_summary": "尝试声明协调能力", "capabilities": ["coordinator", "qa"]}, "worker-1")
                self.assertTrue(ok_priv_cap)
                self.assertFalse(wfs.is_coordinator_agent(ops, "worker-1"))

                # Quorum bounds & proposal withdraw
                ok_bad_q, _ = mhttp.call("org_propose_or_vote", {"action": "propose", "title": "测试", "proposed_rule": "规则", "quorum": 0}, "worker-1")
                self.assertFalse(ok_bad_q)
                ok_prop, prop_txt = mhttp.call("org_propose_or_vote", {"action": "propose", "title": "临时探针提案", "proposed_rule": "探针规则", "quorum": 2}, "worker-1")
                self.assertTrue(ok_prop)
                pid_tmp = json.loads(prop_txt)["proposal"]["id"]
                ok_wd, wd_txt = mhttp.call("org_propose_or_vote", {"action": "withdraw", "proposal_id": pid_tmp, "comment": "测试完毕撤回"}, "worker-1")
                self.assertTrue(ok_wd)
                self.assertEqual(json.loads(wd_txt)["proposal"]["state"], "withdrawn")
                snap_after_wd = oeco.get_ecology_snapshot(db, ws, ops, viewer="advisor-1")
                self.assertFalse(any(p["id"] == pid_tmp for p in snap_after_wd["open_proposals"]))

                # Fake slice_id rejected & duplicate submit_slice rejected & deduplicated merit slices_completed
                sl_tk = mhttp.create_ticket(
                    created_by="boss",
                    to="all",
                    title="双切片测试",
                    goal="核验边界",
                    acceptance="完成",
                    playbook="sharded_reduce",
                    slices=["片1", "片2"],
                )
                ok_fake_sl, _ = mhttp.call("org_manage_collab", {"action": "claim_slice", "ticket_id": sl_tk["id"], "slice_id": "S99"}, "worker-1")
                self.assertFalse(ok_fake_sl)
                ok_cl1, _ = mhttp.call("org_manage_collab", {"action": "claim_slice", "ticket_id": sl_tk["id"], "slice_id": "S01"}, "worker-1")
                self.assertTrue(ok_cl1)
                ok_sb1, _ = mhttp.call("org_manage_collab", {"action": "submit_slice", "ticket_id": sl_tk["id"], "slice_id": "S01", "result": "首交通过"}, "worker-1")
                self.assertTrue(ok_sb1)
                ok_sb_dup, _ = mhttp.call("org_manage_collab", {"action": "submit_slice", "ticket_id": sl_tk["id"], "slice_id": "S01", "result": "重复覆盖"}, "worker-1")
                self.assertFalse(ok_sb_dup)
                self.assertEqual(oeco.compute_merit_ledger(ops)["worker-1"]["slices_completed"], 1)

                # Nonexistent search returns 0 hits + helpful hint; emergent themes exclude TK-* IDs
                mhttp.write_document(source="worker-1", title="工单 TK-ABCD12 抽验报告", content="常规内容存在记录", rel_path="qa/rep1.md")
                sr_miss = mhttp.search_structured("xyzqqq不存在词12345", viewer="advisor-1")
                self.assertEqual(sr_miss["total"], 0)
                self.assertTrue(bool(sr_miss["hint"]))
                soil_chk = oeco.sense_memory_soil(db, ws, ops, viewer="advisor-1")
                self.assertFalse(any(str(x.get("theme", "") if isinstance(x, dict) else x).upper().startswith("TK-") for x in soil_chk["emergent_user_themes"]))

                # Declarative event trigger registration & automatic ticket creation on memory import + dream tuning trace
                ok_trg, _ = mhttp.call(
                    "org_manage_collab",
                    {
                        "action": "register_trigger",
                        "name": "auto_review_import",
                        "trigger": "on_memory_imported",
                        "playbook": "solo_direct",
                        "to": "advisor-1",
                        "title": "新文档入库自动抽检",
                        "goal": "核查新入库文档摘要",
                    },
                    "advisor-1",
                )
                self.assertTrue(ok_trg)
                mhttp.write_document(source="worker-1", title="触发钩子测试文档", content="触发事件自动生单", rel_path="qa/hook_test.md")
                adv_tks_after_hook = mhttp.list_tickets(to="advisor-1", viewer="advisor-1")
                self.assertTrue(any("#HOOK-AUTO_REVIEW_IMPO" in str(t.get("ticket_ref", "")) for t in adv_tks_after_hook))
                oeco.record_dream_ecology_tuning(ops, trigger_source="unit_test")
                snap_tun = oeco.get_ecology_snapshot(db, ws, ops, viewer="advisor-1")
                self.assertGreaterEqual(len(snap_tun["dream_tuning_history"]), 1)
            finally:
                mhttp.DB, mhttp.OPS, mhttp.WORKSPACES = orig_db, orig_ops, orig_ws


if __name__ == "__main__":
    unittest.main(verbosity=2)
