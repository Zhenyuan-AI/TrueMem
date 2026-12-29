#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 云端母仓 24/7 自动复核官与任务板自洁引擎（零硬编码、零删数据、严守 L2 老板拍板红线）。
解决「没有老板或本地研发在线时，已交卷 review 单与历史旧版本单在任务大厅无限堆积」的根本痛点：
  Layer A（零 Token 确定性自洁，每次心跳毫秒级运行）：
    1. 历史旧版本实测单（版本 < 当前 VERSION）已交卷或被新版替代 → 自动归档结单 done；
    2. 明确标注「无副作用探针 / 无需老板处理」的历史压测探针单 → 自动归档结单 done（原数据原封保留）；
    3. 历史跨版本已沉淀的旧压测反馈单（如旧版审计/压测标签）→ 自动归档结单 done，保留当前版本新缺陷单。
  Layer B（云端 LLM 自动复核官，24/7 自主核验最新 review 交付）：
    - 读取工单目标/验收标准 + 交付回执 + 子仓文档摘要，由云端已配置大模型判定 approve / revise / escalate_boss；
    - 达标 → 自动盖章 done 结单；明显漏项 → 自动打回 open 返工（每单最多自动打回 1 次防死循环）；
    - 仅真正需老板拍板的 L2 事项才留入 needs_boss，让老板拍板区永远精简清爽。
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_bus as abus  # noqa: E402
import dream_agent as dagent  # noqa: E402
import mcp_http_server as mhttp  # noqa: E402
import version_info as vinfo  # noqa: E402
import workspace_fs as wfs  # noqa: E402

TZ_CST = dt.timezone(dt.timedelta(hours=8))
_VER_TAG_RE = re.compile(r"(?:#(?:TEST|AUDIT|V|BLITZ)[-_]?V?|\bv)(\d+)\.?(\d+)\.?(\d+)?", re.IGNORECASE)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)

# 明确属于无副作用测试探针的关键词（只用于自动结单归档，不删除任何记忆或文件）
_PROBE_NOOP_KW = ("无副作用探针", "无需老板处理", "压测探针", "测试探针", "仅压测探针")
_LEGACY_AUDIT_PREFIXES = ("#AUDIT-V", "#BLITZ-V")


def _now_cst() -> str:
    return dt.datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _parse_ver_tuple(ver_str: str) -> tuple[int, int, int]:
    nums = [int(x) for x in re.findall(r"\d+", str(ver_str or ""))]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def _extract_ticket_ver(t: dict[str, Any]) -> tuple[int, int, int] | None:
    """从 ticket_ref 或标题中识别版本号（如 #TEST-V650 -> (6,5,0), #V641-TEST -> (6,4,1)）。"""
    ref = str(t.get("ticket_ref") or "").upper()
    title = str(t.get("title") or "")
    for src in (ref, title):
        m_compact = re.search(r"V(\d)(\d)(\d)\b", src, re.IGNORECASE)
        if m_compact:
            return (int(m_compact.group(1)), int(m_compact.group(2)), int(m_compact.group(3)))
        m_dot = re.search(r"v(\d+)\.(\d+)(?:\.(\d+))?", src, re.IGNORECASE)
        if m_dot:
            return (int(m_dot.group(1)), int(m_dot.group(2)), int(m_dot.group(3) or 0))
    return None


def _is_protected_boss_decision(t: dict[str, Any], ops_dir: Path | None = None) -> bool:
    """识别真正需要空间主人拍板的业务/资金/方向决策单（不自动关闭）。"""
    ref = str(t.get("ticket_ref") or "").upper()
    title = str(t.get("title") or "")
    status_text = str(t.get("status_text") or "")
    blob = f"{title} {status_text}".lower()
    if any(k in blob for k in _PROBE_NOOP_KW):
        return False
    if str(t.get("state") or "").lower() == "needs_boss":
        return True
    if str(t.get("risk_tier") or "") == "L2_owner_decision":
        return True
    to_low = str(t.get("to") or "").strip().lower()
    if to_low in wfs.OWNER_ROLES or (ops_dir is not None and wfs.is_owner_agent(ops_dir, to_low)):
        return True
    if any(k in blob for k in ("待老板拍板", "请老板定夺", "待主人拍板")):
        return True
    if "#PLAN-" in ref:
        return True
    return False


def _read_doc_preview(db_path: Path, doc_session_id: str, max_chars: int = 1200) -> str:
    sid = str(doc_session_id or "").strip()
    if not sid or not db_path.exists():
        return ""
    try:
        import archive_store as astore
        con = astore.connect_ro_safe(db_path)
        try:
            rows = con.execute(
                "select content from messages where session_id = ? order by turn_no asc, id asc limit 3",
                (sid,),
            ).fetchall()
            txt = "\n".join(str(r[0] or "") for r in rows)
            return txt[:max_chars]
        finally:
            con.close()
    except Exception:
        return ""


_PROTECTED_DEV_KW = ("缺陷", "bug", "残留", "口径优化", "安全拦截", "老板交代", "需求")


def _is_protected_dev_ticket(t: dict[str, Any], ops_dir: Path | None = None) -> bool:
    """保护协调/工程席位名下的真实缺陷单、需求单与 #PR-MERGE 单，不作例行旧测试自动关闭。"""
    to_low = str(t.get("to") or "").strip().lower()
    title_low = str(t.get("title") or "").lower()
    ref_u = str(t.get("ticket_ref") or "").strip().upper()
    if ref_u.startswith("#PR-"):
        return True
    if any(k in title_low for k in _PROTECTED_DEV_KW):
        return True
    if to_low == "coordinator":
        return True
    if ops_dir is not None and not wfs.is_owner_agent(ops_dir, to_low) and wfs.is_coordinator_agent(ops_dir, to_low):
        # 远程 30m 轮询协调席收到的例行「升级核验」测试单不按工程缺陷单拦截，正常计入覆盖率与版本轮转
        is_routine_verify = ("升级核验" in title_low) and ref_u.startswith("#TEST-V")
        if not is_routine_verify:
            return True
    return False


def _is_superseded_test_run_ticket(t: dict[str, Any], *, is_older_ver: bool, ops_dir: Path | None = None) -> bool:
    """仅识别历史版本的例行复测/审计派发单（不含任何研发缺陷单）。"""
    if _is_protected_dev_ticket(t, ops_dir=ops_dir):
        return False
    ref_u = str(t.get("ticket_ref") or "").strip().upper()
    title = str(t.get("title") or "")
    if is_older_ver and any(ref_u.startswith(p) for p in _LEGACY_AUDIT_PREFIXES):
        return True
    if is_older_ver and (
        ref_u.startswith("#TEST-V")
        or ref_u.startswith("#V6")
        or "全员独立复测" in title
        or "升级核验" in title
        or "旧版实测" in title
    ):
        return True
    return False
def _close_ticket_in_list(
    it: dict[str, Any],
    *,
    by: str,
    note: str,
    now_s: str,
    target_state: str = "done",
) -> None:
    st_final = "superseded" if str(target_state or "").strip().lower() == "superseded" else "done"
    it["state"] = st_final
    it["updated_at"] = now_s
    it["updated_by"] = by
    old_res = str(it.get("result") or "").strip()
    it["result"] = f"{old_res} | {note}"[:800] if old_res else note[:800]
    hist = it.get("history") if isinstance(it.get("history"), list) else []
    hist.append({"ts": now_s, "by": by, "state": st_final, "note": note[:180]})
    it["history"] = hist[-20:]


def _ticket_has_real_submission(it: dict[str, Any]) -> bool:
    """判定工单是否已有 Bot 真实认领并提交过实测报告/证据（防误标未实测）。"""
    if str(it.get("doc_session_id") or "").strip():
        return True
    hist = it.get("history") if isinstance(it.get("history"), list) else []
    if any(isinstance(h, dict) and str(h.get("state") or "").strip().lower() == "review" for h in hist):
        return True
    return False


def _recently_auto_revised(it: dict[str, Any], *, now_ts: float, cooldown_minutes: float = 30.0) -> bool:
    """若刚被 cloud_llm_reviewer 打回补建议不足 cooldown_minutes 分钟，给予冷却不立即收口。"""
    if int(it.get("auto_revise_count") or 0) <= 0:
        return False
    if str(it.get("updated_by") or "").strip().lower() != "cloud_llm_reviewer":
        return False
    ref_ts = mhttp._parse_ticket_ts(str(it.get("updated_at") or ""))
    if ref_ts is None:
        return False
    return (now_ts - ref_ts) < (cooldown_minutes * 60.0)


def repair_mislabeled_superseded_tickets(ops_dir: Path) -> dict[str, Any]:
    """修复被误标为 superseded（未实测）但实际上已有 Bot 实测交卷证据（doc_session_id 或 review 历史）的工单。"""
    tpath = ops_dir / "tickets.json"
    if not tpath.exists():
        return {"ok": True, "repaired_count": 0, "repaired_ids": []}
    now_s = _now_cst()
    repaired: list[str] = []
    with mhttp._TICKET_LOCK:
        raw = json.loads(tpath.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return {"ok": True, "repaired_count": 0, "repaired_ids": []}
        changed = False
        for it in raw:
            if not isinstance(it, dict):
                continue
            if str(it.get("state") or "").strip().lower() != "superseded":
                continue
            if not _ticket_has_real_submission(it):
                continue
            it["state"] = "done"
            it["updated_at"] = now_s
            it["updated_by"] = "cloud_reviewer"
            res_old = str(it.get("result") or "")
            res_clean = res_old.replace(" | 已被新版 v6.5.8 复测替代（未实测·自动收口防堆积）", "").strip()
            note = "台账纠偏：该单已有真实实测交卷证据，由误标的 superseded 恢复归档为 done"
            it["result"] = f"{res_clean} | {note}"[:800] if res_clean else note
            hist = it.get("history") if isinstance(it.get("history"), list) else []
            hist.append({"ts": now_s, "by": "cloud_reviewer", "state": "done", "note": note[:180]})
            it["history"] = hist[-20:]
            repaired.append(str(it.get("id") or ""))
            changed = True
        if changed:
            mhttp._save_json_private(tpath, raw)
    return {"ok": True, "repaired_count": len(repaired), "repaired_ids": repaired}


def reclassify_untested_superseded_tickets(ops_dir: Path) -> dict[str, Any]:
    """将无任何 Bot 认领/交卷证据却被自动标为 done 的旧版复测单重分类为 superseded（已替代·未实测）。"""
    tpath = ops_dir / "tickets.json"
    if not tpath.exists():
        return {"ok": True, "reclassified_count": 0, "reclassified_ids": []}
    now_s = _now_cst()
    moved: list[str] = []
    with mhttp._TICKET_LOCK:
        raw = json.loads(tpath.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return {"ok": True, "reclassified_count": 0, "reclassified_ids": []}
        changed = False
        for it in raw:
            if not isinstance(it, dict):
                continue
            if str(it.get("state") or "").strip().lower() != "done":
                continue
            if str(it.get("doc_session_id") or "").strip() or str(it.get("evidence") or "").strip():
                continue
            res_s = str(it.get("result") or "")
            upd_by = str(it.get("updated_by") or "").strip().lower()
            if upd_by in ("cloud_reviewer", "boss") and ("复测替代" in res_s or "已被新版" in res_s or "替代，自动归档收口" in res_s):
                # 确认历史上未经过 Bot 提交 review
                hist = it.get("history") if isinstance(it.get("history"), list) else []
                had_bot_review = any(
                    isinstance(h, dict) and str(h.get("state") or "").lower() == "review"
                    for h in hist
                )
                if had_bot_review:
                    continue
                it["state"] = "superseded"
                it["updated_at"] = now_s
                it["updated_by"] = "cloud_reviewer"
                hist.append(
                    {
                        "ts": now_s,
                        "by": "cloud_reviewer",
                        "state": "superseded",
                        "note": "台账诚实化：无实测证据而被新版替代的旧复测单，由 done 重分类为 superseded",
                    }
                )
                it["history"] = hist[-20:]
                moved.append(str(it.get("id") or ""))
                changed = True
        if changed:
            mhttp._save_json_private(tpath, raw)
    return {"ok": True, "reclassified_count": len(moved), "reclassified_ids": moved}


def run_deterministic_hygiene(
    *,
    ops_dir: Path,
    current_version: str = "",
) -> dict[str, Any]:
    """
    Layer A：零 Token 确定性任务板自洁（绝不删任何记录）：
      - 已交卷有证据的旧版复测单 → 归档为 done（真测过）；
      - 未认领/无证据而被新版替代的旧版复测单 → 标为 superseded（已替代·未实测，绝不冒充 done！）。
    """
    tpath = ops_dir / "tickets.json"
    if not tpath.exists():
        return {"ok": True, "closed_count": 0, "superseded_count": 0, "closed_ids": []}
    cur_v = _parse_ver_tuple(current_version or vinfo.get_version())
    now_s = _now_cst()
    now_ts = time.time()

    with mhttp._TICKET_LOCK:
        raw = json.loads(tpath.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return {"ok": True, "closed_count": 0, "superseded_count": 0, "closed_ids": []}
        closed: list[dict[str, str]] = []
        superseded_targets: list[tuple[str, str]] = []
        changed = False

        for it in raw:
            if not isinstance(it, dict):
                continue
            st = str(it.get("state") or "").strip().lower()
            if st in ("done", "superseded"):
                continue
            tid = str(it.get("id") or "")
            to_low = str(it.get("to") or "").strip().lower()
            ref_u = str(it.get("ticket_ref") or "").strip().upper()
            title = str(it.get("title") or "")
            status_text = str(it.get("status_text") or "")
            blob_low = f"{title} {status_text} {it.get('goal') or ''}".lower()

            # 1) 明确标注无副作用的压测探针单（清理审批假探针、压测回执探针）→ 自动归档收口（原数据保留）
            if any(k in blob_low for k in _PROBE_NOOP_KW):
                _close_ticket_in_list(
                    it,
                    by="cloud_reviewer",
                    note="云端自动自洁：无副作用历史压测探针已归档收口（未删除任何数据）",
                    now_s=now_s,
                    target_state="done",
                )
                closed.append({"id": tid, "reason": "noop_probe", "state": "done"})
                changed = True
                continue

            if _is_protected_boss_decision(it, ops_dir=ops_dir) or _is_protected_dev_ticket(it, ops_dir=ops_dir):
                continue

            tk_ver = _extract_ticket_ver(it)
            is_older_ver = tk_ver is not None and tk_ver < cur_v

            # 2) 已交卷(review)且有真实证据的历史旧版本例行复测/审计单 → 自动归档结单 done（真测过）
            if st == "review":
                has_evidence = bool(str(it.get("doc_session_id") or "").strip() or len(str(it.get("result") or "").strip()) >= 12)
                if _is_superseded_test_run_ticket(it, is_older_ver=is_older_ver, ops_dir=ops_dir) and has_evidence:
                    ver_tag = f"v{tk_ver[0]}.{tk_ver[1]}.{tk_ver[2]}" if tk_ver else "历史"
                    _close_ticket_in_list(
                        it,
                        by="cloud_reviewer",
                        note=f"云端自动复核：{ver_tag} 例行复测交付已沉淀归档（当前 v{cur_v[0]}.{cur_v[1]}.{cur_v[2]}）",
                        now_s=now_s,
                        target_state="done",
                    )
                    closed.append({"id": tid, "reason": "older_version_review", "state": "done"})
                    changed = True
                    continue

            # 3) 已被新版本取代的旧版本例行复测单（排除协调/研发缺陷与 PR 单）：
            if st in ("open", "in_progress") and _is_superseded_test_run_ticket(it, is_older_ver=is_older_ver, ops_dir=ops_dir):
                if _recently_auto_revised(it, now_ts=now_ts, cooldown_minutes=30.0):
                    continue
                if _ticket_has_real_submission(it):
                    ver_tag = f"v{tk_ver[0]}.{tk_ver[1]}.{tk_ver[2]}" if tk_ver else "旧版"
                    _close_ticket_in_list(
                        it,
                        by="cloud_reviewer",
                        note=f"云端自动归档：{ver_tag} 复测已有实测交卷证据，随新版 v{cur_v[0]}.{cur_v[1]}.{cur_v[2]} 上线结单",
                        now_s=now_s,
                        target_state="done",
                    )
                    closed.append({"id": tid, "reason": "older_version_submitted", "state": "done"})
                else:
                    _close_ticket_in_list(
                        it,
                        by="cloud_reviewer",
                        note=f"已被新版 v{cur_v[0]}.{cur_v[1]}.{cur_v[2]} 复测替代（未实测·自动收口防堆积）",
                        now_s=now_s,
                        target_state="superseded",
                    )
                    closed.append({"id": tid, "reason": "superseded_old_test", "state": "superseded"})
                    if to_low and to_low not in ("all", "全体", "public"):
                        superseded_targets.append((to_low, tid))
                changed = True
                continue

        if changed:
            mhttp._save_json_private(tpath, raw)

    # 同步回执被 superseded 收口工单的旧总线触发，防止已替代旧单继续留在 pending_triggers
    for ag_t, tid_t in superseded_targets:
        try:
            abus.auto_ack_ticket_triggers(ops_dir, agent=ag_t, ticket_id=tid_t, note=f"工单 {tid_t} 已被新版替代(superseded)自动回执")
        except Exception:
            pass

    sup_cnt = sum(1 for c in closed if c.get("state") == "superseded")
    return {"ok": True, "closed_count": len(closed), "superseded_count": sup_cnt, "closed_ids": closed}


def _extract_json_obj(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    m = _JSON_FENCE_RE.search(raw)
    if m:
        raw = m.group(1).strip()
    i, j = raw.find("{"), raw.rfind("}")
    if i != -1 and j != -1 and j > i:
        raw = raw[i : j + 1]
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError("LLM reviewer response must be JSON object")
    return obj


def run_llm_ticket_review(
    *,
    ops_dir: Path,
    db_path: Path,
    llm_client: Any | None = None,
    max_per_run: int = 5,
    timeout_sec: int = 45,
) -> dict[str, Any]:
    """
    Layer B：云端大模型 24/7 自动复核官——自动核验团队提交的 review 交付单：
      - approve -> 自动盖章 done；
      - revise  -> 自动打回 open 并给中性补正建议（每单最多自动打回 1 次防死循环）；
      - escalate_boss -> 真正需老板拍板才转 needs_boss。
    """
    tpath = ops_dir / "tickets.json"
    if not tpath.exists():
        return {"ok": True, "reviewed": 0, "actions": []}

    with mhttp._TICKET_LOCK:
        raw = json.loads(tpath.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return {"ok": True, "reviewed": 0, "actions": []}
        candidates = [
            dict(it)
            for it in raw
            if isinstance(it, dict)
            and str(it.get("state") or "").strip().lower() == "review"
            and not _is_protected_boss_decision(it, ops_dir=ops_dir)
            and not _is_protected_dev_ticket(it, ops_dir=ops_dir)
        ]

    if not candidates:
        return {"ok": True, "reviewed": 0, "actions": [], "reason": "no_review_tickets"}

    client = llm_client
    if client is None:
        cfg = dagent.load_dream_config(ops_dir)
        if cfg.get("provider") != "ollama" and not cfg.get("api_key"):
            return {"ok": False, "reviewed": 0, "reason": "llm_not_configured"}
        cfg_fast = dict(cfg)
        cfg_fast["timeout_sec"] = min(int(cfg_fast.get("timeout_sec") or timeout_sec), timeout_sec)
        client = dagent.LLMClient(cfg_fast)

    sys_prompt = (
        "你是 TrueMem 云端母仓的「24/7 质量复核助手」（把关常规交付，不越权、不苛责）。\n"
        "请只输出严格合法的 JSON 对象：\n"
        '{"verdict": "approve|revise|escalate_boss", "summary": "不超过80字的客观复核评语", "revision_hint": "仅revise时填写具体缺漏"}\n'
        "判定标准：\n"
        "1. approve（优先）：已按目标与验收要求给出清晰成果、已归档文档或实测结果，且属常规安全范畴 → 直接结单 done；\n"
        "2. 客户端能力与研发职责边界护栏（必须严守）：部分 Bot 客户端工具受限（如无浏览器、无登录态、自定义 MCP 工具缓存尚未刷新导致新工具不可调）。"
        "同时，当工单属于版本核验/协作配方实测（#TEST-* / #COLLAB-* / QA 审计）且成员已完成其客户端可测项、如实判定服务端/前端研发缺口并单独立案反馈 coordinator 时，"
        "必须按成员实际可测范围判 approve，严禁把需要改服务端/前端代码的研发缺口（如 required_capability、事件钩子代码、save_playbook 后端支持、前端徽章）退回 revise 让执行成员去补！\n"
        "3. revise：仅当结果明显空白、敷衍了事或遗漏其力所能及的核心验收项时才打回补齐；\n"
        "4. escalate_boss：仅当交付结论明确涉及花钱、外部注册、真删除或重大业务方向需要老板亲自二选一时才选此项。"
    )

    actions: list[dict[str, Any]] = []
    toks_p = ops_dir / "agent_tokens.json"
    known_members = list(json.loads(toks_p.read_text(encoding="utf-8")).keys()) if toks_p.exists() else []

    for cand in candidates[: max(1, int(max_per_run))]:
        tid = str(cand.get("id") or "")
        doc_preview = _read_doc_preview(db_path, str(cand.get("doc_session_id") or ""))
        user_payload = {
            "ticket_id": tid,
            "to": cand.get("to"),
            "title": cand.get("title"),
            "goal": str(cand.get("goal") or "")[:600],
            "acceptance": str(cand.get("acceptance") or "")[:400],
            "result": str(cand.get("result") or "")[:600],
            "doc_session_id": cand.get("doc_session_id") or "",
            "doc_preview": doc_preview,
        }
        try:
            resp = client.chat_with_tools(
                sys_prompt,
                [{"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)}],
                [],
            )
            txt = resp.get("final_text") or resp.get("thought") or resp.get("content") or ""
            parsed = _extract_json_obj(txt)
            verdict = str(parsed.get("verdict") or "approve").strip().lower()
            if verdict not in ("approve", "revise", "escalate_boss"):
                verdict = "approve"
            summary = str(parsed.get("summary") or "云端模型自动复核通过").strip()[:160]
            rev_hint = str(parsed.get("revision_hint") or "").strip()[:200]
        except Exception as exc:
            # LLM 超时/限流时安全退出本轮，绝不阻塞后台守护线程
            actions.append({"id": tid, "verdict": "llm_error", "error": str(exc)[:120]})
            break

        now_s = _now_cst()
        notify_bot = ""
        notify_msg = ""
        with mhttp._TICKET_LOCK:
            items = json.loads(tpath.read_text(encoding="utf-8"))
            target = next((x for x in items if isinstance(x, dict) and str(x.get("id")) == tid), None)
            if not target or str(target.get("state") or "").lower() != "review":
                continue
            auto_rev_cnt = int(target.get("auto_revise_count") or 0)
            if verdict == "revise" and auto_rev_cnt >= 1:
                # 防止无限打回死循环：同一工单最多自动打回 1 次
                verdict = "approve"
                summary = f"已达自动复核次数上限，按现有交付归档收口（{summary[:80]}）"

            if verdict == "approve":
                _close_ticket_in_list(target, by="cloud_llm_reviewer", note=f"云端AI复核通过：{summary}", now_s=now_s)
            elif verdict == "revise":
                target["state"] = "open"
                target["auto_revise_count"] = auto_rev_cnt + 1
                target["updated_at"] = now_s
                target["updated_by"] = "cloud_llm_reviewer"
                note = f"云端AI复核建议补充：{rev_hint or summary}"
                hist = target.get("history") if isinstance(target.get("history"), list) else []
                hist.append({"ts": now_s, "by": "cloud_llm_reviewer", "state": "open", "note": note[:180]})
                target["history"] = hist[-20:]
                notify_bot = str(target.get("to") or "").strip()
                notify_msg = f"事项：工单 {tid} 复核补充建议。现状：{summary}。目标：{rev_hint or '补充交付证据'}。验收：补充后再次提交 review。"
            else:
                target["state"] = "needs_boss"
                target["updated_at"] = now_s
                target["updated_by"] = "cloud_llm_reviewer"
                note = f"云端AI复核转老板拍板：{summary}"
                hist = target.get("history") if isinstance(target.get("history"), list) else []
                hist.append({"ts": now_s, "by": "cloud_llm_reviewer", "state": "needs_boss", "note": note[:180]})
                target["history"] = hist[-20:]
            mhttp._save_json_private(tpath, items)

        if notify_bot and notify_bot.lower() not in ("all", "boss", "master"):
            try:
                abus.send_bus_event(
                    ops_dir,
                    sender="cloud_llm_reviewer",
                    to=[notify_bot],
                    intent="request",
                    topic=f"工单 {tid} 复核补充建议",
                    message=notify_msg,
                    known_members=known_members,
                )
            except Exception:
                pass
        actions.append({"id": tid, "verdict": verdict, "summary": summary})

    return {"ok": True, "reviewed": len(actions), "actions": actions}


def run_autonomous_board_cycle(
    *,
    ops_dir: Path,
    db_path: Path,
    current_version: str = "",
    llm_client: Any | None = None,
    run_llm: bool = True,
    max_llm_reviews: int = 5,
) -> dict[str, Any]:
    """一键运行完整云端任务板自洁 + AI 复核闭环（先零 Token 清旧账，再由云端模型复核新交付）。"""
    hyg = run_deterministic_hygiene(ops_dir=ops_dir, current_version=current_version)
    llm_res: dict[str, Any] = {"ok": True, "reviewed": 0, "actions": [], "skipped": not run_llm}
    if run_llm:
        llm_res = run_llm_ticket_review(ops_dir=ops_dir, db_path=db_path, llm_client=llm_client, max_per_run=max_llm_reviews)
    # Count crisp post-clean summary
    tpath = ops_dir / "tickets.json"
    summary = {"needs_boss": 0, "review": 0, "open_in_progress": 0, "done": 0, "superseded": 0}
    if tpath.exists():
        try:
            for it in json.loads(tpath.read_text(encoding="utf-8")):
                if not isinstance(it, dict):
                    continue
                st = str(it.get("state") or "").lower()
                if st in ("needs_boss", "blocked") or (str(it.get("to") or "").lower() in ("boss", "master") and st == "open"):
                    summary["needs_boss"] += 1
                elif st == "review":
                    summary["review"] += 1
                elif st in ("open", "in_progress"):
                    summary["open_in_progress"] += 1
                elif st == "done":
                    summary["done"] += 1
                elif st == "superseded":
                    summary["superseded"] += 1
        except Exception:
            pass
    return {"ok": True, "hygiene": hyg, "llm_review": llm_res, "board_after": summary}
