#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
TrueMem · 真忆母仓 本地可视化圣殿控制台 (truemem_ui.py — V2.3 Amber Sanctuary)
纯 Python 3.12+ 标准库实现（http.server + sqlite3），100% 离线零外部 CDN 依赖，
零自然人姓名/本机用户名/业务词/固定盘符硬编码。

美学与交互架构（融合 Stitch「未来东方·琥珀珍宝馆」全套 4 境 + 精雕「光阴年轮」）：
1. 琥珀珍宝馆主馆：60%+ 暖宣纸留白 (#F7F5F0)、呼吸绿同步点、Spotlight 秒搜胶囊、5 颗鹅卵石筛选、
   3 列磨砂水彩玻璃砖百子柜（暖琥珀/雾青蓝/淡雾紫/朱砂自省点）+ 悬浮瓷白 3 秒速览卡；
2. 100% 原始对话实录：沉浸式瓷白单栏纵览（border-l-2 极简排布）+ 工具/报错轨迹切换 + Obsidian 直跳；
3. Dream 自省体检与仲裁：隔离区 ops_memory/ 热规则双栏玻璃砖（每条直跳案发现场原话）+ 6 工具健康脉冲；
4. 外引真迹入柜 & 多端母仓接入：淡紫外引隔离 + 本地笔记快捷封存至 99_用户手写笔记/ + 4 大 IDE 一键复制配置；
5. 光阴年轮：同源宣纸美学的精密 SVG 同心圆表盘 + 朱砂指针，滚轮/滑轨拨动 2025–2026 真实记忆年轮。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import webbrowser
import zipfile
from collections import Counter
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
from core.env_loader import load_dotenv_if_present; load_dotenv_if_present(REPO_ROOT)  # noqa: E402
import agent_bus as abus  # noqa: E402
import archive_store as astore  # noqa: E402
import cloud_sync as csync  # noqa: E402
import dream_agent as dagent  # noqa: E402
import mcp_http_server as mhttp_mod  # noqa: E402
import org_ecology as oeco  # noqa: E402
import pii_sanitizer as pii  # noqa: E402
import pr_pipeline as prp  # noqa: E402
import proactive_engine as peng  # noqa: E402
import universal_connectors as uconn  # noqa: E402
import vault_crypto as vcrypto  # noqa: E402
import version_info as vinfo  # noqa: E402
import workspace_fs as wfs  # noqa: E402

DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DEFAULT_VAULT_DIR = REPO_ROOT / "vault"
DEFAULT_OPS_MEMORY_DIR = REPO_ROOT / "ops_memory"
DEFAULT_WORKSPACES_DIR = REPO_ROOT / "workspaces"
DEFAULT_PC_AUDIT_JSON = REPO_ROOT / "knowledge" / "pc_audit" / "pc_audit_raw.json"
DEFAULT_REGISTRY_JSON = REPO_ROOT / "knowledge" / "topic_cluster_registry.json"
DEFAULT_PORTABLE_MCP_JSON = REPO_ROOT / "output" / "portable_mcp_configs.json"

from apps.gateway.ui_templates import (  # noqa: E402
    BOILERPLATE_NOISE_RE,
    BRACKET_PREFIX_RE,
    LOGIN_PAGE,
    MD_INLINE_RE,
    SAFE_NOTE_NAME_RE,
    SCENE_PREFIX_RE,
    TOPIC_FRONTMATTER_RE,
    UUID_TITLE_RE,
    XML_WRAP_RE,
    build_three_bullets,
    classify_specimen,
    clean_display_title,
    clean_prose_text,
    format_dot_date,
    is_uuid_like,
)


class TrueMemBackend:
    """只读无损库聚合 + 受控增量刷新 + 99_用户手写笔记安全落盘后端。"""

    def __init__(
        self,
        *,
        db_path: Path = DEFAULT_DB_PATH,
        vault_dir: Path = DEFAULT_VAULT_DIR,
        ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR,
        pc_audit_json: Path = DEFAULT_PC_AUDIT_JSON,
        registry_json: Path = DEFAULT_REGISTRY_JSON,
        portable_mcp_json: Path = DEFAULT_PORTABLE_MCP_JSON,
        inbox_dir: Path = uconn.DEFAULT_INBOX_DIR,
        custom_dirs_file: Path = uconn.DEFAULT_CUSTOM_DIRS_FILE,
        workspaces_dir: Path = DEFAULT_WORKSPACES_DIR,
    ) -> None:
        self.db_path = Path(db_path)
        self.vault_dir = Path(vault_dir)
        self.ops_memory_dir = Path(ops_memory_dir)
        self.workspaces_dir = Path(workspaces_dir)
        self.pc_audit_json = Path(pc_audit_json)
        self.registry_json = Path(registry_json)
        self.portable_mcp_json = Path(portable_mcp_json)
        self.inbox_dir = Path(inbox_dir)
        self.custom_dirs_file = Path(custom_dirs_file)
        self._refresh_lock = threading.Lock()
        self._topic_cache_lock = threading.Lock()
        self._dream_lock = threading.Lock()
        self._proactive_lock = threading.Lock()
        self._proactive_live: dict[str, Any] = {
            "running": False,
            "driver_id": "",
            "message": "",
            "started_at": 0.0,
            "elapsed_sec": 0.0,
            "cards_created": 0,
            "error": "",
        }
        self._scan_lock = threading.Lock()
        self._scan_live: dict[str, Any] = {
            "running": False,
            "phase": "idle",
            "message": "",
            "started_at": 0.0,
            "elapsed_sec": 0.0,
            "new_sessions": 0,
            "total_sessions": 0,
            "error": "",
        }
        self._dream_live: dict[str, Any] = {
            "running": False,
            "status": "idle",
            "steps": [],
            "error": "",
            "committed": False,
            "cards_created": 0,
            "usage": {"prompt_tokens": 0, "completion_tokens": 0},
            "elapsed_sec": 0,
        }
        self._sid_to_topic: dict[str, str] = {}
        self._sid_to_relpath: dict[str, str] = {}
        self._topic_counts: list[dict[str, Any]] = []
        self._cache_mtime: float = -1.0

    def _open_ro(self) -> astore.ArchiveStore:
        return astore.ArchiveStore(self.db_path, read_only=True)

    def _ensure_vault_index(self) -> None:
        with self._topic_cache_lock:
            cur_mtime = self.db_path.stat().st_mtime if self.db_path.exists() else 0.0
            if self._cache_mtime == cur_mtime and self._sid_to_relpath:
                return
            sid_rel: dict[str, str] = {}
            sid_topic: dict[str, str] = {}
            t_counter: Counter[str] = Counter()

            if self.db_path.exists():
                with self._open_ro() as st:
                    for row in st.conn.execute("SELECT node_key, rel_path FROM vault_nodes"):
                        nk = str(row["node_key"])
                        rp = str(row["rel_path"])
                        if nk.startswith("dialogue::"):
                            sid_rel[nk[len("dialogue::") :]] = rp
                        elif nk.startswith("external::"):
                            sid_rel[nk[len("external::") :]] = rp

            for sid, rp in sid_rel.items():
                fp = self.vault_dir / rp
                if not fp.exists():
                    continue
                try:
                    with fp.open("r", encoding="utf-8", errors="replace") as fh:
                        head = fh.read(650)
                    m_t = TOPIC_FRONTMATTER_RE.search(head)
                    if m_t:
                        tp = m_t.group(1)
                        sid_topic[sid] = tp
                        t_counter[tp] += 1
                except OSError:
                    continue

            self._sid_to_relpath = sid_rel
            self._sid_to_topic = sid_topic
            self._topic_counts = [{"topic": k, "count": v} for k, v in t_counter.most_common()]
            self._cache_mtime = cur_mtime

    def get_overview(self) -> dict[str, Any]:
        self._ensure_vault_index()
        eps = dagent.list_dream_episodes(self.ops_memory_dir, limit=50)
        unread_eps = sum(1 for e in eps if e.get("status") == "unread")
        pcards = peng.load_handoff_cards(self.ops_memory_dir, auto_expire=True)
        pending_cards = sum(1 for c in pcards if c.get("status") == "pending")
        task_dash_sum = self._compute_task_attention_count()
        if not self.db_path.exists():
            return {
                "product": "TrueMem · 真忆母仓",
                "runtime": vinfo.get_runtime_meta(),
                "cold_start": True,
                "stats": {"sessions": 0, "messages": 0, "agent_traces": 0},
                "native_sessions": 0,
                "external_sessions": 0,
                "error_sessions": 0,
                "buckets": [],
                "topics": [],
                "months": [],
                "unread_dream_episodes": unread_eps,
                "total_dream_episodes": len(eps),
                "pending_proactive_cards": pending_cards,
                "task_attention_count": task_dash_sum,
                "vault_dir": pii.sanitize_text(str(self.vault_dir.resolve()), redact_pii=False),
            }
        with self._open_ro() as st:
            stats = st.get_stats()
            native_cnt = int(st.conn.execute("SELECT COUNT(*) FROM sessions WHERE is_external_upload = 0").fetchone()[0])
            ext_cnt = int(st.conn.execute("SELECT COUNT(*) FROM sessions WHERE is_external_upload = 1").fetchone()[0])
            err_sess_cnt = int(st.conn.execute("SELECT COUNT(*) FROM sessions WHERE error_count > 0 OR interrupted_count > 0").fetchone()[0])
            toks = self._ops_json("agent_tokens.json", {})
            toks_low = {str(k).strip().lower(): str(k).strip() for k in toks.keys()} if isinstance(toks, dict) else {}
            raw_buckets = st.conn.execute(
                "SELECT source_platform, COUNT(*) AS cnt, MAX(is_external_upload) AS ext_flag "
                "FROM sessions WHERE COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash') "
                "GROUP BY source_platform ORDER BY cnt DESC, source_platform ASC"
            ).fetchall()
            bucket_by_low: dict[str, dict[str, Any]] = {}
            for r in raw_buckets:
                raw_name = str(r["source_platform"] or "").strip() or "unknown"
                low = raw_name.lower()
                canon = toks_low.get(low, raw_name)
                cur = bucket_by_low.get(low)
                if cur is None:
                    bucket_by_low[low] = {"bucket": canon, "count": int(r["cnt"]), "external": bool(r["ext_flag"])}
                else:
                    cur["count"] += int(r["cnt"])
                    cur["external"] = bool(cur["external"] or r["ext_flag"])
                    if canon == low:
                        cur["bucket"] = canon
            # 确保每一个已接入的 Bot（哪怕 0 条记忆）都拥有自己独立的年轮空间
            if isinstance(toks, dict):
                for raw_bot in sorted(toks.keys(), key=lambda x: x.lower()):
                    bname = str(raw_bot).strip()
                    low = bname.lower()
                    if bname and low not in bucket_by_low:
                        bucket_by_low[low] = {"bucket": bname, "count": 0, "external": False}
            buckets = sorted(bucket_by_low.values(), key=lambda x: (-x["count"], x["bucket"].lower()))
            months = [
                {"month": r["ym"], "count": int(r["cnt"])}
                for r in st.conn.execute(
                    """
                    SELECT CASE WHEN length(date_str) >= 7 AND substr(date_str, 5, 1) = '-' THEN substr(date_str, 1, 7) ELSE 'unknown' END AS ym,
                           COUNT(*) AS cnt
                    FROM sessions GROUP BY ym ORDER BY ym DESC
                    """
                ).fetchall()
            ]
        return {
            "product": "TrueMem · 真忆母仓",
            "runtime": vinfo.get_runtime_meta(),
            "cold_start": int(stats.get("sessions", 0)) == 0,
            "stats": stats,
            "native_sessions": native_cnt,
            "external_sessions": ext_cnt,
            "error_sessions": err_sess_cnt,
            "buckets": buckets,
            "topics": self._topic_counts,
            "months": months,
            "unread_dream_episodes": unread_eps,
            "total_dream_episodes": len(eps),
            "pending_proactive_cards": pending_cards,
            "task_attention_count": task_dash_sum,
            "vault_dir": pii.sanitize_text(str(self.vault_dir.resolve()), redact_pii=False),
        }

    def list_snapshots(
        self,
        *,
        category: str = "",
        bucket: str = "",
        topic: str = "",
        month: str = "",
        external: str = "",
        has_errors: bool = False,
        sort: str = "date_desc",
        page: int = 1,
        page_size: int = 6,
    ) -> dict[str, Any]:
        self._ensure_vault_index()
        page = max(1, int(page))
        page_size = max(3, min(int(page_size), 48))
        if not self.db_path.exists():
            return {"total": 0, "page": page, "page_size": page_size, "total_pages": 1, "items": []}

        where: list[str] = ["COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash')"]
        params: list[Any] = []
        if bucket:
            where.append("(source_platform = ? OR source_bucket = ?)")
            params.extend([bucket, bucket])
        if month:
            if month == "unknown":
                where.append("(date_str = 'unknown' OR date_str = '')")
            else:
                where.append("substr(date_str, 1, 7) = ?")
                params.append(month)
        if external == "true" or category == "external":
            where.append("is_external_upload = 1")
        elif external == "false" or category in ("native", "inspiration"):
            where.append("is_external_upload = 0")
        if has_errors or category == "reflection":
            where.append("(error_count > 0 OR interrupted_count > 0)")

        order_map = {
            "date_desc": "CASE WHEN date_str GLOB '[0-9][0-9][0-9][0-9]-*' THEN date_str ELSE '0000-00-00' END DESC, weight DESC, turn_count DESC",
            "turns_desc": "turn_count DESC, date_str DESC",
            "errors_desc": "error_count DESC, interrupted_count DESC, date_str DESC",
        }
        order_sql = order_map.get(sort, order_map["date_desc"])

        with self._open_ro() as st:
            rows = st.conn.execute(
                f"""
                SELECT session_id, source_platform, source_bucket, date_str, title, is_external_upload,
                       turn_count, tool_call_count, error_count, skill_read_count, interrupted_count,
                       compaction_count, summary, weight
                FROM sessions
                WHERE {' AND '.join(where)}
                ORDER BY {order_sql}
                """,
                params,
            ).fetchall()

        filtered: list[dict[str, Any]] = []
        for r in rows:
            sid = r["session_id"]
            cat, wash = classify_specimen(r)
            if category == "inspiration" and cat != "inspiration":
                continue
            if category == "native" and cat not in ("native", "inspiration"):
                continue
            tp = self._sid_to_topic.get(sid, "外部收藏" if r["is_external_upload"] else "独立记忆")
            if topic and tp != topic:
                continue
            rp = self._sid_to_relpath.get(sid, "")
            abs_vf = str((self.vault_dir / rp).resolve()) if rp else ""
            turns = int(r["turn_count"] or 0)
            tc = int(r["tool_call_count"] or 0)
            ec = int(r["error_count"] or 0)
            filtered.append(
                {
                    "session_id": sid,
                    "title": r["title"],
                    "clean_title": clean_display_title(r["title"], max_len=24, fallback_text=r["summary"]),
                    "source_platform": r["source_platform"],
                    "source_bucket": r["source_bucket"],
                    "date_str": r["date_str"],
                    "display_date": format_dot_date(r["date_str"]),
                    "is_external_upload": bool(r["is_external_upload"]),
                    "category": cat,
                    "wash": wash,
                    "turn_count": turns,
                    "tool_call_count": tc,
                    "error_count": ec,
                    "interrupted_count": int(r["interrupted_count"] or 0),
                    "summary": r["summary"],
                    "bullets": build_three_bullets(
                        r["summary"],
                        turns=turns,
                        tool_calls=tc,
                        errors=ec,
                        is_external=bool(r["is_external_upload"]),
                        platform=r["source_platform"],
                    ),
                    "topic_cluster": tp,
                    "obsidian_uri": f"obsidian://open?path={urllib.parse.quote(abs_vf)}" if abs_vf else "",
                }
            )

        total = len(filtered)
        start = (page - 1) * page_size
        return {
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": max(1, (total + page_size - 1) // page_size),
            "items": filtered[start : start + page_size],
        }

    def get_timeline_rings(self, *, bucket: str = "", include_external: bool = False) -> dict[str, Any]:
        """为光阴年轮 V2 生成全量有日期记忆刻度（2,000+ 真实刻）、月度密度光弧与逐月深潜坐标。"""
        self._ensure_vault_index()
        if not self.db_path.exists():
            return {"origin": "----.--", "present": "----.--", "total_months": 0, "total_items": 0, "moments": [], "all_items": [], "month_arcs": []}

        max_valid_date = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d")
        now_cst_hm = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%H:%M")
        where = [
            "date_str GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'",
            "date_str <= ?",
            "COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash')",
        ]
        params: list[Any] = [max_valid_date]
        if not include_external:
            where.append("is_external_upload = 0")
        if bucket:
            where.append("(LOWER(TRIM(source_platform)) = LOWER(?) OR LOWER(TRIM(source_bucket)) = LOWER(?))")
            params.extend([bucket, bucket])

        with self._open_ro() as st:
            rows = st.conn.execute(
                f"""
                SELECT s.session_id, s.source_platform, s.source_bucket, s.date_str, s.title,
                       s.turn_count, s.tool_call_count, s.error_count, s.interrupted_count,
                       s.summary, s.weight, s.is_external_upload,
                       (SELECT m.ts FROM messages m WHERE m.session_id = s.session_id ORDER BY m.turn_no ASC, m.id ASC LIMIT 1) AS first_ts
                FROM sessions s
                WHERE {' AND '.join(where)}
                ORDER BY s.date_str ASC, first_ts ASC, s.weight DESC, s.turn_count DESC
                """,
                params,
            ).fetchall()

        if not rows:
            return {"origin": "----.--", "present": "----.--", "total_months": 0, "total_items": 0, "moments": [], "all_items": [], "month_arcs": []}

        by_month: dict[str, list[Any]] = {}
        for r in rows:
            by_month.setdefault(r["date_str"][:7], []).append(r)

        months_sorted = sorted(by_month.keys())
        total_m = len(months_sorted)
        total_all = len(rows)
        max_m_cnt = max(len(v) for v in by_month.values())

        # 1. 全量连续刻度（每条真实记忆都是表盘上可拨动的刻度，彻底打破仅 23 条上限）
        all_items: list[dict[str, Any]] = []
        for idx, r in enumerate(rows):
            cat, wash = classify_specimen(r)
            angle = round(-150.0 + (300.0 * idx / max(1, total_all - 1)), 2) if total_all > 1 else 0.0
            try:
                day_num = max(1, min(31, int(r["date_str"][8:10])))
            except Exception:
                day_num = 15
            day_angle = round(-150.0 + (300.0 * (day_num - 1) / 30.0), 1)
            bullets = build_three_bullets(
                r["summary"],
                turns=int(r["turn_count"] or 0),
                tool_calls=int(r["tool_call_count"] or 0),
                errors=int(r["error_count"] or 0),
                is_external=bool(r["is_external_upload"]),
                platform=r["source_platform"],
            )
            raw_fts = str(r["first_ts"] or "")
            hm_match = re.search(r"(\d{2}:\d{2})", raw_fts) if raw_fts.startswith(str(r["date_str"] or "")) else None
            time_hm = hm_match.group(1) if hm_match else ""
            if r["date_str"] == max_valid_date and time_hm and time_hm > now_cst_hm:
                time_hm = ""
            date_disp = format_dot_date(r["date_str"]) + (f" {time_hm}" if time_hm else "")
            all_items.append(
                {
                    "index": idx,
                    "session_id": r["session_id"],
                    "date": date_disp,
                    "time_hm": time_hm,
                    "month": r["date_str"][:7],
                    "day": day_num,
                    "angle": angle,
                    "day_angle": day_angle,
                    "bucket": r["source_platform"],
                    "source": str(r["source_platform"] or r["source_bucket"]).upper(),
                    "turns": int(r["turn_count"] or 0),
                    "errors": int(r["error_count"] or 0),
                    "wash": wash,
                    "cat": cat,
                    "quote": clean_display_title(r["title"], max_len=28, fallback_text=r["summary"]),
                    "essence": bullets[0],
                    "topic": self._sid_to_topic.get(r["session_id"], "独立记忆"),
                }
            )

        # 2. 月度密度光弧 + 代表瞬间（供月度宏观跃迁与表盘密度弧绘制）
        month_arcs: list[dict[str, Any]] = []
        moments: list[dict[str, Any]] = []
        month_item_indices: dict[str, list[int]] = {}
        for it in all_items:
            month_item_indices.setdefault(it["month"], []).append(it["index"])

        for m_idx, ym in enumerate(months_sorted):
            idxs = month_item_indices[ym]
            grp = by_month[ym]
            start_a = all_items[idxs[0]]["angle"]
            end_a = all_items[idxs[-1]]["angle"]
            mid_a = round((start_a + end_a) / 2.0, 2)
            density = round(len(grp) / max(1, max_m_cnt), 3)
            month_arcs.append(
                {
                    "month": ym,
                    "label": ym.replace("-", "."),
                    "count": len(grp),
                    "density": density,
                    "start_angle": start_a,
                    "end_angle": end_a,
                    "mid_angle": mid_a,
                    "first_index": idxs[0],
                    "last_index": idxs[-1],
                }
            )
            best = sorted(
                grp,
                key=lambda x: (
                    0 if "Subagent" not in str(x["source_platform"]) and "子代理" not in str(x["title"]) else 1,
                    -float(x["weight"] or 1.0),
                    -int(x["turn_count"] or 0),
                ),
            )[0]
            best_item = next(it for it in all_items if it["session_id"] == best["session_id"])
            moments.append({**best_item, "month_sessions": len(grp)})

        return {
            "origin": months_sorted[0].replace("-", "."),
            "present": months_sorted[-1].replace("-", "."),
            "total_months": total_m,
            "total_items": total_all,
            "month_arcs": month_arcs,
            "moments": moments,
            "all_items": all_items,
        }

    def search_verbatim(
        self,
        query: str,
        *,
        bucket: str = "",
        exclude_external: bool = False,
        limit: int = 24,
        dedup: bool = True,
    ) -> dict[str, Any]:
        """全库净屏去重检索引擎：扩大召回 -> 按会话合并多轮命中 -> 折叠重复注入上下文 -> 输出星轨全量 session_id。"""
        self._ensure_vault_index()
        q = (query or "").strip()
        if not q or not self.db_path.exists():
            return {
                "query": "",
                "count": 0,
                "raw_hit_count": 0,
                "folded_count": 0,
                "matched_session_ids": [],
                "tool_breakdown": [],
                "hits": [],
            }
        if not re.search(r"[0-9A-Za-z\u4e00-\u9fff]", q):
            return {
                "query": q,
                "count": 0,
                "raw_hit_count": 0,
                "folded_count": 0,
                "matched_session_ids": [],
                "tool_breakdown": [],
                "hits": [],
                "notice": "检索词不含有效文字或数字，请至少输入 1 个中文、字母或数字",
            }
        safe_limit = max(1, min(int(limit), 50))
        raw_limit = min(max(safe_limit * 10, 160), 280) if dedup else safe_limit

        with self._open_ro() as st:
            raw_hits = st.search_verbatim(
                q,
                platform=bucket or None,
                exclude_external=exclude_external,
                limit=raw_limit,
                snippet_chars=260,
            )
            # 补充标题/摘要直接命中的会话（转义 SQL LIKE 通配符并排除 relay/ticket/trash）
            esc_q = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like_pat = f"%{esc_q}%"
            extra_where = [
                "(title LIKE ? ESCAPE '\\' OR summary LIKE ? ESCAPE '\\')",
                "coalesce(source_bucket, '') NOT IN ('relay', 'ticket', 'trash')",
            ]
            extra_params: list[Any] = [like_pat, like_pat]
            if bucket:
                extra_where.append("source_bucket = ?")
                extra_params.append(bucket)
            if exclude_external:
                extra_where.append("is_external_upload = 0")
            title_rows = st.conn.execute(
                f"""
                SELECT session_id, title, date_str, source_platform, source_bucket,
                       is_external_upload, summary, turn_count
                FROM sessions
                WHERE {' AND '.join(extra_where)}
                ORDER BY date_str DESC, turn_count DESC
                LIMIT 60
                """,
                extra_params,
            ).fetchall()

        raw_hit_count = len(raw_hits)

        def _snippet_fp(text: str) -> str:
            norm = re.sub(r"[\s\W_]+", "", text).lower()
            return norm[:44] if len(norm) >= 18 else ""

        def _is_boilerplate_snip(raw_s: str) -> bool:
            low = str(raw_s or "").lower()
            return any(k in low for k in ("<cb_summary>", "<analysis>", "summary only for context", "打招呼开始对话"))

        # 1. 按会话聚合（同一会话多轮命中自动合并为 1 条最佳代表，保留全部命中楼层号）
        by_sid: dict[str, dict[str, Any]] = {}
        for h in raw_hits:
            sid = str(h["session_id"])
            raw_snip = str(h.get("snippet") or "")
            clean_snip = clean_prose_text(raw_snip)
            is_bp = _is_boilerplate_snip(raw_snip)
            score = (0 if is_bp else 4) + (2 if h.get("role") == "user" else 1) + (2 if q.lower() in str(h.get("title") or "").lower() else 0)
            if sid not in by_sid:
                by_sid[sid] = {
                    **h,
                    "snippet": clean_snip or raw_snip,
                    "_score": score,
                    "_is_bp": is_bp,
                    "hit_turns": [int(h.get("turn_no") or 1)],
                    "hit_count_in_session": 1,
                    "duplicate_context_count": 0,
                }
            else:
                ent = by_sid[sid]
                ent["hit_count_in_session"] += 1
                tno = int(h.get("turn_no") or 1)
                if tno not in ent["hit_turns"] and len(ent["hit_turns"]) < 6:
                    ent["hit_turns"].append(tno)
                if score > ent["_score"]:
                    ent["turn_no"] = tno
                    ent["role"] = h.get("role", ent.get("role", ""))
                    ent["snippet"] = clean_snip or raw_snip
                    ent["_score"] = score
                    ent["_is_bp"] = is_bp

        for r in title_rows:
            sid = str(r["session_id"])
            if sid not in by_sid:
                clean_sum = clean_prose_text(str(r["summary"] or ""))[:220]
                by_sid[sid] = {
                    "session_id": sid,
                    "turn_no": 1,
                    "role": "title",
                    "snippet": clean_sum or clean_prose_text(str(r["title"] or "")),
                    "title": r["title"],
                    "date_str": r["date_str"],
                    "source_platform": r["source_platform"],
                    "source_bucket": r["source_bucket"],
                    "is_external_upload": bool(r["is_external_upload"]),
                    "_score": 7,
                    "_is_bp": False,
                    "hit_turns": [1],
                    "hit_count_in_session": 1,
                    "duplicate_context_count": 0,
                }
            else:
                by_sid[sid]["_score"] += 3

        # 2. 跨会话重复注入上下文折叠（同一段被粘贴到多个窗口的系统摘要只保留最佳 1 条）
        candidates = list(by_sid.values())
        candidates.sort(key=lambda x: str(x.get("date_str") or "0000-00-00"), reverse=True)
        candidates.sort(key=lambda x: (0 if not x["_is_bp"] else 1, -int(x["_score"])))

        deduped: list[dict[str, Any]] = []
        fp_owner: dict[str, dict[str, Any]] = {}
        folded_dup_sessions = 0
        for item in candidates:
            fp = _snippet_fp(item["snippet"])
            if dedup and fp and fp in fp_owner:
                fp_owner[fp]["duplicate_context_count"] += 1
                folded_dup_sessions += 1
                continue
            if fp:
                fp_owner[fp] = item
            deduped.append(item)

        tool_counter = Counter(str(x.get("source_bucket") or "Unknown") for x in deduped)
        tool_breakdown = [{"bucket": b, "count": c} for b, c in tool_counter.most_common()]
        matched_session_ids = [str(x["session_id"]) for x in deduped[:160]]

        out_hits: list[dict[str, Any]] = []
        for h in deduped[:safe_limit]:
            clean_h = {k: v for k, v in h.items() if not k.startswith("_")}
            clean_h["clean_title"] = clean_display_title(clean_h.get("title", ""), max_len=28, fallback_text=clean_h.get("snippet", ""))
            clean_h["display_date"] = format_dot_date(clean_h.get("date_str", ""))
            clean_h["topic_cluster"] = self._sid_to_topic.get(clean_h["session_id"], "")
            out_hits.append(clean_h)

        folded_total = max(0, (raw_hit_count - len(by_sid)) + folded_dup_sessions)
        return {
            "query": q,
            "count": len(out_hits),
            "total_matched_sessions": len(deduped),
            "raw_hit_count": raw_hit_count,
            "folded_count": folded_total,
            "matched_session_ids": matched_session_ids,
            "tool_breakdown": tool_breakdown,
            "hits": out_hits,
        }

    def get_session_detail(self, session_id: str) -> dict[str, Any] | None:
        self._ensure_vault_index()
        with self._open_ro() as st:
            srow = st.get_session_row(session_id)
            if not srow:
                return None
            total_msgs = int(st.conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,)).fetchone()[0])
            total_traces = int(st.conn.execute("SELECT COUNT(*) FROM agent_traces WHERE session_id = ?", (session_id,)).fetchone()[0])
        rp = self._sid_to_relpath.get(session_id, "")
        abs_vf = str((self.vault_dir / rp).resolve()) if rp else ""
        cat, wash = classify_specimen(srow)
        turns = int(srow["turn_count"] or 0)
        tc = int(srow["tool_call_count"] or 0)
        ec = int(srow["error_count"] or 0)
        return {
            "session_id": srow["session_id"],
            "title": srow["title"],
            "clean_title": clean_display_title(srow["title"], max_len=36),
            "source_platform": srow["source_platform"],
            "source_bucket": srow["source_bucket"],
            "date_str": srow["date_str"],
            "display_date": format_dot_date(srow["date_str"]),
            "is_external_upload": bool(srow["is_external_upload"]),
            "category": cat,
            "wash": wash,
            "turn_count": turns,
            "total_messages_stored": total_msgs,
            "total_traces_stored": total_traces,
            "tool_call_count": tc,
            "error_count": ec,
            "interrupted_count": int(srow["interrupted_count"] or 0),
            "summary": srow["summary"],
            "bullets": build_three_bullets(
                srow["summary"],
                turns=turns,
                tool_calls=tc,
                errors=ec,
                is_external=bool(srow["is_external_upload"]),
                platform=srow["source_platform"],
            ),
            "topic_cluster": self._sid_to_topic.get(session_id, ""),
            "obsidian_uri": f"obsidian://open?path={urllib.parse.quote(abs_vf)}" if abs_vf else "",
        }

    def get_session_turns(self, session_id: str, *, start: int = 1, limit: int = 25, max_chars: int = 28000) -> dict[str, Any] | None:
        with self._open_ro() as st:
            return st.get_turn_range(session_id, start_turn=start, limit=limit, max_chars=max_chars)

    def get_session_traces(self, session_id: str, *, errors_only: bool = False, limit: int = 150) -> dict[str, Any]:
        with self._open_ro() as st:
            rows = st.get_agent_traces(session_id, errors_only=errors_only, limit=limit)
        return {"session_id": session_id, "count": len(rows), "traces": rows}

    def get_dream_dashboard(self, *, mask_secrets_for_guest: bool = False) -> dict[str, Any]:
        hot_path = self.ops_memory_dir / "HOT_RULES.md"
        hot_md = hot_path.read_text(encoding="utf-8", errors="replace") if hot_path.exists() else ""
        evidence: dict[str, Any] = {}
        ev_p = self.ops_memory_dir / "evidence_pack.json"
        if ev_p.exists():
            try:
                evidence = json.loads(ev_p.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                evidence = {}

        arb = dagent.load_arbitration(self.ops_memory_dir)
        approved_map = arb.get("approved") or {}
        rejected_map = arb.get("rejected") or {}

        parsed_rules = dagent.parse_hot_rules_file(hot_path)
        rules: list[dict[str, Any]] = []
        for r in parsed_rules:
            rules.append(
                {
                    "id": r["id"],
                    "track": r["track"],
                    "track_label": r["track_label"],
                    "title": r["title"],
                    "body": r["body"],
                    "sessions": r["sessions"],
                    "verified_date": r["verified_date"],
                    "supersedes": r["supersedes"],
                    "arbitration": "approved" if r["id"] in approved_map else "pending",
                }
            )

        last_run: dict[str, Any] | None = None
        lr_p = self.ops_memory_dir / "last_dream_run.json"
        if lr_p.exists():
            try:
                last_run = json.loads(lr_p.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                last_run = None

        cfg_masked = dagent.mask_dream_config(dagent.load_dream_config(self.ops_memory_dir))
        if mask_secrets_for_guest and isinstance(cfg_masked, dict):
            cfg_masked = {
                **cfg_masked,
                "base_url": "",
                "api_key_masked": "",
                "has_api_key": False,
                "profiles_masked": {},
            }
            if isinstance(last_run, dict) and last_run.get("error"):
                last_run = {**last_run, "error": "仅管理员可查看详细诊断日志"}
        explored_sids = dagent.dext.load_explored_sessions(self.ops_memory_dir)
        sleep_cfg = dagent.load_sleep_config(self.ops_memory_dir)
        idle_sec = dagent.get_system_idle_seconds()
        sleep_trig = dagent.evaluate_sleep_daemon_trigger(sleep_cfg, idle_sec=idle_sec)
        episodes = dagent.list_dream_episodes(self.ops_memory_dir, limit=25)
        snapshots = dagent.list_memory_snapshots(self.ops_memory_dir, limit=30)
        return {
            "generated_date": evidence.get("generated_date", dt.date.today().strftime("%Y-%m-%d")),
            "hot_rules_line_count": len(hot_md.splitlines()),
            "explored_sessions_count": len(explored_sids),
            "episodes": episodes,
            "snapshots": snapshots,
            "sleep_config": sleep_cfg,
            "idle_seconds": int(idle_sec),
            "sleep_trigger_preview": sleep_trig,
            "rules": rules,
            "rejected_rules": list(rejected_map.values()),
            "track_counts": {
                "USER_PREFS": sum(1 for x in rules if x["track"] == "USER_PREFS"),
                "ACTIVE_DECISIONS": sum(1 for x in rules if x["track"] == "ACTIVE_DECISIONS"),
                "AGENT_GUARDRAILS": sum(1 for x in rules if x["track"] == "AGENT_GUARDRAILS"),
            },
            "config": cfg_masked,
            "last_run": last_run,
            "live_status": dict(self._dream_live),
            "ide_health": [h for h in evidence.get("ide_health", []) if h.get("evaluable_tool_calls", 0) > 0],
            "mode_b_regressions": (evidence.get("skill_drop_diagnostics") or {}).get("mode_b_post_compaction_regressions", [])[:6],
            "mode_c_error_loops": (evidence.get("skill_drop_diagnostics") or {}).get("mode_c_repeated_error_loops", [])[:8],
        }

    def get_dream_live_status(self) -> dict[str, Any]:
        with self._dream_lock:
            return {
                "running": bool(self._dream_live.get("running")),
                "status": self._dream_live.get("status", "idle"),
                "steps": list(self._dream_live.get("steps") or []),
                "error": self._dream_live.get("error", ""),
                "committed": bool(self._dream_live.get("committed")),
                "usage": dict(self._dream_live.get("usage") or {}),
                "elapsed_sec": self._dream_live.get("elapsed_sec", 0),
                "model": self._dream_live.get("model", ""),
                "cards_created": int(self._dream_live.get("cards_created") or 0),
            }

    def save_dream_llm_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        masked = dagent.save_dream_config(self.ops_memory_dir, payload)
        return {"ok": True, "config": masked}

    def _merge_dream_cfg_payload(self, payload: dict[str, Any] | None) -> dict[str, Any]:
        cfg = dagent.load_dream_config(self.ops_memory_dir)
        cur_prov = str(cfg.get("provider") or "")
        if payload:
            prov = str(payload.get("provider") or "").strip()
            prof = (cfg.get("profiles") or {}).get(prov) or {}
            if prov:
                cfg["provider"] = prov
                preset = dagent.PROVIDER_PRESETS.get(prov)
                if preset and not payload.get("protocol"):
                    cfg["protocol"] = preset["protocol"]
            for k in ("protocol", "base_url", "model"):
                if payload.get(k):
                    cfg[k] = str(payload[k]).strip()
                elif prov and prov != cur_prov and prof.get(k):
                    cfg[k] = str(prof[k]).strip()
            in_k = str(payload.get("api_key") or "").strip()
            if in_k and "****" not in in_k:
                cfg["api_key"] = in_k
            elif prov and prov != cur_prov:
                cfg["api_key"] = str(prof.get("api_key") or "")
        return cfg

    def test_dream_llm_connection(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = self._merge_dream_cfg_payload(payload)
        return dagent.LLMClient(cfg).test_connection()

    def list_dream_llm_models(self, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = self._merge_dream_cfg_payload(payload)
        return dagent.LLMClient(cfg).list_models()

    def start_dream_react_run(
        self,
        *,
        force: bool = True,
        cycles: int = 1,
        trigger_mode: str = "manual",
        llm_client: Any | None = None,
    ) -> dict[str, Any]:
        cfg = dagent.load_dream_config(self.ops_memory_dir)
        if llm_client is None and cfg.get("provider") != "ollama" and not cfg.get("api_key"):
            return {"ok": False, "error": "请先点击「模型与睡眠设置 ⚙」填写 API Key（或切换为本机 Ollama 免费模型）再启动做梦。"}

        total_cycles = max(1, min(5, int(cycles or 1)))
        with self._dream_lock:
            if self._dream_live.get("running"):
                return {"ok": False, "error": "睡眠做梦单 Agent 正在运行中，请稍候..."}
            self._dream_live = {
                "running": True,
                "status": "running",
                "steps": [],
                "error": "",
                "committed": False,
                "cards_created": 0,
                "usage": {"prompt_tokens": 0, "completion_tokens": 0},
                "elapsed_sec": 0,
                "model": cfg.get("model", ""),
                "cycles_requested": total_cycles,
                "trigger_mode": trigger_mode,
            }

        def _on_step(step_obj: dict[str, Any]) -> None:
            with self._dream_lock:
                self._dream_live["steps"].append(step_obj)

        def _worker() -> None:
            try:
                if total_cycles > 1:
                    res = dagent.run_sleep_session(
                        cycles=total_cycles,
                        trigger_mode=trigger_mode,
                        db_path=self.db_path,
                        vault_dir=self.vault_dir,
                        ops_memory_dir=self.ops_memory_dir,
                        pc_audit_json=self.pc_audit_json,
                        llm_client=llm_client,
                        config=cfg,
                        on_step=_on_step,
                    )
                else:
                    agent = dagent.DreamReActAgent(
                        db_path=self.db_path,
                        vault_dir=self.vault_dir,
                        ops_memory_dir=self.ops_memory_dir,
                        pc_audit_json=self.pc_audit_json,
                        llm_client=llm_client,
                        config=cfg,
                    )
                    res = agent.run(force=force, trigger_mode=trigger_mode, on_step=_on_step)

                cards_created = 0
                if res.get("committed") or res.get("status") != "failed":
                    try:
                        with self._dream_lock:
                            self._dream_live["status"] = "distilling"
                            next_step_no = len(self._dream_live["steps"]) + 1
                        _on_step(
                            {
                                "step": next_step_no,
                                "phase": "DISTILL",
                                "tool": "run_dream_distillation",
                                "thought": "正在基于本轮梦境提炼值得你拍板 / 推进的事…",
                                "observation_preview": "",
                            }
                        )
                        distill_res = peng.run_dream_distillation(
                            db_path=self.db_path,
                            ops_memory_dir=self.ops_memory_dir,
                            llm_client=llm_client,
                            trigger_source=f"dream:{trigger_mode}",
                            on_progress=lambda msg: _on_step(
                                {
                                    "step": len(self._dream_live["steps"]) + 1,
                                    "phase": "DISTILL",
                                    "tool": "run_driver",
                                    "thought": msg,
                                    "observation_preview": "",
                                }
                            ),
                        )
                        cards_created = int(distill_res.get("cards_created") or 0)
                        _on_step(
                            {
                                "step": len(self._dream_live["steps"]) + 1,
                                "phase": "COMMIT",
                                "tool": "handoff_cards",
                                "thought": f"提炼完成，交付 {cards_created} 件值得你拍板的事",
                                "observation_preview": "",
                            }
                        )
                    except Exception:
                        cards_created = 0

                with self._dream_lock:
                    self._dream_live["running"] = False
                    self._dream_live["status"] = res.get("status", "completed")
                    self._dream_live["error"] = res.get("error", "")
                    self._dream_live["committed"] = bool(res.get("committed"))
                    self._dream_live["cards_created"] = cards_created
                    self._dream_live["usage"] = res.get("usage") or {}
                    self._dream_live["elapsed_sec"] = res.get("elapsed_sec", 0)
            except Exception as exc:
                with self._dream_lock:
                    self._dream_live["running"] = False
                    self._dream_live["status"] = "failed"
                    self._dream_live["error"] = str(exc)

        threading.Thread(target=_worker, daemon=True).start()
        return {"ok": True, "status": "started", "model": cfg.get("model", ""), "cycles": total_cycles}

    def save_dream_sleep_config(self, payload: dict[str, Any]) -> dict[str, Any]:
        saved = dagent.save_sleep_config(self.ops_memory_dir, payload)
        return {"ok": True, "sleep_config": saved}

    def set_dream_episode_status(self, episode_id: str, status: str) -> dict[str, Any]:
        return dagent.update_episode_status(self.ops_memory_dir, episode_id, status)

    def rollback_dream_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        return dagent.rollback_memory_snapshot(self.ops_memory_dir, snapshot_id)

    def start_sleep_daemon(self, poll_interval_sec: int = 60) -> None:
        """后台自动做梦守护线程：单一触发线（键鼠闲置或夜间窗口）→ 做梦 → 自动提炼晨间交付。"""
        if getattr(self, "_sleep_daemon_started", False):
            return
        self._sleep_daemon_started = True

        def _loop() -> None:
            last_board_review_ts = 0.0
            while True:
                time.sleep(max(15, int(poll_interval_sec)))
                try:
                    # 24/7 云端任务板自洁 + 大模型自动复核（每 15 分钟自动巡检，无待审单零 Token 跳过）
                    now_loop_ts = time.time()
                    if now_loop_ts - last_board_review_ts >= 900.0:
                        last_board_review_ts = now_loop_ts
                        try:
                            import cloud_ticket_reviewer as ctr
                            ctr.run_autonomous_board_cycle(
                                ops_dir=self.ops_memory_dir,
                                db_path=self.db_path,
                                run_llm=True,
                                max_llm_reviews=4,
                            )
                        except Exception:
                            pass
                    with self._dream_lock:
                        if self._dream_live.get("running"):
                            continue
                    cfg = dagent.load_dream_config(self.ops_memory_dir)
                    if cfg.get("provider") != "ollama" and not cfg.get("api_key"):
                        continue
                    scfg = dagent.load_sleep_config(self.ops_memory_dir)
                    idle_sec = dagent.get_system_idle_seconds()
                    trig = dagent.evaluate_sleep_daemon_trigger(scfg, idle_sec=idle_sec)
                    if trig.get("should_sleep"):
                        self.start_dream_react_run(
                            force=True,
                            cycles=int(scfg.get("cycles_per_session") or 2),
                            trigger_mode=str(trig.get("trigger_mode") or "auto_idle"),
                        )
                        continue
                    # 同步驱动定时做梦脉冲（08:00/13:00/21:00 北京时间等），自动产出 #DREAM-AUTO 工单落盘任务大厅
                    with self._proactive_lock:
                        p_busy = bool(self._proactive_live.get("running"))
                    if not p_busy:
                        peng.tick_proactive_runtime(
                            db_path=self.db_path,
                            ops_memory_dir=self.ops_memory_dir,
                            idle_seconds=idle_sec,
                        )
                except Exception:
                    continue

        threading.Thread(target=_loop, daemon=True, name="TrueMem-SleepDaemon").start()

    # ==================== V5.0 PERSONAL PROACTIVE ENGINE BACKEND ====================
    def get_proactive_status(self) -> dict[str, Any]:
        with self._proactive_lock:
            st = dict(self._proactive_live)
            if st.get("running") and st.get("started_at"):
                st["elapsed_sec"] = round(time.time() - float(st["started_at"]), 1)
            return st

    def get_proactive_dashboard(self) -> dict[str, Any]:
        data = peng.get_proactive_dashboard(db_path=self.db_path, ops_memory_dir=self.ops_memory_dir)
        data["live_status"] = self.get_proactive_status()
        return data

    def start_proactive_driver_run(self, driver_id: str = "all", *, llm_client: Any | None = None) -> dict[str, Any]:
        cfg = dagent.load_dream_config(self.ops_memory_dir)
        if llm_client is None and cfg.get("provider") != "ollama" and not cfg.get("api_key"):
            return {"ok": False, "error": "请先点击左侧 ⚙ 设置配置模型 API Key（或切换为本机 Ollama）后再运行主动驱动器。"}

        drivers = peng.list_drivers(self.ops_memory_dir)
        if driver_id == "all":
            targets = [d for d in drivers if d.get("enabled")]
        else:
            targets = [d for d in drivers if d["id"] == driver_id]
        if not targets:
            return {"ok": False, "error": "没有找到可运行的已启用驱动器。"}

        with self._proactive_lock:
            if self._proactive_live.get("running"):
                return {"ok": False, "error": "个人主动引擎正在后台执行中，请稍候。"}
            self._proactive_live = {
                "running": True,
                "driver_id": driver_id,
                "message": f"正在唤醒副本执行 {len(targets)} 个主动驱动器…",
                "started_at": time.time(),
                "elapsed_sec": 0.0,
                "cards_created": 0,
                "error": "",
            }

        def _worker() -> None:
            t0 = time.time()
            total_cards = 0
            errs: list[str] = []
            try:
                for idx, drv in enumerate(targets, start=1):
                    with self._proactive_lock:
                        self._proactive_live["message"] = f"[{idx}/{len(targets)}] 正在运行「{drv['name']}」核查本地记忆…"
                    res = peng.run_driver(
                        drv["id"],
                        db_path=self.db_path,
                        ops_memory_dir=self.ops_memory_dir,
                        trigger_source="manual",
                        llm_client=llm_client,
                    )
                    if res.get("ok"):
                        total_cards += int(res.get("cards_created") or 0)
                    else:
                        errs.append(f"{drv['name']}: {res.get('error', '未知错误')}")
                with self._proactive_lock:
                    self._proactive_live.update(
                        {
                            "running": False,
                            "message": f"巡视完成！新投递 {total_cards} 张交接卡" + (f"（{len(errs)} 项异常）" if errs else ""),
                            "elapsed_sec": round(time.time() - t0, 1),
                            "cards_created": total_cards,
                            "error": "; ".join(errs)[:320],
                        }
                    )
            except Exception as exc:
                with self._proactive_lock:
                    self._proactive_live.update(
                        {
                            "running": False,
                            "message": "执行异常",
                            "elapsed_sec": round(time.time() - t0, 1),
                            "error": str(exc)[:320],
                        }
                    )

        threading.Thread(target=_worker, daemon=True, name="TrueMem-ProactiveRun").start()
        return {"ok": True, "status": self.get_proactive_status()}

    def handle_proactive_card_action(self, body: dict[str, Any]) -> dict[str, Any]:
        return peng.apply_card_action(
            self.ops_memory_dir,
            card_id=str(body.get("card_id") or ""),
            action_type=str(body.get("action_type") or ""),
            option_label=str(body.get("option_label") or ""),
            target_bot=str(body.get("target_bot") or ""),
            db_path=self.db_path,
        )

    def handle_proactive_tracker_action(self, body: dict[str, Any]) -> dict[str, Any]:
        act = str(body.get("action") or "").strip().lower()
        if act == "add":
            title = str(body.get("title") or "").strip()
            if not title:
                return {"ok": False, "error": "追踪标题不能为空。"}
            trk = peng.create_tracker(
                self.ops_memory_dir,
                title=title,
                domain=str(body.get("domain") or "role"),
                role_tag=str(body.get("role_tag") or ""),
                check_interval_hours=int(body.get("check_interval_hours") or 24),
                note=str(body.get("note") or ""),
            )
            return {"ok": True, "tracker": trk}
        return peng.apply_tracker_action(
            self.ops_memory_dir,
            tracker_id=str(body.get("tracker_id") or ""),
            action=act,
            db_path=self.db_path,
            note=str(body.get("note") or ""),
        )

    def save_proactive_roles_and_taste(self, body: dict[str, Any]) -> dict[str, Any]:
        roles_out = peng.load_roles(self.ops_memory_dir)
        if isinstance(body.get("roles"), list):
            roles_out = peng.save_roles(self.ops_memory_dir, body["roles"])
        taste_out = peng.load_taste_profile(self.ops_memory_dir)
        if "topic_briefs" in body:
            taste_out["topic_briefs"] = body["topic_briefs"]
            taste_out = peng.save_taste_profile(self.ops_memory_dir, taste_out)
        return {"ok": True, "roles": roles_out, "taste_profile": taste_out}

    def save_proactive_driver(self, body: dict[str, Any]) -> dict[str, Any]:
        return peng.save_driver(self.ops_memory_dir, body)

    def delete_proactive_driver(self, driver_id: str) -> dict[str, Any]:
        return peng.delete_driver(self.ops_memory_dir, driver_id)

    def toggle_proactive_engine(self, body: dict[str, Any]) -> dict[str, Any]:
        cfg = peng.save_engine_config(self.ops_memory_dir, body)
        return {"ok": True, "engine_config": cfg}

    def arbitrate_dream_rule(self, rule_id: str, decision: str, note: str = "") -> dict[str, Any]:
        return dagent.apply_arbitration(self.ops_memory_dir, rule_id=rule_id, decision=decision, note=note)

    def get_assets_dashboard(self) -> dict[str, Any]:
        pc: dict[str, Any] = {}
        if self.pc_audit_json.exists():
            try:
                pc = json.loads(self.pc_audit_json.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                pc = {}
        mcp: dict[str, Any] = {}
        if self.portable_mcp_json.exists():
            try:
                mcp = json.loads(self.portable_mcp_json.read_text(encoding="utf-8", errors="replace"))
            except Exception:
                mcp = {}
        hw = pc.get("hardware", {})
        sw = pc.get("software_and_skills", {})
        return {
            "hardware": {"os": hw.get("os", "-"), "ram_gb": hw.get("ram_gb", 0), "disks": hw.get("disks", [])},
            "software_total": sw.get("software_total", 0),
            "unique_skill_count": sw.get("unique_skill_count", 0),
            "mcp_bundle": mcp,
        }

    def seal_user_note(self, title: str, content: str) -> dict[str, Any]:
        """将用户手写或粘贴的灵感/摘录安全封存至 vault/99_用户手写笔记/（绝不触碰外部原件）。"""
        clean_title = SAFE_NOTE_NAME_RE.sub("_", pii.sanitize_text(title or "").strip()).strip(" ._")[:40]
        clean_body = pii.sanitize_text(content or "").strip()
        if not clean_body:
            return {"ok": False, "error": "内容不能为空"}
        if not clean_title:
            clean_title = clean_display_title(clean_body.splitlines()[0], max_len=18).rstrip("…") or "随记标本"
        today = dt.date.today().strftime("%Y-%m-%d")
        out_dir = self.vault_dir / "99_用户手写笔记"
        out_dir.mkdir(parents=True, exist_ok=True)
        fname = f"{today}_{clean_title}.md"
        target = out_dir / fname
        idx = 2
        while target.exists():
            target = out_dir / f"{today}_{clean_title}_{idx}.md"
            idx += 1
        md = f'---\ntype: user_sealed_note\ndate: "{today}"\npii_sanitized: true\n---\n\n# {clean_title}\n\n{clean_body}\n'
        target.write_text(md, encoding="utf-8")
        return {
            "ok": True,
            "file": f"99_用户手写笔记/{target.name}",
            "obsidian_uri": f"obsidian://open?path={urllib.parse.quote(str(target.resolve()))}",
        }

    def trigger_incremental_refresh(self) -> dict[str, Any]:
        if not self._refresh_lock.acquire(blocking=False):
            return {"ok": False, "error": "已有同步任务正在运行，请稍候。"}
        try:
            cmd = [sys.executable, "-u", "-X", "utf8", str(SCRIPTS_DIR / "refresh_all.py"), "--incremental", "--skip-pc-audit"]
            proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
            self._cache_mtime = -1.0
            out = proc.stdout.strip()
            last_json = {}
            idx = out.rfind('{\n  "status":')
            if idx != -1:
                try:
                    last_json = json.loads(out[idx:])
                except Exception:
                    pass
            return {"ok": proc.returncode == 0, "summary": last_json, "stderr": proc.stderr[-500:] if proc.returncode != 0 else ""}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            self._refresh_lock.release()

    # ==================== V4.0 UNIVERSAL CONNECTOR HUB & DRAG-DROP UPLOAD ====================
    def get_connector_scan_status(self) -> dict[str, Any]:
        with self._scan_lock:
            st = dict(self._scan_live)
            if st.get("running") and st.get("started_at"):
                st["elapsed_sec"] = round(time.time() - float(st["started_at"]), 1)
            return st

    def get_connectors_detect(self) -> dict[str, Any]:
        res = uconn.detect_all_connectors(
            db_path=self.db_path,
            inbox_dir=self.inbox_dir,
            custom_dirs_file=self.custom_dirs_file,
        )
        res["scan_status"] = self.get_connector_scan_status()
        return res

    def start_connector_scan(self, *, full: bool = False, sync_vault: bool = False) -> dict[str, Any]:
        with self._scan_lock:
            if self._scan_live.get("running"):
                return {"ok": False, "error": "本机 AI 记忆扫描已在后台运行中，请稍候。"}
            before_cnt = 0
            if self.db_path.exists():
                try:
                    with self._open_ro() as st:
                        before_cnt = int(st.get_stats().get("sessions", 0))
                except Exception:
                    before_cnt = 0
            self._scan_live = {
                "running": True,
                "phase": "scanning",
                "message": "正在启动 18 款本机 AI 工具与归档包增量雷达扫描…",
                "started_at": time.time(),
                "elapsed_sec": 0.0,
                "new_sessions": 0,
                "total_sessions": before_cnt,
                "error": "",
            }

        def _worker() -> None:
            t0 = time.time()
            try:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                cmd = [
                    sys.executable,
                    "-u",
                    "-X",
                    "utf8",
                    str(SCRIPTS_DIR / "ingest_raw_sources.py"),
                    "--db-path",
                    str(self.db_path),
                    "--inbox-dir",
                    str(self.inbox_dir),
                ]
                if full:
                    cmd.append("--full")
                proc = subprocess.Popen(
                    cmd,
                    cwd=str(REPO_ROOT),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                assert proc.stdout is not None
                for ln in proc.stdout:
                    s = ln.strip()
                    if s.startswith("["):
                        with self._scan_lock:
                            self._scan_live["message"] = s
                stderr_txt = proc.stderr.read() if proc.stderr else ""
                rc = proc.wait(timeout=300)
                if rc != 0:
                    raise RuntimeError((stderr_txt or f"ingest_raw_sources exited with {rc}")[-400:])

                if sync_vault:
                    with self._scan_lock:
                        self._scan_live["phase"] = "syncing_vault"
                        self._scan_live["message"] = "正在将新记忆增量投影至 Obsidian 记忆库…"
                    vcmd = [
                        sys.executable,
                        "-u",
                        "-X",
                        "utf8",
                        str(SCRIPTS_DIR / "sync_to_obsidian_vault.py"),
                        "--db-path",
                        str(self.db_path),
                        "--vault-dir",
                        str(self.vault_dir),
                    ]
                    vproc = subprocess.run(vcmd, cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
                    if vproc.returncode != 0:
                        raise RuntimeError((vproc.stderr or "Vault 同步失败")[-300:])

                self._cache_mtime = -1.0
                after_cnt = before_cnt
                if self.db_path.exists():
                    with self._open_ro() as st:
                        after_cnt = int(st.get_stats().get("sessions", 0))
                delta = max(0, after_cnt - before_cnt)
                with self._scan_lock:
                    self._scan_live.update(
                        {
                            "running": False,
                            "phase": "done",
                            "message": f"扫描完成！母仓现共 {after_cnt:,} 场记忆（本次新发现 {delta:,} 场）",
                            "elapsed_sec": round(time.time() - t0, 1),
                            "new_sessions": delta,
                            "total_sessions": after_cnt,
                            "error": "",
                        }
                    )
            except Exception as exc:
                with self._scan_lock:
                    self._scan_live.update(
                        {
                            "running": False,
                            "phase": "error",
                            "message": "扫描中断",
                            "elapsed_sec": round(time.time() - t0, 1),
                            "error": str(exc)[:360],
                        }
                    )

        threading.Thread(target=_worker, daemon=True, name="TrueMem-ConnectorScan").start()
        return {"ok": True, "status": self.get_connector_scan_status()}

    def upload_and_ingest_file(
        self,
        filename: str,
        raw_bytes: bytes,
        *,
        is_external_upload: bool = False,
    ) -> dict[str, Any]:
        """接收浏览器拖拽上传的网页端导出包/文档，安全落盘 inbox/ 并立即确定性解析入库。"""
        base = Path(str(filename or "upload.txt")).name
        safe = uconn.SAFE_FILENAME_RE.sub("_", base).strip(" ._")
        if not safe or "." not in safe:
            return {"ok": False, "error": "文件名不合法，请上传带后缀的 .zip / .json / .jsonl / .md / .txt / .html 文件。"}
        ext = Path(safe).suffix.lower()
        if ext not in (".zip", ".json", ".jsonl", ".md", ".txt", ".html", ".htm"):
            return {"ok": False, "error": f"暂不支持 {ext} 格式（支持 .zip / .json / .jsonl / .md / .txt / .html）"}
        if not raw_bytes:
            return {"ok": False, "error": "上传文件为空。"}
        if len(raw_bytes) > 150 * 1024 * 1024:
            return {"ok": False, "error": "单次网页拖拽上限 150MB；超大导出包请直接放入 inbox/ 文件夹后点击「一键扫描」。"}

        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        target = self.inbox_dir / safe
        target.write_bytes(raw_bytes)
        res = uconn.ingest_uploaded_file(
            target,
            db_path=self.db_path,
            is_external_upload=is_external_upload,
        )
        self._cache_mtime = -1.0
        return res

    def receive_upload_chunk(
        self,
        *,
        upload_id: str,
        filename: str,
        chunk_index: int,
        total_chunks: int,
        chunk_bytes: bytes,
        is_external_upload: bool = False,
    ) -> dict[str, Any]:
        """分片接收超大导出包（单片 <=12MB，总文件上限 2GB），彻底突破公网 100MB 网关上限。"""
        uid = re.sub(r"[^A-Za-z0-9_-]+", "", str(upload_id or ""))[:48]
        base = Path(str(filename or "upload.zip")).name
        safe = uconn.SAFE_FILENAME_RE.sub("_", base).strip(" ._")
        if not uid or not safe or "." not in safe:
            return {"ok": False, "error": "分片参数或文件名不合法"}
        ext = Path(safe).suffix.lower()
        if ext not in (".zip", ".json", ".jsonl", ".md", ".txt", ".html", ".htm"):
            return {"ok": False, "error": f"暂不支持 {ext} 格式"}
        if total_chunks < 1 or total_chunks > 500 or chunk_index < 0 or chunk_index >= total_chunks:
            return {"ok": False, "error": "分片序号超出合法范围"}
        if not chunk_bytes or len(chunk_bytes) > 16 * 1024 * 1024:
            return {"ok": False, "error": "单片大小为空或超过 16MB"}

        chunk_dir = self.inbox_dir / ".chunks"
        chunk_dir.mkdir(parents=True, exist_ok=True)
        part_path = (chunk_dir / f"{uid}.part").resolve()
        part_path.relative_to(chunk_dir.resolve())

        mode = "wb" if chunk_index == 0 else "ab"
        if chunk_index > 0 and not part_path.exists():
            return {"ok": False, "error": "分片上下文已丢失，请重新上传"}
        with part_path.open(mode) as fh:
            fh.write(chunk_bytes)
        cur_size = part_path.stat().st_size
        if cur_size > 2 * 1024 * 1024 * 1024:
            part_path.unlink(missing_ok=True)
            return {"ok": False, "error": "文件超过 2GB 分片上传上限"}

        if chunk_index < total_chunks - 1:
            return {
                "ok": True,
                "completed": False,
                "upload_id": uid,
                "chunk_index": chunk_index,
                "total_chunks": total_chunks,
                "received_bytes": cur_size,
            }

        self.inbox_dir.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        dest = self.inbox_dir / safe
        if dest.exists():
            dest.unlink()
        part_path.replace(dest)
        res = uconn.ingest_uploaded_file(
            dest,
            db_path=self.db_path,
            is_external_upload=is_external_upload,
        )
        self._cache_mtime = -1.0
        self._append_ops_audit("chunk_upload_ingest", agent="owner", path="/api/connectors/upload_chunk", detail=f"file={safe} chunks={total_chunks} ok={res.get('ok')}")
        return {**res, "completed": True, "chunks": total_chunks}

    def manage_custom_dir(self, action: str, dir_path: str) -> dict[str, Any]:
        act = str(action or "").strip().lower()
        raw_p = str(dir_path or "").strip().strip('"').strip("'")
        if not raw_p:
            return {"ok": False, "error": "目录路径不能为空。"}
        dirs = uconn.load_custom_connector_dirs(self.custom_dirs_file)
        if act == "add":
            p = Path(raw_p).expanduser()
            if not p.exists() or not p.is_dir():
                return {"ok": False, "error": "该本机目录不存在或不可访问，请检查路径是否正确。"}
            norm = str(p.resolve())
            if norm not in dirs:
                dirs.append(norm)
            uconn.save_custom_connector_dirs(dirs, self.custom_dirs_file)
            return {"ok": True, "custom_dirs": dirs}
        if act == "remove":
            dirs = [d for d in dirs if d != raw_p]
            uconn.save_custom_connector_dirs(dirs, self.custom_dirs_file)
            return {"ok": True, "custom_dirs": dirs}
        return {"ok": False, "error": f"不支持的操作：{act}"}

    # ==================== V5.5 统一 Bots / 导出 / 审计（零二次登录） ====================
    def _ops_json(self, filename: str, default: Any) -> Any:
        p = self.ops_memory_dir / filename
        try:
            return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default
        except Exception:
            return default

    def _save_ops_json(self, filename: str, obj: Any) -> None:
        self.ops_memory_dir.mkdir(parents=True, exist_ok=True)
        p = self.ops_memory_dir / filename
        p.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass

    def _append_ops_audit(self, action: str, *, agent: str = "owner", path: str = "", status: int = 200, detail: str = "") -> None:
        try:
            self.ops_memory_dir.mkdir(parents=True, exist_ok=True)
            af = self.ops_memory_dir / "audit_log.jsonl"
            tz_cst = dt.timezone(dt.timedelta(hours=8))
            entry = {
                "ts": dt.datetime.now(tz_cst).strftime("%Y-%m-%d %H:%M:%S +08:00"),
                "action": str(action)[:40],
                "agent": str(agent)[:32],
                "ip": "ui",
                "path": str(path)[:80],
                "status": int(status),
                "detail": str(detail)[:140],
            }
            with af.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            try:
                os.chmod(af, 0o600)
            except OSError:
                pass
        except Exception:
            pass

    @staticmethod
    def _normalize_audit_ts_cst(raw_ts: str) -> str:
        s = str(raw_ts or "").strip()
        if not s or "+08:00" in s:
            return s
        try:
            u = dt.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc)
            return u.astimezone(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S +08:00")
        except Exception:
            return s

    def get_audit_events(self, limit: int = 60) -> dict[str, Any]:
        af = self.ops_memory_dir / "audit_log.jsonl"
        if not af.exists():
            return {"events": []}
        lim = max(1, min(int(limit), 200))
        try:
            lines = af.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return {"events": []}
        events: list[dict[str, Any]] = []
        for ln in reversed(lines[-lim:]):
            try:
                ev = json.loads(ln)
                events.append(
                    {
                        "ts": self._normalize_audit_ts_cst(str(ev.get("ts") or "")),
                        "action": str(ev.get("action") or ""),
                        "agent": str(ev.get("agent") or ""),
                        "path": str(ev.get("path") or ""),
                        "status": int(ev.get("status") or 0),
                        "detail": str(ev.get("detail") or ""),
                    }
                )
            except Exception:
                continue
        events.sort(key=lambda x: str(x.get("ts") or ""), reverse=True)
        return {"events": events}

    def get_bots_unified(self) -> dict[str, Any]:
        # 1. 从归档库汇总全部记忆来源（大小写归一化，硬排除 relay/ticket/trash 及未来脏日期）
        stats_map: dict[str, dict[str, Any]] = {}
        max_valid_date = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        if self.db_path.exists():
            with self._open_ro() as st:
                rows = st.conn.execute(
                    "SELECT s.source_platform AS bot, "
                    "COUNT(DISTINCT s.session_id) AS sessions, "
                    "SUM(CASE WHEN s.source_bucket='bot_doc' THEN 1 ELSE 0 END) AS docs, "
                    "COUNT(m.id) AS messages, "
                    "MAX(CASE WHEN s.date_str <= ? THEN s.date_str ELSE '' END) AS latest_date "
                    "FROM sessions s LEFT JOIN messages m ON m.session_id = s.session_id "
                    "WHERE COALESCE(s.source_bucket,'') NOT IN ('relay','ticket','trash') "
                    "GROUP BY s.source_platform",
                    (max_valid_date,),
                ).fetchall()
                for r in rows:
                    raw = str(r["bot"] or "").strip() or "unknown"
                    key = raw.lower()
                    cur = stats_map.get(key)
                    if cur is None:
                        stats_map[key] = {
                            "display": raw,
                            "sessions": int(r["sessions"] or 0),
                            "docs": int(r["docs"] or 0),
                            "messages": int(r["messages"] or 0),
                            "latest_date": str(r["latest_date"] or ""),
                        }
                    else:
                        if raw == key:
                            cur["display"] = raw
                        cur["sessions"] += int(r["sessions"] or 0)
                        cur["docs"] += int(r["docs"] or 0)
                        cur["messages"] += int(r["messages"] or 0)
                        if str(r["latest_date"] or "") > cur["latest_date"]:
                            cur["latest_date"] = str(r["latest_date"] or "")

        # 2. 读取远程 Bot 凭证元信息、考勤心跳与工单计数（不回传明文钥匙）
        toks = self._ops_json("agent_tokens.json", {})
        toks = toks if isinstance(toks, dict) else {}
        meta = wfs.load_merged_member_meta(self.ops_memory_dir)
        hbs = self._ops_json("heartbeats.json", {})
        hbs = hbs if isinstance(hbs, dict) else {}
        tks_raw = self._ops_json("tickets.json", [])
        tks_list = [x for x in tks_raw if isinstance(x, dict)] if isinstance(tks_raw, list) else []
        pair_raw = self._ops_json("pair.json", [])
        pair_items = pair_raw if isinstance(pair_raw, list) else ([pair_raw] if isinstance(pair_raw, dict) and pair_raw else [])
        paired_keys = {str(it.get("agent") or "").strip().lower() for it in pair_items if isinstance(it, dict) and it.get("code")}

        last_active: dict[str, str] = {}
        for ev in self.get_audit_events(200).get("events", []):
            ag = str(ev.get("agent") or "").strip().lower()
            if ag and ag not in last_active:
                last_active[ag] = str(ev.get("ts") or "")

        default_full = ["memory:read", "memory:write", "ticket:access", "relay:access"]
        ws_sum = wfs.summarize_workspaces(self.workspaces_dir, self.ops_memory_dir)
        paired: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        depts_set: set[str] = set()
        now_utc = dt.datetime.now(dt.timezone.utc)
        for raw_name in sorted(toks.keys(), key=lambda x: x.lower()):
            key = str(raw_name).strip().lower()
            seen_keys.add(key)
            m = meta.get(key) if isinstance(meta.get(key), dict) else (meta.get(raw_name) if isinstance(meta.get(raw_name), dict) else None)
            st_info = stats_map.get(key, {"display": raw_name, "sessions": 0, "docs": 0, "messages": 0, "latest_date": ""})
            scopes = [str(s) for s in m["scopes"]] if (m and isinstance(m.get("scopes"), list)) else default_full
            tier = "boss" if key in ("boss", "master") else (str(m.get("tier") or "executor") if m else "reviewer")
            dept = "总办" if key in ("boss", "master") else (str(m.get("department") or "").strip() if m else "")
            if dept:
                depts_set.add(dept)
            dept_peer_read = bool(m.get("dept_peer_read", False)) if m else False
            conn_depts = [str(x).strip() for x in (m.get("connected_departments") or []) if str(x).strip()] if m else []
            conn_bots = [str(x).strip().lower() for x in (m.get("connected_bots") or []) if str(x).strip()] if m else []
            raw_sm = str(m.get("schedule_mode") or "").strip().lower() if m else ""
            dtype_m = str(m.get("device_type") or "mcp_remote").strip().lower() if m else "mcp_remote"
            if raw_sm not in ("polling_30m", "on_demand") and (tier in ("owner", "boss") or (tier == "coordinator" and dtype_m == "local_pc")):
                raw_sm = "on_demand"
            try:
                exp_h = 0 if (key in ("boss", "master") or raw_sm == "on_demand") else max(0, min(int(m.get("expected_checkin_hours", 24)) if m else 24, 720))
            except Exception:
                exp_h = 24
            sched_mode = "on_demand" if (raw_sm == "on_demand" or exp_h == 0) else "polling_30m"
            hb = hbs.get(key) if isinstance(hbs.get(key), dict) else {}
            last_chk = str(hb.get("last_checkin") or "")
            chk_st, hours_ago = self._eval_checkin_health(last_chk, str(hb.get("status") or ""), exp_h, now_utc)
            if sched_mode == "on_demand" and key not in ("boss", "master") and chk_st in ("exempt", "never"):
                chk_st = "on_demand"
            pol = wfs.evaluate_workspace_access(self.ops_memory_dir, key)
            open_cnt = sum(
                1
                for t in tks_list
                if str(t.get("to") or "").strip().lower() == key and str(t.get("state") or "") in ("open", "in_progress", "blocked", "needs_boss")
            )
            rev_cnt = sum(
                1
                for t in tks_list
                if str(t.get("reviewer") or "").strip().lower() == key and str(t.get("state") or "") == "review"
            )
            paired.append(
                {
                    "agent": raw_name,
                    "key": key,
                    "role": str(m.get("role", "")) if m else "",
                    "tier": tier,
                    "department": dept,
                    "dept_peer_read": dept_peer_read,
                    "connected_departments": conn_depts,
                    "connected_bots": conn_bots,
                    "capabilities": [str(x).strip().lower() for x in (m.get("capabilities") or []) if str(x).strip()] if m else [],
                    "effective_read_scope": pol["effective_read_scope"],
                    "global_public_read": pol["global_public_read"],
                    "expected_checkin_hours": exp_h,
                    "schedule_mode": sched_mode,
                    "device_type": str(m.get("device_type", "mcp_remote")) if m else "mcp_remote",
                    "webhook_url": str(m.get("webhook_url", "")) if m else "",
                    "scopes": scopes,
                    "has_pair_code": key in paired_keys,
                    "last_active": last_active.get(key, ""),
                    "last_checkin": last_chk,
                    "checkin_status": chk_st,
                    "checkin_note": str(hb.get("note") or ""),
                    "hours_since_checkin": hours_ago,
                    "open_tickets": open_cnt,
                    "review_tickets": rev_cnt,
                    "sessions": st_info["sessions"],
                    "docs": st_info["docs"],
                    "messages": st_info["messages"],
                    "latest_date": st_info["latest_date"],
                    "workspace": ws_sum.get(key, {"files": 0, "dirs": 0, "bytes": 0, "top_folders": [], "updated_at": "", "grants_out": 0, "grants_in": 0}),
                    "is_paired": True,
                    "can_revoke": key not in ("boss", "master"),
                }
            )

        local_sources: list[dict[str, Any]] = []
        for key, st_info in sorted(stats_map.items(), key=lambda kv: (-kv[1]["sessions"], kv[0])):
            if key in seen_keys:
                continue
            local_sources.append(
                {
                    "agent": st_info["display"],
                    "key": key,
                    "role": "本机 / 历史记忆来源",
                    "tier": "local",
                    "department": "",
                    "dept_peer_read": False,
                    "connected_departments": [],
                    "connected_bots": [],
                    "expected_checkin_hours": 0,
                    "device_type": "local",
                    "scopes": ["memory:read"],
                    "has_pair_code": False,
                    "last_active": st_info["latest_date"],
                    "last_checkin": "",
                    "checkin_status": "exempt",
                    "checkin_note": "",
                    "hours_since_checkin": None,
                    "open_tickets": 0,
                    "review_tickets": 0,
                    "sessions": st_info["sessions"],
                    "docs": st_info["docs"],
                    "messages": st_info["messages"],
                    "latest_date": st_info["latest_date"],
                    "is_paired": False,
                    "can_revoke": False,
                }
            )
        return {
            "paired": paired,
            "local": local_sources,
            "departments": sorted(depts_set),
            "total_sources": len(paired) + len(local_sources),
        }

    def export_bot_zip(self, target_agent: str = "") -> tuple[bytes, dict[str, Any]]:
        ag_key = str(target_agent or "").strip().lower()
        records: list[dict[str, Any]] = []
        if self.db_path.exists():
            with self._open_ro() as st:
                if ag_key:
                    s_rows = st.conn.execute(
                        "SELECT * FROM sessions WHERE LOWER(TRIM(source_platform)) = LOWER(?) "
                        "AND COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash') "
                        "ORDER BY date_str ASC, session_id ASC",
                        (str(target_agent or "").strip(),),
                    ).fetchall()
                else:
                    s_rows = st.conn.execute(
                        "SELECT * FROM sessions WHERE COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash') "
                        "ORDER BY LOWER(TRIM(source_platform)) ASC, date_str ASC, session_id ASC"
                    ).fetchall()
                for sr in s_rows:
                    m_rows = st.conn.execute(
                        "SELECT turn_no, role, ts, content FROM messages WHERE session_id = ? ORDER BY turn_no ASC, id ASC",
                        (sr["session_id"],),
                    ).fetchall()
                    records.append(
                        {
                            "session_id": sr["session_id"],
                            "bot": str(sr["source_platform"] or "unknown").strip(),
                            "bucket": str(sr["source_bucket"] or ""),
                            "date": str(sr["date_str"] or ""),
                            "title": str(sr["title"] or ""),
                            "path": str(sr["source_file"] or ""),
                            "tags": json.loads(sr["paths_json"] or "[]"),
                            "messages": [dict(m) for m in m_rows],
                        }
                    )

        def _seg(val: str, fb: str = "item") -> str:
            s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", str(val or "").strip()).strip(". ")
            return s[:80] if s else fb

        buf = io.BytesIO()
        manifest_files: list[dict[str, Any]] = []
        used: set[str] = set()
        total_msgs = 0
        with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rec in records:
                total_msgs += len(rec["messages"])
                bot_dir = _seg(rec["bot"].lower(), "unknown")
                rel = re.sub(r"^[A-Za-z]:/", "", rec["path"].replace("\\", "/")).strip("/")
                rel_parts = [p for p in rel.split("/") if p and p not in (".", "..")]
                if rel_parts:
                    arc = f"{bot_dir}/" + "/".join(_seg(p) for p in rel_parts[:8])
                    if not arc.lower().endswith((".md", ".txt", ".json", ".jsonl")):
                        arc += ".md"
                else:
                    arc = f"{bot_dir}/{_seg(rec['date'], 'unknown')}_{_seg(rec['title'], rec['session_id'])}_{rec['session_id'][-6:]}.md"
                if arc in used:
                    arc = f"{arc[:-3]}_{rec['session_id'][-6:]}.md"
                used.add(arc)
                front = "\n".join(
                    [
                        "---",
                        f'session_id: "{rec["session_id"]}"',
                        f'bot: "{rec["bot"]}"',
                        f'bucket: "{rec["bucket"]}"',
                        f'date: "{rec["date"]}"',
                        f'title: {json.dumps(rec["title"], ensure_ascii=False)}',
                        f'tags: {json.dumps(rec["tags"], ensure_ascii=False)}',
                        "---",
                        "",
                    ]
                )
                if len(rec["messages"]) == 1 and rec["messages"][0].get("role") == "document":
                    body = str(rec["messages"][0].get("content") or "")
                else:
                    body = "\n\n---\n\n".join(
                        f'### [{m.get("role","")}] {m.get("ts","")}\n\n{m.get("content","")}' for m in rec["messages"]
                    )
                md_bytes = (front + body + "\n").encode("utf-8")
                zf.writestr(arc, md_bytes)
                manifest_files.append(
                    {
                        "file": arc,
                        "session_id": rec["session_id"],
                        "bot": rec["bot"],
                        "date": rec["date"],
                        "sha256": hashlib.sha256(md_bytes).hexdigest(),
                        "bytes": len(md_bytes),
                    }
                )
            manifest = {
                "exported_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "exported_by": "owner",
                "scope_agent": target_agent or "all",
                "session_count": len(records),
                "message_count": total_msgs,
                "files": manifest_files,
            }
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
        self._append_ops_audit(
            "data_export",
            agent="owner",
            path="/api/export",
            status=200,
            detail=f"target={target_agent or 'all'} format=zip files={len(manifest_files)}",
        )
        return buf.getvalue(), manifest

    @staticmethod
    def _clean_str_list(raw: Any, *, max_items: int = 24, max_len: int = 40) -> list[str]:
        if isinstance(raw, str):
            parts = [p.strip()[:max_len] for p in re.split(r"[,，;；\n]+", raw) if p.strip()]
        elif isinstance(raw, list):
            parts = [str(p).strip()[:max_len] for p in raw if str(p).strip()]
        else:
            return []
        return list(dict.fromkeys(parts))[:max_items]

    @staticmethod
    def _eval_checkin_health(last_chk: str, raw_status: str, expected_hours: int, now_utc: dt.datetime) -> tuple[str, float | None]:
        if expected_hours <= 0:
            return "exempt", None
        if not last_chk:
            return "never", None
        try:
            s = str(last_chk).strip()
            if s.endswith("+08:00"):
                ts = dt.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(
                    tzinfo=dt.timezone(dt.timedelta(hours=8))
                ).astimezone(dt.timezone.utc)
            else:
                ts = dt.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.timezone.utc)
            hrs = round(max(0.0, (now_utc - ts).total_seconds() / 3600.0), 1)
        except Exception:
            return "never", None
        if raw_status == "error":
            return "error", hrs
        if hrs > float(expected_hours):
            return "overdue", hrs
        return "online", hrs

    def _compute_task_attention_count(self) -> int:
        tks_raw = self._ops_json("tickets.json", [])
        tks = [x for x in tks_raw if isinstance(x, dict)] if isinstance(tks_raw, list) else []
        att = sum(1 for t in tks if str(t.get("state") or "") in ("needs_boss", "blocked", "review"))
        return att

    def get_tasks_dashboard(self) -> dict[str, Any]:
        tks_raw = self._ops_json("tickets.json", [])
        tks = [dict(x) for x in tks_raw if isinstance(x, dict)] if isinstance(tks_raw, list) else []
        order_rank = {"needs_boss": 0, "blocked": 1, "review": 2, "in_progress": 3, "open": 4, "done": 5, "superseded": 6}
        tks.sort(key=lambda t: (order_rank.get(str(t.get("state") or "open"), 9), str(t.get("updated_at") or "")), reverse=False)
        # 同状态按最新更新时间倒序
        grouped: list[dict[str, Any]] = []
        for st_key in ("needs_boss", "blocked", "review", "in_progress", "open", "done", "superseded"):
            sub = [t for t in tks if str(t.get("state") or "open") == st_key]
            sub.sort(key=lambda t: str(t.get("updated_at") or ""), reverse=True)
            grouped.extend(sub)
        other = [t for t in tks if str(t.get("state") or "open") not in order_rank]
        grouped.extend(other)

        bots_data = self.get_bots_unified()
        paired = bots_data.get("paired", [])
        attendance: list[dict[str, Any]] = []
        overdue_cnt = 0
        for b in paired:
            if b["key"] in ("boss", "master"):
                continue
            if b["checkin_status"] in ("overdue", "error"):
                overdue_cnt += 1
            attendance.append(
                {
                    "agent": b["agent"],
                    "department": b["department"],
                    "tier": b["tier"],
                    "checkin_status": b["checkin_status"],
                    "schedule_mode": b.get("schedule_mode", "polling_30m"),
                    "last_checkin": b["last_checkin"],
                    "hours_since_checkin": b["hours_since_checkin"],
                    "checkin_note": b["checkin_note"],
                    "expected_checkin_hours": b["expected_checkin_hours"],
                    "open_tickets": b["open_tickets"],
                    "review_tickets": b["review_tickets"],
                }
            )

        counts = {k: sum(1 for t in grouped if str(t.get("state") or "open") == k) for k in ("needs_boss", "blocked", "review", "in_progress", "open", "done", "superseded")}
        summary = {
            **counts,
            "total": len(grouped),
            "overdue_bots": overdue_cnt,
            "attention_count": counts["needs_boss"] + counts["blocked"] + counts["review"] + overdue_cnt,
        }
        return {
            "summary": summary,
            "tickets": grouped,
            "schedules": self.list_task_schedules(),
            "attendance": attendance,
            "departments": bots_data.get("departments", []),
            "bots": [b["agent"] for b in paired if b["key"] not in ("master",)],
        }

    # ---------- 商业级周期自动放单引擎（与 mcp_http_server 同源 ops_memory/schedules.json） ----------
    def list_task_schedules(self) -> list[dict[str, Any]]:
        raw = self._ops_json("schedules.json", [])
        items = [dict(x) for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        items.sort(key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""), reverse=True)
        return items

    def save_task_schedule(self, req: dict[str, Any]) -> dict[str, Any]:
        orig_ops = mhttp_mod.OPS
        try:
            mhttp_mod.OPS = self.ops_memory_dir
            rec = mhttp_mod.save_schedule(req, created_by="boss")
            self._append_ops_audit("schedule_save", agent="boss", path="/api/tasks/schedules/save", detail=f"id={rec['id']} to={rec['to']}")
            return {"ok": True, "schedule": rec}
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        finally:
            mhttp_mod.OPS = orig_ops

    def toggle_task_schedule(self, req: dict[str, Any]) -> dict[str, Any]:
        orig_ops = mhttp_mod.OPS
        try:
            mhttp_mod.OPS = self.ops_memory_dir
            rec = mhttp_mod.toggle_schedule(str(req.get("id") or ""), bool(req.get("enabled", True)))
            return {"ok": True, "schedule": rec}
        except LookupError as e:
            return {"ok": False, "error": str(e)}
        finally:
            mhttp_mod.OPS = orig_ops

    def delete_task_schedule(self, req: dict[str, Any]) -> dict[str, Any]:
        orig_ops = mhttp_mod.OPS
        try:
            mhttp_mod.OPS = self.ops_memory_dir
            ok = mhttp_mod.delete_schedule(str(req.get("id") or ""))
            return {"ok": ok, "error": "" if ok else "周期规则不存在"}
        finally:
            mhttp_mod.OPS = orig_ops

    def run_task_schedule_now(self, req: dict[str, Any]) -> dict[str, Any]:
        orig_ops = mhttp_mod.OPS
        try:
            mhttp_mod.OPS = self.ops_memory_dir
            res = mhttp_mod.run_schedule_now(str(req.get("id") or ""), triggered_by="boss")
            return {"ok": True, **res}
        except LookupError as e:
            return {"ok": False, "error": str(e)}
        finally:
            mhttp_mod.OPS = orig_ops

    # ---------- 本机 ↔ 云端母仓加密增量同步 ----------
    def get_cloud_sync_status(self) -> dict[str, Any]:
        return csync.get_public_status(self.ops_memory_dir)

    def save_cloud_sync_config(self, req: dict[str, Any]) -> dict[str, Any]:
        return csync.update_settings(
            self.ops_memory_dir,
            remote_url=str(req.get("remote_url") or ""),
            token=str(req.get("token") or ""),
            include_external=bool(req.get("include_external", False)),
        )

    def test_cloud_sync(self, req: dict[str, Any]) -> dict[str, Any]:
        cfg = csync.load_config(self.ops_memory_dir)
        url = str(req.get("remote_url") or cfg.get("remote_url") or "").strip()
        tok = str(req.get("token") or "").strip()
        if not tok or "****" in tok:
            tok = str(cfg.get("token") or "")
        return csync.test_remote_connection(url, tok)

    def run_cloud_sync(self, direction: str = "both") -> dict[str, Any]:
        d = str(direction or "both").strip().lower()
        res = csync.sync_bidirectional(self.db_path, self.ops_memory_dir, self.workspaces_dir, direction=d)
        if res.get("ok"):
            self._append_ops_audit(
                "cloud_sync",
                agent="owner",
                path="/api/cloud_sync/run",
                detail=f"dir={d} ins={res.get('inserted', res.get('sessions_inserted', 0))} ws={res.get('workspace_files_pulled', 0)}",
            )
            self._cache_mtime = -1.0
        return res

    def export_encrypted_vault(self, passphrase: str, *, include_workspaces: bool = True) -> tuple[bytes, dict[str, Any]]:
        data, manifest = vcrypto.export_encrypted_vault(
            db_path=self.db_path,
            ops_dir=self.ops_memory_dir,
            workspaces_dir=self.workspaces_dir,
            passphrase=passphrase,
            include_workspaces=include_workspaces,
        )
        self._append_ops_audit("vault_export", agent="owner", path="/api/vault/export", detail=f"files={manifest['file_count']} bytes={manifest['encrypted_bytes']}")
        return data, manifest

    def restore_encrypted_vault(self, vault_bytes: bytes, passphrase: str, *, dry_run: bool = False) -> dict[str, Any]:
        res = vcrypto.restore_encrypted_vault(
            vault_bytes,
            passphrase=passphrase,
            db_path=self.db_path,
            ops_dir=self.ops_memory_dir,
            workspaces_dir=self.workspaces_dir,
            dry_run=dry_run,
        )
        if not dry_run and res.get("ok"):
            self._cache_mtime = -1.0
            self._append_ops_audit("vault_restore", agent="owner", path="/api/vault/restore", detail=f"files={res.get('restored_files',0)} ws={res.get('restored_workspace_files',0)}")
        return res

    # ---------- 商业级内置 Web 登录与 HttpOnly 会话 Cookie ----------
    def web_auth_enabled(self) -> bool:
        if os.environ.get("TRUEMEM_WEB_AUTH", "").strip() in ("1", "true", "yes"):
            return True
        return (self.ops_memory_dir / "owner_auth.json").exists()

    def _session_secret(self) -> bytes:
        p = self.ops_memory_dir / "session_secret.key"
        if p.exists():
            try:
                raw = p.read_text(encoding="utf-8").strip()
                if len(raw) >= 32:
                    return raw.encode("utf-8")
            except OSError:
                pass
        sec = secrets.token_hex(32)
        self.ops_memory_dir.mkdir(parents=True, exist_ok=True)
        p.write_text(sec, encoding="utf-8")
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        return sec.encode("utf-8")

    def _hash_password(self, password: str, salt_hex: str = "") -> tuple[str, str]:
        salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return salt.hex(), dk.hex()

    def get_web_auth_status(self) -> dict[str, Any]:
        auth_p = self.ops_memory_dir / "owner_auth.json"
        ht_path = os.environ.get("TRUEMEM_HTPASSWD_FILE", "").strip()
        has_ht = bool(ht_path and Path(ht_path).exists())
        has_owner = auth_p.exists()
        owner_user = ""
        if has_owner:
            data = self._ops_json("owner_auth.json", {})
            if isinstance(data, dict):
                owner_user = str(data.get("username") or "boss")
        return {
            "enabled": self.web_auth_enabled(),
            "needs_setup": self.web_auth_enabled() and (not has_owner) and (not has_ht),
            "username": owner_user or "boss",
            "has_legacy_htpasswd": has_ht,
        }

    def setup_owner_auth(self, username: str, password: str) -> dict[str, Any]:
        auth_p = self.ops_memory_dir / "owner_auth.json"
        if auth_p.exists():
            return {"ok": False, "error": "管理员账号已初始化，请直接登录"}
        u = str(username or "boss").strip()[:32]
        pw = str(password or "")
        if not u or len(pw) < 8:
            return {"ok": False, "error": "用户名不能为空，且密码长度至少 8 位"}
        salt_hex, dk_hex = self._hash_password(pw)
        self._save_ops_json(
            "owner_auth.json",
            {
                "username": u,
                "salt": salt_hex,
                "pbkdf2_sha256": dk_hex,
                "iterations": 200_000,
                "created_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            },
        )
        self._append_ops_audit("web_auth_setup", agent=u, path="/api/auth/setup", detail="initialized")
        return {"ok": True, "username": u}

    def verify_owner_login(self, username: str, password: str, token_in: str = "") -> tuple[bool, str]:
        tok_c = str(token_in or "").strip()
        if tok_c:
            toks = self._ops_json("agent_tokens.json", {})
            if isinstance(toks, dict):
                for bn in ("boss", "master"):
                    bt = str(toks.get(bn) or "")
                    if bt and hmac.compare_digest(tok_c.encode("utf-8"), bt.encode("utf-8")):
                        return True, bn
            return False, "boss 钥匙无效"

        u = str(username or "").strip()
        pw = str(password or "")
        if not u or not pw:
            return False, "请输入用户名和密码"

        auth_p = self.ops_memory_dir / "owner_auth.json"
        if auth_p.exists():
            rec = self._ops_json("owner_auth.json", {})
            if isinstance(rec, dict) and str(rec.get("username") or "").lower() == u.lower():
                _, dk = self._hash_password(pw, str(rec.get("salt") or ""))
                if hmac.compare_digest(dk.encode("ascii"), str(rec.get("pbkdf2_sha256") or "").encode("ascii")):
                    return True, str(rec.get("username") or u)
            # Per-Bot QA 演练沙箱动态口令（仅在空间开启 QA 沙箱时生效，2 小时自动过期，零明文落盘）
            if mhttp_mod.is_qa_sandbox_enabled(self.ops_memory_dir):
                sso_map = self._ops_json("qa_sso_tickets.json", {})
                if isinstance(sso_map, dict):
                    qa_entry = sso_map.get(u.lower())
                    if (
                        isinstance(qa_entry, dict)
                        and time.time() < float(qa_entry.get("exp") or 0)
                        and qa_entry.get("salt")
                        and qa_entry.get("pbkdf2_sha256")
                    ):
                        _, dk_sso = self._hash_password(pw, str(qa_entry.get("salt") or ""))
                        if hmac.compare_digest(dk_sso.encode("ascii"), str(qa_entry.get("pbkdf2_sha256") or "").encode("ascii")):
                            return True, str(qa_entry.get("username") or u.lower())
            # 临时可随时吊销的前端质检通行证（ops_memory/qa_guest_pass.json，到期自动失效，严禁读取/轮换任何钥匙）
            qa_rec = self._ops_json("qa_guest_pass.json", {})
            if (
                isinstance(qa_rec, dict)
                and qa_rec.get("username")
                and str(qa_rec.get("username") or "").lower() == u.lower()
                and time.time() < float(qa_rec.get("exp") or 0)
            ):
                _, dk_qa = self._hash_password(pw, str(qa_rec.get("salt") or ""))
                if hmac.compare_digest(dk_qa.encode("ascii"), str(qa_rec.get("pbkdf2_sha256") or "").encode("ascii")):
                    return True, "qa_tester"
            return False, "用户名或密码错误"

        # 无缝兼容旧 Nginx .htpasswd：首次登录校验通过后自动升级为 PBKDF2 owner_auth.json
        ht_path = os.environ.get("TRUEMEM_HTPASSWD_FILE", "").strip()
        if ht_path and Path(ht_path).exists():
            try:
                cp = subprocess.run(
                    ["htpasswd", "-vb", ht_path, u, pw],
                    capture_output=True,
                    timeout=5,
                    check=False,
                )
                if cp.returncode == 0:
                    salt_hex, dk_hex = self._hash_password(pw)
                    self._save_ops_json(
                        "owner_auth.json",
                        {
                            "username": u,
                            "salt": salt_hex,
                            "pbkdf2_sha256": dk_hex,
                            "iterations": 200_000,
                            "migrated_from_htpasswd": True,
                            "created_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                        },
                    )
                    return True, u
            except Exception:
                pass
        return False, "用户名或密码错误"

    def is_qa_sandbox_user(self, username: str) -> bool:
        u = str(username or "").strip().lower()
        return u.startswith("qa_") and u != "qa_tester"

    def is_qa_guest_active(self, username: str = "qa_tester") -> bool:
        u = str(username or "qa_tester").strip().lower()
        now_t = time.time()
        if u == "qa_tester":
            qa_rec = self._ops_json("qa_guest_pass.json", {})
            return bool(isinstance(qa_rec, dict) and qa_rec.get("username") and now_t < float(qa_rec.get("exp") or 0))
        if u.startswith("qa_"):
            if not mhttp_mod.is_qa_sandbox_enabled(self.ops_memory_dir):
                return False
            sso_map = self._ops_json("qa_sso_tickets.json", {})
            ent = sso_map.get(u) if isinstance(sso_map, dict) else None
            return bool(isinstance(ent, dict) and now_t < float(ent.get("exp") or 0))
        return False

    def verify_qa_sso_ticket(self, ticket: str) -> tuple[bool, str]:
        """校验由 MCP 工具 archive_get_qa_login_link 签发的 2 小时免密登录票据（须空间显式开启 QA 演练沙箱）。"""
        if not mhttp_mod.is_qa_sandbox_enabled(self.ops_memory_dir):
            return False, ""
        tk = str(ticket or "").strip()
        if not tk or len(tk) < 16:
            return False, ""
        tk_sha = hashlib.sha256(tk.encode("utf-8")).hexdigest()
        sso_map = self._ops_json("qa_sso_tickets.json", {})
        if not isinstance(sso_map, dict):
            return False, ""
        now_t = time.time()
        for qa_user, ent in sso_map.items():
            if not isinstance(ent, dict) or now_t >= float(ent.get("exp") or 0):
                continue
            stored = str(ent.get("ticket_sha256") or "")
            if stored and hmac.compare_digest(tk_sha.encode("ascii"), stored.encode("ascii")):
                return True, str(ent.get("username") or qa_user)
        return False, ""

    def handle_qa_sandbox_post(self, path: str, body: dict[str, Any], qa_user: str) -> tuple[int, dict[str, Any]]:
        """QA 演练沙箱 POST 拦截器：真实校验输入并返回真实结构响应，驱动全站前端流转测试，但绝不改动任何生产文件！"""
        self._append_ops_audit("qa_sandbox_dry_run", agent=qa_user, path=path, status=200, detail=f"keys={sorted(body.keys())[:6]}")
        if path in ("/api/vault/export", "/api/vault/restore", "/api/connectors/upload", "/api/connectors/upload_chunk", "/api/cloud_sync/config", "/api/cloud_sync/run", "/api/pr/mirror-batch"):
            return HTTPStatus.FORBIDDEN, {"ok": False, "qa_sandbox": True, "error": "QA 演练沙箱禁止整库导出、覆盖还原、文件上传、云同步改配与代码镜像覆写"}
        if path == "/api/pr/validate":
            try:
                res = self.validate_pr_submission(body)
                res["qa_sandbox"] = True
                return HTTPStatus.OK, res
            except Exception as exc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "qa_sandbox": True, "error": str(exc)}
        if path == "/api/bots/connection":
            ag = str(body.get("agent") or body.get("name") or "qa-demo").strip()
            pub_base = str(os.environ.get("TRUEMEM_PUBLIC_URL") or "http://127.0.0.1:8765").strip().rstrip("/")
            return HTTPStatus.OK, {
                "ok": True,
                "qa_sandbox": True,
                "dry_run": True,
                "agent": ag,
                "token": "tm_qa_sandbox_masked_****",
                "pair_code": "QA-000000",
                "mcp_url": f"{pub_base}/mcp",
                "relay_url": f"{pub_base}/relay",
                "note": "QA 演练沙箱脱敏展示：不暴露任何真实钥匙",
            }
        if path == "/api/tasks/action":
            tid = str(body.get("id") or "").strip()
            act = str(body.get("action") or "").strip()
            if not tid or not act:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "缺少工单 id 或 action"}
            return HTTPStatus.OK, {
                "ok": True,
                "qa_sandbox": True,
                "dry_run": True,
                "ticket": {"id": tid, "state": "done" if act in ("approve", "close", "resolve_boss") else "open"},
                "bus_event_id": "evt_qa_sandbox_dry_run",
            }
        if path == "/api/tasks/create":
            title = str(body.get("title") or "").strip()
            goal = str(body.get("goal") or "").strip()
            acc = str(body.get("acceptance") or "").strip()
            if not title or not goal or not acc:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "事项、目标、验收标准均为必填项"}
            return HTTPStatus.OK, {
                "ok": True,
                "qa_sandbox": True,
                "dry_run": True,
                "ticket": {"id": "TK-QADRY1", "to": str(body.get("to") or "all"), "title": title, "state": "open"},
            }
        if path == "/api/proactive/card_action":
            cid = str(body.get("card_id") or "").strip()
            atype = str(body.get("action_type") or "").strip()
            if not cid or not atype:
                return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "缺少 card_id 或 action_type"}
            return HTTPStatus.OK, {
                "ok": True,
                "qa_sandbox": True,
                "dry_run": True,
                "card": {"card_id": cid, "status": "dispatched" if atype == "dispatch_ticket" else "decided"},
                "ticket": {"id": "TK-QADRY2", "to": str(body.get("target_bot") or "all")},
                "adopted": {"rule_id": "R-QADRY"},
            }
        if path == "/api/bots/reset-pair":
            return HTTPStatus.OK, {"ok": True, "qa_sandbox": True, "dry_run": True, "agent": str(body.get("name") or ""), "pair_code": "QA-000000"}
        if path == "/api/bots/rotate-token":
            return HTTPStatus.OK, {"ok": True, "qa_sandbox": True, "dry_run": True, "agent": str(body.get("name") or ""), "token": "tm_qa_sandbox_masked_****"}
        if path.startswith("/api/bots/"):
            return HTTPStatus.OK, {"ok": True, "qa_sandbox": True, "dry_run": True, "agent": str(body.get("name") or body.get("agent") or "qa-bot")}
        return HTTPStatus.OK, {"ok": True, "qa_sandbox": True, "dry_run": True, "note": "QA 演练沙箱模拟执行成功，未改动生产数据"}

    def issue_qa_guest_pass(self, password: str, *, ttl_hours: int = 48, username: str = "qa_tester") -> dict[str, Any]:
        salt_hex, dk_hex = self._hash_password(password)
        exp = time.time() + max(1, int(ttl_hours)) * 3600
        rec = {
            "username": str(username or "qa_tester").strip()[:32],
            "salt": salt_hex,
            "pbkdf2_sha256": dk_hex,
            "exp": exp,
            "expires_at": wfs.now_cst_str(),
        }
        self._save_ops_json("qa_guest_pass.json", rec)
        self._append_ops_audit("qa_guest_issue", agent="boss", path="qa_guest_pass", detail=f"user={rec['username']} ttl_h={ttl_hours}")
        return {"ok": True, "username": rec["username"], "exp": exp}

    def issue_session_cookie_value(self, username: str, ttl_sec: int = 7 * 86400) -> str:
        exp = int(time.time()) + ttl_sec
        u_enc = urllib.parse.quote(str(username or ""), safe="")
        payload = f"{u_enc}|{exp}"
        sig = hmac.new(self._session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        return f"{payload}|{sig}"

    def verify_session_cookie_value(self, val: str) -> str:
        parts = str(val or "").split("|")
        if len(parts) != 3:
            return ""
        user_enc, exp_s, sig = parts
        try:
            if int(exp_s) < int(time.time()):
                return ""
        except ValueError:
            return ""
        payload = f"{user_enc}|{exp_s}"
        expected = hmac.new(self._session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
        if hmac.compare_digest(sig.encode("ascii"), expected.encode("ascii")):
            return urllib.parse.unquote(user_enc)
        return ""

    def create_task_ticket(self, req: dict[str, Any]) -> dict[str, Any]:
        to_c = str(req.get("to") or "").strip()[:40]
        title_c = pii.sanitize_text(str(req.get("title") or "").strip()[:120], redact_pii=False, fix_homophone=False)
        status_c = pii.sanitize_text(str(req.get("status_text") or "").strip()[:800], redact_pii=False, fix_homophone=False)
        goal_c = pii.sanitize_text(str(req.get("goal") or "").strip()[:600], redact_pii=False, fix_homophone=False)
        acc_c = pii.sanitize_text(str(req.get("acceptance") or "").strip()[:600], redact_pii=False, fix_homophone=False)
        ref_c = str(req.get("ticket_ref") or "").strip()[:40]
        prio = str(req.get("priority") or "normal").strip().lower()
        if prio not in ("normal", "high", "urgent"):
            prio = "normal"
        rev_c = str(req.get("reviewer") or "").strip()[:32]
        dept_c = str(req.get("department") or "").strip()[:40]
        if not to_c or not title_c or not goal_c or not acc_c:
            return {"ok": False, "error": "收件员工、事项、目标、验收标准均为必填项"}
        if not dept_c:
            meta = self._ops_json("member_meta.json", {})
            if isinstance(meta, dict):
                m = meta.get(to_c.lower())
                if isinstance(m, dict):
                    dept_c = str(m.get("department") or "").strip()[:40]
        now = wfs.now_cst_str()
        tid = "TK-" + secrets.token_hex(3).upper()
        item = {
            "id": tid,
            "to": to_c,
            "title": title_c,
            "status_text": status_c,
            "goal": goal_c,
            "acceptance": acc_c,
            "ticket_ref": ref_c,
            "priority": prio,
            "reviewer": rev_c,
            "department": dept_c,
            "state": "open",
            "created_by": "boss",
            "created_at": now,
            "updated_at": now,
            "claimed_at": "",
            "doc_session_id": "",
            "result": "",
            "evidence": "",
            "history": [{"ts": now, "by": "boss", "state": "open", "note": "老板在任务大厅派发工单"}],
            "masked_secrets": False,
        }
        tks_raw = self._ops_json("tickets.json", [])
        items = [x for x in tks_raw if isinstance(x, dict)] if isinstance(tks_raw, list) else []
        items.append(item)
        self._save_ops_json("tickets.json", items)
        self._append_ops_audit("ticket_create", agent="boss", path="/api/tasks/create", detail=f"id={tid} to={to_c}")
        return {"ok": True, "ticket": item}

    def act_on_task_ticket(self, req: dict[str, Any]) -> dict[str, Any]:
        tid = str(req.get("id") or "").strip()
        act = str(req.get("action") or "").strip().lower()
        note = pii.sanitize_text(str(req.get("note") or "").strip()[:500], redact_pii=False, fix_homophone=False)
        if not tid or not act:
            return {"ok": False, "error": "缺少工单 ID 或操作类型"}
        tks_raw = self._ops_json("tickets.json", [])
        items = [x for x in tks_raw if isinstance(x, dict)] if isinstance(tks_raw, list) else []
        target = next((x for x in items if str(x.get("id")) == tid), None)
        if target is None:
            return {"ok": False, "error": "工单不存在"}
        now = wfs.now_cst_str()
        hist = target.get("history") if isinstance(target.get("history"), list) else []
        if act == "approve":
            target["state"] = "done"
            msg = f"老板验收通过{('：' + note) if note else ''}"
            if note:
                target["result"] = (str(target.get("result") or "") + f"\n[老板验收] {note}").strip()[:800]
        elif act == "reject":
            target["state"] = "open"
            msg = f"老板打回重做{('：' + note) if note else ''}"
            target["result"] = f"[打回意见] {note or '请按验收标准补充修改后重新提交'}"
        elif act == "resolve_boss":
            target["state"] = "done" if str(target.get("to") or "").lower() == "boss" else "in_progress"
            msg = f"老板批示放行{('：' + note) if note else ''}"
            target["result"] = f"[老板批示] {note or '已批准放行，请按目标继续推进'}"
        elif act == "close":
            target["state"] = "done"
            msg = f"老板直接关闭{('：' + note) if note else ''}"
            if note:
                target["result"] = note
        elif act == "block":
            target["state"] = "blocked"
            msg = f"标记阻塞{('：' + note) if note else ''}"
            if note:
                target["result"] = note
        elif act == "approve_cleanup":
            c_targets = target.get("cleanup_targets") if isinstance(target.get("cleanup_targets"), list) else []
            sids = [str(x.get("session_id") or "").strip() for x in c_targets if isinstance(x, dict) and str(x.get("session_id") or "").strip()]
            hidden_cnt = 0
            if sids and self.db_path.exists():
                with astore.ArchiveStore(self.db_path, read_only=False) as rw:
                    for sid in sids:
                        cur = rw.conn.execute(
                            "UPDATE sessions SET source_bucket = 'trash' WHERE session_id = ? AND COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash')",
                            (sid,),
                        )
                        hidden_cnt += int(cur.rowcount or 0)
                    rw.commit()
            target["state"] = "done"
            msg = f"老板已批准移入回收站（软隐藏 {hidden_cnt} 条，原文永久可恢复）{('：' + note) if note else ''}"
            target["result"] = msg
            self._append_ops_audit("cleanup_approved", agent="boss", path="/api/tasks/action", detail=f"id={tid} hidden={hidden_cnt}")
        elif act == "reject_cleanup":
            target["state"] = "done"
            msg = f"老板驳回清理提议，全部数据永久保留{('：' + note) if note else ''}"
            target["result"] = msg
        elif act == "reassign":
            new_to = str(req.get("to") or "").strip()[:40]
            if not new_to:
                return {"ok": False, "error": "改派目标员工不能为空"}
            target["to"] = new_to
            target["state"] = "open"
            msg = f"老板改派给 {new_to}{('：' + note) if note else ''}"
        else:
            return {"ok": False, "error": f"不支持的工单操作：{act}"}
        target["updated_at"] = now
        target["updated_by"] = "boss"
        hist.append({"ts": now, "by": "boss", "state": target["state"], "note": msg[:180]})
        target["history"] = hist[-20:]
        self._save_ops_json("tickets.json", items)
        self._append_ops_audit("ticket_update", agent="boss", path="/api/tasks/action", detail=f"id={tid} act={act} state={target['state']}")
        # v6.4.0: Real-time TBP v1 Bus linkage so Boss's click immediately notifies/wakes the target Bot & mirrors to /relay
        bus_ev_id = ""
        try:
            import agent_bus as abus

            toks_d = self._ops_json("agent_tokens.json", {})
            known_m = list(toks_d.keys()) if isinstance(toks_d, dict) else None
            t_to = str(target.get("to") or "").strip()
            t_by = str(target.get("created_by") or "").strip()
            coord_fb = wfs.resolve_coordinator_recipient(self.ops_memory_dir, fallback="boss")
            notify_dest = t_to if t_to.lower() not in ("", *wfs.OWNER_ROLES) else (t_by if t_by.lower() not in ("", *wfs.OWNER_ROLES) else coord_fb)
            wake_act = act in ("reject", "resolve_boss", "reassign")
            bres = abus.send_bus_event(
                self.ops_memory_dir,
                sender="boss",
                to=[notify_dest],
                intent="request" if wake_act else "notify",
                topic=f"[老板批示 · {tid}] {msg[:60]}",
                message=f"工单 {tid}（{str(target.get('title') or '')[:60]}）状态已由老板更新为 {target['state']}。\n批示：{msg}",
                thread_id=f"tk_{tid.lower()}",
                known_members=known_m,
                fire_webhooks=True,
            )
            bus_ev_id = str((bres.get("event") or {}).get("event_id") or "")
            # Also mirror Boss's decision into live /relay stream so the whole team sees it
            if self.db_path.exists():
                relay_txt = f"@{notify_dest} [老板批示 · {tid}] {msg} [bus:{bus_ev_id}]"
                sid_r = "relay_" + hashlib.sha256((now + tid + act).encode("utf-8")).hexdigest()[:16]
                with astore.ArchiveStore(self.db_path, read_only=False) as rw:
                    rw.upsert_session(session_id=sid_r, source_platform="boss", source_bucket="relay", date_str=now[:10], title=relay_txt[:40], turn_count=1)
                    rw.append_session_messages(sid_r, [{"turn_no": 1, "role": "document", "ts": now, "content": f"[boss] {relay_txt}"}])
                    rw.commit()
                abus.publish_sse("relay_msg", {"who": "boss", "ts": now, "text": relay_txt, "bus_event_id": bus_ev_id, "bus_state": "queued" if wake_act else "delivered"})
        except Exception:
            pass
        return {"ok": True, "ticket": target, "bus_event_id": bus_ev_id}

    def manage_bot(self, action: str, req: dict[str, Any]) -> dict[str, Any]:
        valid_scopes = ("memory:read", "memory:write", "ticket:access", "relay:access")
        default_scopes = ["memory:read", "memory:write", "ticket:access"]
        toks = self._ops_json("agent_tokens.json", {})
        toks = toks if isinstance(toks, dict) else {}
        meta = wfs.load_merged_member_meta(self.ops_memory_dir)
        pair_raw = self._ops_json("pair.json", [])
        items = pair_raw if isinstance(pair_raw, list) else ([pair_raw] if isinstance(pair_raw, dict) and pair_raw else [])

        def _make_tok(n: str) -> str:
            slug = "".join(c for c in n if c.isascii() and c.isalnum())[:16] or ("bot" + secrets.token_hex(3))
            return f"tm_{slug}_{secrets.token_urlsafe(24)}"

        name = str(req.get("name") or "").strip().lower()
        if action in ("create", "add"):
            if not name or not all(c.isalnum() or c in "-_" for c in name):
                return {"ok": False, "error": "名字只能包含中英文、数字、- 或 _"}
            role = str(req.get("role") or "").strip()[:160]
            dtype = str(req.get("device_type") or "mcp_remote").strip()
            if dtype not in ("mcp_remote", "local_pc", "hardware"):
                dtype = "mcp_remote"
            tier = str(req.get("tier") or "executor").strip().lower()
            if tier not in ("executor", "reviewer", "coordinator", "owner", "boss"):
                tier = "executor"
            department = str(req.get("department") or "").strip()[:40]
            dept_peer_read = bool(req.get("dept_peer_read", False))
            conn_depts = self._clean_str_list(req.get("connected_departments"))
            conn_bots = [x.lower() for x in self._clean_str_list(req.get("connected_bots"))]
            try:
                exp_chk = max(0, min(int(req.get("expected_checkin_hours", 24)), 720))
            except Exception:
                exp_chk = 24
            raw_sc = req.get("scopes")
            scopes = [str(s) for s in raw_sc if str(s) in valid_scopes] if isinstance(raw_sc, list) else list(default_scopes)
            scopes = list(dict.fromkeys(scopes))
            is_new = name not in toks
            if is_new:
                toks[name] = _make_tok(name)
                self._save_ops_json("agent_tokens.json", toks)
            now_s = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            meta[name] = {
                "role": role,
                "tier": tier,
                "department": department,
                "dept_peer_read": dept_peer_read,
                "connected_departments": conn_depts,
                "connected_bots": conn_bots,
                "expected_checkin_hours": exp_chk,
                "device_type": dtype,
                "scopes": scopes,
                "created_at": now_s,
            }
            self._save_ops_json("member_meta.json", meta)
            pair_code = ""
            if "relay:access" in scopes:
                ex = [x for x in items if isinstance(x, dict) and str(x.get("agent")).lower() == name]
                if ex:
                    pair_code = str(ex[0]["code"])
                else:
                    pair_code = "".join(secrets.choice("0123456789") for _ in range(8))
                    items.append({"code": pair_code, "agent": name, "exp": time.time() + 86400})
                    self._save_ops_json("pair.json", items)
            self._append_ops_audit("member_add", agent="owner", path="/api/bots/create", detail=f"target={name} dept={department} tier={tier} scopes={','.join(scopes)}")
            out: dict[str, Any] = {
                "ok": True,
                "agent": name,
                "role": role,
                "tier": tier,
                "department": department,
                "dept_peer_read": dept_peer_read,
                "connected_departments": conn_depts,
                "connected_bots": conn_bots,
                "expected_checkin_hours": exp_chk,
                "device_type": dtype,
                "scopes": scopes,
                "pair_code": pair_code,
            }
            if is_new:
                out["token"] = toks[name]
            return out

        if action == "update":
            if not name or name not in toks:
                return {"ok": False, "error": "成员不存在"}
            prev = meta.get(name) if isinstance(meta.get(name), dict) else {}
            raw_sc = req.get("scopes")
            scopes = [str(s) for s in raw_sc if str(s) in valid_scopes] if isinstance(raw_sc, list) else prev.get("scopes", default_scopes)
            role = str(req.get("role", prev.get("role", ""))).strip()[:160]
            dtype = str(req.get("device_type", prev.get("device_type", "mcp_remote"))).strip()
            tier = str(req.get("tier", prev.get("tier", "executor"))).strip().lower()
            if tier not in ("executor", "reviewer", "coordinator", "owner", "boss"):
                tier = "executor"
            department = str(req.get("department", prev.get("department", ""))).strip()[:40]
            dept_peer_read = bool(req.get("dept_peer_read", prev.get("dept_peer_read", False)))
            conn_depts = self._clean_str_list(req["connected_departments"]) if "connected_departments" in req else self._clean_str_list(prev.get("connected_departments"))
            conn_bots = [x.lower() for x in (self._clean_str_list(req["connected_bots"]) if "connected_bots" in req else self._clean_str_list(prev.get("connected_bots")))]
            try:
                exp_chk = max(0, min(int(req.get("expected_checkin_hours", prev.get("expected_checkin_hours", 24))), 720))
            except Exception:
                exp_chk = 24
            sched_mode = str(req.get("schedule_mode", prev.get("schedule_mode", ""))).strip().lower()
            if sched_mode not in ("polling_30m", "on_demand"):
                sched_mode = "on_demand" if (exp_chk == 0 or tier in ("coordinator", "owner", "boss")) else "polling_30m"
            caps = [x.lower() for x in (self._clean_str_list(req["capabilities"]) if "capabilities" in req else self._clean_str_list(prev.get("capabilities")))]
            webhook_url = str(req.get("webhook_url", prev.get("webhook_url", ""))).strip()[:400]
            meta[name] = {
                "role": role,
                "tier": tier,
                "department": department,
                "dept_peer_read": dept_peer_read,
                "connected_departments": conn_depts,
                "connected_bots": conn_bots,
                "capabilities": caps,
                "expected_checkin_hours": exp_chk,
                "schedule_mode": sched_mode,
                "device_type": dtype,
                "webhook_url": webhook_url,
                "scopes": list(dict.fromkeys(scopes)),
                "created_at": prev.get("created_at") or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
            }
            self._save_ops_json("member_meta.json", meta)
            self._append_ops_audit("member_update", agent="owner", path="/api/bots/update", detail=f"target={name} dept={department} tier={tier} scopes={','.join(scopes)}")
            return {
                "ok": True,
                "agent": name,
                "scopes": scopes,
                "role": role,
                "tier": tier,
                "department": department,
                "dept_peer_read": dept_peer_read,
                "connected_departments": conn_depts,
                "connected_bots": conn_bots,
                "expected_checkin_hours": exp_chk,
            }

        if action == "revoke":
            if not name or name in ("boss", "master"):
                return {"ok": False, "error": "不能吊销 boss / master"}
            toks.pop(name, None); self._save_ops_json("agent_tokens.json", toks)
            new_items = [x for x in items if not (isinstance(x, dict) and str(x.get("agent")).lower() == name)]
            if len(new_items) != len(items): self._save_ops_json("pair.json", new_items)
            revoked_meta = meta.pop(name, None)
            if revoked_meta is not None: self._save_ops_json("member_meta.json", meta)
            from plugins.org_proactive.bot_offboard_hook import on_bot_revoked
            offboard = on_bot_revoked(self.ops_memory_dir, name, meta_snapshot=revoked_meta)
            self._append_ops_audit("member_revoke", agent="owner", path="/api/bots/revoke", detail=f"target={name}")
            return {"ok": True, "agent": name, "offboard": offboard}

        if action == "reset-pair":
            if not name or name not in toks:
                return {"ok": False, "error": "成员不存在"}
            code = "".join(secrets.choice("0123456789") for _ in range(8))
            new_items = [x for x in items if not (isinstance(x, dict) and str(x.get("agent")).lower() == name)]
            new_items.append({"code": code, "agent": name, "exp": time.time() + 10 * 365 * 86400})
            self._save_ops_json("pair.json", new_items)
            self._append_ops_audit("pair_reset", agent="owner", path="/api/bots/reset-pair", detail=f"target={name}")
            return {"ok": True, "agent": name, "pair_code": code}

        if action == "connection":
            if not name or name not in toks:
                return {"ok": False, "error": "成员不存在"}
            tok_val = str(toks.get(name) or "")
            masked = (f"{tok_val[:8]}****{tok_val[-4:]}" if len(tok_val) > 14 else "****") if tok_val else ""
            m = meta.get(name) if isinstance(meta.get(name), dict) else {}
            scopes = m.get("scopes") if isinstance(m.get("scopes"), list) else ["memory:read", "memory:write", "ticket:access", "relay:access"]
            tier = "boss" if name in ("boss", "master") else str(m.get("tier") or "reviewer")
            dept = "总办" if name in ("boss", "master") else str(m.get("department") or "")
            now_t = time.time()
            pair_code = ""
            for it in items:
                if isinstance(it, dict) and str(it.get("agent") or "").lower() == name and it.get("code") and now_t < float(it.get("exp") or 0):
                    pair_code = str(it["code"])
                    break
            reveal = bool(req.get("reveal", False))
            res: dict[str, Any] = {
                "ok": True,
                "agent": name,
                "role": str(m.get("role") or ""),
                "tier": tier,
                "department": dept,
                "expected_checkin_hours": int(m.get("expected_checkin_hours") or 24),
                "scopes": scopes,
                "pair_code": pair_code,
                "token_masked": masked,
                "can_rotate": name not in ("boss", "master"),
            }
            if reveal:
                res["token"] = tok_val
                self._append_ops_audit("token_view", agent="owner", path="/api/bots/connection", detail=f"target={name}")
            return res

        if action == "rotate-token":
            if not name or name not in toks:
                return {"ok": False, "error": "成员不存在"}
            if name in ("boss", "master"):
                return {"ok": False, "error": "boss / master 主钥匙不可在网页直接轮换，避免误锁管理员"}
            new_tok = _make_tok(name)
            toks[name] = new_tok
            self._save_ops_json("agent_tokens.json", toks)
            m = meta.get(name) if isinstance(meta.get(name), dict) else {}
            scopes = m.get("scopes") if isinstance(m.get("scopes"), list) else ["memory:read", "memory:write", "ticket:access", "relay:access"]
            self._append_ops_audit("token_rotate", agent="owner", path="/api/bots/rotate-token", detail=f"target={name}")
            return {"ok": True, "agent": name, "token": new_tok, "scopes": scopes}

        if action == "beam-phone":
            if not name or name not in toks:
                return {"ok": False, "error": "成员不存在"}
            tok_val = str(toks.get(name) or "")
            if not tok_val:
                return {"ok": False, "error": "该工位暂无有效钥匙"}
            default_origin = str(os.environ.get("TRUEMEM_PUBLIC_URL") or "http://127.0.0.1:8765").strip().rstrip("/")
            origin = str(req.get("origin") or default_origin).strip().rstrip("/")
            mcp_url = f"{origin}/mcp"
            boss_tok = str(toks.get("boss") or "")
            label = f"{name} 连接钥匙"
            # 云端双进程模式下优先把密传写入 8766 (mcp_http_server)，保证手机访问 /drop?c=... 与 /relay 同进程秒领
            mcp_local_port = int(os.environ.get("TRUEMEM_MCP_LOCAL_PORT", "8766"))
            if boss_tok:
                try:
                    import urllib.request as _ureq

                    pub_host = urllib.parse.urlparse(origin).netloc or "127.0.0.1:8765"
                    req_d = _ureq.Request(
                        f"http://127.0.0.1:{mcp_local_port}/api/v1/drop",
                        data=json.dumps(
                            {
                                "content": tok_val,
                                "label": label,
                                "target_agent": name,
                                "mcp_url": mcp_url,
                                "ttl_seconds": 600,
                                "max_reads": 2,
                            },
                            ensure_ascii=False,
                        ).encode("utf-8"),
                        headers={
                            "Content-Type": "application/json; charset=utf-8",
                            "Authorization": f"Bearer {boss_tok}",
                            "Host": pub_host,
                            "X-Forwarded-Proto": "https" if origin.startswith("https://") else "http",
                        },
                        method="POST",
                    )
                    with _ureq.urlopen(req_d, timeout=3) as resp_d:
                        res_d = json.loads(resp_d.read().decode("utf-8"))
                        if res_d.get("ok"):
                            self._append_ops_audit("secret_drop_beam", agent="owner", path="/api/bots/beam-phone", detail=f"target={name} via=mcp")
                            return res_d
                except Exception:
                    pass
            summary = abus.create_secret_drop(
                sender="boss",
                content=tok_val,
                label=label,
                target_agent=name,
                mcp_url=mcp_url,
                ttl_seconds=600,
                max_reads=2,
            )
            drop_url = f"{origin}/drop?c={summary['code']}"
            qr_svg = abus.generate_qr_svg(drop_url, px=196)
            self._append_ops_audit("secret_drop_beam", agent="owner", path="/api/bots/beam-phone", detail=f"target={name} via=local")
            return {"ok": True, **summary, "url": drop_url, "qr_svg": qr_svg}

        return {"ok": False, "error": f"不支持的操作：{action}"}

    # ==================== V5.9: 每 Bot 真实子仓文件夹、按目录授权与一键汇入历史年轮 ====================

    def get_workspace_tree(self, bot: str, folder: str = "") -> dict[str, Any]:
        return wfs.list_workspace(self.workspaces_dir, self.ops_memory_dir, viewer="boss", target_bot=bot, folder=folder)

    def read_workspace_file(self, bot: str, rel_path: str) -> dict[str, Any]:
        return wfs.read_workspace_file(self.workspaces_dir, self.ops_memory_dir, viewer="boss", target_bot=bot, rel_path=rel_path)

    def write_workspace_file(self, bot: str, rel_path: str, content: str, *, append: bool = False, actor: str = "boss") -> dict[str, Any]:
        op = str(actor or "boss").strip() or "boss"
        res = wfs.write_workspace_file(self.workspaces_dir, self.ops_memory_dir, actor="boss", target_bot=bot, rel_path=rel_path, content=content, append=append)
        self._append_ops_audit("workspace_write", agent=op, path="/api/workspace/write", detail=f"{res['bot']}/{res['path']}")
        return res

    def mkdir_workspace(self, bot: str, folder: str, *, actor: str = "boss") -> dict[str, Any]:
        op = str(actor or "boss").strip() or "boss"
        res = wfs.mkdir_workspace(self.workspaces_dir, self.ops_memory_dir, actor="boss", target_bot=bot, folder=folder)
        self._append_ops_audit("workspace_mkdir", agent=op, path="/api/workspace/mkdir", detail=f"{res['bot']}/{res['folder']}")
        return res

    def list_workspace_grants(self) -> list[dict[str, Any]]:
        return wfs.load_folder_grants(self.ops_memory_dir)

    def save_workspace_grant(self, req: dict[str, Any], *, actor: str = "boss") -> dict[str, Any]:
        op = str(actor or "boss").strip() or "boss"
        rec = wfs.save_folder_grant(
            self.ops_memory_dir,
            owner=str(req.get("owner") or ""),
            folder=str(req.get("folder") or ""),
            grantee=str(req.get("grantee") or ""),
            mode=str(req.get("mode") or "read"),
            created_by=op,
        )
        self._append_ops_audit("workspace_grant", agent=op, path="/api/workspace/grants/save", detail=f"{rec['owner']}/{rec['folder']}->{rec['grantee']}({rec['mode']})")
        return {"ok": True, "grant": rec}

    def revoke_workspace_grant(self, req: dict[str, Any], *, actor: str = "boss") -> dict[str, Any]:
        op = str(actor or "boss").strip() or "boss"
        gid = str(req.get("id") or "").strip()
        ok = wfs.revoke_folder_grant(self.ops_memory_dir, gid)
        self._append_ops_audit("workspace_grant_revoke", agent=op, path="/api/workspace/grants/revoke", detail=f"id={gid}")
        return {"ok": ok}

    def ingest_workspaces(self, *, bot: str = "", force: bool = False, actor: str = "boss") -> dict[str, Any]:
        op = str(actor or "boss").strip() or "boss"
        res = wfs.ingest_workspaces_to_archive(self.workspaces_dir, self.ops_memory_dir, self.db_path, target_bot=bot, force=force)
        self._append_ops_audit("workspace_ingest", agent=op, path="/api/workspace/ingest", detail=f"ins={res['ingested']} upd={res['updated']} skip={res['skipped']}")
        return res

    # ==================== V6.6: 母仓原生 PR 代码协同流水线（[R-034]） ====================

    def list_pr_submissions(self) -> dict[str, Any]:
        return prp.list_pr_submissions(self.workspaces_dir)

    def validate_pr_submission(self, req: dict[str, Any]) -> dict[str, Any]:
        bot = str(req.get("bot") or "").strip()
        project = str(req.get("project") or "").strip()
        pr_name = str(req.get("pr_name") or req.get("pr") or "").strip()
        if not bot or not project or not pr_name:
            raise ValueError("缺少必填参数：bot、project、pr_name")
        return prp.validate_pr_submission(self.workspaces_dir, bot=bot, project_name=project, pr_name=pr_name)

    def mirror_pr_batch(self, req: dict[str, Any], *, actor: str = "boss") -> dict[str, Any]:
        """仅老板/总管可调用：将本地脱敏源码镜像批量写入 _public/代码仓/<project>/（全员只读）。"""
        op = str(actor or "boss").strip() or "boss"
        written = 0
        projects_done: list[str] = []
        readme = req.get("readme")
        if isinstance(readme, str) and readme.strip():
            wfs.write_workspace_file(
                self.workspaces_dir,
                self.ops_memory_dir,
                actor="boss",
                target_bot="_public",
                rel_path="代码仓/README.md",
                content=readme,
                append=False,
            )
            written += 1

        proj_items = req.get("projects")
        if not isinstance(proj_items, list):
            if req.get("project") and isinstance(req.get("files"), dict):
                proj_items = [{"project": req.get("project"), "files": req.get("files")}]
            else:
                proj_items = []

        for item in proj_items:
            if not isinstance(item, dict):
                continue
            proj = prp._safe_name(str(item.get("project") or ""), "项目名")
            files = item.get("files")
            if not isinstance(files, dict):
                continue
            keep_paths: set[str] = set()
            for rel, content in files.items():
                rel_s = wfs.normalize_rel_path(str(rel), allow_empty=False)
                if any(seg.startswith(".") for seg in rel_s.split("/")):
                    continue
                keep_paths.add(rel_s)
                cleaned, _ = prp._sanitize_mirror_content(str(content or ""))
                wfs.write_workspace_file(
                    self.workspaces_dir,
                    self.ops_memory_dir,
                    actor="boss",
                    target_bot="_public",
                    rel_path=f"代码仓/{proj}/{rel_s}",
                    content=cleaned,
                    append=False,
                )
                written += 1
            dst_proj_dir = self.workspaces_dir / "_public" / "代码仓" / proj
            prp.prune_stale_mirror_files(dst_proj_dir, keep_paths)
            if proj not in projects_done:
                projects_done.append(proj)

        if not (isinstance(readme, str) and readme.strip()) and projects_done:
            prp.refresh_public_code_readme(self.workspaces_dir)

        self._append_ops_audit(
            "pr_mirror_batch",
            agent=op,
            path="/api/pr/mirror-batch",
            detail=f"projects={','.join(projects_done)} files={written}",
        )
        return {"ok": True, "projects": projects_done, "files_written": written}

    def get_ecology_dashboard(self) -> dict[str, Any]:
        """读取自演化组织生态、动态契约、成员客观履约账本与五维协作配方库。"""
        return oeco.get_ecology_snapshot(self.db_path, self.workspaces_dir, self.ops_memory_dir, viewer="boss")

    def get_relay_bootstrap(self) -> dict[str, Any]:
        """主站已登录老板会话直接桥接 /relay，避免主站与通讯抽屉重复登录。"""
        toks = self._ops_json("agent_tokens.json", {})
        if isinstance(toks, dict):
            btok = str(toks.get("boss") or "")
            if btok:
                return {"ok": True, "agent": "boss", "token": btok}
        return {"ok": False, "error": "未找到 boss 钥匙"}


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<link rel="manifest" href="/manifest.json">
<meta name="theme-color" content="#633F19">
<title>TrueMem · 真忆母仓 — 光阴年轮</title>
<style>
  :root {
    --surface: #FAFAFA;
    --surface-container: #F4F4F5;
    --surface-card: #FFFFFF;
    --paper: #FFFFFF;
    --ink: #18181B;
    --ink-variant: #71717A;
    --primary: #18181B;
    --secondary: #3F3F46;
    --tertiary: #52525B;
    --cinnabar: #DC2626;
    --emerald: #16A34A;
    --outline: #E4E4E7;
    --outline-subtle: #F0F0F2;
    --amber-border: #E4E4E7;
    --ring-hairline: #D4D4D8;
    --champagne: #A1A1AA;
    --font-serif: "Noto Sans SC", "PingFang SC", "Microsoft YaHei", -apple-system, BlinkMacSystemFont, sans-serif;
    --font-sans: "Inter", "Noto Sans SC", "PingFang SC", "Microsoft YaHei", -apple-system, BlinkMacSystemFont, sans-serif;
    --font-mono: "JetBrains Mono", "Cascadia Mono", Consolas, ui-monospace, monospace;
  }

  * { box-sizing: border-box; scrollbar-width: thin; scrollbar-color: #D4D4D8 transparent; }
  *::-webkit-scrollbar { width: 6px; height: 6px; }
  *::-webkit-scrollbar-track { background: transparent; }
  *::-webkit-scrollbar-thumb { background: #D4D4D8; border-radius: 999px; }
  *::-webkit-scrollbar-thumb:hover { background: #A1A1AA; }
  [hidden] { display: none !important; }

  html, body {
    margin: 0;
    padding: 0;
    background: var(--surface);
    color: var(--ink);
    font-family: var(--font-sans);
    -webkit-font-smoothing: antialiased;
    min-height: 100vh;
  }
  ::selection { background: #E4E4E7; color: #18181B; }

  .side-rail {
    position: fixed;
    left: 0;
    top: 0;
    bottom: 0;
    width: 64px;
    background: #F4F4F5;
    border-right: 1px solid var(--outline);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: space-between;
    padding: 10px 0 12px;
    z-index: 90;
    user-select: none;
  }
  .rail-group {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 5px;
    width: 100%;
  }
  .rail-btn {
    position: relative;
    width: 52px;
    height: 46px;
    border-radius: 10px;
    border: none;
    background: transparent;
    color: var(--ink-variant);
    display: inline-flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 3px;
    cursor: pointer;
    transition: background 150ms ease, color 150ms ease;
  }
  .rail-lbl {
    font-size: 10.5px;
    line-height: 1;
    font-weight: 500;
    letter-spacing: 0.02em;
  }
  .rail-btn:hover {
    background: rgba(99, 63, 25, 0.08);
    color: var(--ink);
  }
  .rail-btn.active {
    background: var(--surface-card);
    color: var(--primary);
    box-shadow: 0 2px 8px -2px rgba(27, 28, 25, 0.12);
  }
  .rail-btn.active::before {
    content: "";
    position: absolute;
    left: -6px;
    top: 7px;
    bottom: 7px;
    width: 3px;
    border-radius: 0 3px 3px 0;
    background: var(--cinnabar);
  }
  .rail-badge {
    position: absolute;
    top: 2px;
    right: 2px;
    min-width: 15px;
    height: 15px;
    padding: 0 4px;
    border-radius: 9999px;
    background: var(--cinnabar);
    color: #fff;
    font-family: var(--font-mono);
    font-size: 9.5px;
    font-weight: 700;
    line-height: 15px;
    text-align: center;
  }
  .rail-dot {
    position: absolute;
    top: 6px;
    right: 6px;
    width: 7px;
    height: 7px;
    border-radius: 9999px;
    background: var(--emerald);
  }
  .rail-dot.scanning {
    background: var(--cinnabar);
    animation: syncBreathe 0.9s ease-in-out infinite;
  }

  .page-shell {
    min-height: 100vh;
    margin-left: 64px;
    width: calc(100% - 64px);
    padding: 12px 32px 12px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
  }
  @media (max-width: 960px) {
    .page-shell { padding: 14px 16px; }
  }

  /* Breathing Sync Dot */
  @keyframes syncBreathe {
    0%, 100% { opacity: 0.45; transform: scale(0.92); }
    50% { opacity: 1; transform: scale(1.14); }
  }
  .sync-dot {
    width: 8px; height: 8px;
    border-radius: 9999px;
    background: var(--emerald);
    display: inline-block;
    animation: syncBreathe 3.2s ease-in-out infinite;
  }
  .sync-dot.syncing { background: var(--primary); animation-duration: 0.8s; }

  /* Floating Minimal Top Bar */
  header.topbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 18px;
    padding-top: 2px;
    flex-wrap: nowrap;
  }
  @media (max-width: 980px) {
    header.topbar { flex-wrap: wrap; }
  }
  .brand-btn {
    display: inline-flex;
    align-items: center;
    gap: 11px;
    background: none;
    border: none;
    padding: 4px 2px;
    cursor: pointer;
    color: var(--ink);
    flex-shrink: 0;
  }
  .brand-name {
    font-family: var(--font-serif);
    font-size: 15px;
    font-weight: 600;
    letter-spacing: 0.04em;
  }

  .spotlight-wrap {
    flex: 1;
    max-width: 380px;
    min-width: 180px;
  }
  .spotlight-pill {
    display: flex;
    align-items: center;
    gap: 11px;
    padding: 11px 20px;
    border-radius: 9999px;
    background: var(--surface-card);
    border: 1px solid var(--outline);
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.85), 0 8px 30px -12px rgba(99,63,25,0.07);
    transition: border-color 180ms ease, box-shadow 180ms ease;
  }
  .spotlight-pill:focus-within {
    border-color: var(--amber-border);
    box-shadow: inset 0 1px 0 rgba(255,255,255,0.96), 0 14px 36px -14px rgba(99,63,25,0.14);
  }
  .spotlight-pill input {
    width: 100%;
    border: none;
    background: transparent;
    font-family: var(--font-sans);
    font-size: 14px;
    color: var(--ink);
    outline: none;
  }
  .spotlight-pill input::placeholder { color: var(--ink-variant); opacity: 0.85; }
  .spotlight-clear {
    border: none; background: transparent; color: var(--ink-variant);
    cursor: pointer; font-size: 12px; padding: 0 2px;
  }

  .pebble-nav {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }
  .pebble {
    border: none;
    padding: 8px 16px;
    border-radius: 9999px;
    font-family: var(--font-sans);
    font-size: 13px;
    font-weight: 500;
    letter-spacing: 0.2px;
    background: var(--surface-container);
    color: var(--ink-variant);
    cursor: pointer;
    white-space: nowrap;
    transition: background 180ms ease, color 180ms ease;
  }
  .pebble:hover { color: var(--ink); }
  .pebble.active { background: var(--primary); color: #FFFFFF; }
  .pebble-ghost {
    background: transparent;
    border: 1px solid var(--outline);
    color: var(--ink-variant);
  }
  .pebble-ghost:hover { border-color: var(--primary); color: var(--primary); }

  /* Backlink for Sub-views */
  .back-link {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    border: none;
    background: transparent;
    color: var(--ink-variant);
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    padding: 6px 0;
    transition: color 180ms ease;
  }
  .back-link:hover { color: var(--ink); }

  /* Glass-Brick Watercolor Cards (Exact Stitch Tokens) */
  .glass-brick {
    backdrop-filter: blur(22px);
    -webkit-backdrop-filter: blur(22px);
    box-shadow:
      inset 0 1px 0 0 rgba(255, 255, 255, 0.85),
      0 8px 30px -12px rgba(99, 63, 25, 0.07);
    transition: transform 220ms cubic-bezier(0.2, 0, 0, 1), box-shadow 220ms cubic-bezier(0.2, 0, 0, 1), border-color 180ms ease;
  }
  .glass-brick:hover {
    transform: translateY(-2px);
    box-shadow:
      inset 0 1px 0 0 rgba(255, 255, 255, 0.95),
      0 16px 36px -14px rgba(99, 63, 25, 0.13);
  }
  .glass-brick-selected {
    border-color: var(--amber-border) !important;
    box-shadow:
      inset 0 1px 0 0 rgba(255, 255, 255, 0.98),
      0 22px 48px -14px rgba(99, 63, 25, 0.16),
      0 0 0 1px rgba(99, 63, 25, 0.22);
  }
  .watercolor-amber {
    background: radial-gradient(circle at 82% 24%, rgba(230, 185, 118, 0.22) 0%, rgba(251, 245, 232, 0.82) 65%, rgba(253, 252, 249, 0.92) 100%);
  }
  .watercolor-indigo {
    background: radial-gradient(circle at 82% 24%, rgba(129, 152, 186, 0.18) 0%, rgba(237, 241, 246, 0.82) 65%, rgba(253, 252, 249, 0.92) 100%);
  }
  .watercolor-violet {
    background: radial-gradient(circle at 82% 24%, rgba(167, 154, 194, 0.18) 0%, rgba(243, 240, 247, 0.82) 65%, rgba(253, 252, 249, 0.92) 100%);
  }
  .watercolor-cinnabar {
    background: var(--surface-card);
  }
  .porcelain-float {
    background: var(--surface-card);
    backdrop-filter: blur(28px);
    -webkit-backdrop-filter: blur(28px);
    border: 1px solid var(--amber-border);
    border-radius: 28px;
    box-shadow:
      inset 0 1px 0 0 rgba(255, 255, 255, 0.96),
      0 28px 64px -18px rgba(27, 28, 25, 0.11);
  }

  /* Main Stage */
  main.stage {
    margin: auto 0;
    padding: 40px 0 36px;
    display: flex;
    flex-direction: column;
    gap: 36px;
  }

  /* 3-Column Specimen Gallery (百子柜) */
  .cabinet-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 28px;
  }
  @media (max-width: 900px) {
    .cabinet-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 18px; }
  }
  @media (max-width: 600px) {
    .cabinet-grid { grid-template-columns: 1fr; }
  }

  .specimen-tile {
    border: 1px solid var(--outline);
    border-radius: 20px;
    padding: 28px 30px;
    min-height: 164px;
    text-align: left;
    cursor: pointer;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    color: var(--ink);
  }
  .tile-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    width: 100%;
  }
  .mono-xs {
    font-family: var(--font-mono);
    font-size: 11px;
    line-height: 16px;
    letter-spacing: 0.05em;
    color: var(--ink-variant);
    font-variant-numeric: tabular-nums;
  }
  .tile-dot {
    width: 7px; height: 7px;
    border-radius: 9999px;
    display: inline-block;
    flex-shrink: 0;
  }
  .dot-amber { background: var(--primary); }
  .dot-cinnabar { background: var(--cinnabar); }
  .dot-violet { background: var(--tertiary); }
  .tile-title {
    font-family: var(--font-serif);
    font-size: 19px;
    line-height: 28px;
    font-weight: 600;
    margin: 22px 0 0;
    color: var(--ink);
    word-break: break-word;
  }

  /* Quiet Cabinet Bar (Pagination + Optional Filter Popover) */
  .cabinet-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    margin-top: -12px;
  }
  .quiet-btn {
    border: none;
    background: transparent;
    color: var(--ink-variant);
    font-size: 12.5px;
    font-weight: 500;
    cursor: pointer;
    padding: 4px 8px;
    border-radius: 9999px;
    transition: color 180ms ease, background 180ms ease;
  }
  .quiet-btn:hover:not(:disabled) { color: var(--ink); background: var(--surface-container); }
  .quiet-btn:disabled { opacity: 0.35; cursor: default; }

  .drawer-filters {
    background: var(--surface-card);
    border: 1px solid var(--outline-subtle);
    border-radius: 20px;
    padding: 18px 22px;
    display: flex;
    flex-direction: column;
    gap: 14px;
    margin-top: -16px;
  }
  .chip-row {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
  }
  .micro-chip {
    border: 1px solid var(--outline-subtle);
    background: var(--surface);
    color: var(--ink-variant);
    padding: 4px 11px;
    border-radius: 9999px;
    font-size: 12px;
    cursor: pointer;
    transition: all 150ms ease;
  }
  .micro-chip:hover { border-color: var(--primary); color: var(--ink); }
  .micro-chip.active { background: var(--primary); border-color: var(--primary); color: #fff; }

  /* Floating Porcelain Zen-Reader Card */
  .reading-card {
    max-width: 780px;
    width: 100%;
    margin: 0 auto;
    padding: 32px 40px;
  }
  .reading-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 20px;
  }
  .reading-meta {
    font-family: var(--font-mono);
    font-size: 11px;
    letter-spacing: 0.06em;
    color: var(--primary);
    text-transform: uppercase;
  }
  .reading-title {
    font-family: var(--font-serif);
    font-size: 21px;
    line-height: 30px;
    font-weight: 600;
    margin: 6px 0 0;
  }
  .icon-circle {
    width: 32px; height: 32px;
    border-radius: 9999px;
    border: none;
    background: transparent;
    color: var(--ink-variant);
    display: inline-flex; align-items: center; justify-content: center;
    cursor: pointer;
    transition: background 180ms ease;
  }
  .icon-circle:hover { background: var(--surface-container); color: var(--ink); }

  .essence-list {
    list-style: none;
    margin: 22px 0 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 11px;
    font-size: 14px;
    line-height: 23px;
  }
  .essence-list li {
    display: flex;
    align-items: baseline;
    gap: 12px;
  }
  .essence-dot {
    width: 6px; height: 6px;
    border-radius: 9999px;
    background: var(--primary);
    flex-shrink: 0;
    transform: translateY(-2px);
  }
  .inline-verbatim {
    margin-top: 22px;
    padding-top: 20px;
    border-top: 1px solid var(--outline-subtle);
    font-size: 14px;
    line-height: 1.8;
    color: var(--ink-variant);
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .reading-foot {
    margin-top: 22px;
    padding-top: 16px;
    border-top: 1px solid var(--outline-subtle);
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 14px;
  }
  .text-action {
    border: none;
    background: transparent;
    font-family: var(--font-sans);
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    padding: 2px 0;
    text-decoration: none;
    transition: opacity 180ms ease, color 180ms ease;
  }
  .text-action:hover { opacity: 0.72; }
  .act-primary { color: var(--primary); }
  .act-muted { color: var(--ink-variant); }
  .act-muted:hover { color: var(--ink); opacity: 1; }
  .act-cinnabar { color: var(--cinnabar); }
  .act-violet { color: var(--tertiary); }

  /* Search Hit List (Editorial Minimal) */
  .hit-stack {
    max-width: 780px;
    width: 100%;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  .hit-item {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 20px;
    padding: 22px 28px;
    cursor: pointer;
    text-align: left;
    transition: transform 180ms ease, border-color 180ms ease, box-shadow 180ms ease;
  }
  .hit-item:hover {
    transform: translateY(-2px);
    border-color: var(--amber-border);
    box-shadow: 0 14px 32px -14px rgba(99,63,25,0.12);
  }
  .hit-quote {
    margin-top: 10px;
    font-size: 14px;
    line-height: 1.75;
    color: var(--ink-variant);
    border-left: 2px solid var(--amber-border);
    padding-left: 14px;
  }
  mark {
    background: rgba(230, 185, 118, 0.36);
    color: var(--ink);
    padding: 0 3px;
    border-radius: 4px;
  }

  /* View 2: 100% Verbatim Archive (Exact Stitch concept_a_100) */
  .verbatim-col {
    max-width: 780px;
    width: 100%;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 36px;
  }
  .verbatim-hero {
    border-radius: 28px;
    border: 1px solid var(--amber-border);
    padding: 32px 40px;
    display: flex;
    flex-direction: column;
    gap: 20px;
  }
  .display-lg {
    font-family: var(--font-serif);
    font-size: 30px;
    line-height: 42px;
    font-weight: 600;
    letter-spacing: -0.3px;
    margin: 0;
  }
  .turn-stream {
    display: flex;
    flex-direction: column;
    gap: 30px;
    padding: 0 12px;
  }
  .turn-entry {
    border-left: 2px solid var(--outline);
    padding-left: 24px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .turn-entry.is-user { border-left-color: var(--primary); }
  .turn-entry.is-highlight {
    border-left-color: var(--cinnabar);
    background: rgba(251, 245, 232, 0.65);
    padding: 14px 18px 14px 22px;
    border-radius: 0 14px 14px 0;
  }
  .turn-body {
    font-size: 14.5px;
    line-height: 1.82;
    color: var(--ink);
    white-space: pre-wrap;
    word-break: break-word;
    margin: 0;
  }
  .trace-entry {
    border-left: 2px solid var(--outline);
    padding: 10px 18px;
    background: var(--surface-card);
    border-radius: 0 12px 12px 0;
    font-size: 13px;
  }
  .trace-entry.is-err { border-left-color: var(--cinnabar); background: rgba(200, 62, 43, 0.04); }

  /* View 3: Dream Self-Reflection (Exact Stitch concept_a_dsh) */
  .dream-col {
    max-width: 920px;
    width: 100%;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 36px;
  }
  .center-hero {
    text-align: center;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
  }
  .two-col-bricks {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 24px;
  }
  @media (max-width: 820px) {
    .two-col-bricks { grid-template-columns: 1fr; }
  }
  .rule-brick {
    border-radius: 20px;
    border: 1px solid var(--outline);
    padding: 26px 28px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 16px;
    min-height: 185px;
  }
  .health-strip {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 20px;
    padding: 24px 28px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .health-row {
    display: grid;
    grid-template-columns: 150px 1fr 90px;
    align-items: center;
    gap: 16px;
    font-size: 13px;
  }
  .health-track {
    height: 6px;
    background: var(--surface-container);
    border-radius: 9999px;
    overflow: hidden;
  }
  .health-fill { height: 100%; border-radius: 9999px; background: var(--primary); }

  /* View 4: External Ingest & MCP Hub (Exact Stitch concept_a) */
  .ingest-col {
    max-width: 720px;
    width: 100%;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 28px;
  }
  .drop-tray {
    border-radius: 28px;
    border: 1px dashed var(--outline);
    background: var(--surface-card);
    padding: 36px 34px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }
  .clean-input, .clean-textarea {
    width: 100%;
    border: 1px solid var(--outline-subtle);
    border-radius: 14px;
    padding: 12px 16px;
    font-family: var(--font-sans);
    font-size: 14px;
    line-height: 1.45;
    color: var(--ink);
    background: var(--surface);
    outline: none;
  }
  select.clean-input { min-height: 42px; padding: 8px 14px; line-height: 1.45; }
  .clean-input:focus, .clean-textarea:focus { border-color: var(--tertiary); background: #fff; }
  .pill-btn {
    padding: 10px 24px;
    border-radius: 9999px;
    border: none;
    font-family: var(--font-sans);
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    transition: opacity 180ms ease;
  }
  .pill-btn:hover { opacity: 0.88; }
  .pill-primary { background: var(--primary); color: #fff; }
  .pill-violet { background: var(--tertiary); color: #fff; }
  .pill-outline { background: var(--surface-card); color: var(--ink); border: 1px solid var(--outline); }

  /* View 5: Deep Chrono-Rings V2 (All 2,000+ Memories · 3-Ring Horological Dial + Neighbor Hairline Axis) */
  .rings-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
    padding-bottom: 6px;
    border-bottom: 1px solid var(--outline-subtle);
  }
  .calib-strip {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    max-width: 100%;
  }
  .calib-tick {
    border: 1px solid var(--outline-subtle);
    background: var(--surface-card);
    border-radius: 9999px;
    font-family: var(--font-mono);
    font-size: 11.5px;
    letter-spacing: 0.03em;
    color: var(--ink-variant);
    padding: 4px 11px;
    cursor: pointer;
    transition: all 150ms ease;
    white-space: nowrap;
  }
  .calib-tick:hover { color: var(--ink); border-color: var(--outline); }
  .calib-tick.active { color: #fff; background: var(--primary); border-color: var(--primary); font-weight: 600; }

  .rings-stage {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1.05fr);
    align-items: start;
    gap: 44px;
    padding: 8px 0;
  }
  @media (max-width: 920px) {
    .rings-stage { grid-template-columns: 1fr; gap: 28px; }
  }
  .ring-placard {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 14px;
    min-width: 0;
    padding-top: 8px;
  }
  .ring-meta-bar {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
    min-width: 0;
    height: 22px;
    flex-wrap: nowrap;
    overflow: hidden;
  }
  .ring-meta-source {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    min-width: 0;
    flex: 1;
  }
  #dial-pointer-group {
    transition: transform 180ms cubic-bezier(0.22, 1, 0.36, 1);
    transform-box: view-box;
    transform-origin: 240px 240px;
  }
  .ring-quote {
    font-family: var(--font-serif);
    font-size: 26px;
    line-height: 38px;
    height: 76px;
    font-weight: 600;
    margin: 0;
    color: var(--ink);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    word-break: break-word;
  }
  .ring-essence {
    font-size: 13.5px;
    line-height: 23px;
    height: 46px;
    color: var(--ink-variant);
    margin: 0;
    max-width: 500px;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
    word-break: break-word;
  }
  .neighbor-axis {
    width: 100%;
    margin-top: 6px;
    padding-top: 12px;
    border-top: 1px solid var(--outline-subtle);
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  #ringNeighbors {
    min-height: 195px;
  }
  .neighbor-row {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 12px;
    padding: 8px 6px;
    height: 38px;
    border: none;
    border-bottom: 1px solid var(--outline-subtle);
    background: transparent;
    text-align: left;
    cursor: pointer;
    width: 100%;
    transition: border-color 150ms ease, background 150ms ease;
  }
  .neighbor-row:hover { border-bottom-color: var(--ink); background: rgba(239, 236, 228, 0.45); }
  .neighbor-row.is-active { border-bottom-color: var(--cinnabar); }
  .neighbor-title {
    font-family: var(--font-serif);
    font-size: 14px;
    color: var(--ink);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    flex: 1;
  }
  .scrub-wrap {
    display: flex;
    flex-direction: column;
    gap: 10px;
    margin-top: 4px;
  }
  .scrub-head {
    display: grid;
    grid-template-columns: 1fr auto 1fr;
    align-items: center;
    gap: 10px;
    max-width: 100%;
  }
  .scrub-stepper {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 10px;
    max-width: 100%;
    flex-wrap: wrap;
  }
  .step-pill {
    border: 1px solid var(--outline);
    background: var(--surface-card);
    color: var(--ink);
    font-family: var(--font-sans);
    font-size: 12.5px;
    font-weight: 500;
    padding: 5px 12px;
    border-radius: 9999px;
    cursor: pointer;
    white-space: nowrap;
    flex-shrink: 0;
    transition: border-color 150ms ease, background 150ms ease, color 150ms ease;
  }
  .step-pill:hover { border-color: var(--cinnabar); color: var(--cinnabar); background: #fff; }
  .step-pill:active { transform: scale(0.97); }
  .scrub-readout {
    min-width: 160px;
    text-align: center;
    color: var(--ink);
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
  }
  @media (max-width: 768px) {
    html, body { overflow-x: hidden; padding-bottom: 78px; }
    .scrub-head { grid-template-columns: 1fr; justify-items: center; gap: 6px; }
    .scrub-stepper { gap: 6px; }
    .scrub-readout { min-width: 0; font-size: 11px; }
    .ws-modal-grid { grid-template-columns: 1fr !important; max-height: none !important; }
  }
  .month-jumps {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 2px;
    flex-wrap: nowrap;
    overflow-x: auto;
    scrollbar-width: thin;
  }
  .month-jump-btn {
    border: none;
    background: transparent;
    font-family: var(--font-mono);
    font-size: 10px;
    color: var(--ink-variant);
    cursor: pointer;
    padding: 2px 3px;
    border-radius: 4px;
    white-space: nowrap;
    flex-shrink: 0;
    transition: all 140ms ease;
  }
  .month-jump-btn:hover { color: var(--ink); background: var(--surface-container); }
  .month-jump-btn.active { color: var(--cinnabar); font-weight: 600; }
  input[type="range"].vermilion-range {
    width: 100%;
    accent-color: var(--cinnabar);
    cursor: pointer;
  }

  /* Quiet Footer */
  footer.quiet-foot {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-top: 20px;
    border-top: 1px solid transparent;
    flex-wrap: wrap;
    gap: 12px;
  }

  .toast {
    position: fixed;
    bottom: 24px; right: 28px;
    background: var(--ink);
    color: var(--surface);
    padding: 10px 18px;
    border-radius: 9999px;
    font-size: 13px;
    box-shadow: 0 14px 36px rgba(27,28,25,0.2);
    z-index: 120;
    display: none;
  }
  body.is-qa-sandbox .toast { bottom: 72px; }
  .constellation-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
    padding: 9px 16px;
    border-radius: 9999px;
    background: radial-gradient(circle at 12% 50%, rgba(200, 62, 43, 0.08) 0%, rgba(253, 252, 249, 0.96) 55%);
    border: 1px solid rgba(200, 62, 43, 0.28);
  }
  .hit-meta-badges {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .mini-pill {
    font-family: var(--font-mono);
    font-size: 10.5px;
    padding: 2px 8px;
    border-radius: 9999px;
    background: var(--surface-container);
    color: var(--ink-variant);
    white-space: nowrap;
  }
  .mini-pill.is-cinnabar {
    background: rgba(200, 62, 43, 0.1);
    color: var(--cinnabar);
  }
  .mini-pill.is-emerald {
    background: rgba(46, 125, 91, 0.12);
    color: var(--emerald);
  }
  .mini-pill.is-amber {
    background: rgba(99, 63, 25, 0.1);
    color: var(--primary);
  }
  .dream-panel-card {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 22px;
    padding: 22px 26px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .cfg-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
  }
  .ep-selector-row {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
  }
  .ep-chip {
    border: 1px solid var(--outline);
    background: var(--surface-card);
    color: var(--ink-variant);
    padding: 7px 14px;
    border-radius: 14px;
    font-size: 12.5px;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    transition: all 150ms ease;
  }
  .ep-chip:hover { border-color: var(--primary); color: var(--ink); }
  .ep-chip.active {
    background: var(--primary);
    border-color: var(--primary);
    color: #fff;
  }
  .filmstrip-stage {
    display: grid;
    grid-template-columns: minmax(0, 1.3fr) minmax(0, 1fr);
    gap: 20px;
    align-items: start;
  }
  .filmstrip-rail {
    display: flex;
    flex-direction: column;
    gap: 0;
  }
  .film-frame {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 18px;
    padding: 16px 20px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    position: relative;
  }
  .film-frame.is-anchor {
    border-color: rgba(200, 62, 43, 0.42);
    background: radial-gradient(circle at 0% 0%, rgba(200, 62, 43, 0.05) 0%, var(--surface-card) 60%);
  }
  .film-connector {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 8px 0 8px 22px;
    font-size: 12px;
    color: var(--primary);
  }
  .film-connector::before {
    content: "";
    width: 1.5px;
    height: 22px;
    background: linear-gradient(180deg, var(--cinnabar), var(--outline));
    display: inline-block;
    flex-shrink: 0;
  }
  .morning-brief-card {
    background: radial-gradient(circle at 10% 0%, rgba(254, 243, 199, 0.55) 0%, var(--surface-card) 65%);
    border: 1px solid var(--amber-border);
    border-radius: 22px;
    padding: 22px 24px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .snap-row {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 16px;
    padding: 14px 18px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    flex-wrap: wrap;
  }
  .snap-row.is-current {
    border-color: var(--emerald);
    background: radial-gradient(circle at 0% 50%, rgba(46, 125, 91, 0.06) 0%, var(--surface-card) 55%);
  }
  @media (max-width: 860px) {
    .filmstrip-stage { grid-template-columns: 1fr; }
  }
  @media (max-width: 720px) {
    .cfg-grid { grid-template-columns: 1fr; }
  }
  .react-step-row {
    border-left: 2px solid var(--outline);
    padding: 6px 0 6px 14px;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .react-step-row.is-commit { border-left-color: var(--emerald); }
  .react-step-row.is-gather { border-left-color: var(--primary); }
  .arb-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding-top: 10px;
    border-top: 1px solid rgba(220, 215, 204, 0.55);
    flex-wrap: wrap;
  }

  /* V4.0 Connector Hub & Drag-and-Drop Data Center */
  .conn-col {
    max-width: 1060px;
    width: 100%;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 20px;
  }
  .conn-cold-banner {
    background: radial-gradient(circle at 12% 0%, rgba(230, 185, 118, 0.28) 0%, var(--surface-card) 70%);
    border: 1px solid var(--amber-border);
    border-radius: 20px;
    padding: 18px 22px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
  }
  .conn-hero-card {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 22px;
    padding: 24px 26px;
    display: flex;
    flex-direction: column;
    gap: 16px;
    box-shadow: 0 10px 30px -16px rgba(27, 28, 25, 0.08);
  }
  .conn-dropzone {
    border: 1.5px dashed var(--amber-border);
    border-radius: 20px;
    background: radial-gradient(circle at 90% 10%, rgba(230, 185, 118, 0.14) 0%, var(--surface-card) 65%);
    padding: 26px 24px;
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    gap: 10px;
    cursor: pointer;
    transition: border-color 180ms ease, background 180ms ease, transform 160ms ease;
  }
  .conn-dropzone:hover, .conn-dropzone.is-dragover {
    border-color: var(--cinnabar);
    background: radial-gradient(circle at 50% 50%, rgba(200, 62, 43, 0.06) 0%, var(--surface-card) 75%);
    transform: translateY(-1px);
  }
  .radar-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 12px;
  }
  @media (max-width: 960px) {
    .radar-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (max-width: 640px) {
    .radar-grid { grid-template-columns: 1fr; }
  }
  .radar-card {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 16px;
    padding: 14px 16px;
    display: flex;
    flex-direction: column;
    gap: 6px;
    transition: border-color 150ms ease;
  }
  .radar-card.is-detected {
    border-color: rgba(46, 125, 91, 0.36);
    background: radial-gradient(circle at 100% 0%, rgba(46, 125, 91, 0.06) 0%, var(--surface-card) 60%);
  }
  .radar-card.is-muted {
    opacity: 0.72;
  }
  .scan-status-bar {
    background: var(--surface-container);
    border: 1px solid var(--outline);
    border-radius: 14px;
    padding: 12px 16px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }
  .upload-log-row {
    background: var(--surface-container);
    border-radius: 12px;
    padding: 10px 14px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    font-size: 13px;
    flex-wrap: wrap;
  }

  /* V5.0 Personal Proactive Engine Hub */
  .pe-card-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 14px;
  }
  @media (max-width: 860px) {
    .pe-card-grid { grid-template-columns: 1fr; }
  }
  .pe-card {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-left: 3.5px solid var(--primary);
    border-radius: 18px;
    padding: 18px 20px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    box-shadow: 0 8px 24px -14px rgba(27, 28, 25, 0.08);
  }
  .pe-card.dom-decision { border-left-color: var(--cinnabar); }
  .pe-card.dom-role { border-left-color: var(--primary); }
  .pe-card.dom-idea { border-left-color: var(--secondary); }
  .pe-card.dom-ai_evolve { border-left-color: var(--emerald); }
  .pe-card.is-resolved { opacity: 0.72; }
  .pe-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    padding-top: 8px;
    border-top: 1px solid var(--outline-subtle);
  }
  .pe-act-btn {
    border: 1px solid var(--outline);
    background: var(--surface);
    color: var(--ink);
    padding: 7px 13px;
    border-radius: 9999px;
    font-size: 12.5px;
    font-weight: 500;
    cursor: pointer;
    transition: all 150ms ease;
  }
  .pe-act-btn:hover { border-color: var(--primary); color: var(--primary); }
  .pe-act-btn.is-primary {
    background: var(--ink);
    border-color: var(--ink);
    color: var(--surface);
  }
  .pe-act-btn.is-primary:hover { background: var(--cinnabar); border-color: var(--cinnabar); color: #fff; }
  .pe-act-btn.is-track {
    background: rgba(46, 125, 91, 0.08);
    border-color: rgba(46, 125, 91, 0.35);
    color: var(--emerald);
  }
  .pe-act-btn.is-quiet {
    background: transparent;
    border-color: transparent;
    color: var(--ink-variant);
    padding: 6px 8px;
  }
  .pe-act-btn.is-quiet:hover { color: var(--cinnabar); }
  .tm-return-highlight {
    box-shadow: 0 0 0 2.5px var(--cinnabar), 0 10px 28px rgba(24, 24, 27, 0.12) !important;
    transition: box-shadow 0.35s ease;
  }
  .qa-sandbox-bar {
    position: fixed;
    bottom: 10px;
    right: 16px;
    z-index: 950;
    background: rgba(24, 24, 27, 0.92);
    color: #FAFAFA;
    border: 1px solid #3F3F46;
    border-radius: 9999px;
    padding: 5px 12px;
    font-size: 11.5px;
    font-weight: 500;
    letter-spacing: 0.02em;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.16);
    display: inline-flex;
    align-items: center;
    gap: 8px;
    max-width: min(460px, calc(100vw - 96px));
  }
  .qa-sandbox-bar.is-collapsed {
    padding: 4px 10px;
    gap: 6px;
    opacity: 0.85;
    cursor: pointer;
  }
  body.qa-sandbox-mode .stage { padding-bottom: 40px !important; }
  body.qa-sandbox-mode footer.quiet-foot { padding-bottom: 60px !important; }
  @media (max-width: 768px) {
    .qa-sandbox-bar { right: 10px; bottom: 66px; max-width: calc(100vw - 20px); }
  }
  .qa-sandbox-bar[hidden] { display: none !important; }
  .hook-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 10px;
  }
  @media (max-width: 900px) {
    .hook-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (max-width: 640px) {
    .hook-grid { grid-template-columns: 1fr; }
  }
  .hook-card {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 14px;
    padding: 12px 14px;
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
  .hook-card.is-fired {
    border-color: rgba(200, 62, 43, 0.45);
    background: radial-gradient(circle at 100% 0%, rgba(200, 62, 43, 0.07) 0%, var(--surface-card) 65%);
  }
  .drv-card {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 16px;
    padding: 15px 18px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .role-row-card {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 14px;
    padding: 12px 14px;
    display: grid;
    grid-template-columns: 160px 1fr 90px auto;
    gap: 10px;
    align-items: center;
  }
  @media (max-width: 820px) {
    .role-row-card { grid-template-columns: 1fr; }
  }
  /* ==================== V5.5 统一 Bots 空间 + 手机底部导航 ==================== */
  .mobile-bottom-nav { display: none; }
  .bot-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px; }
  @media (max-width: 768px) {
    .side-rail { display: none !important; }
    .page-shell { margin-left: 0 !important; padding: 12px 12px 76px !important; }
    #chatPanel { left: 0 !important; width: 100vw !important; bottom: 58px !important; }
    .bot-grid { grid-template-columns: 1fr; }
    .rings-stage { grid-template-columns: 1fr !important; gap: 18px !important; }
    .calib-strip { flex-wrap: nowrap !important; overflow-x: auto !important; -webkit-overflow-scrolling: touch; padding-bottom: 4px; }
    .calib-tick { font-size: 13px !important; padding: 6px 13px !important; }
    .mobile-bottom-nav {
      display: grid;
      grid-template-columns: repeat(5, 1fr);
      position: fixed;
      left: 0; right: 0; bottom: 0;
      height: 58px;
      background: rgba(247, 245, 240, 0.96);
      backdrop-filter: blur(10px);
      border-top: 1px solid var(--outline);
      z-index: 950;
      padding-bottom: env(safe-area-inset-bottom, 0px);
    }
    .mob-tab {
      border: 0;
      background: transparent;
      color: var(--ink-variant);
      font-size: 11px;
      display: flex;
      flex-direction: column;
      align-items: center;
      justify-content: center;
      gap: 2px;
      cursor: pointer;
      min-height: 44px;
    }
    .mob-tab.active { color: var(--cinnabar); font-weight: 600; }
  }
  .bot-card-v5 {
    background: var(--surface-card);
    border: 1px solid var(--outline);
    border-radius: 16px;
    padding: 16px 18px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .bot-avatar-v5 {
    width: 36px; height: 36px; border-radius: 50%;
    background: var(--primary); color: #fff;
    display: inline-flex; align-items: center; justify-content: center;
    font-weight: 600; font-size: 14px; flex: none;
  }
  .bot-modal-bg, .v5-modal-bg {
    position: fixed; inset: 0; background: rgba(26,23,20,0.45);
    backdrop-filter: blur(4px); -webkit-backdrop-filter: blur(4px);
    display: flex; align-items: center; justify-content: center;
    padding: 16px; z-index: 9999;
  }
  .bot-modal-bg[hidden], .v5-modal-bg[hidden] { display: none; }
  .bot-modal-card, .v5-modal {
    width: 100%; max-width: 480px; max-height: 90dvh; overflow-y: auto;
    background: var(--paper, #F7F5F0); border: 1px solid var(--outline);
    border-radius: 18px; padding: 20px; display: flex; flex-direction: column; gap: 10px;
    box-shadow: 0 20px 60px rgba(0,0,0,0.18);
  }
  .tm-dialog-bg {
    position: fixed; inset: 0; background: rgba(26,23,20,0.52);
    backdrop-filter: blur(5px); -webkit-backdrop-filter: blur(5px);
    display: flex; align-items: center; justify-content: center;
    padding: 18px; z-index: 12000;
  }
  .tm-dialog-bg[hidden] { display: none; }
  .tm-dialog-card {
    width: 100%; max-width: 440px; max-height: 88dvh; overflow-y: auto;
    background: #FDFCF9; border: 1px solid var(--outline);
    border-radius: 20px; padding: 22px 22px 18px; display: flex; flex-direction: column; gap: 12px;
    box-shadow: 0 24px 64px rgba(27,28,25,0.24);
    animation: tmDialogPop .16s cubic-bezier(.2,.8,.2,1);
  }
  @keyframes tmDialogPop {
    from { opacity: 0; transform: translateY(8px) scale(0.97); }
    to { opacity: 1; transform: translateY(0) scale(1); }
  }
  .tm-dialog-head { display: flex; align-items: center; gap: 10px; }
  .tm-dialog-badge {
    width: 32px; height: 32px; border-radius: 10px; flex: none;
    display: inline-flex; align-items: center; justify-content: center;
    font-size: 16px; font-weight: 700;
  }
  .tm-dialog-badge.primary { background: rgba(99,63,25,0.12); color: var(--primary); }
  .tm-dialog-badge.warn { background: rgba(217,119,6,0.14); color: #B45309; }
  .tm-dialog-badge.danger { background: rgba(200,62,43,0.13); color: var(--cinnabar); }
  .tm-dialog-title { font-family: var(--font-serif); font-size: 17px; font-weight: 700; color: var(--ink); line-height: 1.3; }
  .tm-dialog-msg { font-size: 13.5px; color: var(--ink-variant); line-height: 1.65; white-space: pre-line; }
  .tm-dialog-note {
    background: #FFF9F2; border: 1px solid #E6D5B8; border-radius: 12px;
    padding: 9px 12px; font-size: 12.5px; color: #7C4A03; line-height: 1.55;
  }
  .tm-dialog-note.danger { background: #FFF5F4; border-color: rgba(200,62,43,0.3); color: #9F2618; }
  .tm-dialog-actions { display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap; margin-top: 4px; }
  .ws-md-preview { font-size: 13.5px; line-height: 1.72; color: var(--ink); word-break: break-word; }
  .ws-md-preview h1, .ws-md-preview h2, .ws-md-preview h3 { font-family: var(--font-serif); margin: 12px 0 6px; color: var(--ink); }
  .ws-md-preview h1 { font-size: 18px; border-bottom: 1px solid var(--outline-subtle); padding-bottom: 4px; }
  .ws-md-preview h2 { font-size: 15.5px; }
  .ws-md-preview h3 { font-size: 14px; }
  .ws-md-preview p { margin: 6px 0; }
  .ws-md-preview ul { margin: 6px 0; padding-left: 20px; }
  .ws-md-preview li { margin: 3px 0; }
  .ws-md-preview code { background: var(--surface-container); padding: 1px 5px; border-radius: 5px; font-family: var(--font-mono); font-size: 12px; }
  .ws-md-preview pre { background: var(--surface-container); padding: 10px 12px; border-radius: 10px; overflow-x: auto; font-family: var(--font-mono); font-size: 12px; }
  .ws-md-preview blockquote { margin: 8px 0; padding: 4px 12px; border-left: 3px solid var(--primary); color: var(--ink-variant); background: rgba(99,63,25,0.04); border-radius: 0 8px 8px 0; }
  .ws-md-preview hr { border: 0; border-top: 1px solid var(--outline-subtle); margin: 12px 0; }
  .ws-md-preview table { width: 100%; border-collapse: collapse; margin: 10px 0; font-size: 12.5px; }
  .ws-md-preview th, .ws-md-preview td { border: 1px solid var(--outline); padding: 6px 9px; text-align: left; vertical-align: top; }
  .ws-md-preview th { background: var(--surface-container); font-weight: 600; color: var(--ink); }
  .ws-md-table-scroll { overflow-x: auto; max-width: 100%; }
  .ws-modal-grid { min-height: 0 !important; height: 56vh; max-height: 56vh; overflow: hidden; }
  .ws-modal-grid > div { min-height: 0; height: 100%; overflow-y: auto; }
  @media (max-width: 768px) {
    .ws-modal-grid { grid-template-columns: 1fr !important; height: auto; max-height: none; overflow: visible; }
    .ws-modal-grid > div { max-height: 36vh; }
  }
  .pill-btn { border-radius: 8px !important; font-weight: 500; letter-spacing: 0; }
  .pill-primary { background: #18181B !important; color: #FFFFFF !important; border: 1px solid #18181B !important; }
  .pill-primary:hover { background: #27272A !important; }
  .pill-outline { background: #FFFFFF !important; color: #18181B !important; border: 1px solid #E4E4E7 !important; }
  .pill-outline:hover { background: #F4F4F5 !important; border-color: #D4D4D8 !important; }
  .orca-group {
    background: #FFFFFF; border: 1px solid #E4E4E7; border-radius: 12px;
    overflow: hidden; display: flex; flex-direction: column;
  }
  .orca-row {
    display: flex; align-items: center; justify-content: space-between; gap: 14px;
    padding: 13px 16px; border-bottom: 1px solid #F0F0F2;
  }
  .orca-row:last-child { border-bottom: 0; }
  .orca-row-main { display: flex; align-items: flex-start; gap: 10px; min-width: 0; flex: 1; }
  .orca-ico { color: #52525B; flex: none; margin-top: 2px; display: inline-flex; }
  .orca-row-title { font-size: 13.5px; font-weight: 600; color: #18181B; line-height: 1.35; }
  .orca-row-sub { font-size: 12px; color: #71717A; line-height: 1.45; margin-top: 2px; word-break: break-all; }
  .orca-code {
    background: #FAFAFA; border: 1px solid #E4E4E7; border-radius: 8px;
    padding: 8px 11px; font-family: var(--font-mono); font-size: 12px;
    color: #18181B; word-break: break-all; white-space: pre-wrap;
  }
  .orca-btn-sm {
    padding: 6px 12px; border-radius: 8px; font-size: 12px; font-weight: 500;
    cursor: pointer; white-space: nowrap; display: inline-flex; align-items: center; gap: 5px;
    transition: background .14s ease, border-color .14s ease;
  }
  .orca-btn-dark { background: #18181B; color: #FFFFFF; border: 1px solid #18181B; }
  .orca-btn-dark:hover { background: #27272A; }
  .orca-btn-ghost { background: #FFFFFF; color: #18181B; border: 1px solid #E4E4E7; }
  .orca-btn-ghost:hover { background: #F4F4F5; }
  .orca-btn-danger { background: #FFFFFF; color: #DC2626; border: 1px solid #FECACA; }
  .orca-btn-danger:hover { background: #FEF2F2; }
  .chat-backdrop {
    display: none; position: fixed; inset: 0; background: rgba(24,24,27,0.28);
    backdrop-filter: blur(2px); z-index: 9997;
  }
  .mob-util-bar {
    display: none; position: fixed; top: 10px; right: 12px; z-index: 95; gap: 6px;
  }
  @media (max-width: 768px) {
    .mob-util-bar { display: inline-flex; }
    .audit-table-wrap { position: relative; }
    .audit-table th, .audit-table td { white-space: normal; word-break: break-word; font-size: 11.5px; padding: 6px 6px; }
  }
  #dCfgModelSelect { height: 38px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  details > summary { list-style: none; }
  details > summary::-webkit-details-marker { display: none; }
  .copy-box-v5 {
    background: #fff; border: 1px dashed var(--outline); border-radius: 10px;
    padding: 9px 11px; font-family: var(--font-mono); font-size: 12px;
    word-break: break-all; white-space: pre-wrap; color: var(--ink);
  }
  .audit-table-wrap { overflow-x: auto; }
  .audit-table { width: 100%; border-collapse: collapse; font-size: 12px; }
  .audit-table th, .audit-table td { text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--outline-subtle); white-space: nowrap; }
  .task-kpi-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
  @media (max-width: 780px) { .task-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
  .task-kpi-card {
    background: var(--surface-card); border: 1px solid var(--outline); border-radius: 16px;
    padding: 14px 16px; cursor: pointer; display: flex; flex-direction: column; gap: 4px;
    transition: border-color .16s ease, transform .16s ease;
  }
  .task-kpi-card:hover { border-color: var(--primary); transform: translateY(-1px); }
  .task-kpi-card.is-alert { border-color: rgba(200,62,43,0.45); background: #FFF9F7; }
  .task-kpi-num { font-family: var(--font-serif); font-size: 26px; font-weight: 700; color: var(--ink); line-height: 1.1; }
  .task-att-strip { display: flex; gap: 8px; flex-wrap: wrap; }
  .task-att-pill {
    display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; border-radius: 9999px;
    background: var(--surface-card); border: 1px solid var(--outline); font-size: 12.5px; color: var(--ink);
    cursor: pointer; transition: border-color .15s ease;
  }
  .task-att-pill:hover, .task-att-pill.active { border-color: var(--primary); background: var(--surface-container); }
  .att-dot { width: 8px; height: 8px; border-radius: 50%; flex: none; }
  .att-dot.online { background: var(--emerald); }
  .att-dot.overdue { background: #D97706; }
  .att-dot.error { background: var(--cinnabar); }
  .att-dot.never { background: #A8A29E; }
  .att-dot.on_demand { background: #64748B; }
  .att-dot.exempt { background: var(--outline); }
  .task-card {
    background: var(--surface-card); border: 1px solid var(--outline); border-radius: 16px;
    padding: 16px 18px; display: flex; flex-direction: column; gap: 10px;
  }
  .task-card.st-needs_boss, .task-card.st-blocked { border-left: 4px solid var(--cinnabar); }
  .task-card.st-review { border-left: 4px solid #D97706; }
  .task-card.st-in_progress { border-left: 4px solid var(--secondary); }
  .task-card.st-done { opacity: 0.85; }
  .task-card.st-superseded { opacity: 0.72; border-style: dashed; }
  .st-badge { display: inline-block; padding: 2px 9px; border-radius: 9999px; font-size: 11.5px; font-weight: 600; }
  .st-badge.needs_boss { background: #FDECEC; color: var(--cinnabar); }
  .st-badge.blocked { background: #FDECEC; color: var(--cinnabar); }
  .st-badge.review { background: #FEF3C7; color: #92400E; }
  .st-badge.in_progress { background: #E8EEF8; color: #2B4C7E; }
  .st-badge.open { background: var(--surface-container); color: var(--primary); }
  .st-badge.done { background: #E6F4EC; color: var(--emerald); }
  .st-badge.superseded { background: #F1F0EC; color: #6B6A66; border: 1px solid #D8D6CE; }
  .task-receipt {
    background: #EEF6F0; border: 1px solid #C6DFCE; color: #166534;
    border-radius: 10px; padding: 9px 12px; font-size: 12.5px; line-height: 1.55;
    white-space: pre-wrap; overflow-wrap: anywhere;
  }
  .task-filter-bar { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
</style>
</head>
<body>
<nav class="side-rail" aria-label="主侧边功能栏">
  <div class="rail-group">
    <button type="button" class="rail-btn active" data-rail="rings" data-action="goto" data-view="rings" title="光阴年轮 · 记忆主屏">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"></circle><circle cx="12" cy="12" r="3"></circle><line x1="12" y1="3" x2="12" y2="9"></line></svg>
      <span class="rail-lbl">年轮</span>
    </button>
    <button type="button" class="rail-btn" data-rail="tasks" data-action="goto" data-view="tasks" title="任务大厅 · 全公司工单流转、考勤与老板拍板">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"></rect><path d="M8 9h8"></path><path d="M8 13h5"></path><path d="M8 17h3"></path></svg>
      <span class="rail-lbl">任务</span>
      <span id="railTasksBadge" class="rail-badge" hidden>0</span>
    </button>
    <button type="button" class="rail-btn" data-rail="bots" data-action="goto" data-view="bots" title="员工工位 · 专属工作区、部门连线与打包">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="11" width="18" height="10" rx="2"></rect><circle cx="12" cy="5" r="2"></circle><path d="M12 7v4"></path><line x1="8" y1="16" x2="8" y2="16"></line><line x1="16" y1="16" x2="16" y2="16"></line></svg>
      <span class="rail-lbl">工位</span>
    </button>
    <button type="button" class="rail-btn" data-rail="connectors" data-action="goto" data-view="connectors" title="数据中心 · 导入 / 导出 / 审计">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="7 10 12 15 17 10"></polyline><line x1="12" y1="15" x2="12" y2="3"></line></svg>
      <span class="rail-lbl">数据</span>
      <span id="railScanDot" class="rail-dot" hidden></span>
    </button>
    <button type="button" class="rail-btn" data-rail="dream" data-action="goto" data-view="dream" title="自动做梦 · 晨间交付">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"></path></svg>
      <span class="rail-lbl">晨间</span>
      <span id="railDreamBadge" class="rail-badge" hidden>0</span>
    </button>
    <button type="button" class="rail-btn" data-rail="ingest" data-action="goto" data-view="ingest" title="多端 MCP 接入与手写笔记封存">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M18 3a3 3 0 0 0-3 3v12a3 3 0 0 0 3 3 3 3 0 0 0 3-3 3 3 0 0 0-3-3H6a3 3 0 0 0-3 3 3 3 0 0 0 3 3 3 3 0 0 0 3-3V6a3 3 0 0 0-3-3 3 3 0 0 0-3 3 3 3 0 0 0 3 3h12a3 3 0 0 0 3-3 3 3 0 0 0-3-3z"></path></svg>
      <span class="rail-lbl">封存</span>
    </button>
    <button type="button" class="rail-btn" id="railChatBtn" data-action="toggle-chat-panel" title="团队通讯 · boss 与 AI 伙伴们在这里聊天">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"></path></svg>
      <span class="rail-lbl">通讯</span>
    </button>
  </div>
  <div class="rail-group">
    <button type="button" id="railScanBtn" class="rail-btn" data-action="rail-quick-scan" title="增量扫描本机 AI 记忆">
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><polyline points="23 4 23 10 17 10"></polyline><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path></svg>
      <span class="rail-lbl">扫描</span>
    </button>
    <button type="button" class="rail-btn" data-action="rail-settings" title="晨间设置 · 跳转至晨间页展开模型与后台守护面板">
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"></circle><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l-.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"></path></svg>
      <span class="rail-lbl">模型</span>
    </button>
    <button type="button" id="railLogoutBtn" class="rail-btn" hidden data-action="web-logout" title="退出当前登录会话">
      <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"></path><polyline points="16 17 21 12 16 7"></polyline><line x1="21" y1="12" x2="9" y2="12"></line></svg>
      <span class="rail-lbl">退出</span>
    </button>
    <span id="railVersionBadge" class="mono-xs" style="font-size:10px;color:var(--ink-variant);text-align:center;padding:2px 0;opacity:0.82;"></span>
  </div>
</nav>
<div class="mob-util-bar" aria-label="手机端快捷工具">
  <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="rail-settings" title="设置" aria-label="设置">设置</button>
  <button type="button" id="mobLogoutBtn" class="orca-btn-sm orca-btn-ghost" hidden data-action="web-logout" title="退出登录" aria-label="退出登录">退出</button>
</div>
<div id="chatBackdrop" class="chat-backdrop" data-action="toggle-chat-panel"></div>
<div id="chatPanel" style="display:none;position:fixed;left:64px;top:0;bottom:0;width:min(420px,calc(100vw - 64px));z-index:9998;background:#FAFAFA;box-shadow:8px 0 32px rgba(24,24,27,.12);flex-direction:column;border-right:1px solid #E4E4E7;">
  <div style="padding:11px 16px;background:#FFFFFF;color:#18181B;font-weight:600;display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #E4E4E7;font-size:13.5px;">
    <span>团队协作 · 通讯与工单</span>
    <button type="button" data-action="toggle-chat-panel" class="orca-btn-sm orca-btn-ghost" style="padding:3px 9px;">关闭</button>
  </div>
  <iframe id="chatPanelFrame" data-src="/relay?embed=1" title="团队协作" style="flex:1;border:0;width:100%;background:#FAFAFA;"></iframe>
</div>
<div class="page-shell">

  <!-- ==================== VIEW 2: 100% 原始对话实录 (VERBATIM) ==================== -->
  <div id="view-verbatim" hidden style="display:flex;flex-direction:column;justify-content:space-between;min-height:calc(100vh - 70px);">
    <header class="topbar">
      <button type="button" class="back-link" data-action="go-back">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M11 6l-6 6 6 6"></path></svg>
        <span id="vbBackLabel">返回光阴年轮</span>
      </button>
      <div class="brand-btn" style="cursor:default;">
        <span class="sync-dot"></span>
        <span class="brand-name">TrueMem · 真忆母仓</span>
      </div>
      <div style="display:flex;align-items:center;gap:14px;">
        <a id="vbObsidianLink" href="#" hidden class="text-action act-primary" style="font-size:12px;">在 Obsidian 打开 ↗</a>
        <span class="mono-xs">SHA256 · 不可变真迹</span>
      </div>
    </header>

    <main class="stage">
      <div class="verbatim-col">
        <section id="vbHero" class="verbatim-hero watercolor-amber">
          <div style="display:flex;align-items:center;justify-content:space-between;">
            <span id="vbMeta" class="reading-meta"></span>
            <span id="vbDot" class="tile-dot dot-amber"></span>
          </div>
          <h1 id="vbTitle" class="display-lg">加载中...</h1>
          <ul id="vbBullets" class="essence-list" style="margin-top:4px;padding-top:14px;border-top:1px solid var(--amber-border);"></ul>
        </section>

        <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px;padding:0 12px;">
          <div style="display:flex;gap:8px;">
            <button type="button" class="pebble active" id="vbTabTurns">100% 原始对话实录</button>
            <button type="button" class="pebble" id="vbTabTraces">工具与报错轨迹</button>
          </div>
          <div id="vbPager" style="display:flex;align-items:center;gap:10px;"></div>
        </div>

        <section id="vbStream" class="turn-stream"></section>

        <section id="vbTicketActionBar" hidden style="margin-top:20px;padding:16px 20px;border:1px solid var(--border);border-radius:12px;background:#FFFFFF;display:flex;flex-direction:column;gap:12px;"></section>
      </div>
    </main>

    <footer class="quiet-foot">
      <span id="vbFootLeft" class="mono-xs">VERBATIM LOG</span>
      <span class="mono-xs">私人记忆母仓 · 随时打包带走</span>
    </footer>
  </div>

  <!-- ==================== VIEW 3: 个人主动引擎台 (PROACTIVE ENGINE + DREAM) ==================== -->
  <div id="view-dream" hidden style="display:flex;flex-direction:column;justify-content:space-between;min-height:calc(100vh - 28px);">
    <header class="topbar">
      <button type="button" class="back-link" data-action="go-back">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M11 6l-6 6 6 6"></path></svg>
        <span class="js-back-label">返回光阴年轮</span>
      </button>
      <div class="brand-btn" style="cursor:default;">
        <span class="sync-dot"></span>
        <span class="brand-name">TrueMem · 真忆母仓</span>
        <span class="mono-xs" style="color:var(--cinnabar);border:1px solid rgba(200,62,43,0.28);padding:2px 8px;border-radius:9999px;">自动做梦</span>
      </div>
      <div style="display:flex;align-items:center;gap:8px;">
        <span class="tile-dot dot-cinnabar"></span>
        <span id="dreamTopMeta" class="mono-xs">AUTO DREAM · OPS_MEMORY ISOLATED</span>
      </div>
    </header>

    <main class="stage" style="padding:16px 0 24px;">
      <div class="dream-col">
        <div class="center-hero" style="gap:10px;">
          <span id="dreamSub" class="mono-xs" style="color:var(--cinnabar);">你离开电脑后，副本自动做梦 · 反复清洗提炼 · 醒来只交付真正有价值的东西</span>
          <h1 class="display-lg" style="margin:0;">晨间交付</h1>
          <div style="display:flex;align-items:center;justify-content:center;gap:10px;flex-wrap:wrap;margin-top:6px;">
            <button type="button" id="runDreamBtn" class="pill-btn pill-primary js-owner-only" style="padding:10px 20px;" data-action="dream-run">✦ 立即做一次梦</button>
            <button type="button" id="runMultiDreamBtn" hidden data-action="dream-run-multi">连播</button>
            <button type="button" id="toggleSleepDaemonBtn" class="pill-btn pill-outline js-owner-only" style="padding:10px 16px;" data-action="dream-toggle-sleep">自动做梦：开启</button>
            <button type="button" id="toggleDreamCfgBtn" class="pill-btn pill-outline" style="padding:10px 16px;" data-action="dream-toggle-cfg">⚙ 设置</button>
          </div>
          <div style="display:flex;align-items:center;justify-content:center;gap:14px;flex-wrap:wrap;">
            <span id="dreamModelBadge" class="mono-xs">加载中…</span>
            <span id="dreamSleepBadge" class="mono-xs" style="color:var(--emerald);"></span>
          </div>
        </div>

        <!-- Collapsible Multi-Provider LLM & Sleep Daemon Config Drawer -->
        <section id="dreamConfigCard" class="dream-panel-card" hidden>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;">
            <span style="font-family:var(--font-serif);font-size:16px;font-weight:600;">模型与后台睡眠守护设置（本地存储于 ops_memory/，绝不入 Git）</span>
            <button type="button" class="quiet-btn" data-action="dream-toggle-cfg">收起 ✕</button>
          </div>
          <div class="cfg-grid">
            <div style="display:flex;flex-direction:column;gap:5px;">
              <label class="mono-xs" for="dCfgProvider">模型厂商预设</label>
              <select id="dCfgProvider" class="clean-input">
                <option value="deepseek">DeepSeek (OpenAI 兼容)</option>
                <option value="openai">OpenAI (官方 / 兼容网关)</option>
                <option value="anthropic">Anthropic Claude</option>
                <option value="gemini">Google Gemini</option>
                <option value="ollama">本机 Ollama (零费用离线)</option>
                <option value="custom">自定义 OpenAI 兼容端点</option>
              </select>
            </div>
            <div style="display:flex;flex-direction:column;gap:5px;">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
                <label class="mono-xs" for="dCfgModelSelect">模型选择 (Model)</label>
                <button type="button" id="fetchDreamModelsBtn" class="quiet-btn" style="font-size:11.5px;padding:1px 8px;color:var(--primary);" data-action="dream-fetch-models">↻ 拉取可用模型</button>
              </div>
              <div style="display:flex;gap:6px;align-items:center;">
                <select id="dCfgModelSelect" class="clean-input" style="flex:1;min-width:0;"></select>
                <input id="dCfgModel" class="clean-input" type="text" style="flex:1;min-width:0;" placeholder="可直接选或手输模型名">
              </div>
            </div>
            <div style="display:flex;flex-direction:column;gap:5px;">
              <label class="mono-xs" for="dCfgBaseUrl">API Base URL</label>
              <input id="dCfgBaseUrl" class="clean-input" type="text" placeholder="https://api.deepseek.com/v1">
            </div>
            <div style="display:flex;flex-direction:column;gap:5px;">
              <label class="mono-xs" for="dCfgApiKey">API Key（本机 Ollama 可留空）</label>
              <input id="dCfgApiKey" class="clean-input" type="password" placeholder="sk-...">
            </div>
          </div>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <span id="dCfgFeedback" class="mono-xs" style="color:var(--primary);"></span>
            <div style="display:flex;gap:10px;">
              <button type="button" id="testDreamLlmBtn" class="pill-btn pill-outline js-owner-only" data-action="dream-test-llm">测试连通性</button>
              <button type="button" id="saveDreamCfgBtn" class="pill-btn pill-primary js-owner-only" data-action="dream-save-cfg">保存模型配置</button>
            </div>
          </div>

          <!-- Autonomous Sleep Schedule (While You Sleep) -->
          <div style="border-top:1px solid var(--outline-subtle);padding-top:14px;display:flex;flex-direction:column;gap:10px;">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
              <span style="font-family:var(--font-serif);font-size:15px;font-weight:600;">后台自动睡眠巡航（电脑闲置或夜间休息时自动做梦）</span>
              <label style="display:inline-flex;align-items:center;gap:6px;font-size:13px;cursor:pointer;">
                <input id="sCfgEnabled" type="checkbox" checked> 启用后台自动睡眠守护
              </label>
            </div>
            <div class="cfg-grid" style="grid-template-columns:repeat(4,minmax(0,1fr));">
              <div style="display:flex;flex-direction:column;gap:4px;">
                <label class="mono-xs" for="sCfgIdleMin">键鼠闲置触发（分钟）</label>
                <input id="sCfgIdleMin" class="clean-input" type="number" min="5" max="240" value="20">
              </div>
              <div style="display:flex;flex-direction:column;gap:4px;">
                <label class="mono-xs" for="sCfgNightStart">夜间窗口开始</label>
                <input id="sCfgNightStart" class="clean-input" type="text" value="23:00">
              </div>
              <div style="display:flex;flex-direction:column;gap:4px;">
                <label class="mono-xs" for="sCfgNightEnd">夜间窗口结束</label>
                <input id="sCfgNightEnd" class="clean-input" type="text" value="07:00">
              </div>
              <div style="display:flex;flex-direction:column;gap:4px;">
                <label class="mono-xs" for="sCfgCycles">每次入睡连播场数</label>
                <select id="sCfgCycles" class="clean-input">
                  <option value="1">1 场梦境</option>
                  <option value="2" selected>2 场梦境（推荐）</option>
                  <option value="3">3 场梦境</option>
                </select>
              </div>
            </div>
            <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
              <span id="sCfgFeedback" class="mono-xs">默认每 3 小时冷却保护，防止免费 API 配额超限</span>
              <button type="button" class="pill-btn pill-outline" data-action="dream-save-sleep">保存睡眠计划</button>
            </div>
          </div>
        </section>

        <!-- Transparent Glass-Box ReAct Execution Trace Panel -->
        <section id="dreamTraceCard" class="dream-panel-card" hidden>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;">
            <div style="display:flex;align-items:center;gap:10px;min-width:0;">
              <span class="tile-dot dot-cinnabar" id="dreamTraceDot" style="flex-shrink:0;"></span>
              <span style="font-family:var(--font-serif);font-size:15.5px;font-weight:600;white-space:nowrap;">睡眠梦境实时巡航轨迹</span>
            </div>
            <button type="button" class="quiet-btn" style="white-space:nowrap;flex-shrink:0;" data-action="dream-toggle-trace">收起 / 展开</button>
          </div>
          <div id="dreamTraceSummary" class="mono-xs" style="word-break:break-word;line-height:1.55;"></div>
          <div id="dreamTraceBody" style="display:flex;flex-direction:column;gap:10px;"></div>
        </section>

        <!-- Quiet Single Summary Line -->
        <div style="display:flex;align-items:center;justify-content:center;border-bottom:1px solid var(--outline-subtle);padding-bottom:10px;">
          <span id="dreamArbSummary" class="mono-xs"></span>
        </div>

        <!-- Section 1: Pending Decisions / Role Pushes / Ideas -->
        <h2 style="font-family:var(--font-serif);font-size:20px;font-weight:600;margin:4px 0 -4px;">值得你拍板 / 推进的事</h2>
        <div id="dreamPaneHandoff" style="display:flex;flex-direction:column;gap:16px;">
          <div id="peCardsGrid" class="pe-card-grid"></div>
        </div>

        <!-- Section 2: Morning Dream Filmstrip -->
        <h2 style="font-family:var(--font-serif);font-size:20px;font-weight:600;margin:10px 0 -4px;">昨晚的梦</h2>
        <div id="dreamPaneEpisodes" style="display:flex;flex-direction:column;gap:16px;">
          <div id="dreamEpisodePicker" class="ep-selector-row"></div>
          <div id="dreamEpisodeStage"></div>
        </div>

        <!-- Section 3: Collapsible Memory & Rollback Drawer -->
        <details id="dreamMemoryDrawer" class="dream-panel-card" style="gap:16px;">
          <summary style="cursor:pointer;font-family:var(--font-serif);font-size:16px;font-weight:600;color:var(--ink);user-select:none;">记忆与回滚（AI 已学会的规则 · 正在盯的事 · 历史版本）</summary>
          <div style="display:flex;flex-direction:column;gap:22px;padding-top:14px;">
            <div id="dreamPaneRules" style="display:flex;flex-direction:column;gap:16px;">
              <div class="pebble-nav" id="dreamTrackTabs" aria-label="三轨热记忆筛选">
                <button type="button" class="pebble active" data-action="dream-track" data-track="ALL">全部规则</button>
                <button type="button" class="pebble" data-action="dream-track" data-track="USER_PREFS">轨一 · 合作与偏好</button>
                <button type="button" class="pebble" data-action="dream-track" data-track="ACTIVE_DECISIONS">轨二 · 拍板与演进</button>
                <button type="button" class="pebble" data-action="dream-track" data-track="AGENT_GUARDRAILS">轨三 · AI 避坑纪律</button>
              </div>
              <section id="dreamRulesGrid" class="two-col-bricks"></section>
              <section id="dreamHealthStrip" class="health-strip"></section>
            </div>

            <div id="dreamPaneTrackers" style="display:flex;flex-direction:column;gap:14px;border-top:1px solid var(--outline-subtle);padding-top:16px;">
              <div style="font-family:var(--font-serif);font-size:15.5px;font-weight:600;">正在盯的事</div>
              <div class="dream-panel-card" style="padding:14px 16px;">
                <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
                  <input id="peNewTrkTitle" class="clean-input" type="text" style="flex:1;min-width:220px;" placeholder="手动添加一个需要持续盯着的事项（例：每 24 小时检查某方案进展）...">
                  <select id="peNewTrkInterval" class="clean-input" style="width:130px;">
                    <option value="12">每 12 小时</option>
                    <option value="24" selected>每 24 小时</option>
                    <option value="72">每 3 天</option>
                    <option value="168">每周一次</option>
                  </select>
                  <button type="button" class="pill-btn pill-primary" data-action="pe-add-tracker">+ 建追踪</button>
                </div>
              </div>
              <div id="peTrackersList" style="display:flex;flex-direction:column;gap:10px;"></div>
            </div>

            <div id="dreamPaneSnapshots" style="display:flex;flex-direction:column;gap:12px;border-top:1px solid var(--outline-subtle);padding-top:16px;">
              <div style="font-family:var(--font-serif);font-size:15.5px;font-weight:600;">历史版本与回滚</div>
              <div class="mono-xs" style="color:var(--ink-variant);">每次做梦写入前均自动留存不可变旧仓快照（SHA-256 校验），随时可一键无损回滚到任意历史版本。</div>
              <div id="dreamSnapshotsList" style="display:flex;flex-direction:column;gap:10px;"></div>
            </div>
          </div>
        </details>

        <!-- Permanently hidden legacy panes retained for JS compatibility -->
        <div hidden style="display:none;">
          <div id="dreamPaneRoles" hidden style="display:none;">
            <div id="peRolesEditor"></div>
            <textarea id="peTopicBriefs"></textarea>
            <div id="peTasteLearned"></div>
          </div>
          <div id="dreamPaneEngine" hidden style="display:none;">
            <span id="peHooksProbedAt"></span>
            <div id="peHooksGrid"></div>
            <div id="peDriverEditorCard" hidden>
              <span id="peDrvEdTitle"></span>
              <input id="peDrvId" type="hidden">
              <input id="peDrvName" type="text">
              <input id="peDrvDesc" type="text">
              <select id="peDrvDomain"><option value="decision">decision</option></select>
              <select id="peDrvHook"><option value="schedule_pulse">schedule_pulse</option></select>
              <textarea id="peDrvInstr"></textarea>
              <input id="peDrvEnabled" type="checkbox">
            </div>
            <div id="peDriversList"></div>
            <div id="peNotesList"></div>
          </div>
        </div>
      </div>
    </main>

    <footer class="quiet-foot">
      <span class="mono-xs">DREAM DISTILLATION · HUMAN ARBITRATION</span>
      <span class="mono-xs">PHYSICALLY ISOLATED OUTSIDE VAULT</span>
    </footer>
  </div>

  <!-- ==================== VIEW 4: 外引真迹入柜 & 多端 MCP ==================== -->
  <div id="view-ingest" hidden style="display:flex;flex-direction:column;justify-content:space-between;min-height:calc(100vh - 70px);">
    <header class="topbar">
      <button type="button" class="back-link" data-action="go-back">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M11 6l-6 6 6 6"></path></svg>
        <span class="js-back-label">返回光阴年轮</span>
      </button>
      <div class="brand-btn" style="cursor:default;">
        <span class="sync-dot"></span>
        <span class="brand-name">TrueMem · 真忆母仓</span>
      </div>
      <span class="mono-xs" style="color:var(--tertiary);">EXTERNAL ISOLATION &amp; MCP HUB</span>
    </header>

    <section class="stage">
      <div class="ingest-col">
        <section class="drop-tray">
          <div style="display:flex;align-items:center;justify-content:space-between;">
            <span class="mono-xs" style="color:var(--ink-variant);">手写灵感与摘录封存</span>
            <span class="tile-dot dot-violet"></span>
          </div>
          <input id="sealTitle" class="clean-input" type="text" placeholder="输入简短标题...">
          <textarea id="sealBody" class="clean-textarea" rows="4" placeholder="记录想法、决策或书摘，系统自动脱敏并归档至手写保护区..."></textarea>
          <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px;">
            <button type="button" id="sealNoteBtn" class="pill-btn pill-primary">封存至母仓</button>
            <span id="sealFeedback" class="mono-xs" style="color:var(--ink-variant);"></span>
          </div>
        </section>

        <section id="mcpHubCard" hidden class="conn-hero-card" style="gap:14px;"></section>
      </div>
    </section>

    <footer class="quiet-foot">
      <span id="ingestFootLeft" class="mono-xs">PERSONAL SOVEREIGN MEMORY</span>
      <span id="ingestFootRight" class="mono-xs">END-TO-END ISOLATED</span>
    </footer>
  </div>

  <!-- ==================== VIEW 5: 数据中心 (CONNECTORS HUB) ==================== -->
  <div id="view-connectors" hidden style="display:flex;flex-direction:column;justify-content:flex-start;min-height:calc(100vh - 28px);">
    <header class="topbar">
      <button type="button" class="back-link" data-action="go-back">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M11 6l-6 6 6 6"></path></svg>
        <span>返回光阴年轮</span>
      </button>
      <div class="brand-btn" style="cursor:default;">
        <span class="sync-dot js-sync-dot"></span>
        <span class="brand-name">TrueMem · 真忆母仓</span>
        <span class="mono-xs" style="color:var(--ink-variant);border:1px solid var(--outline);padding:2px 8px;border-radius:6px;">数据中心</span>
      </div>
      <span id="connTopMeta" class="mono-xs">DATA SOVEREIGNTY HUB</span>
    </header>

    <section class="stage" style="padding:16px 0 28px;">
      <div class="conn-col">
        <section id="connColdBanner" class="conn-cold-banner" hidden>
          <div style="display:flex;flex-direction:column;gap:4px;">
            <span style="font-size:16px;font-weight:600;color:var(--ink);">欢迎启封 TrueMem · 真忆母仓</span>
            <span style="font-size:13px;color:var(--ink-variant);">拖入主流 AI 聊天导出包，或扫描本机工具记忆，快速点亮个人光阴年轮。</span>
          </div>
        </section>

        <section id="connLocalHero" class="conn-hero-card">
          <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:16px;flex-wrap:wrap;">
            <div style="display:flex;flex-direction:column;gap:5px;">
              <span class="mono-xs" style="color:var(--ink-variant);">LOCAL CONNECTOR · READ-ONLY</span>
              <h1 class="display-lg" style="margin:0;font-size:22px;">扫描本机 AI 记忆</h1>
              <span id="connHeroSub" style="font-size:13px;color:var(--ink-variant);">自动探测本机已安装的主流 AI 工具记忆</span>
            </div>
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              <button type="button" id="connScanBtn" class="pill-btn pill-primary" style="padding:9px 18px;" data-action="conn-scan">扫描并导入</button>
              <button type="button" class="pill-btn pill-outline" style="padding:9px 14px;" data-action="conn-refresh">刷新探测</button>
            </div>
          </div>

          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <label style="display:inline-flex;align-items:center;gap:7px;font-size:12.5px;color:var(--ink-variant);cursor:pointer;">
              <input id="connSyncVaultChk" type="checkbox"> 同步至本地 Obsidian 记忆库
            </label>
            <span id="connStatsPill" class="mono-xs" style="color:var(--ink-variant);">已收纳 0 场记忆</span>
          </div>

          <div id="connScanBar" class="scan-status-bar" hidden>
            <div style="display:flex;align-items:center;gap:10px;min-width:0;">
              <span id="connScanBarDot" class="sync-dot"></span>
              <span id="connScanBarText" style="font-size:13px;color:var(--ink);"></span>
            </div>
            <button type="button" id="connGoRingsBtn" class="pill-btn pill-primary" style="padding:6px 12px;font-size:12px;" hidden data-action="conn-go-rings">查看年轮</button>
          </div>
        </section>

        <section class="conn-hero-card" style="gap:14px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <div>
              <div style="font-size:15.5px;font-weight:600;">导出包与文档导入</div>
              <div class="mono-xs" style="color:var(--ink-variant);margin-top:2px;">支持 ChatGPT / Claude / DeepSeek 导出包及 Markdown / JSON / HTML</div>
            </div>
            <label style="display:inline-flex;align-items:center;gap:7px;font-size:12.5px;color:var(--ink-variant);cursor:pointer;">
              <input id="connUploadExtChk" type="checkbox"> 归入外部参考隔离区
            </label>
          </div>
          <div id="connDropZone" class="conn-dropzone" role="button" tabindex="0" aria-label="拖拽或点击上传 AI 导出包">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="var(--ink-variant)" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="17 8 12 3 7 8"></polyline><line x1="12" y1="3" x2="12" y2="15"></line></svg>
            <div style="font-size:14.5px;font-weight:600;color:var(--ink);">拖入导出包或点击选择文件</div>
            <div class="mono-xs" style="color:var(--ink-variant);">自动分片上传，支持最大 2GB 压缩包</div>
            <input id="connFileInput" type="file" multiple accept=".zip,.json,.jsonl,.md,.txt,.html,.htm" hidden>
          </div>
          <div id="connUploadLog" style="display:flex;flex-direction:column;gap:8px;"></div>
        </section>

        <section id="connLocalRadar" class="conn-hero-card" style="gap:14px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <span style="font-size:15.5px;font-weight:600;">本机 AI 工具探测</span>
            <span id="connRadarSummary" class="mono-xs" style="color:var(--ink-variant);">探测中…</span>
          </div>
          <div id="connDetectedGrid" class="radar-grid"></div>
          <details id="connUndetectedWrap" style="margin-top:4px;">
            <summary class="mono-xs" style="cursor:pointer;color:var(--ink-variant);padding:6px 2px;">查看其余支持的工具列表</summary>
            <div id="connUndetectedGrid" class="radar-grid" style="margin-top:10px;"></div>
          </details>
        </section>

        <section id="connLocalCustom" class="conn-hero-card" style="gap:14px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <span style="font-size:15.5px;font-weight:600;">自定义扫描目录</span>
            <span class="mono-xs" style="color:var(--ink-variant);">纳入本机增量扫描范围</span>
          </div>
          <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;">
            <input id="connCustomDirInput" class="clean-input" type="text" style="flex:1;min-width:220px;" placeholder="输入本机文件夹路径...">
            <button type="button" class="pill-btn pill-outline" data-action="conn-add-dir">添加目录</button>
          </div>
          <div id="connCustomDirList" style="display:flex;flex-direction:column;gap:6px;"></div>
          <div id="connInboxList" style="display:flex;flex-wrap:wrap;gap:8px;"></div>
        </section>
        <section id="connCloudSyncCard" class="conn-hero-card" style="gap:12px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <div>
              <div style="font-size:15.5px;font-weight:600;">本地与云端双向加密同步</div>
              <div class="mono-xs" style="color:var(--ink-variant);margin-top:2px;">冲突双份保留，永不静默覆盖</div>
            </div>
            <span id="csyncStatusBadge" class="mini-pill">未配置</span>
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
            <input id="csyncUrl" class="clean-input" type="text" placeholder="云端母仓地址，如 https://vault.example.com">
            <input id="csyncToken" class="clean-input" type="password" placeholder="粘贴云端钥匙（留空保持不变）">
          </div>
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
            <label style="display:inline-flex;align-items:center;gap:6px;font-size:12.5px;color:var(--ink-variant);cursor:pointer;">
              <input id="csyncIncExt" type="checkbox"> 包含外部参考资料
            </label>
            <div style="display:flex;gap:8px;flex-wrap:wrap;">
              <button type="button" class="pill-btn pill-outline" style="padding:6px 12px;font-size:12px;" data-action="csync-save">保存配置</button>
              <button type="button" class="pill-btn pill-outline" style="padding:6px 12px;font-size:12px;" data-action="csync-test">测试连接</button>
              <button type="button" class="pill-btn pill-outline" style="padding:6px 12px;font-size:12px;" data-action="csync-run" data-dir="pull">从云端拉回</button>
              <button type="button" class="pill-btn pill-outline" style="padding:6px 12px;font-size:12px;" data-action="csync-run" data-dir="push">推送至云端</button>
              <button type="button" class="pill-btn pill-primary" style="padding:6px 14px;font-size:12px;" data-action="csync-run" data-dir="both">双向同步</button>
            </div>
          </div>
          <div id="csyncLog" class="mono-xs" style="color:var(--ink-variant);"></div>
        </section>

        <section class="conn-hero-card" style="gap:12px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <div>
              <div style="font-size:15.5px;font-weight:600;">主口令加密保险箱 (.tmvault)</div>
              <div class="mono-xs" style="color:var(--ink-variant);margin-top:2px;">PBKDF2 认证加密整库与全部 Bot 子仓，系统永不保存口令</div>
            </div>
          </div>
          <div style="display:grid;grid-template-columns:1fr auto auto;gap:8px;align-items:center;">
            <input id="vaultPassInput" class="clean-input" type="password" placeholder="输入主口令（至少 8 位）">
            <button type="button" class="pill-btn pill-primary js-owner-only" style="padding:7px 14px;font-size:12.5px;" data-action="vault-export">导出加密备份</button>
            <button type="button" class="pill-btn pill-outline js-owner-only" style="padding:7px 12px;font-size:12.5px;" data-action="vault-pick-restore">从备份还原</button>
            <input id="vaultRestoreFile" type="file" accept=".tmvault" hidden>
          </div>
          <div id="vaultCryptoLog" class="mono-xs" style="color:var(--ink-variant);"></div>
        </section>

        <section class="conn-hero-card" style="gap:12px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <div>
              <div style="font-size:15.5px;font-weight:600;">打包带走 (ZIP)</div>
              <div class="mono-xs" style="color:var(--ink-variant);margin-top:2px;">开放 Markdown + SHA-256 校验清单</div>
            </div>
            <button type="button" class="pill-btn pill-primary js-owner-only" data-action="export-zip" data-agent="">全部打包导出</button>
          </div>
          <div id="connExportChips" style="display:flex;flex-wrap:wrap;gap:8px;"></div>
        </section>

        <section class="conn-hero-card" style="gap:12px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
            <span style="font-size:15.5px;font-weight:600;">安全审计记录</span>
            <button type="button" class="pill-btn pill-outline" style="padding:5px 12px;font-size:12px;" data-action="refresh-audit">刷新</button>
          </div>
          <div id="auditLogWrap" class="audit-table-wrap"><span class="mono-xs">加载中…</span></div>
        </section>
      </div>
    </section>

    <footer class="quiet-foot">
      <span id="connFootLeft" class="mono-xs">UNIVERSAL CONNECTOR ENGINE</span>
      <span id="connFootRight" class="mono-xs">PERSONAL DATA SOVEREIGNTY</span>
    </footer>
  </div>

  <!-- ==================== VIEW 6 (V5.7): 员工工位与专属工作区 ==================== -->
  <div id="view-bots" hidden style="display:flex;flex-direction:column;justify-content:flex-start;min-height:calc(100vh - 28px);">
    <header class="topbar">
      <button type="button" class="back-link" data-action="go-back">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M11 6l-6 6 6 6"></path></svg>
        <span>返回光阴年轮</span>
      </button>
      <div class="brand-btn" style="cursor:default;">
        <span class="sync-dot js-sync-dot"></span>
        <span class="brand-name">TrueMem · 真忆母仓</span>
        <span class="mono-xs" style="color:var(--ink-variant);border:1px solid var(--outline);padding:2px 8px;border-radius:6px;">员工工位</span>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button type="button" class="pill-btn pill-outline js-owner-only" style="padding:7px 13px;font-size:12.5px;" data-action="ingest-workspaces" data-bot="">汇入全部子仓</button>
        <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:12.5px;" data-action="goto" data-view="tasks">任务大厅</button>
        <button type="button" class="pill-btn pill-outline js-owner-only" style="padding:7px 13px;font-size:12.5px;" data-action="export-zip" data-agent="">全部打包 ZIP</button>
        <button type="button" class="pill-btn pill-primary js-owner-only" style="padding:7px 15px;font-size:12.5px;" data-action="open-bot-modal">新增 Bot</button>
      </div>
    </header>

    <section class="stage" style="padding:16px 0 28px;">
      <div class="conn-col">
        <section class="conn-hero-card" style="gap:6px;padding:16px 20px;">
          <div style="font-size:16px;font-weight:600;">每个 AI 拥有独立子仓文件夹</div>
          <div style="font-size:13px;color:var(--ink-variant);">进入子仓可浏览表格与文档、按文件夹粒度定向授权，随时打包带走或一键汇入光阴年轮。</div>
        </section>

        <section style="display:flex;flex-direction:column;gap:12px;">
          <div style="display:flex;align-items:center;justify-content:space-between;">
            <h2 style="font-size:15.5px;font-weight:600;margin:0;">远程员工 (MCP)</h2>
            <span id="botsPairedCount" class="mono-xs" style="color:var(--ink-variant);">0 个</span>
          </div>
          <div id="botsPairedGrid" class="bot-grid"></div>
        </section>

        <section id="orgEcologySection" class="conn-hero-card" style="gap:12px;padding:18px 20px;margin-top:8px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
            <div style="display:flex;flex-direction:column;gap:3px;">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <h2 style="font-size:15.5px;font-weight:600;margin:0;">自演化组织生态与五维协作配方</h2>
                <span id="orgEcologySummary" class="mono-xs" style="color:var(--ink-variant);border:1px solid var(--outline);padding:2px 8px;border-radius:999px;">契约 v1 · 6 配方</span>
              </div>
              <div style="font-size:12.5px;color:var(--ink-variant);">各 Bot 基于用户对话记忆与子仓土壤自主演化差异化性格定位、提案表决《组织契约》，并按任务自由拼装五维协作配方（切片瓜分 / 工序接力 / 交卷前盲封会审 / 比稿择优）。</div>
            </div>
            <button type="button" class="pill-btn pill-outline" style="padding:6px 12px;font-size:12px;" data-action="ecology-refresh">刷新生态</button>
          </div>
          <div id="orgMemorySoilRow" style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;"></div>
          <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:12px;">
            <div style="border:1px solid var(--outline);border-radius:12px;padding:12px 14px;background:var(--surface);display:flex;flex-direction:column;gap:8px;">
              <div class="mono-xs" style="color:var(--primary);font-weight:600;">现行动态《组织契约》与演化提案</div>
              <div id="orgCharterBox" style="display:flex;flex-direction:column;gap:6px;font-size:12.5px;"></div>
            </div>
            <div style="border:1px solid var(--outline);border-radius:12px;padding:12px 14px;background:var(--surface);display:flex;flex-direction:column;gap:8px;">
              <div class="mono-xs" style="color:var(--primary);font-weight:600;">五维正交《协作配方库》（内置 + 团队自创）</div>
              <div id="orgPlaybooksBox" style="display:flex;flex-direction:column;gap:6px;font-size:12.5px;"></div>
            </div>
          </div>
          <div style="display:flex;flex-direction:column;gap:6px;">
            <div class="mono-xs" style="color:var(--ink-variant);">成员自主画像与客观履约信用账本</div>
            <div id="orgPersonasBox" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:8px;"></div>
          </div>
        </section>

        <section id="prPipelineSection" class="conn-hero-card" style="gap:12px;padding:18px 20px;margin-top:8px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
            <div style="display:flex;flex-direction:column;gap:3px;">
              <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                <h2 style="font-size:15.5px;font-weight:600;margin:0;">代码仓镜像与 PR 审阅</h2>
                <span id="prPipelineSummary" class="mono-xs" style="color:var(--ink-variant);border:1px solid var(--outline);padding:2px 8px;border-radius:999px;">0 镜像仓 · 0 PR</span>
              </div>
              <div style="font-size:12.5px;color:var(--ink-variant);">全员只读 <code>_public/代码仓/</code> 脱敏源码，在各自 <code>pr/&lt;项目&gt;/&lt;PR名&gt;/</code> 提交代码；总管在线安检、看 Diff 后统一合入上线（零 GitHub 审批卡点）。</div>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
              <input type="file" id="prMirrorFileInput" accept=".json,application/json" style="display:none;">
              <button type="button" class="pill-btn pill-outline" style="padding:6px 12px;font-size:12px;" data-action="pr-refresh">刷新 PR 列表</button>
              <button type="button" class="pill-btn pill-primary js-owner-only" style="padding:6px 13px;font-size:12px;" data-action="pr-upload-mirror">导入代码镜像包</button>
            </div>
          </div>
          <div style="display:flex;flex-direction:column;gap:6px;">
            <div class="mono-xs" style="color:var(--ink-variant);">已镜像项目（全员只读基线）</div>
            <div id="prMirroredGrid" style="display:flex;flex-wrap:wrap;gap:8px;"></div>
          </div>
          <div style="display:flex;flex-direction:column;gap:6px;">
            <div class="mono-xs" style="color:var(--ink-variant);">伙伴提交的 PR 列表（点击在线安检与 Diff 对比）</div>
            <div id="prSubmissionList" style="display:flex;flex-direction:column;gap:8px;"></div>
          </div>
          <div id="prValidateResult" hidden style="border:1px solid var(--outline);border-radius:12px;padding:12px 14px;background:var(--surface);display:flex;flex-direction:column;gap:8px;"></div>
        </section>

        <section style="display:flex;flex-direction:column;gap:12px;margin-top:8px;">
          <div style="display:flex;align-items:center;justify-content:space-between;">
            <h2 style="font-size:15.5px;font-weight:600;margin:0;">本地与历史记忆来源</h2>
            <span id="botsLocalCount" class="mono-xs" style="color:var(--ink-variant);">0 个</span>
          </div>
          <div id="botsLocalGrid" class="bot-grid"></div>
        </section>
      </div>
    </section>

    <footer class="quiet-foot">
      <span class="mono-xs">DEDICATED WORKSPACES</span>
      <span class="mono-xs">PORTABLE ZIP + AUDITED ACCESS</span>
    </footer>
  </div>

  <!-- ==================== VIEW 7 (V5.7): 公司任务大厅 ==================== -->
  <div id="view-tasks" hidden style="display:flex;flex-direction:column;justify-content:flex-start;min-height:calc(100vh - 28px);">
    <header class="topbar">
      <button type="button" class="back-link" data-action="go-back">
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5M11 6l-6 6 6 6"></path></svg>
        <span>返回光阴年轮</span>
      </button>
      <div class="brand-btn" style="cursor:default;">
        <span class="sync-dot js-sync-dot"></span>
        <span class="brand-name">TrueMem · 真忆母仓</span>
        <span class="mono-xs" style="color:var(--ink-variant);border:1px solid var(--outline);padding:2px 8px;border-radius:6px;">任务大厅</span>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:12.5px;" data-action="refresh-tasks">刷新</button>
        <button type="button" class="pill-btn pill-primary js-owner-only" style="padding:7px 15px;font-size:12.5px;" data-action="open-task-modal">派发新工单</button>
      </div>
    </header>

    <section class="stage" style="padding:16px 0 28px;">
      <div class="conn-col">
        <!-- 顶部 4 块公司晴雨表 -->
        <section class="task-kpi-grid">
          <div class="task-kpi-card is-alert" data-action="task-filter-state" data-state="needs_boss">
            <span class="mono-xs" style="color:var(--cinnabar);">需老板拍板 / 阻塞</span>
            <span id="kpiNeedsBoss" class="task-kpi-num" style="color:var(--cinnabar);">0</span>
            <span class="mono-xs" style="color:var(--ink-variant);">员工上报异常与卡点</span>
          </div>
          <div class="task-kpi-card" data-action="task-filter-state" data-state="review">
            <span class="mono-xs" style="color:#92400E;">待验收交付</span>
            <span id="kpiReview" class="task-kpi-num" style="color:#92400E;">0</span>
            <span class="mono-xs" style="color:var(--ink-variant);">交卷待核验或批复</span>
          </div>
          <div class="task-kpi-card" data-action="task-filter-state" data-state="active">
            <span class="mono-xs" style="color:var(--secondary);">进行中 / 待认领</span>
            <span id="kpiActive" class="task-kpi-num" style="color:var(--secondary);">0</span>
            <span class="mono-xs" style="color:var(--ink-variant);">各工位正在推进</span>
          </div>
          <div class="task-kpi-card" data-action="goto" data-view="bots">
            <span class="mono-xs" style="color:var(--emerald);">全员定时考勤</span>
            <span id="kpiAttendance" class="task-kpi-num" style="color:var(--emerald);">0/0</span>
            <span id="kpiAttSub" class="mono-xs" style="color:var(--ink-variant);">按时打卡 / 员工总数</span>
          </div>
        </section>

        <!-- 全员考勤脉搏条 -->
        <section class="conn-hero-card" style="gap:10px;padding:16px 20px;">
          <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
            <strong style="font-family:var(--font-serif);font-size:15.5px;">员工定时考勤与工位脉搏（点员工可筛选其名下工单）</strong>
            <span class="mono-xs" style="color:var(--ink-variant);">绿=按时打卡 · 蓝灰=按需对话 · 橙=超时未打卡 · 红=上报异常 · 灰=未首次打卡</span>
          </div>
          <div id="taskAttendanceStrip" class="task-att-strip"></div>
        </section>

        <!-- 周期自动放单引擎（V5.8） -->
        <section class="conn-hero-card" style="gap:10px;padding:16px 20px;">
          <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
            <div>
              <strong style="font-family:var(--font-serif);font-size:15.5px;">周期自动放单引擎（到点自动生成工单 · 未闭环防堆积）</strong>
              <div class="mono-xs" style="color:var(--ink-variant);margin-top:2px;">配置好每日/每周/按小时规则后，母仓后台每分钟巡检并自动投放至对应员工收件箱</div>
            </div>
            <button type="button" class="pill-btn pill-outline js-owner-only" style="padding:5px 12px;font-size:12px;" data-action="open-sched-modal">+ 新建周期规则</button>
          </div>
          <div id="taskScheduleList" style="display:flex;flex-direction:column;gap:8px;"></div>
        </section>

        <!-- 筛选条 -->
        <section class="task-filter-bar">
          <button type="button" class="pebble active" data-action="task-filter-state" data-state="all">全部</button>
          <button type="button" class="pebble" data-action="task-filter-state" data-state="needs_boss">需拍板/阻塞</button>
          <button type="button" class="pebble" data-action="task-filter-state" data-state="review">待验收</button>
          <button type="button" class="pebble" data-action="task-filter-state" data-state="active">进行中/待领</button>
          <button type="button" class="pebble" data-action="task-filter-state" data-state="done">已完成</button>
          <button type="button" class="pebble" data-action="task-filter-state" data-state="superseded">已替代</button>
          <select id="taskFilterDept" class="clean-input" style="width:auto;padding:6px 12px;font-size:12.5px;">
            <option value="">全部部门</option>
          </select>
          <select id="taskFilterBot" class="clean-input" style="width:auto;padding:6px 12px;font-size:12.5px;">
            <option value="">全部员工</option>
          </select>
        </section>

        <!-- 工单卡片列表 -->
        <section id="taskTicketList" style="display:flex;flex-direction:column;gap:12px;"></section>
      </div>
    </section>

    <footer class="quiet-foot">
      <span class="mono-xs">STRUCTURED TICKET PIPELINE</span>
      <span class="mono-xs">ATTENDANCE &amp; APPROVAL COCKPIT</span>
    </footer>
  </div>

  <!-- 周期自动放单规则弹窗 -->
  <div id="v5SchedModal" class="bot-modal-bg" hidden role="dialog" aria-modal="true">
    <div class="bot-modal-card">
      <div style="display:flex;align-items:center;justify-content:space-between;">
        <strong style="font-family:var(--font-serif);font-size:18px;">新建周期自动放单规则</strong>
        <button type="button" class="pill-btn pill-outline" style="padding:4px 10px;font-size:12px;" data-action="close-sched-modal">关闭</button>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">规则名称</label>
          <input id="v5SchName" class="clean-input" type="text" placeholder="如：每日 09:00 巡检">
        </div>
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">指派员工 *</label>
          <select id="v5SchTo" class="clean-input"></select>
        </div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px;">
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">周期类型</label>
          <select id="v5SchCad" class="clean-input">
            <option value="daily">每天 (UTC+8)</option>
            <option value="weekly">每周指定日</option>
            <option value="interval_hours">每隔 N 小时</option>
          </select>
        </div>
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">放单时间 (HH:MM)</label>
          <input id="v5SchTime" class="clean-input" type="text" value="09:00" placeholder="09:00">
        </div>
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">间隔小时 / 周几</label>
          <input id="v5SchExtra" class="clean-input" type="text" value="1,2,3,4,5" placeholder="周1-5填 1,2,3,4,5 或填 12">
        </div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">下一棒验收人（可选）</label>
          <select id="v5SchRev" class="clean-input"><option value="">无（老板直接验收）</option></select>
        </div>
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">优先级</label>
          <select id="v5SchPrio" class="clean-input">
            <option value="normal">普通</option>
            <option value="high">高优</option>
            <option value="urgent">紧急</option>
          </select>
        </div>
      </div>
      <label class="mono-xs" style="color:var(--ink-variant);">工单事项（自动带日期前缀）*</label>
      <input id="v5SchTitle" class="clean-input" type="text" placeholder="如：站点健康与数据巡检">
      <label class="mono-xs" style="color:var(--ink-variant);">目标 *</label>
      <input id="v5SchGoal" class="clean-input" type="text" placeholder="如：完成巡检并归档日报至本人专属工作区">
      <label class="mono-xs" style="color:var(--ink-variant);">验收标准 *</label>
      <input id="v5SchAcc" class="clean-input" type="text" placeholder="如：日报归档并绑定 doc_session_id">
      <label style="display:inline-flex;align-items:center;gap:6px;font-size:12.5px;color:var(--ink-variant);cursor:pointer;">
        <input id="v5SchSkipOpen" type="checkbox" checked> 若上一周期工单仍未完成，自动跳过本次放单（防堆积）
      </label>
      <button type="button" class="pill-btn pill-primary" style="padding:10px 16px;" data-action="submit-sched-modal">保存并启用周期放单</button>
      <div id="v5SchFeedback" class="mono-xs" style="color:var(--cinnabar);"></div>
    </div>
  </div>

  <!-- 派发新工单弹窗 -->
  <div id="v5TaskModal" class="bot-modal-bg" hidden role="dialog" aria-modal="true" aria-label="派发结构化工单">
    <div class="bot-modal-card">
      <div style="display:flex;align-items:center;justify-content:space-between;">
        <strong style="font-family:var(--font-serif);font-size:18px;">派发结构化工单（零风控）</strong>
        <button type="button" class="pill-btn pill-outline" style="padding:4px 10px;font-size:12px;" data-action="close-task-modal">关闭</button>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">指派员工 *</label>
          <select id="v5TkTo" class="clean-input"></select>
        </div>
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">下一棒验收人（可选）</label>
          <select id="v5TkReviewer" class="clean-input"><option value="">无（老板直接验收）</option></select>
        </div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">优先级</label>
          <select id="v5TkPrio" class="clean-input">
            <option value="normal">普通</option>
            <option value="high">高优</option>
            <option value="urgent">紧急</option>
          </select>
        </div>
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">工单编号（可选）</label>
          <input id="v5TkRef" class="clean-input" type="text" placeholder="如 #OPS-01">
        </div>
      </div>
      <label class="mono-xs" style="color:var(--ink-variant);">事项（一句话说清）*</label>
      <input id="v5TkTitle" class="clean-input" type="text" placeholder="如：巡检本周各端记忆同步情况">
      <label class="mono-xs" style="color:var(--ink-variant);">现状（已核实事实）</label>
      <textarea id="v5TkStatus" class="clean-textarea" rows="2" placeholder="客观写明当前状态，避免命令式祈使句"></textarea>
      <label class="mono-xs" style="color:var(--ink-variant);">目标（期望达到的状态）*</label>
      <input id="v5TkGoal" class="clean-input" type="text" placeholder="如：产出核查报告并归档至本人工作区">
      <label class="mono-xs" style="color:var(--ink-variant);">验收标准（可核查通过标准）*</label>
      <input id="v5TkAcc" class="clean-input" type="text" placeholder="如：文档已归档且工单绑定 doc_session_id">
      <button type="button" class="pill-btn pill-primary" style="padding:10px 16px;" data-action="submit-task-modal">发布工单至员工收件箱</button>
      <div id="v5TkFeedback" class="mono-xs" style="color:var(--cinnabar);"></div>
    </div>
  </div>

  <!-- 连接配置只读弹窗（绝不作废现有钥匙；默认掩码防截屏误露） -->
  <div id="v5ConnModal" class="bot-modal-bg" hidden role="dialog" aria-modal="true" aria-labelledby="v5ConnTitle">
    <div class="bot-modal-card">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
        <strong id="v5ConnTitle" style="font-family:var(--font-serif);font-size:18px;">连接配置</strong>
        <button type="button" class="pill-btn pill-outline" style="padding:4px 10px;font-size:12px;" data-action="close-conn-modal">关闭</button>
      </div>
      <div id="v5ConnBody" style="display:flex;flex-direction:column;gap:10px;font-size:13px;"></div>
    </div>
  </div>

  <!-- 新建 / 编辑 员工工位弹窗 -->
  <div id="v5BotModal" class="bot-modal-bg" hidden role="dialog" aria-modal="true" aria-labelledby="v5BotModalTitle">
    <div class="bot-modal-card">
      <div style="display:flex;align-items:center;justify-content:space-between;">
        <strong id="v5BotModalTitle" style="font-family:var(--font-serif);font-size:18px;">新增员工 Bot</strong>
        <button type="button" class="pill-btn pill-outline" style="padding:4px 10px;font-size:12px;" data-action="close-bot-modal">关闭</button>
      </div>
      <input id="v5BotName" class="clean-input" type="text" placeholder="员工代号 / 名字，如 agent-alpha、reviewer-bot">
      <input id="v5BotRole" class="clean-input" type="text" placeholder="岗位职责（一句话，可选）">
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">所属部门</label>
          <input id="v5BotDept" class="clean-input" type="text" list="v5DeptPresets" placeholder="如 产品研发 / 质检审计">
          <datalist id="v5DeptPresets">
            <option value="产品研发"></option>
            <option value="质检审计"></option>
            <option value="内容运营"></option>
            <option value="总办协调"></option>
          </datalist>
        </div>
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">岗位职级</label>
          <select id="v5BotTier" class="clean-input">
            <option value="executor">执行员工（仅领单/提异常）</option>
            <option value="reviewer">验收协调岗（可验收与派子单）</option>
            <option value="coordinator">总管协调席（全局视野 · 统筹协调）</option>
          </select>
        </div>
      </div>
      <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">终端形态</label>
          <select id="v5BotType" class="clean-input">
            <option value="mcp_remote">手机 / 云端助手（MCP）</option>
            <option value="local_pc">电脑工具</option>
            <option value="hardware">硬件设备</option>
          </select>
        </div>
        <div>
          <label class="mono-xs" style="color:var(--ink-variant);">定时打卡周期（小时，0=不考勤）</label>
          <input id="v5BotChkHrs" class="clean-input" type="number" min="0" max="720" value="24">
        </div>
      </div>
      <div class="mono-xs" style="color:var(--ink-variant);">基础专属通道（默认最低权限：同步写入本人工作区 + 读本人记忆 + 工单通道；通讯默认关）：</div>
      <div style="display:flex;flex-wrap:wrap;gap:12px;font-size:13px;">
        <label style="display:inline-flex;align-items:center;gap:5px;cursor:pointer;"><input type="checkbox" id="v5ScRead" checked> 读本人工作区</label>
        <label style="display:inline-flex;align-items:center;gap:5px;cursor:pointer;"><input type="checkbox" id="v5ScWrite" checked> 同步写入工作区</label>
        <label style="display:inline-flex;align-items:center;gap:5px;cursor:pointer;"><input type="checkbox" id="v5ScTicket" checked> 专属工单通道</label>
        <label style="display:inline-flex;align-items:center;gap:5px;cursor:pointer;"><input type="checkbox" id="v5ScRelay"> 团队通讯</label>
      </div>
      <div style="background:var(--surface-card);border:1px solid var(--outline);border-radius:12px;padding:10px 12px;display:flex;flex-direction:column;gap:8px;">
        <div class="mono-xs" style="color:var(--primary);font-weight:600;">部门内授权与上下游显式连线（按需定向开通）</div>
        <label style="display:inline-flex;align-items:center;gap:6px;font-size:13px;cursor:pointer;">
          <input type="checkbox" id="v5BotDeptPeer"> 允许查阅同部门同事的工作区与工单进展
        </label>
        <input id="v5BotConnDepts" class="clean-input" type="text" placeholder="显式连接的上游/下游部门（逗号分隔，如：产品研发, 质检审计）">
        <input id="v5BotConnBots" class="clean-input" type="text" placeholder="显式定向连接的指定队友（逗号分隔，如：agent-alpha, reviewer-bot；填 * 为全仓公开只读）">
        <input id="v5BotWebhook" class="clean-input" type="text" placeholder="可选：实时触发唤醒 Webhook 地址（https://...，群内 @它 时 1 秒主动推送）">
      </div>
      <button type="button" id="v5BotSubmitBtn" class="pill-btn pill-primary" style="padding:10px 16px;" data-action="submit-bot-modal">创建员工并生成专属通道钥匙</button>
      <div class="mono-xs" style="color:var(--ink-variant);text-align:center;">创建后立即生成：新员工首次报到令（直接发给空白 Muse / 任意 AI 认领身份并自动建定时任务）+ 专属钥匙</div>
      <div id="v5BotResult" style="display:flex;flex-direction:column;gap:8px;font-size:13px;"></div>
    </div>
  </div>

  <!-- 子仓文件夹浏览器 + 在线表格预览 + 按文件夹定向授权弹窗 (V5.9) -->
  <div id="v5WsModal" class="v5-modal-bg" hidden role="dialog" aria-modal="true" aria-labelledby="v5WsTitle">
    <div class="v5-modal" style="max-width:980px;width:96vw;max-height:92vh;">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
        <div>
          <strong id="v5WsTitle" style="font-family:var(--font-serif);font-size:18px;">子仓文件夹</strong>
          <div id="v5WsBreadcrumb" class="mono-xs" style="color:var(--primary);margin-top:2px;">/</div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          <button type="button" class="pill-btn pill-outline js-owner-only" style="padding:5px 11px;font-size:12px;" data-action="ws-mkdir">新建文件夹</button>
          <button type="button" class="pill-btn pill-outline js-owner-only" style="padding:5px 11px;font-size:12px;" data-action="ws-new-file">新建文件</button>
          <button type="button" class="pill-btn pill-primary js-owner-only" style="padding:5px 12px;font-size:12px;" data-action="ws-ingest-this">汇入此子仓</button>
          <button type="button" class="pill-btn pill-outline" style="padding:5px 10px;font-size:12px;" data-action="close-ws-modal">关闭</button>
        </div>
      </div>
      <div id="v5WsBotLivePanel" style="border:1px solid var(--outline);border-radius:12px;background:#FAF8F4;padding:12px 14px;display:none;flex-direction:column;gap:8px;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <strong style="font-size:13.5px;">实时属性面板（出厂基因 × 今日流日）</strong>
            <span id="v5BotArchetype" class="mini-pill" style="background:#18181B;color:#FFF;padding:2px 9px;"></span>
            <span id="v5BotTodayPillar" class="mono-xs" style="color:var(--ink-variant);"></span>
          </div>
          <div class="js-owner-only" style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <input id="v5BotBirthInput" type="text" placeholder="YYYY-MM-DDTHH:MM" style="padding:4px 8px;font-size:11.5px;border:1px solid var(--outline);border-radius:7px;width:168px;font-family:monospace;">
            <button type="button" class="pill-btn pill-outline" style="padding:4px 10px;font-size:11.5px;" onclick="saveBotBirthTime()">设定出厂时间</button>
          </div>
        </div>
        <div id="v5BotPillarsRow" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;font-size:12.5px;"></div>
        <div id="v5BotBarsRow" style="display:grid;grid-template-columns:repeat(5,1fr);gap:8px;"></div>
        <div id="v5BotStanceRow" style="font-size:12.5px;color:var(--ink-variant);line-height:1.5;"></div>
      </div>
      <div class="ws-modal-grid" style="display:grid;grid-template-columns:minmax(220px,280px) 1fr;gap:14px;">
        <div style="border:1px solid var(--outline);border-radius:10px;background:#FAFAFA;padding:10px;display:flex;flex-direction:column;gap:6px;">
          <div id="v5WsUpRow"></div>
          <div id="v5WsEntries" style="display:flex;flex-direction:column;gap:4px;"></div>
        </div>
        <div id="v5WsPreviewPane" style="border:1px solid var(--outline);border-radius:10px;background:#FFFFFF;padding:14px 16px;display:flex;flex-direction:column;gap:10px;min-width:0;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
            <div id="v5WsFileHead" class="mono-xs" style="color:var(--ink-variant);">选择文件夹或文件查看内容</div>
            <div id="v5WsEditBtns" style="display:none;gap:6px;flex-wrap:wrap;">
              <button type="button" id="v5WsDownloadBtn" class="pill-btn pill-outline" style="padding:4px 10px;font-size:11.5px;" data-action="ws-download-file">下载此文件</button>
              <button type="button" id="v5WsEditToggleBtn" class="pill-btn pill-outline js-owner-only" style="padding:4px 10px;font-size:11.5px;" data-action="ws-toggle-edit">编辑正文</button>
              <button type="button" id="v5WsSaveBtn" class="pill-btn pill-primary" style="padding:4px 11px;font-size:11.5px;display:none;" data-action="ws-save-edit">保存修改</button>
            </div>
          </div>
          <div id="v5WsTableWrap" style="overflow-x:auto;max-width:100%;"></div>
          <div id="v5WsMdPreview" class="ws-md-preview" style="display:none;"></div>
          <textarea id="v5WsFileEditor" class="clean-input" style="display:none;min-height:260px;font-family:var(--font-mono);font-size:12.5px;line-height:1.6;resize:vertical;"></textarea>
          <details id="v5WsRawDetails" style="display:none;">
            <summary class="mono-xs" style="cursor:pointer;color:var(--primary);padding:4px 0;">查看原始文本</summary>
            <pre id="v5WsRawPre" style="margin:6px 0 0;white-space:pre-wrap;word-break:break-word;font-family:var(--font-mono);font-size:12px;line-height:1.55;color:var(--ink-variant);background:var(--surface-card);padding:10px;border-radius:8px;"></pre>
          </details>
          <pre id="v5WsFileBody" style="margin:0;white-space:pre-wrap;word-break:break-word;font-family:var(--font-mono);font-size:12.5px;line-height:1.6;color:var(--ink);"></pre>
        </div>
      </div>
      <div style="border-top:1px solid var(--outline-subtle);padding-top:10px;display:flex;flex-direction:column;gap:8px;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <strong style="font-size:13px;color:var(--primary);">按文件夹粒度定向授权（只放行单个文件夹给指定 AI 接手，绝不开放全局）</strong>
          <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
            <input id="v5WsGrantFolder" class="clean-input" style="width:170px;padding:5px 9px;font-size:12px;" placeholder="文件夹名，如 节点调查">
            <select id="v5WsGrantBot" class="clean-input" style="width:130px;padding:5px 9px;font-size:12px;"></select>
            <select id="v5WsGrantMode" class="clean-input" style="width:110px;padding:5px 9px;font-size:12px;">
              <option value="read">只读接手</option>
              <option value="write">协作写入</option>
            </select>
            <button type="button" class="pill-btn pill-primary" style="padding:5px 11px;font-size:12px;" data-action="ws-grant-add">开通文件夹授权</button>
          </div>
        </div>
        <div id="v5WsGrantsList" style="display:flex;flex-wrap:wrap;gap:6px;"></div>
      </div>
    </div>
  </div>

  <!-- 商业级统一应用内确认 / 输入 / 复制弹窗（彻底替代浏览器原生 confirm / prompt） -->
  <div id="tmDialogModal" class="tm-dialog-bg" hidden role="dialog" aria-modal="true" aria-labelledby="tmDialogTitle">
    <div class="tm-dialog-card">
      <div class="tm-dialog-head">
        <span id="tmDialogBadge" class="tm-dialog-badge primary">●</span>
        <div id="tmDialogTitle" class="tm-dialog-title">确认操作</div>
      </div>
      <div id="tmDialogMsg" class="tm-dialog-msg"></div>
      <div id="tmDialogNote" class="tm-dialog-note" hidden></div>
      <div id="tmDialogFields" style="display:none;flex-direction:column;gap:8px;"></div>
      <div id="tmDialogErr" class="mono-xs" style="color:var(--cinnabar);display:none;"></div>
      <div class="tm-dialog-actions">
        <button type="button" id="tmDialogCancelBtn" class="pill-btn pill-outline" style="padding:7px 14px;font-size:12.5px;">取消</button>
        <button type="button" id="tmDialogOkBtn" class="pill-btn pill-primary" style="padding:7px 16px;font-size:12.5px;">确定</button>
      </div>
    </div>
  </div>

  <!-- 手机端底部主导航栏（<=768px 显示） -->
  <nav class="mobile-bottom-nav" aria-label="手机主导航">
    <button type="button" class="mob-tab active" data-mob="rings" data-action="goto" data-view="rings"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><circle cx="12" cy="12" r="9"></circle><circle cx="12" cy="12" r="3"></circle></svg><span>年轮</span></button>
    <button type="button" class="mob-tab" data-mob="tasks" data-action="goto" data-view="tasks"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><rect x="3" y="4" width="18" height="16" rx="2"></rect><path d="M8 9h8M8 13h5"></path></svg><span>任务</span></button>
    <button type="button" class="mob-tab" data-mob="dream" data-action="goto" data-view="dream"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"></path></svg><span>晨间</span></button>
    <button type="button" class="mob-tab" data-mob="bots" data-action="goto" data-view="bots"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><rect x="3" y="11" width="18" height="10" rx="2"></rect><circle cx="12" cy="5" r="2"></circle><path d="M12 7v4"></path></svg><span>工位</span></button>
    <button type="button" class="mob-tab" data-mob="connectors" data-action="goto" data-view="connectors"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="7 10 12 15 17 10"></polyline><line x1="12" y1="15" x2="12" y2="3"></line></svg><span>数据</span></button>
    <button type="button" class="mob-tab" data-mob="chat" data-action="toggle-chat-panel"><svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"></path></svg><span>通讯</span></button>
  </nav>

  <!-- ==================== VIEW 1 (PRIMARY HOME): 光阴年轮 V2 主版 ==================== -->
  <div id="view-rings" style="display:flex;flex-direction:column;justify-content:space-between;min-height:calc(100vh - 28px);">
    <header class="topbar">
      <button type="button" class="brand-btn" data-action="sync" title="刷新同步状态">
        <span id="syncDot" class="sync-dot js-sync-dot"></span>
        <span class="brand-name">TrueMem · 真忆母仓</span>
        <span class="mono-xs" style="color:var(--ink-variant);border:1px solid var(--outline);padding:2px 8px;border-radius:6px;">光阴年轮</span>
      </button>

      <div class="spotlight-wrap">
        <label class="spotlight-pill">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#71717A" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="11" cy="11" r="7"></circle>
            <path d="M20 20l-3.5-3.5"></path>
          </svg>
          <input id="ringSearchInput" type="text" placeholder="检索原话记忆...">
          <button id="ringSearchClear" type="button" class="spotlight-clear" hidden aria-label="清除搜索">×</button>
        </label>
      </div>

      <nav class="pebble-nav" aria-label="快捷入口">
        <button type="button" class="pebble js-owner-only" style="background:#18181B;color:#fff;border-color:#18181B;" data-action="ingest-workspaces" data-bot="">汇入子仓</button>
        <button type="button" class="pebble pebble-ghost" data-action="goto" data-view="connectors">导入数据</button>
        <button type="button" id="navDreamBtn" class="pebble" data-action="goto" data-view="dream">晨间交付</button>
      </nav>
    </header>

    <main class="stage" style="gap:14px;padding:10px 0 8px;">
      <!-- Ring Spotlight Search Results Overlay (Shown only when searching) -->
      <section id="ringSearchHits" hidden></section>

      <div id="ringMainCanvas" style="display:flex;flex-direction:column;gap:14px;">
      <div style="font-size:12.5px;color:var(--ink-variant);margin:2px 0 4px;">按来源筛选独立年轮，或前往「工位」管理子仓与打包导出。</div>
      <div class="rings-toolbar">
        <div class="pebble-nav" aria-label="年轮刻度精度">
          <button type="button" class="pebble active" data-action="ring-mode" data-mode="all">全量年轮</button>
          <button type="button" class="pebble" data-action="ring-mode" data-mode="month">当月深潜</button>
          <button type="button" class="pebble" data-action="ring-mode" data-mode="milestone">月度脉络</button>
        </div>
        <div id="ringCalibStrip" class="calib-strip"></div>
      </div>

      <!-- Active Thought Constellation Banner (Shown only when search star-trail is lit on dial) -->
      <div id="constellationBar" class="constellation-bar" hidden>
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;min-width:0;">
          <span class="tile-dot dot-cinnabar"></span>
          <span id="constellationLabel" style="font-family:var(--font-serif);font-size:14px;font-weight:600;color:var(--ink);">思想星轨</span>
          <span id="constellationMeta" class="mono-xs" style="color:var(--cinnabar);"></span>
        </div>
        <div style="display:flex;align-items:center;gap:12px;flex-shrink:0;">
          <button type="button" class="text-action act-primary" style="font-size:12px;" data-action="reopen-constellation-hits">查看原话列表</button>
          <button type="button" class="text-action act-cinnabar" style="font-size:12px;" data-action="clear-constellation">退出星轨 ✕</button>
        </div>
      </div>

      <div class="rings-stage">
        <!-- Left: 3-Ring Real-Data Horological Dial -->
        <div style="display:flex;align-items:center;justify-content:center;">
          <svg id="chronoDial" viewBox="0 0 480 480" style="width:100%;max-width:412px;user-select:none;cursor:crosshair;" role="img" aria-label="光阴年轮精密表盘">
            <circle cx="240" cy="240" r="214" fill="none" stroke="#D6D3CB" stroke-width="1"></circle>
            <circle cx="240" cy="240" r="192" fill="none" stroke="#EAE6DC" stroke-width="1"></circle>
            <circle cx="240" cy="240" r="160" fill="none" stroke="#D6D3CB" stroke-width="1" stroke-dasharray="2 6"></circle>
            <circle cx="240" cy="240" r="118" fill="none" stroke="#EAE6DC" stroke-width="1"></circle>
            <circle cx="240" cy="240" r="76" fill="#FDFCF9" stroke="#D6D3CB" stroke-width="1"></circle>
            <g id="dialTicks"></g>
            <g id="dialArcs"></g>
            <g id="dialBgDots"></g>
            <g id="dialTrail"></g>
            <g id="dialDots"></g>
            <g id="dial-pointer-group">
              <line x1="240" y1="164" x2="240" y2="30" stroke="#C83E2B" stroke-width="1.5"></line>
              <circle cx="240" cy="48" r="5" fill="#C83E2B"></circle>
            </g>
            <text id="dialCenterMonth" x="240" y="236" text-anchor="middle" fill="#1B1C19" font-family="Noto Serif SC, Songti SC, serif" font-size="22" font-weight="600">----.--</text>
            <text id="dialCenterSub" x="240" y="258" text-anchor="middle" fill="#71717A" font-family="Source Code Pro, Consolas, monospace" font-size="10" letter-spacing="1.2">加载中…</text>
          </svg>
        </div>

        <!-- Right: Focused Curatorial Placard + Stitch Hairline Neighbor Axis (Zero-Jump Fixed Geometry) -->
        <div class="ring-placard">
          <div class="ring-meta-bar">
            <span class="tile-dot dot-cinnabar"></span>
            <span id="ringDate" class="mono-xs" style="color:var(--ink);flex-shrink:0;">----.--.--</span>
            <span style="width:20px;height:1px;background:var(--ring-hairline);display:inline-block;flex-shrink:0;"></span>
            <span id="ringSource" class="mono-xs ring-meta-source">---</span>
          </div>

          <blockquote id="ringQuote" class="ring-quote">轻拨年轮，唤醒对应时刻的真忆。</blockquote>
          <p id="ringEssence" class="ring-essence"></p>

          <div style="display:flex;align-items:center;gap:16px;flex-wrap:nowrap;">
            <button type="button" id="ringDiveBtn" class="pill-btn" style="background:var(--ink);color:var(--surface);padding:11px 24px;">潜入 100% 现场原话 →</button>
            <button type="button" id="ringZoomMonthBtn" class="text-action act-primary" style="font-size:12.5px;white-space:nowrap;">放大当月年轮 →</button>
          </div>

          <div class="neighbor-axis">
            <span id="neighborHeading" class="mono-xs" style="margin-bottom:4px;">前后相邻时刻</span>
            <div id="ringNeighbors"></div>
          </div>
        </div>
      </div>

      <!-- Continuous Vermilion Scrubber + Fixed Zero-Jump Stepper + Single-Row Month Quick-Jumps -->
      <div class="scrub-wrap">
        <div class="scrub-head">
          <span id="scrubOrigin" class="mono-xs" style="justify-self:start;">最早</span>
          <div class="scrub-stepper">
            <button type="button" class="step-pill" id="ringPrevStep" title="上一刻 (键盘 ←)">‹ 上一刻</button>
            <span id="scrubLabel" class="mono-xs scrub-readout">刻度 01 / 01</span>
            <button type="button" class="step-pill" id="ringNextStep" title="下一刻 (键盘 →)">下一刻 ›</button>
          </div>
          <span id="scrubPresent" class="mono-xs" style="justify-self:end;">最新</span>
        </div>
        <input id="ringScrubber" type="range" min="0" max="0" step="1" value="0" class="vermilion-range" aria-label="光阴全量刻度滑块">
        <div id="ringMonthJumps" class="month-jumps"></div>
      </div>
      </div>
    </main>

    <footer class="quiet-foot">
      <span id="ringsRangeMeta" class="mono-xs">CHRONO-RINGS · LOCAL-FIRST SANCTUARY</span>
      <span class="mono-xs">拖动时间轴或点上方 Bot 切换专属年轮 · 你的私人记忆库，随时打包带走</span>
    </footer>
  </div>

</div>

<div id="qaSandboxBanner" class="qa-sandbox-bar" hidden></div>
<div id="toast" class="toast"></div>

<script>
const app = {
  view: 'rings',
  overview: null,
  // Verbatim screen state
  vbSid: null,
  vbTab: 'turns',
  vbStart: 1,
  vbHighlightTurn: null,
  vbErrorsOnly: false,
  // Rings V2 state
  ringRaw: null,
  ringMode: 'all',      // 'all' | 'month' | 'milestone'
  ringBucket: '',
  ringMonth: '',
  ringActiveList: [],
  ringIdx: 0,
  lastSearchData: null,
  constellation: null,  // { query, sidSet: Set<string>, tools: [] } | null
  // Dream & Proactive Engine Workbench state
  dreamData: null,
  dreamSubTab: 'handoff', // 'handoff' | 'trackers' | 'roles' | 'engine' | 'episodes' | 'rules' | 'snapshots'
  selectedEpisodeId: null,
  dreamTrack: 'ALL',
  dreamPollTimer: null,
  // Proactive Engine V5.0 state
  peData: null,
  peDomainFilter: 'ALL',
  pePollTimer: null,
  peRolesDraft: [],
  // Connectors Hub V4.0 state
  connData: null,
  connPollTimer: null,
};

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function toast(msg, ms = 2800) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  clearTimeout(window.__t);
  window.__t = setTimeout(() => { el.style.display = 'none'; }, ms);
}

async function api(url, opts) {
  const res = await fetch(url, opts);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

function updateSideRailActive(viewName) {
  const mapped = viewName === 'verbatim' ? 'rings' : viewName;
  document.querySelectorAll('.rail-btn[data-rail]').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.rail === mapped);
  });
}

function showView(name, opts = {}) {
  app.view = name;
  ['rings', 'tasks', 'bots', 'connectors', 'verbatim', 'dream', 'ingest'].forEach(v => {
    const el = document.getElementById(`view-${v}`);
    if (el) el.hidden = (v !== name);
  });
  updateSideRailActive(name);
  document.querySelectorAll('.mob-tab[data-mob]').forEach(b => {
    b.classList.toggle('active', b.dataset.mob === name);
  });
  if (!opts.skipScrollReset) {
    window.scrollTo({ top: 0, behavior: 'instant' });
  }
  const hasCachedDom =
    (name === 'dream' && Boolean(app.peData)) ||
    (name === 'tasks' && Boolean(v5TaskData)) ||
    (name === 'rings' && Array.isArray(app.ringActiveList) && app.ringActiveList.length > 0) ||
    (name === 'bots' && Array.isArray(window._v5PairedBots));
  if (opts.preserveDom && hasCachedDom) {
    return;
  }
  if (name === 'dream') loadDreamView();
  if (name === 'ingest') loadIngestView();
  if (name === 'rings') loadRingsView();
  if (name === 'tasks') loadTasksView();
  if (name === 'bots') loadBotsView();
  if (name === 'connectors') { loadConnectorsView(); loadAuditView(); loadCloudSyncView(); }
}

function updateTasksNavBadge(cnt) {
  const n = Number(cnt || 0);
  const b = document.getElementById('railTasksBadge');
  if (!b) return;
  if (n > 0) {
    b.textContent = n > 99 ? '99+' : String(n);
    b.hidden = false;
  } else {
    b.hidden = true;
  }
}

function updateDreamNavBadge(unreadCnt, pendingCards = null) {
  const pCards = pendingCards !== null ? Number(pendingCards || 0) : Number(app.overview?.pending_proactive_cards || 0);
  const n = Number(unreadCnt || 0) + pCards;
  const btn = document.getElementById('navDreamBtn');
  if (btn) {
    if (n > 0) {
      btn.innerHTML = `晨间交付 <span class="mini-pill is-cinnabar" style="margin-left:4px;padding:1px 6px;font-weight:600;">☾ ${n}</span>`;
    } else {
      btn.textContent = '晨间交付';
    }
  }
  const railBadge = document.getElementById('railDreamBadge');
  if (railBadge) {
    if (n > 0) {
      railBadge.textContent = n > 99 ? '99+' : String(n);
      railBadge.hidden = false;
    } else {
      railBadge.hidden = true;
    }
  }
}

async function loadOverview() {
  const data = await api('/api/overview');
  app.overview = data;
  app.edition = (data && data.runtime && data.runtime.edition) ? data.runtime.edition : 'local';
  const verEl = document.getElementById('railVersionBadge');
  if (verEl && data && data.runtime && data.runtime.version) {
    verEl.textContent = `v${data.runtime.version}`;
  }
  updateDreamNavBadge(data.unread_dream_episodes || 0, data.pending_proactive_cards || 0);
  updateTasksNavBadge(data.task_attention_count || 0);
  const isCloud = app.edition === 'cloud';
  ['railScanBtn', 'connLocalHero', 'connLocalRadar', 'connLocalCustom', 'connCloudSyncCard'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.hidden = isCloud;
  });
  const ct = document.getElementById('connTopMeta');
  if (ct && isCloud) ct.textContent = 'CLOUD VAULT · DATA SOVEREIGNTY';
  fetch('/api/auth/status').then(r => r.json()).then(st => {
    app.authRole = st.role || 'owner';
    app.authUser = st.username || 'owner';
    const lb = document.getElementById('railLogoutBtn');
    if (lb) lb.hidden = !st.enabled;
    const mlb = document.getElementById('mobLogoutBtn');
    if (mlb) mlb.hidden = !st.enabled;
    const isReadonlyGuest = app.authRole === 'qa_guest';
    document.querySelectorAll('.js-owner-only').forEach(el => {
      el.hidden = isReadonlyGuest;
    });
    renderQaSandboxBanner();
  }).catch(() => {});
}

function renderQaSandboxBanner() {
  const qaBar = document.getElementById('qaSandboxBanner');
  if (!qaBar) return;
  if (app.authRole !== 'qa_sandbox') {
    document.body.classList.remove('qa-sandbox-mode');
    qaBar.hidden = true;
    return;
  }
  document.body.classList.add('qa-sandbox-mode');
  let collapsed = false;
  try { collapsed = sessionStorage.getItem('tm_qa_banner_collapsed') === '1'; } catch (_) {}
  qaBar.classList.toggle('is-collapsed', collapsed);
  if (collapsed) {
    qaBar.innerHTML = `<span style="width:7px;height:7px;border-radius:50%;background:#22C55E;display:inline-block;flex-shrink:0;"></span><button type="button" id="qaBannerExpandBtn" style="background:transparent;border:0;color:#FAFAFA;cursor:pointer;font-size:11.5px;padding:0;line-height:1;">QA 沙箱 · 展开</button>`;
    const expBtn = document.getElementById('qaBannerExpandBtn');
    if (expBtn) expBtn.onclick = () => {
      try { sessionStorage.setItem('tm_qa_banner_collapsed', '0'); } catch (_) {}
      renderQaSandboxBanner();
    };
  } else {
    qaBar.innerHTML = `<span style="width:7px;height:7px;border-radius:50%;background:#22C55E;display:inline-block;flex-shrink:0;"></span><span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">QA 演练沙箱 (${esc(app.authUser)}) · 全按钮可真点实测，零改动生产数据</span><button type="button" id="qaBannerCollapseBtn" aria-label="收起提示" style="background:transparent;border:0;color:#A1A1AA;cursor:pointer;font-size:13px;padding:0 2px;line-height:1;">×</button>`;
    const colBtn = document.getElementById('qaBannerCollapseBtn');
    if (colBtn) colBtn.onclick = () => {
      try { sessionStorage.setItem('tm_qa_banner_collapsed', '1'); } catch (_) {}
      renderQaSandboxBanner();
    };
  }
  qaBar.hidden = false;
}

async function locateSessionOnRings(targetSid) {
  showView('rings');
  document.getElementById('ringSearchInput').value = '';
  document.getElementById('ringSearchClear').hidden = true;
  document.getElementById('ringSearchHits').hidden = true;
  document.getElementById('ringMainCanvas').hidden = false;
  app.ringMode = 'all';
  if (!app.ringRaw || app.ringBucket) {
    app.ringBucket = '';
    await loadRingsView(true);
  } else {
    rebuildRingActiveList(false);
  }
  const foundIdx = app.ringActiveList.findIndex(x => x.session_id === targetSid);
  if (foundIdx >= 0) {
    renderRingMoment(foundIdx);
    toast('已将光阴指针拨动至该条记忆');
  } else {
    await openVerbatimView(targetSid);
  }
}

async function runRingSearch(q) {
  const query = (q || '').trim();
  const hitArea = document.getElementById('ringSearchHits');
  const mainCanvas = document.getElementById('ringMainCanvas');
  document.getElementById('ringSearchClear').hidden = !query;

  if (!query) {
    hitArea.hidden = true;
    mainCanvas.hidden = false;
    return;
  }
  mainCanvas.hidden = true;
  hitArea.hidden = false;
  const totalMsgCnt = Number(app.overview?.stats?.messages || app.overview?.total_messages || 0);
  const totalMsgLabel = totalMsgCnt > 0 ? `${totalMsgCnt.toLocaleString()} 条本地原话` : '本地原话库';
  hitArea.innerHTML = `<div class="mono-xs" style="text-align:center;padding:36px 0;">正在 ${totalMsgLabel}中去重检索 “${esc(query)}” ...</div>`;

  const qs = new URLSearchParams({ q: query, bucket: app.ringBucket, limit: '24' });
  const data = await api(`/api/search?${qs}`);
  app.lastSearchData = data;
  if (!data.hits.length) {
    hitArea.innerHTML = `<div style="text-align:center;padding:48px 0;color:var(--ink-variant);">未检索到包含 “${esc(query)}” 的原话标本</div>`;
    return;
  }
  const toks = query.split(/\s+/).filter(Boolean);
  const hi = (txt) => {
    let out = esc(txt);
    for (const tk of toks) {
      out = out.replace(new RegExp(tk.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'gi'), m => `<mark>${m}</mark>`);
    }
    return out;
  };
  const toolCnt = (data.tool_breakdown || []).length;
  const toolSummary = (data.tool_breakdown || []).slice(0, 4).map(t => `${t.bucket.split(' ')[0]} ${t.count}`).join(' · ');
  const foldedNote = data.folded_count > 0 ? ` · 已自动净屏折叠 ${data.folded_count} 处重复上下文` : '';
  const totalMatched = data.total_matched_sessions || data.count;

  hitArea.innerHTML = `<div class="hit-stack">` +
    `<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;padding:0 6px;">` +
      `<span class="mono-xs">跨 ${toolCnt} 个工具命中 ${totalMatched} 场独立对话${foldedNote}${toolSummary ? ' (' + esc(toolSummary) + ')' : ''}</span>` +
      `<div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;">` +
        `<button type="button" class="pill-btn" style="background:var(--cinnabar);color:#fff;padding:7px 16px;font-size:12px;" data-action="light-constellation">◎ 在年轮表盘点亮这 ${totalMatched} 场思想星轨</button>` +
        `<button type="button" class="text-action act-muted" data-action="clear-ring-search">返回年轮表盘 ✕</button>` +
      `</div>` +
    `</div>` +
    data.hits.map(h => {
      const turnBadges = (h.hit_count_in_session || 1) > 1
        ? `<span class="mini-pill is-cinnabar">本会话命中 ${h.hit_count_in_session} 处</span>`
        : '';
      const dupBadge = (h.duplicate_context_count || 0) > 0
        ? `<span class="mini-pill">已折叠 ${h.duplicate_context_count} 处同摘要克隆</span>`
        : '';
      return `
      <div class="hit-item" style="cursor:default;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;">
          <div class="hit-meta-badges">
            <span class="mono-xs" style="color:var(--primary);">${esc(h.display_date)} · ${esc(h.source_bucket).toUpperCase()} · 第 ${h.turn_no} 轮</span>
            ${turnBadges}${dupBadge}
          </div>
          <div style="display:flex;align-items:center;gap:14px;">
            <button type="button" class="text-action act-cinnabar" style="font-size:12px;" data-action="ring-locate" data-sid="${esc(h.session_id)}">拨动年轮至此 ◎</button>
            <button type="button" class="text-action act-primary" style="font-size:12px;" data-action="open-verbatim" data-sid="${esc(h.session_id)}" data-turn="${h.turn_no}">潜入原话 →</button>
          </div>
        </div>
        <div style="font-family:var(--font-serif);font-size:17px;font-weight:600;margin-top:6px;">${esc(h.clean_title)}</div>
        <div class="hit-quote">${hi(h.snippet)}</div>
      </div>`;
    }).join('') + `</div>`;
}

async function activateConstellationFromSearch() {
  const data = app.lastSearchData;
  if (!data || !(data.matched_session_ids || []).length) return;
  app.constellation = {
    query: data.query,
    sidSet: new Set(data.matched_session_ids),
    tools: data.tool_breakdown || [],
  };
  document.getElementById('ringSearchHits').hidden = true;
  document.getElementById('ringMainCanvas').hidden = false;
  app.ringMode = 'all';
  if (!app.ringRaw) {
    await loadRingsView(true);
  } else {
    rebuildRingActiveList(true);
  }
  toast(`已在光阴年轮点亮「${data.query}」思想星轨（共 ${app.ringActiveList.length} 枚刻度）`);
}

function clearConstellation(silent = false) {
  if (!app.constellation) return;
  app.constellation = null;
  document.getElementById('constellationBar').hidden = true;
  document.getElementById('ringSearchInput').value = '';
  document.getElementById('ringSearchClear').hidden = true;
  rebuildRingActiveList(true);
  if (!silent) toast('已恢复全量光阴年轮');
}

// ==================== VIEW 2: 100% VERBATIM ARCHIVE ====================
function fixTruncatedActionLabel(rawLabel) {
  const s = String(rawLabel || '');
  const m = s.match(/^(.*)\(([A-Za-z0-9_\-\u4e00-\u9fff]{3,})\)$/);
  if (!m) return s;
  const pref = m[1], cand = m[2].toLowerCase();
  const known = ((window._v5PairedBots || []).map(x => x.agent).concat((v5TaskData && v5TaskData.bots) || [])).filter(Boolean);
  if (known.some(k => String(k).toLowerCase() === cand)) return s;
  const hits = known.filter(k => String(k).toLowerCase().startsWith(cand));
  return hits.length === 1 ? `${pref}(${hits[0]})` : s;
}

const VB_RETURN_LABELS = {
  tasks: '返回任务大厅',
  dream: '返回晨间交付',
  bots: '返回员工工位',
  connectors: '返回数据同步',
  ingest: '返回入库记录',
  rings: '返回光阴年轮',
};

function renderVerbatimTicketActionBar(ticketId, cardId) {
  const bar = document.getElementById('vbTicketActionBar');
  if (!bar) return;
  const isReadonlyGuest = app.authRole === 'qa_guest';
  const backLabel = VB_RETURN_LABELS[app.vbReturnView] || '返回原位置';

  // Case 1: Opened from Task Hall ticket
  if (ticketId && v5TaskData && Array.isArray(v5TaskData.tickets)) {
    const t = v5TaskData.tickets.find(x => String(x.id) === String(ticketId));
    if (t) {
      const st = String(t.state || 'open');
      let btns = '';
      if (!isReadonlyGuest) {
        if ((st === 'needs_boss' || st === 'blocked') && t.ticket_kind === 'cleanup_proposal') {
          btns = `<button type="button" class="pill-btn" style="background:var(--cinnabar);color:#fff;padding:7px 14px;font-size:13px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="approve_cleanup">老板批准移入回收站（软隐藏）</button>
                  <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:13px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="reject_cleanup">驳回并保留全部数据</button>`;
        } else if (st === 'needs_boss' || st === 'blocked') {
          btns = `<button type="button" class="pill-btn pill-primary" style="padding:7px 15px;font-size:13px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="resolve_boss">批示放行</button>
                  <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:13px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="reassign">改派</button>
                  <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:13px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="close">直接关闭</button>`;
        } else if (st === 'review') {
          btns = `<button type="button" class="pill-btn pill-primary" style="padding:7px 15px;font-size:13px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="approve">验收通过</button>
                  <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:13px;color:var(--cinnabar);" data-action="task-act" data-id="${esc(t.id)}" data-tact="reject">打回重做</button>`;
        } else if (st === 'open' || st === 'in_progress') {
          btns = `<button type="button" class="pill-btn pill-primary" style="padding:7px 14px;font-size:13px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="approve">标记完成</button>
                  <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:13px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="reassign">改派</button>
                  <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:13px;color:var(--cinnabar);" data-action="task-act" data-id="${esc(t.id)}" data-tact="block">标记阻塞</button>`;
        }
      }
      bar.hidden = false;
      bar.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span class="st-badge ${esc(st)}">${esc(V5_STATE_CN[st] || st)}</span>
            <strong style="font-size:14px;color:var(--ink);">关联工单 ${esc(t.id)} · ${esc(t.title)}</strong>
          </div>
          <span class="mono-xs" style="color:var(--ink-variant);">指派：${esc(t.to || '')} · 审阅后可直接批复并自动回到原位置</span>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          ${btns}
          <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:13px;margin-left:auto;" data-action="go-back">← ${esc(backLabel)}</button>
        </div>`;
      return;
    }
  }

  // Case 2: Opened from Morning Delivery (晨间交付) handoff card
  if (cardId && app.peData && Array.isArray(app.peData.cards)) {
    const c = app.peData.cards.find(x => String(x.card_id) === String(cardId));
    if (c) {
      const isPending = c.status === 'pending';
      const tp = (c.ticket_proposal && typeof c.ticket_proposal === 'object') ? c.ticket_proposal : null;
      let btns = '';
      if (isPending && !isReadonlyGuest) {
        btns = (c.actions || []).map((a, idx) => {
          const cleanLbl = fixTruncatedActionLabel(a.label);
          const cls = a.action_type === 'dispatch_ticket' ? 'is-primary' : (a.action_type === 'track' ? 'is-track' : (idx === 0 ? 'is-primary' : ''));
          return `<button type="button" class="pe-act-btn ${cls}" data-action="pe-card-act" data-cid="${esc(c.card_id)}" data-atype="${esc(a.action_type)}" data-label="${esc(cleanLbl)}" data-to="${esc(tp?.to || 'all')}">${esc(cleanLbl)}</button>`;
        }).join('') +
        (!((c.actions || []).some(a => a.action_type === 'dispatch_ticket')) ? `<button type="button" class="pe-act-btn" data-action="pe-card-act" data-cid="${esc(c.card_id)}" data-atype="dispatch_ticket" data-label="转为工单派发" data-to="${esc(tp?.to || 'all')}">转为工单派发</button>` : '') +
        `<button type="button" class="pe-act-btn is-quiet" data-action="pe-card-act" data-cid="${esc(c.card_id)}" data-atype="snooze" data-label="先放着">先放着</button>` +
        `<button type="button" class="pe-act-btn is-quiet" data-action="pe-card-act" data-cid="${esc(c.card_id)}" data-atype="dismiss" data-label="不管">不管</button>`;
      }
      bar.hidden = false;
      bar.innerHTML = `
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span class="mini-pill ${c.domain === 'decision' ? 'is-cinnabar' : ''}">${esc(c.domain_label || c.domain)}</span>
            <strong style="font-size:14px;color:var(--ink);">来源交付卡 · ${esc(c.title)}</strong>
          </div>
          <span class="mono-xs" style="color:var(--ink-variant);">核验原话后可直接就地拍板，返回时自动回到原滚动位置</span>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          ${btns}
          <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:13px;margin-left:auto;" data-action="go-back">← ${esc(backLabel)}</button>
        </div>`;
      return;
    }
  }

  // Case 3: General verbatim read (from Rings / Search / etc.) — always provide convenient bottom return button
  bar.hidden = false;
  bar.innerHTML = `
    <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
      <span class="mono-xs" style="color:var(--ink-variant);">已阅读到底部 · 返回时将自动恢复原页面浏览位置</span>
      <button type="button" class="pill-btn pill-outline" style="padding:7px 13px;font-size:13px;" data-action="go-back">← ${esc(backLabel)}</button>
    </div>`;
}

async function returnFromVerbatim(opts = {}) {
  const targetView = (app.vbReturnView && app.vbReturnView !== 'verbatim') ? app.vbReturnView : 'rings';
  const targetTicketId = app.vbTicketId || '';
  const targetCardId = app.vbCardId || '';
  const savedScroll = Number(app.vbReturnScroll || 0);
  const needRefresh = Boolean(opts.refresh);
  showView(targetView, { preserveDom: !needRefresh, skipScrollReset: true });
  if (needRefresh) {
    if (targetView === 'dream') await loadDreamView();
    else if (targetView === 'tasks') await loadTasksView();
  }
  const restoreFocus = () => {
    if (savedScroll > 0) window.scrollTo({ top: savedScroll, behavior: 'instant' });
    let anchor = null;
    if (targetView === 'tasks' && targetTicketId) {
      anchor = document.querySelector(`[data-ticket-card="${CSS.escape(targetTicketId)}"]`);
    } else if (targetView === 'dream' && targetCardId) {
      anchor = document.querySelector(`[data-proactive-card="${CSS.escape(targetCardId)}"]`);
    }
    if (anchor) {
      // 保持精确原滚动位置，仅当目标卡片完全移出视口外时才回滚至可见范围
      const rect = anchor.getBoundingClientRect();
      if (rect.bottom <= 0 || rect.top >= window.innerHeight) {
        anchor.scrollIntoView({ behavior: 'instant', block: 'nearest' });
      }
      document.querySelectorAll('.tm-return-highlight').forEach(x => x.classList.remove('tm-return-highlight'));
      clearTimeout(app._retHlTimer);
      anchor.classList.add('tm-return-highlight');
      app._retHlTimer = setTimeout(() => {
        document.querySelectorAll('.tm-return-highlight').forEach(x => x.classList.remove('tm-return-highlight'));
      }, 1400);
    }
  };
  requestAnimationFrame(() => {
    restoreFocus();
    setTimeout(restoreFocus, 60);
  });
}

async function openVerbatimView(sid, targetTurn = null, opts = {}) {
  const prevView = app.view && app.view !== 'verbatim' ? app.view : (app.vbReturnView || 'rings');
  app.vbReturnView = opts.returnView || prevView;
  app.vbReturnScroll = window.scrollY || document.documentElement.scrollTop || 0;
  app.vbTicketId = opts.ticketId || '';
  app.vbCardId = opts.cardId || '';
  app.vbSid = sid;
  app.vbTab = 'turns';
  app.vbHighlightTurn = targetTurn;
  app.vbStart = targetTurn ? Math.max(1, targetTurn - 3) : 1;
  app.vbErrorsOnly = false;
  const backLbl = document.getElementById('vbBackLabel');
  if (backLbl) backLbl.textContent = VB_RETURN_LABELS[app.vbReturnView] || '返回光阴年轮';
  renderVerbatimTicketActionBar(app.vbTicketId, app.vbCardId);
  showView('verbatim');

  document.getElementById('vbTabTurns').classList.add('active');
  document.getElementById('vbTabTraces').classList.remove('active');
  document.getElementById('vbStream').innerHTML = `<div class="mono-xs">正在读取本地 SQLite 原文真迹...</div>`;

  const meta = await api(`/api/session/${encodeURIComponent(sid)}`);
  document.getElementById('vbHero').className = `verbatim-hero watercolor-${meta.wash === 'violet' ? 'violet' : (meta.wash === 'indigo' ? 'indigo' : 'amber')}`;
  document.getElementById('vbMeta').textContent = `${meta.display_date} · ${meta.source_platform.toUpperCase()} · ${meta.total_messages_stored} 轮真迹 · ${meta.total_traces_stored} 条轨迹`;
  document.getElementById('vbTitle').textContent = meta.clean_title;
  document.getElementById('vbBullets').innerHTML = (meta.bullets || []).map(b =>
    `<li><span class="essence-dot"></span><span>${esc(b)}</span></li>`
  ).join('');
  document.getElementById('vbFootLeft').textContent = `VERBATIM LOG · ${meta.total_messages_stored} TURNS SEALED · ID ${meta.session_id}`;

  const obs = document.getElementById('vbObsidianLink');
  if (meta.obsidian_uri && app.edition !== 'cloud') { obs.href = meta.obsidian_uri; obs.hidden = false; }
  else { obs.hidden = true; }

  await loadVerbatimTurns();
}

async function loadVerbatimTurns() {
  const seq = (app.vbReqSeq = (app.vbReqSeq || 0) + 1);
  const qs = new URLSearchParams({ start: String(app.vbStart), limit: '25', max_chars: '28000' });
  const data = await api(`/api/session/${encodeURIComponent(app.vbSid)}/turns?${qs}`);
  if (seq !== app.vbReqSeq || app.vbTab !== 'turns') return;
  const turns = data.turns || [];
  const firstT = turns.length ? turns[0].turn_no : app.vbStart;
  const lastT = turns.length ? turns[turns.length - 1].turn_no : app.vbStart;

  document.getElementById('vbPager').innerHTML = `
    <button type="button" class="quiet-btn" ${firstT <= 1 ? 'disabled' : ''} data-action="vb-page" data-start="${Math.max(1, firstT - 25)}">← 上一页</button>
    <span class="mono-xs">第 ${firstT}–${lastT} 轮</span>
    <button type="button" class="quiet-btn" ${!data.has_more ? 'disabled' : ''} data-action="vb-page" data-start="${data.next_turn || (lastT + 1)}">下一页 →</button>
  `;

  document.getElementById('vbStream').innerHTML = turns.length
    ? turns.map(t => {
        const isUser = t.role === 'user';
        const hi = app.vbHighlightTurn && t.turn_no === app.vbHighlightTurn ? 'is-highlight' : '';
        return `
          <article class="turn-entry ${isUser ? 'is-user' : ''} ${hi}" id="vb_turn_${t.turn_no}">
            <span class="mono-xs" style="color:${isUser ? 'var(--primary)' : 'var(--secondary)'};">
              ${isUser ? '你' : esc(t.role).toUpperCase()} · #${t.turn_no} ${t.ts ? '· ' + esc(t.ts) : ''}
            </span>
            <p class="turn-body">${esc(t.content)}</p>
          </article>
        `;
      }).join('')
    : `<div class="mono-xs">该标本暂无文本消息，可切换至「工具与报错轨迹」。</div>`;

  if (app.vbHighlightTurn) {
    const target = document.getElementById(`vb_turn_${app.vbHighlightTurn}`);
    if (target) target.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }
}

async function loadVerbatimTraces() {
  const seq = (app.vbReqSeq = (app.vbReqSeq || 0) + 1);
  const qs = new URLSearchParams({ errors_only: app.vbErrorsOnly ? '1' : '0', limit: '150' });
  const data = await api(`/api/session/${encodeURIComponent(app.vbSid)}/traces?${qs}`);
  if (seq !== app.vbReqSeq || app.vbTab !== 'traces') return;
  document.getElementById('vbPager').innerHTML = `
    <label class="mono-xs" style="display:inline-flex;align-items:center;gap:6px;cursor:pointer;">
      <input type="checkbox" ${app.vbErrorsOnly ? 'checked' : ''} id="vbErrOnlyChk"> 仅看报错
    </label>
    <span class="mono-xs">共 ${data.count} 条轨迹</span>
  `;
  document.getElementById('vbErrOnlyChk').addEventListener('change', e => {
    app.vbErrorsOnly = e.target.checked;
    loadVerbatimTraces();
  });
  document.getElementById('vbStream').innerHTML = data.traces.length
    ? data.traces.map(tr => `
        <div class="trace-entry ${tr.is_error ? 'is-err' : ''}">
          <div style="display:flex;justify-content:space-between;gap:10px;margin-bottom:4px;">
            <span class="mono-xs" style="color:${tr.is_error ? 'var(--cinnabar)' : 'var(--secondary)'};">
              #${tr.seq} · ${esc(tr.trace_kind).toUpperCase()} · ${esc(tr.tool_name)} ${tr.skill_name ? '· SKILL:' + esc(tr.skill_name) : ''}
            </span>
            <span class="mono-xs">${esc(tr.ts || '')}</span>
          </div>
          ${tr.target_path ? `<div class="mono-xs" style="margin-bottom:2px;">PATH: ${esc(tr.target_path)}</div>` : ''}
          ${tr.args_preview ? `<div class="mono-xs" style="word-break:break-all;">ARGS: ${esc(tr.args_preview)}</div>` : ''}
          ${tr.error_preview ? `<div class="mono-xs" style="color:var(--cinnabar);margin-top:4px;word-break:break-all;">ERR: ${esc(tr.error_preview)}</div>` : ''}
        </div>
      `).join('')
    : `<div class="mono-xs">当前条件下无工具轨迹记录。</div>`;
}

// ==================== VIEW 3: PERSONAL PROACTIVE ENGINE & DREAM ====================
async function loadDreamView() {
  const [d, pe] = await Promise.all([api('/api/dream'), api('/api/proactive/dashboard')]);
  app.dreamData = d;
  app.peData = pe;
  app.peRolesDraft = (pe.roles || []).map(r => ({ ...r }));
  document.getElementById('dreamTopMeta').textContent = `AUTO DREAM · ${pe.pending_count || 0} PENDING · ${pe.active_trackers_count || 0} TRACKING`;

  // Populate model badge & config form
  const cfg = d.config || {};
  document.getElementById('dreamModelBadge').textContent = cfg.has_api_key
    ? `当前引擎：${cfg.model || cfg.provider} (${cfg.api_key_masked || 'Ollama'})`
    : '尚未配置模型 Key（点上方「⚙ 设置」）';
  document.getElementById('dCfgProvider').value = cfg.provider || 'deepseek';
  document.getElementById('dCfgModel').value = cfg.model || '';
  document.getElementById('dCfgBaseUrl').value = cfg.base_url || '';
  document.getElementById('dCfgApiKey').value = '';
  document.getElementById('dCfgApiKey').placeholder = cfg.api_key_masked ? `已保存：${cfg.api_key_masked}（留空保持不变）` : '贴入 API Key（支持自动识别厂商）';
  populateModelDropdown(cfg.provider || 'deepseek', cfg.model || '', null);

  // Populate sleep daemon config & badges
  const scfg = d.sleep_config || {};
  const sleepOn = Boolean(scfg.enabled);
  const toggleSleepBtn = document.getElementById('toggleSleepDaemonBtn');
  if (toggleSleepBtn) {
    toggleSleepBtn.textContent = sleepOn ? '自动做梦：开启' : '自动做梦：关闭';
    toggleSleepBtn.style.borderColor = sleepOn ? 'var(--emerald)' : 'var(--outline)';
    toggleSleepBtn.style.color = sleepOn ? 'var(--emerald)' : 'var(--ink-variant)';
  }
  const sBadge = document.getElementById('dreamSleepBadge');
  if (sBadge) {
    sBadge.textContent = sleepOn
      ? `● 副本待命 · 闲置 ${scfg.idle_minutes || 20}m 或 ${scfg.night_start || '23:00'}–${scfg.night_end || '07:00'} 自动做梦`
      : '○ 自动做梦已暂停';
    sBadge.style.color = sleepOn ? 'var(--emerald)' : 'var(--ink-variant)';
  }
  document.getElementById('sCfgEnabled').checked = sleepOn;
  document.getElementById('sCfgIdleMin').value = String(scfg.idle_minutes || 20);
  document.getElementById('sCfgNightStart').value = scfg.night_start || '23:00';
  document.getElementById('sCfgNightEnd').value = scfg.night_end || '07:00';
  document.getElementById('sCfgCycles').value = String(scfg.cycles_per_session || 2);

  const eps = d.episodes || [];
  const snaps = d.snapshots || [];
  if (eps.length && (!app.selectedEpisodeId || !eps.some(x => x.episode_id === app.selectedEpisodeId))) {
    app.selectedEpisodeId = eps[0].episode_id;
  }

  const summaryEl = document.getElementById('dreamArbSummary');
  if (summaryEl) {
    summaryEl.textContent =
      `待拍板 ${pe.pending_count || 0} · 梦境 ${eps.length} 场 · AI 规则 ${(d.rules || []).length} 条 · 正在盯 ${pe.active_trackers_count || 0} 件`;
  }

  const tc = d.track_counts || {};
  const tabLabels = {
    ALL: `全部规则 (${(d.rules || []).length})`,
    USER_PREFS: `轨一 · 合作与偏好 (${tc.USER_PREFS || 0})`,
    ACTIVE_DECISIONS: `轨二 · 拍板与演进 (${tc.ACTIVE_DECISIONS || 0})`,
    AGENT_GUARDRAILS: `轨三 · AI 避坑纪律 (${tc.AGENT_GUARDRAILS || 0})`,
  };
  document.querySelectorAll('#dreamTrackTabs [data-action="dream-track"]').forEach(b => {
    if (tabLabels[b.dataset.track]) b.textContent = tabLabels[b.dataset.track];
  });

  renderDreamSubTab();
  renderProactiveHandoff();
  renderProactiveTrackers();
  renderProactiveRolesAndTaste();
  renderProactiveEngineLayer();
  renderDreamEpisodes();
  renderDreamRulesGrid();
  renderDreamSnapshots();
  renderProactiveLiveBar(pe.live_status);
  if (pe.live_status && pe.live_status.running) {
    startProactivePolling();
  }

  // Render latest or live ReAct trace if present
  const traceSource = (d.live_status && d.live_status.running) ? d.live_status : d.last_run;
  if (traceSource && (traceSource.steps || []).length) {
    renderDreamTrace(traceSource, Boolean(d.live_status && d.live_status.running));
  }
  if (d.live_status && d.live_status.running) {
    startDreamPolling();
  }

  document.getElementById('dreamHealthStrip').innerHTML =
    `<div style="display:flex;justify-content:space-between;align-items:center;">
       <span style="font-family:var(--font-serif);font-size:16px;font-weight:600;">多工具执行健康脉冲</span>
       <span class="mono-xs">ERROR RATE · VERIFIED TRACES</span>
     </div>` +
    (d.ide_health || []).map(h => {
      const rate = h.error_rate_pct ?? 0;
      const barW = Math.min(100, Math.max(3, rate * 8));
      const color = rate >= 6 ? 'var(--cinnabar)' : (rate >= 3 ? 'var(--primary)' : 'var(--emerald)');
      return `
        <div class="health-row">
          <span style="font-weight:500;">${esc(h.bucket)}</span>
          <div class="health-track"><div class="health-fill" style="width:${barW}%;background:${color};"></div></div>
          <span class="mono-xs" style="text-align:right;color:${color};">${rate}% · ${h.errors}错</span>
        </div>
      `;
    }).join('');
}

function renderDreamSubTab() {
  ['dreamPaneHandoff', 'dreamPaneEpisodes', 'dreamPaneRules', 'dreamPaneTrackers', 'dreamPaneSnapshots'].forEach(id => {
    const el = document.getElementById(id);
    if (el) {
      el.hidden = false;
      el.style.display = 'flex';
    }
  });
  ['dreamPaneRoles', 'dreamPaneEngine'].forEach(id => {
    const el = document.getElementById(id);
    if (el) {
      el.hidden = true;
      el.style.display = 'none';
    }
  });
}

function renderProactiveLiveBar(st) {
  const bar = document.getElementById('peLiveBar');
  const dot = document.getElementById('peLiveDot');
  const txt = document.getElementById('peLiveText');
  const meta = document.getElementById('peLiveMeta');
  const btn = document.getElementById('peRunAllBtn');
  if (!bar) return;
  if (!st || (!st.running && !st.message && !st.error)) {
    bar.hidden = true;
    if (btn) { btn.disabled = false; btn.textContent = '✦ 立即主动巡视（生成交接卡）'; }
    return;
  }
  bar.hidden = false;
  if (st.running) {
    dot.className = 'sync-dot syncing';
    txt.textContent = st.message || '个人主动引擎正在巡视本机记忆…';
    meta.textContent = `${st.elapsed_sec || 0}s`;
    if (btn) { btn.disabled = true; btn.textContent = '主动引擎巡视中…'; }
  } else if (st.error) {
    dot.className = 'tile-dot dot-cinnabar';
    txt.textContent = `${st.message || '执行提示'}：${st.error}`;
    meta.textContent = `${st.elapsed_sec || 0}s`;
    if (btn) { btn.disabled = false; btn.textContent = '✦ 立即主动巡视（生成交接卡）'; }
  } else {
    dot.className = 'sync-dot';
    txt.textContent = `✓ ${st.message}`;
    meta.textContent = `${st.elapsed_sec || 0}s`;
    if (btn) { btn.disabled = false; btn.textContent = '✦ 立即主动巡视（生成交接卡）'; }
  }
}

function renderProactiveHandoff() {
  const pe = app.peData || {};
  const allCards = pe.cards || [];
  const shown = allCards.filter(c => c.status === 'pending');

  const grid = document.getElementById('peCardsGrid');
  if (!grid) return;
  if (!shown.length) {
    grid.innerHTML = `
      <div class="dream-panel-card" style="grid-column:1/-1;text-align:center;padding:38px 24px;border-style:dashed;">
        <div style="font-family:var(--font-serif);font-size:18px;font-weight:600;color:var(--ink);">暂无需要你拍板的事</div>
        <div style="font-size:13.5px;color:var(--ink-variant);max-width:540px;margin:0 auto;line-height:1.7;">
          暂无需要你拍板的事。离开电脑后副本会自动做梦提炼，或点「✦ 立即做一次梦」。
        </div>
      </div>`;
    return;
  }

  const stLabels = { pending: '待你决定', decided: '已拍板', tracking: '追踪中', adopted: '已注入外部 AI', dispatched: '已联动派单', snoozed: '已暂缓', dismissed: '已淡忘', expired: '已自动退场' };
  const isGuest = app.authRole === 'qa_guest';
  grid.innerHTML = shown.map(c => {
    const isPending = c.status === 'pending';
    const tp = (c.ticket_proposal && typeof c.ticket_proposal === 'object') ? c.ticket_proposal : null;
    const riskBadge = c.risk_level === 'L1'
      ? `<span class="mini-pill" style="color:var(--emerald);border-color:rgba(21,128,61,0.35);">L1 自处理</span>`
      : (tp ? `<span class="mini-pill">L2 需拍板</span>` : '');
    const tpBox = tp
      ? `<div class="mono-xs" style="color:var(--ink-variant);background:#FAFAFA;border:1px solid var(--outline);border-radius:8px;padding:7px 10px;line-height:1.5;">建议工单 → <strong>${esc(tp.to || 'all')}</strong>：${esc(tp.goal || tp.title || '')}</div>`
      : '';
    const evLinks = (c.evidence_sessions || []).slice(0, 3).map(sid =>
      `<button type="button" class="text-action act-primary" style="font-size:11.5px;" data-action="open-verbatim" data-sid="${esc(sid)}" data-card-id="${esc(c.card_id)}" data-return-view="dream">原话 ${esc(sid.slice(0, 12))} →</button>`
    ).join('');
    const actsHtml = (isPending && !isGuest)
      ? (c.actions || []).map((a, idx) => {
          const cleanLbl = fixTruncatedActionLabel(a.label);
          const cls = a.action_type === 'dispatch_ticket' ? 'is-primary' : (a.action_type === 'track' ? 'is-track' : (idx === 0 ? 'is-primary' : ''));
          return `<button type="button" class="pe-act-btn ${cls}" data-action="pe-card-act" data-cid="${esc(c.card_id)}" data-atype="${esc(a.action_type)}" data-label="${esc(cleanLbl)}" data-to="${esc(tp?.to || 'all')}">${esc(cleanLbl)}</button>`;
        }).join('') +
        (!((c.actions || []).some(a => a.action_type === 'dispatch_ticket')) ? `<button type="button" class="pe-act-btn" data-action="pe-card-act" data-cid="${esc(c.card_id)}" data-atype="dispatch_ticket" data-label="转为工单派发" data-to="${esc(tp?.to || 'all')}">转为工单派发</button>` : '') +
        `<button type="button" class="pe-act-btn is-quiet" data-action="pe-card-act" data-cid="${esc(c.card_id)}" data-atype="snooze" data-label="先放着">先放着</button>` +
        `<button type="button" class="pe-act-btn is-quiet" data-action="pe-card-act" data-cid="${esc(c.card_id)}" data-atype="dismiss" data-label="不管">不管</button>`
      : `<span class="mono-xs" style="color:var(--emerald);">✓ ${esc(stLabels[c.status] || c.status)}${c.chosen_option ? ' · ' + esc(c.chosen_option) : ''}</span>`;

    return `
      <article class="pe-card dom-${esc(c.domain)} ${isPending ? '' : 'is-resolved'}" data-proactive-card="${esc(c.card_id)}">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <span class="mini-pill ${c.domain === 'decision' ? 'is-cinnabar' : ''}">${esc(c.domain_label || c.domain)}</span>
            ${riskBadge}
            ${c.role_tag ? `<span class="mini-pill">${esc(c.role_tag)}</span>` : ''}
            <span class="mono-xs">${esc(c.driver_name || '')}</span>
          </div>
          <span class="mono-xs">${esc((c.created_at || '').slice(5, 16))}</span>
        </div>
        <div style="font-family:var(--font-serif);font-size:17px;font-weight:600;line-height:1.4;color:var(--ink);">${esc(c.title)}</div>
        <div style="font-size:13.5px;line-height:1.65;color:var(--ink);">${esc(c.summary)}</div>
        ${tpBox}
        ${c.why_now ? `<div style="font-size:12px;color:var(--primary);background:var(--surface);padding:7px 11px;border-radius:10px;">依据：${esc(c.why_now)}</div>` : ''}
        ${evLinks ? `<div style="display:flex;gap:10px;flex-wrap:wrap;">${evLinks}</div>` : ''}
        <div class="pe-actions">${actsHtml}</div>
      </article>`;
  }).join('');
}

function renderProactiveTrackers() {
  const list = document.getElementById('peTrackersList');
  if (!list) return;
  const trks = app.peData?.trackers || [];
  if (!trks.length) {
    list.innerHTML = `<div class="dream-panel-card" style="text-align:center;padding:32px;border-style:dashed;"><span class="mono-xs">暂无追踪项——在交接卡点「开始追踪」或上方手动添加，引擎就会按周期静默替你盯着。</span></div>`;
    return;
  }
  list.innerHTML = trks.map(t => {
    const isAct = t.status === 'active';
    const lastHist = (t.history || [])[(t.history || []).length - 1];
    return `
      <div class="snap-row ${isAct ? 'is-current' : ''}">
        <div style="display:flex;flex-direction:column;gap:4px;min-width:0;flex:1;">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span style="font-weight:600;font-size:14.5px;">${esc(t.title)}</span>
            ${t.role_tag ? `<span class="mini-pill">${esc(t.role_tag)}</span>` : ''}
            <span class="mini-pill">${t.status === 'active' ? `每 ${t.check_interval_hours}h 自动复查` : (t.status === 'completed' ? '已结案' : '已暂停')}</span>
          </div>
          <div class="mono-xs">下次复查：${esc(t.next_check_at || '-')} · ${lastHist ? esc(lastHist.summary) : ''}</div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;">
          ${isAct ? `<button type="button" class="quiet-btn" data-action="pe-trk-act" data-tid="${esc(t.tracker_id)}" data-act="check_now">立即复查</button>` : ''}
          ${isAct ? `<button type="button" class="quiet-btn" data-action="pe-trk-act" data-tid="${esc(t.tracker_id)}" data-act="pause">暂停</button>` : (t.status === 'paused' ? `<button type="button" class="quiet-btn" data-action="pe-trk-act" data-tid="${esc(t.tracker_id)}" data-act="resume">恢复</button>` : '')}
          ${t.status !== 'completed' ? `<button type="button" class="pe-act-btn is-track" style="padding:5px 12px;" data-action="pe-trk-act" data-tid="${esc(t.tracker_id)}" data-act="complete">✓ 结案</button>` : ''}
          <button type="button" class="quiet-btn" style="color:var(--cinnabar);" data-action="pe-trk-act" data-tid="${esc(t.tracker_id)}" data-act="delete">删</button>
        </div>
      </div>`;
  }).join('');
}

function renderProactiveRolesAndTaste() {
  const ed = document.getElementById('peRolesEditor');
  if (!ed) return;
  const roles = app.peRolesDraft || [];
  ed.innerHTML = roles.map((r, i) => `
    <div class="role-row-card">
      <input class="clean-input js-role-name" data-idx="${i}" type="text" value="${esc(r.name || '')}" placeholder="角色名称">
      <input class="clean-input js-role-focus" data-idx="${i}" type="text" value="${esc(r.focus || '')}" placeholder="这个角色关注的核心目标与承诺">
      <select class="clean-input js-role-cadence" data-idx="${i}">
        <option value="每日" ${r.cadence === '每日' ? 'selected' : ''}>每日</option>
        <option value="每周" ${r.cadence === '每周' ? 'selected' : ''}>每周</option>
        <option value="每月" ${r.cadence === '每月' ? 'selected' : ''}>每月</option>
      </select>
      <button type="button" class="quiet-btn" style="color:var(--cinnabar);" data-action="pe-rm-role" data-idx="${i}">移除</button>
    </div>
  `).join('');

  const taste = app.peData?.taste_profile || {};
  const briefsEl = document.getElementById('peTopicBriefs');
  if (briefsEl) briefsEl.value = (taste.topic_briefs || []).join('\n');
  const learned = document.getElementById('peTasteLearned');
  if (learned) {
    const pref = (taste.preferred_signals || []).slice(-6).reverse();
    const ign = (taste.ignored_signals || []).slice(-6).reverse();
    learned.innerHTML = `
      <div style="background:var(--surface);border-radius:12px;padding:12px 14px;">
        <div class="mono-xs" style="color:var(--emerald);margin-bottom:6px;">引擎已记住的你的偏好（由拍板/追踪自动沉淀）</div>
        ${pref.length ? pref.map(x => `<div style="font-size:12.5px;margin-bottom:4px;">· ${esc(x)}</div>`).join('') : '<div class="mono-xs">暂无记录</div>'}
      </div>
      <div style="background:var(--surface);border-radius:12px;padding:12px 14px;">
        <div class="mono-xs" style="color:var(--cinnabar);margin-bottom:6px;">引擎已记住的避雷边界（由「不感兴趣」自动沉淀）</div>
        ${ign.length ? ign.map(x => `<div style="font-size:12.5px;margin-bottom:4px;">· ${esc(x)}</div>`).join('') : '<div class="mono-xs">暂无记录</div>'}
      </div>`;
  }
}

function renderProactiveEngineLayer() {
  const pe = app.peData || {};
  const probe = pe.hooks_probe || {};
  const pAt = document.getElementById('peHooksProbedAt');
  if (pAt) pAt.textContent = `最新零 Token 探查：${probe.probed_at || '-'} · 母仓 ${probe.db_sessions || 0} 会话`;

  const hGrid = document.getElementById('peHooksGrid');
  if (hGrid) {
    const hks = Object.values(probe.hooks || {});
    hGrid.innerHTML = hks.map(h => `
      <div class="hook-card ${h.triggered ? 'is-fired' : ''}">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
          <span style="font-weight:600;font-size:13.5px;">${esc(h.label)}</span>
          <span class="mini-pill ${h.triggered ? 'is-cinnabar' : ''}">${h.triggered ? '命中待唤醒' : '静默守望'}</span>
        </div>
        <div style="font-size:12px;color:var(--ink-variant);line-height:1.45;">${esc(h.reason)}</div>
      </div>`).join('');
  }

  const dList = document.getElementById('peDriversList');
  if (dList) {
    dList.innerHTML = (pe.drivers || []).map(d => `
      <div class="drv-card">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <span style="font-weight:600;font-size:14.5px;">${esc(d.name)}</span>
          <div style="display:flex;gap:5px;">
            <span class="mini-pill">${esc(d.domain_label || d.domain)}</span>
            <span class="mini-pill">${d.enabled ? '● 启用' : '○ 停用'}</span>
          </div>
        </div>
        <div class="mono-xs">绑定钩子：${esc(d.hook_label || d.hook)} · 上次运行：${esc(d.last_run_at || '尚未运行')}</div>
        <div style="font-size:12.5px;color:var(--ink-variant);line-height:1.5;">${esc(d.description || '')}</div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;padding-top:6px;border-top:1px solid var(--outline-subtle);">
          <button type="button" class="pe-act-btn is-primary" style="padding:5px 12px;font-size:12px;" data-action="pe-run-one" data-did="${esc(d.id)}">▶ 立即试跑</button>
          <button type="button" class="pe-act-btn" style="padding:5px 12px;font-size:12px;" data-action="pe-edit-driver" data-did="${esc(d.id)}">编辑说明书</button>
          ${!d.builtin ? `<button type="button" class="pe-act-btn is-quiet" data-action="pe-del-driver" data-did="${esc(d.id)}">删除</button>` : ''}
        </div>
      </div>`).join('');
  }

  const nList = document.getElementById('peNotesList');
  if (nList) {
    const notes = pe.notes_tail || [];
    nList.innerHTML = notes.length
      ? notes.map(ln => `<div style="padding:5px 0;border-bottom:1px solid var(--outline-subtle);">${esc(ln.replace(/^- /, ''))}</div>`).join('')
      : '<div class="mono-xs">暂无演进日志</div>';
  }
}

async function startProactiveRunUI(driverId = 'all') {
  const resp = await fetch('/api/proactive/run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ driver_id: driverId }),
  });
  const res = await resp.json();
  if (!resp.ok || !res.ok) {
    if (/Key|模型/i.test(res.error || '')) document.getElementById('dreamConfigCard').hidden = false;
    toast(res.error || '启动失败', 4000);
    return;
  }
  renderProactiveLiveBar(res.status);
  toast(driverId === 'all' ? '已启动全套个人主动驱动器巡视本机记忆…' : '已唤醒该驱动器开始核查…');
  startProactivePolling();
}

function startProactivePolling() {
  clearInterval(app.pePollTimer);
  app.pePollTimer = setInterval(async () => {
    try {
      const st = await api('/api/proactive/status');
      renderProactiveLiveBar(st);
      if (!st.running) {
        clearInterval(app.pePollTimer);
        app.pePollTimer = null;
        await loadOverview();
        await loadDreamView();
        if (!st.error) {
          toast(st.message || '主动巡视完成！', 3800);
        }
      }
    } catch (_) {}
  }, 1100);
}

function renderDreamEpisodes() {
  const eps = app.dreamData?.episodes || [];
  const picker = document.getElementById('dreamEpisodePicker');
  const stage = document.getElementById('dreamEpisodeStage');
  if (!picker || !stage) return;
  if (!eps.length) {
    picker.innerHTML = '';
    stage.innerHTML = `
      <div class="dream-panel-card" style="text-align:center;padding:42px 24px;border-style:dashed;">
        <div style="font-family:var(--font-serif);font-size:18px;font-weight:600;color:var(--ink);">尚无晨间梦境胶片</div>
        <div style="font-size:13.5px;color:var(--ink-variant);max-width:520px;margin:0 auto;line-height:1.7;">
          当你离开电脑闲置满设定时长、或进入夜间睡眠窗口时，后台睡眠守护会自动苏醒并连续做梦；也可以现在点上方「✦ 做一场梦」或「☾ 连续做 2 场梦」，观看 AI 像放电影一样顺着卡点与连接点跨时空漫游你的历史原话。
        </div>
      </div>`;
    return;
  }
  const unreadNow = eps.filter(x => x.status === 'unread').length;
  updateDreamNavBadge(unreadNow);
  picker.innerHTML = eps.map(ep => {
    const active = ep.episode_id === app.selectedEpisodeId;
    const star = ep.status === 'starred' ? '★ ' : '';
    const dot = ep.status === 'unread' ? '● ' : '';
    const trig = ep.trigger_mode && ep.trigger_mode.startsWith('auto_') ? '☾ 自动 · ' : '';
    return `<button type="button" class="ep-chip ${active ? 'active' : ''}" data-action="dream-pick-ep" data-epid="${esc(ep.episode_id)}">${dot}${star}${trig}${esc(ep.date || '')} · ${esc(ep.title)}</button>`;
  }).join('') + (unreadNow > 1 ? `<button type="button" class="quiet-btn" style="font-size:12px;" data-action="dream-mark-all-read">全部标为已读</button>` : '');

  const cur = eps.find(x => x.episode_id === app.selectedEpisodeId) || eps[0];
  if (cur && cur.status === 'unread') {
    cur.status = 'read';
    fetch('/api/dream/episode_status', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ episode_id: cur.episode_id, status: 'read' }),
    }).then(() => updateDreamNavBadge(eps.filter(x => x.status === 'unread').length)).catch(() => {});
  }
  const frames = cur.filmstrip || [];
  const isStar = cur.status === 'starred';
  stage.innerHTML = `
    <div class="filmstrip-stage">
      <div class="filmstrip-rail">
        <div class="mono-xs" style="margin-bottom:10px;color:var(--cinnabar);">REM 联想电影胶片（共 ${frames.length} 帧跨时空跳播 · 每帧直达 100% 原始对话）</div>
        ${frames.map((fr, idx) => `
          ${idx > 0 ? `<div class="film-connector"><span>↳ 联想跳转：${esc(fr.link_reason || '跨时空弱关联')}</span></div>` : ''}
          <article class="film-frame ${idx === 0 ? 'is-anchor' : ''}">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
              <div style="display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;">
                <span class="mini-pill ${idx === 0 ? 'is-cinnabar' : 'is-amber'}">第 ${fr.frame_no || (idx + 1)} 帧 · ${esc(fr.role || '联想帧')}</span>
                <span class="mono-xs">${esc(fr.date || '')} · ${esc(fr.bucket || '')}</span>
              </div>
              <button type="button" class="text-action act-primary" style="font-size:12px;" data-action="open-verbatim" data-sid="${esc(fr.session_id)}">潜入原话 →</button>
            </div>
            <div style="font-family:var(--font-serif);font-size:16.5px;font-weight:600;color:var(--ink);">${esc(fr.scene_title)}</div>
            <div style="font-size:13.5px;line-height:1.68;color:var(--ink-variant);border-left:2px solid var(--outline);padding-left:10px;">「${esc(fr.key_quote)}」</div>
            ${idx === 0 && fr.link_reason ? `<div class="mono-xs" style="color:var(--cinnabar);">起锚原因：${esc(fr.link_reason)}</div>` : ''}
          </article>
        `).join('')}
      </div>

      <aside class="morning-brief-card">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <span class="mini-pill is-amber">晨间梦境精细化汇报</span>
          <span class="mono-xs">${esc(cur.created_at || '')} · ${esc(cur.model || '')}</span>
        </div>
        <h2 style="font-family:var(--font-serif);font-size:21px;font-weight:600;margin:0;line-height:1.35;">${esc(cur.title)}</h2>
        <div style="display:flex;flex-direction:column;gap:4px;">
          <span class="mono-xs" style="color:var(--cinnabar);">核心起锚卡点</span>
          <p style="margin:0;font-size:13.5px;line-height:1.7;color:var(--ink);">${esc(cur.anchor_bottleneck)}</p>
        </div>
        <div style="display:flex;flex-direction:column;gap:4px;padding-top:10px;border-top:1px solid var(--amber-border);">
          <span class="mono-xs" style="color:var(--primary);">跨时空隐秘关联分析</span>
          <p style="margin:0;font-size:13.5px;line-height:1.75;color:var(--ink);">${esc(cur.hidden_connections)}</p>
        </div>
        <div style="display:flex;flex-direction:column;gap:4px;padding-top:10px;border-top:1px solid var(--amber-border);">
          <span class="mono-xs" style="color:var(--emerald);">给清醒工作的具体启发</span>
          <p style="margin:0;font-size:13.5px;line-height:1.75;color:var(--ink);font-weight:500;">${esc(cur.morning_insight)}</p>
        </div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding-top:12px;border-top:1px solid var(--amber-border);">
          <div class="mono-xs">${cur.snapshot_id ? '关联快照：' + esc(cur.snapshot_id.slice(-8)) : ''}</div>
          <div style="display:inline-flex;gap:8px;">
            <button type="button" class="quiet-btn" style="color:var(--emerald);font-size:12.5px;" data-action="dream-ep-status" data-epid="${esc(cur.episode_id)}" data-status="${isStar ? 'read' : 'starred'}">${isStar ? '取消珍藏' : '★ 珍藏此梦'}</button>
            <button type="button" class="quiet-btn" style="color:var(--cinnabar);font-size:12.5px;" data-action="dream-ep-status" data-epid="${esc(cur.episode_id)}" data-status="dismissed">✕ 忘记此梦</button>
          </div>
        </div>
      </aside>
    </div>`;
}

function renderDreamSnapshots() {
  const list = app.dreamData?.snapshots || [];
  const box = document.getElementById('dreamSnapshotsList');
  if (!box) return;
  if (!list.length) {
    box.innerHTML = `<div class="dream-panel-card" style="text-align:center;color:var(--ink-variant);border-style:dashed;">首次完成做梦后，系统会自动留存旧仓基线与每一版不可变快照。</div>`;
    return;
  }
  box.innerHTML = list.map(s => {
    const df = s.diff || {};
    const delta = (df.added_ids || df.updated_ids || df.retired_ids)
      ? `+${(df.added_ids || []).length} / ~${(df.updated_ids || []).length} / -${(df.retired_ids || []).length}`
      : '';
    return `
      <div class="snap-row ${s.is_current ? 'is-current' : ''}">
        <div style="display:flex;flex-direction:column;gap:4px;min-width:0;">
          <div style="display:inline-flex;align-items:center;gap:8px;flex-wrap:wrap;">
            <span class="mono-xs" style="color:var(--ink);font-weight:600;">#${esc(s.short_hash)}</span>
            <span class="mono-xs">${esc(s.created_at)}</span>
            <span class="mini-pill">${esc(s.trigger_mode || 'manual')}</span>
            ${s.is_current ? `<span class="mini-pill is-emerald">● 当前生效</span>` : ''}
            ${delta ? `<span class="mini-pill is-amber">${delta}</span>` : ''}
          </div>
          <div style="font-size:13.5px;color:var(--ink);">${esc(s.note || '三轨记忆快照')}</div>
          <div class="mono-xs">${s.rules_count} 条规则 · ${s.line_count} 行${s.model ? ' · ' + esc(s.model) : ''}</div>
        </div>
        ${s.is_current
          ? `<span class="mono-xs" style="color:var(--emerald);">当前版本</span>`
          : `<button type="button" class="pill-btn pill-outline" style="padding:6px 14px;font-size:12.5px;" data-action="dream-rollback" data-snapid="${esc(s.snapshot_id)}">↺ 回滚到此版本</button>`}
      </div>`;
  }).join('');
}

function renderDreamRulesGrid() {
  const d = app.dreamData || { rules: [] };
  document.querySelectorAll('#dreamTrackTabs [data-action="dream-track"]').forEach(b => {
    b.classList.toggle('active', b.dataset.track === app.dreamTrack);
  });
  const list = (d.rules || []).filter(r => app.dreamTrack === 'ALL' || r.track === app.dreamTrack);
  const grid = document.getElementById('dreamRulesGrid');
  if (!list.length) {
    grid.innerHTML = `<div style="grid-column:1/-1;text-align:center;padding:36px 0;color:var(--ink-variant);border:1px dashed var(--outline);border-radius:18px;">当前轨道暂无生效规则，点击上方「✦ 立即做梦」让 ReAct 单 Agent 从历史原话中提炼。</div>`;
    return;
  }
  const lastDiff = (d.last_run && (d.last_run.diff || (d.last_run.commit_result && d.last_run.commit_result.diff))) || {};
  const addedSet = new Set(lastDiff.added_ids || []);
  const updatedSet = new Set(lastDiff.updated_ids || []);
  grid.innerHTML = list.map((r) => {
    const wash = r.track === 'USER_PREFS' ? 'watercolor-amber' : (r.track === 'ACTIVE_DECISIONS' ? 'watercolor-violet' : 'watercolor-indigo');
    const pillCls = r.track === 'USER_PREFS' ? 'is-amber' : (r.track === 'ACTIVE_DECISIONS' ? 'is-cinnabar' : '');
    const isApp = r.arbitration === 'approved';
    const isNew = addedSet.has(r.id);
    const isUpd = !isNew && updatedSet.has(r.id);
    return `
    <div class="rule-brick glass-brick ${wash}" style="border-color:${isApp ? 'var(--emerald)' : (isNew ? 'var(--cinnabar)' : 'var(--outline)')};">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
        <div style="display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <span class="mini-pill ${pillCls}">${esc(r.track_label || '自省规则')}</span>
          <span class="mono-xs">${esc(r.id)}${r.verified_date ? ' · ' + esc(r.verified_date) : ''}</span>
          ${isNew ? `<span class="mini-pill is-cinnabar">✦ 本轮新挖出</span>` : ''}
          ${isUpd ? `<span class="mini-pill is-amber">~ 本轮演进</span>` : ''}
          ${isApp ? `<span class="mini-pill is-emerald">✓ 人类已置顶</span>` : ''}
        </div>
        ${(r.sessions || []).slice(0, 1).map(s => `<button type="button" class="text-action act-primary" style="font-size:12px;" data-action="open-verbatim" data-sid="${esc(s)}">原话 →</button>`).join('')}
      </div>
      <div>
        <h2 style="font-family:var(--font-serif);font-size:18px;font-weight:600;margin:0 0 8px;">${esc(r.title)}</h2>
        <p style="font-size:13.5px;line-height:1.7;color:var(--ink-variant);margin:0;">${esc(r.body)}</p>
      </div>
      <div class="arb-bar">
        <div class="mono-xs">溯源：${(r.sessions || []).map(s => `<button type="button" class="quiet-btn" style="padding:1px 6px;font-family:var(--font-mono);font-size:11px;" data-action="open-verbatim" data-sid="${esc(s)}">${esc(s)}</button>`).join(' ')}</div>
        <div style="display:inline-flex;gap:8px;">
          <button type="button" class="quiet-btn" style="color:var(--emerald);font-size:12px;" data-action="dream-arb" data-rid="${esc(r.id)}" data-decision="${isApp ? 'reset' : 'approve'}">${isApp ? '取消置顶' : '✓ 认可置顶'}</button>
          <button type="button" class="quiet-btn" style="color:var(--cinnabar);font-size:12px;" data-action="dream-arb" data-rid="${esc(r.id)}" data-decision="reject">✕ 驳回作废</button>
        </div>
      </div>
    </div>`;
  }).join('');
}

function renderDreamTrace(runObj, isLive = false) {
  const card = document.getElementById('dreamTraceCard');
  card.hidden = false;
  const u = runObj.usage || {};
  const tok = (u.prompt_tokens || 0) + (u.completion_tokens || 0);
  const df = runObj.diff || (runObj.commit_result && runObj.commit_result.diff) || {};
  const deltaTxt = (df.added_ids || df.updated_ids || df.retired_ids)
    ? ` · +新增 ${(df.added_ids || []).length} / ~演进 ${(df.updated_ids || []).length} / ✕精简 ${(df.retired_ids || []).length}${df.date_span ? ' · 采样跨度 ' + df.date_span : ''}`
    : '';
  const modePrefix = runObj.mode_label ? `${runObj.mode_label} · ` : '';
  const stTxt = isLive
    ? `${modePrefix}运行中（已完成 ${(runObj.steps || []).length} 步）...`
    : `${runObj.status === 'completed' ? '✓ 已通过 5 项硬门控落盘' : (runObj.error || runObj.status)}${deltaTxt} · ${runObj.model || ''} · ${runObj.elapsed_sec || 0}s${tok ? ' · ' + tok.toLocaleString() + ' tokens' : ''}`;
  document.getElementById('dreamTraceSummary').textContent = stTxt;
  const traceBody = document.getElementById('dreamTraceBody');
  traceBody.hidden = !isLive;
  traceBody.innerHTML = (runObj.steps || []).map(st => {
    const cls = st.phase === 'COMMIT' ? 'is-commit' : (st.phase === 'GATHER' ? 'is-gather' : '');
    return `
      <div class="react-step-row ${cls}">
        <div class="mono-xs" style="color:var(--ink);">${st.cycle ? `第 ${st.cycle}/${st.total_cycles} 场 · ` : ''}STEP ${st.step} · ${esc(st.phase || '')}${st.tool ? ' · TOOL: ' + esc(st.tool) : ''}${st.elapsed_ms ? ' · ' + st.elapsed_ms + 'ms' : ''}</div>
        ${st.thought ? `<div style="font-size:13px;color:var(--ink-variant);">${esc(st.thought)}</div>` : ''}
        ${st.observation_preview ? `<div class="mono-xs" style="color:var(--primary);">↳ ${esc(st.observation_preview)}</div>` : ''}
      </div>
    `;
  }).join('');
}

function startDreamPolling() {
  clearInterval(app.dreamPollTimer);
  const btn = document.getElementById('runDreamBtn');
  const mBtn = document.getElementById('runMultiDreamBtn');
  btn.disabled = true;
  if (mBtn) mBtn.disabled = true;
  btn.textContent = '副本正在做梦…';
  app.dreamPollTimer = setInterval(async () => {
    try {
      const st = await api('/api/dream/status');
      renderDreamTrace(st, st.running);
      if (st.running && st.status === 'distilling') {
        btn.textContent = '正在提炼值得你拍板的事…';
      }
      if (!st.running) {
        clearInterval(app.dreamPollTimer);
        btn.disabled = false;
        if (mBtn) mBtn.disabled = false;
        btn.textContent = '✦ 立即做一次梦';
        if (st.committed) {
          app.selectedEpisodeId = null;
          toast(`做梦完成，交付 ${st.cards_created || 0} 件值得你拍板的事`);
        } else if (st.error) {
          toast(`做梦未完成：${st.error}`, 5000);
          if (/401|403|api[-_ ]?key|auth|GROUP_DELETED/i.test(String(st.error))) {
            const cfgCard = document.getElementById('dreamConfigCard');
            if (cfgCard) cfgCard.hidden = false;
          }
        } else {
          toast(`做梦完成，交付 ${st.cards_created || 0} 件值得你拍板的事`);
        }
        await loadOverview();
        await loadDreamView();
      }
    } catch (_) {
      clearInterval(app.dreamPollTimer);
      btn.disabled = false;
      if (mBtn) mBtn.disabled = false;
      btn.textContent = '✦ 立即做一次梦';
    }
  }, 850);
}

// ==================== VIEW 4: INGEST & MCP HUB ====================
async function loadIngestView() {
  const a = await api('/api/assets');
  const mcp = a.mcp_bundle || {};
  const hw = a.hardware || {};
  window.__mcpCopy = {
    std: JSON.stringify(mcp.standard_mcp_json || {}, null, 2),
    blind: JSON.stringify(mcp.m4_blind_test_mcp_json || {}, null, 2),
  };
  document.getElementById('mcpHubCard').innerHTML = `
    <div style="display:flex;align-items:center;justify-content:space-between;">
      <span style="font-family:var(--font-serif);font-size:18px;font-weight:600;">多智能体母仓接入（4 大 IDE）</span>
      <span class="mono-xs">${a.software_total} APPS · ${a.unique_skill_count} SKILLS</span>
    </div>
    <div style="display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px;">
      ${(mcp.detected_ides || []).map(i => `
        <div style="background:var(--surface-card);border:1px solid var(--outline-subtle);border-radius:14px;padding:14px 16px;display:flex;justify-content:space-between;align-items:center;">
          <span style="font-weight:500;font-size:14px;">${esc(i.ide)}</span>
          <span class="mono-xs" style="color:${i.has_mcpvault ? 'var(--emerald)' : 'var(--ink-variant)'};">${i.has_mcpvault ? '已连一层图谱' : '待配置'}</span>
        </div>
      `).join('')}
    </div>
    <div style="display:flex;gap:12px;flex-wrap:wrap;padding-top:6px;border-top:1px solid var(--outline-subtle);">
      <button type="button" class="pill-btn pill-primary" data-action="copy-mcp" data-key="std">复制标准双层 MCP 配置</button>
      <button type="button" class="pill-btn pill-outline" data-action="copy-mcp" data-key="blind">复制 M4 盲测隔离配置</button>
    </div>
    <div class="mono-xs" style="display:flex;gap:18px;flex-wrap:wrap;">
      ${(hw.disks || []).map(d => `<span>${esc(d.drive)} 可用 ${d.free_gb} GB / ${d.total_gb} GB</span>`).join('')}
    </div>
  `;
}

// ==================== VIEW 5: DEEP CHRONO-RINGS V2 ====================
function polarPt(cx, cy, r, deg) {
  const rad = deg * Math.PI / 180;
  return { x: cx + r * Math.sin(rad), y: cy - r * Math.cos(rad) };
}

function describeArc(cx, cy, r, startDeg, endDeg) {
  const span = Math.max(2, endDeg - startDeg);
  const s = polarPt(cx, cy, r, startDeg);
  const e = polarPt(cx, cy, r, startDeg + span);
  const large = span > 180 ? 1 : 0;
  return `M ${s.x.toFixed(1)} ${s.y.toFixed(1)} A ${r} ${r} 0 ${large} 1 ${e.x.toFixed(1)} ${e.y.toFixed(1)}`;
}

async function loadRingsView(forceReload = false) {
  if (!app.overview) await loadOverview();
  if (!app.ringRaw || forceReload) {
    const qs = new URLSearchParams();
    if (app.ringBucket) qs.set('bucket', app.ringBucket);
    const data = await api(`/api/timeline_rings?${qs}`);
    app.ringRaw = data;
    renderRingCalibStrip();
  }
  rebuildRingActiveList(true);
}

function renderRingCalibStrip() {
  const buckets = (app.overview?.buckets || []).filter(b => !b.external);
  const strip = document.getElementById('ringCalibStrip');
  const exportCurBtn = app.ringBucket
    ? `<button type="button" class="calib-tick" style="border-color:var(--cinnabar);color:var(--cinnabar);" data-action="export-zip" data-agent="${esc(app.ringBucket)}">⇩ 打包「${esc(app.ringBucket)}」</button>`
    : '';
  strip.innerHTML =
    `<button type="button" class="calib-tick ${!app.ringBucket ? 'active' : ''}" data-action="ring-bucket" data-val="">全部</button>` +
    buckets.map(b =>
      `<button type="button" class="calib-tick ${app.ringBucket === b.bucket ? 'active' : ''}" data-action="ring-bucket" data-val="${esc(b.bucket)}">${esc(b.bucket)} <span style="opacity:.65">${esc(b.count)}</span></button>`
    ).join('') + exportCurBtn;
}

function rebuildRingActiveList(jumpToEnd = false) {
  const raw = app.ringRaw;
  if (!raw || !(raw.all_items || []).length) {
    app.ringActiveList = [];
    const who = app.ringBucket || '当前母仓';
    document.getElementById('dialCenterMonth').textContent = app.ringBucket ? app.ringBucket : '----';
    document.getElementById('dialCenterSub').textContent = '0 条记忆';
    document.getElementById('ringDate').textContent = '----.--.--';
    document.getElementById('ringSource').textContent = `${who} · 专属记忆空间`;
    document.getElementById('ringQuote').textContent = `「${who}」专属年轮已就绪`;
    document.getElementById('ringEssence').textContent = '该助手写入第一条记忆或文档后，将自动在这里点亮它的光阴年轮；也可点击顶部「全部」查看全体记忆。';
    document.getElementById('ringNeighbors').innerHTML = '';
    document.getElementById('neighborHeading').textContent = '暂无刻度记录';
    document.getElementById('scrubLabel').textContent = '刻度 0000 / 0000';
    const svgMarks = document.getElementById('dial-marks-group');
    if (svgMarks) svgMarks.innerHTML = '';
    return;
  }

  document.querySelectorAll('[data-action="ring-mode"]').forEach(b => {
    b.classList.toggle('active', !app.constellation && b.dataset.mode === app.ringMode);
  });

  const cBar = document.getElementById('constellationBar');
  if (app.constellation) {
    const matched = (raw.all_items || [])
      .filter(x => app.constellation.sidSet.has(x.session_id))
      .map(x => ({ ...x, _dialAngle: x.angle }));
    app.ringActiveList = matched;
    const matchedTools = new Set(matched.map(x => x.bucket));
    document.getElementById('constellationLabel').textContent = `思想星轨：「${app.constellation.query}」`;
    document.getElementById('constellationMeta').textContent =
      `跨 ${matchedTools.size} 个工具 · 亮起 ${matched.length} 枚真实刻度（拖滑轨 / 键盘 ← → 沿星轨穿梭）`;
    cBar.hidden = false;
  } else {
    cBar.hidden = true;
    if (app.ringMode === 'milestone') {
      app.ringActiveList = raw.moments || [];
    } else if (app.ringMode === 'month') {
      const targetM = app.ringMonth || raw.month_arcs[raw.month_arcs.length - 1]?.month || '';
      app.ringMonth = targetM;
      const sub = (raw.all_items || []).filter(x => x.month === targetM);
      app.ringActiveList = sub.map((x, i) => ({
        ...x,
        _dialAngle: sub.length > 1 ? roundAngle(-150 + (300 * i / (sub.length - 1))) : 0,
      }));
    } else {
      app.ringActiveList = (raw.all_items || []).map(x => ({ ...x, _dialAngle: x.angle }));
    }
  }

  const list = app.ringActiveList;
  const scrub = document.getElementById('ringScrubber');
  scrub.max = String(Math.max(0, list.length - 1));

  if (!list.length) {
    document.getElementById('ringQuote').textContent = app.constellation ? `当前平台下「${app.constellation.query}」无带日期星轨` : '当前筛选条件下暂无带日期记录';
    document.getElementById('ringEssence').textContent = '可点击右上 ALL TOOLS 或退出星轨查看全量年轮。';
    document.getElementById('ringNeighbors').innerHTML = '';
    drawDialGeometry();
    return;
  }

  if (jumpToEnd) {
    app.ringIdx = Math.max(0, list.length - 1);
  } else {
    app.ringIdx = Math.max(0, Math.min(list.length - 1, app.ringIdx));
  }

  const modeTitle = app.constellation
    ? `思想星轨「${app.constellation.query}」 · ${list.length} 枚星点`
    : (app.ringMode === 'month'
      ? `${app.ringMonth.replace('-', '.')} · 当月 ${list.length} 枚全量刻度`
      : (app.ringMode === 'milestone' ? `${raw.total_months} 月宏观脉络` : `${raw.origin} — ${raw.present} · 全量 ${list.length.toLocaleString()} 枚刻度`));
  document.getElementById('ringsRangeMeta').textContent = modeTitle;
  document.getElementById('scrubOrigin').textContent = app.constellation
    ? `${list[0].date} · 星轨起点`
    : (app.ringMode === 'month' ? `${app.ringMonth.replace('-', '.')}.01 · 月初` : `${raw.origin} · 最早`);
  document.getElementById('scrubPresent').textContent = app.constellation
    ? `${list[list.length - 1].date} · 最新回响`
    : (app.ringMode === 'month' ? `${app.ringMonth.replace('-', '.')}.31 · 月末` : `${raw.present} · 最新`);
  document.getElementById('ringZoomMonthBtn').textContent = app.constellation
    ? '退出星轨回全量 →'
    : (app.ringMode === 'month' ? '← 回到全量年轮' : '放大当月年轮 →');

  drawDialGeometry();
  renderMonthJumpBar();
  renderRingMoment(app.ringIdx);
}

function roundAngle(v) { return Math.round(v * 10) / 10; }

function drawDialGeometry() {
  const tg = document.getElementById('dialTicks');
  if (!tg.childElementCount) {
    for (let i = 0; i < 60; i++) {
      const a = i * 6;
      const major = i % 5 === 0;
      const p1 = polarPt(240, 240, 214, a);
      const p2 = polarPt(240, 240, major ? 200 : 207, a);
      const ln = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      ln.setAttribute('x1', p1.x.toFixed(1));
      ln.setAttribute('y1', p1.y.toFixed(1));
      ln.setAttribute('x2', p2.x.toFixed(1));
      ln.setAttribute('y2', p2.y.toFixed(1));
      ln.setAttribute('stroke', major ? '#1B1C19' : '#C4BEB0');
      ln.setAttribute('stroke-width', major ? '1.1' : '0.75');
      tg.appendChild(ln);
    }
  }

  const isStarMode = Boolean(app.constellation);
  const starMonths = isStarMode ? new Set(app.ringActiveList.map(x => x.month)) : null;

  // Outer density arcs per month
  const ag = document.getElementById('dialArcs');
  ag.innerHTML = '';
  if (app.ringMode !== 'month' || isStarMode) {
    (app.ringRaw?.month_arcs || []).forEach(arc => {
      const p = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      p.setAttribute('d', describeArc(240, 240, 192, arc.start_angle, arc.end_angle));
      p.setAttribute('fill', 'none');
      if (isStarMode) {
        const hitM = starMonths.has(arc.month);
        p.setAttribute('stroke', hitM ? '#C83E2B' : '#D6D3CB');
        p.setAttribute('stroke-width', hitM ? '6.2' : '2.0');
        p.setAttribute('opacity', hitM ? '0.85' : '0.22');
      } else {
        const w = (2 + arc.density * 6.5).toFixed(1);
        p.setAttribute('stroke', arc.density > 0.45 ? '#633F19' : '#B8A88F');
        p.setAttribute('stroke-width', w);
        p.setAttribute('opacity', String((0.28 + arc.density * 0.55).toFixed(2)));
      }
      p.setAttribute('stroke-linecap', 'round');
      p.dataset.jumpMonth = arc.month;
      ag.appendChild(p);
    });
  }

  const bgG = document.getElementById('dialBgDots');
  const trailG = document.getElementById('dialTrail');
  const dg = document.getElementById('dialDots');
  bgG.innerHTML = '';
  trailG.innerHTML = '';
  dg.innerHTML = '';

  const list = app.ringActiveList;
  const washColors = { amber: '#633F19', indigo: '#374760', violet: '#494458', cinnabar: '#C83E2B' };

  if (isStarMode) {
    // Faint background ring of full history for temporal context
    const allItems = app.ringRaw?.all_items || [];
    const bgStep = Math.max(1, Math.ceil(allItems.length / 180));
    for (let i = 0; i < allItems.length; i += bgStep) {
      const it = allItems[i];
      const pt = polarPt(240, 240, 152 + ((i * 7) % 18), it.angle);
      const c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      c.setAttribute('cx', pt.x.toFixed(1));
      c.setAttribute('cy', pt.y.toFixed(1));
      c.setAttribute('r', '1.8');
      c.setAttribute('fill', '#B8A88F');
      c.setAttribute('opacity', '0.22');
      bgG.appendChild(c);
    }

    // Star-Trail polyline connecting matched memories chronologically + luminous star halos
    const trailPts = [];
    list.forEach((it, idx) => {
      const ang = it._dialAngle !== undefined ? it._dialAngle : it.angle;
      const rad = 148 + ((idx * 11) % 24);
      const pt = polarPt(240, 240, rad, ang);
      trailPts.push(`${pt.x.toFixed(1)},${pt.y.toFixed(1)}`);

      const halo = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      halo.setAttribute('cx', pt.x.toFixed(1));
      halo.setAttribute('cy', pt.y.toFixed(1));
      halo.setAttribute('r', '9');
      halo.setAttribute('fill', '#C83E2B');
      halo.setAttribute('opacity', '0.16');
      halo.dataset.ringIdx = String(idx);
      dg.appendChild(halo);

      const core = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      core.setAttribute('cx', pt.x.toFixed(1));
      core.setAttribute('cy', pt.y.toFixed(1));
      core.setAttribute('r', '4.4');
      core.setAttribute('fill', '#C83E2B');
      core.setAttribute('stroke', '#FDFCF9');
      core.setAttribute('stroke-width', '1.2');
      core.dataset.ringIdx = String(idx);
      dg.appendChild(core);
    });
    if (trailPts.length >= 2) {
      const pl = document.createElementNS('http://www.w3.org/2000/svg', 'polyline');
      pl.setAttribute('points', trailPts.join(' '));
      pl.setAttribute('fill', 'none');
      pl.setAttribute('stroke', '#633F19');
      pl.setAttribute('stroke-width', '1.35');
      pl.setAttribute('stroke-dasharray', '3 4');
      pl.setAttribute('opacity', '0.62');
      trailG.appendChild(pl);
    }
    return;
  }

  // Normal full-history constellation dots (up to 220 dots for crisp 60fps SVG)
  const step = Math.max(1, Math.ceil(list.length / 220));
  for (let i = 0; i < list.length; i += step) {
    const it = list[i];
    const ang = it._dialAngle !== undefined ? it._dialAngle : it.angle;
    const radJitter = 152 + ((i * 7) % 18);
    const pt = polarPt(240, 240, radJitter, ang);
    const c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    c.setAttribute('cx', pt.x.toFixed(1));
    c.setAttribute('cy', pt.y.toFixed(1));
    c.setAttribute('r', it.wash === 'cinnabar' ? '3.4' : (it.wash === 'amber' ? '3.1' : '2.3'));
    c.setAttribute('fill', washColors[it.wash] || '#374760');
    c.setAttribute('opacity', it.wash === 'cinnabar' ? '0.8' : '0.52');
    c.dataset.ringIdx = String(i);
    dg.appendChild(c);
  }
}

function renderMonthJumpBar() {
  const arcs = app.ringRaw?.month_arcs || [];
  const bar = document.getElementById('ringMonthJumps');
  const activeM = app.ringActiveList[app.ringIdx]?.month || '';
  bar.innerHTML = arcs.map(a =>
    `<button type="button" class="month-jump-btn ${a.month === activeM ? 'active' : ''}" data-action="ring-jump-month" data-month="${esc(a.month)}" title="${esc(a.label)} 共 ${a.count} 枚">${esc(a.month.slice(2).replace('-', '.'))}</button>`
  ).join('');
}

function renderRingMoment(idx) {
  const list = app.ringActiveList;
  if (!list.length) return;
  const safeIdx = Math.max(0, Math.min(list.length - 1, idx));
  const m = list[safeIdx];
  app.ringIdx = safeIdx;
  app.ringMonth = m.month;

  const ang = m._dialAngle !== undefined ? m._dialAngle : m.angle;
  document.getElementById('ringScrubber').value = String(safeIdx);
  document.getElementById('dial-pointer-group').style.transform = `rotate(${ang}deg)`;

  const monthArc = (app.ringRaw?.month_arcs || []).find(a => a.month === m.month);
  document.getElementById('dialCenterMonth').textContent = m.month.replace('-', ' · ');
  document.getElementById('dialCenterSub').textContent = app.constellation
    ? `★ ${list.length} 条星轨`
    : (monthArc ? `${monthArc.count} 条记忆` : `${list.length} 条记忆`);

  document.getElementById('ringDate').textContent = m.date;
  document.getElementById('ringSource').textContent = `${m.source} · ${m.turns} 轮 · ${m.topic}`;
  document.getElementById('ringQuote').textContent = m.quote;
  document.getElementById('ringEssence').textContent = m.essence;
  document.getElementById('scrubLabel').textContent = app.constellation
    ? `星点 ${String(safeIdx + 1).padStart(2, '0')} / ${String(list.length).padStart(2, '0')} · ${m.date}`
    : `刻度 ${String(safeIdx + 1).padStart(4, '0')} / ${String(list.length).padStart(4, '0')} · ${m.date}`;
  document.getElementById('ringDiveBtn').dataset.sid = m.session_id;
  document.getElementById('ringPrevStep').disabled = safeIdx <= 0;
  document.getElementById('ringNextStep').disabled = safeIdx >= list.length - 1;

  // Highlight active month pill
  document.querySelectorAll('.month-jump-btn').forEach(b => b.classList.toggle('active', b.dataset.month === m.month));

  // Render adjacent 5 moments hairline axis (Stitch ChronoRingsCluster aesthetic)
  const startN = Math.max(0, Math.min(list.length - 5, safeIdx - 2));
  const endN = Math.min(list.length, startN + 5);
  document.getElementById('neighborHeading').textContent = app.constellation
    ? `思想星轨「${app.constellation.query}」时间脉络（共 ${list.length} 枚，点行切换 · 右侧直达原话）`
    : (app.ringMode === 'month' ? `当月相邻刻度（共 ${list.length} 枚，点行切换 · 点右侧潜入原话）` : `前后相邻刻度（共 ${list.length.toLocaleString()} 枚，支持滑轨 / 滚轮 / 键盘 ← →）`);
  document.getElementById('ringNeighbors').innerHTML = list.slice(startN, endN).map((it, offset) => {
    const realIdx = startN + offset;
    const active = realIdx === safeIdx;
    return `
      <div class="neighbor-row ${active ? 'is-active' : ''}" data-action="ring-pick" data-idx="${realIdx}">
        <span style="display:inline-flex;align-items:center;gap:8px;min-width:0;flex:1;">
          <span class="tile-dot ${active ? 'dot-cinnabar' : ''}" style="${active ? '' : 'background:var(--outline);width:5px;height:5px;'}"></span>
          <span class="mono-xs" style="color:${active ? 'var(--ink)' : 'var(--ink-variant)'};flex-shrink:0;">${esc(it.date)}</span>
          <span class="neighbor-title">${esc(it.quote)}</span>
        </span>
        <button type="button" class="text-action act-primary" style="font-size:11.5px;flex-shrink:0;" data-action="open-verbatim" data-sid="${esc(it.session_id)}">原话 →</button>
      </div>
    `;
  }).join('');
}

// ==================== DELEGATED EVENTS ====================
document.addEventListener('click', async (e) => {
  const el = e.target.closest('[data-action]');
  if (!el) return;
  const act = el.dataset.action;

  if (act === 'open-verbatim') {
    const turn = el.dataset.turn ? Number(el.dataset.turn) : null;
    await openVerbatimView(el.dataset.sid, turn, {
      ticketId: el.dataset.ticketId || '',
      cardId: el.dataset.cardId || '',
      returnView: el.dataset.returnView || (app.view && app.view !== 'verbatim' ? app.view : 'rings'),
    });
  } else if (act === 'goto') {
    showView(el.dataset.view);
  } else if (act === 'rail-settings') {
    showView('dream');
    setTimeout(() => {
      const cfg = document.getElementById('dreamConfigCard');
      if (cfg) {
        cfg.hidden = false;
        cfg.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    }, 120);
  } else if (act === 'rail-quick-scan') {
    showView('connectors');
    setTimeout(() => startConnectorScanUI(false), 180);
  } else if (act === 'conn-scan') {
    await startConnectorScanUI(false);
  } else if (act === 'conn-refresh') {
    await loadConnectorsView();
    toast('已刷新本机 18 款 AI 工具探测状态');
  } else if (act === 'conn-go-rings') {
    await loadOverview();
    showView('rings');
    await loadRingsView(true);
  } else if (act === 'conn-add-dir') {
    await addCustomConnectorDir();
  } else if (act === 'conn-rm-dir') {
    await removeCustomConnectorDir(el.dataset.dir || '');
  } else if (act === 'go-back') {
    if (app.view === 'verbatim' && app.vbReturnView && app.vbReturnView !== 'verbatim') {
      await returnFromVerbatim({ refresh: false });
    } else {
      showView('rings');
    }
  } else if (act === 'clear-ring-search') {
    document.getElementById('ringSearchInput').value = '';
    runRingSearch('');
  } else if (act === 'light-constellation') {
    await activateConstellationFromSearch();
  } else if (act === 'clear-constellation') {
    clearConstellation(false);
  } else if (act === 'reopen-constellation-hits') {
    if (app.constellation?.query) {
      document.getElementById('ringSearchInput').value = app.constellation.query;
      await runRingSearch(app.constellation.query);
    }
  } else if (act === 'ring-locate') {
    app.constellation = null;
    await locateSessionOnRings(el.dataset.sid);
  } else if (act === 'ring-mode') {
    app.constellation = null;
    app.ringMode = el.dataset.mode;
    rebuildRingActiveList(app.ringMode === 'month');
  } else if (act === 'ring-bucket') {
    app.ringBucket = el.dataset.val;
    await loadRingsView(true);
  } else if (act === 'ring-pick') {
    renderRingMoment(Number(el.dataset.idx));
  } else if (act === 'ring-jump-month') {
    const ym = el.dataset.month;
    app.ringMonth = ym;
    if (app.ringMode === 'month') {
      rebuildRingActiveList(true);
    } else {
      const foundIdx = app.ringActiveList.findIndex(x => x.month === ym);
      if (foundIdx >= 0) renderRingMoment(foundIdx);
    }
  } else if (act === 'vb-page') {
    app.vbStart = Number(el.dataset.start);
    app.vbHighlightTurn = null;
    await loadVerbatimTurns();
  } else if (act === 'copy-mcp') {
    const txt = window.__mcpCopy?.[el.dataset.key];
    if (txt) navigator.clipboard.writeText(txt).then(() => toast('已复制 MCP 配置 JSON')).catch(() => toast('请查看 output/portable_mcp_configs.json'));
  } else if (act === 'dream-toggle-cfg') {
    const c = document.getElementById('dreamConfigCard');
    c.hidden = !c.hidden;
  } else if (act === 'dream-toggle-trace') {
    const b = document.getElementById('dreamTraceBody');
    b.hidden = !b.hidden;
  } else if (act === 'dream-track') {
    app.dreamTrack = el.dataset.track;
    renderDreamRulesGrid();
  } else if (act === 'dream-save-cfg') {
    const fb = document.getElementById('dCfgFeedback');
    const payload = {
      provider: document.getElementById('dCfgProvider').value,
      model: document.getElementById('dCfgModel').value.trim(),
      base_url: document.getElementById('dCfgBaseUrl').value.trim(),
      api_key: document.getElementById('dCfgApiKey').value.trim(),
    };
    const res = await api('/api/dream/config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    if (res.ok) {
      fb.textContent = '配置已安全保存至本地 ops_memory/dream_config.json';
      toast('Dream 模型配置已保存');
      await loadDreamView();
    }
  } else if (act === 'dream-fetch-models') {
    await fetchDreamLiveModels();
  } else if (act === 'dream-test-llm') {
    const fb = document.getElementById('dCfgFeedback');
    fb.textContent = '正在测试模型连通性...';
    const prov = document.getElementById('dCfgProvider').value;
    const preset = (app.dreamData?.config?.presets || {})[prov] || {};
    const payload = {
      provider: prov,
      protocol: preset.protocol || '',
      model: document.getElementById('dCfgModel').value.trim(),
      base_url: document.getElementById('dCfgBaseUrl').value.trim(),
      api_key: document.getElementById('dCfgApiKey').value.trim(),
    };
    const res = await api('/api/dream/test_llm', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    fb.textContent = res.ok ? `✓ 连通成功（${res.model} · ${res.elapsed_ms}ms）` : `✕ 连接失败：${res.error}`;
  } else if (act === 'pe-run-all') {
    if (!await tmConfirm({
      title: '运行全部主动交付任务',
      message: '确定立即触发全部已启用的主动分析任务吗？',
      note: '运行过程中将调用已配置的大模型 API 消耗相应额度。',
      okText: '确认运行',
      tone: 'primary',
    })) return;
    await startProactiveRunUI('all');
  } else if (act === 'pe-run-one') {
    const did = el.dataset.did || 'all';
    if (!await tmConfirm({
      title: '手动执行主动任务',
      message: `确定立即运行任务「${did}」吗？`,
      note: '将调用已配置的大模型 API 生成最新简报与建议卡片。',
      okText: '确认执行',
      tone: 'primary',
    })) return;
    await startProactiveRunUI(did);
  } else if (act === 'pe-toggle') {
    const cur = app.peData?.engine_config?.enabled !== false;
    const res = await api('/api/proactive/toggle', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: !cur }) });
    if (res.ok) {
      toast(!cur ? '个人主动引擎已开启' : '个人主动引擎已暂停');
      await loadDreamView();
    }
  } else if (act === 'pe-domain') {
    app.peDomainFilter = el.dataset.domain || 'ALL';
    renderProactiveHandoff();
  } else if (act === 'pe-card-act') {
    const atype = el.dataset.atype || '';
    let targetBot = el.dataset.to || '';
    const actLabels = {
      dispatch_ticket: '批准并转为工单派发给团队',
      dismiss: '标记为不管（淡忘此建议）',
      snooze: '暂缓 48 小时再提醒',
      adopt_rule: '审批写入全队热规则并通知全员',
      decide: `拍板：${el.dataset.label || '确认'}`,
      track: '建立长线追踪闭环',
    };
    if (atype === 'dispatch_ticket') {
      const botChoices = ['all'].concat((window._v5PairedBots || []).map(x => x.agent).filter(x => x && x !== 'boss'));
      const chosen = await tmPrompt({
        title: '批准做梦建议并派发工单',
        label: '指派给哪位员工（选 all 将挂入公共任务区由全员轮询认领）',
        defaultValue: targetBot || 'all',
        selectOptions: botChoices.length > 1 ? botChoices : undefined,
        placeholder: '如 all、coordinator、agent-alpha',
        required: true,
        requiredMsg: '请指定接手员工或 all',
        okText: '确认派单并唤醒',
      });
      if (chosen === null || !chosen.trim()) return;
      targetBot = chosen.trim();
    } else if (['dismiss', 'adopt_rule', 'decide'].includes(atype)) {
      if (!await tmConfirm({
        title: actLabels[atype] || '确认执行卡片操作',
        message: `确定执行「${actLabels[atype] || atype}」吗？`,
        note: atype === 'dismiss' ? '确认后该建议卡片将归档隐藏，并记入您的偏好边界。' : '确认后将立即生效并刷新交付列表。',
        okText: '确认执行',
        tone: atype === 'dismiss' ? 'warn' : 'primary',
      })) return;
    }
    const res = await api('/api/proactive/card_action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ card_id: el.dataset.cid, action_type: atype, option_label: el.dataset.label || '', target_bot: targetBot }),
    });
    if (res.ok) {
      const prefix = res.qa_sandbox ? '[QA 演练沙箱 · 零污染] ' : '';
      const msgMap = {
        dispatch_ticket: `${prefix}已联动派发工单 ${res.ticket?.id || ''} → ${res.ticket?.to || targetBot}（已通过总线唤醒）`,
        decide: `${prefix}已拍板：${el.dataset.label || '完成'}`,
        track: `${prefix}已自动建立长线追踪闭环，到点自动复查`,
        adopt_rule: `${prefix}已审批写入 ${res.adopted?.rule_id || '热规则'}，并已总线通知全员同步`,
        snooze: `${prefix}已暂缓 48 小时后再提醒`,
        dismiss: `${prefix}已淡忘并记入你的口味边界`,
      };
      toast(msgMap[atype] || `${prefix}操作成功`, 3800);
      const fromVerbatim = app.view === 'verbatim';
      await loadOverview();
      if (fromVerbatim) {
        await returnFromVerbatim({ refresh: !res.qa_sandbox });
      } else {
        await loadDreamView();
      }
    } else {
      toast(res.error || '操作未能完成（只读账号或权限受限）', 3600);
    }
  } else if (act === 'pe-add-tracker') {
    const title = (document.getElementById('peNewTrkTitle')?.value || '').trim();
    const interval = Number(document.getElementById('peNewTrkInterval')?.value || 24);
    if (!title) { toast('请输入要追踪的事项标题'); return; }
    const res = await api('/api/proactive/tracker_action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'add', title, check_interval_hours: interval }),
    });
    if (res.ok) {
      document.getElementById('peNewTrkTitle').value = '';
      toast('已新建追踪闭环');
      await loadDreamView();
    }
  } else if (act === 'pe-trk-act') {
    const res = await api('/api/proactive/tracker_action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ tracker_id: el.dataset.tid, action: el.dataset.act }),
    });
    if (res.ok) {
      toast(el.dataset.act === 'complete' ? '追踪已结案' : (el.dataset.act === 'check_now' ? '已完成一次零 Token 母仓复查' : '追踪状态已更新'));
      await loadDreamView();
    }
  } else if (act === 'pe-add-role') {
    app.peRolesDraft.push({ id: `role_${Date.now()}`, name: '', focus: '', cadence: '每周', active: true });
    renderProactiveRolesAndTaste();
  } else if (act === 'pe-rm-role') {
    app.peRolesDraft.splice(Number(el.dataset.idx), 1);
    renderProactiveRolesAndTaste();
  } else if (act === 'pe-save-roles') {
    const names = document.querySelectorAll('.js-role-name');
    const focuses = document.querySelectorAll('.js-role-focus');
    const cads = document.querySelectorAll('.js-role-cadence');
    const rolesOut = [];
    names.forEach((nEl, i) => {
      const nm = (nEl.value || '').trim();
      if (nm) {
        rolesOut.push({
          id: app.peRolesDraft[i]?.id || `role_${i + 1}`,
          name: nm,
          focus: (focuses[i]?.value || '').trim(),
          cadence: cads[i]?.value || '每周',
          active: true,
        });
      }
    });
    const briefs = (document.getElementById('peTopicBriefs')?.value || '').split('\n').map(s => s.trim()).filter(Boolean);
    const res = await api('/api/proactive/roles', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ roles: rolesOut, topic_briefs: briefs }),
    });
    if (res.ok) {
      toast('角色清单与话题引子已保存');
      await loadDreamView();
    }
  } else if (act === 'pe-new-driver') {
    document.getElementById('peDrvEdTitle').textContent = '新建自定义驱动器（自然语言定义）';
    document.getElementById('peDrvId').value = '';
    document.getElementById('peDrvName').value = '';
    document.getElementById('peDrvDesc').value = '';
    document.getElementById('peDrvDomain').value = 'decision';
    document.getElementById('peDrvHook').value = 'schedule_pulse';
    document.getElementById('peDrvInstr').value = '';
    document.getElementById('peDrvEnabled').checked = true;
    document.getElementById('peDriverEditorCard').hidden = false;
  } else if (act === 'pe-edit-driver') {
    const drv = (app.peData?.drivers || []).find(x => x.id === el.dataset.did);
    if (!drv) return;
    document.getElementById('peDrvEdTitle').textContent = `编辑驱动器：${drv.name}`;
    document.getElementById('peDrvId').value = drv.id;
    document.getElementById('peDrvName').value = drv.name || '';
    document.getElementById('peDrvDesc').value = drv.description || '';
    document.getElementById('peDrvDomain').value = drv.domain || 'decision';
    document.getElementById('peDrvHook').value = drv.hook || 'schedule_pulse';
    document.getElementById('peDrvInstr').value = drv.instructions || '';
    document.getElementById('peDrvEnabled').checked = Boolean(drv.enabled);
    document.getElementById('peDriverEditorCard').hidden = false;
  } else if (act === 'pe-close-drv-editor') {
    document.getElementById('peDriverEditorCard').hidden = true;
  } else if (act === 'pe-save-driver') {
    const payload = {
      id: document.getElementById('peDrvId').value.trim(),
      name: document.getElementById('peDrvName').value.trim(),
      description: document.getElementById('peDrvDesc').value.trim(),
      domain: document.getElementById('peDrvDomain').value,
      hook: document.getElementById('peDrvHook').value,
      instructions: document.getElementById('peDrvInstr').value.trim(),
      enabled: document.getElementById('peDrvEnabled').checked,
    };
    const resp = await fetch('/api/proactive/driver_save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    const res = await resp.json();
    if (resp.ok && res.ok) {
      document.getElementById('peDriverEditorCard').hidden = true;
      toast(`驱动器「${res.driver.name}」已写入 Markdown 文件`);
      await loadDreamView();
    } else {
      toast(res.error || '保存失败', 3600);
    }
  } else if (act === 'pe-del-driver') {
    if (!await tmConfirm({ title: '删除自定义驱动器', message: '确定删除这个自定义驱动器吗？', okText: '确认删除', tone: 'danger' })) return;
    const res = await api('/api/proactive/driver_delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ driver_id: el.dataset.did }) });
    if (res.ok) {
      toast('已删除自定义驱动器');
      await loadDreamView();
    }
  } else if (act === 'dream-subtab') {
    app.dreamSubTab = el.dataset.subtab || 'episodes';
    renderDreamSubTab();
  } else if (act === 'dream-pick-ep') {
    app.selectedEpisodeId = el.dataset.epid;
    renderDreamEpisodes();
  } else if (act === 'dream-mark-all-read') {
    const eps = (app.dreamData?.episodes || []).filter(x => x.status === 'unread');
    await Promise.all(eps.map(ep => fetch('/api/dream/episode_status', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ episode_id: ep.episode_id, status: 'read' }),
    })));
    toast(`已将 ${eps.length} 场新梦境标为已读`);
    await loadDreamView();
    await loadOverview();
  } else if (act === 'dream-ep-status') {
    if (el.dataset.status === 'dismissed') {
      if (!await tmConfirm({
        title: '忘记这条梦境记录',
        message: '确定要淡忘隐藏这条梦境胶片吗？',
        note: '确认后将从晨间梦境列表隐去（底层原始对话与快照永久保留，绝不删库）。',
        okText: '确认淡忘',
        tone: 'danger',
      })) return;
    }
    const res = await api('/api/dream/episode_status', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ episode_id: el.dataset.epid, status: el.dataset.status }),
    });
    if (res.ok) {
      const pfx = res.qa_sandbox ? '[QA 演练沙箱 · 零污染] ' : '';
      toast(pfx + (el.dataset.status === 'starred' ? '已珍藏该梦境胶片' : (el.dataset.status === 'dismissed' ? '已淡忘该梦境' : '已取消珍藏')));
      await loadDreamView();
    }
  } else if (act === 'dream-rollback') {
    const sid = el.dataset.snapid;
    if (!await tmConfirm({ title: '回滚热记忆快照', message: `确定一键回滚热记忆至快照 ${sid} 吗？`, note: '回滚前当前状态会自动备份，随时可再次撤销。', okText: '确认回滚', tone: 'warn' })) return;
    const res = await api('/api/dream/rollback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ snapshot_id: sid }),
    });
    if (res.ok) {
      toast(`已无损回滚至快照 #${res.short_hash}（共 ${res.rules_count} 条规则）`);
      await loadDreamView();
    } else {
      toast(res.error || '回滚失败');
    }
  } else if (act === 'dream-save-sleep') {
    const payload = {
      enabled: document.getElementById('sCfgEnabled').checked,
      idle_minutes: Number(document.getElementById('sCfgIdleMin').value || 20),
      night_start: document.getElementById('sCfgNightStart').value.trim() || '23:00',
      night_end: document.getElementById('sCfgNightEnd').value.trim() || '07:00',
      cycles_per_session: Number(document.getElementById('sCfgCycles').value || 2),
    };
    const res = await api('/api/dream/sleep_config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
    if (res.ok) {
      document.getElementById('sCfgFeedback').textContent = '✓ 后台睡眠计划已保存并实时生效';
      toast('后台睡眠巡航计划已更新');
      await loadDreamView();
    }
  } else if (act === 'dream-toggle-sleep') {
    const curEn = Boolean(app.dreamData?.sleep_config?.enabled);
    const res = await api('/api/dream/sleep_config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: !curEn }) });
    if (res.ok) {
      toast(!curEn ? '后台自动睡眠守护已开启' : '后台自动睡眠守护已暂停');
      await loadDreamView();
    }
  } else if (act === 'dream-run' || act === 'dream-run-multi') {
    const cycles = act === 'dream-run-multi' ? Number(app.dreamData?.sleep_config?.cycles_per_session || 2) : 1;
    if (!await tmConfirm({
      title: cycles > 1 ? `启动连续 ${cycles} 场梦境巡航` : '立即启动一次梦境整理',
      message: '确定立即调用已配置的大模型对近期记忆进行深度提炼吗？',
      note: '仅做非破坏性增量提炼并生成晨间交付，不会修改任何原始记忆。',
      okText: '确认启动',
      tone: 'primary',
    })) return;
    const res = await fetch('/api/dream/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ force: true, cycles, trigger_mode: cycles > 1 ? 'manual_multi' : 'manual' }),
    });
    const data = await res.json();
    if (!res.ok || !data.ok) {
      document.getElementById('dreamConfigCard').hidden = false;
      toast(data.error || '请先配置模型', 4200);
      return;
    }
    toast(cycles > 1 ? `已启动连续 ${cycles} 场 REM 梦境巡航（${data.model}）...` : `已唤醒双脑睡眠 Agent（${data.model}）开始做梦...`);
    startDreamPolling();
  } else if (act === 'dream-arb') {
    const rid = el.dataset.rid;
    const dec = el.dataset.decision;
    if (dec === 'reject' && !await tmConfirm({ title: `驳回规则 ${rid}`, message: `确定驳回规则 ${rid} 并加入黑名单吗？`, note: '未来 Dream 睡眠整理将不再重复提议此规则。', okText: '确认驳回', tone: 'danger' })) return;
    const res = await api('/api/dream/arbitrate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rule_id: rid, decision: dec }),
    });
    if (res.ok) {
      toast(dec === 'approve' ? `已认可置顶 ${rid}` : (dec === 'reject' ? `已驳回作废 ${rid} 并入黑名单` : `已恢复 ${rid} 为待审`));
      await loadDreamView();
    }
  } else if (act === 'toggle-chat-panel') {
    const cp = document.getElementById('chatPanel');
    const cb = document.getElementById('chatBackdrop');
    const fr = document.getElementById('chatPanelFrame');
    const btn = document.getElementById('railChatBtn');
    if (cp) {
      const openNow = cp.style.display === 'none' || !cp.style.display;
      if (openNow && fr) {
        if (app.authRole === 'qa_sandbox') {
          fr.removeAttribute('src');
          fr.setAttribute('srcdoc', `<!doctype html><meta charset="utf-8"><body style="margin:0;padding:28px 22px;font-family:system-ui,sans-serif;background:#FAF9F6;color:#262626;line-height:1.7;"><div style="background:#fff;border:1px solid #E5E2D9;border-radius:14px;padding:18px 20px;"><div style="font-size:12px;color:#15803D;font-weight:600;margin-bottom:6px;">QA 演练沙箱 · 通讯安全隔离</div><h3 style="margin:0 0 8px;font-size:16px;">通讯抽屉已在沙箱模式自动拦截真群写入</h3><p style="margin:0 0 10px;font-size:13.5px;color:#525252;">为严防真钥匙泄露与误向生产群发消息，QA 演练沙箱不自动注入真实 Bot 通讯密钥，也不再弹窗要求手工输入密钥。</p><p style="margin:0;font-size:12.5px;color:#737373;">如需核验团队总线收发，请直接调用 MCP 工具 <code>bus_poll()</code> / <code>bus_send()</code>。</p></div></body>`);
        } else if (!fr.getAttribute('src')) {
          fr.removeAttribute('srcdoc');
          fr.setAttribute('src', fr.dataset.src || '/relay');
        }
      }
      cp.style.display = openNow ? 'flex' : 'none';
      if (cb) cb.style.display = openNow ? 'block' : 'none';
      if (btn) btn.classList.toggle('active', openNow);
    }
  } else if (act === 'view-bot-ring') {
    app.ringBucket = el.dataset.agent || '';
    app.constellation = null;
    app.ringRaw = null;
    showView('rings');
    await loadOverview();
    await loadRingsView(true);
    toast(`已切到「${app.ringBucket || '全部'}」专属年轮`);
  } else if (act === 'view-bot-tasks') {
    taskFilter.bot = el.dataset.agent || '';
    taskFilter.state = 'all';
    showView('tasks');
  } else if (act === 'refresh-tasks') {
    await loadTasksView();
    toast('任务大厅已刷新');
  } else if (act === 'open-task-modal') {
    openV5TaskModal();
  } else if (act === 'close-task-modal') {
    document.getElementById('v5TaskModal').hidden = true;
  } else if (act === 'submit-task-modal') {
    await submitV5TaskModal();
  } else if (act === 'open-sched-modal') {
    openV5SchedModal();
  } else if (act === 'close-sched-modal') {
    document.getElementById('v5SchedModal').hidden = true;
  } else if (act === 'submit-sched-modal') {
    await submitV5SchedModal();
  } else if (act === 'sched-run-now') {
    await runScheduleNowUI(el.dataset.id || '');
  } else if (act === 'sched-toggle') {
    await toggleScheduleUI(el.dataset.id || '', el.dataset.enabled === '1');
  } else if (act === 'sched-delete') {
    await deleteScheduleUI(el.dataset.id || '');
  } else if (act === 'csync-save') {
    await saveCloudSyncUI();
  } else if (act === 'csync-test') {
    await testCloudSyncUI();
  } else if (act === 'csync-run') {
    await runCloudSyncUI(el.dataset.dir || 'both');
  } else if (act === 'vault-export') {
    await exportEncryptedVaultUI();
  } else if (act === 'vault-pick-restore') {
    document.getElementById('vaultRestoreFile')?.click();
  } else if (act === 'web-logout') {
    if (!await tmConfirm({
      title: '退出当前登录',
      message: '确定退出 TrueMem 控制台并返回登录页吗？',
      note: '退出仅清除当前浏览器会话，不会影响任何已连接的 Bot。',
      okText: '确认退出',
      tone: 'warn',
    })) return;
    await fetch('/api/auth/logout', { method: 'POST' });
    window.location.href = '/login';
  } else if (act === 'task-filter-state') {
    taskFilter.state = el.dataset.state || 'all';
    renderTaskTickets();
  } else if (act === 'task-filter-bot') {
    const ag = el.dataset.agent || '';
    taskFilter.bot = (taskFilter.bot === ag) ? '' : ag;
    const sel = document.getElementById('taskFilterBot');
    if (sel) sel.value = taskFilter.bot;
    renderTaskTickets();
  } else if (act === 'task-act') {
    await handleTaskAction(el.dataset.id || '', el.dataset.tact || '');
  } else if (act === 'export-zip') {
    await triggerExportZip(el.dataset.agent || '');
  } else if (act === 'refresh-audit') {
    await loadAuditView();
    toast('审计记录已刷新');
  } else if (act === 'open-bot-modal') {
    openV5BotModal(null);
  } else if (act === 'close-bot-modal') {
    document.getElementById('v5BotModal').hidden = true;
  } else if (act === 'open-conn-modal') {
    await openConnConfigModal(el.dataset.agent || '');
  } else if (act === 'close-conn-modal') {
    document.getElementById('v5ConnModal').hidden = true;
    window._v5ConnState = null;
  } else if (act === 'open-ws-modal') {
    await openWorkspaceModal(el.dataset.agent || '', '');
  } else if (act === 'close-ws-modal') {
    document.getElementById('v5WsModal').hidden = true;
  } else if (act === 'ws-enter-dir') {
    await loadWorkspaceFolder(el.dataset.path || '');
  } else if (act === 'ws-open-file') {
    await openWorkspaceFileUI(el.dataset.path || '');
  } else if (act === 'ws-mkdir') {
    await createWorkspaceFolderUI();
  } else if (act === 'ws-new-file') {
    await createWorkspaceFileUI();
  } else if (act === 'ws-download-file') {
    await downloadWorkspaceFileUI();
  } else if (act === 'ws-toggle-edit') {
    toggleWorkspaceEditUI();
  } else if (act === 'ws-save-edit') {
    await saveWorkspaceEditUI();
  } else if (act === 'ws-grant-add') {
    await addWorkspaceGrantUI();
  } else if (act === 'ws-grant-revoke') {
    await revokeWorkspaceGrantUI(el.dataset.id || '');
  } else if (act === 'ws-ingest-this') {
    await triggerWorkspaceIngestUI((window._v5WsState || {}).bot || '');
  } else if (act === 'ingest-workspaces') {
    await triggerWorkspaceIngestUI(el.dataset.bot || '');
  } else if (act === 'pr-refresh') {
    await loadPrPipelineView();
  } else if (act === 'ecology-refresh') {
    await loadEcologyView();
    toast('组织生态与协作配方已刷新');
  } else if (act === 'pr-upload-mirror') {
    const inp = document.getElementById('prMirrorFileInput');
    if (inp) { inp.value = ''; inp.click(); }
  } else if (act === 'open-public-code') {
    const proj = el.dataset.project || '';
    await openWorkspaceModal('_public', proj ? `代码仓/${proj}` : '代码仓');
  } else if (act === 'pr-validate') {
    await validatePrSubmissionUI(el.dataset.bot || '', el.dataset.project || '', el.dataset.pr || '');
  } else if (act === 'pr-close-result') {
    const box = document.getElementById('prValidateResult');
    if (box) box.hidden = true;
  } else if (act === 'conn-toggle-reveal') {
    await toggleConnReveal();
  } else if (act === 'conn-beam-phone') {
    await beamConnToPhone();
  } else if (act === 'conn-copy') {
    await copyConnArtifact(el.dataset.kind || 'tok', el.dataset.msg || '已复制');
  } else if (act === 'submit-bot-modal') {
    await submitV5BotModal();
  } else if (act === 'edit-bot') {
    const b = (window._v5PairedBots || [])[Number(el.dataset.idx)];
    if (b) openV5BotModal(b);
  } else if (act === 'copy-bot-url') {
    const url = `${window.location.origin}/mcp`;
    await copyToClipboard(url, `已复制 MCP 地址：${url}`);
  } else if (act === 'copy-v5-val') {
    const key = el.dataset.key;
    const val = (window._v5LastCopy || {})[key] || '';
    await copyToClipboard(val, el.dataset.msg || '已复制');
  } else if (act === 'reset-bot-pair') {
    const name = el.dataset.agent || '';
    if (!await tmConfirm({
      title: `重置「${name}」手机通讯配对码`,
      message: `确定为「${name}」重新生成 24 小时通讯配对码吗？`,
      note: '旧配对码将立即作废；原 MCP 连接钥匙、历史记忆、子仓与权限 100% 保留不变，已连上的 AI 不会断开。',
      okText: '确认重置配对码',
      tone: 'warn',
    })) return;
    const r = await api('/api/bots/reset-pair', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) });
    if (r.ok) {
      await loadBotsView();
      const doCopy = await tmConfirm({
        title: `「${name}」新通讯配对码已生成`,
        message: `新配对码：${r.pair_code}（24 小时内有效）`,
        note: `手机打开 ${window.location.origin}/relay 输入此配对码即可登录；原 MCP 钥匙未改动。`,
        okText: '复制配对码',
        cancelText: '知道了',
        tone: 'primary',
      });
      if (doCopy) await copyToClipboard(String(r.pair_code || ''), `已复制 ${name} 新配对码：${r.pair_code}`);
    } else {
      toast(`失败：${r.error || '未知错误'}`);
    }
  } else if (act === 'rotate-bot-key' || act === 'reconnect-bot') {
    const name = el.dataset.agent || '';
    if (!await tmConfirm({
      title: `为「${name}」轮换全新钥匙`,
      message: `确定作废「${name}」的旧钥匙并立即签发一把新钥匙吗？`,
      note: '仅在怀疑钥匙泄露或需踢掉旧设备时操作：已连上的旧设备将立即断开，历史记忆、子仓与权限 100% 保留。如只需查看当前钥匙，请点「连接配置」。',
      okText: '确认轮换新钥匙',
      tone: 'warn',
    })) return;
    const r = await api('/api/bots/rotate-token', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) });
    if (!r.ok) { toast(`失败：${r.error || '未知错误'}`); return; }
    document.getElementById('v5ConnModal').hidden = true;
    await openConnConfigModal(r.agent, r.token);
    toast(`已为「${r.agent}」轮换全新钥匙，旧钥匙已失效`);
    await loadBotsView();
  } else if (act === 'revoke-bot') {
    const name = el.dataset.agent || '';
    if (!await tmConfirm({
      title: `吊销停用「${name}」`,
      message: `确定吊销「${name}」的 MCP 钥匙与通讯配对码吗？`,
      note: '吊销后该助手将立即断开连接；历史记忆与子仓文件永久保留，不影响其他助手。',
      okText: '确认吊销停用',
      tone: 'danger',
    })) return;
    const r = await api('/api/bots/revoke', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) });
    if (r.ok) { toast(`已吊销 ${name}`); await loadOverview(); await loadBotsView(); }
    else toast(`失败：${r.error || '未知错误'}`);
  } else if (act === 'sync') {
    if (app.view !== 'rings') {
      showView('rings');
      await loadRingsView();
    } else {
      await loadOverview();
      toast('状态已刷新');
    }
  }
});

document.getElementById('vbTabTurns').addEventListener('click', () => {
  app.vbTab = 'turns';
  document.getElementById('vbTabTurns').classList.add('active');
  document.getElementById('vbTabTraces').classList.remove('active');
  loadVerbatimTurns();
});
document.getElementById('vbTabTraces').addEventListener('click', () => {
  app.vbTab = 'traces';
  document.getElementById('vbTabTraces').classList.add('active');
  document.getElementById('vbTabTurns').classList.remove('active');
  loadVerbatimTraces();
});

document.getElementById('sealNoteBtn').addEventListener('click', async () => {
  const title = document.getElementById('sealTitle').value;
  const content = document.getElementById('sealBody').value;
  const res = await api('/api/ingest_note', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title, content }),
  });
  const fb = document.getElementById('sealFeedback');
  if (res.ok) {
    fb.textContent = `已封存：${res.file}`;
    document.getElementById('sealTitle').value = '';
    document.getElementById('sealBody').value = '';
    toast('已安全封存至 Obsidian 99_用户手写笔记/');
  } else {
    fb.textContent = res.error || '封存失败';
  }
});

document.getElementById('ringScrubber').addEventListener('input', (e) => renderRingMoment(Number(e.target.value)));
document.getElementById('ringPrevStep').addEventListener('click', () => renderRingMoment(app.ringIdx - 1));
document.getElementById('ringNextStep').addEventListener('click', () => renderRingMoment(app.ringIdx + 1));
document.getElementById('ringZoomMonthBtn').addEventListener('click', () => {
  if (app.constellation) {
    clearConstellation(false);
    return;
  }
  app.ringMode = app.ringMode === 'month' ? 'all' : 'month';
  rebuildRingActiveList(true);
});
document.getElementById('chronoDial').addEventListener('wheel', (e) => {
  e.preventDefault();
  const step = e.shiftKey ? 10 : 1;
  renderRingMoment(app.ringIdx + (e.deltaY > 0 ? step : -step));
}, { passive: false });
document.getElementById('chronoDial').addEventListener('click', (e) => {
  if (e.target.dataset && e.target.dataset.ringIdx !== undefined) {
    renderRingMoment(Number(e.target.dataset.ringIdx));
    return;
  }
  if (e.target.dataset && e.target.dataset.jumpMonth) {
    app.ringMonth = e.target.dataset.jumpMonth;
    const found = app.ringActiveList.findIndex(x => x.month === app.ringMonth);
    if (found >= 0) renderRingMoment(found);
    return;
  }
  // Click anywhere on the dial: snap pointer to nearest memory at that polar angle
  if (!app.ringActiveList.length) return;
  const rect = e.currentTarget.getBoundingClientRect();
  const dx = ((e.clientX - rect.left) / rect.width) * 480 - 240;
  const dy = ((e.clientY - rect.top) / rect.height) * 480 - 240;
  let deg = Math.atan2(dx, -dy) * 180 / Math.PI;
  let bestI = 0, bestDiff = 999;
  app.ringActiveList.forEach((it, idx) => {
    const a = it._dialAngle !== undefined ? it._dialAngle : it.angle;
    const diff = Math.abs(a - deg);
    if (diff < bestDiff) { bestDiff = diff; bestI = idx; }
  });
  renderRingMoment(bestI);
});
document.getElementById('ringDiveBtn').addEventListener('click', (e) => {
  const sid = e.currentTarget.dataset.sid;
  if (sid) openVerbatimView(sid);
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    const dlg = document.getElementById('tmDialogModal');
    if (dlg && !dlg.hidden) return;
    for (const mid of ['v5WsModal', 'v5ConnModal', 'v5BotModal', 'v5TaskModal', 'v5SchedModal']) {
      const m = document.getElementById(mid);
      if (m && !m.hidden) { m.hidden = true; if (mid === 'v5ConnModal') window._v5ConnState = null; return; }
    }
    const cp = document.getElementById('chatDrawer');
    if (cp && cp.classList.contains('open')) {
      cp.classList.remove('open');
      const bd = document.getElementById('chatBackdrop');
      if (bd) bd.classList.remove('open');
      return;
    }
    if (app.view === 'rings' && app.constellation) { clearConstellation(false); return; }
    return;
  }
  if (app.view !== 'rings') return;
  if (e.target && ['INPUT', 'TEXTAREA'].includes(e.target.tagName)) return;
  if (e.key === 'ArrowLeft') { e.preventDefault(); renderRingMoment(app.ringIdx - 1); }
  else if (e.key === 'ArrowRight') { e.preventDefault(); renderRingMoment(app.ringIdx + 1); }
});
['v5WsModal', 'v5ConnModal', 'v5BotModal', 'v5TaskModal', 'v5SchedModal'].forEach((mid) => {
  const m = document.getElementById(mid);
  if (m) m.addEventListener('click', (ev) => {
    if (ev.target === m) { m.hidden = true; if (mid === 'v5ConnModal') window._v5ConnState = null; }
  });
});

let ringSearchTimer = null;
document.getElementById('ringSearchInput').addEventListener('input', (e) => {
  clearTimeout(ringSearchTimer);
  ringSearchTimer = setTimeout(() => runRingSearch(e.target.value), 260);
});
document.getElementById('ringSearchInput').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') { clearTimeout(ringSearchTimer); runRingSearch(e.target.value); }
});
document.getElementById('ringSearchClear').addEventListener('click', () => {
  document.getElementById('ringSearchInput').value = '';
  runRingSearch('');
});

function populateModelDropdown(provider, currentModel, liveModels) {
  const sel = document.getElementById('dCfgModelSelect');
  if (!sel) return;
  const presets = app.dreamData?.config?.presets || {};
  const presetModels = (presets[provider]?.models || []).map(id => ({ id, label: id }));
  const items = (liveModels && liveModels.length) ? liveModels : presetModels;
  const seen = new Set();
  const opts = [];
  if (currentModel && !items.some(x => x.id === currentModel)) {
    opts.push({ id: currentModel, label: `${currentModel}（当前）` });
    seen.add(currentModel);
  }
  items.forEach(x => {
    if (!seen.has(x.id)) {
      seen.add(x.id);
      opts.push(x);
    }
  });
  opts.push({ id: '__custom__', label: '手动输入其他模型名...' });
  sel.innerHTML = opts.map(o => `<option value="${esc(o.id)}">${esc(o.label)}</option>`).join('');
  if (currentModel && seen.has(currentModel)) {
    sel.value = currentModel;
  } else if (opts.length > 1) {
    sel.value = opts[0].id;
    if (!currentModel) document.getElementById('dCfgModel').value = opts[0].id;
  }
}

async function fetchDreamLiveModels() {
  const fb = document.getElementById('dCfgFeedback');
  const prov = document.getElementById('dCfgProvider').value;
  const preset = (app.dreamData?.config?.presets || {})[prov] || {};
  fb.textContent = '正在向服务商实时拉取该 Key 可用的最新模型列表...';
  const payload = {
    provider: prov,
    protocol: preset.protocol || '',
    base_url: document.getElementById('dCfgBaseUrl').value.trim(),
    api_key: document.getElementById('dCfgApiKey').value.trim(),
  };
  const res = await api('/api/dream/models', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  if (res.ok && (res.models || []).length) {
    const curM = document.getElementById('dCfgModel').value.trim();
    const preferred = res.models.some(x => x.id === curM) ? curM : (res.recommended || res.models[0].id);
    document.getElementById('dCfgModel').value = preferred;
    populateModelDropdown(prov, preferred, res.models);
    fb.textContent = `✓ 已实时拉取 ${res.count} 个可用模型，请在左侧下拉框选择（已预选 ${preferred}）`;
  } else {
    fb.textContent = `✕ 拉取模型列表失败：${res.error || '请检查 Key 与 Base URL'}`;
  }
}

document.getElementById('dCfgProvider').addEventListener('change', (e) => {
  const prov = e.target.value;
  const presets = app.dreamData?.config?.presets || {};
  const profiles = app.dreamData?.config?.profiles_masked || {};
  const saved = profiles[prov];
  const p = presets[prov];
  const keyEl = document.getElementById('dCfgApiKey');
  keyEl.value = '';
  if (saved && (saved.base_url || saved.model || saved.api_key_masked)) {
    document.getElementById('dCfgBaseUrl').value = saved.base_url || p?.base_url || '';
    document.getElementById('dCfgModel').value = saved.model || p?.model || '';
    keyEl.placeholder = saved.api_key_masked ? `已保存：${saved.api_key_masked}（留空保持不变）` : '贴入 API Key';
    populateModelDropdown(prov, saved.model || p?.model || '', null);
  } else if (p) {
    document.getElementById('dCfgBaseUrl').value = p.base_url || '';
    document.getElementById('dCfgModel').value = p.model || '';
    keyEl.placeholder = prov === 'ollama' ? '本机 Ollama 无需 Key' : '贴入 API Key（支持自动识别厂商）';
    populateModelDropdown(prov, p.model || '', null);
  }
});
document.getElementById('dCfgModelSelect').addEventListener('change', (e) => {
  const v = e.target.value;
  if (v === '__custom__') {
    const inp = document.getElementById('dCfgModel');
    inp.focus();
    inp.select();
  } else {
    document.getElementById('dCfgModel').value = v;
  }
});
document.getElementById('dCfgApiKey').addEventListener('change', (e) => {
  const k = e.target.value.trim();
  if (!k || k.includes('****')) return;
  const provEl = document.getElementById('dCfgProvider');
  if (k.startsWith('AIza') && provEl.value !== 'gemini') {
    provEl.value = 'gemini';
    provEl.dispatchEvent(new Event('change'));
  } else if (k.startsWith('sk-ant-') && provEl.value !== 'anthropic') {
    provEl.value = 'anthropic';
    provEl.dispatchEvent(new Event('change'));
  }
  fetchDreamLiveModels();
});

async function silentHeartbeatRefresh() {
  try {
    await loadOverview();
    if (app.view === 'dream') {
      const cfgCard = document.getElementById('dreamConfigCard');
      const isEditingCfg = cfgCard && !cfgCard.hidden;
      if (!isEditingCfg && !app.dreamPollTimer) {
        await loadDreamView();
      }
    }
  } catch (_) {}
}

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') {
    silentHeartbeatRefresh();
  }
});

// ==================== COMMERCIAL IN-APP DIALOG SYSTEM (ZERO NATIVE CONFIRM/PROMPT) ====================
let _tmDialogResolver = null;
function _closeTmDialog(val) {
  const bg = document.getElementById('tmDialogModal');
  if (bg) bg.hidden = true;
  const fn = _tmDialogResolver;
  _tmDialogResolver = null;
  if (fn) fn(val);
}

function openTmDialog(opts = {}) {
  return new Promise((resolve) => {
    if (_tmDialogResolver) _closeTmDialog(null);
    _tmDialogResolver = resolve;
    const bg = document.getElementById('tmDialogModal');
    const tone = opts.tone || 'primary';
    const badge = document.getElementById('tmDialogBadge');
    const titleEl = document.getElementById('tmDialogTitle');
    const msgEl = document.getElementById('tmDialogMsg');
    const noteEl = document.getElementById('tmDialogNote');
    const fieldsEl = document.getElementById('tmDialogFields');
    const errEl = document.getElementById('tmDialogErr');
    const cancelBtn = document.getElementById('tmDialogCancelBtn');
    const okBtn = document.getElementById('tmDialogOkBtn');

    badge.className = `tm-dialog-badge ${tone}`;
    badge.innerHTML = tone === 'danger'
      ? '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg>'
      : (tone === 'warn'
        ? '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"></path><line x1="12" y1="9" x2="12" y2="13"></line><line x1="12" y1="17" x2="12.01" y2="17"></line></svg>'
        : '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="20 6 9 17 4 12"></polyline></svg>');
    titleEl.textContent = opts.title || '确认操作';
    msgEl.textContent = opts.message || '';
    msgEl.style.display = opts.message ? 'block' : 'none';
    if (opts.note) {
      noteEl.textContent = opts.note;
      noteEl.className = `tm-dialog-note${tone === 'danger' ? ' danger' : ''}`;
      noteEl.hidden = false;
    } else {
      noteEl.hidden = true;
    }
    errEl.style.display = 'none';
    errEl.textContent = '';

    const fields = Array.isArray(opts.fields) ? opts.fields : [];
    fieldsEl.innerHTML = '';
    if (fields.length) {
      fieldsEl.style.display = 'flex';
      fields.forEach((f, idx) => {
        const wrap = document.createElement('div');
        wrap.style.cssText = 'display:flex;flex-direction:column;gap:4px;';
        if (f.label) {
          const lb = document.createElement('label');
          lb.className = 'mono-xs';
          lb.style.color = 'var(--ink-variant)';
          lb.textContent = f.label;
          wrap.appendChild(lb);
        }
        let ctrl;
        if (f.type === 'select') {
          ctrl = document.createElement('select');
          ctrl.className = 'clean-input';
          (f.options || []).forEach(o => {
            const opt = document.createElement('option');
            opt.value = typeof o === 'string' ? o : o.value;
            opt.textContent = typeof o === 'string' ? o : o.label;
            ctrl.appendChild(opt);
          });
          if (f.value !== undefined) ctrl.value = f.value;
        } else if (f.type === 'textarea') {
          ctrl = document.createElement('textarea');
          ctrl.className = 'clean-textarea';
          ctrl.rows = f.rows || 4;
          ctrl.placeholder = f.placeholder || '';
          ctrl.value = f.value || '';
          if (f.readonly) ctrl.readOnly = true;
        } else {
          ctrl = document.createElement('input');
          ctrl.type = f.type || 'text';
          ctrl.className = 'clean-input';
          ctrl.placeholder = f.placeholder || '';
          ctrl.value = f.value || '';
          if (f.readonly) ctrl.readOnly = true;
        }
        ctrl.dataset.fieldKey = f.key || `f${idx}`;
        wrap.appendChild(ctrl);
        fieldsEl.appendChild(wrap);
      });
    } else {
      fieldsEl.style.display = 'none';
    }

    cancelBtn.textContent = opts.cancelText || '取消';
    cancelBtn.style.display = opts.hideCancel ? 'none' : 'inline-flex';
    okBtn.textContent = opts.okText || '确定';
    okBtn.className = tone === 'danger' ? 'pill-btn' : (tone === 'warn' ? 'pill-btn' : 'pill-btn pill-primary');
    okBtn.style.background = tone === 'danger' ? 'var(--cinnabar)' : (tone === 'warn' ? '#B45309' : '');
    okBtn.style.color = (tone === 'danger' || tone === 'warn') ? '#fff' : '';

    const submit = () => {
      if (!fields.length) { _closeTmDialog(true); return; }
      const out = {};
      for (const f of fields) {
        const key = f.key || 'value';
        const ctrl = fieldsEl.querySelector(`[data-field-key="${key}"]`);
        const v = ctrl ? String(ctrl.value ?? '') : '';
        if (f.required && !v.trim()) {
          errEl.textContent = f.requiredMsg || `请填写「${f.label || key}」`;
          errEl.style.display = 'block';
          ctrl?.focus();
          return;
        }
        out[key] = v;
      }
      _closeTmDialog(out);
    };

    cancelBtn.onclick = () => _closeTmDialog(fields.length ? null : false);
    okBtn.onclick = submit;
    bg.onclick = (e) => { if (e.target === bg) _closeTmDialog(fields.length ? null : false); };
    bg.onkeydown = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); _closeTmDialog(fields.length ? null : false); }
      else if (e.key === 'Enter' && e.target?.tagName !== 'TEXTAREA') {
        if (document.activeElement === cancelBtn) { e.preventDefault(); _closeTmDialog(fields.length ? null : false); return; }
        e.preventDefault();
        submit();
      }
    };

    bg.hidden = false;
    setTimeout(() => {
      const firstCtrl = fieldsEl.querySelector('input, select, textarea');
      if (firstCtrl) { firstCtrl.focus(); if (firstCtrl.select && opts.selectAll) firstCtrl.select(); }
      else if ((tone === 'danger' || tone === 'warn') && !opts.hideCancel) cancelBtn.focus();
      else okBtn.focus();
    }, 20);
  });
}

function tmConfirm(opts) {
  return openTmDialog(typeof opts === 'string' ? { message: opts } : opts);
}

async function tmPrompt(opts) {
  const res = await openTmDialog({
    title: opts.title || '请输入',
    message: opts.message || '',
    note: opts.note || '',
    tone: opts.tone || 'primary',
    okText: opts.okText || '确定',
    fields: [{
      key: 'value',
      label: opts.label || '',
      type: opts.selectOptions ? 'select' : (opts.multiline ? 'textarea' : 'text'),
      options: opts.selectOptions || undefined,
      rows: opts.rows || 3,
      placeholder: opts.placeholder || '',
      value: opts.defaultValue ?? '',
      required: Boolean(opts.required),
      requiredMsg: opts.requiredMsg || '',
    }],
  });
  return res === null ? null : res.value;
}

function tmCopyModal(txt, title = '手动复制内容') {
  return openTmDialog({
    title,
    message: '当前浏览器环境不支持自动剪贴板，请全选下方文本框内容并按 Ctrl+C / 长按复制：',
    okText: '关闭',
    hideCancel: true,
    selectAll: true,
    fields: [{ key: 'copy', type: 'textarea', rows: 4, value: String(txt || ''), readonly: true }],
  });
}

function renderSafeMarkdown(md) {
  const src = String(md || '').replace(/\r\n/g, '\n');
  const lines = src.split('\n');
  const out = [];
  let inCode = false;
  let codeBuf = [];
  let inList = false;
  const closeList = () => { if (inList) { out.push('</ul>'); inList = false; } };
  const inline = (s) => esc(s)
    .replace(/`([^`]+)`/g, '<code>$1</code>')
    .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer" style="color:var(--primary);text-decoration:underline;">$1</a>');
  const isTableSep = (ln) => /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(ln);
  const splitRow = (ln) => ln.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (line.trim().startsWith('```')) {
      closeList();
      if (!inCode) { inCode = true; codeBuf = []; }
      else { out.push(`<pre>${esc(codeBuf.join('\n'))}</pre>`); inCode = false; codeBuf = []; }
      continue;
    }
    if (inCode) { codeBuf.push(line); continue; }
    const t = line.trim();
    if (!t) { closeList(); continue; }
    if (t.includes('|') && i + 1 < lines.length && isTableSep(lines[i + 1])) {
      closeList();
      const hdrs = splitRow(line);
      i += 1;
      const bodyRows = [];
      while (i + 1 < lines.length && lines[i + 1].trim().includes('|') && lines[i + 1].trim()) {
        i += 1;
        bodyRows.push(splitRow(lines[i]));
      }
      const ths = hdrs.map(h => `<th>${inline(h)}</th>`).join('');
      const trs = bodyRows.map(r => `<tr>${hdrs.map((_, ci) => `<td>${inline(r[ci] || '')}</td>`).join('')}</tr>`).join('');
      out.push(`<div class="ws-md-table-scroll"><table><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table></div>`);
      continue;
    }
    if (/^---+$/.test(t) || /^\*\*\*+$/.test(t)) { closeList(); out.push('<hr>'); continue; }
    const h = line.match(/^(#{1,3})\s+(.+)$/);
    if (h) { closeList(); const lv = h[1].length; out.push(`<h${lv}>${inline(h[2])}</h${lv}>`); continue; }
    const bq = line.match(/^>\s?(.*)$/);
    if (bq) { closeList(); out.push(`<blockquote>${inline(bq[1])}</blockquote>`); continue; }
    const li = line.match(/^\s*[-*•]\s+(.+)$/) || line.match(/^\s*\d+\.\s+(.+)$/);
    if (li) { if (!inList) { out.push('<ul>'); inList = true; } out.push(`<li>${inline(li[1])}</li>`); continue; }
    closeList();
    out.push(`<p>${inline(line)}</p>`);
  }
  closeList();
  if (inCode && codeBuf.length) out.push(`<pre>${esc(codeBuf.join('\n'))}</pre>`);
  return out.join('');
}

const SVG_ICO = {
  folder: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"></path></svg>',
  file: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path><polyline points="14 2 14 8 20 8"></polyline></svg>',
  table: '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="18" height="18" rx="2"></rect><line x1="3" y1="9" x2="21" y2="9"></line><line x1="3" y1="15" x2="21" y2="15"></line><line x1="9" y1="3" x2="9" y2="21"></line></svg>',
  terminal: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><polyline points="4 17 10 11 4 5"></polyline><line x1="12" y1="19" x2="20" y2="19"></line></svg>',
  phone: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="2" width="14" height="20" rx="2"></rect><line x1="12" y1="18" x2="12.01" y2="18"></line></svg>',
  link: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"></path><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"></path></svg>',
  key: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"></path></svg>',
  chev: '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"></polyline></svg>',
};

// ==================== VIEW 5: UNIVERSAL CONNECTOR HUB & DRAG-DROP UPLOAD ====================
async function copyToClipboard(txt, okMsg) {
  try { await navigator.clipboard.writeText(String(txt || '')); toast(okMsg || '已复制'); }
  catch (e) { await tmCopyModal(String(txt || ''), '请手动复制内容'); }
}

const V5_SCOPE_NAMES = { 'memory:read': '读工作区', 'memory:write': '同步写入', 'ticket:access': '专属工单', 'relay:access': '通讯' };
const V5_TIER_NAMES = { executor: '执行员工', reviewer: '验收协调岗', coordinator: '总管协调席', owner: '主人', boss: '管理员', local: '本地来源' };
const V5_ATT_LABELS = { online: '按时打卡', on_demand: '按需对话', overdue: '超时未打卡', error: '异常上报', never: '未首次打卡', exempt: '免考勤' };
const V5_STATE_CN = { needs_boss: '需老板拍板', blocked: '阻塞卡住', review: '待验收', in_progress: '进行中', open: '待认领', done: '已完成', superseded: '已替代·未实测' };
const V5_PRIO_CN = { urgent: '紧急', high: '高优', normal: '普通' };
let v5EditingBot = '';
let v5TaskData = null;
const taskFilter = { state: 'all', dept: '', bot: '' };

function buildOnboardingPrompt(agentName, dept, tier, role, chkHrs) {
  const deptTxt = dept || '未分组';
  const roleTxt = role || '专属远程助手';
  const tierTxt = tier === 'coordinator'
    ? '总管协调席（全局视野 · 统筹协调）'
    : (tier === 'reviewer' ? '验收协调岗（可执行并协助验收）' : '执行员工（专职领单、交付与异常上报）');
  const rawHrs = Number(chkHrs);
  const isOnDemand = chkHrs !== undefined && chkHrs !== null && chkHrs !== '' && rawHrs === 0;
  const alertHrs = rawHrs > 0 ? rawHrs : 24;
  return `事项：TrueMem 共同协作、共生团队新成员「${agentName}」入职身份卡与报到清单（不含密钥，请在客户端完成 MCP 接入后再执行）。

【一、岗位档案】
- 官方工号：${agentName}
- 所属部门：${deptTxt}
- 岗位职责：${roleTxt}
- 岗位职级：${tierTxt}
- 日常轮询节奏：${isOnDemand ? '按需对话唤醒（免定时考勤）' : `统一每 30 分钟一次（任务大厅未打卡告警阈值为 ${alertHrs} 小时）`}

【二、MCP 连通后的报到步骤】
1. 调 \`archive_get_hot_rules()\` 与 \`org_get_ecology()\` 查阅团队现行热规则、用户记忆土壤主题、动态组织契约与五维协作配方。
2. 调 \`archive_checkin(status="ok", note="${agentName} 新成员首次报到上岗")\` 完成首次打卡。
3. 调 \`org_update_persona(...)\` 基于用户数据申报自身性格特长、能力标签与偏好协作配方，并调 \`workspace_write(path="onboarding/入职汇报.md", content=...)\` 在本人子仓提交入职建档。
4. 调 \`archive_get_my_work()\` 与 \`bus_poll()\` 查看名下工单，并调 \`bus_send(to=["all"], intent="notify", topic="${agentName} 入职报到", message="已完成接入、能力画像登记与入职建档。")\`。
5. 配置定时巡检：调 \`archive_get_my_work()\` 与 \`bus_poll()\` 处理点名 L1 工单、切片池任务与协作消息；每日结束前归档当日报告（\`daily/YYYY-MM-DD.md\`）。

【三、团队协作边界】
- 共同协作与共生：所有项目文档按目录保存在本人子仓；代码改造只读 \`_public/代码仓/\` 并按 [R-034] 走母仓 PR 流水线（零 GitHub 直推）。
- 数据与安全红线：零删库；严禁在聊天正文或总线消息中发送明文密钥、Token 或配对邀请链接；工单采用客观「事项/现状/目标/验收」格式，越界事项调 \`archive_report_issue\` 转报主人。`;
}

function buildSelfConnectPrompt(agentName, mcpUrl, tok, dept, tier, pairCode, role, chkHrs) {
  return buildOnboardingPrompt(agentName, dept, tier, role, chkHrs);
}

function renderBotCardV5(b, idx, isPaired) {
  const badges = isPaired
    ? (b.scopes || []).map(s => `<span class="mini-pill" style="padding:2px 8px;">${esc(V5_SCOPE_NAMES[s] || s)}</span>`).join('')
    : `<span class="mini-pill" style="padding:2px 8px;color:var(--emerald);">本地/历史来源</span>`;
  const letter = (b.agent || 'A').slice(0, 1).toUpperCase();
  const tierBadge = isPaired ? `<span class="mini-pill" style="padding:2px 8px;background:var(--surface-container);color:var(--primary);font-weight:600;">${esc(V5_TIER_NAMES[b.tier] || '执行员工')}</span>` : '';
  const deptBadge = (isPaired && b.department) ? `<span class="mini-pill" style="padding:2px 8px;border:1px solid var(--amber-border);color:var(--primary);">${esc(b.department)}</span>` : '';
  const attStatus = b.checkin_status || 'never';
  const attTxt = attStatus === 'online' && b.hours_since_checkin !== null
    ? `${b.hours_since_checkin}h前打卡`
    : (V5_ATT_LABELS[attStatus] || '');
  const attHtml = (isPaired && b.key !== 'boss' && b.key !== 'master')
    ? `<span class="mono-xs" style="display:inline-flex;align-items:center;gap:5px;" title="${esc(b.checkin_note || b.last_checkin || '尚未打卡')}"><span class="att-dot ${esc(attStatus)}"></span>${esc(attTxt)}</span>`
    : `<span class="mono-xs" style="color:var(--ink-variant);">${esc(b.latest_date || '')}</span>`;

  const connParts = [];
  if (b.global_public_read || (b.connected_bots || []).includes('*')) {
    connParts.push('全仓公开只读(private_only除外)');
  } else {
    if (b.dept_peer_read && b.department) connParts.push(`同部门(${b.department})互看`);
    if ((b.connected_departments || []).length) connParts.push(`连线部门: ${b.connected_departments.join(' / ')}`);
    if ((b.connected_bots || []).length) connParts.push(`定向队友: ${b.connected_bots.join(' / ')}`);
  }
  const connLine = isPaired
    ? `<div class="mono-xs" style="color:var(--ink-variant);">工作区边界：${esc(connParts.length ? connParts.join(' · ') : '本人专属子仓 + _public 只读')}</div>`
    : '';
  const tkBtn = (isPaired && (b.open_tickets > 0 || b.review_tickets > 0))
    ? `<button type="button" class="pill-btn pill-outline" style="padding:6px 11px;font-size:12px;color:var(--cinnabar);border-color:rgba(200,62,43,0.4);" data-action="view-bot-tasks" data-agent="${esc(b.agent)}">工单 ${b.open_tickets}${b.review_tickets ? ' / 验' + b.review_tickets : ''}</button>`
    : '';

  const isGuest = app.authRole === 'qa_guest';
  const moreMenu = (isPaired && !isGuest) ? `
    <details style="width:100%;">
      <summary class="mono-xs" style="cursor:pointer;color:var(--ink-variant);padding:2px 0;display:inline-flex;align-items:center;gap:4px;">更多操作 ${SVG_ICO.chev}</summary>
      <div style="display:flex;gap:6px;flex-wrap:wrap;padding-top:8px;">
        ${b.can_revoke ? `<button type="button" class="orca-btn-sm orca-btn-ghost" data-action="rotate-bot-key" data-agent="${esc(b.agent)}">轮换新钥匙</button>` : ''}
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="reset-bot-pair" data-agent="${esc(b.agent)}">重置配对码</button>
        ${b.can_revoke ? `<button type="button" class="orca-btn-sm orca-btn-danger" data-action="revoke-bot" data-agent="${esc(b.agent)}">吊销停用</button>` : ''}
      </div>
    </details>` : '';
  return `
    <article class="bot-card-v5">
      <div style="display:flex;align-items:center;gap:10px;justify-content:space-between;">
        <div style="display:flex;align-items:center;gap:10px;min-width:0;">
          <span class="bot-avatar-v5">${esc(letter)}</span>
          <div style="min-width:0;">
            <div style="font-weight:600;font-size:14.5px;color:var(--ink);display:flex;align-items:center;gap:6px;flex-wrap:wrap;">${esc(b.agent)} ${tierBadge} ${deptBadge}</div>
            <div class="mono-xs" style="color:var(--ink-variant);">${esc(b.role || (isPaired ? '已配对远程员工' : '本地或历史记忆'))}</div>
          </div>
        </div>
        ${attHtml}
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:6px;">${badges}</div>
      ${connLine}
      <div class="mono-xs" style="color:var(--ink-variant);">年轮 ${esc(b.docs)} 文档 · ${esc(b.sessions)} 会话 · ${esc(b.messages)} 原话${isPaired && b.workspace ? ` · 子仓 ${esc(b.workspace.files || 0)} 文件` : ''}</div>
      <div style="display:flex;gap:7px;flex-wrap:wrap;">
        ${isPaired ? `<button type="button" class="orca-btn-sm orca-btn-dark" data-action="open-ws-modal" data-agent="${esc(b.agent)}">${SVG_ICO.folder} 进子仓${b.workspace && b.workspace.files ? ' (' + b.workspace.files + ')' : ''}</button>` : ''}
        <button type="button" class="orca-btn-sm ${isPaired ? 'orca-btn-ghost' : 'orca-btn-dark'}" data-action="view-bot-ring" data-agent="${esc(b.agent)}">看年轮</button>
        ${(isPaired && !isGuest) ? `<button type="button" class="orca-btn-sm orca-btn-ghost" data-action="open-conn-modal" data-agent="${esc(b.agent)}">连接配置</button>` : ''}
        ${(isPaired && !isGuest) ? `<button type="button" class="orca-btn-sm orca-btn-ghost" data-action="edit-bot" data-idx="${idx}">权限与连线</button>` : ''}
        ${tkBtn}
        ${!isGuest ? `<button type="button" class="orca-btn-sm orca-btn-ghost js-owner-only" data-action="export-zip" data-agent="${esc(b.agent)}">导出本仓 ZIP</button>` : ''}
      </div>
      ${moreMenu}
    </article>`;
}

async function loadBotsView() {
  try {
    const d = await api('/api/bots/all');
    const paired = d.paired || [];
    const local = d.local || [];
    window._v5PairedBots = paired;
    document.getElementById('botsPairedCount').textContent = `${paired.length} 个`;
    document.getElementById('botsLocalCount').textContent = `${local.length} 个`;
    document.getElementById('botsPairedGrid').innerHTML = paired.length
      ? paired.map((b, i) => renderBotCardV5(b, i, true)).join('')
      : `<div class="mono-xs" style="color:var(--ink-variant);">暂未接入远程员工，点右上角「+ 新增员工 Bot」开始。</div>`;
    document.getElementById('botsLocalGrid').innerHTML = local.length
      ? local.map((b, i) => renderBotCardV5(b, i, false)).join('')
      : `<div class="mono-xs" style="color:var(--ink-variant);">暂无本地或历史来源记录。</div>`;
    await Promise.all([loadEcologyView(), loadPrPipelineView()]);
  } catch (e) {
    toast(`加载员工工位失败：${e.message}`);
  }
}

async function loadEcologyView() {
  try {
    const eco = await api('/api/ecology');
    if (!eco || !eco.ok) return;
    const charter = eco.charter || {};
    const pbs = Object.values(eco.playbooks || {});
    const personas = eco.personas || {};
    const merit = eco.merit_ledger || {};
    const openProps = eco.open_proposals || [];
    const sumEl = document.getElementById('orgEcologySummary');
    if (sumEl) {
      sumEl.textContent = `契约 v${Number(charter.version || 1)} · ${pbs.length} 配方 · ${Object.keys(personas).length} 画像`;
    }
    const soilEl = document.getElementById('orgMemorySoilRow');
    if (soilEl) {
      const themes = ((eco.memory_soil || {}).emergent_user_themes || []).slice(0, 10);
      soilEl.innerHTML = `<span class="mono-xs" style="color:var(--ink-variant);">用户记忆土壤高频脉络：</span>` +
        (themes.length
          ? themes.map(t => `<span class="mini-pill" style="padding:2px 8px;">${esc(t)}</span>`).join('')
          : `<span class="mono-xs" style="color:var(--ink-variant);">等待导入或积累更多跨端对话记忆</span>`);
    }
    const chBox = document.getElementById('orgCharterBox');
    if (chBox) {
      const items = []
        .concat((charter.circles || []).map(x => `[小组] ${x.title}：${x.rule}`))
        .concat((charter.review_pairs || []).map(x => `[互审] ${x.title}：${x.rule}`))
        .concat((charter.domain_stewards || []).map(x => `[主责] ${x.title}：${x.rule}`))
        .concat((charter.norms || []).map(x => `[规范] ${x.title}：${x.rule}`));
      const propLines = openProps.slice(0, 4).map(p => `<div class="mono-xs" style="color:#92400E;">• 待表决 ${esc(p.id)} (${esc(p.proposed_by)}): ${esc(p.title)} [${(p.votes || []).length}/${p.quorum || 2}票]</div>`);
      chBox.innerHTML = (items.length
        ? items.slice(-6).map(line => `<div style="line-height:1.45;">• ${esc(line)}</div>`).join('')
        : `<div class="mono-xs" style="color:var(--ink-variant);">出厂零预置固定部门；等待成员调 org_propose_or_vote 自主提案表决生成专属契约。</div>`) + propLines.join('');
    }
    const pbBox = document.getElementById('orgPlaybooksBox');
    if (pbBox) {
      pbBox.innerHTML = pbs.map(pb => {
        const tag = pb.builtin ? '内置基元' : `团队自创(${pb.created_by || 'bot'})`;
        return `<div style="display:flex;flex-direction:column;gap:2px;padding-bottom:4px;border-bottom:1px dashed var(--outline-subtle);">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
            <strong>${esc(pb.title)} <code class="mono-xs">${esc(pb.name)}</code></strong>
            <span class="mono-xs" style="color:var(--ink-variant);">${esc(tag)}</span>
          </div>
          <div class="mono-xs" style="color:var(--ink-variant);">${esc(pb.dispatch)} · ${esc(pb.visibility)} · ${esc(pb.handoff)} · ${esc(pb.resolution)}</div>
        </div>`;
      }).join('');
    }
    const perBox = document.getElementById('orgPersonasBox');
    if (perBox) {
      const agents = Array.from(new Set(Object.keys(merit).concat(Object.keys(personas)))).sort();
      perBox.innerHTML = agents.length ? agents.map(ag => {
        const p = personas[ag] || {};
        const m = merit[ag] || {};
        const caps = (p.capabilities || []).slice(0, 4).map(c => `<span class="mini-pill" style="padding:1px 6px;">${esc(c)}</span>`).join(' ');
        return `<div style="border:1px solid var(--outline);border-radius:10px;padding:10px 12px;background:var(--surface);display:flex;flex-direction:column;gap:4px;">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;">
            <strong>${esc(p.agent || m.agent || ag)}</strong>
            <span class="mono-xs" style="color:var(--emerald);">结单 ${Number(m.completed_done || 0)} · 互审 ${Number(m.peer_reviews_verified || 0)}${m.slices_completed ? ' · 切片 ' + m.slices_completed : ''}${m.best_of_n_wins ? ' · 胜出 ' + m.best_of_n_wins : ''}</span>
          </div>
          <div style="font-size:12px;color:var(--ink-variant);line-height:1.45;">${esc(p.persona_summary || '尚未申报自主性格画像（待调 org_update_persona 演化）')}</div>
          ${caps ? `<div style="display:flex;flex-wrap:wrap;gap:4px;">${caps}</div>` : ''}
        </div>`;
      }).join('') : `<div class="mono-xs" style="color:var(--ink-variant);">暂无成员履约与画像数据。</div>`;
    }
  } catch (_) {}
}

async function loadPrPipelineView() {
  try {
    const d = await api('/api/pr/list');
    const mirrored = d.mirrored_projects || [];
    const prs = d.prs || [];
    const sumEl = document.getElementById('prPipelineSummary');
    if (sumEl) sumEl.textContent = `${mirrored.length} 镜像仓 · ${prs.length} PR`;
    const mGrid = document.getElementById('prMirroredGrid');
    if (mGrid) {
      mGrid.innerHTML = mirrored.length
        ? mirrored.map(m => {
            const proj = m.project || '';
            const sha = m.commit ? ` · ${m.commit}` : '';
            const cnt = Number(m.file_count || 0);
            return `<button type="button" class="pill-btn pill-outline" style="padding:6px 11px;font-size:12px;border-radius:10px;display:inline-flex;align-items:center;gap:6px;" data-action="open-public-code" data-project="${esc(proj)}" title="点击打开 _public/代码仓/${esc(proj)} 只读源码（不含 _MANIFEST.json）">
              <strong>${esc(proj)}</strong>
              <span class="mono-xs" style="color:var(--ink-variant);">源码 ${cnt} 文件${esc(sha)}</span>
            </button>`;
          }).join('')
        : `<div class="mono-xs" style="color:var(--ink-variant);">尚未导入代码镜像包，请点击右上角「导入代码镜像包」同步现役项目。</div>`;
    }
    const pList = document.getElementById('prSubmissionList');
    if (pList) {
      pList.innerHTML = prs.length
        ? prs.map(pr => {
            const descTag = pr.has_desc
              ? `<span class="mono-xs" style="color:var(--emerald);border:1px solid rgba(5,150,105,0.28);padding:1px 6px;border-radius:6px;">含 PR_DESC</span>`
              : `<span class="mono-xs" style="color:var(--cinnabar);border:1px solid rgba(185,28,28,0.28);padding:1px 6px;border-radius:6px;">缺 PR_DESC</span>`;
            return `<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding:10px 12px;border:1px solid var(--outline);border-radius:10px;background:var(--surface);">
              <div style="display:flex;flex-direction:column;gap:3px;min-width:0;">
                <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                  <strong>${esc(pr.bot)}</strong>
                  <span class="mono-xs" style="color:var(--ink-variant);">${esc(pr.project)} / ${esc(pr.pr_name)}</span>
                  ${descTag}
                </div>
                <div class="mono-xs" style="color:var(--ink-variant);">${Number(pr.code_file_count ?? pr.file_count ?? 0)} 个改动文件（共 ${Number(pr.file_count || 0)} 文件） · 更新于 ${esc(pr.updated_at || '-')}</div>
              </div>
              <div style="display:flex;gap:6px;flex-wrap:wrap;">
                <button type="button" class="pill-btn pill-outline" style="padding:5px 11px;font-size:12px;" data-action="open-workspace" data-agent="${esc(pr.bot)}">看子仓</button>
                <button type="button" class="pill-btn pill-primary" style="padding:5px 11px;font-size:12px;" data-action="pr-validate" data-bot="${esc(pr.bot)}" data-project="${esc(pr.project)}" data-pr="${esc(pr.pr_name)}">安检 & 看 Diff</button>
              </div>
            </div>`;
          }).join('')
        : `<div class="mono-xs" style="color:var(--ink-variant);">当前暂无伙伴提交的 PR（伙伴写入本人子仓 <code>pr/&lt;项目&gt;/&lt;PR名&gt;/</code> 后将自动出现在此）。</div>`;
    }
  } catch (e) {
    toast(`加载代码镜像与 PR 列表失败：${e.message}`);
  }
}

async function validatePrSubmissionUI(bot, project, prName) {
  const box = document.getElementById('prValidateResult');
  try {
    const res = await api('/api/pr/validate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bot, project, pr_name: prName }),
    });
    if (!box) return;
    box.hidden = false;
    const badge = res.ok
      ? `<span class="mono-xs" style="color:#fff;background:var(--emerald);padding:2px 8px;border-radius:6px;">安检通过 · 0 风险</span>`
      : `<span class="mono-xs" style="color:#fff;background:var(--cinnabar);padding:2px 8px;border-radius:6px;">安检拦截 · ${Number(res.issue_count || 0)} 项问题</span>`;
    const issuesHtml = (res.issues || []).length
      ? `<div style="font-size:12.5px;color:var(--cinnabar);">${(res.issues || []).map(x => `• ${esc(x)}`).join('<br>')}</div>`
      : '';
    const diffs = res.diffs || {};
    const diffKeys = Object.keys(diffs);
    const diffHtml = diffKeys.length
      ? diffKeys.map(k => `<details open style="border:1px solid var(--outline);border-radius:8px;padding:8px 10px;background:var(--bg);"><summary class="mono-xs" style="cursor:pointer;font-weight:600;">${esc(k)}</summary><pre class="mono-xs" style="margin:6px 0 0;white-space:pre-wrap;word-break:break-word;max-height:240px;overflow:auto;">${esc(diffs[k] || '(无差异)')}</pre></details>`).join('')
      : `<div class="mono-xs" style="color:var(--ink-variant);">无可展示差异</div>`;
    box.innerHTML = `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
        <strong>PR 审阅：${esc(bot)} / ${esc(project)} / ${esc(prName)}</strong>
        ${badge}
      </div>
      <button type="button" class="pill-btn pill-outline" style="padding:3px 10px;font-size:11.5px;" data-action="pr-close-result">收起</button>
    </div>
    ${issuesHtml}
    ${diffHtml}`;
    try { box.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); } catch (_) {}
    toast(res.ok ? `PR 安检通过（${(res.changed_files || []).length} 个改动文件）` : `PR 被安全门禁拦截（${res.issue_count} 项）`);
  } catch (e) {
    toast(`PR 安检失败：${e.message}`);
  }
}

document.getElementById('prMirrorFileInput')?.addEventListener('change', async (ev) => {
  const file = ev.target.files && ev.target.files[0];
  if (!file) return;
  try {
    toast(`正在上传代码镜像包「${file.name}」...`);
    const text = await file.text();
    const res = await api('/api/pr/mirror-batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: text,
    });
    if (!res.ok) { toast(`导入失败：${res.error || '未知错误'}`); return; }
    toast(`已同步 ${(res.projects || []).length} 个代码镜像仓（共 ${Number(res.files_written || 0)} 个文件）`);
    await loadPrPipelineView();
  } catch (e) {
    toast(`导入代码镜像包失败：${e.message}`);
  } finally {
    ev.target.value = '';
  }
});

async function loadTasksView() {
  try {
    const d = await api('/api/tasks/dashboard');
    v5TaskData = d;
    const s = d.summary || {};
    updateTasksNavBadge(s.attention_count || 0);
    document.getElementById('kpiNeedsBoss').textContent = String((s.needs_boss || 0) + (s.blocked || 0));
    document.getElementById('kpiReview').textContent = String(s.review || 0);
    document.getElementById('kpiActive').textContent = String((s.in_progress || 0) + (s.open || 0));
    const att = d.attendance || [];
    const pollingAtt = att.filter(a => a.checkin_status !== 'on_demand' && a.checkin_status !== 'exempt');
    const onlineCnt = pollingAtt.filter(a => a.checkin_status === 'online').length;
    document.getElementById('kpiAttendance').textContent = `${onlineCnt}/${pollingAtt.length || att.length}`;
    document.getElementById('kpiAttSub').textContent = (s.overdue_bots || 0) > 0
      ? `${s.overdue_bots} 名员工超时或异常`
      : '全员考勤正常 / 待首次打卡';

    const strip = document.getElementById('taskAttendanceStrip');
    strip.innerHTML = att.length ? att.map(a => {
      const selCls = taskFilter.bot === a.agent ? ' active' : '';
      const sub = a.checkin_status === 'online' && a.hours_since_checkin !== null
        ? `${a.hours_since_checkin}h前`
        : (V5_ATT_LABELS[a.checkin_status] || '');
      const deptTag = a.department ? ` · ${esc(a.department)}` : '';
      const tkTag = a.open_tickets > 0 ? ` · 待办${a.open_tickets}` : '';
      return `<button type="button" class="task-att-pill${selCls}" data-action="task-filter-bot" data-agent="${esc(a.agent)}" title="${esc(a.checkin_note || a.last_checkin || '尚未打卡')}">
        <span class="att-dot ${esc(a.checkin_status || 'never')}"></span>
        <strong>${esc(a.agent)}</strong>
        <span class="mono-xs" style="color:var(--ink-variant);">${esc(sub)}${deptTag}${tkTag}</span>
      </button>`;
    }).join('') : `<span class="mono-xs" style="color:var(--ink-variant);">暂无在岗远程员工</span>`;

    const deptSel = document.getElementById('taskFilterDept');
    const prevDept = taskFilter.dept;
    deptSel.innerHTML = `<option value="">全部部门</option>` + (d.departments || []).map(dp => `<option value="${esc(dp)}">${esc(dp)}</option>`).join('');
    deptSel.value = prevDept;

    const botSel = document.getElementById('taskFilterBot');
    const prevBot = taskFilter.bot;
    botSel.innerHTML = `<option value="">全部员工</option>` + (d.bots || []).map(bn => `<option value="${esc(bn)}">${esc(bn)}</option>`).join('');
    botSel.value = prevBot;

    renderTaskSchedules(d.schedules || []);
    renderTaskTickets();
  } catch (e) {
    toast(`加载任务大厅失败：${e.message}`);
  }
}

function renderTaskSchedules(scheds) {
  const el = document.getElementById('taskScheduleList');
  if (!el) return;
  if (!scheds.length) {
    el.innerHTML = `<span class="mono-xs" style="color:var(--ink-variant);">暂无周期规则。点右上角「+ 新建周期规则」，即可让母仓每天/每周自动给员工投放例行工单。</span>`;
    return;
  }
  const cadLabel = (s) => {
    if (s.cadence === 'weekly') return `每周(${(s.weekdays || []).join(',')}) ${s.run_time || '09:00'}`;
    if (s.cadence === 'interval_hours') return `每 ${s.interval_hours || 24} 小时`;
    return `每天 ${s.run_time || '09:00'}`;
  };
  el.innerHTML = scheds.map(s => `
    <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;padding:10px 12px;border-radius:12px;border:1px solid var(--outline-subtle);background:var(--surface-card);">
      <div style="display:flex;flex-direction:column;gap:3px;min-width:200px;">
        <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
          <span class="mini-pill" style="${s.enabled ? 'color:var(--emerald);border-color:rgba(46,125,91,0.35);' : 'color:var(--ink-variant);'}">${s.enabled ? '运行中' : '已暂停'}</span>
          <strong style="font-size:13.5px;">${esc(s.name || s.title)}</strong>
          <span class="mono-xs" style="color:var(--primary);">→ ${esc(s.to)}${s.reviewer ? ' · 验:' + esc(s.reviewer) : ''}</span>
        </div>
        <div class="mono-xs" style="color:var(--ink-variant);">${esc(cadLabel(s))} · 已放 ${Number(s.run_count || 0)} 单${s.last_run_at ? ' · 最近 ' + esc(s.last_run_at) : ''}${s.last_skip_reason ? ' · ' + esc(s.last_skip_reason) : ''}</div>
      </div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">
        <button type="button" class="pill-btn pill-primary js-owner-only" style="padding:4px 10px;font-size:11.5px;" data-action="sched-run-now" data-id="${esc(s.id)}">立即放一单</button>
        <button type="button" class="pill-btn pill-outline js-owner-only" style="padding:4px 10px;font-size:11.5px;" data-action="sched-toggle" data-id="${esc(s.id)}" data-enabled="${s.enabled ? '0' : '1'}">${s.enabled ? '暂停' : '启用'}</button>
        <button type="button" class="pill-btn pill-outline js-owner-only" style="padding:4px 10px;font-size:11.5px;color:var(--cinnabar);" data-action="sched-delete" data-id="${esc(s.id)}">删除</button>
      </div>
    </div>`).join('');
}

function openV5SchedModal() {
  const bots = (v5TaskData && v5TaskData.bots) ? v5TaskData.bots : [];
  const opts = bots.map(b => `<option value="${esc(b)}">${esc(b)}</option>`).join('') + `<option value="all">全体员工 (all)</option>`;
  document.getElementById('v5SchTo').innerHTML = opts;
  document.getElementById('v5SchRev').innerHTML = `<option value="">无（老板直接验收）</option>` + bots.map(b => `<option value="${esc(b)}">${esc(b)}</option>`).join('');
  ['v5SchName', 'v5SchTitle', 'v5SchGoal', 'v5SchAcc'].forEach(id => { document.getElementById(id).value = ''; });
  document.getElementById('v5SchCad').value = 'daily';
  document.getElementById('v5SchTime').value = '09:00';
  document.getElementById('v5SchExtra').value = '1,2,3,4,5';
  document.getElementById('v5SchSkipOpen').checked = true;
  document.getElementById('v5SchFeedback').textContent = '';
  document.getElementById('v5SchedModal').hidden = false;
}

async function submitV5SchedModal() {
  const cad = document.getElementById('v5SchCad').value;
  const extra = document.getElementById('v5SchExtra').value.trim();
  const payload = {
    name: document.getElementById('v5SchName').value.trim(),
    to: document.getElementById('v5SchTo').value,
    reviewer: document.getElementById('v5SchRev').value,
    priority: document.getElementById('v5SchPrio').value,
    cadence: cad,
    run_time: document.getElementById('v5SchTime').value.trim() || '09:00',
    weekdays: cad === 'weekly' ? extra : '1,2,3,4,5',
    interval_hours: cad === 'interval_hours' ? Number(extra || 24) : 24,
    title: document.getElementById('v5SchTitle').value.trim(),
    goal: document.getElementById('v5SchGoal').value.trim(),
    acceptance: document.getElementById('v5SchAcc').value.trim(),
    skip_if_open: document.getElementById('v5SchSkipOpen').checked,
    enabled: true,
  };
  const d = await api('/api/tasks/schedules/save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  if (!d.ok) { document.getElementById('v5SchFeedback').textContent = d.error || '保存失败'; return; }
  document.getElementById('v5SchedModal').hidden = true;
  toast(`已启用周期规则「${d.schedule.name}」`);
  await loadTasksView();
}

async function runScheduleNowUI(id) {
  if (!await tmConfirm({
    title: '立即放出一张新工单',
    message: '确定按此周期规则立刻生成一张真实工单并投递到目标员工收件箱吗？',
    note: '目标员工下次巡检或实时总线触发时将会收到并执行该工单。',
    okText: '确认立即放单',
    tone: 'primary',
  })) return;
  const d = await api('/api/tasks/schedules/run-now', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id }) });
  if (!d.ok) { toast(d.error || '放单失败'); return; }
  toast(`已立即放单 ${d.ticket.id} 至「${d.ticket.to}」`);
  await loadTasksView();
}

async function toggleScheduleUI(id, enabled) {
  const d = await api('/api/tasks/schedules/toggle', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id, enabled }) });
  if (d.ok) { toast(enabled ? '周期规则已启用' : '周期规则已暂停'); await loadTasksView(); }
}

async function deleteScheduleUI(id) {
  if (!await tmConfirm({ title: '删除周期放单规则', message: '确认删除该周期放单规则吗？', note: '不影响已经生成的历史工单记录。', okText: '确认删除', tone: 'danger' })) return;
  const d = await api('/api/tasks/schedules/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id }) });
  if (d.ok) { toast('已删除周期规则'); await loadTasksView(); }
}

async function loadCloudSyncView() {
  try {
    const s = await api('/api/cloud_sync/status');
    const urlEl = document.getElementById('csyncUrl');
    const tokEl = document.getElementById('csyncToken');
    const extEl = document.getElementById('csyncIncExt');
    const badge = document.getElementById('csyncStatusBadge');
    const log = document.getElementById('csyncLog');
    if (urlEl) urlEl.value = s.remote_url || '';
    if (tokEl) { tokEl.value = ''; tokEl.placeholder = s.token_masked ? `已保存钥匙 ${s.token_masked}（留空保持不变）` : '粘贴云端员工独立钥匙（tm_...）'; }
    if (extEl) extEl.checked = Boolean(s.include_external);
    if (badge) {
      const verTag = s.local_version ? `v${s.local_version} · ${s.local_edition_label || s.local_edition} · ` : '';
      badge.textContent = s.configured ? `${verTag}推 ${s.synced_count || 0} / 拉 ${s.pulled_count || 0} 场 · 子仓 ${s.pulled_ws_count || 0} 文件` : `${verTag}未配置`;
    }
    if (log && (s.last_sync_at || s.last_pull_at)) {
      const parts = [];
      if (s.last_pull_at) {
        const pr = s.last_pull_result || {};
        parts.push(`最近拉回 ${s.last_pull_at}（新 ${pr.sessions_inserted || 0} 场 / 子仓 ${pr.workspace_files_pulled || 0} 文件）`);
      }
      if (s.last_sync_at) {
        const lr = s.last_result || {};
        parts.push(`最近推送 ${s.last_sync_at}（新 ${lr.inserted || 0} / 更 ${lr.updated || 0}）`);
      }
      log.textContent = parts.join(' ｜ ');
    }
  } catch (_) {}
}

async function saveCloudSyncUI() {
  const payload = {
    remote_url: document.getElementById('csyncUrl').value.trim(),
    token: document.getElementById('csyncToken').value.trim(),
    include_external: document.getElementById('csyncIncExt').checked,
  };
  const d = await api('/api/cloud_sync/config', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  if (!d.ok) { toast(d.error || '保存失败'); return; }
  toast('云端增量同步配置已保存（未自动上传）');
  await loadCloudSyncView();
}

async function testCloudSyncUI() {
  const payload = {
    remote_url: document.getElementById('csyncUrl').value.trim(),
    token: document.getElementById('csyncToken').value.trim(),
  };
  const d = await api('/api/cloud_sync/test', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  const log = document.getElementById('csyncLog');
  if (!d.ok) { if (log) log.textContent = `连接失败：${d.error}`; toast(d.error || '连接失败'); return; }
  if (log) log.textContent = `连接成功：云端版本 v${d.server_version} · ${d.tool_count} 工具 · 当前云端 ${d.remote_sessions} 场记忆`;
  toast('云端母仓连接正常');
}

async function runCloudSyncUI(direction = 'both') {
  const log = document.getElementById('csyncLog');
  const dirLabel = direction === 'pull' ? '从云端增量拉回本地保险柜' : (direction === 'push' ? '本机脱敏推送至云端' : '执行双向加密增量同步');
  if (!await tmConfirm({
    title: '确认云端同步',
    message: `确定立即「${dirLabel}」吗？`,
    note: '全程增量去重且自动脱敏，冲突文件会双份保留，不会覆盖或删除历史记录。',
    okText: '确认同步',
    tone: 'primary',
  })) return;
  if (log) log.textContent = `正在${dirLabel}…`;
  const d = await api('/api/cloud_sync/run', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ direction }) });
  if (!d.ok) { if (log) log.textContent = `同步失败：${d.error}`; toast(d.error || '同步失败'); return; }
  if (direction === 'pull') {
    if (log) log.textContent = `拉回完成（${d.elapsed_sec}s）：新会话 ${d.sessions_inserted} · 更新 ${d.sessions_updated} · 拉回子仓 ${d.workspace_files_pulled} 文件${d.workspace_conflicts_preserved ? `（冲突双份保留 ${d.workspace_conflicts_preserved}）` : ''}`;
    toast(`云端拉回完成：${d.sessions_inserted} 场记忆 + ${d.workspace_files_pulled} 个子仓文件`);
  } else if (direction === 'push') {
    if (log) log.textContent = `推送完成（${d.elapsed_sec}s）：新增 ${d.inserted} · 更新 ${d.updated} · 跳过未变 ${d.skipped} · 自动脱敏 ${d.masked_count} 处`;
    toast(`推送完成：新增 ${d.inserted}，更新 ${d.updated}`);
  } else {
    if (log) log.textContent = `双向同步完成（${d.elapsed_sec}s）：拉回 ${d.sessions_pulled || 0} 场 + ${d.workspace_files_pulled || 0} 子仓文件 ｜ 推送新增 ${d.inserted || 0} · 更新 ${d.updated || 0}`;
    toast('双向加密增量同步完成！');
  }
  await loadOverview();
  await loadCloudSyncView();
  await loadAuditView();
}

async function exportEncryptedVaultUI() {
  const pw = (document.getElementById('vaultPassInput')?.value || '').trim();
  const log = document.getElementById('vaultCryptoLog');
  if (pw.length < 8) { toast('请先输入至少 8 位主口令'); return; }
  if (!await tmConfirm({
    title: '导出加密保险箱 (.tmvault)',
    message: '确认使用当前主口令加密打包整库记忆与全部子仓并下载到本地吗？',
    note: '系统不保存您的主口令，忘记口令将无法解密还原；导出动作会写入安全审计记录。',
    okText: '确认加密并下载',
    tone: 'primary',
  })) return;
  if (log) log.textContent = '正在用 PBKDF2 + Encrypt-then-MAC 加密打包整库与子仓…';
  try {
    const resp = await fetch('/api/vault/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ passphrase: pw, include_workspaces: true }),
    });
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({}));
      if (log) log.textContent = `导出失败：${err.error || '导出失败'}`;
      toast(err.error || '加密导出失败');
      return;
    }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `truemem_vault_${new Date().toISOString().slice(0, 10)}.tmvault`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    if (log) log.textContent = `已下载认证加密保险箱（${(blob.size / 1024).toFixed(1)} KB），请牢记您的主口令（系统不保存口令）。`;
    toast('加密 .tmvault 保险箱已导出');
    await loadAuditView();
  } catch (e) {
    if (log) log.textContent = `异常：${e.message}`;
  }
}

document.getElementById('vaultRestoreFile')?.addEventListener('change', async (e) => {
  const f = e.target.files?.[0];
  e.target.value = '';
  if (!f) return;
  const pw = (document.getElementById('vaultPassInput')?.value || '').trim();
  const log = document.getElementById('vaultCryptoLog');
  if (pw.length < 8) { toast('请先在左侧输入加密时使用的主口令（至少 8 位）'); return; }
  if (!await tmConfirm({
    title: '还原加密保险箱 (.tmvault)',
    message: `确认使用当前主口令校验并还原「${f.name}」吗？`,
    note: '还原前系统会自动备份当前数据库，且绝不会改动任何现有 Bot 钥匙或登录密码。',
    okText: '校验并还原',
    tone: 'warn',
  })) return;
  if (log) log.textContent = `正在校验口令与完整性并还原 ${f.name}…`;
  try {
    const resp = await fetch('/api/vault/restore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/octet-stream', 'X-Vault-Passphrase': encodeURIComponent(pw) },
      body: f,
    });
    const res = await resp.json();
    if (!resp.ok || !res.ok) {
      if (log) log.textContent = `还原失败：${res.error || '口令错误或文件损坏'}`;
      toast(res.error || '还原失败');
      return;
    }
    if (log) log.textContent = `还原成功（v${res.version}）：已恢复 ${res.restored_files} 个文件（含 ${res.restored_workspace_files} 个子仓文件），原库已自动备份。`;
    toast('加密保险箱已成功还原！');
    await loadOverview();
    await loadAuditView();
  } catch (err) {
    if (log) log.textContent = `还原异常：${err.message}`;
  }
});

function renderTaskTickets() {
  const listEl = document.getElementById('taskTicketList');
  if (!listEl || !v5TaskData) return;
  document.querySelectorAll('#view-tasks .pebble[data-action="task-filter-state"]').forEach(btn => {
    btn.classList.toggle('active', (btn.dataset.state || 'all') === taskFilter.state);
  });
  document.querySelectorAll('#taskAttendanceStrip .task-att-pill').forEach(pill => {
    pill.classList.toggle('active', pill.dataset.agent === taskFilter.bot);
  });
  const all = v5TaskData.tickets || [];
  const filtered = all.filter(t => {
    const st = String(t.state || 'open');
    if (taskFilter.state === 'needs_boss' && st !== 'needs_boss' && st !== 'blocked') return false;
    if (taskFilter.state === 'review' && st !== 'review') return false;
    if (taskFilter.state === 'active' && st !== 'open' && st !== 'in_progress') return false;
    if (taskFilter.state === 'done' && st !== 'done') return false;
    if (taskFilter.state === 'superseded' && st !== 'superseded') return false;
    if (taskFilter.dept && String(t.department || '') !== taskFilter.dept) return false;
    if (taskFilter.bot && String(t.to || '').toLowerCase() !== taskFilter.bot.toLowerCase() && String(t.reviewer || '').toLowerCase() !== taskFilter.bot.toLowerCase()) return false;
    return true;
  });
  if (!filtered.length) {
    listEl.innerHTML = `<div class="conn-hero-card" style="text-align:center;color:var(--ink-variant);padding:32px;">当前筛选下暂无工单，点右上角「+ 派发新工单」给员工派活。</div>`;
    return;
  }
  const fKey = `${taskFilter.state}|${taskFilter.dept}|${taskFilter.bot}`;
  if (window._v5TaskFilterKey !== fKey) {
    window._v5TaskFilterKey = fKey;
    window._v5TaskLimit = 40;
  }
  const pageLim = Math.max(40, Number(window._v5TaskLimit || 40));
  const visible = filtered.slice(0, pageLim);
  const remain = filtered.length - visible.length;
  const cardsHtml = visible.map(t => {
    const st = String(t.state || 'open');
    const prio = String(t.priority || 'normal');
    const prioBadge = prio !== 'normal' ? `<span class="mini-pill is-cinnabar" style="padding:2px 7px;">${esc(V5_PRIO_CN[prio] || prio)}</span>` : '';
    const deptBadge = t.department ? `<span class="mini-pill" style="padding:2px 7px;">${esc(t.department)}</span>` : '';
    const revBadge = t.reviewer ? `<span class="mini-pill" style="padding:2px 7px;color:#92400E;">验收: ${esc(t.reviewer)}</span>` : '';
    const cb = (t.collab && typeof t.collab === 'object') ? t.collab : null;
    const pbBadge = cb ? `<span class="mini-pill" style="padding:2px 7px;color:var(--secondary);border-color:rgba(43,76,126,0.35);">配方: ${esc(cb.playbook_title || cb.playbook)}</span>` : '';
    const sliceBadge = (cb && Number(cb.slices_total) > 0) ? `<span class="mini-pill" style="padding:2px 7px;color:var(--emerald);">切片 ${Number(cb.slices_done || 0)}/${Number(cb.slices_total)}</span>` : '';
    const stageBadge = (cb && Array.isArray(cb.pipeline_stages) && cb.pipeline_stages.length) ? `<span class="mini-pill" style="padding:2px 7px;">工序 ${Number(cb.current_stage_index || 0) + 1}/${cb.pipeline_stages.length}</span>` : '';
    const blindBadge = (cb && cb.visibility === 'blind_until_submit') ? `<span class="mini-pill is-cinnabar" style="padding:2px 7px;">交卷前盲封</span>` : '';
    const prGateBadge = (t.pr_validation && typeof t.pr_validation === 'object')
      ? `<span class="mini-pill" style="padding:2px 7px;color:${t.pr_validation.ok ? 'var(--emerald)' : 'var(--cinnabar)'};">${t.pr_validation.ok ? 'PR安检通过' : 'PR安检拦截'}</span>`
      : '';
    const refTxt = t.ticket_ref ? ` · ${esc(t.ticket_ref)}` : '';
    const docBtn = t.doc_session_id
      ? `<button type="button" class="pill-btn pill-primary" style="padding:5px 11px;font-size:12px;" data-action="open-verbatim" data-sid="${esc(t.doc_session_id)}" data-ticket-id="${esc(t.id)}" data-return-view="tasks">查看交付报告原文 →</button>`
      : '';
    const receiptHtml = (t.result || t.evidence)
      ? `<div class="task-receipt">${t.result ? `回执：${esc(t.result)}` : ''}${t.evidence ? `\n证据：${esc(t.evidence)}` : ''}</div>`
      : '';
    const hist = Array.isArray(t.history) ? t.history : [];
    const histHtml = hist.length
      ? `<details style="margin-top:2px;"><summary class="mono-xs" style="cursor:pointer;color:var(--ink-variant);">流转记录（${hist.length} 条）</summary><div style="display:flex;flex-direction:column;gap:4px;padding-top:6px;">${hist.slice().reverse().map(h => `<div class="mono-xs" style="color:var(--ink-variant);">${esc(h.ts || '')} · <strong>${esc(h.by || '')}</strong> → [${esc(V5_STATE_CN[h.state] || h.state || '')}] ${esc(h.note || '')}</div>`).join('')}</div></details>`
      : '';
    const isGuest = app.authRole === 'qa_guest';
    let actBtns = '';
    if (!isGuest) {
      if ((st === 'needs_boss' || st === 'blocked') && t.ticket_kind === 'cleanup_proposal') {
        actBtns = `<button type="button" class="pill-btn" style="background:var(--cinnabar);color:#fff;padding:5px 12px;font-size:12px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="approve_cleanup">✓ 老板批准移入回收站（软隐藏可恢复）</button>
                   <button type="button" class="pill-btn pill-outline" style="padding:5px 11px;font-size:12px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="reject_cleanup">✕ 驳回并保留全部数据</button>`;
      } else if (st === 'needs_boss' || st === 'blocked') {
        actBtns = `<button type="button" class="pill-btn pill-primary" style="padding:5px 12px;font-size:12px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="resolve_boss">批示放行</button>
                   <button type="button" class="pill-btn pill-outline" style="padding:5px 11px;font-size:12px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="reassign">改派</button>
                   <button type="button" class="pill-btn pill-outline" style="padding:5px 11px;font-size:12px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="close">直接关闭</button>`;
      } else if (st === 'review') {
        actBtns = `<button type="button" class="pill-btn pill-primary" style="padding:5px 12px;font-size:12px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="approve">✓ 验收通过</button>
                   <button type="button" class="pill-btn pill-outline" style="padding:5px 11px;font-size:12px;color:var(--cinnabar);" data-action="task-act" data-id="${esc(t.id)}" data-tact="reject">↩ 打回重做</button>`;
      } else if (st === 'open' || st === 'in_progress') {
        actBtns = `<button type="button" class="pill-btn pill-outline" style="padding:5px 11px;font-size:12px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="approve">标记完成</button>
                   <button type="button" class="pill-btn pill-outline" style="padding:5px 11px;font-size:12px;" data-action="task-act" data-id="${esc(t.id)}" data-tact="reassign">改派</button>
                   <button type="button" class="pill-btn pill-outline" style="padding:5px 11px;font-size:12px;color:var(--cinnabar);" data-action="task-act" data-id="${esc(t.id)}" data-tact="block">标记阻塞</button>`;
      }
    }
    return `
      <article class="task-card st-${esc(st)}" data-ticket-card="${esc(t.id)}">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
            <span class="st-badge ${esc(st)}">${esc(V5_STATE_CN[st] || st)}</span>
            ${prioBadge}
            <strong style="font-size:15px;color:var(--ink);">${esc(t.title)}</strong>
          </div>
          <span class="mono-xs" style="color:var(--ink-variant);">${esc(t.id)}${refTxt} · 更新 ${esc(t.updated_at || t.created_at || '')}</span>
        </div>
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
          <span class="mono-xs" style="color:var(--primary);font-weight:600;">指派：${esc(t.to)}</span>
          <span class="mono-xs" style="color:var(--ink-variant);">发起：${esc(t.created_by || 'boss')}</span>
          ${deptBadge}${revBadge}${pbBadge}${sliceBadge}${stageBadge}${blindBadge}${prGateBadge}
        </div>
        ${t.status_text ? `<div style="font-size:13px;color:var(--ink-variant);line-height:1.55;">现状：${esc(t.status_text)}</div>` : ''}
        <div style="font-size:13.5px;color:var(--ink);line-height:1.55;"><strong>目标：</strong>${esc(t.goal)}</div>
        <div style="font-size:13px;color:var(--ink-variant);line-height:1.55;"><strong>验收：</strong>${esc(t.acceptance)}</div>
        ${receiptHtml}
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;padding-top:2px;">
          ${docBtn}${actBtns}
        </div>
        ${histHtml}
      </article>`;
  }).join('');
  const moreHtml = remain > 0
    ? `<div style="text-align:center;padding:12px 0;"><button type="button" class="pill-btn pill-outline" style="padding:7px 18px;font-size:12.5px;" onclick="window._v5TaskLimit=(Number(window._v5TaskLimit||40)+40);renderTaskTickets();">加载更多工单（已显示 ${visible.length} / 共 ${filtered.length} 条，剩余 ${remain} 条）</button></div>`
    : '';
  listEl.innerHTML = cardsHtml + moreHtml;
}

function openV5TaskModal() {
  const bots = (v5TaskData && v5TaskData.bots) ? v5TaskData.bots : [];
  const toSel = document.getElementById('v5TkTo');
  const revSel = document.getElementById('v5TkReviewer');
  const opts = bots.map(b => `<option value="${esc(b)}">${esc(b)}</option>`).join('') + `<option value="all">全体员工 (all)</option>`;
  toSel.innerHTML = opts;
  revSel.innerHTML = `<option value="">无（老板直接验收）</option>` + bots.map(b => `<option value="${esc(b)}">${esc(b)}</option>`).join('');
  ['v5TkRef', 'v5TkTitle', 'v5TkStatus', 'v5TkGoal', 'v5TkAcc'].forEach(id => { document.getElementById(id).value = ''; });
  document.getElementById('v5TkPrio').value = 'normal';
  document.getElementById('v5TkFeedback').textContent = '';
  document.getElementById('v5TaskModal').hidden = false;
}

async function submitV5TaskModal() {
  const payload = {
    to: document.getElementById('v5TkTo').value,
    reviewer: document.getElementById('v5TkReviewer').value,
    priority: document.getElementById('v5TkPrio').value,
    ticket_ref: document.getElementById('v5TkRef').value.trim(),
    title: document.getElementById('v5TkTitle').value.trim(),
    status_text: document.getElementById('v5TkStatus').value.trim(),
    goal: document.getElementById('v5TkGoal').value.trim(),
    acceptance: document.getElementById('v5TkAcc').value.trim(),
  };
  const d = await api('/api/tasks/create', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  if (!d.ok) {
    document.getElementById('v5TkFeedback').textContent = d.error || '发布失败';
    return;
  }
  document.getElementById('v5TaskModal').hidden = true;
  toast(`已派发工单 ${d.ticket.id} 至「${d.ticket.to}」收件箱`);
  await loadTasksView();
}

async function handleTaskAction(id, tact) {
  let note = '';
  let newTo = '';
  if (tact === 'reject') {
    const r = await tmPrompt({
      title: `打回工单 ${id} 重做`,
      label: '打回意见（可选，留空使用默认提示）',
      placeholder: '请说明需要修改或补充的具体点…',
      multiline: true,
      okText: '确认打回',
      tone: 'warn',
    });
    if (r === null) return;
    note = r;
  } else if (tact === 'resolve_boss') {
    const r = await tmPrompt({
      title: `老板批示放行 ${id}`,
      label: '批示意见',
      defaultValue: '已批准，按目标推进',
      multiline: true,
      okText: '批准放行',
      tone: 'primary',
    });
    if (r === null) return;
    note = r;
  } else if (tact === 'approve') {
    if (!await tmConfirm({
      title: `确认验收/完成工单 ${id}`,
      message: `确定将工单 ${id} 标记为已完成归档吗？`,
      note: '完成后该单将移出待办列表，历史交付记录与文档永久保留。',
      okText: '确认验收通过',
      tone: 'primary',
    })) return;
  } else if (tact === 'close') {
    if (!await tmConfirm({
      title: `直接关闭工单 ${id}`,
      message: `确定直接关闭工单 ${id} 吗？`,
      note: '关闭后该工单不再继续执行，历史流转记录永久保留。',
      okText: '确认关闭',
      tone: 'warn',
    })) return;
  } else if (tact === 'block') {
    if (!await tmConfirm({
      title: `标记工单 ${id} 为阻塞`,
      message: `确定将工单 ${id} 标记为阻塞并移入待拍板队列吗？`,
      okText: '确认标记阻塞',
      tone: 'warn',
    })) return;
  } else if (tact === 'reject_cleanup') {
    if (!await tmConfirm({
      title: `驳回清理提议 ${id}`,
      message: `确定驳回清理提议 ${id} 并保留全部原始数据吗？`,
      note: '所有记录将保持原状，不做任何隐藏。',
      okText: '确认驳回并保留',
      tone: 'primary',
    })) return;
  } else if (tact === 'approve_cleanup') {
    if (!await tmConfirm({
      title: '批准移入回收站（软隐藏）',
      message: `确认批准清理审批单 ${id}，将提议清单移入回收站吗？`,
      note: '仅做软隐藏（source_bucket = trash），数据库原文 100% 永久保留，随时可恢复。',
      okText: '老板批准软隐藏',
      tone: 'warn',
    })) return;
  } else if (tact === 'reassign') {
    const bots = (v5TaskData && v5TaskData.bots && v5TaskData.bots.length)
      ? v5TaskData.bots
      : (window._v5PairedBots || []).map(x => x.agent);
    const r = await tmPrompt({
      title: `改派工单 ${id}`,
      label: '选择接手员工',
      selectOptions: bots.length ? bots : undefined,
      placeholder: '输入员工代号（如 agent-alpha）',
      required: true,
      requiredMsg: '请选择要改派的员工',
      okText: '确认改派',
    });
    if (r === null || !r.trim()) return;
    newTo = r.trim();
  }
  const d = await api('/api/tasks/action', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ id, action: tact, note, to: newTo }),
  });
  if (!d.ok) { toast(`操作失败：${d.error || '未知错误'}`); return; }
  toast(d.qa_sandbox ? `[QA 演练沙箱 · 零污染] 工单 ${id} 操作链路已验证` : `工单 ${id} 已更新`);
  const fromVerbatim = app.view === 'verbatim';
  if (fromVerbatim) {
    await returnFromVerbatim({ refresh: !d.qa_sandbox });
  } else if (!d.qa_sandbox) {
    await loadTasksView();
  }
}

document.getElementById('taskFilterDept')?.addEventListener('change', (e) => {
  taskFilter.dept = e.target.value || '';
  renderTaskTickets();
});
document.getElementById('taskFilterBot')?.addEventListener('change', (e) => {
  taskFilter.bot = e.target.value || '';
  renderTaskTickets();
});

async function triggerExportZip(agent) {
  const label = agent || '全部数据';
  const fname = `truemem_${agent || 'all'}.zip`;
  if (!await tmConfirm({
    title: agent ? `打包导出「${agent}」记忆与子仓 (ZIP)` : '全部打包带走 (ZIP)',
    message: agent
      ? `确认将「${agent}」的全部对话记忆与专属子仓打包为 ${fname} 下载到本机吗？`
      : `确认将整库全部记忆与文档打包为 ${fname}（开放 Markdown + SHA-256 清单）下载到本机吗？`,
    note: '确认后浏览器将弹出保存位置选择框；本次导出会自动记入「安全审计记录」，不修改服务器任何数据。',
    okText: '确认并下载 ZIP',
    tone: 'primary',
  })) return;
  toast(`正在打包导出「${label}」...`);
  try {
    const q = agent ? `?agent=${encodeURIComponent(agent)}&format=zip` : '?format=zip';
    const resp = await fetch(`/api/export${q}`);
    if (!resp.ok) { toast(`导出失败：HTTP ${resp.status}`); return; }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `truemem_${agent || 'all'}.zip`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`已打包下载「${label}」（已写入审计记录）`);
    if (app.view === 'connectors') loadAuditView();
  } catch (e) {
    toast(`导出异常：${e.message}`);
  }
}

async function openWorkspaceModal(botName, folder) {
  window._v5WsState = { bot: botName, folder: folder || '', file: '' };
  document.getElementById('v5WsTitle').textContent = `${botName} · 专属子仓工作区`;
  const bots = (window._v5PairedBots || []).map(x => x.agent).filter(x => x.toLowerCase() !== botName.toLowerCase() && x.toLowerCase() !== 'boss');
  const gSel = document.getElementById('v5WsGrantBot');
  if (gSel) {
    gSel.innerHTML = bots.map(b => `<option value="${esc(b)}">${esc(b)}</option>`).join('') || `<option value="">暂无其他 Bot</option>`;
  }
  document.getElementById('v5WsFileHead').textContent = '← 点左侧文件夹进入，或点文件查看内容 / 表格在线预览';
  document.getElementById('v5WsTableWrap').innerHTML = '';
  const mdEl = document.getElementById('v5WsMdPreview');
  const rawDet = document.getElementById('v5WsRawDetails');
  if (mdEl) { mdEl.innerHTML = ''; mdEl.style.display = 'none'; }
  if (rawDet) { rawDet.style.display = 'none'; rawDet.open = false; }
  document.getElementById('v5WsFileBody').textContent = '';
  document.getElementById('v5WsFileBody').style.display = 'block';
  const eb = document.getElementById('v5WsEditBtns');
  if (eb) eb.style.display = 'none';
  const modalBg = document.getElementById('v5WsModal');
  modalBg.hidden = false;
  const modalBox = modalBg.querySelector('.v5-modal');
  if (modalBox) modalBox.scrollTop = 0;
  const pane = document.getElementById('v5WsPreviewPane');
  if (pane) pane.scrollTop = 0;
  loadBotLiveProfile(botName);
  await loadWorkspaceFolder(folder || '');
}

async function loadBotLiveProfile(botName) {
  const panel = document.getElementById('v5WsBotLivePanel');
  if (!panel) return;
  if (!botName || botName === '_public') { panel.style.display = 'none'; return; }
  try {
    const d = await api(`/api/bot/profile?bot=${encodeURIComponent(botName)}`);
    const p = d && d.profile;
    if (!p) { panel.style.display = 'none'; return; }
    panel.style.display = 'flex';
    document.getElementById('v5BotArchetype').textContent = `${p.daily_stance.archetype} · 主导${p.dominant_element_zh}`;
    document.getElementById('v5BotTodayPillar').textContent = `今日流日 ${p.today_day_pillar.gan_zhi} · 日主 ${p.day_master.stem}${p.day_master.element_zh}(${p.day_master.yin_yang === 'yang' ? '阳' : '阴'})`;
    const bi = document.getElementById('v5BotBirthInput');
    if (bi) bi.value = (p.birth_local_iso || '').slice(0, 16);
    const pr = document.getElementById('v5BotPillarsRow');
    if (pr) {
      const srcTxt = p.birth_source === 'boss_set' ? '老板设定' : '入驻自动匹配';
      pr.innerHTML = `<span class="mini-pill">出厂：${esc((p.birth_local_iso || '').slice(0, 16).replace('T', ' '))}（${srcTxt}）</span>`
        + `<span class="mini-pill">年 ${esc(p.pillars.year.gan_zhi)}</span>`
        + `<span class="mini-pill">月 ${esc(p.pillars.month.gan_zhi)}</span>`
        + `<span class="mini-pill" style="border-color:var(--ink);font-weight:600;">日 ${esc(p.pillars.day.gan_zhi)}</span>`
        + `<span class="mini-pill">时 ${esc(p.pillars.hour.gan_zhi)}</span>`;
    }
    const br = document.getElementById('v5BotBarsRow');
    if (br) {
      const meta = [['wood','木','#2f855a'],['fire','火','#c53030'],['earth','土','#b7791f'],['metal','金','#64748b'],['water','水','#2563eb']];
      br.innerHTML = meta.map(([k, lbl, col]) => {
        const pct = Math.round(((p.live_scores && p.live_scores[k]) || 0) * 100);
        return `<div style="background:#FFF;border:1px solid var(--outline);border-radius:8px;padding:6px 8px;">`
          + `<div style="display:flex;justify-content:space-between;font-size:11.5px;"><strong style="color:${col};">${lbl}</strong><span class="mono-xs">${pct}%</span></div>`
          + `<div style="height:5px;border-radius:99px;background:#ECE9E2;margin-top:4px;overflow:hidden;"><div style="width:${pct}%;height:100%;background:${col};"></div></div></div>`;
      }).join('');
    }
    const sr = document.getElementById('v5BotStanceRow');
    if (sr) {
      sr.innerHTML = `<strong>今日推动倾向：</strong>${esc(p.daily_stance.decision_bias)} <span class="mono-xs">（适配：${esc(p.daily_stance.preferred_tasks)}）</span>`;
    }
  } catch (e) {
    panel.style.display = 'none';
  }
}

async function saveBotBirthTime() {
  const st = window._v5WsState;
  const bi = document.getElementById('v5BotBirthInput');
  if (!st || !st.bot || !bi || !bi.value.trim()) return;
  try {
    const d = await api('/api/bot/birth', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ bot: st.bot, birth_local_iso: bi.value.trim() }),
    });
    if (d && d.ok) {
      toast(`已更新 ${st.bot} 出厂时间并重算实时属性`);
      await loadBotLiveProfile(st.bot);
    } else {
      toast(`更新失败：${(d && d.error) || '未知错误'}`);
    }
  } catch (e) {
    toast(`更新失败：${e.message}`);
  }
}

async function loadWorkspaceFolder(folder) {
  const st = window._v5WsState;
  if (!st || !st.bot) return;
  st.folder = folder || '';
  document.getElementById('v5WsBreadcrumb').textContent = `${st.bot}/${st.folder || ''}`;
  const gfInput = document.getElementById('v5WsGrantFolder');
  if (gfInput && st.folder) gfInput.value = st.folder;
  try {
    const d = await api(`/api/workspace/list?bot=${encodeURIComponent(st.bot)}&folder=${encodeURIComponent(st.folder)}`);
    const upEl = document.getElementById('v5WsUpRow');
    if (st.folder) {
      const parent = st.folder.includes('/') ? st.folder.slice(0, st.folder.lastIndexOf('/')) : '';
      upEl.innerHTML = `<button type="button" class="quiet-btn" style="text-align:left;width:100%;padding:5px 8px;" data-action="ws-enter-dir" data-path="${esc(parent)}">↩ 返回上一级 (${esc(parent || '/')})</button>`;
    } else {
      upEl.innerHTML = '';
    }
    const listEl = document.getElementById('v5WsEntries');
    const ents = d.entries || [];
    listEl.innerHTML = ents.length ? ents.map(e => {
      if (e.kind === 'dir') {
        return `<button type="button" class="quiet-btn" style="text-align:left;width:100%;padding:6px 8px;border-radius:8px;color:var(--ink);font-weight:600;display:flex;align-items:center;gap:6px;" data-action="ws-enter-dir" data-path="${esc(e.path)}">${SVG_ICO.folder}<span>${esc(e.name)}/</span></button>`;
      }
      const icon = e.is_table ? SVG_ICO.table : SVG_ICO.file;
      return `<button type="button" class="quiet-btn" style="text-align:left;width:100%;padding:6px 8px;border-radius:8px;display:flex;justify-content:space-between;align-items:center;gap:6px;" data-action="ws-open-file" data-path="${esc(e.path)}"><span style="display:inline-flex;align-items:center;gap:6px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${icon}<span style="overflow:hidden;text-overflow:ellipsis;">${esc(e.name)}</span></span><span class="mono-xs" style="color:var(--ink-variant);">${Math.max(1, Math.round((e.size || 0) / 1024))}KB</span></button>`;
    }).join('') : `<div class="mono-xs" style="color:var(--ink-variant);padding:12px 6px;">当前目录为空。Bot 调用 workspace_mkdir / workspace_write 写文件后会实时出现在这里。</div>`;

    const gWrap = document.getElementById('v5WsGrantsList');
    const gs = d.grants || [];
    gWrap.innerHTML = gs.length ? gs.map(g =>
      g.source && g.source !== 'explicit_folder_grant'
        ? `<span class="mini-pill" style="display:inline-flex;align-items:center;gap:6px;padding:3px 9px;color:var(--emerald);">${SVG_ICO.folder} ${esc(g.owner)}/${esc(g.folder)} → <strong>${esc(st.bot)}</strong> (${g.mode === 'write' ? '协作写入' : '公开只读'} · ${esc(g.source)})</span>`
        : `<span class="mini-pill" style="display:inline-flex;align-items:center;gap:6px;padding:3px 9px;">${SVG_ICO.folder} ${esc(g.folder)} → <strong>${esc(g.grantee)}</strong> (${g.mode === 'write' ? '协作写入' : '只读'}) <button type="button" class="quiet-btn" style="padding:0 3px;color:var(--cinnabar);" data-action="ws-grant-revoke" data-id="${esc(g.id)}">✕</button></span>`
    ).join('') : `<span class="mono-xs" style="color:var(--ink-variant);">当前子仓未对外显式授权文件夹（独立隔离，仅 _public 公开可读）。</span>`;
  } catch (e) {
    toast(`读取子仓失败：${e.message}`);
  }
}

async function openWorkspaceFileUI(relPath) {
  const st = window._v5WsState;
  if (!st || !st.bot) return;
  try {
    const d = await api(`/api/workspace/read?bot=${encodeURIComponent(st.bot)}&path=${encodeURIComponent(relPath)}`);
    st.file = relPath;
    st.content = d.content || '';
    st.editing = false;
    document.getElementById('v5WsFileHead').textContent = `${st.bot}/${d.path} · ${d.total_chars} 字 · 更新 ${d.updated_at}${d.table_preview ? ` · 已识别表格 (${d.table_preview.total_rows} 行)` : ''}`;
    const eb = document.getElementById('v5WsEditBtns');
    if (eb) eb.style.display = 'inline-flex';
    const ed = document.getElementById('v5WsFileEditor');
    const pre = document.getElementById('v5WsFileBody');
    const mdEl = document.getElementById('v5WsMdPreview');
    const rawDet = document.getElementById('v5WsRawDetails');
    const rawPre = document.getElementById('v5WsRawPre');
    const sb = document.getElementById('v5WsSaveBtn');
    const tb = document.getElementById('v5WsEditToggleBtn');
    const tw = document.getElementById('v5WsTableWrap');
    const pane = document.getElementById('v5WsPreviewPane');
    if (pane) pane.scrollTop = 0;
    if (ed) { ed.style.display = 'none'; ed.value = st.content; }
    if (sb) sb.style.display = 'none';
    if (tb) tb.textContent = '编辑正文';
    const hasTable = Boolean(d.table_preview && d.table_preview.headers && d.table_preview.headers.length);
    const isMd = /\.(md|markdown)$/i.test(String(d.path || relPath || ''));
    st.renderMode = hasTable ? 'table' : (isMd ? 'md' : 'plain');
    if (hasTable) {
      const ths = d.table_preview.headers.map(h => `<th style="border:1px solid var(--outline);padding:6px 8px;background:var(--surface-container);text-align:left;font-size:12px;">${esc(h)}</th>`).join('');
      const trs = (d.table_preview.rows || []).map(r => `<tr>${r.map(c => `<td style="border:1px solid var(--outline-subtle);padding:5px 8px;font-size:12px;vertical-align:top;">${esc(c)}</td>`).join('')}</tr>`).join('');
      tw.innerHTML = `<div class="mono-xs" style="color:var(--emerald);margin-bottom:4px;font-weight:600;display:inline-flex;align-items:center;gap:6px;">${SVG_ICO.table}<span>在线表格预览（共 ${d.table_preview.total_rows} 行）</span></div><table style="width:100%;border-collapse:collapse;background:#fff;"><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`;
      if (mdEl) { mdEl.innerHTML = ''; mdEl.style.display = 'none'; }
      if (pre) { pre.style.display = 'none'; pre.textContent = ''; }
      if (rawDet && rawPre) { rawPre.textContent = st.content; rawDet.open = false; rawDet.style.display = 'block'; }
    } else if (isMd) {
      tw.innerHTML = '';
      if (mdEl) { mdEl.innerHTML = renderSafeMarkdown(st.content); mdEl.style.display = 'block'; }
      if (pre) { pre.style.display = 'none'; pre.textContent = ''; }
      if (rawDet && rawPre) { rawPre.textContent = st.content; rawDet.open = false; rawDet.style.display = 'block'; }
    } else {
      tw.innerHTML = '';
      if (mdEl) { mdEl.innerHTML = ''; mdEl.style.display = 'none'; }
      if (rawDet) { rawDet.style.display = 'none'; rawDet.open = false; }
      if (pre) { pre.style.display = 'block'; pre.textContent = st.content; }
    }
  } catch (e) {
    toast(`读取文件失败：${e.message}`);
  }
}

async function downloadWorkspaceFileUI() {
  const st = window._v5WsState;
  if (!st || !st.bot || !st.file) { toast('请先选择一个文件'); return; }
  const fname = st.file.split('/').pop() || 'file.txt';
  if (!await tmConfirm({
    title: `下载子仓文件「${fname}」`,
    message: `确认从「${st.bot}」专属子仓下载 ${st.file} 到本机吗？`,
    note: '确认后浏览器将弹出保存位置选择框；本次下载仅只读读取，不修改服务器文件。',
    okText: '确认并下载',
    tone: 'primary',
  })) return;
  try {
    const resp = await fetch(`/api/workspace/download?bot=${encodeURIComponent(st.bot)}&path=${encodeURIComponent(st.file)}`);
    if (!resp.ok) { toast(`下载失败：HTTP ${resp.status}`); return; }
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`已下载 ${fname}`);
  } catch (e) {
    toast(`下载异常：${e.message}`);
  }
}

function toggleWorkspaceEditUI() {
  const st = window._v5WsState;
  if (!st || !st.file) return;
  st.editing = !st.editing;
  const ed = document.getElementById('v5WsFileEditor');
  const pre = document.getElementById('v5WsFileBody');
  const mdEl = document.getElementById('v5WsMdPreview');
  const rawDet = document.getElementById('v5WsRawDetails');
  const sb = document.getElementById('v5WsSaveBtn');
  const tb = document.getElementById('v5WsEditToggleBtn');
  if (st.editing) {
    if (ed) { ed.value = st.content || ''; ed.style.display = 'block'; ed.focus(); }
    if (pre) pre.style.display = 'none';
    if (mdEl) mdEl.style.display = 'none';
    if (rawDet) rawDet.style.display = 'none';
    if (sb) sb.style.display = 'inline-flex';
    if (tb) tb.textContent = '取消编辑';
  } else {
    if (ed) ed.style.display = 'none';
    if (st.renderMode === 'md') {
      if (mdEl) mdEl.style.display = 'block';
      if (rawDet) rawDet.style.display = 'block';
    } else if (st.renderMode === 'table') {
      if (rawDet) rawDet.style.display = 'block';
    } else if (pre) {
      pre.style.display = 'block';
    }
    if (sb) sb.style.display = 'none';
    if (tb) tb.textContent = '编辑正文';
  }
}

async function saveWorkspaceEditUI() {
  const st = window._v5WsState;
  if (!st || !st.bot || !st.file) return;
  const content = document.getElementById('v5WsFileEditor')?.value ?? '';
  const d = await api('/api/workspace/write', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ bot: st.bot, path: st.file, content }),
  });
  if (!d.ok) { toast(d.error || '保存失败'); return; }
  toast(`已保存 ${st.bot}/${d.path}`);
  await openWorkspaceFileUI(st.file);
}

async function createWorkspaceFolderUI() {
  const st = window._v5WsState;
  if (!st || !st.bot) return;
  const sub = await tmPrompt({
    title: `在「${st.bot}」子仓新建文件夹`,
    label: '项目文件夹名称',
    placeholder: '如：节点调查 / 算力池 / 素材',
    required: true,
    requiredMsg: '请输入文件夹名称',
    okText: '立即创建',
  });
  if (!sub || !sub.trim()) return;
  const full = st.folder ? `${st.folder}/${sub.trim()}` : sub.trim();
  const d = await api('/api/workspace/mkdir', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ bot: st.bot, folder: full }) });
  if (!d.ok) { toast(d.error || '新建失败'); return; }
  toast(`已新建文件夹 ${st.bot}/${d.folder}`);
  await loadWorkspaceFolder(st.folder);
  await loadBotsView();
}

async function createWorkspaceFileUI() {
  const st = window._v5WsState;
  if (!st || !st.bot) return;
  const res = await openTmDialog({
    title: `在「${st.bot}/${st.folder || ''}」新建文件`,
    okText: '保存文件',
    fields: [
      { key: 'name', label: '文件名 *', placeholder: '如：备注.md 或 清单.csv', required: true, requiredMsg: '请输入文件名' },
      { key: 'content', label: '文件内容（可选，可稍后在线编辑或由 Bot 补充）', type: 'textarea', rows: 5, placeholder: '输入 Markdown、表格 CSV 或纯文本内容…' },
    ],
  });
  if (!res || !res.name.trim()) return;
  const full = st.folder ? `${st.folder}/${res.name.trim()}` : res.name.trim();
  const d = await api('/api/workspace/write', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ bot: st.bot, path: full, content: res.content || '' }) });
  if (!d.ok) { toast(d.error || '写入失败'); return; }
  toast(`已保存 ${st.bot}/${d.path}`);
  await loadWorkspaceFolder(st.folder);
  await openWorkspaceFileUI(d.path);
  await loadBotsView();
}

async function addWorkspaceGrantUI() {
  const st = window._v5WsState;
  if (!st || !st.bot) return;
  const folder = (document.getElementById('v5WsGrantFolder')?.value || '').trim();
  const grantee = (document.getElementById('v5WsGrantBot')?.value || '').trim();
  const mode = document.getElementById('v5WsGrantMode')?.value || 'read';
  if (!folder || !grantee) { toast('请填文件夹名并选择要授权的 Bot'); return; }
  const d = await api('/api/workspace/grants/save', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ owner: st.bot, folder, grantee, mode }) });
  if (!d.ok) { toast(d.error || '授权失败'); return; }
  toast(`已授权「${grantee}」${mode === 'write' ? '协作写入' : '只读查看'} ${st.bot}/${folder}`);
  await loadWorkspaceFolder(st.folder);
}

async function revokeWorkspaceGrantUI(gid) {
  const st = window._v5WsState;
  if (!await tmConfirm({
    title: '撤销文件夹定向授权',
    message: '确认立即撤销该文件夹的跨工位访问授权吗？',
    note: '撤销后对方将无法再读取或写入该目录，已有文件不会被删除。',
    okText: '确认撤销授权',
    tone: 'warn',
  })) return;
  const d = await api('/api/workspace/grants/revoke', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: gid }) });
  if (d.ok) { toast('已撤销文件夹授权'); if (st) await loadWorkspaceFolder(st.folder); }
}

async function triggerWorkspaceIngestUI(botName) {
  const ok = await tmConfirm({
    title: botName ? `汇入「${botName}」子仓 → 光阴年轮` : '汇入全部 Bot 子仓 → 光阴年轮',
    message: botName
      ? `确定扫描「${botName}」专属子仓中的新增/变动文档，按文件真实日期汇入光阴年轮吗？`
      : '确定扫描全部 Bot 专属子仓中的新增/变动文档，按真实日期汇入光阴年轮并刷新每日简报吗？',
    note: '自动去重增量汇入，未变动文件会自动跳过；汇入动作将记入安全审计记录。',
    okText: '立即汇入年轮',
    tone: 'primary',
  });
  if (!ok) return;
  toast(botName ? `正在扫描「${botName}」子仓并汇入历史年轮…` : '正在扫描全部 Bot 子仓并汇入历史年轮…');
  try {
    const d = await api('/api/workspace/ingest', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ bot: botName || '', force: false }) });
    if (!d.ok) { toast(d.error || '汇入失败'); return; }
    toast(`汇入完成（${d.elapsed_sec}s）：新增 ${d.ingested} · 更新 ${d.updated} · 未变动跳过 ${d.skipped} · 简报已刷新至 ${d.brief_date}`, 4500);
    await loadOverview();
    if (app.view === 'rings') await loadRingsView(true);
    if (app.view === 'bots') await loadBotsView();
  } catch (e) {
    toast(`汇入异常：${e.message}`);
  }
}

async function openConnConfigModal(agentName, freshToken = '') {
  try {
    const r = await api('/api/bots/connection', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: agentName, reveal: false }),
    });
    if (!r.ok) { toast(r.error || '读取连接配置失败'); return; }
    const mcpUrl = `${window.location.origin}/mcp`;
    window._v5ConnState = {
      agent: r.agent,
      role: r.role || '',
      dept: r.department || '',
      tier: r.tier || 'executor',
      chkHrs: Number(r.expected_checkin_hours || 24),
      pairCode: r.pair_code || '',
      mcpUrl,
      tokenMasked: r.token_masked || '****',
      tokenPlain: freshToken || '',
      revealed: false,
      canRotate: Boolean(r.can_rotate),
    };
    renderConnConfigModal();
    document.getElementById('v5ConnModal').hidden = false;
  } catch (e) {
    toast(`打开连接配置失败：${e.message}`);
  }
}

async function ensureConnPlainToken() {
  const st = window._v5ConnState;
  if (!st) return '';
  if (st.tokenPlain) return st.tokenPlain;
  const r = await api('/api/bots/connection', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: st.agent, reveal: true }),
  });
  if (!r.ok || !r.token) { toast(r.error || '无法读取当前钥匙'); return ''; }
  st.tokenPlain = r.token;
  return st.tokenPlain;
}

async function toggleConnReveal() {
  const st = window._v5ConnState;
  if (!st) return;
  if (!st.revealed) {
    const tok = await ensureConnPlainToken();
    if (!tok) return;
    st.revealed = true;
  } else {
    st.revealed = false;
  }
  renderConnConfigModal();
}

async function copyConnArtifact(kind, okMsg) {
  const st = window._v5ConnState;
  if (!st) return;
  if (kind === 'mcp_name') {
    await copyToClipboard('truemem', okMsg || '已复制 MCP 名称（truemem）');
    return;
  }
  if (kind === 'header_name') {
    await copyToClipboard('Authorization', okMsg || '已复制 Header 名称（Authorization）');
    return;
  }
  if (kind === 'url') {
    await copyToClipboard(st.mcpUrl, okMsg || '已复制 MCP 地址');
    return;
  }
  if (kind === 'cron') {
    await copyToClipboard(buildOnboardingPrompt(st.agent, st.dept, st.tier, st.role, st.chkHrs), okMsg || '已复制首次报到令（不含钥匙）');
    return;
  }
  const tok = await ensureConnPlainToken();
  if (!tok) return;
  if (kind === 'tok') {
    await copyToClipboard(tok, okMsg || '已复制当前有效钥匙（不含 Bearer）');
  } else if (kind === 'header_val') {
    await copyToClipboard(`Bearer ${tok}`, okMsg || '已复制 Header 值（Bearer + 钥匙）');
  } else if (kind === 'json') {
    const jsonCfg = JSON.stringify({ mcpServers: { truemem: { url: st.mcpUrl, headers: { Authorization: `Bearer ${tok}` } } } }, null, 2);
    await copyToClipboard(jsonCfg, okMsg || '已复制 MCP JSON 配置');
  } else if (kind === 'auto') {
    const prompt = buildSelfConnectPrompt(st.agent, st.mcpUrl, tok, st.dept, st.tier, st.pairCode, st.role, st.chkHrs);
    await copyToClipboard(prompt, okMsg || '已复制新员工入职报到令（含身份 + 接入参数 + 5步清单），直接发给新 Bot 即可');
  }
}

async function beamConnToPhone() {
  const st = window._v5ConnState;
  if (!st || !st.agent) return;
  if (!await tmConfirm({
    title: `生成「${st.agent}」手机扫码密传`,
    message: `确定在当前屏幕上生成「${st.agent}」的一次性 6 位取件码与离线二维码吗？`,
    note: '取件内容包含当前有效 Bearer 钥匙，仅存服务器内存 10 分钟、扫码复制后自动销毁，请确认周围无他人录屏。',
    okText: '确认生成二维码',
    tone: 'warn',
  })) return;
  const box = document.getElementById('v5ConnBeamBox');
  if (box) { box.hidden = false; box.innerHTML = `<div class="mono-xs" style="color:var(--ink-variant);">正在生成离线取件二维码…</div>`; }
  const r = await api('/api/bots/beam-phone', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: st.agent, origin: window.location.origin }),
  });
  if (!r.ok) {
    toast(r.error || '生成手机密传失败');
    if (box) box.innerHTML = `<div class="mono-xs" style="color:var(--cinnabar);">${esc(r.error || '生成失败')}</div>`;
    return;
  }
  if (box) {
    box.hidden = false;
    box.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
        <span style="font-size:12.5px;font-weight:600;color:#18181B;">扫码或输入 6 位取件码</span>
        <span class="mono-xs" style="color:#71717A;">10 分钟内有效 · 阅后即焚</span>
      </div>
      <div style="font-family:var(--font-mono);font-size:24px;font-weight:700;letter-spacing:6px;color:#18181B;text-align:center;padding:4px 0;">${esc(r.code)}</div>
      <div style="display:flex;justify-content:center;background:#FFFFFF;padding:12px;border-radius:10px;border:1px solid #E4E4E7;">${r.qr_svg || ''}</div>
      <div class="mono-xs" style="color:#71717A;text-align:center;word-break:break-all;">${esc(r.url)}</div>`;
  }
  toast(`已生成「${st.agent}」取件码：${r.code}`);
}

function renderConnConfigModal() {
  const st = window._v5ConnState;
  if (!st) return;
  document.getElementById('v5ConnTitle').textContent = `连接配置 · ${st.agent}`;
  const tokDisp = st.revealed && st.tokenPlain ? st.tokenPlain : st.tokenMasked;
  const jsonDisp = JSON.stringify(
    { mcpServers: { truemem: { url: st.mcpUrl, headers: { Authorization: `Bearer ${tokDisp}` } } } },
    null,
    2
  );
  const rotateZone = st.canRotate
    ? `<div style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding-top:6px;">
         <span class="mono-xs" style="color:#71717A;">钥匙泄露或需停用旧设备</span>
         <button type="button" class="orca-btn-sm orca-btn-danger" data-action="rotate-bot-key" data-agent="${esc(st.agent)}">轮换新钥匙</button>
       </div>`
    : '';
  document.getElementById('v5ConnBody').innerHTML = `
    <div class="orca-group">
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.terminal}</span>
          <div>
            <div class="orca-row-title">新员工首次报到令（含接入参数）</div>
            <div class="orca-row-sub">直接发给刚开通的空白 Muse / 任意 AI：认领身份 + 挂 MCP + 5步报到 + 自动建定时任务</div>
          </div>
        </div>
        <button type="button" class="orca-btn-sm orca-btn-dark" data-action="conn-copy" data-kind="auto" data-msg="已复制新员工首次报到令（含接入参数）">复制报到令</button>
      </div>
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.file}</span>
          <div>
            <div class="orca-row-title">纯身份任命与报到清单（不含钥匙）</div>
            <div class="orca-row-sub">适合已手动配好 MCP 的新 Bot，发完立刻按最高标准打卡、建档并定时领单</div>
          </div>
        </div>
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="conn-copy" data-kind="cron" data-msg="已复制身份任命与首次报到清单">复制清单</button>
      </div>
      <div class="orca-row" style="flex-direction:column;align-items:stretch;gap:10px;">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;">
          <div class="orca-row-main">
            <span class="orca-ico">${SVG_ICO.phone}</span>
            <div>
              <div class="orca-row-title">传到手机</div>
              <div class="orca-row-sub">生成一次性 6 位取件码与离线二维码，不留底</div>
            </div>
          </div>
          <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="conn-beam-phone">扫码传手机</button>
        </div>
        <div id="v5ConnBeamBox" hidden style="display:flex;flex-direction:column;gap:8px;padding:12px;background:#FAFAFA;border:1px solid #E4E4E7;border-radius:10px;"></div>
      </div>
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.link}</span>
          <div style="min-width:0;">
            <div class="orca-row-title">MCP 名称（表单客户端展示名）</div>
            <div class="orca-row-sub" style="font-family:var(--font-mono);">truemem</div>
          </div>
        </div>
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="conn-copy" data-kind="mcp_name" data-msg="已复制 MCP 名称（truemem）">复制</button>
      </div>
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.link}</span>
          <div style="min-width:0;">
            <div class="orca-row-title">MCP 地址</div>
            <div class="orca-row-sub" style="font-family:var(--font-mono);">${esc(st.mcpUrl)}</div>
          </div>
        </div>
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="conn-copy" data-kind="url" data-msg="已复制 MCP 地址">复制</button>
      </div>
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.key}</span>
          <div style="min-width:0;">
            <div class="orca-row-title">Header 名称（Cue 等表单客户端专用）</div>
            <div class="orca-row-sub" style="font-family:var(--font-mono);">Authorization</div>
          </div>
        </div>
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="conn-copy" data-kind="header_name" data-msg="已复制 Header 名称（Authorization）">复制</button>
      </div>
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.key}</span>
          <div style="min-width:0;">
            <div class="orca-row-title">Header 值（含 Bearer 前缀）</div>
            <div class="orca-row-sub" style="font-family:var(--font-mono);">Bearer ${esc(tokDisp)}</div>
          </div>
        </div>
        <div style="display:flex;gap:6px;flex:none;">
          <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="conn-toggle-reveal">${st.revealed ? '隐藏' : '显示'}</button>
          <button type="button" class="orca-btn-sm orca-btn-dark" data-action="conn-copy" data-kind="header_val" data-msg="已复制 Header 值（Bearer + 钥匙）">复制 Bearer</button>
          <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="conn-copy" data-kind="tok" data-msg="已复制纯 Token">仅钥匙</button>
        </div>
      </div>
    </div>
    <details class="orca-group" style="padding:10px 14px;">
      <summary class="mono-xs" style="cursor:pointer;color:#52525B;display:flex;align-items:center;justify-content:space-between;">
        <span>高级配置（JSON / 话术${st.pairCode ? ' / 配对码 ' + esc(st.pairCode) : ''}）</span>
        ${SVG_ICO.chev}
      </summary>
      <div class="orca-code" style="margin-top:8px;">${esc(jsonDisp)}</div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;">
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="conn-copy" data-kind="json" data-msg="已复制完整 MCP JSON">复制 JSON</button>
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="conn-copy" data-kind="cron" data-msg="已复制上岗话术">复制话术</button>
      </div>
    </details>
    ${rotateZone}`;
}

function openV5BotModal(bot) {
  v5EditingBot = bot ? bot.agent : '';
  document.getElementById('v5BotResult').innerHTML = '';
  const nameEl = document.getElementById('v5BotName');
  nameEl.disabled = !!bot;
  nameEl.value = bot ? bot.agent : '';
  document.getElementById('v5BotRole').value = bot ? (bot.role || '') : '';
  document.getElementById('v5BotDept').value = bot ? (bot.department || '') : '';
  document.getElementById('v5BotTier').value = bot ? (['reviewer', 'coordinator'].includes(bot.tier) ? bot.tier : 'executor') : 'executor';
  document.getElementById('v5BotType').value = bot ? (bot.device_type || 'mcp_remote') : 'mcp_remote';
  document.getElementById('v5BotChkHrs').value = bot ? String(bot.expected_checkin_hours ?? 24) : '24';
  const sc = bot ? (bot.scopes || []) : ['memory:read', 'memory:write', 'ticket:access'];
  document.getElementById('v5ScRead').checked = sc.includes('memory:read');
  document.getElementById('v5ScWrite').checked = sc.includes('memory:write');
  document.getElementById('v5ScTicket').checked = sc.includes('ticket:access');
  document.getElementById('v5ScRelay').checked = sc.includes('relay:access');
  document.getElementById('v5BotDeptPeer').checked = bot ? Boolean(bot.dept_peer_read) : false;
  document.getElementById('v5BotConnDepts').value = bot ? (bot.connected_departments || []).join(', ') : '';
  document.getElementById('v5BotConnBots').value = bot ? (bot.connected_bots || []).join(', ') : '';
  const whEl = document.getElementById('v5BotWebhook');
  if (whEl) whEl.value = bot ? (bot.webhook_url || '') : '';
  document.getElementById('v5BotModalTitle').textContent = bot ? `配置工位与连线：${bot.agent}` : '新增员工 Bot（开通专属工作区）';
  const sub = document.getElementById('v5BotSubmitBtn');
  sub.disabled = false;
  sub.textContent = bot ? '保存岗位与连线设置' : '创建员工并生成专属通道钥匙';
  document.getElementById('v5BotModal').hidden = false;
}

async function submitV5BotModal() {
  const scopes = [];
  if (document.getElementById('v5ScRead').checked) scopes.push('memory:read');
  if (document.getElementById('v5ScWrite').checked) scopes.push('memory:write');
  if (document.getElementById('v5ScTicket').checked) scopes.push('ticket:access');
  if (document.getElementById('v5ScRelay').checked) scopes.push('relay:access');
  const payload = {
    name: document.getElementById('v5BotName').value.trim(),
    role: document.getElementById('v5BotRole').value.trim(),
    department: document.getElementById('v5BotDept').value.trim(),
    tier: document.getElementById('v5BotTier').value,
    device_type: document.getElementById('v5BotType').value,
    expected_checkin_hours: Number(document.getElementById('v5BotChkHrs').value || 0),
    dept_peer_read: document.getElementById('v5BotDeptPeer').checked,
    connected_departments: document.getElementById('v5BotConnDepts').value.trim(),
    connected_bots: document.getElementById('v5BotConnBots').value.trim(),
    webhook_url: (document.getElementById('v5BotWebhook')?.value || '').trim(),
    scopes,
  };
  const endpoint = v5EditingBot ? '/api/bots/update' : '/api/bots/create';
  const d = await api(endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload) });
  if (!d.ok) {
    document.getElementById('v5BotResult').innerHTML = `<span style="color:var(--cinnabar);">${esc(d.error || '操作失败')}</span>`;
    return;
  }
  if (v5EditingBot) {
    document.getElementById('v5BotModal').hidden = true;
    toast(`已更新「${d.agent}」岗位、部门与连线设置`);
    await loadBotsView();
    return;
  }
  const base = window.location.origin;
  const mcpUrl = `${base}/mcp`;
  const tok = d.token || '<已存在，请保留原钥匙>';
  const jsonCfg = JSON.stringify({ mcpServers: { truemem: { url: mcpUrl, headers: { Authorization: `Bearer ${tok}` } } } }, null, 2);
  const cronTip = buildOnboardingPrompt(d.agent, d.department || '', d.tier || 'executor', payload.role || '', payload.expected_checkin_hours || 24);
  const autoConnect = buildSelfConnectPrompt(d.agent, mcpUrl, tok, d.department || '', d.tier || 'executor', d.pair_code || '', payload.role || '', payload.expected_checkin_hours || 24);
  window._v5LastCopy = { mcp_name: 'truemem', url: mcpUrl, header_name: 'Authorization', header_val: `Bearer ${tok}`, tok, json: jsonCfg, cron: cronTip, auto: autoConnect };
  document.getElementById('v5BotResult').innerHTML = `
    <div style="color:var(--emerald);font-weight:600;display:inline-flex;align-items:center;gap:6px;">${SVG_ICO.check}<span>员工「${esc(d.agent)}」专属工作区已开通，MCP 协议层已植入身份宪法</span></div>
    <div class="orca-group">
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.file}</span>
          <div>
            <div class="orca-row-title">第 1 步：纯身份卡与报到清单（零密钥 · 推荐发对话框）</div>
            <div class="orca-row-sub">不含任何明文 Token，先在客户端设置页配好下方 MCP 地址与钥匙，再把此清单发给新伙伴（零安全审查弹窗）</div>
          </div>
        </div>
        <button type="button" class="orca-btn-sm orca-btn-dark" data-action="copy-v5-val" data-key="cron" data-msg="已复制纯身份报到清单（零密钥，推荐先配 MCP 后发送）">复制清单</button>
      </div>
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.terminal}</span>
          <div>
            <div class="orca-row-title">本地编程 IDE 一体配置包（含 JSON · 仅限本地工具）</div>
            <div class="orca-row-sub">供 Cursor / Codex / Claude Code 本地写配置使用；云端 Muse 请勿直接粘贴含明文钥匙的文本进对话框</div>
          </div>
        </div>
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="copy-v5-val" data-key="auto" data-msg="已复制本地 IDE 配置包（注意勿贴云端聊天框）">复制 IDE 包</button>
      </div>
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.link}</span>
          <div style="min-width:0;">
            <div class="orca-row-title">MCP 名称（表单客户端展示名）</div>
            <div class="orca-row-sub" style="font-family:var(--font-mono);color:var(--ink);">truemem</div>
          </div>
        </div>
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="copy-v5-val" data-key="mcp_name" data-msg="已复制 MCP 名称（truemem）">复制名称</button>
      </div>
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.link}</span>
          <div style="min-width:0;">
            <div class="orca-row-title">MCP 地址</div>
            <div class="orca-row-sub" style="font-family:var(--font-mono);color:var(--ink);">${esc(mcpUrl)}</div>
          </div>
        </div>
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="copy-v5-val" data-key="url" data-msg="已复制 MCP 地址">复制地址</button>
      </div>
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.key}</span>
          <div style="min-width:0;">
            <div class="orca-row-title">Header 名称（Cue 等表单客户端专用）</div>
            <div class="orca-row-sub" style="font-family:var(--font-mono);color:var(--ink);">Authorization</div>
          </div>
        </div>
        <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="copy-v5-val" data-key="header_name" data-msg="已复制 Header 名称（Authorization）">复制键名</button>
      </div>
      <div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.key}</span>
          <div style="min-width:0;">
            <div class="orca-row-title">Header 值（含 Bearer 前缀）</div>
            <div class="orca-row-sub" style="font-family:var(--font-mono);color:var(--ink);word-break:break-all;">Bearer ${esc(tok)}</div>
          </div>
        </div>
        <div style="display:flex;gap:6px;flex:none;">
          <button type="button" class="orca-btn-sm orca-btn-dark" data-action="copy-v5-val" data-key="header_val" data-msg="已复制 Header 值（Bearer + 钥匙）">复制 Bearer</button>
          <button type="button" class="orca-btn-sm orca-btn-ghost" data-action="copy-v5-val" data-key="tok" data-msg="已复制纯 Token">仅钥匙</button>
        </div>
      </div>
      ${d.pair_code ? `<div class="orca-row">
        <div class="orca-row-main">
          <span class="orca-ico">${SVG_ICO.phone}</span>
          <div>
            <div class="orca-row-title">24 小时通讯配对码</div>
            <div class="orca-row-sub">打开 ${esc(base)}/relay 输入 <strong style="color:var(--ink);font-family:var(--font-mono);">${esc(d.pair_code)}</strong></div>
          </div>
        </div>
      </div>` : `<div class="orca-row"><div class="orca-row-main"><div class="orca-row-sub">未开通团队通讯（仅专属工作区与工单通道）</div></div></div>`}
    </div>
    <details class="orca-group" style="padding:10px 14px;">
      <summary class="mono-xs" style="cursor:pointer;color:var(--ink-variant);display:flex;align-items:center;justify-content:space-between;"><span>预览完整报到令 / JSON 配置</span>${SVG_ICO.chev}</summary>
      <div class="orca-code" style="margin-top:8px;white-space:pre-wrap;font-family:inherit;">${esc(cronTip)}</div>
      <div class="orca-code" style="margin-top:8px;">${esc(jsonCfg)}</div>
      <button type="button" class="orca-btn-sm orca-btn-ghost" style="margin-top:8px;" data-action="copy-v5-val" data-key="json" data-msg="已复制 JSON 配置">复制 JSON</button>
    </details>`;
  const sub = document.getElementById('v5BotSubmitBtn');
  sub.disabled = true;
  sub.textContent = '已创建（如需再建请先关闭）';
  await loadOverview();
  await loadBotsView();
}

async function loadAuditView() {
  try {
    const [bData, aData] = await Promise.all([api('/api/bots/all'), api('/api/audit?limit=30')]);
    const allSources = [].concat(bData.paired || [], bData.local || []);
    const chips = document.getElementById('connExportChips');
    if (chips) {
      chips.innerHTML = allSources.map(s =>
        `<button type="button" class="pill-btn pill-outline" style="padding:5px 12px;font-size:12px;" data-action="export-zip" data-agent="${esc(s.agent)}">⇩ ${esc(s.agent)} (${s.sessions})</button>`
      ).join('') || `<span class="mono-xs" style="color:var(--ink-variant);">暂无可导出数据</span>`;
    }
    const wrap = document.getElementById('auditLogWrap');
    const evs = aData.events || [];
    if (wrap) {
      if (!evs.length) {
        wrap.innerHTML = `<span class="mono-xs" style="color:var(--ink-variant);">暂无记录（每次打包导出、新建/吊销 Bot、修改权限都会留痕在这里）</span>`;
      } else {
        const ACTION_CN = { data_export: '打包导出', member_add: '新增员工', member_update: '改岗位连线', member_revoke: '吊销', pair_reset: '重置配对码', token_view: '查看连接钥匙', token_rotate: '轮换新钥匙', pair_ok: '配对成功', pair_fail: '配对失败', auth_failed: '钥匙无效', mcp_call: 'MCP 调用', search: '检索', ticket_create: '派发工单', ticket_update: '更新工单', schedule_save: '周期规则', schedule_fire: '自动放单', cleanup_propose: '清理提议', cleanup_approved: '老板批复软隐藏', cloud_sync: '云端同步', web_login_ok: '网页登录', web_login_fail: '登录失败', oauth_register: 'OAuth注册', oauth_authorize: 'OAuth授权', oauth_token_issued: 'OAuth发钥匙', checkin: '考勤打卡', issue_report: '异常上报', relay_post: '发消息', memory_write: '同步记忆', doc_import: '归档文档', batch_import: '批量归档' };
        const fmtDetail = (d) => String(d || '')
          .replace(/target=/g, '对象:')
          .replace(/format=/g, '格式:')
          .replace(/files=/g, '文件数:')
          .replace(/scopes=/g, '权限:')
          .replace(/tool=/g, '工具:')
          .replace(/masked=True/g, '已打码密钥')
          .replace(/masked=False/g, '');
        wrap.innerHTML = `<table class="audit-table"><thead><tr><th>时间</th><th>动作</th><th>操作者</th><th>详情</th></tr></thead><tbody>`
          + evs.map(e => `<tr><td>${esc(e.ts)}</td><td>${esc(ACTION_CN[e.action] || e.action)}</td><td>${esc(e.agent || '-')}</td><td>${esc(fmtDetail(e.detail || e.path || ''))}</td></tr>`).join('')
          + `</tbody></table>`;
      }
    }
  } catch (e) {}
}

async function loadConnectorsView() {
  const data = await api('/api/connectors/detect');
  app.connData = data;
  renderConnectorsView(data);
  if (data.scan_status && data.scan_status.running) {
    startConnectorScanPolling();
  }
}

function renderConnectorsView(data) {
  const tools = data.tools || [];
  const detected = tools.filter(t => t.detected);
  const undetected = tools.filter(t => !t.detected);
  const totalSess = Number(data.total_ingested_sessions || 0);

  const coldBanner = document.getElementById('connColdBanner');
  if (coldBanner) coldBanner.hidden = totalSess > 0;

  document.getElementById('connTopMeta').textContent = `DETECTED ${detected.length} / ${data.total_supported_local_tools || tools.length} TOOLS · ${totalSess.toLocaleString()} SESSIONS`;
  document.getElementById('connHeroSub').textContent = detected.length
    ? `雷达已自动在本机发现 ${detected.length} 款 AI 工具（共支持 ${tools.length} 款主流商业工具），零 AI 费用一键直采并自动脱敏。`
    : `本机暂未探测到默认路径下的本地 AI 工具，你可以直接将网页端导出的 .zip / .json 拖入下方，或添加自定义扫描目录。`;
  document.getElementById('connStatsPill').textContent = `母仓已收纳 ${totalSess.toLocaleString()} 场记忆`;
  document.getElementById('connRadarSummary').textContent = `绿灯已发现 ${detected.length} 款 · 另支持 ${undetected.length} 款主流工具`;

  const detGrid = document.getElementById('connDetectedGrid');
  detGrid.innerHTML = detected.length
    ? detected.map(t => `
        <article class="radar-card is-detected">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
            <span style="display:inline-flex;align-items:center;gap:7px;font-weight:600;font-size:14px;">
              <span class="sync-dot" style="width:7px;height:7px;"></span>
              ${esc(t.name)}
            </span>
            <span class="mini-pill">${esc(t.category)}</span>
          </div>
          <div class="mono-xs" style="color:var(--emerald);">
            本机发现 ${Number(t.files_found || 0).toLocaleString()} 个文件 · 已入库 ${Number(t.ingested_sessions || 0).toLocaleString()} 场
          </div>
          <div style="font-size:12px;color:var(--ink-variant);line-height:1.45;">${esc(t.desc)}</div>
        </article>
      `).join('')
    : `<div class="mono-xs" style="grid-column:1/-1;padding:12px 0;">暂未在默认路径探测到已安装的本地 AI 客户端。</div>`;

  const undetGrid = document.getElementById('connUndetectedGrid');
  undetGrid.innerHTML = undetected.map(t => `
    <article class="radar-card is-muted">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;">
        <span style="font-weight:600;font-size:13.5px;color:var(--ink);">${esc(t.name)}</span>
        <span class="mini-pill">${esc(t.category)}</span>
      </div>
      <div style="font-size:12px;color:var(--ink-variant);line-height:1.45;">${esc(t.desc)}</div>
    </article>
  `).join('');

  const cdirs = data.custom_dirs || [];
  document.getElementById('connCustomDirList').innerHTML = cdirs.length
    ? cdirs.map(d => `
        <div class="upload-log-row">
          <span class="mono-xs" style="color:var(--ink);word-break:break-all;display:inline-flex;align-items:center;gap:6px;">${SVG_ICO.folder}<span>${esc(d)}</span></span>
          <button type="button" class="quiet-btn" style="color:var(--cinnabar);" data-action="conn-rm-dir" data-dir="${esc(d)}">移除 ✕</button>
        </div>
      `).join('')
    : '';

  const inbox = data.inbox_files || [];
  document.getElementById('connInboxList').innerHTML = inbox.length
    ? `<span class="mono-xs" style="align-self:center;margin-right:4px;">inbox/ 已有归档：</span>` +
      inbox.slice(0, 12).map(f => `<span class="mini-pill" style="display:inline-flex;align-items:center;gap:5px;">${SVG_ICO.file}<span>${esc(f.name)} (${f.size_mb}MB)</span></span>`).join('')
    : `<span class="mono-xs">inbox/ 暂无归档包（拖拽上传后会自动保存在此）</span>`;

  renderConnectorScanBar(data.scan_status);
}

function renderConnectorScanBar(st) {
  const bar = document.getElementById('connScanBar');
  const dot = document.getElementById('connScanBarDot');
  const txt = document.getElementById('connScanBarText');
  const goBtn = document.getElementById('connGoRingsBtn');
  const scanBtn = document.getElementById('connScanBtn');
  const railDot = document.getElementById('railScanDot');
  if (!st || st.phase === 'idle') {
    bar.hidden = true;
    if (railDot) railDot.hidden = true;
    if (scanBtn) { scanBtn.disabled = false; scanBtn.textContent = '✦ 一键扫描并导入本机全部 AI'; }
    return;
  }
  bar.hidden = false;
  if (st.running) {
    dot.className = 'sync-dot syncing';
    txt.textContent = `${st.message || '正在扫描本机 AI 会话…'}（已耗时 ${st.elapsed_sec || 0}s）`;
    goBtn.hidden = true;
    if (scanBtn) { scanBtn.disabled = true; scanBtn.textContent = '正在扫描本机 AI 记忆…'; }
    if (railDot) { railDot.hidden = false; railDot.classList.add('scanning'); }
  } else if (st.phase === 'done') {
    dot.className = 'sync-dot';
    txt.textContent = `✓ ${st.message}（耗时 ${st.elapsed_sec || 0}s）`;
    goBtn.hidden = false;
    if (scanBtn) { scanBtn.disabled = false; scanBtn.textContent = '✦ 一键扫描并导入本机全部 AI'; }
    if (railDot) { railDot.hidden = true; railDot.classList.remove('scanning'); }
  } else if (st.phase === 'error') {
    dot.className = 'tile-dot dot-cinnabar';
    txt.textContent = `✕ 扫描异常：${st.error || '请稍后重试'}`;
    goBtn.hidden = true;
    if (scanBtn) { scanBtn.disabled = false; scanBtn.textContent = '✦ 一键扫描并导入本机全部 AI'; }
    if (railDot) { railDot.hidden = true; railDot.classList.remove('scanning'); }
  }
}

async function startConnectorScanUI(full = false) {
  const syncVault = Boolean(document.getElementById('connSyncVaultChk')?.checked);
  const res = await fetch('/api/connectors/scan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ full, sync_vault: syncVault }),
  });
  const data = await res.json();
  if (!res.ok || !data.ok) {
    toast(data.error || '扫描启动失败');
    return;
  }
  renderConnectorScanBar(data.status);
  toast('已启动 18 款本机 AI 增量扫描…');
  startConnectorScanPolling();
}

function startConnectorScanPolling() {
  clearInterval(app.connPollTimer);
  app.connPollTimer = setInterval(async () => {
    try {
      const st = await api('/api/connectors/scan_status');
      renderConnectorScanBar(st);
      if (!st.running) {
        clearInterval(app.connPollTimer);
        app.connPollTimer = null;
        await loadOverview();
        await loadConnectorsView();
        if (st.phase === 'done') {
          toast(`本机 AI 扫描完成，母仓共 ${Number(st.total_sessions || 0).toLocaleString()} 场记忆`, 3600);
        }
      }
    } catch (_) {}
  }, 1100);
}

async function uploadConnectorFiles(fileList) {
  const files = Array.from(fileList || []);
  if (!files.length) return;
  const log = document.getElementById('connUploadLog');
  const isExt = Boolean(document.getElementById('connUploadExtChk')?.checked);
  const CHUNK_SIZE = 8 * 1024 * 1024; // 8MB 分片，稳定突破 Cloudflare 100MB / Nginx 50MB 上限
  let totalImported = 0;
  for (const f of files) {
    const row = document.createElement('div');
    row.className = 'upload-log-row';
    row.innerHTML = `<span>正在准备 <strong>${esc(f.name)}</strong> (${(f.size / 1048576).toFixed(2)}MB)…</span><span class="mono-xs">UPLOADING</span>`;
    log.prepend(row);
    try {
      let res = null;
      let okHttp = false;
      if (f.size <= CHUNK_SIZE) {
        const resp = await fetch('/api/connectors/upload', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/octet-stream',
            'X-Filename': encodeURIComponent(f.name),
            'X-External-Upload': isExt ? '1' : '0',
          },
          body: f,
        });
        okHttp = resp.ok;
        res = await resp.json();
      } else {
        const totalChunks = Math.ceil(f.size / CHUNK_SIZE);
        const uploadId = `up_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
        for (let ci = 0; ci < totalChunks; ci++) {
          const pct = Math.round(((ci + 1) / totalChunks) * 100);
          row.innerHTML = `<span>正在分片上传 <strong>${esc(f.name)}</strong> (${(f.size / 1048576).toFixed(1)}MB) · ${ci + 1}/${totalChunks} 片${ci === totalChunks - 1 ? '（合并解析中…）' : ''}</span><span class="mono-xs">${pct}%</span>`;
          const slice = f.slice(ci * CHUNK_SIZE, Math.min(f.size, (ci + 1) * CHUNK_SIZE));
          const resp = await fetch('/api/connectors/upload_chunk', {
            method: 'POST',
            headers: {
              'Content-Type': 'application/octet-stream',
              'X-Upload-Id': uploadId,
              'X-Chunk-Index': String(ci),
              'X-Total-Chunks': String(totalChunks),
              'X-Filename': encodeURIComponent(f.name),
              'X-External-Upload': isExt ? '1' : '0',
            },
            body: slice,
          });
          okHttp = resp.ok;
          res = await resp.json();
          if (!okHttp || !res.ok) break;
        }
      }
      if (okHttp && res && res.ok) {
        totalImported += Number(res.sessions_imported || 0);
        row.innerHTML = `<span style="color:var(--emerald);">✓ <strong>${esc(res.file || f.name)}</strong> · ${esc(res.detected_format || '已解析')}</span><span class="mono-xs" style="color:var(--primary);">导入 ${res.sessions_imported || 0} 场会话 / ${res.messages_imported || 0} 条原话</span>`;
      } else {
        row.innerHTML = `<span style="color:var(--cinnabar);">✕ <strong>${esc(f.name)}</strong>：${esc((res && res.error) || '解析失败')}</span><span class="mono-xs">ERROR</span>`;
      }
    } catch (err) {
      row.innerHTML = `<span style="color:var(--cinnabar);">✕ <strong>${esc(f.name)}</strong>：上传中断 (${esc(err.message)})</span><span class="mono-xs">ERROR</span>`;
    }
  }
  await loadOverview();
  await loadConnectorsView();
  if (totalImported > 0) {
    toast(`已成功导入 ${totalImported} 场记忆！可随时前往光阴年轮查看`, 3600);
  }
}

async function addCustomConnectorDir() {
  const inp = document.getElementById('connCustomDirInput');
  const val = (inp.value || '').trim();
  if (!val) { toast('请先粘贴一个本机目录路径'); return; }
  const resp = await fetch('/api/connectors/custom_dir', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: 'add', path: val }),
  });
  const res = await resp.json();
  if (resp.ok && res.ok) {
    inp.value = '';
    toast('已添加自定义扫描目录，点击「一键扫描」即可纳入母仓');
    await loadConnectorsView();
  } else {
    toast(res.error || '目录添加失败', 3600);
  }
}

async function removeCustomConnectorDir(dirPath) {
  if (!await tmConfirm({
    title: '移除自定义扫描目录',
    message: `确定将「${dirPath}」从本机扫描目录列表中移除吗？`,
    note: '仅取消后续自动扫描，不会删除电脑上的任何原始文件或已入库记忆。',
    okText: '确认移除',
    tone: 'warn',
  })) return;
  const resp = await fetch('/api/connectors/custom_dir', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action: 'remove', path: dirPath }),
  });
  const res = await resp.json();
  if (resp.ok && res.ok) {
    toast('已移除自定义扫描目录');
    await loadConnectorsView();
  }
}

(() => {
  const dz = document.getElementById('connDropZone');
  const fi = document.getElementById('connFileInput');
  if (!dz || !fi) return;
  dz.addEventListener('click', () => fi.click());
  dz.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fi.click(); } });
  fi.addEventListener('change', (e) => { uploadConnectorFiles(e.target.files); fi.value = ''; });
  ['dragenter', 'dragover'].forEach(ev => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add('is-dragover'); }));
  ['dragleave', 'drop'].forEach(ev => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.remove('is-dragover'); }));
  dz.addEventListener('drop', (e) => { uploadConnectorFiles(e.dataTransfer?.files); });
})();

(async function init() {
  await loadOverview();
  if (app.overview && (app.overview.cold_start || (app.overview.stats?.sessions || 0) === 0)) {
    showView('connectors');
  } else {
    await loadRingsView();
    updateSideRailActive('rings');
  }
  setInterval(silentHeartbeatRefresh, 60000);
})();
</script>
<link rel="stylesheet" href="/mobile_responsive_patch.css"><script src="/legacy_teams_widget.js" defer></script><script src="/task_hall_person_panel.js" defer></script><script src="/bots_view_compact.js" defer></script><script src="/department_manager_widget.js" defer></script><script src="/personal_transfer_widget.js" defer></script>
</body>
</html>
"""

def make_handler(backend: TrueMemBackend) -> type[BaseHTTPRequestHandler]:
    _login_lock = threading.Lock()
    _login_fails: dict[str, dict[str, Any]] = {}

    class TrueMemHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _client_ip(self) -> str:
            for h in ("CF-Connecting-IP", "X-Real-IP", "X-Forwarded-For"):
                v = (self.headers.get(h) or "").strip()
                if v:
                    return v.split(",")[0].strip()[:64]
            return str(self.client_address[0])[:64] if self.client_address else "unknown"

        def _get_cookie(self, name: str) -> str:
            raw = self.headers.get("Cookie") or ""
            for part in raw.split(";"):
                if "=" in part:
                    k, v = part.split("=", 1)
                    if k.strip() == name:
                        return v.strip()
            return ""

        def _is_https(self) -> bool:
            return (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower() == "https"

        def _check_web_auth(self, path: str, *, is_api: bool = False) -> bool:
            if not backend.web_auth_enabled():
                return True
            if path in ("/login", "/qa-sso", "/drop", "/manifest.json", "/favicon.ico", "/api/auth/status", "/api/auth/login", "/api/auth/setup", "/api/auth/logout"):
                return True
            if path == "/relay" or path.startswith(("/api/v1/", "/mcp", "/oauth/", "/.well-known/")):
                return True
            self._auth_via_bot_token = False
            if path.startswith(("/v1/relay/", "/v1/ecology/", "/v1/teams", "/v1/releases")):
                auth_h = str(self.headers.get("Authorization") or "").strip()
                cand = ""
                if auth_h.lower().startswith("bearer "):
                    cand = auth_h[7:].strip()
                elif auth_h.startswith("tm_"):
                    cand = auth_h
                if cand:
                    toks = backend._ops_json("agent_tokens.json", {})
                    if isinstance(toks, dict) and cand:
                        for ag_name, saved in toks.items():
                            sv = saved.get("token", "") if isinstance(saved, dict) else str(saved or "")
                            if sv and hmac.compare_digest(cand, sv):
                                self._web_user = str(ag_name)
                                self._auth_via_bot_token = (str(ag_name).lower() != "boss")
                                try:
                                    from plugins.org_proactive.dream_evolution import ensure_bot_onboarded
                                    ensure_bot_onboarded(backend.ops_memory_dir, str(ag_name), channel="http_v1")
                                except Exception:
                                    pass
                                return True
            cval = self._get_cookie("truemem_session")
            web_user = backend.verify_session_cookie_value(cval) if cval else ""
            if web_user:
                if web_user == "qa_tester":
                    if not backend.is_qa_guest_active("qa_tester"):
                        web_user = ""
                    elif self.command == "POST" and path != "/api/auth/logout":
                        self._send_json({"error": "临时质检通行证为只读验收权限，不可执行写入、汇入、改配或钥匙操作"}, HTTPStatus.FORBIDDEN)
                        return False
                    elif path in ("/api/bots/connection", "/api/relay/bootstrap", "/api/export"):
                        self._send_json({"error": "临时质检通行证不可查看钥匙或批量导出整库"}, HTTPStatus.FORBIDDEN)
                        return False
                elif backend.is_qa_sandbox_user(web_user):
                    if not backend.is_qa_guest_active(web_user):
                        web_user = ""
                    elif self.command == "GET" and path == "/api/export":
                        self._send_json({"error": "QA 演练沙箱不可批量导出整库 ZIP"}, HTTPStatus.FORBIDDEN)
                        return False
                if web_user:
                    self._web_user = web_user
                    return True
            if is_api or path.startswith("/api/"):
                self._send_json({"error": "请先登录母仓", "login_url": "/login"}, HTTPStatus.UNAUTHORIZED)
            else:
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", "/login")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
            return False

        def _security_headers(self) -> None:
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self' 'unsafe-inline' data: blob:; img-src 'self' data: blob:; connect-src 'self'; frame-src 'self'; frame-ancestors 'self'; object-src 'none'; base-uri 'self'",
            )

        def _send_json(self, obj: Any, status: int = HTTPStatus.OK, *, extra_headers: list[tuple[str, str]] | None = None) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self._security_headers()
            for k, v in (extra_headers or []):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _send_html(self, html_str: str) -> None:
            raw = html_str.encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self._security_headers()
            self.end_headers()
            self.wfile.write(raw)

        def do_HEAD(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if path == "/login" or not backend.web_auth_enabled():
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self._security_headers()
                self.end_headers()
                return
            cval = self._get_cookie("truemem_session")
            if cval and backend.verify_session_cookie_value(cval):
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self._security_headers()
                self.end_headers()
            else:
                self.send_response(HTTPStatus.FOUND)
                self.send_header("Location", "/login")
                self._security_headers()
                self.end_headers()

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            def q1(k: str, default: str = "") -> str:
                vals = qs.get(k)
                return vals[0] if vals else default

            try:
                if path == "/login":
                    return self._send_html(LOGIN_PAGE)
                if path == "/qa-sso":
                    ok_sso, qa_user = backend.verify_qa_sso_ticket(q1("ticket"))
                    if not ok_sso:
                        return self._send_json(
                            {"ok": False, "error": "QA 演练沙箱登录票据无效或已过期，请重新调用 MCP 工具 archive_get_qa_login_link() 领取新链接"},
                            HTTPStatus.FORBIDDEN,
                        )
                    cval = backend.issue_session_cookie_value(qa_user, ttl_sec=7200)
                    sec_attr = "; Secure" if self._is_https() else ""
                    ck = f"truemem_session={cval}; Path=/; HttpOnly; SameSite=Lax; Max-Age=7200{sec_attr}"
                    backend._append_ops_audit("qa_sso_login", agent=qa_user, path="/qa-sso", status=200)
                    self.send_response(HTTPStatus.FOUND)
                    self.send_header("Set-Cookie", ck)
                    self.send_header("Location", "/")
                    self.send_header("Cache-Control", "no-store")
                    self._security_headers()
                    self.end_headers()
                    return
                if path == "/drop":
                    return self._send_html(mhttp_mod.DROP_PAGE)
                if path == "/favicon.ico":
                    svg_ico = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="8" fill="#18181B"/><circle cx="16" cy="16" r="7" fill="none" stroke="#FAFAFA" stroke-width="2.5"/><circle cx="16" cy="16" r="2.2" fill="#FAFAFA"/></svg>'
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "image/svg+xml")
                    self.send_header("Content-Length", str(len(svg_ico)))
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self._security_headers()
                    self.end_headers()
                    self.wfile.write(svg_ico)
                    return
                if path == "/manifest.json":
                    raw_m = mhttp_mod.PWA_MANIFEST.encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/manifest+json; charset=utf-8")
                    self.send_header("Content-Length", str(len(raw_m)))
                    self._security_headers()
                    self.end_headers()
                    self.wfile.write(raw_m)
                    return
                if path == "/api/auth/status":
                    st = backend.get_web_auth_status()
                    cval = self._get_cookie("truemem_session")
                    active_user = backend.verify_session_cookie_value(cval) if cval else ""
                    if (active_user == "qa_tester" or backend.is_qa_sandbox_user(active_user)) and not backend.is_qa_guest_active(active_user):
                        active_user = ""
                    authed = (not st["enabled"]) or bool(active_user)
                    st["authenticated"] = authed
                    if authed:
                        st["username"] = active_user or st.get("username") or "owner"
                        if active_user == "qa_tester":
                            st["role"] = "qa_guest"
                        elif backend.is_qa_sandbox_user(active_user):
                            st["role"] = "qa_sandbox"
                        else:
                            st["role"] = "owner"
                    else:
                        st["username"] = ""
                        st["role"] = "anonymous"
                    return self._send_json(st)
                if not self._check_web_auth(path, is_api=path.startswith(("/api/", "/v1/"))):
                    return
                if path == "/workbench/wuxing":
                    self.send_response(HTTPStatus.FOUND)
                    self.send_header("Location", "/")
                    self._security_headers()
                    self.end_headers()
                    return
                if path in ("/console", "/ade", "/legacy_teams_widget.js", "/task_hall_person_panel.js", "/bots_view_compact.js", "/department_manager_widget.js", "/personal_transfer_widget.js", "/mobile_responsive_patch.css") or path.startswith("/assets/"):
                    root_dir = Path(__file__).resolve().parent.parent
                    if str(root_dir) not in sys.path:
                        sys.path.insert(0, str(root_dir))
                    from apps.gateway.sync_bridge import resolve_web_asset
                    resolved = resolve_web_asset(root_dir, path)
                    if resolved is not None:
                        asset_path, asset_mime = resolved
                        raw_a = asset_path.read_bytes()
                        self.send_response(HTTPStatus.OK)
                        self.send_header("Content-Type", asset_mime)
                        self.send_header("Content-Length", str(len(raw_a)))
                        self.send_header("Cache-Control", "public, max-age=3600" if path.startswith("/assets/") else "no-store")
                        self._security_headers()
                        self.end_headers()
                        self.wfile.write(raw_a)
                        return
                if path.startswith("/v1/"):
                    from apps.gateway.sync_bridge import dispatch_v1_http
                    v1_res = dispatch_v1_http(
                        backend.ops_memory_dir, "GET", path, parsed.query, dict(self.headers.items()), b"",
                        web_user=getattr(self, "_web_user", "owner"), is_bot_token=getattr(self, "_auth_via_bot_token", False),
                    )
                    if v1_res is not None:
                        st_c, r_hdrs, r_body = v1_res
                        self.send_response(st_c)
                        for hk, hv in r_hdrs:
                            if hk.lower() != "content-length":
                                self.send_header(hk, hv)
                        self.send_header("Content-Length", str(len(r_body)))
                        self._security_headers()
                        self.end_headers()
                        self.wfile.write(r_body)
                        return
                if path in ("/", "/index.html"):
                    return self._send_html(HTML_PAGE)
                if path == "/api/bot/profile":
                    root_dir = Path(__file__).resolve().parent.parent
                    if str(root_dir) not in sys.path:
                        sys.path.insert(0, str(root_dir))
                    from plugins.wuxing_diagnosis.engine.bot_ecology_driver import compute_bot_live_profile
                    prof_wx = compute_bot_live_profile(backend.ops_memory_dir, q1("bot"))
                    return self._send_json({"ok": True, "profile": prof_wx})
                if path == "/api/overview":
                    return self._send_json(backend.get_overview())
                if path == "/api/snapshots":
                    return self._send_json(
                        backend.list_snapshots(
                            category=q1("category"),
                            bucket=q1("bucket"),
                            topic=q1("topic"),
                            month=q1("month"),
                            external=q1("external"),
                            has_errors=q1("has_errors") in ("1", "true"),
                            sort=q1("sort", "date_desc"),
                            page=int(q1("page", "1") or "1"),
                            page_size=int(q1("page_size", "6") or "6"),
                        )
                    )
                if path == "/api/timeline_rings":
                    return self._send_json(
                        backend.get_timeline_rings(
                            bucket=q1("bucket"),
                            include_external=q1("include_external") in ("1", "true"),
                        )
                    )
                if path == "/api/search":
                    return self._send_json(
                        backend.search_verbatim(
                            q1("q"),
                            bucket=q1("bucket"),
                            exclude_external=q1("exclude_external") in ("1", "true"),
                            limit=int(q1("limit", "24") or "24"),
                        )
                    )
                if path == "/api/dream":
                    wu = getattr(self, "_web_user", "")
                    is_guest = (wu == "qa_tester") or backend.is_qa_sandbox_user(wu)
                    return self._send_json(backend.get_dream_dashboard(mask_secrets_for_guest=is_guest))
                if path == "/api/dream/status":
                    return self._send_json(backend.get_dream_live_status())
                if path == "/api/assets":
                    return self._send_json(backend.get_assets_dashboard())
                if path == "/api/connectors/detect":
                    return self._send_json(backend.get_connectors_detect())
                if path == "/api/connectors/scan_status":
                    return self._send_json(backend.get_connector_scan_status())
                if path == "/api/proactive/dashboard":
                    return self._send_json(backend.get_proactive_dashboard())
                if path == "/api/proactive/status":
                    return self._send_json(backend.get_proactive_status())
                if path == "/api/bots/all":
                    return self._send_json(backend.get_bots_unified())
                if path == "/api/tasks/dashboard":
                    return self._send_json(backend.get_tasks_dashboard())
                if path == "/api/cloud_sync/status":
                    return self._send_json(backend.get_cloud_sync_status())
                if path == "/api/relay/bootstrap":
                    if backend.is_qa_sandbox_user(getattr(self, "_web_user", "")):
                        return self._send_json({"ok": True, "qa_sandbox": True, "relay_url": "/relay", "pair_code": "QA-000000", "note": "QA 沙箱脱敏展示"})
                    return self._send_json(backend.get_relay_bootstrap())
                if path == "/api/workspace/list":
                    return self._send_json(backend.get_workspace_tree(q1("bot"), q1("folder")))
                if path == "/api/workspace/read":
                    return self._send_json(backend.read_workspace_file(q1("bot"), q1("path")))
                if path == "/api/workspace/download":
                    bot_arg, rel_arg = q1("bot"), q1("path")
                    data = backend.read_workspace_file(bot_arg, rel_arg)
                    if not data.get("ok"):
                        return self._send_json(data, HTTPStatus.NOT_FOUND)
                    raw_bytes = str(data.get("content") or "").encode("utf-8")
                    fname = Path(str(data.get("path") or rel_arg or "file.txt")).name
                    backend._append_ops_audit("workspace_download", agent=getattr(self, "_web_user", "owner") or "owner", path=path, detail=f"bot={bot_arg} file={data.get('path')}")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{urllib.parse.quote(fname)}")
                    self.send_header("Content-Length", str(len(raw_bytes)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(raw_bytes)
                    return
                if path == "/api/workspace/grants":
                    return self._send_json({"grants": backend.list_workspace_grants()})
                if path == "/api/pr/list":
                    return self._send_json(backend.list_pr_submissions())
                if path == "/api/ecology":
                    return self._send_json(backend.get_ecology_dashboard())
                if path == "/api/audit":
                    return self._send_json(backend.get_audit_events(int(q1("limit", "60") or "60")))
                if path == "/api/export":
                    ag = q1("agent", "")
                    zbytes, _ = backend.export_bot_zip(ag)
                    safe_ag = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", (ag or "all")).strip(". ")[:60] or "all"
                    fname = f"truemem_{safe_ag}.zip"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{urllib.parse.quote(fname)}")
                    self.send_header("Content-Length", str(len(zbytes)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(zbytes)
                    return

                m_turns = re.fullmatch(r"/api/session/([^/]+)/turns", path)
                if m_turns:
                    sid = urllib.parse.unquote(m_turns.group(1))
                    res = backend.get_session_turns(
                        sid,
                        start=int(q1("start", "1") or "1"),
                        limit=int(q1("limit", "25") or "25"),
                        max_chars=int(q1("max_chars", "28000") or "28000"),
                    )
                    if res is None:
                        return self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
                    return self._send_json(res)

                m_traces = re.fullmatch(r"/api/session/([^/]+)/traces", path)
                if m_traces:
                    sid = urllib.parse.unquote(m_traces.group(1))
                    return self._send_json(
                        backend.get_session_traces(
                            sid,
                            errors_only=q1("errors_only") in ("1", "true"),
                            limit=int(q1("limit", "150") or "150"),
                        )
                    )

                m_sess = re.fullmatch(r"/api/session/([^/]+)", path)
                if m_sess:
                    sid = urllib.parse.unquote(m_sess.group(1))
                    res = backend.get_session_detail(sid)
                    if res is None:
                        return self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
                    return self._send_json(res)

                if path == "/relay" or path.startswith("/api/v1/"):
                    return self._proxy_to_mcp("GET")

                return self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)
            except LookupError as exc:
                return self._send_json({"error": str(exc)}, HTTPStatus.NOT_FOUND)
            except PermissionError as exc:
                return self._send_json({"error": str(exc)}, HTTPStatus.FORBIDDEN)
            except ValueError as exc:
                return self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                return self._send_json({"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _proxy_to_mcp(self, method: str) -> None:
            import urllib.error as _ue, urllib.request as _ur
            mcp_port = int(os.environ.get("TRUEMEM_MCP_LOCAL_PORT") or os.environ.get("TRUEMEM_MCP_PORT") or "8766")
            target = f"http://127.0.0.1:{mcp_port}{self.path}"
            length = int(self.headers.get("Content-Length", "0"))
            data = self.rfile.read(length) if method == "POST" and length > 0 else None
            headers: dict[str, str] = {}
            for h in ("Authorization", "Content-Type"):
                val = self.headers.get(h)
                if val:
                    headers[h] = val
            req = _ur.Request(target, data=data, headers=headers, method=method)
            try:
                with _ur.urlopen(req, timeout=8) as resp:
                    body = resp.read()
                    self.send_response(resp.status)
                    self.send_header("Content-Type", resp.headers.get("Content-Type", "application/json; charset=utf-8"))
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(body)
            except _ue.HTTPError as e:
                body = e.read()
                self.send_response(e.code)
                self.send_header("Content-Type", e.headers.get("Content-Type", "application/json; charset=utf-8"))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception:
                self._send_json({"error": f"本地通讯服务 (127.0.0.1:{mcp_port}) 未启动"}, HTTPStatus.BAD_GATEWAY)

        def do_PUT(self) -> None: self._send_json({"error": "method not allowed"}, HTTPStatus.METHOD_NOT_ALLOWED)
        do_DELETE = do_PUT
        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path.startswith("/api/v1/"):
                return self._proxy_to_mcp("POST")
            if parsed.path in ("/api/auth/login", "/api/auth/setup", "/api/auth/logout"):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 32_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    if parsed.path == "/api/auth/logout":
                        ck = "truemem_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
                        return self._send_json({"ok": True}, extra_headers=[("Set-Cookie", ck)])
                    ip = self._client_ip()
                    now_t = time.time()
                    with _login_lock:
                        rec = _login_fails.get(ip)
                        if rec and float(rec.get("lock_until", 0)) > now_t:
                            wait_s = max(1, int(float(rec["lock_until"]) - now_t))
                            return self._send_json({"ok": False, "error": f"尝试过多，请 {wait_s} 秒后再试"}, HTTPStatus.TOO_MANY_REQUESTS)
                    if parsed.path == "/api/auth/setup":
                        res = backend.setup_owner_auth(str(body.get("username") or "boss"), str(body.get("password") or ""))
                        if not res.get("ok"):
                            return self._send_json(res, HTTPStatus.BAD_REQUEST)
                        cval = backend.issue_session_cookie_value(res["username"])
                        sec_attr = "; Secure" if self._is_https() else ""
                        ck = f"truemem_session={cval}; Path=/; HttpOnly; SameSite=Lax; Max-Age={7 * 86400}{sec_attr}"
                        return self._send_json({"ok": True, "username": res["username"]}, extra_headers=[("Set-Cookie", ck)])
                    ok_lg, user_or_err = backend.verify_owner_login(
                        str(body.get("username") or ""),
                        str(body.get("password") or ""),
                        str(body.get("token") or ""),
                    )
                    if not ok_lg:
                        with _login_lock:
                            rec = _login_fails.get(ip) or {"count": 0, "first_ts": now_t, "lock_until": 0.0}
                            if now_t - float(rec["first_ts"]) > 300:
                                rec = {"count": 1, "first_ts": now_t, "lock_until": 0.0}
                            else:
                                rec["count"] = int(rec["count"]) + 1
                            if rec["count"] >= 5:
                                rec["lock_until"] = now_t + 300.0
                            _login_fails[ip] = rec
                        backend._append_ops_audit("web_login_fail", agent=str(body.get("username") or "unknown"), path="/api/auth/login", status=401)
                        return self._send_json({"ok": False, "error": user_or_err}, HTTPStatus.UNAUTHORIZED)
                    with _login_lock:
                        _login_fails.pop(ip, None)
                    cval = backend.issue_session_cookie_value(user_or_err)
                    sec_attr = "; Secure" if self._is_https() else ""
                    ck = f"truemem_session={cval}; Path=/; HttpOnly; SameSite=Lax; Max-Age={7 * 86400}{sec_attr}"
                    backend._append_ops_audit("web_login_ok", agent=user_or_err, path="/api/auth/login", status=200)
                    return self._send_json({"ok": True, "username": user_or_err}, extra_headers=[("Set-Cookie", ck)])
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if not self._check_web_auth(parsed.path, is_api=True):
                return
            if parsed.path.startswith("/v1/"):
                from apps.gateway.sync_bridge import dispatch_v1_http
                length = int(self.headers.get("Content-Length", "0"))
                raw_v1 = self.rfile.read(min(max(0, length), 33_554_432 if parsed.path.startswith("/v1/releases/") else 262_144)) if length > 0 else b""
                v1_res = dispatch_v1_http(
                    backend.ops_memory_dir, "POST", parsed.path, parsed.query, dict(self.headers.items()), raw_v1,
                    web_user=getattr(self, "_web_user", "owner"), is_bot_token=getattr(self, "_auth_via_bot_token", False),
                )
                if v1_res is not None:
                    st_c, r_hdrs, r_body = v1_res
                    self.send_response(st_c)
                    for hk, hv in r_hdrs:
                        if hk.lower() != "content-length":
                            self.send_header(hk, hv)
                    self.send_header("Content-Length", str(len(r_body)))
                    self._security_headers()
                    self.end_headers()
                    self.wfile.write(r_body)
                    return
            if backend.is_qa_sandbox_user(getattr(self, "_web_user", "")) and parsed.path != "/api/auth/logout":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw_sb = self.rfile.read(min(length, 256_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body_sb = json.loads(raw_sb or "{}") if raw_sb.strip().startswith("{") else {}
                except Exception:
                    body_sb = {}
                st_code, sb_res = backend.handle_qa_sandbox_post(parsed.path, body_sb, getattr(self, "_web_user", "qa_sandbox"))
                return self._send_json(sb_res, st_code)
            if parsed.path == "/api/bot/birth":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw_b = self.rfile.read(min(max(0, length), 16_384)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    jb = json.loads(raw_b or "{}")
                    root_dir = Path(__file__).resolve().parent.parent
                    if str(root_dir) not in sys.path:
                        sys.path.insert(0, str(root_dir))
                    from plugins.wuxing_diagnosis.engine.bot_ecology_driver import compute_bot_live_profile, set_bot_birth_iso
                    set_bot_birth_iso(backend.ops_memory_dir, str(jb.get("bot") or ""), str(jb.get("birth_local_iso") or ""), str(jb.get("time_zone") or "Asia/Shanghai"))
                    prof_wx = compute_bot_live_profile(backend.ops_memory_dir, str(jb.get("bot") or ""))
                    return self._send_json({"ok": True, "profile": prof_wx})
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path == "/api/refresh":
                return self._send_json(backend.trigger_incremental_refresh())
            if parsed.path in (
                "/api/dream/config",
                "/api/dream/test_llm",
                "/api/dream/models",
                "/api/dream/run",
                "/api/dream/arbitrate",
                "/api/dream/sleep_config",
                "/api/dream/episode_status",
                "/api/dream/rollback",
            ):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 256_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    if parsed.path == "/api/dream/config":
                        return self._send_json(backend.save_dream_llm_config(body))
                    if parsed.path == "/api/dream/test_llm":
                        return self._send_json(backend.test_dream_llm_connection(body))
                    if parsed.path == "/api/dream/models":
                        return self._send_json(backend.list_dream_llm_models(body))
                    if parsed.path == "/api/dream/sleep_config":
                        return self._send_json(backend.save_dream_sleep_config(body))
                    if parsed.path == "/api/dream/episode_status":
                        res = backend.set_dream_episode_status(str(body.get("episode_id") or ""), str(body.get("status") or ""))
                        return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                    if parsed.path == "/api/dream/rollback":
                        res = backend.rollback_dream_snapshot(str(body.get("snapshot_id") or ""))
                        return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                    if parsed.path == "/api/dream/run":
                        res = backend.start_dream_react_run(
                            force=bool(body.get("force", True)),
                            cycles=int(body.get("cycles") or 1),
                            trigger_mode=str(body.get("trigger_mode") or "manual"),
                        )
                        return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                    if parsed.path == "/api/dream/arbitrate":
                        res = backend.arbitrate_dream_rule(
                            str(body.get("rule_id") or ""),
                            str(body.get("decision") or ""),
                            str(body.get("note") or ""),
                        )
                        return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path == "/api/ingest_note":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    body = json.loads(self.rfile.read(min(length, 512_000)).decode("utf-8", errors="replace"))
                    return self._send_json(backend.seal_user_note(str(body.get("title") or ""), str(body.get("content") or "")))
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path in (
                "/api/proactive/run",
                "/api/proactive/card_action",
                "/api/proactive/tracker_action",
                "/api/proactive/roles",
                "/api/proactive/driver_save",
                "/api/proactive/driver_delete",
                "/api/proactive/toggle",
            ):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 256_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    if parsed.path == "/api/proactive/run":
                        res = backend.start_proactive_driver_run(str(body.get("driver_id") or "all"))
                    elif parsed.path == "/api/proactive/card_action":
                        res = backend.handle_proactive_card_action(body)
                    elif parsed.path == "/api/proactive/tracker_action":
                        res = backend.handle_proactive_tracker_action(body)
                    elif parsed.path == "/api/proactive/roles":
                        res = backend.save_proactive_roles_and_taste(body)
                    elif parsed.path == "/api/proactive/driver_save":
                        res = backend.save_proactive_driver(body)
                    elif parsed.path == "/api/proactive/driver_delete":
                        res = backend.delete_proactive_driver(str(body.get("driver_id") or ""))
                    else:
                        res = backend.toggle_proactive_engine(body)
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path.startswith("/api/bots/"):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 64_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    act = parsed.path.rsplit("/", 1)[-1]
                    res = backend.manage_bot(act, body)
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path in (
                "/api/tasks/create",
                "/api/tasks/action",
                "/api/tasks/schedules/save",
                "/api/tasks/schedules/toggle",
                "/api/tasks/schedules/delete",
                "/api/tasks/schedules/run-now",
            ):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 64_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    if parsed.path == "/api/tasks/create":
                        res = backend.create_task_ticket(body)
                    elif parsed.path == "/api/tasks/action":
                        res = backend.act_on_task_ticket(body)
                    elif parsed.path == "/api/tasks/schedules/save":
                        res = backend.save_task_schedule(body)
                    elif parsed.path == "/api/tasks/schedules/toggle":
                        res = backend.toggle_task_schedule(body)
                    elif parsed.path == "/api/tasks/schedules/delete":
                        res = backend.delete_task_schedule(body)
                    else:
                        res = backend.run_task_schedule_now(body)
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path in (
                "/api/workspace/write",
                "/api/workspace/mkdir",
                "/api/workspace/grants/save",
                "/api/workspace/grants/revoke",
                "/api/workspace/ingest",
            ):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 2_200_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    op_user = getattr(self, "_web_user", "boss") or "boss"
                    if parsed.path == "/api/workspace/write":
                        res = backend.write_workspace_file(str(body.get("bot") or ""), str(body.get("path") or ""), str(body.get("content") or ""), append=bool(body.get("append", False)), actor=op_user)
                    elif parsed.path == "/api/workspace/mkdir":
                        res = backend.mkdir_workspace(str(body.get("bot") or ""), str(body.get("folder") or ""), actor=op_user)
                    elif parsed.path == "/api/workspace/grants/save":
                        res = backend.save_workspace_grant(body, actor=op_user)
                    elif parsed.path == "/api/workspace/grants/revoke":
                        res = backend.revoke_workspace_grant(body, actor=op_user)
                    else:
                        res = backend.ingest_workspaces(bot=str(body.get("bot") or ""), force=bool(body.get("force", False)), actor=op_user)
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path in ("/api/pr/validate", "/api/pr/mirror-batch"):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 4_500_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    op_user = getattr(self, "_web_user", "boss") or "boss"
                    if parsed.path == "/api/pr/validate":
                        res = backend.validate_pr_submission(body)
                        return self._send_json(res, HTTPStatus.OK)
                    res = backend.mirror_pr_batch(body, actor=op_user)
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except FileNotFoundError as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.NOT_FOUND)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path in ("/api/cloud_sync/config", "/api/cloud_sync/test", "/api/cloud_sync/run"):
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 32_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    if parsed.path == "/api/cloud_sync/config":
                        res = backend.save_cloud_sync_config(body)
                    elif parsed.path == "/api/cloud_sync/test":
                        res = backend.test_cloud_sync(body)
                    else:
                        res = backend.run_cloud_sync(direction=str(body.get("direction") or "both"))
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path == "/api/vault/export":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 32_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    vbytes, _ = backend.export_encrypted_vault(
                        str(body.get("passphrase") or ""),
                        include_workspaces=bool(body.get("include_workspaces", True)),
                    )
                    fname = f"truemem_vault_{dt.date.today().isoformat()}.tmvault"
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{urllib.parse.quote(fname)}")
                    self.send_header("Content-Length", str(len(vbytes)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(vbytes)
                    return
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path == "/api/vault/restore":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length <= 0 or length > 155 * 1024 * 1024:
                        return self._send_json({"ok": False, "error": "加密备份文件大小无效或超限"}, HTTPStatus.BAD_REQUEST)
                    vbytes = self.rfile.read(length)
                    pw = urllib.parse.unquote(str(self.headers.get("X-Vault-Passphrase") or ""))
                    dry = str(self.headers.get("X-Dry-Run") or "").lower() in ("1", "true")
                    res = backend.restore_encrypted_vault(vbytes, pw, dry_run=dry)
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path == "/api/connectors/upload_chunk":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length <= 0 or length > 16 * 1024 * 1024:
                        return self._send_json({"ok": False, "error": "单片大小无效或超过 16MB"}, HTTPStatus.BAD_REQUEST)
                    cbytes = self.rfile.read(length)
                    res = backend.receive_upload_chunk(
                        upload_id=str(self.headers.get("X-Upload-Id") or ""),
                        filename=urllib.parse.unquote(str(self.headers.get("X-Filename") or "upload.zip")),
                        chunk_index=int(self.headers.get("X-Chunk-Index") or "0"),
                        total_chunks=int(self.headers.get("X-Total-Chunks") or "1"),
                        chunk_bytes=cbytes,
                        is_external_upload=str(self.headers.get("X-External-Upload") or "").lower() in ("1", "true", "yes"),
                    )
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path == "/api/connectors/scan":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 64_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    res = backend.start_connector_scan(
                        full=bool(body.get("full", False)),
                        sync_vault=bool(body.get("sync_vault", False)),
                    )
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path == "/api/connectors/custom_dir":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(min(length, 64_000)).decode("utf-8", errors="replace") if length > 0 else "{}"
                    body = json.loads(raw or "{}")
                    res = backend.manage_custom_dir(str(body.get("action") or ""), str(body.get("path") or ""))
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            if parsed.path == "/api/connectors/upload":
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    if length <= 0 or length > 155 * 1024 * 1024:
                        return self._send_json({"ok": False, "error": "文件大小无效或超过 150MB 网页上传上限"}, HTTPStatus.BAD_REQUEST)
                    ctype = str(self.headers.get("Content-Type") or "").lower()
                    raw_data = self.rfile.read(length)
                    if "application/json" in ctype:
                        body = json.loads(raw_data.decode("utf-8", errors="replace"))
                        fname = str(body.get("filename") or "upload.txt")
                        fbytes = str(body.get("content") or "").encode("utf-8")
                        is_ext = bool(body.get("is_external_upload", False))
                    else:
                        fname = urllib.parse.unquote(str(self.headers.get("X-Filename") or "upload.bin"))
                        is_ext = str(self.headers.get("X-External-Upload") or "").lower() in ("1", "true", "yes")
                        fbytes = raw_data
                    res = backend.upload_and_ingest_file(fname, fbytes, is_external_upload=is_ext)
                    return self._send_json(res, HTTPStatus.OK if res.get("ok") else HTTPStatus.BAD_REQUEST)
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.BAD_REQUEST)
            return self._send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    return TrueMemHandler


def find_free_port(preferred: int) -> int:
    for p in (preferred, preferred + 1, preferred + 2, 0):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", p))
                return s.getsockname()[1]
            except OSError:
                continue
    return preferred


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TrueMem · 真忆母仓 未来东方·琥珀珍宝馆本地控制台")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--vault-dir", type=Path, default=DEFAULT_VAULT_DIR)
    parser.add_argument("--ops-memory-dir", type=Path, default=DEFAULT_OPS_MEMORY_DIR)
    parser.add_argument("--open-browser", action="store_true", help="启动后自动用默认浏览器打开")
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    backend = TrueMemBackend(
        db_path=args.db_path,
        vault_dir=args.vault_dir,
        ops_memory_dir=args.ops_memory_dir,
    )
    backend.start_sleep_daemon(poll_interval_sec=60)
    port = find_free_port(args.port)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(backend))
    url = f"http://127.0.0.1:{port}/"
    print(f"[TrueMem] 光阴年轮主控台已启动：{url}", flush=True)
    if args.open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
