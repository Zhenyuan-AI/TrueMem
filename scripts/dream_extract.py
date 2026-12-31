#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
MyLifeOS Stage 4A 确定性 Dream 证据抽取与门控引擎 (dream_extract.py)
纯 Python 3.12+ 标准库实现，零第三方依赖，零个人/业务/固定盘符硬编码。

物理隔离原则：
- 所有输出严格写入仓库根目录下的独立兄弟目录 ops_memory/（严禁写入 vault/，保障 M4 盲测 0% 剧透）。

对标 Anthropic Claude Code Auto-Dream 工程特性：
1. 双条件自动门控：检查 dream_state（距上次 Dream >= 24 小时 AND 新增会话数 >= 5，首次运行或 --force 自动放行）；
2. 跨进程文件锁：ops_memory/.dream.lock（原子 O_CREAT|O_EXCL 创建，超 2 小时自动回收僵尸锁，finally 释放）；
3. 高信噪比证据包 (ops_memory/evidence_pack.json)：
   - 6 大本地工具健康度矩阵（剔除 MemorySQL tool_call_args_only 分母污染）；
   - 高频工具报错聚类（带真实 session_id + 绝对日期 YYYY-MM-DD 溯源）；
   - 3 种正式 Skill-Drop 模式检测（Mode A 静默绕过 / Mode B 压缩后遗忘回退 / Mode C >=3次报错死循环）；
   - 规则真实命中统计（来自 rule_usage_log，支撑 HOT/WARM/COLD 晋升淘汰）；
4. 可选轻量 LLM API 语义草拟钩子（默认关闭 $0 成本，仅在显式传 --llm-endpoint 或配置环境变量时调用）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import pii_sanitizer as pii  # noqa: E402

DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DEFAULT_PC_AUDIT_JSON = REPO_ROOT / "knowledge" / "pc_audit" / "pc_audit_raw.json"
DEFAULT_OPS_MEMORY_DIR = REPO_ROOT / "ops_memory"

MIN_HOURS_BETWEEN_DREAMS = 24.0
MIN_NEW_SESSIONS = 5
STALE_LOCK_SECONDS = 7200

ERROR_NORM_RE = re.compile(r"\b(?:0x[0-9a-f]+|\d{4,}|[0-9a-f]{8}-[0-9a-f-]{12,})\b", re.IGNORECASE)
USER_CORRECTION_RE = re.compile(
    r"(不要再|别再|不能这样|不好用|太乱了|不要给我|严禁|必须|记住|以后都要|讨厌|不满意|跳动|别替我|不准|don't\s+ever|never\s+do|stop\s+doing|always\s+use|i\s+prefer)",
    re.IGNORECASE,
)
DECISION_PIVOT_RE = re.compile(
    r"(只保留|取消|拍板|确定就用|定下来|优先|专注|废止|不再做|改用|切换为|主屏|主版|decided\s+to|focus\s+only|drop\s+the|switch\s+to)",
    re.IGNORECASE,
)
XML_TAG_STRIP_RE = re.compile(r"<[^>]{1,60}>")


class DreamFileLock:
    """跨进程文件锁（防定时任务与手动触发并发踩踏）。"""

    def __init__(self, lock_path: Path, stale_seconds: int = STALE_LOCK_SECONDS) -> None:
        self.lock_path = lock_path
        self.stale_seconds = stale_seconds
        self.acquired = False

    def acquire(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    payload = json.dumps({"pid": os.getpid(), "created_at": dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})
                    os.write(fd, payload.encode("utf-8"))
                finally:
                    os.close(fd)
                self.acquired = True
                return True
            except FileExistsError:
                try:
                    age = time.time() - self.lock_path.stat().st_mtime
                    if age > self.stale_seconds:
                        self.lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                return False
        return False

    def release(self) -> None:
        if self.acquired:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            self.acquired = False

    def __enter__(self) -> "DreamFileLock":
        if not self.acquire():
            raise RuntimeError(f"Dream lock is already held: {self.lock_path}")
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.release()


def evaluate_dream_gate(
    store: astore.ArchiveStore,
    *,
    min_hours: float = MIN_HOURS_BETWEEN_DREAMS,
    min_new_sessions: int = MIN_NEW_SESSIONS,
    now_dt: dt.datetime | None = None,
    force: bool = False,
) -> dict[str, Any]:
    now = now_dt or dt.datetime.now()
    cur_sessions = int(store.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
    last_at_str = store.get_dream_state("last_dream_at", "")
    last_sess_str = store.get_dream_state("last_dream_session_count", "0")
    try:
        last_sess = int(last_sess_str)
    except ValueError:
        last_sess = 0

    new_sessions = max(0, cur_sessions - last_sess)
    if force:
        return {"should_run": True, "reason": "forced", "hours_elapsed": None, "new_sessions": new_sessions, "total_sessions": cur_sessions}
    if not last_at_str:
        return {"should_run": True, "reason": "initial_bootstrap", "hours_elapsed": None, "new_sessions": cur_sessions, "total_sessions": cur_sessions}

    try:
        last_dt = dt.datetime.fromisoformat(last_at_str)
        hours_elapsed = round((now - last_dt).total_seconds() / 3600.0, 2)
    except Exception:
        return {"should_run": True, "reason": "invalid_last_timestamp", "hours_elapsed": None, "new_sessions": new_sessions, "total_sessions": cur_sessions}

    should_run = (hours_elapsed >= min_hours) and (new_sessions >= min_new_sessions)
    reason = "gate_passed" if should_run else f"gate_skipped (hours={hours_elapsed}<{min_hours} or new_sessions={new_sessions}<{min_new_sessions})"
    return {
        "should_run": should_run,
        "reason": reason,
        "last_dream_at": last_at_str,
        "hours_elapsed": hours_elapsed,
        "new_sessions": new_sessions,
        "total_sessions": cur_sessions,
    }


def _normalize_error_sig(text: str) -> str:
    clean = re.sub(r"\s+", " ", pii.sanitize_text(text or "")).strip()
    clean = ERROR_NORM_RE.sub("<ID>", clean)
    return clean[:120]


def _load_installed_skills(pc_audit_json: Path) -> list[str]:
    if not pc_audit_json.exists():
        return []
    try:
        data = json.loads(pc_audit_json.read_text(encoding="utf-8"))
    except Exception:
        return []
    skills: set[str] = set()
    for slist in (data.get("software_and_skills", {}).get("skills_by_platform") or {}).values():
        for s in slist or []:
            if isinstance(s, str) and s.strip():
                skills.add(s.strip())
    return sorted(skills)


def load_explored_sessions(ops_memory_dir: Path | None) -> set[str]:
    """加载过往 Dream 已深度挖掘/引用过的 session_id 集合，防止重复做梦原地打转。"""
    if not ops_memory_dir:
        return set()
    explored: set[str] = set()
    exp_p = ops_memory_dir / "dream_explored.json"
    if exp_p.exists():
        try:
            data = json.loads(exp_p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, dict):
                for s in data.get("explored_session_ids") or []:
                    if isinstance(s, str) and s.strip():
                        explored.add(s.strip())
        except Exception:
            pass
    # 同时把当前 HOT_RULES.md 已引用的 session_id 视为已覆盖
    hot_p = ops_memory_dir / "HOT_RULES.md"
    if hot_p.exists():
        try:
            txt = hot_p.read_text(encoding="utf-8", errors="replace")
            for m in re.findall(r"\b((?:wb|ag|codex|dsh|oc|ds|msql_s|msql_mem|mdlong|gact|nlm|keep|aistudio|yt)_[A-Za-z0-9_\-]{3,40})\b", txt):
                explored.add(m)
        except Exception:
            pass
    return explored


def record_explored_sessions(ops_memory_dir: Path, new_sids: list[str]) -> int:
    """将本轮 Dream 采样与下钻核验过的 session_id 记入游标，下轮自动跳过换新一批。"""
    ops_memory_dir.mkdir(parents=True, exist_ok=True)
    cur = load_explored_sessions(ops_memory_dir)
    for s in new_sids:
        if isinstance(s, str) and s.strip():
            cur.add(s.strip())
    exp_p = ops_memory_dir / "dream_explored.json"
    payload = {
        "updated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "count": len(cur),
        "explored_session_ids": sorted(cur),
    }
    tmp = exp_p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(exp_p)
    return len(cur)


def extract_evidence_pack(
    store: astore.ArchiveStore,
    pc_audit_json: Path,
    *,
    window_days: int = 90,
    ops_memory_dir: Path | None = None,
    exclude_explored: bool = True,
) -> dict[str, Any]:
    today = dt.date.today()
    explored_sids = load_explored_sessions(ops_memory_dir) if exclude_explored else set()
    gate_info = evaluate_dream_gate(store)
    has_fresh_delta = int(gate_info.get("new_sessions") or 0) > 0 and len(explored_sids) > 0
    # 若距上次做梦有新增会话走增量模式；若无新增但用户手动点做梦，自动切「全历史跨平台深挖模式」跳过已读会话
    if not explored_sids:
        dream_mode = "initial_survey"
        mode_label = "全仓初勘模式（跨平台建立三轨记忆基线）"
        eff_window_days = max(window_days, 730)
    elif has_fresh_delta:
        dream_mode = "incremental_delta"
        mode_label = f"增量新忆模式（聚焦新增 {gate_info.get('new_sessions')} 条会话与最新转向）"
        eff_window_days = max(window_days, 90)
    else:
        dream_mode = "deep_excavation"
        mode_label = f"历史深挖模式（跳过已挖掘 {len(explored_sids)} 条会话，跨月跨工具挖掘新盲区）"
        eff_window_days = 730
    cutoff_date = (today - dt.timedelta(days=max(1, eff_window_days))).strftime("%Y-%m-%d")

    # 1. 各平台健康度矩阵（剔除 tool_call_args_only 分母污染）
    ide_rows = store.conn.execute(
        """
        SELECT s.source_bucket,
               COUNT(DISTINCT s.session_id) AS sessions,
               SUM(s.turn_count) AS turns,
               SUM(s.interrupted_count) AS interrupts,
               SUM(s.compaction_count) AS compactions,
               SUM(s.skill_read_count) AS skill_reads
        FROM sessions s
        WHERE s.is_external_upload = 0
        GROUP BY s.source_bucket
        ORDER BY sessions DESC
        """
    ).fetchall()

    trace_by_bucket: dict[str, dict[str, int]] = defaultdict(lambda: {"evaluable_calls": 0, "args_only_calls": 0, "errors": 0, "retries": 0})
    for r in store.conn.execute(
        """
        SELECT s.source_bucket, t.trace_kind, t.is_error, COUNT(*) AS cnt
        FROM agent_traces t
        JOIN sessions s ON s.session_id = t.session_id
        GROUP BY s.source_bucket, t.trace_kind, t.is_error
        """
    ):
        b = r["source_bucket"]
        tk = r["trace_kind"]
        cnt = int(r["cnt"])
        if tk == "tool_call_args_only":
            trace_by_bucket[b]["args_only_calls"] += cnt
        elif tk in ("tool_call", "skill_read"):
            trace_by_bucket[b]["evaluable_calls"] += cnt
        if tk == "llm_retry":
            trace_by_bucket[b]["retries"] += cnt
        if int(r["is_error"]) == 1:
            trace_by_bucket[b]["errors"] += cnt

    ide_health: list[dict[str, Any]] = []
    for r in ide_rows:
        b = r["source_bucket"]
        tb = trace_by_bucket[b]
        eval_calls = tb["evaluable_calls"]
        err_cnt = tb["errors"]
        err_rate = round((err_cnt / eval_calls) * 100.0, 2) if eval_calls > 0 else None
        ide_health.append(
            {
                "bucket": b,
                "sessions": int(r["sessions"]),
                "turns": int(r["turns"] or 0),
                "evaluable_tool_calls": eval_calls,
                "args_only_tool_calls_excluded": tb["args_only_calls"],
                "errors": err_cnt,
                "error_rate_pct": err_rate,
                "llm_retries": tb["retries"],
                "user_interrupts": int(r["interrupts"] or 0),
                "context_compactions": int(r["compactions"] or 0),
                "skill_reads": int(r["skill_reads"] or 0),
            }
        )

    # 2. 高频工具报错聚类（带真实 session_id + 绝对日期 YYYY-MM-DD 溯源）
    err_clusters: dict[tuple[str, str], dict[str, Any]] = {}
    for r in store.conn.execute(
        """
        SELECT t.session_id, t.tool_name, t.error_preview, s.date_str, s.source_bucket, s.title
        FROM agent_traces t
        JOIN sessions s ON s.session_id = t.session_id
        WHERE t.is_error = 1
        ORDER BY s.date_str DESC
        """
    ):
        sig = _normalize_error_sig(r["error_preview"] or r["tool_name"])
        key = (r["tool_name"] or "unknown", sig)
        if key not in err_clusters:
            err_clusters[key] = {
                "tool_name": key[0],
                "error_signature": sig,
                "count": 0,
                "buckets": set(),
                "dates": set(),
                "sample_sessions": [],
            }
        c = err_clusters[key]
        c["count"] += 1
        c["buckets"].add(r["source_bucket"])
        if r["date_str"] and r["date_str"] != "unknown":
            c["dates"].add(r["date_str"])
        if len(c["sample_sessions"]) < 5 and r["session_id"] not in {x["session_id"] for x in c["sample_sessions"]}:
            c["sample_sessions"].append(
                {
                    "session_id": r["session_id"],
                    "date": r["date_str"],
                    "bucket": r["source_bucket"],
                    "title": pii.sanitize_text(r["title"])[:70],
                }
            )

    top_errors = []
    for c in sorted(err_clusters.values(), key=lambda x: -x["count"])[:25]:
        ds = sorted(c["dates"])
        top_errors.append(
            {
                "tool_name": c["tool_name"],
                "error_signature": c["error_signature"],
                "count": c["count"],
                "buckets": sorted(c["buckets"]),
                "first_seen": ds[0] if ds else "unknown",
                "last_seen": ds[-1] if ds else "unknown",
                "sample_sessions": c["sample_sessions"],
            }
        )

    # 3. 3 种正式 Skill-Drop 模式检测
    # Mode A: 已安装技能 vs 实际 trace 命中对比
    installed_skills = _load_installed_skills(pc_audit_json)
    observed_skill_counts: Counter[str] = Counter()
    for r in store.conn.execute("SELECT skill_name, COUNT(*) AS cnt FROM agent_traces WHERE skill_name != '' GROUP BY skill_name"):
        observed_skill_counts[str(r["skill_name"]).strip()] = int(r["cnt"])
    observed_low = {k.lower() for k in observed_skill_counts}
    never_read_skills = [s for s in installed_skills if s.lower() not in observed_low]

    # Mode B: 发生 context_compaction 且伴随报错或用户中断的会话
    mode_b_sessions = [
        {
            "session_id": r["session_id"],
            "date": r["date_str"],
            "bucket": r["source_bucket"],
            "title": pii.sanitize_text(r["title"])[:72],
            "compactions": int(r["compaction_count"]),
            "errors": int(r["error_count"]),
            "interrupts": int(r["interrupted_count"]),
        }
        for r in store.conn.execute(
            """
            SELECT session_id, date_str, source_bucket, title, compaction_count, error_count, interrupted_count
            FROM sessions
            WHERE compaction_count > 0 AND (error_count > 0 OR interrupted_count > 0)
            ORDER BY compaction_count DESC, error_count DESC
            LIMIT 20
            """
        ).fetchall()
    ]

    # Mode C: 单会话同一工具 >=3 次报错死循环或高频中断
    mode_c_loops = [
        {
            "session_id": r["session_id"],
            "date": r["date_str"],
            "bucket": r["source_bucket"],
            "title": pii.sanitize_text(r["title"])[:72],
            "tool_name": r["tool_name"],
            "repeat_errors": int(r["cnt"]),
        }
        for r in store.conn.execute(
            """
            SELECT t.session_id, t.tool_name, COUNT(*) AS cnt, s.date_str, s.source_bucket, s.title
            FROM agent_traces t
            JOIN sessions s ON s.session_id = t.session_id
            WHERE t.is_error = 1
            GROUP BY t.session_id, t.tool_name
            HAVING COUNT(*) >= 3
            ORDER BY cnt DESC, s.date_str DESC
            LIMIT 25
            """
        ).fetchall()
    ]

    # 高中断会话（Codex interrupted / WorkBuddy resend-fork-notice）
    top_interrupted = [
        {
            "session_id": r["session_id"],
            "date": r["date_str"],
            "bucket": r["source_bucket"],
            "title": pii.sanitize_text(r["title"])[:72],
            "interrupts": int(r["interrupted_count"]),
            "errors": int(r["error_count"]),
            "turns": int(r["turn_count"]),
        }
        for r in store.conn.execute(
            """
            SELECT session_id, date_str, source_bucket, title, interrupted_count, error_count, turn_count
            FROM sessions
            WHERE interrupted_count > 0
            ORDER BY interrupted_count DESC, date_str DESC
            LIMIT 20
            """
        ).fetchall()
    ]

    # 4. 轨一（用户纠偏与偏好信号）与 轨二（决策拍板与演进信号）
    # 100% 通用语言信号抽取 + 跨平台均衡轮换 + 自动跳过已深挖会话，确保每次做梦挖出新东西
    user_corrections: list[dict[str, Any]] = []
    decision_pivots: list[dict[str, Any]] = []
    seen_corr_sids: Counter[str] = Counter()
    seen_dec_sids: Counter[str] = Counter()
    bucket_corr_cap: Counter[str] = Counter()
    bucket_dec_cap: Counter[str] = Counter()
    today_str = today.strftime("%Y-%m-%d")
    msg_rows = store.conn.execute(
        """
        WITH ranked AS (
            SELECT m.session_id, m.turn_no, substr(m.content, 1, 1200) AS content,
                   s.date_str, s.source_bucket, s.title,
                   CASE WHEN m.role = 'user' THEN 0 ELSE 1 END AS role_prio,
                   ROW_NUMBER() OVER (PARTITION BY m.session_id ORDER BY CASE WHEN m.role = 'user' THEN 0 ELSE 1 END, m.turn_no DESC) AS rn
            FROM messages m
            JOIN sessions s ON s.session_id = m.session_id
            WHERE s.is_external_upload = 0
              AND s.source_bucket != 'trash'
              AND m.role IN ('user', 'document')
              AND s.date_str >= ?
              AND s.date_str <= ?
              AND length(m.content) >= 14
        )
        SELECT session_id, turn_no, content, date_str, source_bucket, title
        FROM ranked
        WHERE rn <= 10
        ORDER BY role_prio ASC, date_str DESC, turn_no DESC
        LIMIT 8000
        """,
        (cutoff_date, today_str),
    ).fetchall()

    def _collect_signals(skip_set: set[str], per_bucket_limit: int) -> None:
        for mr in msg_rows:
            sid = str(mr["session_id"])
            if sid in skip_set:
                continue
            bkt = str(mr["source_bucket"] or "Unknown")
            raw_txt = XML_TAG_STRIP_RE.sub(" ", str(mr["content"] or ""))
            clean_txt = re.sub(r"\s+", " ", pii.sanitize_text(raw_txt)).strip()
            if len(clean_txt) < 14 or clean_txt.startswith(("{", "[", "http://", "https://", "```")):
                continue
            m_corr = USER_CORRECTION_RE.search(clean_txt)
            if (
                m_corr
                and len(user_corrections) < 18
                and seen_corr_sids[sid] < 1
                and bucket_corr_cap[bkt] < per_bucket_limit
            ):
                seen_corr_sids[sid] += 1
                bucket_corr_cap[bkt] += 1
                user_corrections.append(
                    {
                        "session_id": sid,
                        "turn_no": int(mr["turn_no"]),
                        "date": str(mr["date_str"]),
                        "bucket": bkt,
                        "signal": m_corr.group(0),
                        "snippet": clean_txt[:140],
                    }
                )
            m_dec = DECISION_PIVOT_RE.search(clean_txt)
            if (
                m_dec
                and len(decision_pivots) < 18
                and seen_dec_sids[sid] < 1
                and bucket_dec_cap[bkt] < per_bucket_limit
            ):
                seen_dec_sids[sid] += 1
                bucket_dec_cap[bkt] += 1
                decision_pivots.append(
                    {
                        "session_id": sid,
                        "turn_no": int(mr["turn_no"]),
                        "date": str(mr["date_str"]),
                        "bucket": bkt,
                        "signal": m_dec.group(0),
                        "snippet": clean_txt[:140],
                    }
                )
            if len(user_corrections) >= 18 and len(decision_pivots) >= 18:
                break

    # 第一轮：跨平台均衡采样（单平台上限 5 条）且严格跳过已挖掘会话
    _collect_signals(explored_sids, per_bucket_limit=5)
    # 若未挖掘会话偏少导致条数不足，放宽单平台上限再补一轮未挖掘会话
    if len(user_corrections) < 8 or len(decision_pivots) < 8:
        _collect_signals(explored_sids, per_bucket_limit=18)
    # 若全仓所有高信号会话均已挖掘殆尽，则回卷重启新一轮全局复查
    cycle_wrapped = False
    if len(user_corrections) < 4 and len(decision_pivots) < 4 and explored_sids:
        cycle_wrapped = True
        _collect_signals(set(), per_bucket_limit=6)

    sampled_sids = sorted({x["session_id"] for x in user_corrections} | {x["session_id"] for x in decision_pivots})
    sampled_buckets = Counter(x["bucket"] for x in (user_corrections + decision_pivots))
    sampled_dates = sorted({x["date"] for x in (user_corrections + decision_pivots) if x.get("date")})
    exploration_meta = {
        "dream_mode": dream_mode,
        "mode_label": mode_label,
        "previously_explored_count": len(explored_sids),
        "sampled_fresh_count": len(sampled_sids),
        "sampled_fresh_sessions": sampled_sids,
        "sampled_buckets": dict(sampled_buckets.most_common()),
        "date_span": f"{sampled_dates[0]} ~ {sampled_dates[-1]}" if sampled_dates else "",
        "cycle_wrapped": cycle_wrapped,
    }

    # 读取人类主权仲裁记录（已认可置顶 + 已驳回黑名单）
    arbitration_state: dict[str, Any] = {"approved": {}, "rejected": {}}
    if ops_memory_dir:
        arb_p = ops_memory_dir / "dream_arbitration.json"
        if arb_p.exists():
            try:
                loaded = json.loads(arb_p.read_text(encoding="utf-8", errors="replace"))
                if isinstance(loaded, dict):
                    arbitration_state = {
                        "approved": loaded.get("approved") or {},
                        "rejected": loaded.get("rejected") or {},
                    }
            except Exception:
                pass

    return {
        "generated_date": today.strftime("%Y-%m-%d"),
        "generated_at": dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S"),
        "window_start_date": cutoff_date,
        "exploration_meta": exploration_meta,
        "archive_stats": store.get_stats(),
        "ide_health": ide_health,
        "top_error_clusters": top_errors,
        "user_correction_signals": user_corrections,
        "decision_pivot_signals": decision_pivots,
        "arbitration_state": arbitration_state,
        "skill_drop_diagnostics": {
            "mode_a_installed_skill_count": len(installed_skills),
            "mode_a_observed_skill_counts": dict(observed_skill_counts.most_common(30)),
            "mode_a_never_observed_installed_sample": never_read_skills[:40],
            "mode_b_post_compaction_regressions": mode_b_sessions,
            "mode_c_repeated_error_loops": mode_c_loops,
        },
        "top_interrupted_sessions": top_interrupted,
        "rule_usage_7d": store.get_rule_usage_counts(days=7),
        "rule_usage_30d": store.get_rule_usage_counts(days=30),
    }


def optional_llm_draft(evidence: dict[str, Any], endpoint: str, api_key: str, model: str) -> str | None:
    """可选轻量 OpenAI-compatible LLM 钩子（默认禁用；仅用户显式配置时启用）。"""
    if not endpoint or not api_key:
        return None
    prompt = (
        "Summarize the top 5 operational lessons from this Dream evidence JSON into concise bullet rules. "
        "Each rule MUST have an ID [R-001].., cite exact session_id values from the JSON, and use ONLY absolute YYYY-MM-DD dates "
        "(NEVER relative words like yesterday/last week).\n\n"
        + json.dumps(
            {
                "generated_date": evidence["generated_date"],
                "ide_health": evidence["ide_health"],
                "top_error_clusters": evidence["top_error_clusters"][:8],
                "mode_b": evidence["skill_drop_diagnostics"]["mode_b_post_compaction_regressions"][:5],
                "mode_c": evidence["skill_drop_diagnostics"]["mode_c_repeated_error_loops"][:5],
            },
            ensure_ascii=False,
        )[:12000]
    )
    body = json.dumps(
        {
            "model": model or "gpt-4o-mini",
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        endpoint,
        data=body,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return str(data["choices"][0]["message"]["content"])
    except Exception:
        return None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MyLifeOS Stage 4A 确定性 Dream 证据抽取与自动门控引擎")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--pc-audit-json", type=Path, default=DEFAULT_PC_AUDIT_JSON)
    parser.add_argument("--ops-memory-dir", type=Path, default=DEFAULT_OPS_MEMORY_DIR)
    parser.add_argument("--window-days", type=int, default=90)
    parser.add_argument("--min-hours", type=float, default=MIN_HOURS_BETWEEN_DREAMS)
    parser.add_argument("--min-new-sessions", type=int, default=MIN_NEW_SESSIONS)
    parser.add_argument("--force", action="store_true", help="强制跳过 24h+5会话 门控立即抽取证据包")
    parser.add_argument("--llm-endpoint", type=str, default=os.environ.get("DREAM_LLM_ENDPOINT", ""), help="可选：轻量 LLM API 端点（默认空=$0）")
    parser.add_argument("--llm-model", type=str, default=os.environ.get("DREAM_LLM_MODEL", ""), help="可选：轻量 LLM 模型名")
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    args.ops_memory_dir.mkdir(parents=True, exist_ok=True)
    lock_path = args.ops_memory_dir / ".dream.lock"

    try:
        with DreamFileLock(lock_path):
            with astore.ArchiveStore(args.db_path, read_only=True) as store:
                gate = evaluate_dream_gate(
                    store,
                    min_hours=args.min_hours,
                    min_new_sessions=args.min_new_sessions,
                    force=args.force,
                )
                if not gate["should_run"]:
                    print(json.dumps({"status": "DREAM_GATE_SKIPPED", "gate": gate}, ensure_ascii=False, indent=2))
                    return 0

                evidence = extract_evidence_pack(
                    store,
                    args.pc_audit_json,
                    window_days=args.window_days,
                    ops_memory_dir=args.ops_memory_dir,
                )

            out_path = args.ops_memory_dir / "evidence_pack.json"
            out_path.write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            llm_draft_path = None
            api_key = os.environ.get("DREAM_LLM_API_KEY", "")
            if args.llm_endpoint and api_key:
                draft = optional_llm_draft(evidence, args.llm_endpoint, api_key, args.llm_model)
                if draft:
                    dp = args.ops_memory_dir / "llm_draft.md"
                    dp.write_text(pii.sanitize_text(draft) + "\n", encoding="utf-8")
                    llm_draft_path = str(dp)

            print(
                json.dumps(
                    {
                        "status": "DREAM_EXTRACT_OK",
                        "gate": gate,
                        "evidence_pack": str(out_path),
                        "llm_draft": llm_draft_path,
                        "summary": {
                            "ide_buckets": len(evidence["ide_health"]),
                            "top_error_clusters": len(evidence["top_error_clusters"]),
                            "mode_b_regressions": len(evidence["skill_drop_diagnostics"]["mode_b_post_compaction_regressions"]),
                            "mode_c_error_loops": len(evidence["skill_drop_diagnostics"]["mode_c_repeated_error_loops"]),
                            "top_interrupted": len(evidence["top_interrupted_sessions"]),
                        },
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
    except RuntimeError as exc:
        print(json.dumps({"status": "DREAM_LOCKED", "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
