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
            sov_sha = ""
            try:
                from plugins.memory_chain.data_sovereignty import build_sovereign_export_manifest
                sov_mf = build_sovereign_export_manifest(self.db_path, self.ops_memory_dir, self.workspaces_dir)
                zf.writestr("sovereign_manifest.json", json.dumps(sov_mf, ensure_ascii=False, indent=2).encode("utf-8"))
                sov_sha = str(sov_mf.get("manifest_sha256") or "")
            except Exception:
                pass
            manifest = {
                "exported_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                "exported_by": "owner",
                "scope_agent": target_agent or "all",
                "session_count": len(records),
                "message_count": total_msgs,
                "sovereign_manifest_sha256": sov_sha,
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
            from core.public_url import resolve_public_base_url; pub_base = resolve_public_base_url(require_public=False, allow_local_default=True)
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
            from core.public_url import resolve_public_base_url; default_origin = resolve_public_base_url(require_public=False, allow_local_default=True)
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
                if wfs._is_private_rel_path(rel_s):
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

        if projects_done:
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


_LEGACY_HTML_PATH = Path(__file__).resolve().parent.parent / "apps" / "web" / "public" / "legacy_ui.html"
HTML_PAGE = _LEGACY_HTML_PATH.read_text(encoding="utf-8") if _LEGACY_HTML_PATH.is_file() else "<h1>TrueMem Legacy UI missing</h1>"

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
                self._web_user = "owner" if (str((getattr(self, "client_address", ("",)) or ("",))[0]) in ("127.0.0.1", "::1") and not self.headers.get("X-Forwarded-For")) else ""
                return True
            if path in ("/login", "/qa-sso", "/drop", "/manifest.json", "/favicon.ico", "/api/auth/status", "/api/auth/login", "/api/auth/setup", "/api/auth/logout"):
                return True
            if path == "/relay" or path.startswith(("/api/v1/", "/mcp", "/oauth/", "/.well-known/")):
                return True
            self._auth_via_bot_token = False
            if path.startswith(("/v1/relay/", "/v1/ecology/", "/v1/teams", "/v1/releases", "/v1/org/")):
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
                if path in ("/", "/index.html", "/console", "/ade", "/legacy_teams_widget.js", "/task_hall_person_panel.js", "/bots_view_compact.js", "/department_manager_widget.js", "/personal_transfer_widget.js", "/mobile_responsive_patch.css") or path.startswith("/assets/"):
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
                        web_user=getattr(self, "_web_user", ""), is_bot_token=getattr(self, "_auth_via_bot_token", False),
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
                if path in ("/", "/index.html", "/legacy"):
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
                    backend._append_ops_audit("workspace_download", agent=getattr(self, "_web_user", "") or "anonymous", path=path, detail=f"bot={bot_arg} file={data.get('path')}")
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
                    web_user=getattr(self, "_web_user", ""), is_bot_token=getattr(self, "_auth_via_bot_token", False),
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
                    op_user = getattr(self, "_web_user", "") or ""
                    if not op_user:
                        return self._send_json({"ok": False, "error": "unauthorized"}, HTTPStatus.UNAUTHORIZED)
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
                    op_user = getattr(self, "_web_user", "") or ""
                    if not op_user:
                        return self._send_json({"ok": False, "error": "unauthorized"}, HTTPStatus.UNAUTHORIZED)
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
