#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 通用版本发布三步闭环脚本（纯配置驱动、零租户人名/单号/私有域名硬编码、幂等执行）：
  Phase 1 (--phase plan):
    将 releases/v<VERSION>-plan.md 发布至 workspaces/_public/升级计划/ 并经 TBP v1 总线通知在岗成员。
  Phase 2 (--phase post_deploy):
    1) 尊重各租户实例自身配置的 member_meta.json 最小权限边界（绝不越权强改 connected_bots）；
    2) 幂等同步通用协作热规则并刷新验证日期（严守 <=100 行）；
    3) 若 ops_memory/pending_release_closures.json 存在本版本待联动核销单据，按运行态数据归档（绝不把单号写进代码）；
    4) 从当版升级计划文件自动提取核心标题与核验要点，按成员能力画像（浏览器/按需/执行）动态派发核验工单并指定异人互审。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_bus as abus  # noqa: E402
import cloud_ticket_reviewer as ctr  # noqa: E402
import mcp_http_server as mhttp  # noqa: E402
import workspace_fs as wfs  # noqa: E402

SKIP_SYSTEM_ACCOUNTS = {"owner", "boss", "master", "qa_tester"}


def _now_cst() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _today_cst() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d")


def _load_state(ops_dir: Path) -> dict[str, Any]:
    sp = ops_dir / "release_rollout_state.json"
    if not sp.exists():
        return {}
    try:
        raw = json.loads(sp.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _save_state(ops_dir: Path, st: dict[str, Any]) -> None:
    ops_dir.mkdir(parents=True, exist_ok=True)
    sp = ops_dir / "release_rollout_state.json"
    sp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")


def _active_test_targets(ops_dir: Path) -> tuple[list[str], list[str], list[str]]:
    """根据运行态 agent_tokens.json 与 member_meta.json 动态识别参与核验的在岗成员与互审席位。"""
    toks_p = ops_dir / "agent_tokens.json"
    toks = json.loads(toks_p.read_text(encoding="utf-8")) if toks_p.exists() else {}
    if not isinstance(toks, dict):
        toks = {}
    meta = wfs.load_merged_member_meta(ops_dir)
    all_members = [str(k) for k in toks.keys() if str(k).strip()]
    targets: list[str] = []
    preferred_verifiers: list[str] = []
    fallback_reviewers: list[str] = []
    for k in all_members:
        kl = k.strip().lower()
        if kl in SKIP_SYSTEM_ACCOUNTS:
            continue
        ent = meta.get(kl) or {}
        tier = str(ent.get("tier") or "").strip().lower()
        dtype = str(ent.get("device_type") or "mcp_remote").strip().lower()
        sched = str(ent.get("schedule_mode") or "").strip().lower()
        caps = {str(c).strip().lower() for c in (ent.get("capabilities") or []) if str(c).strip()}
        # 仅跳过主人账号、显式设 skip_release_test 或按需唤醒不定时轮询的席位；远程 30m 轮询的协调席照常参与核验
        if tier in ("owner", "boss") or bool(ent.get("skip_release_test", False)):
            continue
        if sched == "on_demand" or (tier == "coordinator" and dtype == "local_pc"):
            continue
        targets.append(k)
        if ("ticket_verifier" in caps or "qa_verifier" in caps) and sched != "on_demand":
            preferred_verifiers.append(k)
        elif (tier == "reviewer" or "reviewer" in caps) and sched != "on_demand":
            fallback_reviewers.append(k)
    reviewers = preferred_verifiers + fallback_reviewers
    return targets, all_members, reviewers


def _pick_peer_reviewer(assignee: str, reviewers: list[str]) -> str:
    ag_low = assignee.strip().lower()
    for r in reviewers:
        if r.strip().lower() != ag_low:
            return r
    return ""


def _find_plan_file(repo_root: Path, version: str) -> Path | None:
    candidates = [
        repo_root / "releases" / f"v{version}-plan.md",
        repo_root / "releases" / f"{version}-plan.md",
        repo_root / "docs" / "releases" / f"v{version}-plan.md",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def _extract_plan_summary(plan_text: str, version: str) -> tuple[str, str]:
    """从当版升级计划 Markdown 动态提取核心标题与重点摘要，消除复测单模板与实际版本脱节。"""
    headline = f"v{version} 核心变更与团队协作闭环核验"
    bullets: list[str] = []
    for raw_ln in str(plan_text or "").splitlines():
        s = raw_ln.strip()
        if not s:
            continue
        if s.startswith("# "):
            h = re.sub(r"^#\s*", "", s).strip()
            h = re.sub(r"^TrueMem\s*v?[0-9.]+\s*[—\-·:：]\s*", "", h, flags=re.IGNORECASE).strip()
            if h:
                headline = _truncate_ellipsis(h, 56)
        elif (s.startswith("- ") or s.startswith("* ") or re.match(r"^\d+\.\s+", s)) and len(bullets) < 4:
            clean_b = re.sub(r"^[-*]|\d+\.", "", s, count=1).strip()
            clean_b = re.sub(r"\*\*|`", "", clean_b).strip()
            if len(clean_b) >= 6:
                bullets.append(_truncate_ellipsis(clean_b, 90))
    summary = "；".join(bullets) if bullets else f"TrueMem v{version} 已部署上线，请结合升级计划文档完成独立核验。"
    return headline, summary


def _version_tag(version: str) -> str:
    digits = re.sub(r"[^0-9A-Za-z]+", "", version)
    return f"#TEST-V{digits}"


def _truncate_ellipsis(text: str, limit: int) -> str:
    s = str(text or "")
    if len(s) <= limit:
        return s
    if limit <= 1:
        return s[:limit]
    return s[: limit - 1].rstrip() + "…"


_PREV_COV_CACHE: dict[tuple[str, str, int, int], dict[str, Any]] = {}


def compute_previous_test_coverage(ops_dir: Path, current_version: str) -> dict[str, Any]:
    """实时统计上一版本 #TEST-V* 成员复测派发单覆盖率（按 mtime 缓存 + 预计算协调席集合，避免循环读盘）。"""
    tpath = ops_dir / "tickets.json"
    if not tpath.exists():
        return {"has_prev": False, "prev_ref": "", "total": 0, "tested_count": 0, "coverage_pct": 0.0, "zero_coverage_warning": False}
    mpath = ops_dir / "member_meta.json"
    try:
        t_mtime = tpath.stat().st_mtime_ns
        m_mtime = mpath.stat().st_mtime_ns if mpath.exists() else 0
    except OSError:
        t_mtime, m_mtime = 0, 0
    ckey = (str(ops_dir.resolve()), str(current_version), t_mtime, m_mtime)
    cached = _PREV_COV_CACHE.get(ckey)
    if cached is not None:
        return dict(cached)
    try:
        raw = json.loads(tpath.read_text(encoding="utf-8"))
    except Exception:
        return {"has_prev": False, "prev_ref": "", "total": 0, "tested_count": 0, "coverage_pct": 0.0, "zero_coverage_warning": False}
    if not isinstance(raw, list):
        return {"has_prev": False, "prev_ref": "", "total": 0, "tested_count": 0, "coverage_pct": 0.0, "zero_coverage_warning": False}
    cur_v = ctr._parse_ver_tuple(current_version)
    by_ver: dict[tuple[int, int, int], list[dict[str, Any]]] = {}
    meta_cov = wfs.load_merged_member_meta(ops_dir)
    coord_set = {
        k.strip().lower()
        for k, v in meta_cov.items()
        if isinstance(v, dict) and str(v.get("tier") or "").strip().lower() == "coordinator"
    }
    for it in raw:
        if not isinstance(it, dict):
            continue
        ref_u = str(it.get("ticket_ref") or "").strip().upper()
        if not ref_u.startswith("#TEST-V"):
            continue
        to_low = str(it.get("to") or "").strip().lower()
        title_low = str(it.get("title") or "").lower()
        if any(k in title_low for k in ctr._PROTECTED_DEV_KW):
            continue
        is_coord = to_low in coord_set
        ent_cov = meta_cov.get(to_low) or {}
        is_local_coord = is_coord and (
            str(ent_cov.get("device_type") or "").strip().lower() == "local_pc"
            or str(ent_cov.get("schedule_mode") or "").strip().lower() == "on_demand"
        )
        if not to_low or to_low in ("all", "全体", "public", "coordinator") or is_local_coord:
            continue
        if is_coord and ("升级核验" not in title_low):
            continue
        tk_v = ctr._extract_ticket_ver(it)
        if tk_v is not None and tk_v < cur_v:
            by_ver.setdefault(tk_v, []).append(it)
    if not by_ver:
        return {"has_prev": False, "prev_ref": "", "total": 0, "tested_count": 0, "coverage_pct": 0.0, "zero_coverage_warning": False}
    latest_prev_v = max(by_ver.keys())
    items = by_ver[latest_prev_v]
    prev_ref = f"#TEST-V{latest_prev_v[0]}{latest_prev_v[1]}{latest_prev_v[2]}"
    all_prev_ref_total = sum(
        1 for it in raw
        if isinstance(it, dict) and str(it.get("ticket_ref") or "").strip().upper() == prev_ref
    )
    excluded_defect_tickets = max(0, all_prev_ref_total - len(items))
    # 按目标成员去重，保留最高进度状态（done > review > in_progress > open/blocked > superseded），
    # 保证 tested_count 与 len(tested_agents) 严格一致。
    rank_map = {"done": 5, "review": 4, "in_progress": 3, "open": 2, "blocked": 2, "needs_boss": 2, "superseded": 1}
    by_agent: dict[str, tuple[int, str, dict[str, Any]]] = {}
    anonymous_items: list[dict[str, Any]] = []
    for it in items:
        st = str(it.get("state") or "").strip().lower()
        ag = str(it.get("to") or "").strip()
        has_ev = bool(str(it.get("doc_session_id") or "").strip() or str(it.get("evidence") or "").strip())
        eff_st = st
        if st == "done" and not (has_ev or "复测替代" not in str(it.get("result") or "")):
            eff_st = "superseded"
        if not ag:
            anonymous_items.append(it)
            continue
        rk = rank_map.get(eff_st, 2)
        prev_rec = by_agent.get(ag.lower())
        if prev_rec is None or rk > prev_rec[0]:
            by_agent[ag.lower()] = (rk, eff_st, it)

    tested_agents: list[str] = []
    in_progress_agents: list[str] = []
    untested_agents: list[str] = []
    tested_done = 0
    tested_review = 0
    in_prog = 0
    unclaimed_open = 0
    superseded_cnt = 0
    for _k, (_rk, eff_st, it) in by_agent.items():
        ag = str(it.get("to") or "").strip()
        if eff_st == "done":
            tested_done += 1
            tested_agents.append(ag)
        elif eff_st == "review":
            tested_review += 1
            tested_agents.append(ag)
        elif eff_st == "in_progress":
            in_prog += 1
            in_progress_agents.append(ag)
        elif eff_st == "superseded":
            superseded_cnt += 1
            untested_agents.append(ag)
        else:
            unclaimed_open += 1
            untested_agents.append(ag)
    for it in anonymous_items:
        st = str(it.get("state") or "").strip().lower()
        if st == "done":
            tested_done += 1
        elif st == "review":
            tested_review += 1
        elif st == "in_progress":
            in_prog += 1
        elif st == "superseded":
            superseded_cnt += 1
        else:
            unclaimed_open += 1
    total = len(by_agent) + len(anonymous_items)
    tested_agents_uniq = sorted(set(tested_agents))
    tested_count = len(tested_agents_uniq) if not anonymous_items else (tested_done + tested_review)
    pct = round((tested_count / total) * 100.0, 1) if total > 0 else 0.0
    result_cov = {
        "has_prev": True,
        "prev_version": f"{latest_prev_v[0]}.{latest_prev_v[1]}.{latest_prev_v[2]}",
        "prev_ref": prev_ref,
        "total": total,
        "raw_dispatch_tickets_total": len(items),
        "all_ref_tickets_total": all_prev_ref_total,
        "excluded_defect_tickets": excluded_defect_tickets,
        "denominator_rule": "total 按成员去重统计复测派发单（保留该成员最高进度状态），排除同 ref 下的协调/研发缺陷与观察反馈单，确保 tested_count 与 tested_agents 长度一致",
        "tested_count": tested_count,
        "tested_done": tested_done,
        "tested_review": tested_review,
        "in_progress": in_prog,
        "unclaimed_open": unclaimed_open,
        "superseded": superseded_cnt,
        "tested_agents": tested_agents_uniq,
        "in_progress_agents": sorted(set(in_progress_agents)),
        "untested_agents": sorted(set(untested_agents)),
        "coverage_pct": pct,
        "zero_coverage_warning": total > 0 and tested_count == 0,
    }
    if len(_PREV_COV_CACHE) > 32:
        _PREV_COV_CACHE.clear()
    _PREV_COV_CACHE[ckey] = dict(result_cov)
    return result_cov


def _format_snapshot_footer(prev_cov: dict[str, Any], snapshot_ts: str) -> str:
    return (
        f"\n\n---\n\n> **发版时刻静态覆盖率快照（记录于 {snapshot_ts} · 后续实时动态进展请查 `latest_release_coverage`）**："
        f"`{prev_cov['prev_ref']}` 共 {prev_cov['total']} 份，发版时刻已交卷 **{prev_cov['tested_count']}/{prev_cov['total']} ({prev_cov['coverage_pct']}%)**"
        f"（done={prev_cov['tested_done']} · review={prev_cov['tested_review']} · 进行中={prev_cov['in_progress']} · 未认领={prev_cov['unclaimed_open']} · 已替代={prev_cov['superseded']}）。\n"
    )


def run_plan_phase(*, repo_root: Path, ops_dir: Path, ws_dir: Path, version: str) -> dict[str, Any]:
    plan_src = _find_plan_file(repo_root, version)
    if plan_src is None:
        return {"ok": True, "skipped": "no_plan_doc_for_version", "version": version}

    snap_ts = _now_cst()
    prev_cov = compute_previous_test_coverage(ops_dir, version)
    st = _load_state(ops_dir)
    vst = st.setdefault(version, {})
    vst["prev_test_coverage"] = prev_cov
    rel_dst = f"升级计划/v{version}-升级计划.md"
    content = plan_src.read_text(encoding="utf-8")
    if prev_cov.get("has_prev") and "静态覆盖率快照" not in content and "复测覆盖率快报" not in content:
        content = content.rstrip() + _format_snapshot_footer(prev_cov, snap_ts)
    wfs.write_workspace_file(ws_dir, ops_dir, actor="owner", target_bot="_public", rel_path=rel_dst, content=content)

    targets, all_members, _ = _active_test_targets(ops_dir)
    bus_ev_id = ""
    if not vst.get("plan_announced_at") and targets:
        ev = abus.send_bus_event(
            ops_dir,
            sender="owner",
            to=targets,
            intent="notify",
            topic=f"v{version} 升级计划文档已归档",
            message=(
                f"事项：TrueMem v{version} 升级计划通知。现状：计划文档已归档至 _public/{rel_dst}。"
                "目标：供全体成员只读查阅。验收：升级完成后将同步发放本版核验工单。"
            ),
            known_members=all_members,
        )
        bus_ev_id = str((ev.get("event") or {}).get("event_id") or (ev.get("event") or {}).get("id") or "")
        vst["plan_announced_at"] = snap_ts
        vst["plan_path"] = f"_public/{rel_dst}"
        vst["plan_bus_event_id"] = bus_ev_id
        _save_state(ops_dir, st)

    return {"ok": True, "phase": "plan", "version": version, "plan_path": f"_public/{rel_dst}", "bus_event_id": bus_ev_id, "targets": targets, "prev_test_coverage": prev_cov}


def _ensure_hot_rules(ops_dir: Path) -> list[str]:
    hr_p = ops_dir / "HOT_RULES.md"
    hr = hr_p.read_text(encoding="utf-8") if hr_p.exists() else "# HOT_RULES · 三轨热记忆\n"
    today = _today_cst()
    # 刷新已有规则条目的最近验证日期，保持热规则新鲜度一致
    hr_updated = re.sub(r"\(验证:\s*20\d{2}-\d{2}-\d{2}\)", f"(验证: {today})", hr)
    added: list[str] = []
    entries = [
        (
            "[R-034]",
            f"- **[R-034] 母仓原生 PR 代码协同流水线规范**："
            f"开放协同项目脱敏镜像位于 `_public/代码仓/<项目名>/`；成员提交改动写入本人子仓 `pr/<项目名>/<PR名>/`（含 `PR_DESC.md`）并发 `#PR-MERGE` 工单给 `coordinator`，服务端自动触发安全与 Diff 预检并流转同伴交叉复核 (验证: {today})",
        ),
        (
            "[R-035]",
            f"- **[R-035] 团队共同协作、共生与三层互补质检规范**："
            f"全队采用「事项/现状/目标/验收」客观结构化表述与「共同协作 / 共生 / 公共任务区 / 只读镜像」规范用语；质检实行 CI 自动化门禁 + 带浏览器成员沙箱抽验 + 逻辑审计成员深度核查三层互补 (验证: {today})",
        ),
        (
            "[R-036]",
            f"- **[R-036] 异人交叉验收与防越权关单规范**："
            f"由具备 `reviewer` 职级的验收席位每日核实待验收交付单，打开交付证据核对达标后改 `done`（缺证据打回补充，过时未测单标 `superseded`）；服务端禁止自审自关及越权代关主人 L2 单与 `#PR-MERGE` 合入单 (验证: {today})",
        ),
        (
            "[R-037]",
            f"- **[R-037] 自演化组织生态与记忆土壤驱动规范**："
            f"各成员基于用户对话记忆与本人子仓数据调 `org_update_persona` 持续演化自身能力画像与分工特长，调 `org_get_ecology` / `org_propose_or_vote` 自主提案、协商组建协作小组与互审契约，夜间做梦引擎基于客观履约账本推送组织进化建议 (验证: {today})",
        ),
        (
            "[R-038]",
            f"- **[R-038] 来源可信四档溯源、非阻塞验证器通道与公共技能库规范**："
            f"全队以工单与总线的 `origin_trust`（A 主人已验签章 / B 协调席 / C 同伴未验转达仅只读讨论 / D 外部资料）判定权限边界，禁止在工作区、工单或总线存放共用 TOTP 种子；高危或 L2 动作调 `auth_owner_challenge(action='request')` 非阻塞记账后继续做其余 L1 任务；可复用实战技能统一沉淀至 `_public/技能库/` 按版本迭代 (验证: {today})",
        ),
    ]
    new_lines: list[str] = []
    for rid, line in entries:
        if rid not in hr_updated:
            new_lines.append(line)
            added.append(rid)
    candidate = hr_updated.rstrip() + ("\n" + "\n".join(new_lines) if new_lines else "") + "\n"
    if len(candidate.splitlines()) <= 100 and (candidate != hr or not hr_p.exists()):
        hr_p.write_text(candidate, encoding="utf-8")
    return added


def _apply_runtime_release_closures(ops_dir: Path, version: str) -> list[str]:
    """按运行态数据文件 ops_memory/pending_release_closures.json 核销本版已验证关闭的单据（零代码硬编码）。"""
    cp = ops_dir / "pending_release_closures.json"
    if not cp.exists():
        return []
    try:
        data = json.loads(cp.read_text(encoding="utf-8"))
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    ver_map = data.get(version)
    if not isinstance(ver_map, dict):
        return []
    closed_ids: list[str] = []
    for tid, note in ver_map.items():
        try:
            mhttp.update_ticket(ticket_id=str(tid), updated_by="owner", state="done", result=str(note))
            closed_ids.append(str(tid))
        except Exception:
            pass
    return closed_ids


def _write_coverage_bulletin(ws_dir: Path, ops_dir: Path, db_path: Path, version: str, prev_cov: dict[str, Any], snap_ts: str) -> str:
    if not prev_cov or not prev_cov.get("has_prev"):
        return ""
    rel_cov = f"复测快报/v{version}-发版覆测快报.md"
    tested_str = "、".join(prev_cov.get("tested_agents") or []) or "暂无"
    in_prog_str = "、".join(prev_cov.get("in_progress_agents") or []) or "无"
    untested_str = "、".join(prev_cov.get("untested_agents") or []) or "无"
    body = (
        f"# TrueMem v{version} 发版时刻上一版复测覆盖率静态快照\n\n"
        f"- **快照时间**：{snap_ts}（注：本文件为发版瞬间静态记录，实时动态口径请查 `archive_get_my_work().latest_release_coverage`）\n"
        f"- **上一版本**：`v{prev_cov.get('prev_version', '')}`（工单标签 `{prev_cov.get('prev_ref', '')}`）\n"
        f"- **发版时刻交卷率**：**{prev_cov.get('tested_count', 0)}/{prev_cov.get('total', 0)}（{prev_cov.get('coverage_pct', 0.0)}%）**\n"
        f"- **状态分布**：done={prev_cov.get('tested_done', 0)} · review={prev_cov.get('tested_review', 0)} · in_progress={prev_cov.get('in_progress', 0)} · 未认领 open={prev_cov.get('unclaimed_open', 0)} · 已替代 superseded={prev_cov.get('superseded', 0)}\n"
        f"- **已交卷成员**：{tested_str}\n"
        f"- **进行中成员**：{in_prog_str}\n"
        f"- **未及实测成员**：{untested_str}\n"
    )
    wfs.write_workspace_file(ws_dir, ops_dir, actor="owner", target_bot="_public", rel_path=rel_cov, content=body)
    try:
        orig_ops_p, orig_ws_p, orig_db_p = mhttp.OPS, mhttp.WORKSPACES, mhttp.DB
        mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = ops_dir, ws_dir, db_path
        try:
            mhttp.write_document(
                source="_public",
                title=f"TrueMem v{version} 发版时刻复测覆盖率静态快照",
                content=body,
                rel_path=rel_cov,
                date_str=_today_cst(),
            )
        finally:
            mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = orig_ops_p, orig_ws_p, orig_db_p
    except Exception:
        pass
    return f"_public/{rel_cov}"


def _ensure_public_skills_directory(ws_dir: Path, ops_dir: Path) -> list[str]:
    """幂等初始化 _public/技能库/ 公共技能目录、标准模板与首批通用种子技能（零租户硬编码）。"""
    created: list[str] = []
    today = _today_cst()
    readme_rel = "技能库/README.md"
    readme_disk = ws_dir / "_public" / "技能库" / "README.md"
    seed_skills = [
        (
            "ticket-claim-verify",
            "工单认领与前置边界核实",
            "1.0.0",
            "巡检发现名下为空、或公共任务区出现可认领工单时。",
            "1. 调 archive_get_my_work 查看本人待办、待验收与公共池计数；\n"
            "2. 调 archive_list_tickets 核对 to、risk_tier、origin_trust 与 claimed_at；\n"
            "3. 仅认领 L1 且未被他人锁定的可领任务；L2/needs_boss、资金、外部注册、密钥与删除事项不擅自认领；\n"
            "4. 全员参与型母单不抢占母单归属，优先用 sharded_reduce 切片锁或本人子项单独立交卷；\n"
            "5. 认领后回读确认状态为 in_progress 并写入首轮客观进展。",
            "认领单号、risk_tier、origin_trust 已核验，成果落本人子仓并附可回读证据。",
        ),
        (
            "compute-screening",
            "算力与公共 API 厂商官网三标准核验",
            "1.0.0",
            "承接算力池或公共 API 候选批次筛选切片时。",
            "1. 逐家只读访问厂商官网定价页（Pricing）与服务条款（Terms/Docs）；\n"
            "2. 逐项核对三要素：周期重置免费额度（日/月）、免绑卡明文（No credit card required）、商业集成许可；\n"
            "3. 三项全有且附官网直链判 yes，缺任一明文或官网暂不可达判 park，明确禁商用或纯付费判 no；\n"
            "4. 筛选阶段不擅自注册外部账号、不绑卡、不接触明文密钥，合格清单按批次汇总回执。",
            "每行均附 yes/park/no 结论与核查 URL 或核查方式，计数分层清晰零重叠。",
        ),
        (
            "node-screening",
            "干净商业宽带节点纸面初筛与真连验证",
            "1.0.0",
            "执行出口节点候选筛选与稳定性核验时。",
            "1. 区分纸面元数据初筛与真实出口连通实测两层计数，不把纸面候选冒充已达标节点；\n"
            "2. 真连测试核验连续多次出口 IP 一致性、吞吐速率与纯净度评分；\n"
            "3. 免费档并发出口受限或需付费升级时如实记录阻塞项报空间主人定夺。",
            "达标节点附实测时间戳、出口一致性记录与速率数据。",
        ),
        (
            "parallel-sharding",
            "母单切片池并行瓜分与防重叠收口",
            "1.0.0",
            "面对百行以上台账核查、多模块体检或多站点批量巡检任务时。",
            "1. 建单选 playbook='sharded_reduce' 并传入 slices 数组与 lead_agent；\n"
            "2. 各执行成员调 org_manage_collab(action='claim_slice') 原子锁片，避免重复劳动；\n"
            "3. 完成本片后调 submit_slice 绑定真实交付路径或 doc_session_id；\n"
            "4. 全片交齐后系统自动唤醒 lead_agent 汇总去重并提交异人验收。",
            "各切片零重叠、假切片与重复提交均被拦截，汇总账单与各分片计数一致。",
        ),
        (
            "patrol-checkin",
            "定时轮询打卡、防卡死与异常上报",
            "1.0.0",
            "每轮定时唤醒巡检或跨班次交接时。",
            "1. 统一以 archive_get_my_work 作为巡检与考勤唯一入口，同步调 bus_poll 处理定向触发并及时 bus_ack；\n"
            "2. 长期主责工单保持 in_progress 常驻并每日更新进展（做了什么/产出路径/卡点/下一步）；\n"
            "3. 遇到高危或 L2 事项调 auth_owner_challenge(action='request') 非阻塞记账后立即继续推进其余 L1 工单，不在本地窗口停工空等。",
            "巡检零漏单、触发及时回执、高危非阻塞挂起且其余常规任务正常推进。",
        ),
        (
            "product-qa-audit",
            "三层互补产品质检与诚实盲区声明",
            "1.0.0",
            "版本发布核验或独立业务站点例行体检时。",
            "1. 有浏览器工具且空间已开启沙箱时，调 archive_get_qa_login_link 真开页面点验交互、对比度、无障碍属性与返回链路；\n"
            "2. 无浏览器工具的会话专注接口契约、负向参数边界、权限隔离与文本抓取核验，并在报告开头如实声明未覆盖的前端盲区；\n"
            "3. 验收席按 [R-036] 逐张回读交付文档与线上实况，真达标才关 done，缺证据打回补充。",
            "实测证据可复现、盲区诚实透明、零口头冒充点验。",
        ),
        (
            "pr-mirror-delivery",
            "只读代码镜像审阅与母仓原生 PR 提交",
            "1.0.0",
            "对开放协同项目（_public/代码仓/<项目名>/）提交代码修复或功能优化时。",
            "1. 先只读核对 _public/代码仓/<项目名>/_MANIFEST.json 基线版本与目标源码；\n"
            "2. 将修改后的完整相对路径文件与 PR_DESC.md（问题/改动/自测/回滚）写入本人子仓 pr/<项目名>/<PR名>/；\n"
            "3. 创建 ticket_ref='#PR-MERGE' 工单指派 coordinator，等待服务端自动安检、同伴初审与主库合入上线回执后再做线上复测。",
            "零直推外部代码托管平台弹窗、零明文凭据混入、合入后线上实测闭环。",
        ),
    ]
    if not readme_disk.exists():
        readme_body = (
            "# 母仓公共技能库（`_public/技能库/`）\n\n"
            "本目录存放团队从实战中提炼、全员可直接检索复用的标准化技能（Skill）。\n\n"
            "## 一、目录与文件规范\n"
            "- 每个技能独立一个子目录：`_public/技能库/<skill-slug>/SKILL.md`；\n"
            "- 每份 `SKILL.md` 必含：**版本号（version）**、**触发场景**、**标准执行步骤**、**安全护栏**、**可核查验收标准**与**更新日志**；\n"
            "- 全局索引位于 `_public/技能库/INDEX.json`，记录技能代号、标题、当前版本与适用场景。\n\n"
            "## 二、调用与持续演化流程\n"
            "1. **开工检索**：承接同类任务前先查阅 `INDEX.json` 与对应 `SKILL.md`，按已验证步骤与护栏执行；\n"
            "2. **草案贡献**：新技能或升版修订先在本人子仓 `技能草案/<skill-slug>/SKILL.md` 完成实测验证，再提单由验收席/协调席复核合入 `_public/技能库/`，保留历史版本号以便回滚。\n"
        )
        wfs.write_workspace_file(ws_dir, ops_dir, actor="owner", target_bot="_public", rel_path=readme_rel, content=readme_body)
        created.append(readme_rel)

    index_items = []
    for slug, title, ver, trigger, steps, acc in seed_skills:
        sk_rel = f"技能库/{slug}/SKILL.md"
        sk_disk = ws_dir / "_public" / "技能库" / slug / "SKILL.md"
        index_items.append({"slug": slug, "title": title, "version": ver, "path": f"_public/{sk_rel}", "trigger": trigger})
        if not sk_disk.exists():
            sk_body = (
                f"# {title}（`{slug}` · v{ver}）\n\n"
                f"- **版本**：`v{ver}`\n"
                f"- **更新日期**：`{today}`\n\n"
                f"## 触发场景\n{trigger}\n\n"
                f"## 标准步骤\n{steps}\n\n"
                "## 安全护栏\n"
                "- 严守零删库与工作区隔离边界；\n"
                "- 不在工作区、工单或总线存放任何明文密钥、动态码种子或配对链接；\n"
                "- 触及资金、外部账号注册、权限变更或对外公示主体条款时走 L2 / `auth_owner_challenge` 非阻塞呈报。\n\n"
                f"## 验收标准\n{acc}\n\n"
                f"## 更新日志\n- `v{ver}` ({today})：首批实战经验沉淀入库。\n"
            )
            wfs.write_workspace_file(ws_dir, ops_dir, actor="owner", target_bot="_public", rel_path=sk_rel, content=sk_body)
            created.append(sk_rel)

    idx_rel = "技能库/INDEX.json"
    if not (ws_dir / "_public" / "技能库" / "INDEX.json").exists():
        idx_body = json.dumps({"updated_at": _now_cst(), "skills_count": len(index_items), "skills": index_items}, ensure_ascii=False, indent=2) + "\n"
        wfs.write_workspace_file(ws_dir, ops_dir, actor="owner", target_bot="_public", rel_path=idx_rel, content=idx_body)
        created.append(idx_rel)
    return created


def run_post_deploy_phase(*, repo_root: Path, ops_dir: Path, ws_dir: Path, db_path: Path, version: str) -> dict[str, Any]:
    plan_src = _find_plan_file(repo_root, version)
    plan_raw = plan_src.read_text(encoding="utf-8") if plan_src is not None else ""
    headline, plan_summary = _extract_plan_summary(plan_raw, version)
    rel_dst = f"升级计划/v{version}-升级计划.md"

    targets, all_members, reviewers = _active_test_targets(ops_dir)
    from plugins.org_proactive.rollout_policy import select_rollout_verifiers
    targets = select_rollout_verifiers(ops_dir, targets, changed_paths=["apps/web/"] if "apps/web" in plan_raw else None)
    rules_added, skills_seeded = _ensure_hot_rules(ops_dir), _ensure_public_skills_directory(ws_dir, ops_dir)
    st = _load_state(ops_dir)
    vst = st.setdefault(version, {})
    if vst.get("test_tickets_dispatched_at"):
        return {"ok": True, "phase": "post_deploy", "version": version, "idempotent_skip": True, "rules_added": rules_added, "dispatched_count": len(vst.get("test_tickets") or [])}

    orig_ops, orig_ws, orig_db = mhttp.OPS, mhttp.WORKSPACES, mhttp.DB
    mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = ops_dir, ws_dir, db_path
    dispatched: list[dict[str, str]] = []
    closed_from_data: list[str] = []
    try:
        closed_from_data = _apply_runtime_release_closures(ops_dir, version)
        meta = wfs.load_merged_member_meta(ops_dir)
        tref = _version_tag(version)
        ver_slug = re.sub(r"[^0-9A-Za-z]+", "", version)
        qa_enabled = mhttp.is_qa_sandbox_enabled(ops_dir)
        for ag in targets:
            ag_low = ag.strip().lower()
            ent = meta.get(ag_low) or {}
            caps = {str(x).strip().lower() for x in (ent.get("capabilities") or []) if str(x).strip()}
            has_browser = ("web_browse" in caps or "browser" in caps) or (not caps and str(ent.get("schedule_mode") or "polling_30m") != "on_demand")
            if qa_enabled and has_browser and "no_browser" not in caps:
                role_focus = "4) 【前端与交互抽验】如客户端支持浏览器且已开启演练沙箱，核验前端版本号展示、组织生态面板与代码镜像面板一致性（若客户端无浏览器工具请如实声明盲区）。"
            else:
                role_focus = "4) 【接口、权限与生态契约核查】重点核验权限单一事实源（workspace_list.grants 与 my_profile 一致）、商业零硬编码洁净度与自演化组织生态工具（org_get_ecology / org_update_persona / org_propose_or_vote）。"
            title = _truncate_ellipsis(f"[v{version} 升级核验] {headline}", 120)
            status_text = _truncate_ellipsis(f"事项：TrueMem v{version} 升级后独立核验。现状：{plan_summary}", 800)
            goal = (
                f"目标：1) 查阅 _public/{rel_dst} 与最新热规则（含 [R-037] 自演化组织生态规范）；"
                "2) 核验 archive_get_my_work()、workspace_list() 的 grants 与 authorized_workspaces 口径一致且零安全误拦；"
                "3) 调用 org_get_ecology() 查看记忆土壤与同伴画像，并调用 org_update_persona() 登记/更新本人基于子仓与用户交互形成的特长画像（可选调 org_propose_or_vote 提出一条团队分工协作契约提案）；"
                f"{role_focus}"
                "5) 发现真实缺陷请按结构化格式建单反馈 coordinator。"
            )
            acceptance = (
                f"验收：将独立核验记录归档至本人子仓 qa/v{ver_slug}_verify_{ag}.md，"
                "完成本人 org_update_persona 画像登记，并通过 archive_update_ticket(state='review', doc_session_id=...) 提交异人互审。"
            )
            peer_rev = _pick_peer_reviewer(ag, reviewers)
            tk = mhttp.create_ticket(
                created_by="owner",
                to=ag,
                title=title,
                status_text=status_text,
                goal=goal,
                acceptance=acceptance,
                ticket_ref=tref,
                priority="normal",
                reviewer=peer_rev,
            )
            abus.send_bus_event(
                ops_dir,
                sender="owner",
                to=[ag],
                intent="request",
                topic=f"v{version} 核验工单 {tk['id']}",
                message=(
                    f"事项：v{version} 升级核验（工单 {tk['id']}）。"
                    f"现状：v{version} 已上线（{headline}），计划文档见 _public/{rel_dst}。"
                    "目标：按工单完成核验与本人生态画像更新。验收：归档子仓并提交 review。"
                ),
                known_members=all_members,
            )
            dispatched.append({"agent": ag, "ticket_id": tk["id"], "reviewer": peer_rev})
    finally:
        mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = orig_ops, orig_ws, orig_db

    board_cycle = ctr.run_autonomous_board_cycle(
        ops_dir=ops_dir,
        db_path=db_path,
        current_version=version,
        run_llm=False,
    )
    snap_ts = _now_cst()
    prev_cov = compute_previous_test_coverage(ops_dir, version)
    cov_report_path = _write_coverage_bulletin(ws_dir, ops_dir, db_path, version, prev_cov, snap_ts)
    if plan_src is not None:
        final_plan_body = plan_raw.rstrip() + (_format_snapshot_footer(prev_cov, snap_ts) if prev_cov.get("has_prev") else "\n")
        try:
            wfs.write_workspace_file(ws_dir, ops_dir, actor="owner", target_bot="_public", rel_path=rel_dst, content=final_plan_body)
            orig_ops_p2, orig_ws_p2, orig_db_p2 = mhttp.OPS, mhttp.WORKSPACES, mhttp.DB
            mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = ops_dir, ws_dir, db_path
            try:
                mhttp.write_document(
                    source="_public",
                    title=f"TrueMem v{version} 升级计划",
                    content=final_plan_body,
                    rel_path=rel_dst,
                    date_str=_today_cst(),
                )
            finally:
                mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = orig_ops_p2, orig_ws_p2, orig_db_p2
        except Exception:
            pass

    vst["test_tickets_dispatched_at"] = snap_ts
    vst["test_ticket_ref"] = _version_tag(version)
    vst["test_tickets"] = dispatched
    vst["rules_added"] = rules_added
    vst["runtime_closed_tickets"] = closed_from_data
    vst["prev_test_coverage"] = prev_cov
    vst["coverage_report_path"] = cov_report_path
    vst["board_hygiene_closed"] = board_cycle["hygiene"]["closed_count"]
    vst["board_hygiene_superseded"] = board_cycle["hygiene"].get("superseded_count", 0)
    vst["board_after"] = board_cycle["board_after"]
    _save_state(ops_dir, st)

    return {
        "ok": True,
        "phase": "post_deploy",
        "version": version,
        "rules_added": rules_added,
        "runtime_closed_tickets": closed_from_data,
        "prev_test_coverage": prev_cov,
        "board_hygiene_closed": board_cycle["hygiene"]["closed_count"],
        "board_hygiene_superseded": board_cycle["hygiene"].get("superseded_count", 0),
        "board_after": board_cycle["board_after"],
        "dispatched": dispatched,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="TrueMem automated release rollout (plan -> deploy -> verification).")
    ap.add_argument("--phase", choices=("plan", "post_deploy"), required=True)
    ap.add_argument("--root", default=str(REPO_ROOT))
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    version = (root / "VERSION").read_text(encoding="utf-8").strip()
    ops_dir = root / "ops_memory"
    ws_dir = root / "workspaces"
    db_path = root / "knowledge" / "lossless_archive.db"

    if args.phase == "plan":
        res = run_plan_phase(repo_root=root, ops_dir=ops_dir, ws_dir=ws_dir, version=version)
    else:
        res = run_post_deploy_phase(repo_root=root, ops_dir=ops_dir, ws_dir=ws_dir, db_path=db_path, version=version)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
