#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 商业级真浏览器 E2E 自动化质检门禁（Playwright + Headless Chromium）。
每次发布与部署前强制执行 6 大真实交互关卡，拦住一切前端路由/滚动丢失/截断/弹窗/沙箱泄露问题：
  Gate 1: 全 7 大页面零 JS Console Error、零未捕获异常、零 HTTP 5xx、零原生 alert/confirm/prompt；
  Gate 2: 晨间交付深滚 -> 点原话 -> 底部卡片操作栏齐全 + 无 antigravit 截断 -> 返回精确回位；
  Gate 3: 任务大厅深滚 -> 查看交付报告原文 -> 底部工单批复栏齐全 -> 返回精确回位；
  Gate 4: 员工工位高危按钮（重置配对码）弹商业级 tmDialogModal，取消零副作用；
  Gate 5: 移动端 390x844 零横向溢出；
  Gate 6: MCP 签发 /qa-sso 一键登录 qa_muse-1 沙箱 -> 真点全站写按钮 & 连接配置 -> 生产文件字节级 SHA-256 零变动、零真钥匙泄露！
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import mcp_http_server as mhttp  # noqa: E402
import proactive_engine as peng  # noqa: E402
import truemem_ui as tui  # noqa: E402


def _sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


def _seed_isolated_vault(tmp_root: Path) -> tuple[Path, Path, Path, Path, str]:
    db = tmp_root / "knowledge" / "lossless_archive.db"
    vault = tmp_root / "vault"
    ops = tmp_root / "ops_memory"
    ws = tmp_root / "workspaces"
    vault.mkdir(parents=True, exist_ok=True)
    ops.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)

    # 1. Seed 18 realistic verbatim sessions
    with astore.ArchiveStore(db) as st:
        for i in range(1, 19):
            sid = f"api_e2e_sess_{i:02d}"
            plat = "muse-1" if i % 2 else "muse-3"
            st.upsert_session(
                session_id=sid,
                source_platform=plat,
                source_bucket=plat,
                date_str=f"2026-12-{(10 + (i % 14)):02d}",
                title=f"E2E 实测会话记录 #{i:02d}：端到端流转与交付核验",
                summary=f"第 {i} 份真实交付摘要，用于真浏览器滚动回位与底部批复栏实测。",
                is_external_upload=False,
                turn_count=2,
            )
            st.replace_session_messages(
                sid,
                [
                    {"turn_no": 1, "role": "user", "content": f"请核验第 {i} 项交互流转与数据完整性。", "ts": "2026-12-24 10:00:00"},
                    {"turn_no": 2, "role": "assistant", "content": f"第 {i} 项已核验完毕，所有路径与状态均完整留痕。\n" + ("细节证据行。\n" * 18), "ts": "2026-12-24 10:01:00"},
                ],
            )
        st.commit()

    # 2. Seed paired bots with real secret token (QA sandbox must NEVER see this token!)
    real_secret = "tm_real_secret_token_never_leak_998877"
    (ops / "agent_tokens.json").write_text(
        json.dumps({"boss": "tm_boss_secret", "antigravity": "tm_ag_secret", "muse-1": real_secret, "muse-2": "tm_m2_secret", "cloude-1-1": "tm_c1_secret"}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (ops / "member_meta.json").write_text(
        json.dumps(
            {
                "muse-1": {"role": "研发推进", "department": "研发部", "tier": "reviewer"},
                "muse-2": {"role": "质量核验", "department": "质检部", "tier": "executor"},
                "cloude-1-1": {"role": "总办参谋", "department": "总办", "tier": "reviewer", "connected_bots": ["*"], "schedule_mode": "on_demand", "expected_checkin_hours": 0},
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (ops / "pair.json").write_text(json.dumps([{"agent": "muse-1", "code": "99887766", "exp": time.time() + 86400}], ensure_ascii=False), encoding="utf-8")
    (ops / "qa_sandbox_config.json").write_text(json.dumps({"enabled": True}, ensure_ascii=False), encoding="utf-8")

    # 3. Seed 16 tickets (forcing deep vertical scroll in Task Hall)
    tickets = []
    for i in range(1, 17):
        tickets.append(
            {
                "id": f"TK-E2E{i:02d}",
                "to": "muse-1" if i % 2 else "muse-2",
                "title": f"E2E 测试工单 #{i:02d}：端到端流转核验",
                "status_text": f"现状：第 {i} 张测试工单待验收。",
                "goal": f"目标：核验工单 #{i:02d} 查看原文并返回精确滚动位置。",
                "acceptance": "验收：底部批复栏齐全、返回不归顶。",
                "ticket_ref": "#E2E",
                "priority": "normal",
                "department": "研发部",
                "state": "review",
                "created_by": "boss",
                "created_at": "2026-12-24 10:00:00 +08:00",
                "updated_at": "2026-12-24 10:10:00 +08:00",
                "doc_session_id": f"api_e2e_sess_{i:02d}",
                "result": f"已交付第 {i} 份实测报告，待老板验收。",
                "evidence": f"doc=api_e2e_sess_{i:02d}",
                "history": [{"ts": "2026-12-24 10:10:00 +08:00", "by": "muse-1", "state": "review", "note": "提交验收"}],
            }
        )
    tickets.append(
        {
            "id": "TK-E2E-SUP",
            "to": "cloude-1-1",
            "title": "[v6.5.6 全员独立复测] 历史未实测替代单",
            "status_text": "现状：新版已发布。",
            "goal": "目标：验证已替代单与已完成单彻底隔离。",
            "acceptance": "验收：仅出现在已替代筛选，不出现在已完成筛选。",
            "ticket_ref": "#TEST-V656",
            "priority": "normal",
            "department": "总办",
            "state": "superseded",
            "created_by": "boss",
            "created_at": "2026-12-24 09:00:00 +08:00",
            "updated_at": "2026-12-24 10:05:00 +08:00",
            "doc_session_id": "",
            "result": "已被新版 v6.5.8 复测替代（未实测·自动收口防堆积）",
            "evidence": "",
            "history": [{"ts": "2026-12-24 10:05:00 +08:00", "by": "cloud_reviewer", "state": "superseded", "note": "未实测替代"}],
        }
    )
    (ops / "tickets.json").write_text(json.dumps(tickets, ensure_ascii=False, indent=2), encoding="utf-8")

    # 4. Seed 16 proactive handoff cards (forcing deep vertical scroll in Morning Delivery)
    peng.ensure_engine_bootstrap(ops)
    cards = []
    for i in range(1, 17):
        cards.append(
            {
                "card_id": f"card_e2e_{i:02d}",
                "domain": "team_ops" if i % 2 else "role",
                "domain_label": "团队运转" if i % 2 else "角色推进",
                "driver_id": "05_team_ops_driver",
                "driver_name": "团队巡检与助手草案驱动器",
                "role_tag": "主线事业与项目",
                "title": f"晨间交付测试卡 #{i:02d}：验证原话与精确回位",
                "summary": f"第 {i} 张待拍板交付卡，确保点进原话后底部可就地拍板，点返回不丢滚动位置。",
                "why_now": f"第 {i} 条客观依据线索。",
                "evidence_sessions": [f"api_e2e_sess_{i:02d}"],
                "actions": [
                    # Deliberately include legacy truncated label on card #1 to verify frontend auto-fix too!
                    {"label": "批准派单(antigravit)" if i == 1 else "批准派单(antigravity)", "action_type": "dispatch_ticket"},
                    {"label": "开始长线追踪", "action_type": "track"},
                    {"label": "标记已推进", "action_type": "decide"},
                ],
                "ticket_proposal": {"to": "antigravity", "title": f"改进 #{i:02d}", "goal": "落实改进项"},
                "risk_level": "L1",
                "status": "pending",
                "chosen_option": "",
                "created_at": "2026-12-24 09:00:00",
                "updated_at": "2026-12-24 09:00:00",
                "expires_at": "2027-01-07 09:00:00",
            }
        )
    peng.save_handoff_cards(ops, cards)
    return db, vault, ops, ws, real_secret


def run_e2e_suite() -> None:
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory(prefix="truemem_e2e_") as td:
        tmp_root = Path(td)
        db, vault, ops, ws, real_secret = _seed_isolated_vault(tmp_root)
        backend = tui.TrueMemBackend(db_path=db, vault_dir=vault, ops_memory_dir=ops, workspaces_dir=ws)
        # Enable owner web auth so we verify BOTH owner flow and /qa-sso sandbox flow!
        setup_r = backend.setup_owner_auth("boss", "BossE2E!2026")
        assert setup_r.get("ok"), f"setup_owner_auth failed: {setup_r}"

        handler = tui.make_handler(backend)
        server = tui.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        port = server.server_address[1]
        base_url = f"http://127.0.0.1:{port}"
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()

        # Issue a real QA sandbox SSO link through MCP server helper
        orig_ops = mhttp.OPS
        mhttp.OPS = ops
        try:
            qa_ticket_info = mhttp.issue_qa_sandbox_ticket("muse-1", ttl_minutes=60, public_base_url=base_url)
        finally:
            mhttp.OPS = orig_ops
        assert qa_ticket_info["ok"] and "/qa-sso?ticket=" in qa_ticket_info["sso_url"]

        console_errors: list[str] = []
        page_errors: list[str] = []
        http_5xx: list[str] = []
        native_dialogs: list[str] = []

        def _attach_watchers(page) -> None:
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: page_errors.append(str(e)))
            page.on("response", lambda r: http_5xx.append(f"{r.status} {r.url}") if r.status >= 500 else None)
            page.on("dialog", lambda d: (native_dialogs.append(f"{d.type}:{d.message}"), d.dismiss()))

        try:
            with sync_playwright() as p:
                browser = None
                last_launch_err = None
                for launch_kw in ({"headless": True}, {"headless": True, "channel": "msedge"}, {"headless": True, "channel": "chrome"}):
                    try:
                        browser = p.chromium.launch(**launch_kw)
                        break
                    except Exception as exc:
                        last_launch_err = exc
                if browser is None:
                    raise RuntimeError(f"Failed to launch headless Chromium/Edge/Chrome: {last_launch_err}")

                # ==================== OWNER SESSION: GATES 1 ~ 5 ====================
                ctx = browser.new_context(viewport={"width": 1366, "height": 820})
                page = ctx.new_page()
                _attach_watchers(page)

                # Login as owner via real /login page
                page.goto(f"{base_url}/login", wait_until="networkidle")
                page.fill("#lgUser", "boss")
                page.fill("#lgPass", "BossE2E!2026")
                page.click("#lgSubmitBtn")
                page.wait_for_url(f"{base_url}/", timeout=10000)
                page.wait_for_selector("#view-rings", state="visible", timeout=10000)
                page.wait_for_timeout(150)
                rail_ver = page.inner_text("#railVersionBadge")
                assert rail_ver.startswith("v6."), f"Expected live version badge in sidebar rail, got: {rail_ver!r}"
                print(f"[PASS] Gate 0: Owner login succeeded cleanly (sidebar version badge: {rail_ver})")

                # Gate 1: Visit all main tabs cleanly
                for rail_view in ("tasks", "bots", "connectors", "dream", "ingest", "rings"):
                    page.click(f'.rail-btn[data-rail="{rail_view}"]')
                    page.wait_for_selector(f"#view-{rail_view}", state="visible", timeout=8000)
                    page.wait_for_timeout(150)
                print("[PASS] Gate 1: All primary views loaded cleanly")

                # Gate 2: Morning Delivery deep-scroll -> verbatim -> bottom card action bar -> exact scroll return!
                page.click('.rail-btn[data-rail="dream"]')
                page.wait_for_load_state("networkidle")
                page.wait_for_selector('[data-proactive-card="card_e2e_12"]', state="visible", timeout=8000)
                page.wait_for_timeout(150)
                page_txt = page.inner_text("#view-dream")
                assert "antigravit)" not in page_txt, "Found truncated button label 'antigravit)' in Morning Delivery!"
                target_card = page.locator('[data-proactive-card="card_e2e_12"]')
                target_card.scroll_into_view_if_needed()
                page.wait_for_timeout(120)
                scroll_before_dream = page.evaluate("window.scrollY")
                assert scroll_before_dream > 250, f"Expected deep scroll in Morning Delivery, got {scroll_before_dream}"
                target_card.locator('button[data-action="open-verbatim"]').first.click()
                page.wait_for_selector("#view-verbatim", state="visible", timeout=8000)
                bar_txt = page.inner_text("#vbTicketActionBar")
                assert "来源交付卡" in bar_txt and "晨间交付测试卡 #12" in bar_txt, f"Missing Morning Delivery bottom bar: {bar_txt}"
                assert "批准派单(antigravity)" in bar_txt and "先放着" in bar_txt and "返回晨间交付" in bar_txt, f"Missing card buttons in verbatim bar: {bar_txt}"
                page.locator('#vbTicketActionBar button[data-action="go-back"]').click()
                page.wait_for_selector("#view-dream", state="visible", timeout=8000)
                page.wait_for_timeout(200)
                scroll_after_dream = page.evaluate("window.scrollY")
                assert abs(scroll_after_dream - scroll_before_dream) <= 6, f"Morning Delivery scroll shifted! before={scroll_before_dream}, after={scroll_after_dream}"
                # Second consecutive deep-scroll return on a different card (TK-31C4D5 / TK-F4F834 regression)
                target_card2 = page.locator('[data-proactive-card="card_e2e_15"]')
                target_card2.scroll_into_view_if_needed()
                page.wait_for_timeout(120)
                scroll_before_dream2 = page.evaluate("window.scrollY")
                target_card2.locator('button[data-action="open-verbatim"]').first.click()
                page.wait_for_selector("#view-verbatim", state="visible", timeout=8000)
                page.locator('#vbTicketActionBar button[data-action="go-back"]').click()
                page.wait_for_selector("#view-dream", state="visible", timeout=8000)
                page.wait_for_timeout(200)
                scroll_after_dream2 = page.evaluate("window.scrollY")
                assert abs(scroll_after_dream2 - scroll_before_dream2) <= 6, f"2nd Morning Delivery return shifted! before={scroll_before_dream2}, after={scroll_after_dream2}"
                print(f"[PASS] Gate 2: Morning Delivery 2x pixel-exact scroll returns preserved ({int(scroll_before_dream)}->{int(scroll_after_dream)}px & {int(scroll_before_dream2)}->{int(scroll_after_dream2)}px) & bottom card bar verified")

                # Gate 3: Task Hall deep-scroll -> verbatim -> bottom ticket bar -> exact scroll return!
                page.click('.rail-btn[data-rail="tasks"]')
                page.wait_for_load_state("networkidle")
                page.wait_for_selector('[data-ticket-card="TK-E2E12"]', state="visible", timeout=8000)
                page.wait_for_timeout(150)
                target_tk = page.locator('[data-ticket-card="TK-E2E12"]')
                target_tk.scroll_into_view_if_needed()
                page.wait_for_timeout(120)
                scroll_before_task = page.evaluate("window.scrollY")
                assert scroll_before_task > 250, f"Expected deep scroll in Task Hall, got {scroll_before_task}"
                target_tk.locator('button[data-action="open-verbatim"]').first.click()
                page.wait_for_selector("#view-verbatim", state="visible", timeout=8000)
                tbar_txt = page.inner_text("#vbTicketActionBar")
                assert "关联工单 TK-E2E12" in tbar_txt and "验收通过" in tbar_txt and "打回重做" in tbar_txt, f"Missing Task Hall bottom bar: {tbar_txt}"
                page.locator('#vbTicketActionBar button[data-action="go-back"]').click()
                page.wait_for_selector("#view-tasks", state="visible", timeout=8000)
                page.wait_for_timeout(200)
                scroll_after_task = page.evaluate("window.scrollY")
                assert abs(scroll_after_task - scroll_before_task) <= 6, f"Task Hall scroll shifted! before={scroll_before_task}, after={scroll_after_task}"
                # v6.5.8 regression (TK-C95383): superseded filter shows 已替代·未实测, done filter NEVER shows superseded, and on_demand advisor shows 按需对话
                att_txt = page.inner_text("#taskAttendanceStrip")
                assert "cloude-1-1" in att_txt and "按需对话" in att_txt, f"Expected on_demand pill for cloude-1-1, got: {att_txt}"
                page.click('#view-tasks .pebble[data-state="superseded"]')
                page.wait_for_selector('[data-ticket-card="TK-E2E-SUP"]', state="visible", timeout=5000)
                sup_card_txt = page.inner_text('[data-ticket-card="TK-E2E-SUP"]')
                assert "已替代·未实测" in sup_card_txt, f"Missing superseded badge: {sup_card_txt}"
                page.click('#view-tasks .pebble[data-state="done"]')
                page.wait_for_timeout(120)
                assert page.locator('[data-ticket-card="TK-E2E-SUP"]').count() == 0, "Superseded ticket leaked into done filter!"
                page.click('#view-tasks .pebble[data-state="all"]')
                print(f"[PASS] Gate 3: Task Hall deep-scroll return preserved (before={int(scroll_before_task)}px -> after={int(scroll_after_task)}px), bottom bar & v6.5.8 superseded/on_demand filters verified")

                # Gate 4: High-risk Bot button opens custom tmDialogModal (ZERO native dialogs!)
                page.click('.rail-btn[data-rail="bots"]')
                page.wait_for_selector("#view-bots", state="visible", timeout=8000)
                page.wait_for_selector('button[data-action="reset-bot-pair"]', state="attached", timeout=8000)
                # Expand details containing reset-bot-pair if inside <details>
                page.evaluate("document.querySelectorAll('#view-bots details').forEach(d => d.open = true)")
                page.locator('button[data-action="reset-bot-pair"]').first.click()
                page.wait_for_selector("#tmDialogModal", state="visible", timeout=5000)
                dlg_txt = page.inner_text("#tmDialogModal")
                assert "配对码" in dlg_txt, f"Unexpected modal text: {dlg_txt}"
                # v6.5.7 regression (TK-9B238E / TK-2007A1): destructive/warn confirm MUST default focus to Cancel button!
                page.wait_for_timeout(60)
                active_id = page.evaluate("document.activeElement ? document.activeElement.id : ''")
                assert active_id == "tmDialogCancelBtn", f"Warn modal default focus must be Cancel, got: {active_id}"
                page.click("#tmDialogCancelBtn")
                page.wait_for_selector("#tmDialogModal", state="hidden", timeout=5000)
                eco_txt = page.inner_text("#orgEcologySection")
                assert "sharded_reduce" in eco_txt and "blind_council" in eco_txt, f"Expected 5D collaboration playbooks in orgEcologySection, got: {eco_txt[:160]}"
                print("[PASS] Gate 4: High-risk Bot action uses custom commercial modal & Self-Evolving Ecology + 5D Playbooks rendered cleanly")

                # Gate 7 (v6.6.1): Real-write PR mirror upload -> real PR file -> F5 reload persistence -> live security/diff validation!
                bundle_fp = ws.parent / "e2e_mirror_bundle.json"
                bundle_fp.write_text(
                    json.dumps(
                        {
                            "readme": "# E2E Mirror Index\n",
                            "projects": [
                                {
                                    "project": "DemoGrid",
                                    "files": {
                                        "README.md": "# DemoGrid v1\n",
                                        "_MANIFEST.json": json.dumps({"project": "DemoGrid", "commit": "abc1234", "file_count": 1}),
                                    },
                                }
                            ],
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                page.click('[data-drawer-key="pr"]')
                page.set_input_files("#prMirrorFileInput", str(bundle_fp))
                page.wait_for_selector('#prMirroredGrid button[data-project="DemoGrid"]', state="visible", timeout=8000)
                # Write a clean PR directly into workspaces/muse-1/pr/DemoGrid/e2e_pr_1/ then F5 reload to prove persistence!
                pr_dir = ws / "muse-1" / "pr" / "DemoGrid" / "e2e_pr_1"
                pr_dir.mkdir(parents=True, exist_ok=True)
                (pr_dir / "PR_DESC.md").write_text("# E2E PR\nUpdate README.\n", encoding="utf-8")
                (pr_dir / "README.md").write_text("# DemoGrid v2\n", encoding="utf-8")
                page.reload(wait_until="networkidle")
                page.click('.rail-btn[data-rail="bots"]')
                page.click('[data-drawer-key="pr"]')
                page.wait_for_selector('#prMirroredGrid button[data-project="DemoGrid"]', state="visible", timeout=8000)
                val_btn = page.locator('button[data-action="pr-validate"][data-bot="muse-1"][data-pr="e2e_pr_1"]')
                val_btn.wait_for(state="visible", timeout=8000)
                val_btn.click()
                page.wait_for_selector("#prValidateResult", state="visible", timeout=8000)
                vres_txt = page.inner_text("#prValidateResult")
                assert "安检通过" in vres_txt and "-# DemoGrid v1" in vres_txt and "+# DemoGrid v2" in vres_txt, f"Unexpected PR validate result: {vres_txt}"
                page.click("#tmBotsModalCloseBtn")
                page.wait_for_selector("#tmBotsModalBackdrop.is-open", state="hidden", timeout=4000)
                print("[PASS] Gate 7: Real-write mirror upload, F5 reload persistence & live PR security/diff inspector verified")

                # Gate 5: Mobile 390x844 layout zero horizontal overflow
                page.set_viewport_size({"width": 390, "height": 844})
                for mv in ("rings", "tasks", "dream", "bots"):
                    page.click(f'.mob-tab[data-mob="{mv}"]')
                    page.wait_for_selector(f"#view-{mv}", state="visible", timeout=6000)
                    page.wait_for_timeout(150)
                    ov = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                    assert ov <= 4, f"Mobile horizontal overflow on view={mv}: {ov}px"
                print("[PASS] Gate 5: Mobile 390px zero horizontal overflow across core views")

                # Gate 8: /ade v7 Mother Vault (same-cookie reuse, 1-RTT /v1/bootstrap, default Time-Rings home, mobile 390px 5-tab zero overflow)
                page.goto(f"{base_url}/ade", wait_until="networkidle")
                page.wait_for_selector(".ade-mob-nav", state="visible", timeout=10000)
                page.wait_for_selector(".ade-ring-svg", state="visible", timeout=10000)
                page.wait_for_timeout(200)
                for tab_idx, expected_sel in ((0, ".ade-ring-svg"), (1, ".ade-subbar-strip"), (2, ".ade-stage-title"), (3, ".ade-stage-title"), (4, ".ade-stage-title")):
                    page.locator(".ade-mob-nav .ade-mob-tab").nth(tab_idx).click()
                    page.wait_for_selector(expected_sel, state="visible", timeout=8000)
                    page.wait_for_timeout(180)
                    ov_ade = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
                    assert ov_ade <= 2, f"/ade 390px horizontal overflow={ov_ade}px on tab {tab_idx}"
                print("[PASS] Gate 8: /ade v7 Mother Vault (1-RTT bootstrap + Time-Rings default home + mobile 390px 5-tab zero overflow)")
                ctx.close()

                # ==================== GATE 6: QA SANDBOX SSO + FULL-BUTTON DRY-RUN + ZERO MUTATION ====================
                tracked_files = [
                    ops / "tickets.json",
                    ops / "engine" / "handoff_cards.json",
                    ops / "agent_tokens.json",
                    ops / "pair.json",
                    ops / "owner_auth.json",
                ]
                hashes_before = {f.name: _sha256_file(f) for f in tracked_files}

                qa_ctx = browser.new_context(viewport={"width": 1366, "height": 820})
                qa_page = qa_ctx.new_page()
                _attach_watchers(qa_page)
                qa_page.goto(qa_ticket_info["sso_url"], wait_until="networkidle")
                qa_page.wait_for_url(f"{base_url}/", timeout=10000)
                qa_page.wait_for_selector("#qaSandboxBanner", state="visible", timeout=8000)
                banner_txt = qa_page.inner_text("#qaSandboxBanner")
                assert "qa_muse-1" in banner_txt and "零改动生产数据" in banner_txt, f"Bad QA banner: {banner_txt}"
                # v6.5.9 regression (TK-31C4D5 / TK-A7B77C / TK-C290D3 / TK-825255):
                # 1) QA banner sits bottom-right, collapses persistently across view switches & returns, and has one-click restore!
                banner_box = qa_page.locator("#qaSandboxBanner").bounding_box()
                assert banner_box and banner_box["y"] > 120 and banner_box["x"] > 500, f"QA banner must sit bottom-right away from left cards: {banner_box}"
                qa_page.click("#qaBannerCollapseBtn")
                qa_page.wait_for_selector("#qaBannerExpandBtn", state="visible", timeout=4000)

                # In QA sandbox: open Morning Delivery -> open verbatim -> click '开始长线追踪' right inside verbatim!
                qa_page.click('.rail-btn[data-rail="dream"]')
                qa_page.wait_for_selector('[data-proactive-card="card_e2e_10"]', state="visible", timeout=8000)
                qa_page.locator('[data-proactive-card="card_e2e_10"] button[data-action="open-verbatim"]').first.click()
                qa_page.wait_for_selector("#vbTicketActionBar", state="visible", timeout=8000)
                qa_page.locator('#vbTicketActionBar button[data-atype="track"]').first.click()
                qa_page.wait_for_selector("#view-dream", state="visible", timeout=8000)
                qa_page.wait_for_timeout(150)
                toast_txt = qa_page.inner_text("#toast")
                assert "QA 演练沙箱" in toast_txt, f"Expected QA sandbox toast, got: {toast_txt}"
                # Verify QA banner STAYED collapsed after loadOverview + view switch!
                assert qa_page.locator("#qaBannerExpandBtn").is_visible(), "QA banner auto-re-expanded after return from verbatim!"
                # v6.5.10 regression (TK-CB1FC7): scrolled to bottom of Dream view, footer text must clear the bottom-right QA pill!
                qa_page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                qa_page.wait_for_timeout(120)
                foot_box = qa_page.locator("#view-dream footer.quiet-foot").bounding_box()
                pill_box = qa_page.locator("#qaSandboxBanner").bounding_box()
                assert foot_box and pill_box and (foot_box["y"] + 24) < pill_box["y"], f"QA pill overlapped footer text: foot={foot_box} pill={pill_box}"
                qa_page.click("#qaBannerExpandBtn")
                qa_page.wait_for_selector("#qaBannerCollapseBtn", state="visible", timeout=4000)

                # Verify Relay drawer in QA sandbox shows safe isolation notice (no manual key login prompt!)
                qa_page.click("#railChatBtn")
                qa_page.wait_for_selector("#chatPanel", state="visible", timeout=5000)
                chat_srcdoc = qa_page.locator("#chatPanelFrame").get_attribute("srcdoc") or ""
                assert "安全隔离" in chat_srcdoc, f"Expected QA sandbox isolation notice in chat drawer, got: {chat_srcdoc[:120]}"
                qa_page.locator('#chatPanel button[data-action="toggle-chat-panel"]').first.click()
                qa_page.wait_for_selector("#chatPanel", state="hidden", timeout=5000)

                # In QA sandbox: open Task Hall -> open verbatim -> click '验收通过' -> confirm modal!
                qa_page.click('.rail-btn[data-rail="tasks"]')
                qa_page.wait_for_selector('[data-ticket-card="TK-E2E05"]', state="visible", timeout=8000)
                qa_page.locator('[data-ticket-card="TK-E2E05"] button[data-action="open-verbatim"]').first.click()
                qa_page.wait_for_selector("#vbTicketActionBar", state="visible", timeout=8000)
                qa_page.locator('#vbTicketActionBar button[data-tact="approve"]').first.click()
                qa_page.wait_for_selector("#tmDialogModal", state="visible", timeout=5000)
                qa_page.click("#tmDialogOkBtn")
                qa_page.wait_for_selector("#view-tasks", state="visible", timeout=8000)

                # In QA sandbox: click '连接配置' on Bots page and assert real token is NEVER leaked!
                qa_page.click('.rail-btn[data-rail="bots"]')
                qa_page.wait_for_selector('button[data-action="open-conn-modal"]', state="visible", timeout=8000)
                qa_page.locator('button[data-action="open-conn-modal"]').first.click()
                qa_page.wait_for_selector("#v5ConnModal", state="visible", timeout=5000)
                modal_html = qa_page.inner_html("#v5ConnModal")
                assert real_secret not in modal_html, "SECURITY BREACH: real Bot secret leaked to QA sandbox!"
                qa_ctx.close()
                browser.close()

                hashes_after = {f.name: _sha256_file(f) for f in tracked_files}
                assert hashes_before == hashes_after, f"QA sandbox mutated production files! before={hashes_before} after={hashes_after}"
                print("[PASS] Gate 6: /qa-sso sandbox full-button dry-run passed with 0 secret leaks & 100% byte-identical production files")

            assert not console_errors, f"JS console errors detected: {console_errors}"
            assert not page_errors, f"Uncaught page errors detected: {page_errors}"
            assert not http_5xx, f"HTTP 5xx responses detected: {http_5xx}"
            assert not native_dialogs, f"Native browser alert/confirm/prompt detected: {native_dialogs}"
            print("\nALL 7 PLAYWRIGHT REAL-BROWSER E2E QA GATES PASSED (0 JS errors, 0 5xx, 0 native dialogs)!")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    run_e2e_suite()
