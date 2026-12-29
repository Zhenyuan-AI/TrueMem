#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
通用 M2 增量双轨多源客观摄取引擎 (ingest_raw_sources.py — V2.2)
纯 Python 3.12+ 标准库实现（配合 extract_dsh_zstd.mjs 流式读取多帧 .zstd），
源码零自然人姓名/本机用户名/业务关键词/固定盘符硬编码，全程 100% 外部只读。

核心升级（V2.2 商业级单一事实源 SSOT）：
1. SQLite 无损库 (knowledge/lossless_archive.db) 为单一事实源，双轨落库：
   - 无损对话原文轨 (messages + contentless CJK FTS5)：100% 脱敏原文，零截断；
   - Agent 行为元数据轨 (agent_traces)：6 大本地工具精确 Schema 抽取（tool_call / tool_error /
     skill_read / skill_inject / user_interrupt / context_compaction / llm_retry），敏感路径仅留元数据。
2. 文件级真增量游标 (checkpoints)：
   - ZIP / Markdown：按 (size, mtime_ns) 跳过未变更文件；
   - JSONL (WorkBuddy / Antigravity / OpenClaw)：按 (size, mtime_ns, 4KB header_sha256, last_byte_offset)
     从末尾 \n 边界真增量续读，截断/轮转自动重置；WorkBuddy 强制跳过 file-history-snapshot；
   - SQLite (Codex / MemorySQL)：同时检测主库与 -wal 大小与 mtime_ns；
   - DSH .zstd：Python 先筛出变化文件再经 stdin 喂给 Node --ndjson，零变动时 0ms。
3. 精确去重：
   - MemorySQL 自动跳过已被 WorkBuddy / DSH 原生直采覆盖的重复会话；
   - OpenClaw .trajectory.jsonl 与同 UUID .jsonl 自动合并为单会话；
   - Antigravity 优先读取 transcript_full.jsonl（回退 transcript.jsonl）。
4. knowledge/raw_corpus.json 最终直接由 ArchiveStore.iter_all_sessions() 物化输出，确保增量跳过绝不丢记录。
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import html
import io
import json
import re
import sqlite3
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import pii_sanitizer as pii  # noqa: E402
import universal_connectors as uconn  # noqa: E402

DEFAULT_INBOX_DIR = REPO_ROOT / "inbox"
DEFAULT_OUTPUT_JSON = REPO_ROOT / "knowledge" / "raw_corpus.json"
DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DSH_SCRIPT = SCRIPTS_DIR / "extract_dsh_zstd.mjs"

FENCED_CODE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
TRACEBACK_RE = re.compile(r"(Traceback \(most recent call last\):[\s\S]{100,2000}?(?=\n\n|\Z))", re.MULTILINE)
HTML_TAG_RE = re.compile(r"<[^>]+>")
CHITCHAT_EXACT = {"1", "11", "111", "hi", "hello", "test", "ok", "好的", "嗯", "在吗", "你好", "谢谢", "继续", "开始", "确认"}
DISPATCH_NOISE_RE = re.compile(
    r"(<teammate-message|你是\s*Worker-|Do not create a new automation|cron:|heartbeat|subagent|自动巡检|后台定时任务|Explore codebase|Search for )",
    re.I,
)
SKILL_PATH_RE = re.compile(
    r"([A-Za-z0-9_.\-/\\]*(?:skills?[/\\][^/\\\s\"'`]+[/\\]SKILL\.md|SKILL\.md|AGENTS\.md|HOT_RULES\.md))",
    re.IGNORECASE,
)
EXIT_NONZERO_RE = re.compile(r"(?:Command exited with code|exit code[:\s]+)\s*([1-9]\d*)", re.IGNORECASE)


def sanitize_text(text: str) -> str:
    return pii.sanitize_text(text)


def strip_html(raw: str) -> str:
    txt = re.sub(r"<(script|style)[^>]*>[\s\S]*?</\1>", " ", raw, flags=re.I)
    txt = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", txt, flags=re.I)
    txt = HTML_TAG_RE.sub("", txt)
    txt = html.unescape(txt)
    txt = re.sub(r"[ \t]+", " ", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    return sanitize_text(txt.strip())


def compact_text(text: str, limit: int = 320) -> str:
    if not text:
        return ""
    t = FENCED_CODE_RE.sub(" [代码块] ", text)
    t = TRACEBACK_RE.sub(" [异常堆栈已过滤] ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = sanitize_text(t)
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def normalize_ts(val: Any) -> dt.datetime | None:
    if val is None or val == "":
        return None
    if isinstance(val, (int, float)):
        v = float(val)
        if v > 1e14:
            v /= 1e6
        elif v > 1e11:
            v /= 1e3
        if 1_500_000_000 <= v <= 2_200_000_000:
            try:
                return dt.datetime.fromtimestamp(v)
            except Exception:
                return None
        return None
    s = str(val).strip()
    if s.isdigit():
        return normalize_ts(int(s))
    s_norm = s.replace("Z", "+00:00").replace("/", "-")
    try:
        d = dt.datetime.fromisoformat(s_norm)
        return d.replace(tzinfo=None)
    except Exception:
        pass
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", s_norm)
    if m:
        try:
            return dt.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except Exception:
            return None
    return None


def strip_sender_wrapper(txt: str) -> str:
    t = re.sub(r"Sender \(untrusted metadata\):[\s\S]*?```\s*", "", txt)
    t = re.sub(r"<ADDITIONAL_METADATA>[\s\S]*?</ADDITIONAL_METADATA>", "", t)
    t = re.sub(r"<CONTEXT_SUMMARY>[\s\S]*?</CONTEXT_SUMMARY>", "", t)
    t = re.sub(r"<voice_instructions>[\s\S]*?</voice_instructions>", "", t)
    t = re.sub(r"<USER_SETTINGS_CHANGE>[\s\S]*?</USER_SETTINGS_CHANGE>", "", t)
    t = re.sub(r"<system-reminder[^>]*>[\s\S]*?</system-reminder>", "", t)
    return t.strip()


def extract_target_path(args_obj: Any) -> str:
    if not isinstance(args_obj, dict):
        return ""
    for key in ("path", "Path", "file_path", "filePath", "target_file", "TargetFile", "AbsolutePath", "file", "uri"):
        val = args_obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def extract_skill_name(text: str) -> str:
    if not text:
        return ""
    m = SKILL_PATH_RE.search(text)
    if not m:
        return ""
    matched = m.group(1).replace("\\", "/")
    parts = [p for p in matched.split("/") if p]
    if len(parts) >= 2 and parts[-1].lower() == "skill.md":
        return parts[-2]
    return parts[-1] if parts else matched


def parse_args_preview(raw_args: Any) -> tuple[dict[str, Any] | None, str]:
    if raw_args is None:
        return None, ""
    if isinstance(raw_args, dict):
        return raw_args, json.dumps(raw_args, ensure_ascii=False)
    s = str(raw_args)
    try:
        obj = json.loads(s)
        return (obj if isinstance(obj, dict) else None), s
    except Exception:
        return None, s


def is_noise_session(title: str, user_msgs: list[str], asst_msgs: list[str], is_subagent: bool) -> bool:
    if not user_msgs and not asst_msgs:
        return True
    joined_u = " ".join(user_msgs).strip()
    if len(joined_u) < 4 and len(" ".join(asst_msgs).strip()) < 40:
        return True
    if joined_u.lower() in CHITCHAT_EXACT and len(user_msgs) <= 2 and len(" ".join(asst_msgs)) < 200:
        return True
    if is_subagent and len(user_msgs) <= 1 and len(" ".join(asst_msgs)) < 120:
        return True
    return False


def make_distinct_title(prefix: str, titles: list[str], count: int) -> str:
    clean_ts: list[str] = []
    seen: set[str] = set()
    for t in titles:
        c = re.sub(r"^\[[^\]]+\]\s*", "", sanitize_text(t)).strip()
        c = compact_text(c, 22)
        if c and c not in CHITCHAT_EXACT and c.lower() not in seen:
            seen.add(c.lower())
            clean_ts.append(c)
        if len(clean_ts) >= 2:
            break
    if clean_ts:
        return f"{prefix} {' / '.join(clean_ts)} 等{count}条"
    return f"{prefix} 合并会话记录 ({count}条)"


def read_docx_bytes(raw_bytes: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as z:
            if "word/document.xml" not in z.namelist():
                return ""
            xml_data = z.read("word/document.xml")
        root = ET.fromstring(xml_data)
        texts: list[str] = []
        for elem in root.iter():
            if elem.tag.endswith("}p"):
                texts.append("\n")
            elif elem.tag.endswith("}t") and elem.text:
                texts.append(elem.text)
        return sanitize_text("".join(texts)).strip()
    except Exception:
        return ""


def split_markdown_sections(title_prefix: str, text: str, max_sections: int = 8) -> list[tuple[str, str]]:
    clean = sanitize_text(text)
    sections = re.split(r"\n(?=#{1,3}\s+)", clean)
    out: list[tuple[str, str]] = []
    for sec in sections:
        sec = sec.strip()
        if len(sec) < 80:
            continue
        lines = sec.splitlines()
        heading = lines[0].lstrip("#").strip()
        body = "\n".join(lines[1:]).strip() or sec
        if len(heading) > 48:
            heading = heading[:47] + "…"
        out.append((f"{title_prefix} · {heading}", body))
        if len(out) >= max_sections:
            break
    return out


def stat_sqlite_with_wal(db_path: Path) -> tuple[int, int, int, int]:
    st = db_path.stat()
    wal = Path(str(db_path) + "-wal")
    if wal.exists():
        wst = wal.stat()
        return st.st_size, st.st_mtime_ns, wst.st_size, wst.st_mtime_ns
    return st.st_size, st.st_mtime_ns, 0, 0


def verify_append_prefix(file_path: Path, cp: dict[str, Any] | None, cur_size: int) -> bool:
    """精确校验文件是否为纯尾部追加（兼容首次 <4KB 小文件后续追加的场景）。"""
    if not cp or cur_size <= int(cp["file_size"]) or int(cp["last_byte_offset"]) <= 0:
        return False
    prev_prefix_len = min(int(cp["file_size"]), 4096)
    if prev_prefix_len <= 0:
        return False
    return astore.compute_file_header_sha256(file_path, nbytes=prev_prefix_len) == cp["header_sha256"]


def read_jsonl_lines_incremental(
    file_path: Path,
    start_offset: int,
) -> tuple[list[tuple[int, str]], int]:
    """从指定字节偏移只读完整 \n 结尾行，返回 ([(byte_offset, line_str), ...], new_offset)。"""
    lines: list[tuple[int, str]] = []
    pos = max(0, int(start_offset))
    try:
        with file_path.open("rb") as fh:
            fh.seek(pos)
            while True:
                line_start = fh.tell()
                raw = fh.readline()
                if not raw:
                    break
                if not raw.endswith(b"\n"):
                    # 文件可能正被活跃 IDE 写入半行：本次不越过未换行尾部
                    break
                pos = fh.tell()
                text = raw.decode("utf-8", errors="replace").strip()
                if text:
                    lines.append((line_start, text))
    except OSError:
        return [], start_offset
    return lines, pos


def summarize_trace_counts(traces: list[dict[str, Any]]) -> tuple[int, int, int, int, int]:
    tool_calls = 0
    errors = 0
    skill_reads = 0
    interrupts = 0
    compactions = 0
    for tr in traces:
        tk = tr.get("trace_kind") or ""
        if tk in ("tool_call", "tool_call_args_only", "skill_read"):
            tool_calls += 1
        if tr.get("is_error"):
            errors += 1
        if tk in ("skill_read", "skill_inject") or tr.get("skill_name"):
            skill_reads += 1
        if tk == "user_interrupt":
            interrupts += 1
        if tk == "context_compaction":
            compactions += 1
    return tool_calls, errors, skill_reads, interrupts, compactions


def store_session_bundle(
    store: astore.ArchiveStore,
    *,
    session_id: str,
    title: str,
    source_platform: str,
    source_bucket: str,
    date_str: str,
    summary: str,
    detail_preview: str,
    messages: list[dict[str, Any]],
    traces: list[dict[str, Any]] | None = None,
    is_external_upload: bool = False,
    cwd: str = "",
    paths: list[str] | None = None,
    raw_refs: list[dict[str, Any]] | None = None,
    turns: int | None = None,
    weight: float = 1.5,
    source_file: str = "",
    extra_interrupts: int = 0,
    extra_compactions: int = 0,
) -> None:
    tr_list = traces or []
    tc, ec, sc, ic, cc = summarize_trace_counts(tr_list)
    store.upsert_session(
        session_id=session_id,
        source_platform=source_platform,
        source_bucket=source_bucket,
        date_str=date_str or "unknown",
        title=title,
        cwd=cwd,
        is_external_upload=is_external_upload,
        turn_count=max(1, int(turns if turns is not None else len(messages) or 1)),
        tool_call_count=tc,
        error_count=ec,
        skill_read_count=sc,
        interrupted_count=ic + extra_interrupts,
        compaction_count=cc + extra_compactions,
        summary=summary,
        detail_preview=detail_preview[:3000],
        paths=paths or [],
        raw_refs=raw_refs or [],
        weight=weight,
        source_file=source_file,
    )
    if messages:
        store.replace_session_messages(session_id, messages)
    if tr_list:
        store.replace_session_traces(session_id, tr_list)


def store_split_long_dialogue(
    store: astore.ArchiveStore,
    *,
    base_uid: str,
    session_name: str,
    source_platform: str,
    source_bucket: str,
    turns: list[dict[str, str]],
    paths: list[str] | None = None,
    source_file: str = "",
    traces: list[dict[str, Any]] | None = None,
    cwd: str = "",
    window_turns: int = 32,
    max_chunks: int = 60,
) -> int:
    """按日期边界与轮数窗口客观切分 >=50 轮超长会话，且将每片 100% 原文落库 messages 表。"""
    if not turns:
        return 0

    chunks: list[list[dict[str, str]]] = []
    cur: list[dict[str, str]] = []
    cur_date = ""
    for t in turns:
        ts_str = str(t.get("ts") or "")
        d = ts_str[:10].replace("/", "-") if len(ts_str) >= 10 else ""
        date_changed = bool(cur_date and d and d != cur_date and len(cur) >= 12)
        if cur and (len(cur) >= window_turns or date_changed):
            chunks.append(cur)
            cur = []
        if d:
            cur_date = d
        cur.append(t)
    if cur:
        chunks.append(cur)

    if len(chunks) > max_chunks:
        step = max(1, (len(chunks) + max_chunks - 1) // max_chunks)
        chunks = [[x for sub in chunks[i : i + step] for x in sub] for i in range(0, len(chunks), step)]

    short_sess = compact_text(session_name, 26)
    saved = 0
    for idx, ch in enumerate(chunks, start=1):
        u_msgs = [x["text"] for x in ch if x.get("role") == "user" and x.get("text")]
        a_msgs = [x["text"] for x in ch if x.get("role") == "assistant" and x.get("text")]
        if not u_msgs and not a_msgs:
            continue

        dates = [str(x.get("ts") or "")[:10].replace("/", "-") for x in ch if len(str(x.get("ts") or "")) >= 10]
        d_start = dates[0] if dates else "unknown"
        d_end = dates[-1] if dates else d_start
        date_str = d_end if d_end != "unknown" else d_start

        first_u = next(
            (u for u in u_msgs if len(u.strip()) >= 10 and u.strip().lower() not in CHITCHAT_EXACT),
            u_msgs[0] if u_msgs else short_sess,
        )
        first_line = first_u.splitlines()[0].strip() if first_u else short_sess
        topic_hint = compact_text(first_line, 36)
        last_u = u_msgs[-1] if len(u_msgs) > 1 else ""
        last_a = a_msgs[-1] if a_msgs else ""

        u_digest = "\n".join(f"- {compact_text(u, 220)}" for u in u_msgs[:6])
        a_digest = compact_text(last_a, 1100)
        summary = f"问：{compact_text(first_u, 180)}" + (f" | 答：{compact_text(last_a, 180)}" if last_a else "")
        detail = (
            f"【长会话切片】{short_sess} (#{idx}/{len(chunks)})\n"
            f"【日期区间】{d_start} ~ {d_end}｜【片段轮数】{len(ch)}\n\n"
            f"【用户发问摘录】\n{u_digest or compact_text(first_u, 600)}\n"
            + (f"\n【收尾发问】{compact_text(last_u, 300)}\n" if last_u and last_u != first_u else "")
            + (f"\n【关键回应】\n{a_digest}" if a_digest else "")
        )
        msg_rows = [
            {"turn_no": i, "role": m.get("role", "user"), "ts": str(m.get("ts") or ""), "content": m.get("text", "")}
            for i, m in enumerate(ch, start=1)
        ]
        # 仅将整会话 traces 挂在最后一片避免重复计数
        chunk_traces = traces if (traces and idx == len(chunks)) else None
        store_session_bundle(
            store,
            session_id=f"{base_uid}_p{idx:02d}",
            title=f"[{short_sess} · {date_str}#{idx}] {topic_hint}",
            source_platform=source_platform,
            source_bucket=source_bucket,
            date_str=date_str,
            summary=summary,
            detail_preview=detail[:2800],
            messages=msg_rows,
            traces=chunk_traces,
            is_external_upload=False,
            cwd=cwd,
            paths=paths,
            turns=len(ch),
            weight=round(min(3.8, 1.6 + len(ch) * 0.05), 2),
            source_file=source_file,
        )
        saved += 1
    return saved


# ---------------- 1. Google Takeout 增量解析器 ----------------
def ingest_google_activity_html(
    store: astore.ArchiveStore,
    raw_html: str,
    source_name: str,
    bucket: str,
    source_file: str,
    stats: dict[str, Any],
) -> None:
    chunks = raw_html.split('<div class="outer-cell')[1:]
    raw_entries: list[dict[str, str]] = []
    visited_count = 0

    for idx, ch in enumerate(chunks):
        txt = strip_html("<div" + ch)
        if len(txt) < 25:
            continue
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        query = lines[1] if len(lines) > 1 and lines[0] in ("AI Mode", "Developers", "Gemini Apps", "Search") else lines[0]
        if re.match(r"^Visited\s+https?://", query, re.I):
            visited_count += 1
            continue
        query = re.sub(r"^(Searched for|Prompted|Live Prompt|Viewed)\s*", "", query).strip()
        if query.lower() in CHITCHAT_EXACT and len(txt) < 160:
            continue
        m_date = re.search(r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},\s+\d{4}", txt)
        date_str = "unknown"
        if m_date:
            try:
                date_str = dt.datetime.strptime(m_date.group(0), "%b %d, %Y").strftime("%Y-%m-%d")
            except Exception:
                pass
        raw_entries.append({"idx": str(idx), "query": query, "txt": txt, "date": date_str})

    stats["visited_filtered"] = stats.get("visited_filtered", 0) + visited_count
    stats["activity_raw"] = stats.get("activity_raw", 0) + len(chunks)

    by_month: dict[str, list[dict[str, str]]] = defaultdict(list)
    long_kept = 0
    for ent in raw_entries:
        q = ent["query"]
        txt = ent["txt"]
        if len(txt) >= 1100 and long_kept < 220:
            long_kept += 1
            uid = f"gact_{hashlib.md5((source_name + ent['idx'] + q).encode()).hexdigest()[:10]}"
            store_session_bundle(
                store,
                session_id=uid,
                title=f"[{source_name}] {compact_text(q, 52)}",
                source_platform=source_name,
                source_bucket=bucket,
                date_str=ent["date"],
                summary=compact_text(txt, 280),
                detail_preview=txt[:2800],
                messages=[{"turn_no": 1, "role": "user", "ts": ent["date"], "content": txt}],
                is_external_upload=False,
                paths=[f"Takeout/My Activity/{source_name}/MyActivity.html"],
                turns=1,
                weight=2.6 if len(txt) > 1500 else 2.0,
                source_file=source_file,
            )
            stats["kept"] += 1
        else:
            ym = ent["date"][:7] if ent["date"] != "unknown" else "unknown"
            by_month[ym].append(ent)

    for ym, grp in sorted(by_month.items()):
        if len(grp) <= 3:
            for ent in grp:
                uid = f"gact_{hashlib.md5((source_name + ent['idx'] + ent['query']).encode()).hexdigest()[:10]}"
                store_session_bundle(
                    store,
                    session_id=uid,
                    title=f"[{source_name}] {compact_text(ent['query'], 52)}",
                    source_platform=source_name,
                    source_bucket=bucket,
                    date_str=ent["date"],
                    summary=compact_text(ent["txt"], 260),
                    detail_preview=ent["txt"][:2200],
                    messages=[{"turn_no": 1, "role": "user", "ts": ent["date"], "content": ent["txt"]}],
                    is_external_upload=False,
                    paths=[f"Takeout/My Activity/{source_name}/MyActivity.html"],
                    turns=1,
                    weight=1.6,
                    source_file=source_file,
                )
                stats["kept"] += 1
        else:
            for bidx in range(0, len(grp), 25):
                sub = grp[bidx : bidx + 25]
                part_no = bidx // 25 + 1
                titles = [e["query"] for e in sub]
                refs = [{"title": compact_text(e["query"], 56), "date": e["date"], "source": source_name, "summary": compact_text(e["txt"], 95)} for e in sub]
                suffix = f"#{part_no}" if len(grp) > 25 else ""
                uid = f"gact_grp_{hashlib.md5((source_name + ym + str(part_no)).encode()).hexdigest()[:10]}"
                msg_rows = [
                    {"turn_no": i, "role": "user", "ts": e["date"], "content": e["txt"]}
                    for i, e in enumerate(sub, start=1)
                ]
                store_session_bundle(
                    store,
                    session_id=uid,
                    title=make_distinct_title(f"[{source_name} · {ym}{suffix}]", titles, len(sub)),
                    source_platform=source_name,
                    source_bucket=bucket,
                    date_str=sub[0]["date"],
                    summary=" | ".join(compact_text(t, 45) for t in titles[:4]),
                    detail_preview="\n".join(f"- [{e['date']}] {compact_text(e['query'], 70)}：{compact_text(e['txt'], 120)}" for e in sub),
                    messages=msg_rows,
                    is_external_upload=False,
                    paths=[f"Takeout/My Activity/{source_name}/MyActivity.html"],
                    raw_refs=refs,
                    turns=len(sub),
                    weight=round(min(3.2, 1.4 + len(sub) * 0.08), 2),
                    source_file=source_file,
                )
                stats["kept"] += len(sub)


def ingest_keep_json(store: astore.ArchiveStore, fn: str, raw_bytes: bytes, source_file: str, stats: dict[str, Any]) -> None:
    try:
        d = json.loads(raw_bytes.decode("utf-8", "replace"))
    except Exception:
        return
    if d.get("isTrashed"):
        return
    title = sanitize_text(str(d.get("title") or Path(fn).stem))
    parts = []
    if d.get("textContent"):
        parts.append(str(d["textContent"]))
    for ann in d.get("annotations") or []:
        parts.append(f"- {ann.get('title','')}: {ann.get('description','')} ({ann.get('url','')})")
    for li in d.get("listContent") or []:
        if li.get("text"):
            parts.append(f"- {li['text']}")
    body = sanitize_text("\n".join(parts)).strip()
    if len(body) < 15:
        return
    dt_obj = normalize_ts(d.get("userEditedTimestampUsec") or d.get("createdTimestampUsec"))
    date_str = dt_obj.strftime("%Y-%m-%d") if dt_obj else "unknown"
    stats["kept"] += 1
    store_session_bundle(
        store,
        session_id="keep_" + hashlib.md5(fn.encode()).hexdigest()[:10],
        title=f"[Google Keep] {title}",
        source_platform="Google Keep",
        source_bucket="Drive & Keep & YouTube",
        date_str=date_str,
        summary=compact_text(body, 280),
        detail_preview=body[:2800],
        messages=[{"turn_no": 1, "role": "document", "ts": date_str, "content": body}],
        is_external_upload=True,
        paths=[fn],
        weight=2.2,
        source_file=source_file,
    )


def process_takeout_entry(store: astore.ArchiveStore, fn: str, raw_bytes: bytes, source_file: str, stats: dict[str, Any]) -> None:
    low = fn.lower()
    if fn.startswith("Takeout/NotebookLM/") and not fn.endswith("metadata.json"):
        parts = fn.split("/")
        nb_name = sanitize_text(parts[2] if len(parts) > 2 else "NotebookLM")
        kind = parts[3] if len(parts) > 3 else "File"
        stem = sanitize_text(Path(fn).stem)

        if len(raw_bytes) > 700_000:
            text_preview = strip_html(raw_bytes[:60_000].decode("utf-8", "replace"))
            store_session_bundle(
                store,
                session_id="nlm_big_" + hashlib.md5(fn.encode()).hexdigest()[:10],
                title=f"[NotebookLM · {nb_name}] {stem} ({len(raw_bytes)//1024}KB 语料底稿)",
                source_platform=f"NotebookLM/{nb_name}",
                source_bucket="NotebookLM",
                date_str="unknown",
                summary=f"外部上传语料（{kind}，约 {len(raw_bytes)//1024}KB），首段预览：" + compact_text(text_preview, 200),
                detail_preview=f"归属笔记本：{nb_name}\n类型：{kind}\n体积：{len(raw_bytes):,} 字节\n节选：\n{text_preview[:1800]}",
                messages=[{"turn_no": 1, "role": "document", "ts": "", "content": text_preview}],
                is_external_upload=True,
                paths=[fn],
                weight=2.2,
                source_file=source_file,
            )
            stats["kept"] += 1
            return

        raw_text = raw_bytes.decode("utf-8", "replace")
        clean_txt = strip_html(raw_text) if low.endswith(".html") else sanitize_text(raw_text)
        if len(clean_txt) < 40:
            return

        if kind == "Artifacts" and low.endswith(".md") and len(clean_txt) > 3500:
            for sidx, (stitle, sbody) in enumerate(split_markdown_sections(f"[NotebookLM 章节] {stem}", clean_txt, max_sections=6)):
                store_session_bundle(
                    store,
                    session_id="nlm_sec_" + hashlib.md5((fn + str(sidx)).encode()).hexdigest()[:10],
                    title=stitle,
                    source_platform=f"NotebookLM/{nb_name}",
                    source_bucket="NotebookLM",
                    date_str="unknown",
                    summary=compact_text(sbody, 260),
                    detail_preview=sbody[:2400],
                    messages=[{"turn_no": 1, "role": "document", "ts": "", "content": sbody}],
                    is_external_upload=True,
                    paths=[fn],
                    weight=2.6,
                    source_file=source_file,
                )
                stats["kept"] += 1

        store_session_bundle(
            store,
            session_id="nlm_" + hashlib.md5(fn.encode()).hexdigest()[:10],
            title=f"[NotebookLM · {nb_name}] {stem}",
            source_platform=f"NotebookLM/{nb_name}",
            source_bucket="NotebookLM",
            date_str="unknown",
            summary=compact_text(clean_txt, 280),
            detail_preview=clean_txt[:2800],
            messages=[{"turn_no": 1, "role": "document", "ts": "", "content": clean_txt}],
            is_external_upload=True,
            paths=[fn],
            weight=2.8 if kind in ("Artifacts", "Chat History", "Notes") else 2.0,
            source_file=source_file,
        )
        stats["kept"] += 1

    elif "/keep/" in low and low.endswith(".json"):
        ingest_keep_json(store, fn, raw_bytes, source_file, stats)

    elif fn == "Takeout/Gemini/gemini_scheduled_actions_data.html":
        raw_html = raw_bytes.decode("utf-8", "replace")
        for blk in re.split(r"<b>Name:</b>", raw_html)[1:]:
            clean_b = strip_html("Name:" + blk)
            first_line = clean_b.splitlines()[0].replace("Name:", "").strip()
            store_session_bundle(
                store,
                session_id="gem_sched_" + hashlib.md5(first_line.encode()).hexdigest()[:8],
                title=f"[Gemini Scheduled] {sanitize_text(first_line)}",
                source_platform="Gemini Scheduled Actions",
                source_bucket="Gemini & AI Mode",
                date_str="unknown",
                summary=compact_text(clean_b, 280),
                detail_preview=clean_b[:2600],
                messages=[{"turn_no": 1, "role": "document", "ts": "", "content": clean_b}],
                is_external_upload=False,
                paths=[fn],
                weight=2.8,
                source_file=source_file,
            )
            stats["kept"] += 1

    elif fn.startswith("Takeout/Gemini in Workspace/") and low.endswith(".txt"):
        txt = sanitize_text(raw_bytes.decode("utf-8", "replace"))
        store_session_bundle(
            store,
            session_id="gem_ws_" + hashlib.md5(fn.encode()).hexdigest()[:8],
            title=f"[Gemini Workspace] {Path(fn).stem}",
            source_platform="Gemini Workspace",
            source_bucket="Gemini & AI Mode",
            date_str="unknown",
            summary=compact_text(txt, 260),
            detail_preview=txt[:1800],
            messages=[{"turn_no": 1, "role": "document", "ts": "", "content": txt}],
            is_external_upload=False,
            paths=[fn],
            weight=1.6,
            source_file=source_file,
        )
        stats["kept"] += 1

    elif fn.startswith("Takeout/My Activity/Gemini Apps/") and low.endswith((".md", ".txt")):
        txt = sanitize_text(raw_bytes.decode("utf-8", "replace"))
        if len(txt) >= 60:
            store_session_bundle(
                store,
                session_id="gem_att_" + hashlib.md5(fn.encode()).hexdigest()[:10],
                title=f"[Gemini Apps 附件] {sanitize_text(Path(fn).stem)}",
                source_platform="Gemini Apps",
                source_bucket="Gemini & AI Mode",
                date_str="unknown",
                summary=compact_text(txt, 280),
                detail_preview=txt[:2800],
                messages=[{"turn_no": 1, "role": "document", "ts": "", "content": txt}],
                is_external_upload=False,
                paths=[fn],
                weight=2.6,
                source_file=source_file,
            )
            stats["kept"] += 1

    elif fn.startswith("Takeout/My Activity/Gemini Apps/") and low.endswith(".docx"):
        txt = read_docx_bytes(raw_bytes)
        if txt:
            store_session_bundle(
                store,
                session_id="gem_docx_" + hashlib.md5(fn.encode()).hexdigest()[:10],
                title=f"[Gemini Apps 文档] {sanitize_text(Path(fn).stem)}",
                source_platform="Gemini Apps",
                source_bucket="Gemini & AI Mode",
                date_str="unknown",
                summary=compact_text(txt, 280),
                detail_preview=txt[:2800],
                messages=[{"turn_no": 1, "role": "document", "ts": "", "content": txt}],
                is_external_upload=False,
                paths=[fn],
                weight=2.6,
                source_file=source_file,
            )
            stats["kept"] += 1

    elif fn in (
        "Takeout/My Activity/Gemini Apps/MyActivity.html",
        "Takeout/My Activity/AI Mode/MyActivity.html",
        "Takeout/My Activity/Developers/MyActivity.html",
    ):
        pname = "Gemini Apps" if "Gemini Apps" in fn else ("AI Mode" if "AI Mode" in fn else "Google Developers")
        ingest_google_activity_html(store, raw_bytes.decode("utf-8", "replace"), pname, "Gemini & AI Mode", source_file, stats)


def ingest_google_takeout_all(
    store: astore.ArchiveStore,
    inbox_dir: Path,
    force: bool = False,
    stats: dict[str, Any] | None = None,
    *,
    full: bool | None = None,
    target_zip: Path | None = None,
) -> None:
    if full is not None:
        force = bool(full)
    if stats is None:
        stats = {"archives": [], "kept": 0, "skipped": 0}
    if target_zip is not None and Path(target_zip).exists():
        zip_list = [Path(target_zip)]
    else:
        if not inbox_dir.exists():
            return
        zip_list = sorted(inbox_dir.glob("takeout-*.zip"))
    seen_entry_paths: set[str] = set()
    for zp in zip_list:
        try:
            st = zp.stat()
        except OSError:
            continue
        source_key = f"takeout_zip::{zp.name}"
        cp = store.get_checkpoint(source_key)
        if not force and cp and cp["file_size"] == st.st_size and cp["mtime_ns"] == st.st_mtime_ns:
            stats["skipped"] = stats.get("skipped", 0) + 1
            continue

        stats["archives"].append(f"{zp.name} ({st.st_size // (1024 * 1024)}MB)")
        try:
            zf = zipfile.ZipFile(zp, "r")
        except Exception:
            stats["corrupted"] = stats.get("corrupted", 0) + 1
            continue

        store.delete_sessions_by_source_file(source_key)
        with zf:
            names = [i.filename.replace("\\", "/") for i in zf.infolist() if not i.is_dir()]
            drive_htmls: list[str] = []
            for fn in names:
                low = fn.lower()
                if "drive/google ai studio/" in low and not fn.endswith(".json"):
                    if fn in seen_entry_paths:
                        continue
                    seen_entry_paths.add(fn)
                    raw = zf.read(fn).decode("utf-8", "replace")
                    txt = raw
                    try:
                        obj = json.loads(raw)
                        parts = [str(ch["text"]) for ch in obj.get("chunkedPrompt", {}).get("chunks", []) or [] if ch.get("text")]
                        if parts:
                            txt = "\n".join(parts)
                    except Exception:
                        pass
                    store_session_bundle(
                        store,
                        session_id="aistudio_" + hashlib.md5(fn.encode()).hexdigest()[:10],
                        title=f"[Google AI Studio] {sanitize_text(Path(fn).name)}",
                        source_platform="Google AI Studio",
                        source_bucket="Drive & Keep & YouTube",
                        date_str="unknown",
                        summary=compact_text(txt, 260),
                        detail_preview=sanitize_text(txt[:2400]),
                        messages=[{"turn_no": 1, "role": "document", "ts": "", "content": txt}],
                        is_external_upload=True,
                        paths=[fn],
                        weight=2.2,
                        source_file=source_key,
                    )
                    stats["kept"] += 1
                elif "takeout/drive/" in low and low.endswith(".html"):
                    drive_htmls.append(Path(fn).name)
                elif any(
                    fn.startswith(p)
                    for p in (
                        "Takeout/NotebookLM/",
                        "Takeout/Gemini/",
                        "Takeout/Gemini in Workspace/",
                        "Takeout/My Activity/Gemini Apps/",
                        "Takeout/My Activity/AI Mode/",
                        "Takeout/My Activity/Developers/",
                    )
                ) or ("/keep/" in low and low.endswith(".json")):
                    if fn in seen_entry_paths:
                        continue
                    if low.endswith((".wav", ".png", ".jpg", ".jpeg", ".mp4", ".webp", ".zip")):
                        continue
                    seen_entry_paths.add(fn)
                    process_takeout_entry(store, fn, zf.read(fn), source_key, stats)

            if drive_htmls:
                body = "包含文件：\n" + "\n".join(f"- {x}" for x in sorted(drive_htmls))
                store_session_bundle(
                    store,
                    session_id="drive_html_" + hashlib.md5(zp.name.encode()).hexdigest()[:8],
                    title=f"[Google Drive] HTML 原型与页面文件集 ({len(drive_htmls)} 份)",
                    source_platform="Google Drive",
                    source_bucket="Drive & Keep & YouTube",
                    date_str="unknown",
                    summary=f"Google Drive 归档 HTML 文件共 {len(drive_htmls)} 份：" + "、".join(sorted(drive_htmls)[:8]),
                    detail_preview=body[:2400],
                    messages=[{"turn_no": 1, "role": "document", "ts": "", "content": body}],
                    is_external_upload=True,
                    paths=sorted(drive_htmls)[:12],
                    weight=2.0,
                    source_file=source_key,
                )
                stats["kept"] += 1

            yt_videos_csv = next((n for n in names if n.endswith("video metadata/videos.csv")), None)
            if yt_videos_csv and yt_videos_csv not in seen_entry_paths:
                seen_entry_paths.add(yt_videos_csv)
                raw_csv = zf.read(yt_videos_csv).decode("utf-8", "replace")
                vid_lines = []
                latest_d = "unknown"
                for r in csv.DictReader(io.StringIO(raw_csv)):
                    vtitle = sanitize_text(r.get("Video Title (Original)", ""))
                    vdate = (r.get("Video Publish Timestamp", "") or r.get("Video Create Timestamp", ""))[:10]
                    if vdate and (latest_d == "unknown" or vdate > latest_d):
                        latest_d = vdate
                    vdesc = compact_text(r.get("Video Description (Original)", ""), 120)
                    vid_lines.append(f"[{vdate}] {vtitle} — {vdesc}")
                if vid_lines:
                    store_session_bundle(
                        store,
                        session_id="yt_channel_videos",
                        title=f"[YouTube 频道] 已发布视频记录 ({len(vid_lines)} 条)",
                        source_platform="YouTube",
                        source_bucket="Drive & Keep & YouTube",
                        date_str=latest_d,
                        summary=compact_text(" | ".join(vid_lines), 280),
                        detail_preview="\n".join(vid_lines[:60]),
                        messages=[{"turn_no": 1, "role": "document", "ts": latest_d, "content": "\n".join(vid_lines)}],
                        is_external_upload=True,
                        paths=[yt_videos_csv],
                        turns=len(vid_lines),
                        weight=2.4,
                        source_file=source_key,
                    )
                    stats["kept"] += 1

            yt_subs_csv = next((n for n in names if n.endswith("subscriptions/subscriptions.csv")), None)
            if yt_subs_csv and yt_subs_csv not in seen_entry_paths:
                seen_entry_paths.add(yt_subs_csv)
                raw_subs = zf.read(yt_subs_csv).decode("utf-8", "replace")
                subs = [sanitize_text(r.get("Channel Title", "")) for r in csv.DictReader(io.StringIO(raw_subs)) if r.get("Channel Title")]
                if subs:
                    store_session_bundle(
                        store,
                        session_id="yt_subscriptions_radar",
                        title=f"[YouTube 订阅列表] {len(subs)} 个订阅频道",
                        source_platform="YouTube",
                        source_bucket="Drive & Keep & YouTube",
                        date_str="unknown",
                        summary=f"YouTube 订阅频道样本（共 {len(subs)} 个）：" + "、".join(subs[:18]),
                        detail_preview="抽样前 60 个订阅频道：\n" + "\n".join(f"- {c}" for c in subs[:60]),
                        messages=[{"turn_no": 1, "role": "document", "ts": "", "content": "\n".join(f"- {c}" for c in subs)}],
                        is_external_upload=True,
                        paths=[yt_subs_csv],
                        turns=len(subs),
                        weight=1.8,
                        source_file=source_key,
                    )
                    stats["kept"] += 1

        store.set_checkpoint(source_key, file_path=str(zp), file_size=st.st_size, mtime_ns=st.st_mtime_ns)
        store.commit()


# ---------------- 2. DeepSeek 导出包增量解析器 ----------------
def ingest_deepseek_archives(
    store: astore.ArchiveStore,
    inbox_dir: Path,
    force: bool = False,
    stats: dict[str, Any] | None = None,
    *,
    full: bool | None = None,
    target_zip: Path | None = None,
) -> None:
    if full is not None:
        force = bool(full)
    if stats is None:
        stats = {"archives": [], "raw": 0, "kept": 0, "filtered": 0, "skipped": 0}
    if target_zip is not None and Path(target_zip).exists():
        zip_list = [Path(target_zip)]
    else:
        if not inbox_dir.exists():
            return
        zip_list = sorted(inbox_dir.glob("*deepseek*.zip"))
    for zp in zip_list:
        try:
            st = zp.stat()
        except OSError:
            continue
        source_key = f"deepseek_zip::{zp.name}"
        cp = store.get_checkpoint(source_key)
        if not force and cp and cp["file_size"] == st.st_size and cp["mtime_ns"] == st.st_mtime_ns:
            stats["skipped"] = stats.get("skipped", 0) + 1
            continue

        stats["archives"].append(zp.name)
        try:
            zf = zipfile.ZipFile(zp, "r")
        except Exception:
            stats["corrupted"] = stats.get("corrupted", 0) + 1
            continue

        store.delete_sessions_by_source_file(source_key)
        with zf:
            for info in zf.infolist():
                if info.is_dir() or not (info.filename.startswith("chat_sessions/") and info.filename.endswith(".json")):
                    continue
                stats["raw"] += 1
                try:
                    with zf.open(info, "r") as fp:
                        data = json.load(fp)
                except Exception:
                    continue
                title = sanitize_text(str(data.get("title") or "").strip() or "(无标题)")
                dt_obj = normalize_ts(data.get("updated_at") or data.get("inserted_at"))
                date_str = dt_obj.strftime("%Y-%m-%d") if dt_obj else "unknown"
                turns: list[dict[str, str]] = []
                user_msgs, asst_msgs = [], []
                for msg in data.get("messages") or []:
                    role = str(msg.get("role") or "").upper()
                    parts = [
                        str(fr["content"]).strip()
                        for fr in (msg.get("fragments") or [])
                        if str(fr.get("type") or "").upper() != "THINK" and isinstance(fr.get("content"), str) and fr["content"].strip()
                    ]
                    text = "\n".join(parts).strip()
                    if text:
                        rlow = "user" if role == "USER" else "assistant"
                        ts_m = normalize_ts(msg.get("inserted_at")) or dt_obj
                        ts_str = ts_m.strftime("%Y-%m-%d %H:%M:%S") if ts_m else (date_str + " 00:00:00")
                        turns.append({"role": rlow, "ts": ts_str, "text": text})
                        (user_msgs if rlow == "user" else asst_msgs).append(text)
                if is_noise_session(title, user_msgs, asst_msgs, False):
                    stats["filtered"] += 1
                    continue

                base_uid = "ds_" + str(data.get("id") or hashlib.md5(info.filename.encode()).hexdigest()[:10])
                if len(turns) >= 50:
                    cnt = store_split_long_dialogue(
                        store,
                        base_uid=base_uid,
                        session_name=title,
                        source_platform="DeepSeek",
                        source_bucket="DeepSeek",
                        turns=turns,
                        paths=[f"{zp.name}/{info.filename}"],
                        source_file=source_key,
                    )
                    if cnt:
                        stats["kept"] += 1
                        stats["long_split"] = stats.get("long_split", 0) + cnt
                        continue

                u_core = user_msgs[0] if user_msgs else title
                if len(user_msgs) > 1:
                    u_core += " || 后续: " + user_msgs[-1]
                a_core = asst_msgs[-1] if asst_msgs else ""
                u_sum = compact_text(u_core, 240)
                a_sum = compact_text(a_core, 260)
                msg_rows = [
                    {"turn_no": i, "role": t["role"], "ts": t["ts"], "content": t["text"]}
                    for i, t in enumerate(turns, start=1)
                ]
                store_session_bundle(
                    store,
                    session_id=base_uid,
                    title=title,
                    source_platform="DeepSeek",
                    source_bucket="DeepSeek",
                    date_str=date_str,
                    summary=f"问：{u_sum}\n答：{a_sum}",
                    detail_preview=f"【日期】{date_str}｜【轮数】{len(turns)}\n\n【核心发问】\n{compact_text(u_core, 1000)}\n\n【关键结论】\n{compact_text(a_core, 1400)}",
                    messages=msg_rows,
                    is_external_upload=False,
                    paths=[f"{zp.name}/{info.filename}"],
                    turns=len(turns),
                    weight=round(min(4.0, 1.0 + len(turns) * 0.12), 2),
                    source_file=source_key,
                )
                stats["kept"] += 1

        store.set_checkpoint(source_key, file_path=str(zp), file_size=st.st_size, mtime_ns=st.st_mtime_ns)
        store.commit()


# ---------------- 3. Inbox 长对话 Markdown 增量解析器 ----------------
def ingest_inbox_long_markdowns(store: astore.ArchiveStore, inbox_dir: Path, force: bool, stats: dict[str, Any]) -> set[str]:
    parsed_stems: set[str] = set()
    if not inbox_dir.exists():
        return parsed_stems

    turn_split_re = re.compile(r"\n---\n\n### (USER|ASSISTANT) · (\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2})\n\n")
    for md_path in sorted(inbox_dir.glob("*.md")):
        try:
            st = md_path.stat()
            if st.st_size < 100_000:
                continue
        except OSError:
            continue

        stem = sanitize_text(md_path.stem)
        parsed_stems.add(stem)
        source_key = f"inbox_md::{md_path.name}"
        cp = store.get_checkpoint(source_key)
        if not force and cp and cp["file_size"] == st.st_size and cp["mtime_ns"] == st.st_mtime_ns:
            stats["skipped"] = stats.get("skipped", 0) + 1
            continue

        txt = sanitize_text(md_path.read_text(encoding="utf-8", errors="replace"))
        parts = turn_split_re.split(txt)
        turns: list[dict[str, str]] = []
        for i in range(1, len(parts) - 2, 3):
            role = parts[i].lower()
            ts = parts[i + 1]
            body = parts[i + 2].strip()
            if body:
                turns.append({"role": role, "ts": ts, "text": body})
        if len(turns) < 10:
            continue

        store.delete_sessions_by_source_file(source_key)
        uid_prefix = "mdlong_" + hashlib.md5(stem.encode("utf-8")).hexdigest()[:8]
        cnt = store_split_long_dialogue(
            store,
            base_uid=uid_prefix,
            session_name=stem,
            source_platform="WorkBuddy/LongTranscript",
            source_bucket="WorkBuddy",
            turns=turns,
            paths=[sanitize_text(str(md_path))],
            source_file=source_key,
            window_turns=30,
            max_chunks=70,
        )
        stats["long_md_files"] = stats.get("long_md_files", 0) + 1
        stats["long_md_cards"] = stats.get("long_md_cards", 0) + cnt
        store.set_checkpoint(source_key, file_path=str(md_path), file_size=st.st_size, mtime_ns=st.st_mtime_ns)
        store.commit()
    return parsed_stems


# ---------------- 4. MemorySQL 增量解析器（自动剔除 WorkBuddy/DSH 重叠） ----------------
def ingest_memorysql(
    store: astore.ArchiveStore,
    memorysql_db: Path,
    skip_titles: set[str],
    skip_agent_types: set[str],
    force: bool,
    stats: dict[str, Any],
) -> None:
    if not memorysql_db.exists():
        return
    try:
        db_size, db_mtime, wal_size, wal_mtime = stat_sqlite_with_wal(memorysql_db)
    except OSError:
        return

    source_key = "sqlite::memorysql"
    cp = store.get_checkpoint(source_key)
    if (
        not force
        and cp
        and cp["file_size"] == db_size
        and cp["mtime_ns"] == db_mtime
        and cp["wal_size"] == wal_size
        and cp["wal_mtime_ns"] == wal_mtime
    ):
        stats["skipped"] = stats.get("skipped", 0) + 1
        return

    try:
        conn = sqlite3.connect(f"file:{memorysql_db.as_posix()}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
    except Exception:
        return

    store.delete_sessions_by_source_file(source_key)
    try:
        cur = conn.cursor()
        proj_map = {
            int(r["id"]): (sanitize_text(str(r["name"] or "")), sanitize_text(str(r["path"] or "")))
            for r in cur.execute("SELECT id, name, path FROM projects WHERE deleted = 0")
        }

        # 1. Memories (100% 保留，按 project + month 聚合)
        mem_buckets: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
        for row in cur.execute("SELECT id, kind, content, project_id, updated_at FROM memories WHERE deleted = 0 ORDER BY id DESC"):
            stats["memories_raw"] += 1
            content = sanitize_text(str(row["content"] or "").strip())
            if not content:
                continue
            dt_obj = normalize_ts(row["updated_at"])
            dstr = dt_obj.strftime("%Y-%m-%d") if dt_obj else "unknown"
            ym = dstr[:7] if dstr != "unknown" else "unknown"
            pid = row["project_id"]
            pname, ppath = proj_map.get(int(pid), ("全局", "")) if pid is not None else ("全局", "")
            mem_buckets[(pname or "全局", ym)].append(
                {"id": str(row["id"]), "date": dstr, "kind": str(row["kind"] or "note"), "project": pname or "全局", "path": ppath, "content": content}
            )
            stats["memories_kept"] += 1

        for (pname, ym), mlist in sorted(mem_buckets.items()):
            dates = sorted(m["date"] for m in mlist if m["date"] != "unknown")
            paths = list(dict.fromkeys(m["path"] for m in mlist if m["path"]))[:4]
            uid = "msql_mem_" + hashlib.md5(f"{pname}:{ym}".encode()).hexdigest()[:10]
            msg_rows = [
                {"turn_no": i, "role": "memory", "ts": m["date"], "content": f"[{m['kind']}] {m['content']}"}
                for i, m in enumerate(mlist, start=1)
            ]
            store_session_bundle(
                store,
                session_id=uid,
                title=f"[MemorySQL 记忆 · {pname} · {ym}] ({len(mlist)} 条)",
                source_platform="MemorySQL/Memories",
                source_bucket="DSH & Claude & Codex",
                date_str=dates[-1] if dates else "unknown",
                summary=" | ".join(compact_text(m["content"], 75) for m in mlist[:3]),
                detail_preview="\n".join(f"- [{m['date']} · #{m['id']} · {m['kind']}] {m['content']}" for m in mlist[:35]),
                messages=msg_rows,
                is_external_upload=False,
                paths=paths,
                turns=len(mlist),
                weight=round(min(3.6, 1.5 + len(mlist) * 0.1), 2),
                source_file=source_key,
            )

        # 2. Sessions (跳过已被原生直采的 workbuddy / dsh 重叠，零双份冗余)
        sess_rows = cur.execute(
            "SELECT id, agent_type, project_id, cwd, started_at, ended_at, last_message_at, updated_at, title, summary, is_subagent "
            "FROM sessions WHERE deleted = 0 ORDER BY COALESCE(last_message_at, ended_at, started_at, updated_at) DESC"
        ).fetchall()
        mcur = conn.cursor()

        for srow in sess_rows:
            stats["sessions_raw"] += 1
            agent_type = str(srow["agent_type"] or "unknown").lower()
            if agent_type in skip_agent_types:
                stats["dedup_skipped"] = stats.get("dedup_skipped", 0) + 1
                continue

            sid = int(srow["id"])
            is_sub = bool(srow["is_subagent"])
            title = sanitize_text(str(srow["title"] or "").strip() or "(无标题)")
            summary = sanitize_text(str(srow["summary"] or "").strip())
            if title in skip_titles:
                stats["dedup_skipped"] = stats.get("dedup_skipped", 0) + 1
                continue

            pid = srow["project_id"]
            pname, ppath = proj_map.get(int(pid), ("", "")) if pid is not None else ("", "")
            cwd_clean = sanitize_text(str(srow["cwd"] or ""))
            proj_label = pname or (Path(ppath).name if ppath else "") or (Path(cwd_clean).name if cwd_clean else "default")
            dt_obj = normalize_ts(srow["last_message_at"] or srow["ended_at"] or srow["started_at"] or srow["updated_at"])
            date_str = dt_obj.strftime("%Y-%m-%d") if dt_obj else "unknown"

            user_msgs, asst_msgs = [], []
            msg_rows: list[dict[str, Any]] = []
            traces: list[dict[str, Any]] = []
            turn_idx = 0
            trace_seq = 0
            for mr in mcur.execute("SELECT role, content, tool_name FROM session_messages WHERE session_id = ? ORDER BY seq ASC", (sid,)):
                tname = str(mr["tool_name"] or "").strip()
                c = str(mr["content"] or "").strip()
                if tname:
                    # MemorySQL 工具行无 isError / meta，记为 tool_call_args_only（排除出错误率分母）
                    trace_seq += 1
                    sk = extract_skill_name(c)
                    traces.append(
                        {
                            "seq": trace_seq,
                            "trace_kind": "skill_read" if sk else "tool_call_args_only",
                            "tool_name": tname,
                            "target_path": "",
                            "skill_name": sk,
                            "is_error": False,
                            "args_preview": c[:512],
                            "source_file": str(memorysql_db),
                            "ts": date_str,
                        }
                    )
                    continue
                if not c:
                    continue
                role_low = str(mr["role"] or "").lower()
                if role_low in ("user", "assistant"):
                    turn_idx += 1
                    msg_rows.append({"turn_no": turn_idx, "role": role_low, "ts": date_str, "content": c})
                    (user_msgs if role_low == "user" else asst_msgs).append(c)

            if is_noise_session(title, user_msgs, asst_msgs, is_sub):
                stats["sessions_filtered"] += 1
                continue

            u_core = user_msgs[0] if user_msgs else title
            a_core = asst_msgs[-1] if asst_msgs else summary
            u_sum = compact_text(u_core, 240)
            a_sum = compact_text(a_core, 260)
            stats["sessions_kept"] += 1
            store_session_bundle(
                store,
                session_id=f"msql_s_{sid}",
                title=f"[{agent_type}] {compact_text(title, 54)}",
                source_platform=f"MemorySQL/{agent_type}",
                source_bucket="DSH & Claude & Codex",
                date_str=date_str,
                summary=f"问：{u_sum}\n答：{a_sum}",
                detail_preview=f"【会话 ID】#{sid}｜【工具】{agent_type}｜【项目】{proj_label}\n【路径】{ppath or cwd_clean}\n【对话轮数】{len(msg_rows)}\n\n【发问】{compact_text(u_core, 900)}\n\n【结论】{compact_text(a_core, 1200)}",
                messages=msg_rows,
                traces=traces,
                is_external_upload=False,
                cwd=cwd_clean,
                paths=[ppath or cwd_clean] if (ppath or cwd_clean) else [],
                turns=len(msg_rows),
                weight=round(min(3.8, 1.3 + len(msg_rows) * 0.05), 2),
                source_file=source_key,
            )
    finally:
        conn.close()

    store.set_checkpoint(
        source_key,
        file_path=str(memorysql_db),
        file_size=db_size,
        mtime_ns=db_mtime,
        wal_size=wal_size,
        wal_mtime_ns=wal_mtime,
    )
    store.commit()


# ---------------- 5. DSH .zstd 真增量解析器（Python 先过滤再调 Node） ----------------
def ingest_dsh_zstd(store: astore.ArchiveStore, dsh_dir: Path, force: bool, stats: dict[str, Any]) -> None:
    if not dsh_dir.exists() or not DSH_SCRIPT.exists():
        return

    all_files = sorted(dsh_dir.rglob("*.zstd"))
    stats["dsh_files"] = len(all_files)
    changed_files: list[tuple[Path, str, int, int]] = []
    for fp in all_files:
        try:
            st = fp.stat()
        except OSError:
            continue
        source_key = f"dsh_zstd::{hashlib.sha256(str(fp).lower().encode()).hexdigest()[:16]}"
        cp = store.get_checkpoint(source_key)
        if not force and cp and cp["file_size"] == st.st_size and cp["mtime_ns"] == st.st_mtime_ns:
            stats["dsh_skipped"] = stats.get("dsh_skipped", 0) + 1
            continue
        changed_files.append((fp, source_key, st.st_size, st.st_mtime_ns))

    if not changed_files:
        return

    file_meta_map = {str(fp): (skey, sz, mt) for fp, skey, sz, mt in changed_files}
    stdin_payload = "\n".join(str(fp) for fp, _, _, _ in changed_files)
    try:
        proc = subprocess.run(
            ["node", str(DSH_SCRIPT), "--files-stdin", "--ndjson"],
            input=stdin_payload,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except Exception:
        return

    if proc.returncode != 0:
        return

    parsed_files: set[str] = set()
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            s = json.loads(line)
        except Exception:
            continue
        raw_fp = str(s.get("raw_file") or "")
        meta = file_meta_map.get(raw_fp)
        if not meta:
            continue
        source_key, sz, mt = meta
        parsed_files.add(raw_fp)
        stats["dsh_parsed"] = stats.get("dsh_parsed", 0) + 1

        store.delete_sessions_by_source_file(source_key)
        stitle = sanitize_text(str(s.get("title", "")))
        sdate = str(s.get("date_str", "unknown"))
        tcnt = int(s.get("turn_count", 0))
        cwd_clean = sanitize_text(str(s.get("cwd", "")))
        turns = s.get("turns", [])
        traces = s.get("traces", [])
        if not turns and not traces:
            store.set_checkpoint(source_key, file_path=raw_fp, file_size=sz, mtime_ns=mt)
            continue

        u_first = next((t["text"] for t in turns if t.get("role") == "user"), stitle)
        a_last = next((t["text"] for t in reversed(turns) if t.get("role") == "assistant"), "")
        base_uid = f"dsh_{hashlib.md5((str(s.get('id', '')) + raw_fp).encode()).hexdigest()[:12]}"

        if tcnt >= 50 and "Workspace" not in stitle and int(s.get("delegationDepth", 0)) == 0:
            store_split_long_dialogue(
                store,
                base_uid=base_uid,
                session_name=stitle,
                source_platform="DSH/Zstd",
                source_bucket="DSH & Claude & Codex",
                turns=turns,
                paths=[str(s.get("file", ""))] if s.get("file") else [],
                source_file=source_key,
                traces=traces,
                cwd=cwd_clean,
            )
        else:
            msg_rows = [
                {"turn_no": i, "role": t.get("role", "user"), "ts": str(t.get("ts") or ""), "content": t.get("text", "")}
                for i, t in enumerate(turns, start=1)
            ]
            is_sub = int(s.get("delegationDepth", 0)) > 0 or bool(DISPATCH_NOISE_RE.search(stitle))
            store_session_bundle(
                store,
                session_id=base_uid,
                title=f"[DSH{'·子代理' if is_sub else ''}] {compact_text(stitle, 54)}",
                source_platform="DSH/Subagents" if is_sub else "DSH/Zstd",
                source_bucket="DSH & Claude & Codex",
                date_str=sdate,
                summary=f"问：{compact_text(u_first, 180)} | 答：{compact_text(a_last, 180)}",
                detail_preview=f"【DSH 会话】{stitle}｜【日期】{sdate}｜【轮数】{tcnt}\n\n{compact_text(u_first, 900)}\n\n{compact_text(a_last, 1200)}",
                messages=msg_rows,
                traces=traces,
                is_external_upload=False,
                cwd=cwd_clean,
                paths=[str(s.get("file", ""))] if s.get("file") else [],
                turns=max(1, tcnt),
                weight=1.4 if is_sub else round(min(3.6, 1.4 + tcnt * 0.04), 2),
                source_file=source_key,
            )
        store.set_checkpoint(source_key, file_path=raw_fp, file_size=sz, mtime_ns=mt)

    # 空/无消息 .zstd 也记录 checkpoint 避免下次重复解压
    for fp, source_key, sz, mt in changed_files:
        if str(fp) not in parsed_files:
            store.set_checkpoint(source_key, file_path=str(fp), file_size=sz, mtime_ns=mt)
    store.commit()


# ---------------- 6. Codex Desktop WAL-感知增量解析器（原生 interrupted / compaction） ----------------
def _extract_codex_text(raw_json: str) -> str:
    try:
        obj = json.loads(raw_json)
    except Exception:
        return ""
    if isinstance(obj.get("text"), str) and obj["text"].strip():
        return obj["text"].strip()
    parts = []
    for blk in obj.get("content") or []:
        if isinstance(blk, dict) and isinstance(blk.get("text"), str) and blk["text"].strip():
            parts.append(blk["text"].strip())
    return "\n".join(parts).strip()


def ingest_codex_local(store: astore.ArchiveStore, codex_dir: Path, force: bool, stats: dict[str, Any]) -> None:
    if not codex_dir.exists():
        return
    state_dbs = sorted(codex_dir.glob("state_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
    hist_dbs = sorted(codex_dir.glob("thread_history_*.sqlite"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not state_dbs or not hist_dbs:
        return

    sdb, hdb = state_dbs[0], hist_dbs[0]
    try:
        s_sz, s_mt, s_wsz, s_wmt = stat_sqlite_with_wal(sdb)
        h_sz, h_mt, h_wsz, h_wmt = stat_sqlite_with_wal(hdb)
    except OSError:
        return

    source_key = "sqlite::codex"
    sig_hash = hashlib.sha256(f"{s_sz}:{s_mt}:{s_wsz}:{s_wmt}:{h_sz}:{h_mt}:{h_wsz}:{h_wmt}".encode()).hexdigest()
    cp = store.get_checkpoint(source_key)
    if not force and cp and cp["header_sha256"] == sig_hash:
        stats["skipped"] = stats.get("skipped", 0) + 1
        return

    try:
        sconn = sqlite3.connect(f"file:{sdb.as_posix()}?mode=ro", uri=True)
        hconn = sqlite3.connect(f"file:{hdb.as_posix()}?mode=ro", uri=True)
        sconn.row_factory = sqlite3.Row
        hconn.row_factory = sqlite3.Row
    except Exception:
        return

    store.delete_sessions_by_source_file(source_key)
    try:
        threads = sconn.execute("SELECT id, created_at, updated_at, cwd, title FROM threads ORDER BY updated_at DESC").fetchall()

        # 原生 thread_turns 状态（interrupted / failed）
        turn_signals: dict[str, list[dict[str, Any]]] = defaultdict(list)
        try:
            for tr in hconn.execute("SELECT thread_id, turn_id, status, updated_at_ms FROM thread_turns WHERE status IN ('interrupted', 'failed')"):
                tid = str(tr["thread_id"])
                ts_dt = normalize_ts(tr["updated_at_ms"])
                ts_s = ts_dt.strftime("%Y-%m-%d %H:%M:%S") if ts_dt else ""
                if tr["status"] == "interrupted":
                    turn_signals[tid].append({"trace_kind": "user_interrupt", "tool_name": "codex_turn", "is_error": False, "ts": ts_s})
                else:
                    turn_signals[tid].append({"trace_kind": "turn_failed", "tool_name": "codex_turn", "is_error": True, "error_preview": "thread_turn status=failed", "ts": ts_s})
        except Exception:
            pass

        msgs_by_tid: dict[str, list[dict[str, Any]]] = defaultdict(list)
        traces_by_tid: dict[str, list[dict[str, Any]]] = defaultdict(list)

        for row in hconn.execute(
            "SELECT thread_id, item_type, item_json, created_at_ms FROM thread_items ORDER BY created_at_ms ASC, rollout_ordinal ASC"
        ):
            tid = str(row["thread_id"])
            itype = str(row["item_type"] or "")
            raw_j = str(row["item_json"] or "")
            ts_dt = normalize_ts(row["created_at_ms"])
            ts_s = ts_dt.strftime("%Y-%m-%d %H:%M:%S") if ts_dt else ""

            if itype in ("userMessage", "agentMessage"):
                txt = _extract_codex_text(raw_j)
                if txt:
                    msgs_by_tid[tid].append({"role": "user" if itype == "userMessage" else "assistant", "ts": ts_s, "content": txt})
            elif itype == "contextCompaction":
                traces_by_tid[tid].append(
                    {"trace_kind": "context_compaction", "tool_name": "codex", "is_error": False, "source_file": str(hdb), "ts": ts_s}
                )
            elif itype in ("commandExecution", "fileChange", "mcpToolCall", "webSearch", "subAgentActivity"):
                try:
                    obj = json.loads(raw_j)
                except Exception:
                    obj = {}
                if itype == "commandExecution":
                    cmd = str(obj.get("command") or obj.get("cmd") or "")
                    exit_code = obj.get("exitCode")
                    status = str(obj.get("status") or "").lower()
                    is_err = (exit_code is not None and int(exit_code) != 0) or status == "failed"
                    sk = extract_skill_name(cmd)
                    traces_by_tid[tid].append(
                        {
                            "trace_kind": "skill_read" if sk else ("tool_error" if is_err else "tool_call"),
                            "tool_name": "commandExecution",
                            "target_path": "",
                            "skill_name": sk,
                            "is_error": is_err,
                            "exit_code": int(exit_code) if exit_code is not None else None,
                            "args_preview": cmd[:512],
                            "error_preview": str(obj.get("aggregatedOutput") or "")[-512:] if is_err else "",
                            "source_file": str(hdb),
                            "ts": ts_s,
                        }
                    )
                elif itype == "mcpToolCall":
                    tname = f"{obj.get('server', 'mcp')}.{obj.get('tool', 'call')}"
                    status = str(obj.get("status") or "").lower()
                    is_err = status == "failed" or bool(obj.get("error"))
                    args_obj, args_prev = parse_args_preview(obj.get("arguments"))
                    tpath = extract_target_path(args_obj)
                    sk = extract_skill_name(tpath or args_prev)
                    traces_by_tid[tid].append(
                        {
                            "trace_kind": "skill_read" if sk else ("tool_error" if is_err else "tool_call"),
                            "tool_name": tname,
                            "target_path": tpath,
                            "skill_name": sk,
                            "is_error": is_err,
                            "args_preview": args_prev[:512],
                            "error_preview": str(obj.get("error") or "")[:1024] if is_err else "",
                            "source_file": str(hdb),
                            "ts": ts_s,
                        }
                    )
                elif itype == "fileChange":
                    changes = obj.get("changes") or []
                    tpath = str(changes[0].get("path") or "") if changes and isinstance(changes[0], dict) else str(obj.get("path") or "")
                    sk = extract_skill_name(tpath)
                    traces_by_tid[tid].append(
                        {
                            "trace_kind": "skill_read" if sk else "tool_call",
                            "tool_name": "fileChange",
                            "target_path": tpath,
                            "skill_name": sk,
                            "is_error": str(obj.get("status") or "").lower() == "failed",
                            "args_preview": tpath[:512],
                            "source_file": str(hdb),
                            "ts": ts_s,
                        }
                    )
                else:
                    traces_by_tid[tid].append(
                        {
                            "trace_kind": "tool_call",
                            "tool_name": itype,
                            "is_error": str(obj.get("status") or "").lower() == "failed",
                            "args_preview": raw_j[:256],
                            "source_file": str(hdb),
                            "ts": ts_s,
                        }
                    )

        for th in threads:
            stats["raw"] += 1
            tid = str(th["id"])
            title = sanitize_text(str(th["title"] or "").strip() or "(Codex 会话)")
            cwd_clean = sanitize_text(str(th["cwd"] or ""))
            dt_obj = normalize_ts(th["updated_at"] or th["created_at"])
            date_str = dt_obj.strftime("%Y-%m-%d") if dt_obj else "unknown"

            mlist = msgs_by_tid.get(tid, [])
            u_msgs = [m["content"] for m in mlist if m["role"] == "user"]
            a_msgs = [m["content"] for m in mlist if m["role"] == "assistant"]
            tlist = traces_by_tid.get(tid, []) + turn_signals.get(tid, [])
            if is_noise_session(title, u_msgs, a_msgs, False) and not tlist:
                stats["filtered"] += 1
                continue

            u_core = u_msgs[0] if u_msgs else title
            a_core = a_msgs[-1] if a_msgs else ""
            u_sum = compact_text(u_core, 240)
            a_sum = compact_text(a_core, 260)
            msg_rows = [{"turn_no": i, **m} for i, m in enumerate(mlist, start=1)]
            trace_rows = [{"seq": i, **tr} for i, tr in enumerate(tlist, start=1)]
            stats["kept"] += 1

            store_session_bundle(
                store,
                session_id=f"codex_{tid[:12]}",
                title=f"[Codex] {compact_text(title, 56)}",
                source_platform="Codex Desktop",
                source_bucket="Codex",
                date_str=date_str,
                summary=f"问：{u_sum}\n答：{a_sum}",
                detail_preview=f"【Codex 会话】{tid}｜【工作目录】{cwd_clean}\n【轮数】{len(msg_rows)}\n\n【发问】{compact_text(u_core, 900)}\n\n【结论】{compact_text(a_core, 1200)}",
                messages=msg_rows,
                traces=trace_rows,
                is_external_upload=False,
                cwd=cwd_clean,
                paths=[cwd_clean] if cwd_clean else [],
                turns=max(1, len(msg_rows)),
                weight=round(min(3.7, 1.4 + len(msg_rows) * 0.06), 2),
                source_file=source_key,
            )
    finally:
        sconn.close()
        hconn.close()

    store.set_checkpoint(
        source_key,
        file_path=str(hdb),
        file_size=h_sz,
        mtime_ns=h_mt,
        header_sha256=sig_hash,
        wal_size=h_wsz,
        wal_mtime_ns=h_wmt,
    )
    store.commit()


# ---------------- 7. OpenClaw 真增量解析器（.trajectory.jsonl 与 .jsonl 同 UUID 合并 + 无损 Markdown） ----------------
def ingest_openclaw_local(store: astore.ArchiveStore, oc_dir: Path, force: bool, stats: dict[str, Any]) -> None:
    if not oc_dir.exists():
        return

    # 1. 按 UUID 配对 .jsonl 与 .trajectory.jsonl
    pairs: dict[str, dict[str, Path]] = defaultdict(dict)
    for fp in sorted(oc_dir.rglob("*.jsonl")):
        if fp.name == "config-audit.jsonl":
            continue
        if fp.name.endswith(".trajectory.jsonl"):
            base_id = fp.name[: -len(".trajectory.jsonl")]
            pairs[base_id]["traj"] = fp
        else:
            base_id = fp.stem
            pairs[base_id]["main"] = fp

    for base_id, pdict in sorted(pairs.items()):
        main_fp = pdict.get("main")
        traj_fp = pdict.get("traj")
        primary_fp = main_fp or traj_fp
        if not primary_fp:
            continue

        try:
            m_st = main_fp.stat() if main_fp else None
            t_st = traj_fp.stat() if traj_fp else None
        except OSError:
            continue

        sig = f"{m_st.st_size if m_st else 0}:{m_st.st_mtime_ns if m_st else 0}:{t_st.st_size if t_st else 0}:{t_st.st_mtime_ns if t_st else 0}"
        sig_hash = hashlib.sha256(sig.encode()).hexdigest()
        source_key = f"openclaw_sess::{base_id}"
        cp = store.get_checkpoint(source_key)
        if not force and cp and cp["header_sha256"] == sig_hash:
            stats["skipped"] = stats.get("skipped", 0) + 1
            continue

        stats["raw"] += 1
        msg_rows: list[dict[str, Any]] = []
        traces: list[dict[str, Any]] = []
        u_msgs: list[str] = []
        a_msgs: list[str] = []
        first_ts = ""
        turn_no = 0
        trace_seq = 0

        if main_fp:
            try:
                with main_fp.open("r", encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        try:
                            obj = json.loads(line)
                        except Exception:
                            continue
                        t = obj.get("type")
                        ts_val = str(obj.get("ts") or obj.get("timestamp") or "")
                        if not first_ts and ts_val:
                            first_ts = ts_val
                        if t == "prompt.submitted":
                            pr = strip_sender_wrapper(str((obj.get("data") or {}).get("prompt") or "").strip())
                            if pr:
                                turn_no += 1
                                msg_rows.append({"turn_no": turn_no, "role": "user", "ts": ts_val[:19], "content": pr})
                                u_msgs.append(pr)
                        elif t == "model.completed":
                            texts = (obj.get("data") or {}).get("assistantTexts") or []
                            joined = "\n".join(str(x) for x in texts if x).strip()
                            if joined:
                                turn_no += 1
                                msg_rows.append({"turn_no": turn_no, "role": "assistant", "ts": ts_val[:19], "content": joined})
                                a_msgs.append(joined)
                        elif t == "message":
                            msg = obj.get("message") or obj
                            role = str(msg.get("role") or "").lower()
                            content = msg.get("content")
                            if role == "toolresult":
                                if msg.get("isError"):
                                    trace_seq += 1
                                    err_txt = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
                                    traces.append(
                                        {
                                            "seq": trace_seq,
                                            "trace_kind": "tool_error",
                                            "tool_name": str(msg.get("toolName") or msg.get("name") or "tool"),
                                            "is_error": True,
                                            "error_preview": str(err_txt)[:1024],
                                            "source_file": str(main_fp),
                                            "ts": ts_val[:19],
                                        }
                                    )
                                continue
                            text_parts: list[str] = []
                            if isinstance(content, str):
                                text_parts.append(content)
                            elif isinstance(content, list):
                                for b in content:
                                    if not isinstance(b, dict):
                                        continue
                                    bt = b.get("type")
                                    if bt == "toolCall":
                                        trace_seq += 1
                                        args_obj, args_prev = parse_args_preview(b.get("arguments") or b.get("input"))
                                        tpath = extract_target_path(args_obj)
                                        sk = extract_skill_name(tpath or args_prev)
                                        traces.append(
                                            {
                                                "seq": trace_seq,
                                                "trace_kind": "skill_read" if sk else "tool_call",
                                                "tool_name": str(b.get("name") or "toolCall"),
                                                "target_path": tpath,
                                                "skill_name": sk,
                                                "is_error": False,
                                                "args_preview": args_prev[:512],
                                                "source_file": str(main_fp),
                                                "ts": ts_val[:19],
                                            }
                                        )
                                    elif isinstance(b.get("text"), str) and b["text"]:
                                        text_parts.append(b["text"])
                            txt = strip_sender_wrapper("\n".join(text_parts).strip())
                            if txt:
                                rnorm = "user" if role == "user" else "assistant"
                                turn_no += 1
                                msg_rows.append({"turn_no": turn_no, "role": rnorm, "ts": ts_val[:19], "content": txt})
                                (u_msgs if rnorm == "user" else a_msgs).append(txt)
            except OSError:
                pass

        # Trajectory 仅补采 terminalError 与 context.compiled.systemPrompt 中的技能/规则名（绝不重复消息）
        if traj_fp:
            seen_skills: set[str] = set()
            try:
                with traj_fp.open("r", encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        try:
                            obj = json.loads(line)
                        except Exception:
                            continue
                        ts_val = str(obj.get("ts") or obj.get("timestamp") or "")[:19]
                        if not first_ts and ts_val:
                            first_ts = ts_val
                        if obj.get("terminalError"):
                            trace_seq += 1
                            traces.append(
                                {
                                    "seq": trace_seq,
                                    "trace_kind": "terminal_error",
                                    "tool_name": "openclaw_runtime",
                                    "is_error": True,
                                    "error_preview": str(obj["terminalError"])[:1024],
                                    "source_file": str(traj_fp),
                                    "ts": ts_val,
                                }
                            )
                        sys_p = ((obj.get("context") or {}).get("compiled") or {}).get("systemPrompt")
                        if isinstance(sys_p, str) and sys_p:
                            for m in SKILL_PATH_RE.finditer(sys_p):
                                sk = extract_skill_name(m.group(1))
                                if sk and sk not in seen_skills:
                                    seen_skills.add(sk)
                                    trace_seq += 1
                                    traces.append(
                                        {
                                            "seq": trace_seq,
                                            "trace_kind": "skill_inject",
                                            "tool_name": "systemPrompt",
                                            "target_path": m.group(1),
                                            "skill_name": sk,
                                            "is_error": False,
                                            "source_file": str(traj_fp),
                                            "ts": ts_val,
                                        }
                                    )
                        # 若无 main_fp 仅有 trajectory 文件，兜底提取 prompt/assistantTexts
                        if not main_fp:
                            t = obj.get("type")
                            if t == "prompt.submitted":
                                pr = strip_sender_wrapper(str((obj.get("data") or {}).get("prompt") or "").strip())
                                if pr:
                                    turn_no += 1
                                    msg_rows.append({"turn_no": turn_no, "role": "user", "ts": ts_val, "content": pr})
                                    u_msgs.append(pr)
                            elif t == "model.completed":
                                texts = (obj.get("data") or {}).get("assistantTexts") or []
                                joined = "\n".join(str(x) for x in texts if x).strip()
                                if joined:
                                    turn_no += 1
                                    msg_rows.append({"turn_no": turn_no, "role": "assistant", "ts": ts_val, "content": joined})
                                    a_msgs.append(joined)
            except OSError:
                pass

        if not msg_rows:
            stats["filtered"] += 1
            store.set_checkpoint(source_key, file_path=str(primary_fp), header_sha256=sig_hash)
            continue

        date_str = first_ts[:10] if len(first_ts) >= 10 else dt.datetime.fromtimestamp(primary_fp.stat().st_mtime).strftime("%Y-%m-%d")
        u_core = next((u for u in u_msgs if len(u) >= 8), u_msgs[0] if u_msgs else base_id)
        a_core = a_msgs[-1] if a_msgs else ""
        if is_noise_session(u_core[:50], u_msgs, a_msgs, False) and not traces:
            stats["filtered"] += 1
            store.set_checkpoint(source_key, file_path=str(primary_fp), header_sha256=sig_hash)
            continue

        is_cron = "[cron:" in u_core.lower()
        title_core = compact_text(u_core.splitlines()[0], 54)
        stats["kept"] += 1
        uid = f"oc_{hashlib.md5(base_id.encode()).hexdigest()[:10]}"
        store_session_bundle(
            store,
            session_id=uid,
            title=f"[OpenClaw{'·定时' if is_cron else ''}] {title_core}",
            source_platform="OpenClaw",
            source_bucket="OpenClaw",
            date_str=date_str,
            summary=f"问：{compact_text(u_core, 200)} | 答：{compact_text(a_core, 200)}",
            detail_preview=f"【OpenClaw 档案】{sanitize_text(str(primary_fp))}\n【日期】{date_str}｜【轮数】{len(msg_rows)}\n\n【发问】{compact_text(u_core, 900)}\n\n【回复】{compact_text(a_core, 1200)}",
            messages=msg_rows,
            traces=traces,
            is_external_upload=False,
            paths=[sanitize_text(str(primary_fp))],
            turns=len(msg_rows),
            weight=2.0 if is_cron else round(min(3.6, 1.5 + len(u_msgs) * 0.08), 2),
            source_file=source_key,
        )
        store.set_checkpoint(source_key, file_path=str(primary_fp), header_sha256=sig_hash)

    # 2. Workspace Markdown（无损全文入库，移除 2400/2600 字截断）
    oc_ws = oc_dir / "workspace"
    if oc_ws.exists():
        md_jobs: list[tuple[Path, str, str, float]] = []
        for mdp in sorted(oc_ws.glob("*.md")):
            if mdp.name not in ("BOOTSTRAP.md", "USER.md"):
                md_jobs.append((mdp, f"oc_md_{hashlib.md5(mdp.name.encode()).hexdigest()[:10]}", "OpenClaw Workspace", 2.4))

        sub_specs = (
            ("self-improving", "OpenClaw Self-Improving", 2.8),
            ("archive", "OpenClaw Archive", 2.5),
            ("memory", "OpenClaw Memory", 2.5),
            ("shared", "OpenClaw Shared", 2.2),
            ("intel", "OpenClaw Intel", 2.2),
        )
        for sub_name, label, w_val in sub_specs:
            sub_dir = oc_ws / sub_name
            if not sub_dir.exists():
                continue
            for mdp in sorted(sub_dir.rglob("*.md")):
                low_n = mdp.name.lower()
                if "backup" in low_n or "副本" in mdp.name or low_n in ("bootstrap.md", "user.md"):
                    continue
                rel_key = mdp.relative_to(oc_ws).as_posix()
                md_jobs.append((mdp, f"oc_sub_{hashlib.md5(rel_key.encode()).hexdigest()[:10]}", label, w_val))

        for mdp, uid, label, w_val in md_jobs:
            try:
                st = mdp.stat()
                if st.st_size > 1_000_000:
                    continue
            except OSError:
                continue
            source_key = f"openclaw_md::{uid}"
            cp = store.get_checkpoint(source_key)
            if not force and cp and cp["file_size"] == st.st_size and cp["mtime_ns"] == st.st_mtime_ns:
                stats["skipped"] = stats.get("skipped", 0) + 1
                continue
            try:
                txt = sanitize_text(mdp.read_text(encoding="utf-8", errors="replace")).strip()
            except OSError:
                continue
            if len(txt) < 60:
                store.set_checkpoint(source_key, file_path=str(mdp), file_size=st.st_size, mtime_ns=st.st_mtime_ns)
                continue
            m_d = re.search(r"(20\d{2}-\d{2}-\d{2})", mdp.stem)
            dstr = m_d.group(1) if m_d else dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
            stats["kept"] += 1
            store_session_bundle(
                store,
                session_id=uid,
                title=f"[{label}] {sanitize_text(mdp.stem)}",
                source_platform="OpenClaw",
                source_bucket="OpenClaw",
                date_str=dstr,
                summary=compact_text(txt, 260),
                detail_preview=txt[:2600],
                messages=[{"turn_no": 1, "role": "document", "ts": dstr, "content": txt}],
                is_external_upload=False,
                paths=[sanitize_text(str(mdp))],
                turns=1,
                weight=w_val,
                source_file=source_key,
            )
            store.set_checkpoint(source_key, file_path=str(mdp), file_size=st.st_size, mtime_ns=st.st_mtime_ns)

    store.commit()


# ---------------- 8. Antigravity 真增量解析器（优先 transcript_full.jsonl + 精确 tool_calls/errors） ----------------
def _parse_antigravity_lines(
    lines: list[tuple[int, str]],
    source_file_str: str,
    start_turn: int,
    start_trace: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str], list[str], str]:
    msgs: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    u_texts: list[str] = []
    a_texts: list[str] = []
    first_ts = ""
    turn_no = start_turn
    trace_seq = start_trace

    for byte_off, line in lines:
        try:
            obj = json.loads(line)
        except Exception:
            continue
        ts_val = str(obj.get("created_at") or obj.get("timestamp") or "")[:19]
        if not first_ts and ts_val:
            first_ts = ts_val
        st = obj.get("type")

        if st == "USER_INPUT":
            raw_c = str(obj.get("content") or "")
            m = re.search(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>", raw_c)
            inner = m.group(1).strip() if m else strip_sender_wrapper(raw_c)
            if inner and len(inner) >= 2:
                turn_no += 1
                msgs.append({"turn_no": turn_no, "role": "user", "ts": ts_val, "content": inner})
                if inner.lower() not in CHITCHAT_EXACT and len(inner) >= 4:
                    u_texts.append(inner)

        elif st == "ERROR_MESSAGE":
            err_txt = str(obj.get("error") or obj.get("content") or "ERROR_MESSAGE")
            trace_seq += 1
            traces.append(
                {
                    "seq": trace_seq,
                    "trace_kind": "tool_error",
                    "tool_name": "antigravity_runtime",
                    "is_error": True,
                    "error_preview": err_txt[:1024],
                    "source_file": source_file_str,
                    "byte_offset": byte_off,
                    "ts": ts_val,
                }
            )

        elif st in ("GENERIC", "PLANNER_RESPONSE"):
            c = str(obj.get("content") or "").strip()
            status = str(obj.get("status") or "").upper()
            if c:
                turn_no += 1
                msgs.append({"turn_no": turn_no, "role": "assistant", "ts": ts_val, "content": c})
                a_texts.append(c)

            if status == "ERROR":
                trace_seq += 1
                traces.append(
                    {
                        "seq": trace_seq,
                        "trace_kind": "tool_error",
                        "tool_name": st,
                        "is_error": True,
                        "error_preview": str(obj.get("error") or c or "status=ERROR")[:1024],
                        "source_file": source_file_str,
                        "byte_offset": byte_off,
                        "ts": ts_val,
                    }
                )
            elif st == "GENERIC" and c:
                m_ex = EXIT_NONZERO_RE.search(c)
                if m_ex:
                    trace_seq += 1
                    traces.append(
                        {
                            "seq": trace_seq,
                            "trace_kind": "tool_error",
                            "tool_name": "run_command",
                            "is_error": True,
                            "exit_code": int(m_ex.group(1)),
                            "error_preview": c[:1024],
                            "source_file": source_file_str,
                            "byte_offset": byte_off,
                            "ts": ts_val,
                        }
                    )

            for tc in obj.get("tool_calls") or []:
                if not isinstance(tc, dict):
                    continue
                tname = str(tc.get("name") or "tool")
                args_obj, args_prev = parse_args_preview(tc.get("args") or tc.get("arguments"))
                tpath = extract_target_path(args_obj)
                sk = extract_skill_name(tpath or args_prev)
                trace_seq += 1
                traces.append(
                    {
                        "seq": trace_seq,
                        "trace_kind": "skill_read" if sk else "tool_call",
                        "tool_name": tname,
                        "target_path": tpath,
                        "skill_name": sk,
                        "is_error": False,
                        "args_preview": args_prev[:512],
                        "source_file": source_file_str,
                        "byte_offset": byte_off,
                        "ts": ts_val,
                    }
                )
    return msgs, traces, u_texts, a_texts, first_ts


def ingest_antigravity_local(store: astore.ArchiveStore, brain_dir: Path, force: bool, stats: dict[str, Any]) -> None:
    if not brain_dir.exists():
        return

    # 每个会话只选 1 个文件：优先 transcript_full.jsonl，回退 transcript.jsonl
    by_conv: dict[str, Path] = {}
    for p in sorted(brain_dir.rglob("transcript.jsonl")):
        cid = p.parent.parent.parent.name if p.parent.name == "logs" else p.parent.name
        by_conv[cid] = p
    for p in sorted(brain_dir.rglob("transcript_full.jsonl")):
        cid = p.parent.parent.parent.name if p.parent.name == "logs" else p.parent.name
        by_conv[cid] = p

    for conv_id, tr_path in sorted(by_conv.items()):
        try:
            st = tr_path.stat()
        except OSError:
            continue
        uid = f"ag_{conv_id[:12]}"
        source_key = f"antigravity::{conv_id}"
        cp = store.get_checkpoint(source_key)
        if not force and cp and cp["file_size"] == st.st_size and cp["mtime_ns"] == st.st_mtime_ns:
            stats["skipped"] = stats.get("skipped", 0) + 1
            continue

        stats["raw"] += 1
        hdr_sha = astore.compute_file_header_sha256(tr_path)
        existing_sess = store.get_session_row(uid)
        can_append = (
            not force
            and existing_sess is not None
            and verify_append_prefix(tr_path, cp, st.st_size)
        )

        if can_append:
            cur_turn, cur_trace = store.get_session_progress(uid)
            lines, new_off = read_jsonl_lines_incremental(tr_path, cp["last_byte_offset"])
            new_msgs, new_traces, new_u, new_a, _ = _parse_antigravity_lines(lines, str(tr_path), cur_turn, cur_trace)
            if new_msgs:
                store.append_session_messages(uid, new_msgs)
            if new_traces:
                store.append_session_traces(uid, new_traces)
            tc, ec, sc, ic, cc = summarize_trace_counts(new_traces)
            mtime_date = dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
            new_date = max(str(existing_sess["date_str"]), mtime_date) if existing_sess["date_str"] != "unknown" else mtime_date
            store.upsert_session(
                session_id=uid,
                source_platform="Antigravity",
                source_bucket="Antigravity",
                date_str=new_date,
                title=existing_sess["title"],
                turn_count=int(existing_sess["turn_count"]) + len(new_msgs),
                tool_call_count=int(existing_sess["tool_call_count"]) + tc,
                error_count=int(existing_sess["error_count"]) + ec,
                skill_read_count=int(existing_sess["skill_read_count"]) + sc,
                interrupted_count=int(existing_sess["interrupted_count"]) + ic,
                compaction_count=int(existing_sess["compaction_count"]) + cc,
                summary=existing_sess["summary"],
                detail_preview=existing_sess["detail_preview"],
                paths=json.loads(existing_sess["paths_json"] or "[]"),
                weight=float(existing_sess["weight"]),
                source_file=source_key,
            )
            store.set_checkpoint(
                source_key,
                file_path=str(tr_path),
                file_size=st.st_size,
                mtime_ns=st.st_mtime_ns,
                header_sha256=hdr_sha,
                last_byte_offset=new_off,
            )
            stats["appended"] = stats.get("appended", 0) + 1
            stats["kept"] += 1
            continue

        lines, new_off = read_jsonl_lines_incremental(tr_path, 0)
        msg_rows, trace_rows, u_msgs, a_msgs, first_ts = _parse_antigravity_lines(lines, str(tr_path), 0, 0)
        if not u_msgs and not trace_rows:
            stats["filtered"] += 1
            store.set_checkpoint(
                source_key,
                file_path=str(tr_path),
                file_size=st.st_size,
                mtime_ns=st.st_mtime_ns,
                header_sha256=hdr_sha,
                last_byte_offset=new_off,
            )
            continue

        date_str = first_ts[:10] if len(first_ts) >= 10 else dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
        mtime_date = dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
        if mtime_date > date_str:
            date_str = mtime_date

        first_meaningful = next((u for u in u_msgs if len(u) >= 10), u_msgs[0] if u_msgs else conv_id)
        last_u = u_msgs[-1] if u_msgs else first_meaningful
        a_last = a_msgs[-1] if a_msgs else ""
        title_core = compact_text(first_meaningful.splitlines()[0], 54)
        u_digest = " || ".join(compact_text(x, 140) for x in (u_msgs[:3] + (u_msgs[-2:] if len(u_msgs) > 3 else [])))
        stats["kept"] += 1

        store_session_bundle(
            store,
            session_id=uid,
            title=f"[Antigravity] {title_core}",
            source_platform="Antigravity",
            source_bucket="Antigravity",
            date_str=date_str,
            summary=f"首问：{compact_text(first_meaningful, 160)} | 最新：{compact_text(last_u, 160)}",
            detail_preview=f"【Antigravity 会话 ID】{conv_id}\n【最新日期】{date_str}｜【有效提问轮数】{len(u_msgs)}\n\n【核心发问脉络】\n{u_digest}\n\n【关键回应】\n{compact_text(a_last, 1000)}",
            messages=msg_rows,
            traces=trace_rows,
            is_external_upload=False,
            paths=[sanitize_text(str(tr_path))],
            turns=max(1, len(msg_rows)),
            weight=round(min(3.8, 1.6 + len(u_msgs) * 0.08), 2),
            source_file=source_key,
        )
        store.set_checkpoint(
            source_key,
            file_path=str(tr_path),
            file_size=st.st_size,
            mtime_ns=st.st_mtime_ns,
            header_sha256=hdr_sha,
            last_byte_offset=new_off,
        )

    store.commit()


# ---------------- 9. WorkBuddy 全量真增量流式解析器（跳过 file-history-snapshot，零 OOM） ----------------
def _parse_workbuddy_stream(
    file_path: Path,
    start_offset: int,
    start_turn: int,
    start_trace: int,
    fallback_mtime: float,
) -> dict[str, Any]:
    """逐行流式读取 WorkBuddy JSONL，严禁一次性读入 348MB 文件进内存。"""
    ai_title = ""
    cwd_clean = ""
    first_u = ""
    last_u = ""
    last_a = ""
    max_date = ""
    msg_rows: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    call_id_map: dict[str, str] = {}
    turn_no = start_turn
    trace_seq = start_trace
    pos = max(0, int(start_offset))
    skipped_snapshots = 0

    try:
        with file_path.open("rb") as fh:
            fh.seek(pos)
            while True:
                line_start = fh.tell()
                raw = fh.readline()
                if not raw:
                    break
                if not raw.endswith(b"\n"):
                    break
                pos = fh.tell()
                # 极速跳过 303MB file-history-snapshot（避免无谓 JSON 解析，杜绝 89% SKILL.md 误报）
                if b'"file-history-snapshot"' in raw[:180]:
                    skipped_snapshots += 1
                    continue
                try:
                    obj = json.loads(raw.decode("utf-8", errors="replace"))
                except Exception:
                    continue
                t = obj.get("type")
                if t == "file-history-snapshot":
                    skipped_snapshots += 1
                    continue

                if t == "ai-title" and obj.get("aiTitle"):
                    ai_title = sanitize_text(str(obj["aiTitle"]).strip())
                if not cwd_clean and obj.get("cwd"):
                    cwd_clean = sanitize_text(str(obj["cwd"]))

                ts_val = obj.get("timestamp")
                ts_dt = normalize_ts(ts_val)
                ts_s = ts_dt.strftime("%Y-%m-%d %H:%M:%S") if ts_dt else dt.datetime.fromtimestamp(fallback_mtime).strftime("%Y-%m-%d %H:%M:%S")
                dstr = ts_s[:10]
                if dstr > max_date:
                    max_date = dstr

                if t == "message":
                    role = str(obj.get("role") or "").lower()
                    if role not in ("user", "assistant"):
                        continue
                    content = obj.get("content")
                    txt = (
                        content
                        if isinstance(content, str)
                        else "\n".join(str(b.get("text", "")) for b in (content or []) if isinstance(b, dict) and b.get("text"))
                    )
                    txt = strip_sender_wrapper(txt)
                    if not txt:
                        continue
                    turn_no += 1
                    msg_rows.append({"turn_no": turn_no, "role": role, "ts": ts_s, "content": txt})
                    if role == "user":
                        if not first_u and len(txt) >= 6 and txt.lower() not in CHITCHAT_EXACT:
                            first_u = txt
                        last_u = txt
                    else:
                        last_a = txt

                elif t == "function_call":
                    tname = str(obj.get("name") or obj.get("toolName") or "tool")
                    cid = str(obj.get("callId") or obj.get("id") or "")
                    if cid:
                        call_id_map[cid] = tname
                    args_obj, args_prev = parse_args_preview(obj.get("arguments") or obj.get("input"))
                    tpath = extract_target_path(args_obj)
                    sk = extract_skill_name(tpath or args_prev)
                    trace_seq += 1
                    traces.append(
                        {
                            "seq": trace_seq,
                            "trace_kind": "skill_read" if sk else "tool_call",
                            "tool_name": tname,
                            "target_path": tpath,
                            "skill_name": sk,
                            "is_error": False,
                            "args_preview": args_prev[:512],
                            "source_file": str(file_path),
                            "byte_offset": line_start,
                            "ts": ts_s,
                        }
                    )

                elif t == "function_call_result":
                    status = str(obj.get("status") or "").lower()
                    is_err = status == "incomplete" or bool(obj.get("isError"))
                    if is_err:
                        cid = str(obj.get("callId") or obj.get("id") or "")
                        tname = str(obj.get("name") or call_id_map.get(cid) or "tool")
                        err_raw = obj.get("output") or obj.get("content") or obj.get("error") or f"status={status}"
                        if not isinstance(err_raw, str):
                            err_raw = json.dumps(err_raw, ensure_ascii=False)
                        trace_seq += 1
                        traces.append(
                            {
                                "seq": trace_seq,
                                "trace_kind": "tool_error",
                                "tool_name": tname,
                                "is_error": True,
                                "error_preview": err_raw[:1024],
                                "source_file": str(file_path),
                                "byte_offset": line_start,
                                "ts": ts_s,
                            }
                        )

                elif t == "resend-fork-notice":
                    trace_seq += 1
                    traces.append(
                        {
                            "seq": trace_seq,
                            "trace_kind": "user_interrupt",
                            "tool_name": "workbuddy_resend",
                            "is_error": False,
                            "source_file": str(file_path),
                            "byte_offset": line_start,
                            "ts": ts_s,
                        }
                    )
    except OSError:
        pass

    return {
        "ai_title": ai_title,
        "cwd": cwd_clean,
        "first_u": first_u,
        "last_u": last_u,
        "last_a": last_a,
        "max_date": max_date,
        "messages": msg_rows,
        "traces": traces,
        "new_offset": pos,
        "skipped_snapshots": skipped_snapshots,
    }


def ingest_workbuddy_jsonl(store: astore.ArchiveStore, wb_proj_dir: Path, force: bool, stats: dict[str, Any]) -> None:
    if not wb_proj_dir.exists():
        return

    batch_dirty = 0
    for fp in sorted(wb_proj_dir.rglob("*.jsonl")):
        try:
            st = fp.stat()
        except OSError:
            continue
        if st.st_size == 0:
            continue

        rel_key = hashlib.sha256(str(fp).lower().encode()).hexdigest()[:14]
        uid = f"wb_{rel_key}"
        source_key = f"workbuddy::{rel_key}"
        cp = store.get_checkpoint(source_key)
        if not force and cp and cp["file_size"] == st.st_size and cp["mtime_ns"] == st.st_mtime_ns:
            stats["skipped"] = stats.get("skipped", 0) + 1
            continue

        stats["raw"] += 1
        hdr_sha = astore.compute_file_header_sha256(fp)
        existing_sess = store.get_session_row(uid)
        can_append = (
            not force
            and existing_sess is not None
            and verify_append_prefix(fp, cp, st.st_size)
        )

        if can_append:
            cur_turn, cur_trace = store.get_session_progress(uid)
            res = _parse_workbuddy_stream(fp, cp["last_byte_offset"], cur_turn, cur_trace, st.st_mtime)
            stats["snapshots_skipped"] = stats.get("snapshots_skipped", 0) + res["skipped_snapshots"]
            if res["messages"]:
                store.append_session_messages(uid, res["messages"])
            if res["traces"]:
                store.append_session_traces(uid, res["traces"])
            tc, ec, sc, ic, cc = summarize_trace_counts(res["traces"])
            new_date = max(str(existing_sess["date_str"]), res["max_date"]) if res["max_date"] else str(existing_sess["date_str"])
            store.upsert_session(
                session_id=uid,
                source_platform=existing_sess["source_platform"],
                source_bucket="WorkBuddy",
                date_str=new_date,
                title=f"[WorkBuddy] {compact_text(res['ai_title'], 54)}" if res["ai_title"] else existing_sess["title"],
                cwd=res["cwd"] or existing_sess["cwd"],
                turn_count=int(existing_sess["turn_count"]) + len(res["messages"]),
                tool_call_count=int(existing_sess["tool_call_count"]) + tc,
                error_count=int(existing_sess["error_count"]) + ec,
                skill_read_count=int(existing_sess["skill_read_count"]) + sc,
                interrupted_count=int(existing_sess["interrupted_count"]) + ic,
                compaction_count=int(existing_sess["compaction_count"]) + cc,
                summary=existing_sess["summary"],
                detail_preview=existing_sess["detail_preview"],
                paths=json.loads(existing_sess["paths_json"] or "[]"),
                weight=float(existing_sess["weight"]),
                source_file=source_key,
            )
            store.set_checkpoint(
                source_key,
                file_path=str(fp),
                file_size=st.st_size,
                mtime_ns=st.st_mtime_ns,
                header_sha256=hdr_sha,
                last_byte_offset=res["new_offset"],
            )
            stats["appended"] = stats.get("appended", 0) + 1
            stats["kept"] += 1
            batch_dirty += 1
        else:
            res = _parse_workbuddy_stream(fp, 0, 0, 0, st.st_mtime)
            stats["snapshots_skipped"] = stats.get("snapshots_skipped", 0) + res["skipped_snapshots"]
            msg_rows = res["messages"]
            traces = res["traces"]
            if not msg_rows and not traces:
                stats["filtered"] += 1
                store.set_checkpoint(
                    source_key,
                    file_path=str(fp),
                    file_size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    header_sha256=hdr_sha,
                    last_byte_offset=res["new_offset"],
                )
                continue

            u_sample = res["first_u"] or res["last_u"] or fp.stem
            a_sample = res["last_a"]
            title_base = res["ai_title"] or compact_text(u_sample.splitlines()[0], 50)
            dstr = res["max_date"] or dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
            is_sub = bool(DISPATCH_NOISE_RE.search(title_base) or DISPATCH_NOISE_RE.search(u_sample[:120]))
            stats["kept"] += 1
            store_session_bundle(
                store,
                session_id=uid,
                title=f"[WorkBuddy{'·子代理' if is_sub else ''}] {compact_text(title_base, 54)}",
                source_platform="WorkBuddy/Subagents" if is_sub else "WorkBuddy/JSONL",
                source_bucket="WorkBuddy",
                date_str=dstr,
                summary=f"问：{compact_text(u_sample, 200)} | 答：{compact_text(a_sample, 180)}",
                detail_preview=f"【WorkBuddy 档案】{sanitize_text(str(fp))}\n【最新日期】{dstr}｜【无损消息条数】{len(msg_rows)}\n\n【发问摘录】{compact_text(u_sample, 900)}\n\n【最新回应】{compact_text(a_sample, 1100)}",
                messages=msg_rows,
                traces=traces,
                is_external_upload=False,
                cwd=res["cwd"],
                paths=[res["cwd"]] if res["cwd"] else [sanitize_text(str(fp))],
                turns=max(1, len(msg_rows)),
                weight=1.4 if is_sub else round(min(3.8, 1.5 + len(msg_rows) * 0.03), 2),
                source_file=source_key,
            )
            store.set_checkpoint(
                source_key,
                file_path=str(fp),
                file_size=st.st_size,
                mtime_ns=st.st_mtime_ns,
                header_sha256=hdr_sha,
                last_byte_offset=res["new_offset"],
            )
            batch_dirty += 1

        if batch_dirty >= 25:
            store.commit()
            batch_dirty = 0

    store.commit()


def materialize_raw_corpus_json(store: astore.ArchiveStore, output_json: Path, stats: dict[str, Any]) -> dict[str, Any]:
    """从 SQLite SSOT 统一物化 knowledge/raw_corpus.json，保证增量跳过永不丢记录。"""
    nodes = store.iter_all_sessions()
    dates = [n["date_str"] for n in nodes if re.match(r"^\d{4}-\d{2}-\d{2}$", str(n.get("date_str") or ""))]
    db_stats = store.get_stats()
    payload = {
        "meta": {
            "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "version": "M2-Universal-v2.2-SSOT",
            "total_records": len(nodes),
            "native_records": sum(1 for n in nodes if not n["is_external_upload"]),
            "external_records": sum(1 for n in nodes if n["is_external_upload"]),
            "min_date": min(dates) if dates else "unknown",
            "max_date": max(dates) if dates else "unknown",
            "by_bucket": dict(Counter(n["source_bucket"] for n in nodes)),
            "archive_stats": db_stats,
            "stats": stats,
        },
        "nodes": nodes,
    }
    output_json.parent.mkdir(parents=True, exist_ok=True)
    output_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def parse_args() -> argparse.Namespace:
    home = Path.home()
    parser = argparse.ArgumentParser(description="通用 M2 增量双轨多源客观摄取引擎（V2.2 SSOT，零硬编码）")
    parser.add_argument("--inbox-dir", type=Path, default=DEFAULT_INBOX_DIR, help="归档导出包目录（默认 inbox/）")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH, help="Tier-0 无损 SQLite 库路径")
    parser.add_argument("--output-json", type=Path, default=DEFAULT_OUTPUT_JSON, help="物化客观语料 JSON 路径")
    parser.add_argument("--memorysql-db", type=Path, default=home / "AppData" / "Roaming" / "memorysql" / "data" / "memory.db")
    parser.add_argument("--dsh-dir", type=Path, default=home / ".dsh" / "sessions")
    parser.add_argument("--codex-dir", type=Path, default=home / ".codex")
    parser.add_argument("--openclaw-dir", type=Path, default=home / ".openclaw")
    parser.add_argument("--antigravity-dir", type=Path, default=home / ".gemini" / "antigravity" / "brain")
    parser.add_argument("--workbuddy-dir", type=Path, default=home / ".workbuddy" / "projects")
    parser.add_argument("--full", action="store_true", help="忽略断点游标，全量重新摄取所有数据源")
    parser.add_argument("--wb-since-days", type=int, default=0, help="保留兼容参数（V2.2 改由字节偏移真增量管理）")
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    t0 = time.perf_counter()

    stats: dict[str, Any] = {
        "mode": "full" if args.full else "incremental",
        "takeout": {"archives": [], "kept": 0, "skipped": 0},
        "deepseek": {"archives": [], "raw": 0, "kept": 0, "filtered": 0, "skipped": 0},
        "inbox_long_md": {"skipped": 0},
        "memorysql": {"memories_raw": 0, "memories_kept": 0, "sessions_raw": 0, "sessions_kept": 0, "sessions_filtered": 0, "skipped": 0},
        "dsh": {"dsh_files": 0, "dsh_parsed": 0, "dsh_skipped": 0},
        "codex": {"raw": 0, "kept": 0, "filtered": 0, "skipped": 0},
        "openclaw": {"raw": 0, "kept": 0, "filtered": 0, "skipped": 0},
        "antigravity": {"raw": 0, "kept": 0, "filtered": 0, "skipped": 0, "appended": 0},
        "workbuddy": {"raw": 0, "kept": 0, "filtered": 0, "skipped": 0, "appended": 0, "snapshots_skipped": 0},
        "universal_connectors": {},
    }

    skip_agent_types: set[str] = set()
    if args.workbuddy_dir.exists():
        skip_agent_types.add("workbuddy")
    if args.dsh_dir.exists():
        skip_agent_types.add("dsh")

    with astore.ArchiveStore(args.db_path) as store:
        print("[1/9] 增量检查 Google Takeout 归档...", flush=True)
        ingest_google_takeout_all(store, args.inbox_dir, args.full, stats["takeout"])
        print("[2/9] 增量检查 DeepSeek 归档...", flush=True)
        ingest_deepseek_archives(store, args.inbox_dir, args.full, stats["deepseek"])
        print("[3/9] 增量检查 Inbox 长对话 Markdown...", flush=True)
        skip_titles = ingest_inbox_long_markdowns(store, args.inbox_dir, args.full, stats["inbox_long_md"])
        print("[4/9] 增量检查 MemorySQL（自动去重 WorkBuddy/DSH）...", flush=True)
        ingest_memorysql(store, args.memorysql_db, skip_titles, skip_agent_types, args.full, stats["memorysql"])
        print("[5/9] 增量检查 DSH Zstd 多帧会话...", flush=True)
        ingest_dsh_zstd(store, args.dsh_dir, args.full, stats["dsh"])
        print("[6/9] 增量检查 Codex Desktop（WAL 感知）...", flush=True)
        ingest_codex_local(store, args.codex_dir, args.full, stats["codex"])
        print("[7/9] 增量检查 OpenClaw 与 Antigravity...", flush=True)
        ingest_openclaw_local(store, args.openclaw_dir, args.full, stats["openclaw"])
        ingest_antigravity_local(store, args.antigravity_dir, args.full, stats["antigravity"])
        print("[8/9] 流式增量检查 WorkBuddy JSONL...", flush=True)
        ingest_workbuddy_jsonl(store, args.workbuddy_dir, args.full, stats["workbuddy"])
        print("[9/9] 增量检查 12 款主流商业本地 AI 工具与自定义目录...", flush=True)
        stats["universal_connectors"] = uconn.run_universal_local_connectors(store, full=args.full)

        payload = materialize_raw_corpus_json(store, args.output_json, stats)

    elapsed = round(time.perf_counter() - t0, 2)
    print(
        json.dumps(
            {
                "status": "INGEST_RAW_SOURCES_OK",
                "mode": stats["mode"],
                "elapsed_sec": elapsed,
                "db_path": str(args.db_path),
                "output_json": str(args.output_json),
                "total_records": payload["meta"]["total_records"],
                "native_records": payload["meta"]["native_records"],
                "external_records": payload["meta"]["external_records"],
                "date_range": f"{payload['meta']['min_date']} ~ {payload['meta']['max_date']}",
                "archive_stats": payload["meta"]["archive_stats"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
