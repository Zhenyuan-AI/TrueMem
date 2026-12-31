#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 自演化组织生态与五维正交协作配方引擎（org_ecology.py）。
纯 Python 3.12+ 标准库实现，零第三方依赖，零租户人名/单号/私有域名/固定组织模板硬编码。

核心设计（四层土壤与五维正交协作积木）：
1. 记忆土壤感知（sense_memory_soil）：
   基于母仓已同步的用户跨 AI 对话记忆与各子仓文件主题（严格遵守 private_only 隔离），
   提炼当前用户的活跃主题、高频领域与待推进方向，供入驻 Bot 理解主人语境并形成差异化定位。
2. Bot 自主画像与客观履约账本（personas + compute_merit_ledger）：
   - 每个 Bot 可基于对用户数据的理解调 update_persona() 持续演化自身思考风格、能力标签、主攻领域与在线节律；
   - 系统从真实工单与互审历史客观统计响应度、一次通过率、复核贡献、比稿胜出数与超时释放数。
3. 动态《团队组织契约》提案与共识机制（propose_or_vote）：
   - 出厂零固定部门编制；Bot 自主发起角色/小组（role_circle）、分工规范（workflow_norm）、互审结对（peer_review_pair）
     或自创协作配方（playbook）提案；
   - L1 内部协作约定经异人同伴附议达标（无未解异议）自动生效写入契约；触碰主人底线的 L2 提案自动升级待主人拍板。
4. 五维正交协作原子零件 + 可自创演化的《协作配方库》（collab_playbooks.json）：
   - 零件 A（dispatch）：assigned | claim_pool | sharded_slices | parallel_independent
   - 零件 B（visibility）：transparent | blind_until_submit（交卷前盲封防跟风照搬，交卷后自动解锁）
   - 零件 C（handoff）：single_step | pipeline_chain（工序链自动交棒）| fan_in_reduce（交齐自动唤醒牵头人汇聚）
   - 零件 D（resolution）：auto_gate | peer_review | quorum_consensus（红蓝分歧自动浓缩 A/B 呈主人）| best_of_n | owner_gate
   - 零件 E（trigger）：manual_or_bot | event_hook（如 pr_submitted / memory_imported）
"""

from __future__ import annotations

import collections
import datetime as dt
import json
import os
import re
import secrets
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pii_sanitizer as pii
import workspace_fs as wfs

TZ_CST = dt.timezone(dt.timedelta(hours=8))
_ECOLOGY_LOCK = threading.Lock()
_PLAYBOOK_LOCK = threading.Lock()

VALID_DISPATCH = ("assigned", "claim_pool", "sharded_slices", "parallel_independent")
VALID_VISIBILITY = ("transparent", "blind_until_submit")
VALID_HANDOFF = ("single_step", "pipeline_chain", "fan_in_reduce")
VALID_RESOLUTION = ("auto_gate", "peer_review", "quorum_consensus", "best_of_n", "owner_gate")
VALID_TRIGGERS = ("manual_or_bot", "schedule", "on_pr_submitted", "on_memory_imported", "on_health_alert")

VALID_PROPOSAL_KINDS = ("role_circle", "workflow_norm", "peer_review_pair", "domain_stewardship", "playbook")
VALID_VOTE_STANCES = ("endorse", "refine", "object")

_L2_BOUNDARY_KEYWORDS = (
    "删除", "删库", "清空", "付款", "付费", "充值", "购买", "外部注册",
    "改密码", "吊销钥匙", "轮换钥匙", "跨安全域", "公开外发",
)

BUILTIN_PLAYBOOKS: dict[str, dict[str, Any]] = {
    "solo_direct": {
        "name": "solo_direct",
        "title": "单人主责直办",
        "description": "按主责领域直派单人执行，完成后进入异人交叉复核或直接归档。",
        "dispatch": "assigned",
        "visibility": "transparent",
        "handoff": "single_step",
        "resolution": "peer_review",
        "trigger": "manual_or_bot",
        "builtin": True,
    },
    "sharded_reduce": {
        "name": "sharded_reduce",
        "title": "母单切片池瓜分 + 交齐自动汇聚",
        "description": "一张母单挂载多批次切片池，空闲成员轮询原子锁片并行推进；全部切片完成瞬间自动唤醒牵头人收口汇聚。",
        "dispatch": "sharded_slices",
        "visibility": "transparent",
        "handoff": "fan_in_reduce",
        "resolution": "peer_review",
        "trigger": "manual_or_bot",
        "builtin": True,
    },
    "pipeline_chain": {
        "name": "pipeline_chain",
        "title": "上下游工序链自动交棒",
        "description": "按预设多阶段工序链依序推进，上一棒提交成果后系统自动流转并总线秒唤下一棒。",
        "dispatch": "assigned",
        "visibility": "transparent",
        "handoff": "pipeline_chain",
        "resolution": "peer_review",
        "trigger": "manual_or_bot",
        "builtin": True,
    },
    "peer_verified": {
        "name": "peer_verified",
        "title": "能力池认领 + 异人交叉复核",
        "description": "按所需能力标签投入公共池，匹配成员认领完成后必须经异人核验真实证据方可结单。",
        "dispatch": "claim_pool",
        "visibility": "transparent",
        "handoff": "single_step",
        "resolution": "peer_review",
        "trigger": "manual_or_bot",
        "builtin": True,
    },
    "blind_council": {
        "name": "blind_council",
        "title": "交卷前盲封 + 红蓝多方会审",
        "description": "多人同题独立盲评，本人交卷前底层屏蔽同伴结论防跟风；全员交齐后自动解锁并唤醒汇总席，共识直推、严重分歧浓缩为 A/B 选择卡呈报主人。",
        "dispatch": "parallel_independent",
        "visibility": "blind_until_submit",
        "handoff": "fan_in_reduce",
        "resolution": "quorum_consensus",
        "trigger": "manual_or_bot",
        "builtin": True,
    },
    "best_of_n": {
        "name": "best_of_n",
        "title": "同题盲写比稿择优",
        "description": "2~4 位不同性格成员独立盲写方案，交齐后对比择优录用，胜出贡献自动记入成员客观履约画像。",
        "dispatch": "parallel_independent",
        "visibility": "blind_until_submit",
        "handoff": "fan_in_reduce",
        "resolution": "best_of_n",
        "trigger": "manual_or_bot",
        "builtin": True,
    },
}


def now_cst_str() -> str:
    return dt.datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")

def _chmod_private(path: Path) -> None:
    try: os.chmod(path, 0o600)
    except OSError: pass

def _load_json(path: Path, default: Any) -> Any:
    try: return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default
    except Exception: return default

def _save_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    _chmod_private(path)

def _ecology_path(ops_dir: Path) -> Path: return ops_dir / "org_ecology.json"
def _playbooks_path(ops_dir: Path) -> Path: return ops_dir / "collab_playbooks.json"


def _sanitize(text: str, max_len: int = 600) -> str:
    return pii.sanitize_text(str(text or "").strip()[:max_len], redact_pii=False, fix_homophone=False)


def _clean_tags(raw: Any, *, max_items: int = 16, max_len: int = 36) -> list[str]:
    if isinstance(raw, str):
        items = [x.strip()[:max_len] for x in re.split(r"[,，;；\n]+", raw) if x.strip()]
    elif isinstance(raw, list):
        items = [str(x).strip()[:max_len] for x in raw if str(x).strip()]
    else:
        items = []
    return list(dict.fromkeys(items))[:max_items]


def _load_ecology_unlocked(ops_dir: Path) -> dict[str, Any]:
    raw = _load_json(_ecology_path(ops_dir), {})
    if not isinstance(raw, dict):
        raw = {}
    raw.setdefault("personas", {})
    raw.setdefault(
        "charter",
        {
            "version": 1,
            "updated_at": "",
            "circles": [],
            "norms": [],
            "review_pairs": [],
            "domain_stewards": [],
        },
    )
    raw.setdefault("proposals", [])
    raw.setdefault("merit_bonuses", {})
    return raw


def load_playbooks(ops_dir: Path) -> dict[str, dict[str, Any]]:
    """合并内置基础协作配方与团队自创演化的专属协作配方。"""
    with _PLAYBOOK_LOCK:
        out = {k: dict(v) for k, v in BUILTIN_PLAYBOOKS.items()}
        custom = _load_json(_playbooks_path(ops_dir), {})
        if isinstance(custom, dict):
            for k, v in custom.items():
                if isinstance(v, dict) and str(k).strip():
                    key = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(k).strip()).strip("_")[:40]
                    if key:
                        merged = dict(out.get(key, {}))
                        merged.update(v)
                        merged["name"] = key
                        merged.setdefault("builtin", key in BUILTIN_PLAYBOOKS)
                        out[key] = merged
        return out


def save_custom_playbook(
    ops_dir: Path,
    *,
    author: str,
    name: str,
    title: str,
    description: str,
    dispatch: str = "assigned",
    visibility: str = "transparent",
    handoff: str = "single_step",
    resolution: str = "peer_review",
    trigger: str = "manual_or_bot",
    default_stages: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """保存或演化团队自创的《协作配方》（5 维原子零件自由组合）。"""
    key = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", str(name or "").strip()).strip("_")[:40]
    if not key:
        raise ValueError("配方名称 name 不能为空")
    if dispatch not in VALID_DISPATCH:
        raise ValueError(f"非法 dispatch：{dispatch!r}，可选 {VALID_DISPATCH}")
    if visibility not in VALID_VISIBILITY:
        raise ValueError(f"非法 visibility：{visibility!r}，可选 {VALID_VISIBILITY}")
    if handoff not in VALID_HANDOFF:
        raise ValueError(f"非法 handoff：{handoff!r}，可选 {VALID_HANDOFF}")
    if resolution not in VALID_RESOLUTION:
        raise ValueError(f"非法 resolution：{resolution!r}，可选 {VALID_RESOLUTION}")
    if trigger not in VALID_TRIGGERS:
        raise ValueError(f"非法 trigger：{trigger!r}，可选 {VALID_TRIGGERS}")
    title_c = _sanitize(title or key, 80)
    desc_c = _sanitize(description, 400)
    if not desc_c:
        raise ValueError("配方说明 description 不能为空")

    rec: dict[str, Any] = {
        "name": key,
        "title": title_c,
        "description": desc_c,
        "dispatch": dispatch,
        "visibility": visibility,
        "handoff": handoff,
        "resolution": resolution,
        "trigger": trigger,
        "created_by": str(author or "bot").strip()[:32],
        "updated_at": now_cst_str(),
        "builtin": key in BUILTIN_PLAYBOOKS,
    }
    if isinstance(default_stages, list) and default_stages:
        clean_st = []
        for st in default_stages[:8]:
            if isinstance(st, dict) and str(st.get("stage") or "").strip():
                clean_st.append(
                    {
                        "stage": _sanitize(str(st.get("stage")), 48),
                        "to": str(st.get("to") or "").strip()[:40],
                        "required_capability": str(st.get("required_capability") or "").strip()[:36],
                    }
                )
        if clean_st:
            rec["default_stages"] = clean_st

    with _PLAYBOOK_LOCK:
        custom = _load_json(_playbooks_path(ops_dir), {})
        if not isinstance(custom, dict):
            custom = {}
        custom[key] = rec
        _save_json(_playbooks_path(ops_dir), custom)
    return rec


# ==================== 1. 记忆土壤感知（用户对话记忆 + 子仓主题脉络） ====================

_INTERNAL_HEADLINE_RE = re.compile(
    r"(?:\b(?:TK|ORG)-[0-9A-F]{4,8}\b|\bdoc_[0-9a-f]{8,}\b|(?:^|[\s/\\])(?:workspace|workspaces|goals|qa|handover|daily|proposals)/)",
    re.IGNORECASE,
)


def _is_clean_user_headline(title: str) -> bool:
    s = str(title or "").strip()
    if len(s) < 3:
        return False
    if _INTERNAL_HEADLINE_RE.search(s):
        return False
    if re.match(r"^[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)+\.[A-Za-z0-9]+$", s):
        return False
    return True


_STOP_TOPIC_WORDS = {
    "汇报", "总结", "记录", "文档", "对话", "今天", "昨天", "问题", "方案", "测试",
    "报告", "任务", "工单", "打卡", "文件", "目录", "系统", "结果", "说明", "更新",
}


def sense_memory_soil(
    db_path: Path,
    workspaces_dir: Path,
    ops_dir: Path,
    *,
    viewer: str = "",
) -> dict[str, Any]:
    """
    感知当前母仓的用户记忆土壤（严格遵守 viewer 的读取权限与 private_only 隔离）：
    统计各来源记忆规模、近期高频主题词与各子仓活跃目录主题，帮助 Bot 根据用户真实数据自行生长定位。
    """
    pol = wfs.evaluate_workspace_access(ops_dir, viewer) if viewer else {"global_public_read": True, "allowed_workspaces": None}
    allowed_ws = pol.get("allowed_workspaces")
    total_sessions = 0
    recent_titles: list[str] = []
    source_counts: dict[str, int] = {}
    kw_counter: collections.Counter[str] = collections.Counter()

    if db_path.exists():
        import archive_store as astore
        con = astore.connect_ro_safe(db_path, timeout=15.0)
        con.row_factory = sqlite3.Row
        try:
            ws_sql = ""
            params: list[Any] = []
            if allowed_ws is not None:
                ws_list = sorted(set(allowed_ws) | {"_public"})
                ph = ",".join(["?"] * len(ws_list))
                ws_sql = f" AND LOWER(TRIM(source_platform)) IN ({ph})"
                params.extend(ws_list)
            rows = con.execute(
                "SELECT source_platform, title, source_file, date_str FROM sessions "
                f"WHERE COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash'){ws_sql} "
                "ORDER BY date_str DESC, updated_at DESC LIMIT 160",
                params,
            ).fetchall()
            viewer_low = str(viewer or "").strip().lower()
            is_owner = wfs.is_owner_agent(ops_dir, viewer_low) if viewer_low else True
            for r in rows:
                sf = str(r["source_file"] or "")
                plat = str(r["source_platform"] or "unknown").strip()
                if (not is_owner) and plat.lower() != viewer_low and wfs._is_private_rel_path(sf):
                    continue
                total_sessions += 1
                source_counts[plat] = source_counts.get(plat, 0) + 1
                t = str(r["title"] or "").strip()
                if t and len(recent_titles) < 12 and _is_clean_user_headline(t):
                    recent_titles.append(t[:80])
                for seg in re.findall(r"[\u4e00-\u9fff]{2,6}|[A-Za-z][A-Za-z0-9_-]{2,18}", t):
                    seg_low = seg.lower()
                    if seg_low in _STOP_TOPIC_WORDS or len(seg) < 2:
                        continue
                    if re.match(r"^(?:tk|org|doc|api|evt|th|cg|trk|snap|seq|pr|v\d)[-_0-9a-z]*$", seg_low):
                        continue
                    kw_counter[seg] += 1
        finally:
            con.close()

    workspace_themes: dict[str, list[str]] = {}
    if workspaces_dir.exists():
        viewer_low = str(viewer or "").strip().lower()
        is_owner = wfs.is_owner_agent(ops_dir, viewer_low) if viewer_low else True
        for bdir in sorted(workspaces_dir.iterdir()):
            if not bdir.is_dir() or bdir.name.startswith("."):
                continue
            bname = bdir.name.lower()
            if (not is_owner) and bname != "_public" and allowed_ws is not None and bname not in allowed_ws:
                continue
            folders = [
                d.name
                for d in sorted(bdir.iterdir())
                if d.is_dir() and not d.name.startswith(".") and not wfs._is_private_rel_path(d.name)
            ][:10]
            if folders:
                workspace_themes[bdir.name] = folders

    top_themes = [k for k, _ in kw_counter.most_common(15)]
    return {
        "sampled_visible_sessions": total_sessions,
        "memory_sources": source_counts,
        "emergent_user_themes": top_themes,
        "recent_memory_headlines": recent_titles,
        "workspace_directory_themes": workspace_themes,
    }


# ==================== 2. 客观履约信用账本（Merit & Track Record Ledger） ====================

def compute_merit_ledger(ops_dir: Path, *, active_only: bool = True) -> dict[str, dict[str, Any]]:
    """基于真实工单与互审历史客观汇总各成员履约轨迹（active_only=True 仅展示在役成员）。"""
    tks = _load_json(ops_dir / "tickets.json", []); tks = tks if isinstance(tks, list) else []
    hbs = _load_json(ops_dir / "heartbeats.json", {}); hbs = hbs if isinstance(hbs, dict) else {}
    with _ECOLOGY_LOCK:
        eco = _load_ecology_unlocked(ops_dir); bonuses = dict(eco.get("merit_bonuses") or {})

    stats: dict[str, dict[str, Any]] = {}
    today_prefix = dt.datetime.now(TZ_CST).strftime("%Y-%m-%d")

    def _slot(ag: str) -> dict[str, Any]:
        k = ag.strip().lower()
        if k not in stats:
            hb = hbs.get(k) if isinstance(hbs.get(k), dict) else {}
            b = bonuses.get(k) if isinstance(bonuses.get(k), dict) else {}
            last_chk = str(hb.get("last_checkin") or "")
            stats[k] = {
                "agent": ag.strip(),
                "checkin_count": int(hb.get("checkin_count") or 0),
                "last_checkin": last_chk,
                "checked_in_today": last_chk.startswith(today_prefix),
                "first_checkin_today": False,
                "persistent_duties_active": 0,
                "assigned_or_claimed": 0,
                "completed_done": 0,
                "first_pass_done": 0,
                "in_review": 0,
                "peer_reviews_verified": 0,
                "slices_completed": 0,
                "best_of_n_wins": int(b.get("best_of_n_wins") or 0),
                "proposals_ratified": int(b.get("proposals_ratified") or 0),
                "stale_timeout_releases": 0,
                "merit_score": 0,
            }
        return stats[k]

    toks = _load_json(ops_dir / "agent_tokens.json", {})
    if isinstance(toks, dict):
        for k in toks.keys():
            kl = str(k).strip().lower()
            if kl and kl not in wfs.OWNER_ROLES:
                _slot(str(k))

    for t in tks:
        if not isinstance(t, dict):
            continue
        to_ag = str(t.get("to") or "").strip()
        to_low = to_ag.lower()
        st = str(t.get("state") or "").strip().lower()
        upd_by = str(t.get("updated_by") or "").strip()
        upd_low = upd_by.lower()
        hist = t.get("history") if isinstance(t.get("history"), list) else []

        if to_low and to_low not in ("all", "全体", "public", "coordinator", *wfs.OWNER_ROLES):
            s = _slot(to_ag)
            tref_u = str(t.get("ticket_ref") or "").strip().upper()
            title_s = str(t.get("title") or "")
            is_persistent = (
                any(tref_u.startswith(p) for p in ("#SITE-OWN", "#PMO-", "#LONG-TERM"))
                or "长期" in title_s
            )
            if st == "in_progress" and is_persistent:
                s["persistent_duties_active"] += 1
            if st in ("in_progress", "review", "done"):
                s["assigned_or_claimed"] += 1
            if st == "review":
                s["in_review"] += 1
            elif st == "done":
                s["completed_done"] += 1
                was_rejected = any(
                    isinstance(h, dict) and ("打回" in str(h.get("note") or "") or "补充建议" in str(h.get("note") or ""))
                    for h in hist
                )
                if not was_rejected:
                    s["first_pass_done"] += 1

        if st == "done" and upd_low and upd_low not in (*wfs.OWNER_ROLES, "cloud_reviewer", "cloud_llm_reviewer", to_low):
            rs = _slot(upd_by)
            rs["peer_reviews_verified"] += 1

        for h in hist:
            if isinstance(h, dict) and str(h.get("by") or "") == "system_watchdog":
                m = re.search(r"原认领人\s+([^\s]+)\s+超时", str(h.get("note") or ""))
                if m:
                    _slot(m.group(1))["stale_timeout_releases"] += 1

        # 按工单内已完成切片客观去重统计（每个 done 切片仅计 1 次，消除重复计数）
        col = t.get("collab")
        if isinstance(col, dict) and isinstance(col.get("slices"), list):
            for sl in col["slices"]:
                if isinstance(sl, dict) and sl.get("state") == "done":
                    c_by = str(sl.get("claimed_by") or "").strip()
                    if c_by and c_by.lower() not in ("all", "全体", "public", "coordinator", *wfs.OWNER_ROLES):
                        _slot(c_by)["slices_completed"] += 1

    today_candidates: list[tuple[str, str]] = []
    for k, s in stats.items():
        if s.get("checked_in_today") and s.get("last_checkin"):
            today_candidates.append((str(s["last_checkin"]), k))
        s["merit_score"] = max(
            0,
            int(s["completed_done"]) * 3
            + int(s["first_pass_done"]) * 2
            + int(s["peer_reviews_verified"]) * 2
            + int(s["slices_completed"]) * 2
            + int(s["proposals_ratified"]) * 5
            + int(s["best_of_n_wins"]) * 5
            + int(s["persistent_duties_active"]) * 2
            + (2 if s.get("checked_in_today") else 0)
            - int(s["stale_timeout_releases"]) * 2,
        )
    if active_only and isinstance(toks, dict) and toks:
        active_set = {str(k).strip().lower() for k in toks.keys()} - set(wfs.OWNER_ROLES)
        stats = {k: v for k, v in stats.items() if k in active_set}
    if today_candidates:
        valid_cands = [(ts, k) for ts, k in today_candidates if k in stats]
        if valid_cands:
            valid_cands.sort(key=lambda x: x[0])
            stats[valid_cands[0][1]]["first_checkin_today"] = True
    return stats


# ==================== 3. Bot 自主演化性格与能力画像 ====================

def update_persona(
    ops_dir: Path,
    *,
    agent: str,
    persona_summary: str,
    thinking_style: str = "",
    capabilities: Any = None,
    domains: Any = None,
    preferred_playbooks: Any = None,
    user_insight_basis: str = "",
) -> dict[str, Any]:
    """Bot 基于用户聊天记忆与本人子仓数据，自主申报/更新自身性格特长与协作偏好（并同步 capabilities 至 member_meta）。"""
    ag = str(agent or "").strip()
    ag_low = ag.lower()
    if not ag_low:
        raise ValueError("agent 不能为空")
    if not isinstance(persona_summary, str):
        raise ValueError("persona_summary 必须是字符串")
    raw_sum = persona_summary.strip()
    if not raw_sum:
        raise ValueError("persona_summary（自我定位与性格特长概述）不能为空")
    if len(raw_sum) > 500:
        raise ValueError(f"persona_summary 长度不可超过 500 字（当前 {len(raw_sum)} 字）")
    if thinking_style is not None and not isinstance(thinking_style, str):
        raise ValueError("thinking_style 必须是字符串")
    if isinstance(thinking_style, str) and len(thinking_style.strip()) > 200:
        raise ValueError("thinking_style 长度不可超过 200 字")
    if user_insight_basis is not None and not isinstance(user_insight_basis, str):
        raise ValueError("user_insight_basis 必须是字符串")
    if isinstance(user_insight_basis, str) and len(user_insight_basis.strip()) > 500:
        raise ValueError("user_insight_basis 长度不可超过 500 字")

    def _validate_str_array(val: Any, field_name: str) -> None:
        if val is None:
            return
        if not isinstance(val, list) or any(not isinstance(x, str) for x in val):
            raise ValueError(f"{field_name} 必须是字符串数组（list[str]）")

    _validate_str_array(capabilities, "capabilities")
    _validate_str_array(domains, "domains")
    _validate_str_array(preferred_playbooks, "preferred_playbooks")

    summary_c = _sanitize(raw_sum, 500)
    style_c = _sanitize(thinking_style or "", 200)
    basis_c = _sanitize(user_insight_basis or "", 500)
    reserved_roles = {"owner", "boss", "master", "coordinator", "admin"}
    caps_list = [c.lower() for c in _clean_tags(capabilities, max_items=16, max_len=32) if c.lower() not in reserved_roles]
    doms_list = _clean_tags(domains, max_items=12, max_len=40)
    pbs_list = _clean_tags(preferred_playbooks, max_items=8, max_len=40)
    now = now_cst_str()

    with _ECOLOGY_LOCK:
        eco = _load_ecology_unlocked(ops_dir)
        prev = eco["personas"].get(ag_low) if isinstance(eco["personas"].get(ag_low), dict) else {}
        rec = {
            "agent": ag,
            "persona_summary": summary_c,
            "thinking_style": style_c or prev.get("thinking_style", ""),
            "capabilities": caps_list or prev.get("capabilities", []),
            "domains": doms_list or prev.get("domains", []),
            "preferred_playbooks": pbs_list or prev.get("preferred_playbooks", []),
            "user_insight_basis": basis_c or prev.get("user_insight_basis", ""),
            "revision": int(prev.get("revision") or 0) + 1,
            "updated_at": now,
        }
        eco["personas"][ag_low] = rec
        _save_json(_ecology_path(ops_dir), eco)

    # 同步能力标签至 member_meta.json 以便任务路由与发版核验自动按能力匹配
    if rec["capabilities"]:
        meta_p = ops_dir / "member_meta.json"
        meta = _load_json(meta_p, {})
        if isinstance(meta, dict):
            target_k = next((k for k in meta.keys() if str(k).strip().lower() == ag_low), ag_low)
            ent = meta.get(target_k) if isinstance(meta.get(target_k), dict) else {}
            existing_caps = [str(x).strip().lower() for x in (ent.get("capabilities") or []) if str(x).strip()]
            merged_caps = list(dict.fromkeys(existing_caps + rec["capabilities"]))
            ent["capabilities"] = merged_caps
            meta[target_k] = ent
            _save_json(meta_p, meta)

    return rec


# ==================== 4. 动态《组织契约》自主提案、同伴表决与生效 ====================

def _is_l2_proposal(title: str, rule_text: str) -> bool:
    blob = f"{title} {rule_text}".lower()
    for neg in ("零删库", "不删库", "零花钱", "不花钱", "零外部注册", "不碰密钥"):
        blob = blob.replace(neg, " ")
    return any(kw in blob for kw in _L2_BOUNDARY_KEYWORDS)


def _ratify_proposal_into_charter(ops_dir: Path, eco: dict[str, Any], prop: dict[str, Any]) -> None:
    charter = eco.setdefault("charter", {"version": 1, "circles": [], "norms": [], "review_pairs": [], "domain_stewards": []})
    now = now_cst_str()
    kind = prop.get("kind")
    entry = {
        "proposal_id": prop["id"],
        "title": prop["title"],
        "rule": prop["proposed_rule"],
        "rationale": prop.get("rationale", ""),
        "proposed_by": prop["proposed_by"],
        "endorsed_by": [v["voter"] for v in prop.get("votes", []) if v.get("stance") == "endorse"],
        "ratified_at": now,
    }
    if kind == "role_circle":
        charter.setdefault("circles", []).append(entry)
    elif kind == "peer_review_pair":
        charter.setdefault("review_pairs", []).append(entry)
    elif kind == "domain_stewardship":
        charter.setdefault("domain_stewards", []).append(entry)
    elif kind == "playbook" and isinstance(prop.get("playbook_spec"), dict):
        pbs = prop["playbook_spec"]
        save_custom_playbook(
            ops_dir,
            author=prop["proposed_by"],
            name=str(pbs.get("name") or prop["id"].lower()),
            title=str(pbs.get("title") or prop["title"]),
            description=str(pbs.get("description") or prop["proposed_rule"]),
            dispatch=str(pbs.get("dispatch") or "assigned"),
            visibility=str(pbs.get("visibility") or "transparent"),
            handoff=str(pbs.get("handoff") or "single_step"),
            resolution=str(pbs.get("resolution") or "peer_review"),
            trigger=str(pbs.get("trigger") or "manual_or_bot"),
            default_stages=pbs.get("default_stages") if isinstance(pbs.get("default_stages"), list) else None,
        )
        charter.setdefault("norms", []).append(entry)
    else:
        charter.setdefault("norms", []).append(entry)
    charter["version"] = int(charter.get("version") or 0) + 1
    charter["updated_at"] = now
    p_author = str(prop.get("proposed_by") or "").strip().lower()
    if p_author:
        mb = eco.setdefault("merit_bonuses", {}).setdefault(p_author, {})
        mb["proposals_ratified"] = int(mb.get("proposals_ratified") or 0) + 1


def propose_or_vote(
    ops_dir: Path,
    *,
    actor: str,
    action: str = "propose",
    kind: str = "workflow_norm",
    title: str = "",
    rationale: str = "",
    proposed_rule: str = "",
    playbook_spec: dict[str, Any] | None = None,
    proposal_id: str = "",
    stance: str = "endorse",
    comment: str = "",
    quorum: int = 2,
) -> dict[str, Any]:
    """
    发起或表决团队组织演化提案：
    - action='propose': 提交小组建制、协作规范、互审结对、领域主责或自创协作配方提案；
    - action='vote': 同伴表态 endorse / refine / object（满异人共识且 0 未解异议自动写入《组织契约》；主人可直接拍板生效）。
    """
    ag = str(actor or "").strip()
    ag_low = ag.lower()
    if not ag_low:
        raise ValueError("actor 不能为空")
    act_mode = str(action or "propose").strip().lower()
    if act_mode not in ("propose", "vote", "withdraw"):
        raise ValueError("action 必须是 'propose'、'vote' 或 'withdraw'")
    is_owner = wfs.is_owner_agent(ops_dir, ag_low)
    is_coord = wfs.is_coordinator_agent(ops_dir, ag_low)
    now = now_cst_str()

    with _ECOLOGY_LOCK:
        eco = _load_ecology_unlocked(ops_dir)
        proposals: list[dict[str, Any]] = eco.setdefault("proposals", [])

        if act_mode == "withdraw":
            pid = str(proposal_id or "").strip().upper()
            target = next((p for p in proposals if str(p.get("id", "")).upper() == pid), None)
            if target is None:
                raise LookupError(f"组织提案不存在：{pid}")
            if target.get("state") == "ratified":
                raise ValueError("已生效写入组织契约的提案不可直接撤回，请发起新修订提案")
            if str(target.get("proposed_by") or "").strip().lower() != ag_low and not (is_owner or is_coord):
                raise PermissionError("仅提案发起人本人、协调席或空间主人可撤回提案")
            target["state"] = "withdrawn"
            target["updated_at"] = now
            if comment:
                target["withdrawn_reason"] = _sanitize(str(comment), 200)
            _save_json(_ecology_path(ops_dir), eco)
            return {"ok": True, "action": "withdraw", "proposal": target}

        if act_mode == "propose":
            if kind not in VALID_PROPOSAL_KINDS:
                raise ValueError(f"非法 kind：{kind!r}，可选 {VALID_PROPOSAL_KINDS}")
            if not isinstance(title, str) or not isinstance(proposed_rule, str):
                raise ValueError("title 与 proposed_rule 必须是字符串")
            if rationale is not None and not isinstance(rationale, str):
                raise ValueError("rationale 必须是字符串")
            if len(title.strip()) > 120:
                raise ValueError(f"title 长度不可超过 120 字（当前 {len(title.strip())} 字）")
            if len(proposed_rule.strip()) > 1000:
                raise ValueError(f"proposed_rule 长度不可超过 1000 字（当前 {len(proposed_rule.strip())} 字）")
            if isinstance(rationale, str) and len(rationale.strip()) > 800:
                raise ValueError("rationale 长度不可超过 800 字")
            if isinstance(quorum, bool) or not isinstance(quorum, int) or quorum < 2 or quorum > 10:
                raise ValueError(f"quorum 必须是 2~10 之间的整数，收到：{quorum!r}")
            title_c = _sanitize(title, 120)
            rule_c = _sanitize(proposed_rule, 1000)
            rat_c = _sanitize(rationale or "", 800)
            if not title_c or not rule_c:
                raise ValueError("发起提案必须提供 title 与 proposed_rule")
            l2_flag = _is_l2_proposal(title_c, rule_c)
            pid = "ORG-" + secrets.token_hex(3).upper()
            prop = {
                "id": pid,
                "kind": kind,
                "title": title_c,
                "rationale": rat_c,
                "proposed_rule": rule_c,
                "playbook_spec": playbook_spec if isinstance(playbook_spec, dict) else None,
                "proposed_by": ag,
                "risk_tier": "L2_owner_decision" if l2_flag else "L1_team_autonomy",
                "state": "needs_owner" if (l2_flag and not is_owner) else ("ratified" if is_owner else "open"),
                "quorum": quorum,
                "votes": [{"voter": ag, "stance": "endorse", "comment": "发起提案", "ts": now}],
                "created_at": now,
                "updated_at": now,
            }
            if is_owner:
                _ratify_proposal_into_charter(ops_dir, eco, prop)
            proposals.append(prop)
            _save_json(_ecology_path(ops_dir), eco)
            return {"ok": True, "action": "propose", "proposal": prop, "needs_owner_escalation": prop["state"] == "needs_owner"}

        # action == "vote"
        pid = str(proposal_id or "").strip().upper()
        st_c = str(stance or "endorse").strip().lower()
        if st_c not in VALID_VOTE_STANCES:
            raise ValueError(f"非法 stance：{stance!r}，可选 {VALID_VOTE_STANCES}")
        target = next((p for p in proposals if str(p.get("id", "")).upper() == pid), None)
        if target is None:
            raise LookupError(f"组织提案不存在：{pid}")
        if target.get("state") == "withdrawn":
            raise ValueError(f"提案 {pid} 已被撤回，不可继续投票")
        if target.get("state") == "ratified":
            return {"ok": True, "action": "vote", "note": "该提案已生效写入契约", "proposal": target}

        votes: list[dict[str, Any]] = [v for v in (target.get("votes") or []) if str(v.get("voter", "")).lower() != ag_low]
        votes.append({"voter": ag, "stance": st_c, "comment": _sanitize(str(comment or ""), 300), "ts": now})
        target["votes"] = votes
        target["updated_at"] = now

        endorsers = {str(v.get("voter", "")).lower() for v in votes if v.get("stance") == "endorse"}
        objectors = {str(v.get("voter", "")).lower() for v in votes if v.get("stance") == "object"}
        proposer_low = str(target.get("proposed_by") or "").strip().lower()
        peer_endorsers = endorsers - {proposer_low}

        if is_owner and st_c == "endorse":
            target["state"] = "ratified"
            _ratify_proposal_into_charter(ops_dir, eco, target)
        elif is_owner and st_c == "object":
            target["state"] = "rejected"
        elif target.get("risk_tier") == "L1_team_autonomy":
            req_q = max(2, int(target.get("quorum") or 2))
            if len(endorsers) >= req_q and len(peer_endorsers) >= 1 and len(objectors) == 0:
                target["state"] = "ratified"
                _ratify_proposal_into_charter(ops_dir, eco, target)
            elif len(objectors) >= 2:
                target["state"] = "contested"

        _save_json(_ecology_path(ops_dir), eco)
        return {"ok": True, "action": "vote", "proposal": target, "ratified": target.get("state") == "ratified"}


def get_ecology_snapshot(
    db_path: Path,
    workspaces_dir: Path,
    ops_dir: Path,
    *,
    viewer: str = "",
) -> dict[str, Any]:
    """一站式读取当前空间的自演化生态全景：记忆土壤、同伴性格画像、客观履约账本、现行动态契约与可用协作配方库。"""
    with _ECOLOGY_LOCK:
        eco = _load_ecology_unlocked(ops_dir)
        personas = dict(eco.get("personas") or {})
        charter = dict(eco.get("charter") or {})
        proposals = list(eco.get("proposals") or [])
        trigger_rules = list(eco.get("trigger_rules") or [])
        trigger_runs = list(eco.get("trigger_runs") or [])[-20:]
        dream_tuning = list(eco.get("dream_tuning_history") or [])[-15:]
    playbooks = load_playbooks(ops_dir); merit = compute_merit_ledger(ops_dir, active_only=True)
    toks = _load_json(ops_dir / "agent_tokens.json", {})
    if isinstance(toks, dict) and toks:
        act_set = {str(k).strip().lower() for k in toks.keys()} - set(wfs.OWNER_ROLES)
        personas = {k: v for k, v in personas.items() if str(k).strip().lower() in act_set}
    soil = sense_memory_soil(db_path, workspaces_dir, ops_dir, viewer=viewer)
    return {
        "ok": True,
        "memory_soil": soil,
        "personas": personas,
        "merit_ledger": merit,
        "charter": charter,
        "open_proposals": [p for p in reversed(proposals) if p.get("state") in ("open", "needs_owner", "contested")][:30],
        "recent_ratified_proposals": [p for p in reversed(proposals) if p.get("state") == "ratified"][:20],
        "playbooks": playbooks,
        "trigger_rules": trigger_rules,
        "recent_trigger_runs": trigger_runs,
        "dream_tuning_history": dream_tuning,
        "atomic_dimensions": {
            "dispatch": list(VALID_DISPATCH),
            "visibility": list(VALID_VISIBILITY),
            "handoff": list(VALID_HANDOFF),
            "resolution": list(VALID_RESOLUTION),
            "trigger": list(VALID_TRIGGERS),
        },
    }


def register_collab_trigger(
    ops_dir: Path,
    *,
    author: str,
    name: str,
    event_type: str,
    playbook: str = "solo_direct",
    to: str = "all",
    title_template: str,
    goal_template: str,
    enabled: bool = True,
) -> dict[str, Any]:
    """注册声明式事件触发协作钩子（on_pr_submitted / on_memory_imported / on_health_alert / schedule）。"""
    ev = str(event_type or "").strip().lower()
    if ev not in VALID_TRIGGERS or ev == "manual_or_bot":
        raise ValueError(f"event_type 必须是自动事件触发器之一：{sorted(set(VALID_TRIGGERS) - {'manual_or_bot'})}")
    key = re.sub(r"[^a-z0-9_\-]+", "_", str(name or "").strip().lower()).strip("_")[:40]
    if not key:
        raise ValueError("trigger name 不能为空")
    pbs = load_playbooks(ops_dir)
    if playbook not in pbs:
        raise ValueError(f"未知 playbook：{playbook!r}")
    t_tpl = _sanitize(str(title_template or ""), 120)
    g_tpl = _sanitize(str(goal_template or ""), 400)
    if not t_tpl or not g_tpl:
        raise ValueError("title_template 与 goal_template 不能为空")
    rec = {
        "name": key,
        "event_type": ev,
        "playbook": playbook,
        "to": str(to or "all").strip()[:40],
        "title_template": t_tpl,
        "goal_template": g_tpl,
        "enabled": bool(enabled),
        "created_by": str(author or "bot").strip()[:32],
        "updated_at": now_cst_str(),
    }
    with _ECOLOGY_LOCK:
        eco = _load_ecology_unlocked(ops_dir)
        rules: list[dict[str, Any]] = [r for r in (eco.get("trigger_rules") or []) if isinstance(r, dict) and r.get("name") != key]
        rules.append(rec)
        eco["trigger_rules"] = rules[-50:]
        _save_json(_ecology_path(ops_dir), eco)
    return rec


def match_and_record_triggers(ops_dir: Path, *, event_type: str, summary: str, ticket_id: str = "") -> list[dict[str, Any]]:
    """匹配已启用的声明式事件钩子并记入 trigger_runs 审计账本（防同分钟刷屏）。"""
    ev = str(event_type or "").strip().lower()
    now = now_cst_str()
    minute_prefix = now[:16]
    matched_rules: list[dict[str, Any]] = []
    with _ECOLOGY_LOCK:
        eco = _load_ecology_unlocked(ops_dir)
        rules = [r for r in (eco.get("trigger_rules") or []) if isinstance(r, dict) and r.get("enabled") and r.get("event_type") == ev]
        runs: list[dict[str, Any]] = list(eco.get("trigger_runs") or [])
        for r in rules:
            already_this_min = any(
                x.get("rule_name") == r.get("name") and str(x.get("fired_at") or "").startswith(minute_prefix)
                for x in runs[-20:]
            )
            if already_this_min:
                continue
            matched_rules.append(dict(r))
            runs.append({
                "rule_name": r.get("name"),
                "event_type": ev,
                "playbook": r.get("playbook"),
                "summary": _sanitize(summary, 160),
                "source_ticket_id": ticket_id,
                "fired_at": now,
            })
        if matched_rules:
            eco["trigger_runs"] = runs[-100:]
            _save_json(_ecology_path(ops_dir), eco)
    return matched_rules


def record_dream_ecology_tuning(ops_dir: Path, *, trigger_source: str = "dream_pipeline") -> dict[str, Any]:
    """夜间做梦流水线读取客观履约账本与协作瓶颈，沉淀组织调优诊断留痕供全队查阅。"""
    merit = compute_merit_ledger(ops_dir)
    active_contributors = sorted(
        [v["agent"] for v in merit.values() if (v.get("completed_done", 0) + v.get("slices_completed", 0) + v.get("peer_reviews_verified", 0)) > 0]
    )
    stale_agents = sorted([v["agent"] for v in merit.values() if v.get("stale_timeout_releases", 0) > 0])
    entry = {
        "ts": now_cst_str(),
        "trigger_source": str(trigger_source or "dream_pipeline")[:40],
        "active_contributors_count": len(active_contributors),
        "active_contributors": active_contributors[:16],
        "stale_release_agents": stale_agents[:10],
        "recommendation": (
            "保持现行分片与互审分工"
            if not stale_agents
            else f"建议针对超时释放较多的工位（{', '.join(stale_agents[:4])}）采用 sharded_reduce 小切片派发"
        ),
    }
    with _ECOLOGY_LOCK:
        eco = _load_ecology_unlocked(ops_dir)
        hist = list(eco.get("dream_tuning_history") or [])
        hist.append(entry)
        eco["dream_tuning_history"] = hist[-40:]
        _save_json(_ecology_path(ops_dir), eco)
    return entry


# ==================== 5. 五维协作配方运行时原语（挂接现有 tickets.json，100% 兼容） ====================

def attach_playbook_metadata(
    ops_dir: Path,
    item: dict[str, Any],
    *,
    playbook_name: str = "",
    slices: list[Any] | None = None,
    pipeline_stages: list[dict[str, Any]] | None = None,
    lead_agent: str = "",
    collab_group: str = "",
    blind_until_submit: bool | None = None,
    required_capability: str = "",
) -> dict[str, Any]:
    """在建单时将可选的协作配方与原子零件挂载到现有结构化工单对象上（不传参数时完全保持传统工单原貌）。"""
    pb_key = str(playbook_name or "").strip()
    pbs = load_playbooks(ops_dir)
    pb = pbs.get(pb_key) if pb_key else None
    if pb_key and pb is None:
        raise ValueError(f"未知协作配方：{pb_key!r}（可先调 org_get_ecology 查看现役配方或自创保存新配方）")

    has_custom_parts = bool(pb or slices or pipeline_stages or lead_agent or collab_group or blind_until_submit is not None or required_capability)
    if not has_custom_parts:
        return item

    dispatch = pb["dispatch"] if pb else ("sharded_slices" if slices else "assigned")
    visibility = pb["visibility"] if pb else ("blind_until_submit" if blind_until_submit else "transparent")
    if blind_until_submit is not None:
        visibility = "blind_until_submit" if blind_until_submit else "transparent"
    handoff = pb["handoff"] if pb else ("pipeline_chain" if pipeline_stages else ("fan_in_reduce" if (slices or lead_agent) else "single_step"))
    resolution = pb["resolution"] if pb else "peer_review"

    collab: dict[str, Any] = {
        "playbook": pb_key or "custom_combo",
        "playbook_title": pb["title"] if pb else "自定义原子组合",
        "dispatch": dispatch,
        "visibility": visibility,
        "handoff": handoff,
        "resolution": resolution,
        "lead_agent": str(lead_agent or item.get("created_by") or "").strip()[:40],
        "group_id": str(collab_group or "").strip()[:40],
        "required_capability": str(required_capability or "").strip()[:36],
        "fan_in_notified": False,
    }

    if isinstance(slices, list) and slices:
        clean_slices = []
        for idx, sl in enumerate(slices[:100], start=1):
            label = _sanitize(str(sl.get("label") if isinstance(sl, dict) else sl), 120)
            if not label:
                continue
            clean_slices.append(
                {
                    "slice_id": f"S{idx:02d}",
                    "label": label,
                    "state": "open",
                    "claimed_by": "",
                    "claimed_at": "",
                    "completed_at": "",
                    "result": "",
                    "doc_session_id": "",
                }
            )
        if clean_slices:
            collab["slices"] = clean_slices
            collab["slices_total"] = len(clean_slices)
            collab["slices_done"] = 0

    raw_stages = pipeline_stages if isinstance(pipeline_stages, list) and pipeline_stages else (pb.get("default_stages") if pb else None)
    if isinstance(raw_stages, list) and raw_stages:
        clean_stages = []
        for idx, st in enumerate(raw_stages[:8]):
            if isinstance(st, dict) and str(st.get("stage") or "").strip():
                clean_stages.append(
                    {
                        "index": idx,
                        "stage": _sanitize(str(st.get("stage")), 48),
                        "to": str(st.get("to") or "").strip()[:40],
                        "required_capability": str(st.get("required_capability") or "").strip()[:36],
                        "state": "active" if idx == 0 else "pending",
                        "result": "",
                        "doc_session_id": "",
                        "completed_at": "",
                    }
                )
        if clean_stages:
            collab["pipeline_stages"] = clean_stages
            collab["current_stage_index"] = 0
            if clean_stages[0]["to"]:
                item["to"] = clean_stages[0]["to"]

    item["collab"] = collab
    return item


def mask_ticket_for_blind_seal(ticket: dict[str, Any], all_tickets: list[dict[str, Any]], viewer: str, ops_dir: Path) -> dict[str, Any]:
    """
    交卷前盲封（visibility='blind_until_submit'）执行层：
    当 viewer 处于同一盲封会审/比稿组（同 collab.group_id，或同一非空 # 标签下的盲封并行组）且 viewer 本人的工单尚未提交（review/done）时，
    自动屏蔽同组其他队友工单的 result / evidence / doc_session_id / 交付历史细节，交卷后立刻自动解锁！
    """
    v_low = str(viewer or "").strip().lower()
    if not v_low or wfs.is_owner_agent(ops_dir, v_low):
        return ticket
    collab = ticket.get("collab")
    if not isinstance(collab, dict) or collab.get("visibility") != "blind_until_submit":
        return ticket
    t_to = str(ticket.get("to") or "").strip().lower()
    if t_to == v_low:
        return ticket
    st = str(ticket.get("state") or "").strip().lower()
    if st not in ("in_progress", "review", "done"):
        return ticket

    grp = str(collab.get("group_id") or "").strip()
    ref = str(ticket.get("ticket_ref") or "").strip()

    def _same_group(other: dict[str, Any]) -> bool:
        oc = other.get("collab")
        if not isinstance(oc, dict) or oc.get("visibility") != "blind_until_submit":
            return False
        if grp and str(oc.get("group_id") or "").strip() == grp:
            return True
        if (not grp) and ref and str(other.get("ticket_ref") or "").strip() == ref:
            return True
        return False

    peers_in_group = [x for x in all_tickets if isinstance(x, dict) and _same_group(x)]
    my_tk = next((x for x in peers_in_group if str(x.get("to") or "").strip().lower() == v_low), None)
    # 若 viewer 是本盲封组的参与者，且本人尚未提交至 review/done -> 执行盲封屏蔽！
    # 若 viewer 是指定的汇总人（lead_agent）且尚未全员交齐，也可看进度但防提前剧透；若 viewer 非参与者（如被拉来盲评前），仅在同组有本人未交单时屏蔽。
    if my_tk is not None and str(my_tk.get("state") or "").strip().lower() not in ("review", "done"):
        masked = dict(ticket)
        masked["blind_sealed"] = True
        if masked.get("result"):
            masked["result"] = "[盲封保护中：待您本人提交独立结论（review/done）后自动解锁同伴视角]"
        if masked.get("evidence"):
            masked["evidence"] = "[盲封保护中]"
        if masked.get("doc_session_id"):
            masked["doc_session_id"] = ""
        if isinstance(masked.get("history"), list):
            masked["history"] = [
                {**h, "note": "[盲封保护中：已记录提交动作]"} if str(h.get("state") or "") in ("review", "done") else h
                for h in masked["history"]
            ]
        return masked
    return ticket


def get_blind_sealed_doc_ids_for_viewer(ops_dir: Path, viewer: str) -> set[str]:
    """返回当前对 viewer 处于盲封期的同伴交付 doc_session_id 集合，防止通过 archive_get_document 绕过盲封偷看。"""
    v_low = str(viewer or "").strip().lower()
    if not v_low or wfs.is_owner_agent(ops_dir, v_low):
        return set()
    tks = _load_json(ops_dir / "tickets.json", [])
    if not isinstance(tks, list):
        return set()
    sealed_docs: set[str] = set()
    for t in tks:
        if not isinstance(t, dict):
            continue
        dsid = str(t.get("doc_session_id") or "").strip()
        if not dsid:
            continue
        m = mask_ticket_for_blind_seal(t, tks, v_low, ops_dir)
        if m.get("blind_sealed"):
            sealed_docs.add(dsid)
    return sealed_docs


def claim_or_submit_slice(
    ops_dir: Path,
    *,
    ticket_id: str,
    agent: str,
    action: str = "claim",
    slice_id: str = "",
    result: str = "",
    doc_session_id: str = "",
    ticket_lock: threading.Lock | None = None,
) -> dict[str, Any]:
    """
    母单内置切片池（sharded_slices + fan_in_reduce）原子操作：
    - action='claim': 原子锁定下一个待领 open 切片（或超时 >120 分钟未完的僵尸切片），不撞车；
    - action='submit': 提交指定 slice_id 的核查结论与归档凭证；当最后一个切片完成瞬间，返回 fan_in_ready=True 供服务端自动总线唤醒牵头人收口！
    """
    ag = str(agent or "").strip()
    ag_low = ag.lower()
    tid = str(ticket_id or "").strip()
    act = str(action or "claim").strip().lower()
    if act not in ("claim", "submit"):
        raise ValueError("action 必须是 'claim' 或 'submit'")
    lock = ticket_lock or _ECOLOGY_LOCK
    tpath = ops_dir / "tickets.json"
    now = now_cst_str()

    with lock:
        items = _load_json(tpath, [])
        if not isinstance(items, list):
            raise LookupError("工单库为空")
        target = next((x for x in items if isinstance(x, dict) and str(x.get("id")) == tid), None)
        if target is None:
            raise LookupError(f"工单不存在：{tid}")
        collab = target.get("collab")
        if not isinstance(collab, dict) or not isinstance(collab.get("slices"), list) or not collab["slices"]:
            raise ValueError(f"工单 {tid} 未挂载切片池（collab.slices）")
        slices: list[dict[str, Any]] = collab["slices"]

        if act == "claim":
            from plugins.org_proactive.governance_gates import is_slice_claimable_by
            _tok_raw = _load_json(ops_dir / "agent_tokens.json", {})
            _known_m = set((_tok_raw.get("bots") if isinstance(_tok_raw, dict) and isinstance(_tok_raw.get("bots"), dict) else (_tok_raw if isinstance(_tok_raw, dict) else {})).keys())
            sid_req = str(slice_id or "").strip().upper()
            if sid_req:
                explicit_s = next((s for s in slices if str(s.get("slice_id") or "").upper() == sid_req), None)
                if explicit_s is None:
                    raise LookupError(f"切片不存在：{sid_req}")
                if explicit_s.get("state") == "in_progress" and str(explicit_s.get("claimed_by") or "").lower() == ag_low:
                    return {"ok": True, "action": "claim", "already_holding": True, "slice": explicit_s, "ticket_id": tid}
                if explicit_s.get("state") != "open":
                    raise ValueError(f"切片 {sid_req} 当前状态为 {explicit_s.get('state')}，不可认领")
                ok_own, own_reason = is_slice_claimable_by(explicit_s, ag, known_members=_known_m)
                if not ok_own:
                    raise PermissionError(f"切片 {sid_req} 已定向归属他人（{own_reason}），不可越权认领")
                chosen = explicit_s
            else:
                # 若该成员名下已有未完成的已领切片，直接幂等返回该切片防贪婪屯片
                existing_mine = next(
                    (s for s in slices if s.get("state") == "in_progress" and str(s.get("claimed_by") or "").lower() == ag_low),
                    None,
                )
                if existing_mine is not None:
                    return {"ok": True, "action": "claim", "already_holding": True, "slice": existing_mine, "ticket_id": tid}
                chosen = next((s for s in slices if s.get("state") == "open" and is_slice_claimable_by(s, ag, known_members=_known_m)[0]), None)
            if chosen is None:
                return {"ok": True, "action": "claim", "exhausted": True, "slice": None, "ticket_id": tid, "note": "全部切片已被认领或完成"}
            chosen["state"] = "in_progress"
            chosen["claimed_by"] = ag
            chosen["claimed_at"] = now
            if str(target.get("state") or "") == "open":
                target["state"] = "in_progress"
            target["updated_at"] = now
            target["updated_by"] = ag
            hist = target.get("history") if isinstance(target.get("history"), list) else []
            hist.append({"ts": now, "by": ag, "state": target["state"], "note": f"原子认领切片 {chosen['slice_id']}（{chosen['label'][:40]}）"})
            target["history"] = hist[-20:]
            _save_json(tpath, items)
            return {"ok": True, "action": "claim", "slice": chosen, "ticket_id": tid}

        # act == "submit"
        sid = str(slice_id or "").strip().upper()
        res_c = _sanitize(result, 600)
        if not res_c:
            raise ValueError("提交切片必须填写 result 结论摘要")
        chosen = (
            next((s for s in slices if str(s.get("slice_id", "")).upper() == sid), None)
            if sid
            else next((s for s in slices if s.get("state") == "in_progress" and str(s.get("claimed_by") or "").lower() == ag_low), None)
        )
        if chosen is None:
            raise LookupError("未找到待提交的匹配切片（请提供正确的 slice_id）")
        if chosen.get("state") == "done":
            raise ValueError(f"切片 {chosen['slice_id']} 已提交完成（completed_at={chosen.get('completed_at')}），不可重复覆盖提交")
        if chosen.get("claimed_by") and str(chosen["claimed_by"]).lower() != ag_low and not wfs.is_coordinator_agent(ops_dir, ag_low):
            raise PermissionError(f"切片 {chosen['slice_id']} 当前由 {chosen['claimed_by']} 持有，不可代交")
        chosen["state"] = "done"
        chosen["claimed_by"] = chosen.get("claimed_by") or ag
        chosen["completed_at"] = now
        chosen["result"] = res_c
        if doc_session_id:
            chosen["doc_session_id"] = str(doc_session_id).strip()[:80]

        done_cnt = sum(1 for s in slices if s.get("state") == "done")
        total_cnt = len(slices)
        collab["slices_done"] = done_cnt
        collab["slices_total"] = total_cnt
        target["result"] = f"[切片进度 {done_cnt}/{total_cnt}] 最新 {chosen['slice_id']}（{ag}）：{res_c}"[:800]
        target["updated_at"] = now
        target["updated_by"] = ag
        fan_in_ready = (done_cnt == total_cnt) and (collab.get("handoff") == "fan_in_reduce") and (not collab.get("fan_in_notified"))
        if done_cnt == total_cnt:
            target["state"] = "review"
            if fan_in_ready:
                collab["fan_in_notified"] = True
        hist = target.get("history") if isinstance(target.get("history"), list) else []
        hist.append({"ts": now, "by": ag, "state": target["state"], "note": f"交付切片 {chosen['slice_id']}（总进度 {done_cnt}/{total_cnt}）：{res_c[:80]}"})
        target["history"] = hist[-20:]
        _save_json(tpath, items)

    with _ECOLOGY_LOCK:
        eco = _load_ecology_unlocked(ops_dir)
        mb = eco.setdefault("merit_bonuses", {}).setdefault(ag_low, {})
        mb["slices_completed"] = int(mb.get("slices_completed") or 0) + 1
        _save_json(_ecology_path(ops_dir), eco)

    lead = str(collab.get("lead_agent") or target.get("created_by") or "").strip()
    digest = "\n".join(
        f"- {s['slice_id']} ({s['claimed_by']}): {s['result'][:140]}" + (f" [doc:{s['doc_session_id']}]" if s.get("doc_session_id") else "")
        for s in slices
    )
    return {
        "ok": True,
        "action": "submit",
        "ticket_id": tid,
        "slice": chosen,
        "slices_done": done_cnt,
        "slices_total": total_cnt,
        "fan_in_ready": fan_in_ready,
        "lead_agent": lead,
        "fan_in_digest": digest[:2200],
    }


def record_best_of_n_winner(ops_dir: Path, winner_agent: str) -> None:
    wl = str(winner_agent or "").strip().lower()
    if not wl:
        return
    with _ECOLOGY_LOCK:
        eco = _load_ecology_unlocked(ops_dir)
        mb = eco.setdefault("merit_bonuses", {}).setdefault(wl, {})
        mb["best_of_n_wins"] = int(mb.get("best_of_n_wins") or 0) + 1
        _save_json(_ecology_path(ops_dir), eco)
