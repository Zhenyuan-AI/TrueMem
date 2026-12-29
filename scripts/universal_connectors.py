#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
TrueMem · 真忆母仓 商业级通用连接器与多格式确定性解析引擎 (universal_connectors.py — V4.0)
纯 Python 3.12+ 标准库实现（sqlite3 + json + zipfile + re + pathlib），零第三方依赖，
零 AI Token 消耗，零自然人姓名/本机用户名/业务词/固定盘符硬编码，100% 外部只读。

核心能力：
1. 本机 18 款主流 AI CLI / IDE / 桌面客户端自动雷达探测（跨 Windows / macOS / Linux 标准目录）：
   - 已有 6 款深度原生直采：WorkBuddy / Antigravity / Codex / DSH / OpenClaw / MemorySQL
   - 新增 12 款主流商业工具：Claude Code / Cursor / Windsurf / VS Code Copilot Chat /
     Cline / Roo Code / Gemini CLI / Aider / Continue.dev / OpenCode / Trae / LM Studio & Jan
2. 网页端导出包与任意文件「拖拽即解析」自动格式嗅探：
   - ChatGPT 官方导出 ZIP / conversations.json（完整还原 mapping 树状对话）
   - Claude.ai 官方导出 ZIP / conversations.json（完整还原 chat_messages）
   - DeepSeek 官方导出 ZIP / conversations.json
   - Google Takeout ZIP（Gemini / NotebookLM / Keep / Drive / YouTube）
   - 通用 JSON / JSONL / Markdown / TXT / HTML（Kimi / 豆包 / 通义 / Cherry Studio / Chatbox / 笔记等）
3. 全部写入 Tier-0 无损 SQLite (ArchiveStore)，统一经过 pii_sanitizer 脱敏，带文件级增量断点游标。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html as html_lib
import json
import os
import re
import sqlite3
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import pii_sanitizer as pii  # noqa: E402

DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DEFAULT_INBOX_DIR = REPO_ROOT / "inbox"
DEFAULT_CUSTOM_DIRS_FILE = REPO_ROOT / "knowledge" / "custom_connector_dirs.json"

HTML_TAG_RE = re.compile(r"<[^>]+>")
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9\u4e00-\u9fff._\-]+")


def _appdata_root() -> Path:
    env_ap = os.environ.get("APPDATA")
    if env_ap:
        return Path(env_ap)
    home = Path.home()
    if sys.platform == "darwin":
        return home / "Library" / "Application Support"
    return home / ".config"


def _local_share_root() -> Path:
    home = Path.home()
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
    return Path(os.environ.get("XDG_DATA_HOME") or (home / ".local" / "share"))


def _norm_ts(val: Any) -> str:
    if val is None or val == "":
        return ""
    try:
        if isinstance(val, (int, float)):
            v = float(val)
            if v > 1e14:
                v /= 1e6
            elif v > 1e11:
                v /= 1e3
            if 1_500_000_000 <= v <= 2_300_000_000:
                return dt.datetime.fromtimestamp(v).strftime("%Y-%m-%d %H:%M:%S")
            return ""
        s = str(val).strip()
        if s.isdigit():
            return _norm_ts(int(s))
        s = s.replace("Z", "+00:00").replace("/", "-")
        d = dt.datetime.fromisoformat(s)
        return d.replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ""


def _date_from_ts(ts: str, fallback_mtime: float | None = None) -> str:
    if ts and len(ts) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", ts):
        return ts[:10]
    if fallback_mtime:
        try:
            return dt.datetime.fromtimestamp(fallback_mtime).strftime("%Y-%m-%d")
        except Exception:
            pass
    return dt.date.today().strftime("%Y-%m-%d")


def _compact(text: str, limit: int = 220) -> str:
    s = re.sub(r"\s+", " ", pii.sanitize_text(text or "")).strip()
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def _extract_text_blocks(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                t = item.get("text") or item.get("content") or item.get("value")
                if isinstance(t, str) and t.strip():
                    parts.append(t)
        return "\n".join(parts)
    if isinstance(content, dict):
        for k in ("text", "content", "value", "parts"):
            if k in content:
                return _extract_text_blocks(content[k])
    return str(content)


def _store_session_clean(
    store: astore.ArchiveStore,
    *,
    session_id: str,
    source_platform: str,
    source_bucket: str,
    title: str,
    date_str: str,
    messages: list[dict[str, Any]],
    traces: list[dict[str, Any]] | None = None,
    is_external_upload: bool = False,
    source_file: str = "",
    cwd: str = "",
) -> bool:
    clean_msgs: list[dict[str, Any]] = []
    for idx, m in enumerate(messages, start=1):
        role = str(m.get("role") or "user").strip().lower()
        if role in ("human", "me", "prompt"):
            role = "user"
        elif role in ("model", "ai", "bot", "claude", "gpt", "deepseek", "gemini"):
            role = "assistant"
        elif role not in ("user", "assistant", "system", "tool"):
            role = "user"
        txt = pii.sanitize_text(str(m.get("content") or "")).strip()
        if not txt:
            continue
        clean_msgs.append(
            {
                "turn_no": len(clean_msgs) + 1,
                "role": role,
                "ts": str(m.get("ts") or ""),
                "content": txt,
            }
        )
    if not clean_msgs:
        return False

    u_first = next((m["content"] for m in clean_msgs if m["role"] == "user"), clean_msgs[0]["content"])
    a_last = next((m["content"] for m in reversed(clean_msgs) if m["role"] == "assistant"), "")
    clean_title = _compact(title or u_first, 64) or f"{source_bucket} 会话"
    summary = f"问：{_compact(u_first, 180)}" + (f" | 答：{_compact(a_last, 160)}" if a_last else "")
    detail_preview = (
        f"【{source_bucket}】{pii.sanitize_text(source_file)}\n"
        f"【日期】{date_str}｜【无损消息】{len(clean_msgs)} 轮\n\n"
        f"【发问】{_compact(u_first, 600)}\n\n"
        f"【回应】{_compact(a_last, 800)}"
    )
    err_cnt = sum(1 for t in (traces or []) if t.get("is_error"))
    store.upsert_session(
        session_id=session_id,
        source_platform=source_platform,
        source_bucket=source_bucket,
        date_str=date_str,
        title=clean_title,
        is_external_upload=is_external_upload,
        turn_count=len(clean_msgs),
        tool_call_count=len(traces or []),
        error_count=err_cnt,
        summary=summary,
        detail_preview=detail_preview,
        cwd=pii.sanitize_text(cwd) if cwd else "",
        paths=[pii.sanitize_text(source_file)] if source_file else [],
        source_file=pii.sanitize_text(source_file),
    )
    store.replace_session_messages(session_id, clean_msgs)
    if traces:
        store.replace_session_traces(session_id, traces)
    return True


# ==================== 18 MAINSTREAM LOCAL AI CONNECTOR CATALOG ====================
def get_connector_specs() -> list[dict[str, Any]]:
    """返回 18 款主流本地 AI 工具的零硬编码探测规格（全部动态基于 Path.home() / APPDATA）。"""
    home = Path.home()
    appdata = _appdata_root()
    local_share = _local_share_root()
    return [
        # --- 核心 6 款原生深度连接器（由 ingest_raw_sources.py 主链路深度直采）---
        {
            "id": "workbuddy",
            "name": "WorkBuddy",
            "category": "本地桌面 Agent",
            "bucket": "WorkBuddy",
            "engine": "core_ingest",
            "paths": [home / ".workbuddy" / "projects"],
            "glob": "**/*.jsonl",
            "desc": "流式字节偏移增量 JSONL + 完整工具轨迹",
        },
        {
            "id": "antigravity",
            "name": "Antigravity",
            "category": "AI IDE",
            "bucket": "Antigravity",
            "engine": "core_ingest",
            "paths": [home / ".gemini" / "antigravity" / "brain"],
            "glob": "**/transcript*.jsonl",
            "desc": "完整 transcript_full.jsonl 对话与调用轨迹",
        },
        {
            "id": "codex",
            "name": "Codex CLI / Desktop",
            "category": "AI CLI",
            "bucket": "DSH & Claude & Codex",
            "engine": "core_ingest",
            "paths": [home / ".codex"],
            "glob": "**/*.jsonl",
            "desc": "SQLite WAL + sessions/archived_sessions JSONL",
        },
        {
            "id": "dsh",
            "name": "DSH (DeepSeek Harness)",
            "category": "本地桌面 Agent",
            "bucket": "DSH & Claude & Codex",
            "engine": "core_ingest",
            "paths": [home / ".dsh" / "sessions", home / ".dsh"],
            "glob": "**/*.zstd",
            "desc": "多帧 .zstd 流式解压与全量轨迹解析",
        },
        {
            "id": "openclaw",
            "name": "OpenClaw",
            "category": "本地桌面 Agent",
            "bucket": "OpenClaw",
            "engine": "core_ingest",
            "paths": [home / ".openclaw"],
            "glob": "**/*.jsonl",
            "desc": "UUID 会话与轨迹自动合流",
        },
        {
            "id": "memorysql",
            "name": "MemorySQL",
            "category": "本地记忆库",
            "bucket": "MemorySQL",
            "engine": "core_ingest",
            "paths": [appdata / "memorysql" / "data" / "memory.db"],
            "glob": "",
            "desc": "本地 SQLite 记忆与历史会话（自动去重）",
        },
        # --- 新增 12 款全球主流商业 AI CLI / IDE / 客户端连接器 ---
        {
            "id": "claude_code",
            "name": "Claude Code",
            "category": "AI CLI",
            "bucket": "Claude Code",
            "engine": "universal",
            "paths": [home / ".claude" / "projects"],
            "glob": "**/*.jsonl",
            "desc": "Anthropic Claude Code 全量 JSONL 对话与工具调用",
        },
        {
            "id": "cursor",
            "name": "Cursor",
            "category": "AI IDE",
            "bucket": "Cursor",
            "engine": "universal",
            "paths": [appdata / "Cursor" / "User" / "workspaceStorage", appdata / "Cursor" / "User" / "globalStorage"],
            "glob": "**/state.vscdb",
            "desc": "Cursor 本地 state.vscdb 只读解析 Chat 与 Composer 历史",
        },
        {
            "id": "windsurf",
            "name": "Windsurf",
            "category": "AI IDE",
            "bucket": "Windsurf",
            "engine": "universal",
            "paths": [appdata / "Windsurf" / "User" / "workspaceStorage", home / ".codeium" / "windsurf"],
            "glob": "**/state.vscdb",
            "desc": "Windsurf (Codeium) 本地 Cascade/Chat 会话数据库",
        },
        {
            "id": "vscode_copilot",
            "name": "VS Code Copilot Chat",
            "category": "AI IDE",
            "bucket": "VS Code Copilot",
            "engine": "universal",
            "paths": [appdata / "Code" / "User" / "workspaceStorage"],
            "glob": "**/chatSessions/*.json",
            "desc": "GitHub Copilot Chat 本地工作区 JSON 会话",
        },
        {
            "id": "cline",
            "name": "Cline (VS Code)",
            "category": "AI IDE",
            "bucket": "Cline",
            "engine": "universal",
            "paths": [appdata / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "tasks"],
            "glob": "**/api_conversation_history.json",
            "desc": "Cline 任务级完整对话历史 JSON",
        },
        {
            "id": "roo_code",
            "name": "Roo Code",
            "category": "AI IDE",
            "bucket": "Roo Code",
            "engine": "universal",
            "paths": [appdata / "Code" / "User" / "globalStorage" / "rooveterinaryinc.roo-cline" / "tasks"],
            "glob": "**/api_conversation_history.json",
            "desc": "Roo Code 任务级完整对话历史 JSON",
        },
        {
            "id": "gemini_cli",
            "name": "Gemini CLI",
            "category": "AI CLI",
            "bucket": "Gemini CLI",
            "engine": "universal",
            "paths": [home / ".gemini" / "tmp"],
            "glob": "**/chats/*.json",
            "desc": "Google 官方 Gemini CLI 本地聊天 JSON",
        },
        {
            "id": "aider",
            "name": "Aider",
            "category": "AI CLI",
            "bucket": "Aider",
            "engine": "universal",
            "paths": [home / ".aider.chat.history.md"],
            "glob": "",
            "desc": "Aider 命令行 Markdown 聊天历史",
        },
        {
            "id": "continue_dev",
            "name": "Continue.dev",
            "category": "AI IDE",
            "bucket": "Continue",
            "engine": "universal",
            "paths": [home / ".continue" / "sessions"],
            "glob": "*.json",
            "desc": "Continue.dev 本地 JSON 会话记录",
        },
        {
            "id": "opencode",
            "name": "OpenCode",
            "category": "AI CLI",
            "bucket": "OpenCode",
            "engine": "universal",
            "paths": [local_share / "opencode" / "storage", home / ".opencode"],
            "glob": "**/*.json",
            "desc": "OpenCode 终端代理会话存储",
        },
        {
            "id": "trae",
            "name": "Trae IDE",
            "category": "AI IDE",
            "bucket": "Trae",
            "engine": "universal",
            "paths": [appdata / "Trae" / "User" / "workspaceStorage"],
            "glob": "**/state.vscdb",
            "desc": "Trae IDE 本地 state.vscdb 对话记录",
        },
        {
            "id": "lm_studio",
            "name": "LM Studio / Jan",
            "category": "本地模型客户端",
            "bucket": "LM Studio",
            "engine": "universal",
            "paths": [home / ".lmstudio" / "conversations", home / "jan" / "data" / "threads"],
            "glob": "**/*.json*",
            "desc": "本机离线大模型客户端对话记录",
        },
    ]


def load_custom_connector_dirs(path: Path = DEFAULT_CUSTOM_DIRS_FILE) -> list[str]:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, list):
            return [str(x).strip() for x in data if isinstance(x, str) and str(x).strip()]
    except Exception:
        pass
    return []


def save_custom_connector_dirs(dirs: list[str], path: Path = DEFAULT_CUSTOM_DIRS_FILE) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for d in dirs:
        s = str(d or "").strip()
        if s and s not in seen:
            seen.add(s)
            cleaned.append(s)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return cleaned


def _count_matching_files(paths: list[Path], glob_pat: str, cap: int = 500) -> tuple[bool, int, list[Path]]:
    found_files: list[Path] = []
    any_exists = False
    for p in paths:
        if not p.exists():
            continue
        any_exists = True
        if p.is_file():
            found_files.append(p)
        elif glob_pat:
            try:
                for idx, fp in enumerate(p.glob(glob_pat)):
                    if fp.is_file():
                        found_files.append(fp)
                    if idx >= cap:
                        break
            except OSError:
                continue
    return any_exists, len(found_files), found_files


def detect_all_connectors(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    inbox_dir: Path = DEFAULT_INBOX_DIR,
    custom_dirs_file: Path = DEFAULT_CUSTOM_DIRS_FILE,
) -> dict[str, Any]:
    """像 Orca 一样 100% 自动雷达扫描宿主机已安装的 18 款主流 AI 工具与导出包（纯只读 <150ms）。"""
    ingested_by_bucket: dict[str, int] = {}
    total_sessions = 0
    if db_path.exists():
        try:
            with astore.ArchiveStore(db_path, read_only=True) as st:
                for r in st.conn.execute("SELECT source_bucket, COUNT(*) AS cnt FROM sessions GROUP BY source_bucket"):
                    ingested_by_bucket[str(r["source_bucket"])] = int(r["cnt"])
                total_sessions = sum(ingested_by_bucket.values())
        except Exception:
            pass

    tools: list[dict[str, Any]] = []
    detected_count = 0
    for spec in get_connector_specs():
        exists, fcnt, _ = _count_matching_files(spec["paths"], spec["glob"], cap=400)
        ing_cnt = ingested_by_bucket.get(spec["bucket"], 0)
        detected = exists and (fcnt > 0 or ing_cnt > 0)
        if detected:
            detected_count += 1
        tools.append(
            {
                "id": spec["id"],
                "name": spec["name"],
                "category": spec["category"],
                "bucket": spec["bucket"],
                "engine": spec["engine"],
                "detected": detected,
                "path_exists": exists,
                "files_found": fcnt,
                "ingested_sessions": ing_cnt,
                "desc": spec["desc"],
            }
        )

    # Sort detected tools first, then by ingested count desc
    tools.sort(key=lambda x: (0 if x["detected"] else 1, -x["ingested_sessions"], -x["files_found"], x["name"]))

    inbox_files: list[dict[str, Any]] = []
    if inbox_dir.exists():
        for fp in sorted(inbox_dir.iterdir(), key=lambda p: p.stat().st_mtime if p.exists() else 0, reverse=True):
            if fp.is_file() and fp.suffix.lower() in (".zip", ".json", ".jsonl", ".md", ".txt", ".html"):
                st_f = fp.stat()
                inbox_files.append(
                    {
                        "name": fp.name,
                        "size_mb": round(st_f.st_size / (1024 * 1024), 2),
                        "ext": fp.suffix.lower(),
                    }
                )

    custom_dirs = load_custom_connector_dirs(custom_dirs_file)
    return {
        "total_supported_local_tools": len(tools),
        "detected_local_tools": detected_count,
        "total_ingested_sessions": total_sessions,
        "tools": tools,
        "inbox_files": inbox_files[:30],
        "custom_dirs": [
            {"path": pii.sanitize_text(d, redact_pii=False), "raw_path": d, "exists": Path(d).exists()}
            for d in custom_dirs
        ],
        "supported_upload_formats": [
            "ChatGPT 官方导出 (.zip / conversations.json)",
            "Claude.ai 官方导出 (.zip / conversations.json)",
            "DeepSeek 官方导出 (.zip / .json)",
            "Google Takeout (.zip)",
            "Kimi / 豆包 / 通义 / Cherry Studio / 通用 (.json / .jsonl / .md / .txt / .html)",
        ],
    }


# ==================== 12 NEW DETERMINISTIC LOCAL TOOL PARSERS ====================
def ingest_claude_code_jsonl(store: astore.ArchiveStore, root_dir: Path, full: bool = False) -> dict[str, int]:
    """解析 Anthropic Claude Code (~/.claude/projects/**/*.jsonl) 原始对话与工具调用轨迹。"""
    st_out = {"files": 0, "kept": 0, "skipped": 0}
    if not root_dir.exists():
        return st_out
    for fp in root_dir.rglob("*.jsonl"):
        if not fp.is_file():
            continue
        st_out["files"] += 1
        fstat = fp.stat()
        ck_key = f"cc:{fp.parent.name}/{fp.name}"
        if not full:
            ck = store.get_checkpoint(ck_key)
            if ck and ck["file_size"] == fstat.st_size and ck["mtime_ns"] == fstat.st_mtime_ns:
                st_out["skipped"] += 1
                continue
        msgs: list[dict[str, Any]] = []
        traces: list[dict[str, Any]] = []
        first_ts = ""
        cwd = ""
        try:
            with fp.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    s = line.strip()
                    if not s or not s.startswith("{"):
                        continue
                    try:
                        obj = json.loads(s)
                    except Exception:
                        continue
                    if not cwd and obj.get("cwd"):
                        cwd = str(obj["cwd"])
                    ts = _norm_ts(obj.get("timestamp"))
                    if ts and not first_ts:
                        first_ts = ts
                    mtype = str(obj.get("type") or "").lower()
                    msg_obj = obj.get("message") if isinstance(obj.get("message"), dict) else {}
                    role = str(msg_obj.get("role") or mtype)
                    content = msg_obj.get("content")
                    if isinstance(content, list):
                        text_parts: list[str] = []
                        for blk in content:
                            if not isinstance(blk, dict):
                                continue
                            bt = blk.get("type")
                            if bt == "text" and blk.get("text"):
                                text_parts.append(str(blk["text"]))
                            elif bt == "tool_use":
                                traces.append(
                                    {
                                        "seq": len(traces) + 1,
                                        "ts": ts,
                                        "trace_kind": "tool_call",
                                        "tool_name": str(blk.get("name") or "tool"),
                                        "args_preview": _compact(json.dumps(blk.get("input") or {}, ensure_ascii=False), 160),
                                        "is_error": False,
                                    }
                                )
                            elif bt == "tool_result" and blk.get("is_error"):
                                traces.append(
                                    {
                                        "seq": len(traces) + 1,
                                        "ts": ts,
                                        "trace_kind": "tool_error",
                                        "tool_name": "tool_result",
                                        "is_error": True,
                                        "error_preview": _compact(_extract_text_blocks(blk.get("content")), 180),
                                    }
                                )
                        joined = "\n".join(p.strip() for p in text_parts if p.strip())
                        if joined and role in ("user", "assistant"):
                            msgs.append({"role": role, "ts": ts, "content": joined})
                    elif isinstance(content, str) and content.strip() and role in ("user", "assistant"):
                        msgs.append({"role": role, "ts": ts, "content": content.strip()})
        except OSError:
            continue

        sid = f"cc_{hashlib.sha1(ck_key.encode('utf-8')).hexdigest()[:14]}"
        dstr = _date_from_ts(first_ts, fstat.st_mtime)
        if _store_session_clean(
            store,
            session_id=sid,
            source_platform="Claude Code/JSONL",
            source_bucket="Claude Code",
            title="",
            date_str=dstr,
            messages=msgs,
            traces=traces,
            source_file=str(fp),
            cwd=cwd,
        ):
            st_out["kept"] += 1
        store.set_checkpoint(ck_key, file_path=str(fp), file_size=fstat.st_size, mtime_ns=fstat.st_mtime_ns)
    store.commit()
    return st_out


def _extract_vscdb_chats(vscdb_path: Path, bucket: str, platform: str, store: astore.ArchiveStore, full: bool) -> dict[str, int]:
    """通用只读解析 Cursor / Windsurf / Trae 的 state.vscdb (ItemTable / cursorDiskKV)。"""
    out = {"files": 1, "kept": 0, "skipped": 0}
    fstat = vscdb_path.stat()
    ck_key = f"vscdb:{bucket}:{vscdb_path.parent.name}/{vscdb_path.name}"
    if not full:
        ck = store.get_checkpoint(ck_key)
        if ck and ck["file_size"] == fstat.st_size and ck["mtime_ns"] == fstat.st_mtime_ns:
            out["skipped"] += 1
            return out

    uri = f"file:{vscdb_path.resolve().as_posix()}?mode=ro&immutable=1"
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    except Exception:
        return out

    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        raw_blobs: list[tuple[str, str]] = []
        if "ItemTable" in tables:
            for k, v in conn.execute(
                "SELECT key, value FROM ItemTable WHERE key LIKE '%chat%' OR key LIKE '%aichat%' OR key LIKE '%composer%' OR key LIKE '%cascade%'"
            ):
                if isinstance(v, (str, bytes)):
                    raw_blobs.append((str(k), v.decode("utf-8", errors="replace") if isinstance(v, bytes) else v))
        if "cursorDiskKV" in tables:
            for k, v in conn.execute(
                "SELECT key, value FROM cursorDiskKV WHERE key LIKE 'composerData:%' LIMIT 400"
            ):
                if isinstance(v, (str, bytes)):
                    raw_blobs.append((str(k), v.decode("utf-8", errors="replace") if isinstance(v, bytes) else v))

        for blob_key, raw_str in raw_blobs:
            if not raw_str or not raw_str.lstrip().startswith(("{", "[")):
                continue
            try:
                data = json.loads(raw_str)
            except Exception:
                continue
            tabs: list[dict[str, Any]] = []
            if isinstance(data, dict):
                if isinstance(data.get("tabs"), list):
                    tabs.extend(t for t in data["tabs"] if isinstance(t, dict))
                elif isinstance(data.get("conversation"), list) or isinstance(data.get("bubbles"), list):
                    tabs.append(data)
            elif isinstance(data, list):
                tabs.extend(t for t in data if isinstance(t, dict))

            for idx, tab in enumerate(tabs):
                items = tab.get("bubbles") or tab.get("conversation") or tab.get("messages") or []
                if not isinstance(items, list) or not items:
                    continue
                msgs: list[dict[str, Any]] = []
                first_ts = _norm_ts(tab.get("createdAt") or tab.get("lastSendTime"))
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    t_type = str(it.get("type") or it.get("role") or "").lower()
                    role = "assistant" if t_type in ("ai", "assistant", "2", "bot", "model") else "user"
                    txt = _extract_text_blocks(it.get("text") or it.get("rawText") or it.get("content") or "")
                    ts = _norm_ts(it.get("timestamp") or it.get("createdAt"))
                    if ts and not first_ts:
                        first_ts = ts
                    if txt.strip():
                        msgs.append({"role": role, "ts": ts, "content": txt.strip()})
                if not msgs:
                    continue
                tid = str(tab.get("tabId") or tab.get("composerId") or f"{blob_key}_{idx}")
                prefix = bucket.lower().replace(" ", "")[:6]
                sid = f"{prefix}_{hashlib.sha1((ck_key + ':' + tid).encode('utf-8')).hexdigest()[:14]}"
                dstr = _date_from_ts(first_ts, fstat.st_mtime)
                if _store_session_clean(
                    store,
                    session_id=sid,
                    source_platform=platform,
                    source_bucket=bucket,
                    title=str(tab.get("chatTitle") or tab.get("name") or ""),
                    date_str=dstr,
                    messages=msgs,
                    source_file=str(vscdb_path),
                ):
                    out["kept"] += 1
    finally:
        conn.close()

    store.set_checkpoint(ck_key, file_path=str(vscdb_path), file_size=fstat.st_size, mtime_ns=fstat.st_mtime_ns)
    return out


def ingest_vscode_copilot_json(store: astore.ArchiveStore, root_dir: Path, full: bool = False) -> dict[str, int]:
    """解析 VS Code GitHub Copilot Chat (workspaceStorage/*/chatSessions/*.json)。"""
    out = {"files": 0, "kept": 0, "skipped": 0}
    if not root_dir.exists():
        return out
    for fp in root_dir.glob("*/chatSessions/*.json"):
        if not fp.is_file():
            continue
        out["files"] += 1
        fstat = fp.stat()
        ck_key = f"cop:{fp.parent.parent.name}/{fp.name}"
        if not full:
            ck = store.get_checkpoint(ck_key)
            if ck and ck["file_size"] == fstat.st_size and ck["mtime_ns"] == fstat.st_mtime_ns:
                out["skipped"] += 1
                continue
        try:
            data = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        reqs = data.get("requests") if isinstance(data, dict) else []
        if not isinstance(reqs, list):
            continue
        msgs: list[dict[str, Any]] = []
        first_ts = _norm_ts(data.get("creationDate"))
        for r in reqs:
            if not isinstance(r, dict):
                continue
            ts = _norm_ts(r.get("timestamp"))
            if ts and not first_ts:
                first_ts = ts
            u_txt = _extract_text_blocks((r.get("message") or {}).get("text") if isinstance(r.get("message"), dict) else r.get("message"))
            if u_txt.strip():
                msgs.append({"role": "user", "ts": ts, "content": u_txt.strip()})
            a_txt = _extract_text_blocks(r.get("response"))
            if a_txt.strip():
                msgs.append({"role": "assistant", "ts": ts, "content": a_txt.strip()})
        sid = f"cop_{hashlib.sha1(ck_key.encode('utf-8')).hexdigest()[:14]}"
        dstr = _date_from_ts(first_ts, fstat.st_mtime)
        if _store_session_clean(
            store,
            session_id=sid,
            source_platform="VS Code Copilot/JSON",
            source_bucket="VS Code Copilot",
            title=str(data.get("customTitle") or ""),
            date_str=dstr,
            messages=msgs,
            source_file=str(fp),
        ):
            out["kept"] += 1
        store.set_checkpoint(ck_key, file_path=str(fp), file_size=fstat.st_size, mtime_ns=fstat.st_mtime_ns)
    store.commit()
    return out


def ingest_cline_or_roo_tasks(
    store: astore.ArchiveStore, root_dir: Path, bucket: str, prefix: str, full: bool = False
) -> dict[str, int]:
    """解析 Cline / Roo Code 任务目录 (tasks/*/api_conversation_history.json)。"""
    out = {"files": 0, "kept": 0, "skipped": 0}
    if not root_dir.exists():
        return out
    for fp in root_dir.glob("*/api_conversation_history.json"):
        if not fp.is_file():
            continue
        out["files"] += 1
        fstat = fp.stat()
        ck_key = f"{prefix}:{fp.parent.name}"
        if not full:
            ck = store.get_checkpoint(ck_key)
            if ck and ck["file_size"] == fstat.st_size and ck["mtime_ns"] == fstat.st_mtime_ns:
                out["skipped"] += 1
                continue
        try:
            arr = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            continue
        if not isinstance(arr, list):
            continue
        msgs: list[dict[str, Any]] = []
        for item in arr:
            if not isinstance(item, dict):
                continue
            txt = _extract_text_blocks(item.get("content"))
            if txt.strip():
                msgs.append({"role": str(item.get("role") or "user"), "ts": "", "content": txt.strip()})
        sid = f"{prefix}_{hashlib.sha1(ck_key.encode('utf-8')).hexdigest()[:14]}"
        dstr = _date_from_ts(_norm_ts(fp.parent.name) if fp.parent.name.isdigit() else "", fstat.st_mtime)
        if _store_session_clean(
            store,
            session_id=sid,
            source_platform=f"{bucket}/JSON",
            source_bucket=bucket,
            title="",
            date_str=dstr,
            messages=msgs,
            source_file=str(fp),
        ):
            out["kept"] += 1
        store.set_checkpoint(ck_key, file_path=str(fp), file_size=fstat.st_size, mtime_ns=fstat.st_mtime_ns)
    store.commit()
    return out


def ingest_generic_json_dir(
    store: astore.ArchiveStore,
    root_dir: Path,
    *,
    glob_pat: str,
    bucket: str,
    prefix: str,
    full: bool = False,
) -> dict[str, int]:
    """解析 Gemini CLI / Continue.dev / OpenCode / LM Studio / Jan 的标准对话 JSON/JSONL 文件。"""
    out = {"files": 0, "kept": 0, "skipped": 0}
    if not root_dir.exists():
        return out
    for fp in root_dir.glob(glob_pat):
        if not fp.is_file():
            continue
        out["files"] += 1
        fstat = fp.stat()
        ck_key = f"{prefix}:{fp.parent.name}/{fp.name}"
        if not full:
            ck = store.get_checkpoint(ck_key)
            if ck and ck["file_size"] == fstat.st_size and ck["mtime_ns"] == fstat.st_mtime_ns:
                out["skipped"] += 1
                continue
        res = ingest_uploaded_file(
            fp,
            db_path=store.db_path,
            store=store,
            bucket_override=bucket,
            prefix_override=prefix,
            is_external_upload=False,
        )
        out["kept"] += int(res.get("sessions_imported") or 0)
        store.set_checkpoint(ck_key, file_path=str(fp), file_size=fstat.st_size, mtime_ns=fstat.st_mtime_ns)
    store.commit()
    return out


def ingest_aider_markdown(store: astore.ArchiveStore, md_path: Path, full: bool = False) -> dict[str, int]:
    """解析 Aider (~/.aider.chat.history.md) 按 `# aider chat started at YYYY-MM-DD` 切分会话。"""
    out = {"files": 0, "kept": 0, "skipped": 0}
    if not md_path.exists() or not md_path.is_file():
        return out
    out["files"] = 1
    fstat = md_path.stat()
    ck_key = f"aider:{md_path.name}"
    if not full:
        ck = store.get_checkpoint(ck_key)
        if ck and ck["file_size"] == fstat.st_size and ck["mtime_ns"] == fstat.st_mtime_ns:
            out["skipped"] = 1
            return out
    raw = md_path.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"(?m)^#\s+aider chat started at\s+", raw)
    for idx, blk in enumerate(blocks):
        blk = blk.strip()
        if not blk or idx == 0 and not raw.lstrip().startswith("# aider chat started at"):
            continue
        lines = blk.splitlines()
        d_m = re.match(r"(\d{4}-\d{2}-\d{2})", lines[0].strip())
        dstr = d_m.group(1) if d_m else _date_from_ts("", fstat.st_mtime)
        msgs: list[dict[str, Any]] = []
        cur_role = ""
        cur_buf: list[str] = []
        for ln in lines[1:]:
            if ln.startswith("#### "):
                if cur_role and cur_buf:
                    msgs.append({"role": cur_role, "ts": dstr, "content": "\n".join(cur_buf).strip()})
                cur_role = "user"
                cur_buf = [ln[5:].strip()]
            else:
                if cur_role == "user" and ln.strip() == "":
                    if cur_buf:
                        msgs.append({"role": "user", "ts": dstr, "content": "\n".join(cur_buf).strip()})
                    cur_role = "assistant"
                    cur_buf = []
                elif cur_role:
                    cur_buf.append(ln)
        if cur_role and cur_buf:
            msgs.append({"role": cur_role, "ts": dstr, "content": "\n".join(cur_buf).strip()})
        sid = f"aider_{hashlib.sha1(f'{dstr}_{idx}_{len(msgs)}'.encode('utf-8')).hexdigest()[:14]}"
        if _store_session_clean(
            store,
            session_id=sid,
            source_platform="Aider/Markdown",
            source_bucket="Aider",
            title="",
            date_str=dstr,
            messages=msgs,
            source_file=str(md_path),
        ):
            out["kept"] += 1
    store.set_checkpoint(ck_key, file_path=str(md_path), file_size=fstat.st_size, mtime_ns=fstat.st_mtime_ns)
    store.commit()
    return out


# ==================== CLOUD EXPORTS & DRAG-AND-DROP UNIVERSAL PARSER ====================
def _parse_chatgpt_conversations(conv_list: list[dict[str, Any]], store: astore.ArchiveStore, source_file: str) -> tuple[int, int]:
    """确定性还原 ChatGPT 官方导出 conversations.json（遍历 mapping 树状节点）。"""
    sess_cnt = 0
    msg_cnt = 0
    for idx, conv in enumerate(conv_list):
        if not isinstance(conv, dict) or not isinstance(conv.get("mapping"), dict):
            continue
        mapping = conv["mapping"]
        # Walk backwards from current_node to root for active branch; fallback to ordered values
        chain: list[dict[str, Any]] = []
        cur_id = conv.get("current_node")
        visited: set[str] = set()
        while cur_id and cur_id in mapping and cur_id not in visited:
            visited.add(cur_id)
            node = mapping[cur_id]
            if isinstance(node, dict):
                chain.append(node)
                cur_id = node.get("parent")
            else:
                break
        chain.reverse()
        if not chain:
            chain = [n for n in mapping.values() if isinstance(n, dict)]

        msgs: list[dict[str, Any]] = []
        first_ts = _norm_ts(conv.get("create_time"))
        for node in chain:
            m = node.get("message")
            if not isinstance(m, dict):
                continue
            author = (m.get("author") or {}).get("role") if isinstance(m.get("author"), dict) else ""
            if author not in ("user", "assistant"):
                continue
            txt = _extract_text_blocks(m.get("content"))
            ts = _norm_ts(m.get("create_time"))
            if ts and not first_ts:
                first_ts = ts
            if txt.strip():
                msgs.append({"role": author, "ts": ts, "content": txt.strip()})
        if not msgs:
            continue
        cid = str(conv.get("id") or conv.get("conversation_id") or f"idx_{idx}")
        sid = f"cgpt_{hashlib.sha1(cid.encode('utf-8')).hexdigest()[:14]}"
        dstr = _date_from_ts(first_ts)
        if _store_session_clean(
            store,
            session_id=sid,
            source_platform="ChatGPT/Export",
            source_bucket="ChatGPT",
            title=str(conv.get("title") or ""),
            date_str=dstr,
            messages=msgs,
            source_file=source_file,
        ):
            sess_cnt += 1
            msg_cnt += len(msgs)
    store.commit()
    return sess_cnt, msg_cnt


def _parse_claude_ai_conversations(conv_list: list[dict[str, Any]], store: astore.ArchiveStore, source_file: str) -> tuple[int, int]:
    """确定性还原 Claude.ai 官方导出 conversations.json (chat_messages)。"""
    sess_cnt = 0
    msg_cnt = 0
    for idx, conv in enumerate(conv_list):
        if not isinstance(conv, dict) or not isinstance(conv.get("chat_messages"), list):
            continue
        msgs: list[dict[str, Any]] = []
        first_ts = _norm_ts(conv.get("created_at"))
        for m in conv["chat_messages"]:
            if not isinstance(m, dict):
                continue
            sender = str(m.get("sender") or "").lower()
            role = "user" if sender in ("human", "user") else "assistant"
            txt = str(m.get("text") or "").strip() or _extract_text_blocks(m.get("content"))
            ts = _norm_ts(m.get("created_at"))
            if ts and not first_ts:
                first_ts = ts
            if txt.strip():
                msgs.append({"role": role, "ts": ts, "content": txt.strip()})
        if not msgs:
            continue
        cid = str(conv.get("uuid") or f"cl_{idx}")
        sid = f"clai_{hashlib.sha1(cid.encode('utf-8')).hexdigest()[:14]}"
        dstr = _date_from_ts(first_ts)
        if _store_session_clean(
            store,
            session_id=sid,
            source_platform="Claude.ai/Export",
            source_bucket="Claude.ai",
            title=str(conv.get("name") or ""),
            date_str=dstr,
            messages=msgs,
            source_file=source_file,
        ):
            sess_cnt += 1
            msg_cnt += len(msgs)
    store.commit()
    return sess_cnt, msg_cnt


def _parse_generic_json_conversations(
    data: Any,
    store: astore.ArchiveStore,
    *,
    source_file: str,
    bucket: str = "通用导入",
    prefix: str = "imp",
    is_external_upload: bool = False,
) -> tuple[int, int]:
    """通用确定性解析任意对话 JSON（兼容 Gemini CLI / Continue / LM Studio / Kimi / 豆包 / 通义 / Cherry Studio）。"""
    convs: list[dict[str, Any]] = []
    if isinstance(data, list):
        if data and isinstance(data[0], dict) and ("role" in data[0] or "sender" in data[0] or "author" in data[0]):
            convs = [{"title": Path(source_file).stem, "messages": data}]
        else:
            convs = [x for x in data if isinstance(x, dict)]
    elif isinstance(data, dict):
        for list_k in ("conversations", "sessions", "chats", "threads", "data", "items"):
            if isinstance(data.get(list_k), list) and data[list_k] and isinstance(data[list_k][0], dict):
                if any(mk in data[list_k][0] for mk in ("messages", "history", "mapping", "chat_messages", "turns")):
                    convs = data[list_k]
                    break
        if not convs:
            convs = [data]

    sess_cnt = 0
    msg_cnt = 0
    for idx, conv in enumerate(convs):
        raw_msgs = None
        for mk in ("messages", "history", "turns", "items", "contents"):
            if isinstance(conv.get(mk), list) and conv[mk]:
                raw_msgs = conv[mk]
                break
        if not raw_msgs:
            continue
        msgs: list[dict[str, Any]] = []
        first_ts = _norm_ts(conv.get("created_at") or conv.get("create_time") or conv.get("timestamp") or conv.get("startTime"))
        for rm in raw_msgs:
            if not isinstance(rm, dict):
                continue
            # Handle Continue.dev {"message": {"role": ..., "content": ...}}
            inner = rm.get("message") if isinstance(rm.get("message"), dict) and "role" in rm["message"] else rm
            role = str(inner.get("role") or inner.get("sender") or inner.get("type") or "user").lower()
            txt = _extract_text_blocks(
                inner.get("content")
                if inner.get("content") is not None
                else (inner.get("text") or inner.get("parts") or inner.get("versions"))
            )
            ts = _norm_ts(inner.get("timestamp") or inner.get("created_at") or inner.get("create_time"))
            if ts and not first_ts:
                first_ts = ts
            if txt.strip():
                msgs.append({"role": role, "ts": ts, "content": txt.strip()})
        if not msgs:
            continue
        cid = str(conv.get("id") or conv.get("sessionId") or conv.get("uuid") or f"{source_file}_{idx}")
        sid = f"{prefix}_{hashlib.sha1(cid.encode('utf-8')).hexdigest()[:14]}"
        dstr = _date_from_ts(first_ts)
        if _store_session_clean(
            store,
            session_id=sid,
            source_platform=f"{bucket}/JSON",
            source_bucket=bucket,
            title=str(conv.get("title") or conv.get("name") or Path(source_file).stem),
            date_str=dstr,
            messages=msgs,
            is_external_upload=is_external_upload,
            source_file=source_file,
        ):
            sess_cnt += 1
            msg_cnt += len(msgs)
    store.commit()
    return sess_cnt, msg_cnt


def _parse_markdown_or_text(
    raw_text: str,
    store: astore.ArchiveStore,
    *,
    source_file: str,
    bucket: str = "导入文档",
    is_external_upload: bool = False,
) -> tuple[int, int]:
    """解析拖拽进来的 .md / .txt / .html（自动识别对话轮次或按外部资料整篇入库）。"""
    text = raw_text
    if source_file.lower().endswith((".html", ".htm")):
        text = re.sub(r"<(script|style)[^>]*>[\s\S]*?</\1>", " ", text, flags=re.I)
        text = html_lib.unescape(HTML_TAG_RE.sub("\n", text))
    text = pii.sanitize_text(text).strip()
    if not text:
        return 0, 0

    # Try splitting explicit User/Assistant turns if formatted as exported chat Markdown
    turn_re = re.compile(r"(?m)^(?:#{1,4}\s*|\*\*)?(?:User|Human|用户|提问|Me|Assistant|AI|助手|回答|ChatGPT|Claude|DeepSeek|Gemini)\s*[:：\*]*\s*$")
    matches = list(turn_re.finditer(text))
    msgs: list[dict[str, Any]] = []
    if len(matches) >= 2:
        for i, m in enumerate(matches):
            hdr = m.group(0).lower()
            role = "assistant" if any(k in hdr for k in ("assistant", "ai", "助手", "回答", "chatgpt", "claude", "deepseek", "gemini")) else "user"
            start = m.end()
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[start:end].strip()
            if body:
                msgs.append({"role": role, "ts": "", "content": body})
    if not msgs:
        msgs = [{"role": "user", "ts": "", "content": text[:60000]}]

    d_m = re.search(r"(\d{4}-\d{2}-\d{2})", Path(source_file).name)
    dstr = d_m.group(1) if d_m else dt.date.today().strftime("%Y-%m-%d")
    sid = f"imp_{hashlib.sha1((source_file + ':' + str(len(text))).encode('utf-8')).hexdigest()[:14]}"
    ok = _store_session_clean(
        store,
        session_id=sid,
        source_platform=f"{bucket}/Text",
        source_bucket=bucket,
        title=Path(source_file).stem,
        date_str=dstr,
        messages=msgs,
        is_external_upload=is_external_upload,
        source_file=source_file,
    )
    store.commit()
    return (1, len(msgs)) if ok else (0, 0)


def ingest_uploaded_file(
    file_path: Path,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    store: astore.ArchiveStore | None = None,
    bucket_override: str = "",
    prefix_override: str = "",
    is_external_upload: bool = False,
) -> dict[str, Any]:
    """自动嗅探单个上传/拖拽文件格式并确定性解析入库（ChatGPT / Claude.ai / DeepSeek / Takeout / 通用 JSON/MD/TXT）。"""
    fp = Path(file_path)
    if not fp.exists():
        return {"ok": False, "error": f"文件不存在：{fp.name}"}

    owns_store = store is None
    st = store or astore.ArchiveStore(db_path)
    detected_format = "unknown"
    sessions_imported = 0
    messages_imported = 0

    try:
        ext = fp.suffix.lower()
        if ext == ".zip":
            with zipfile.ZipFile(fp, "r") as zf:
                names = zf.namelist()
                lower_names = {n.lower(): n for n in names}
                # 1. Google Takeout
                if any(n.lower().startswith("takeout/") for n in names):
                    import ingest_raw_sources as ing  # noqa: E402
                    detected_format = "Google Takeout ZIP"
                    t_stats = {"archives": [], "kept": 0, "skipped": 0}
                    ing.ingest_google_takeout_all(st, fp.parent, force=False, stats=t_stats, target_zip=fp)
                    sessions_imported = int(t_stats.get("kept") or 0)
                # 2. conversations.json inside ZIP (ChatGPT vs Claude.ai vs DeepSeek)
                elif "conversations.json" in lower_names or any(n.lower().endswith("/conversations.json") for n in names):
                    c_name = lower_names.get("conversations.json") or next(n for n in names if n.lower().endswith("/conversations.json"))
                    raw = zf.read(c_name).decode("utf-8", errors="replace")
                    data = json.loads(raw)
                    if isinstance(data, list) and data and isinstance(data[0], dict):
                        first = data[0]
                        if "mapping" in first and isinstance(first["mapping"], dict) and "current_node" in first:
                            detected_format = "ChatGPT 官方导出 ZIP"
                            sessions_imported, messages_imported = _parse_chatgpt_conversations(data, st, fp.name)
                        elif "chat_messages" in first:
                            detected_format = "Claude.ai 官方导出 ZIP"
                            sessions_imported, messages_imported = _parse_claude_ai_conversations(data, st, fp.name)
                        elif "mapping" in first and isinstance(first["mapping"], dict):
                            # DeepSeek uses mapping with fragments
                            import ingest_raw_sources as ing  # noqa: E402
                            detected_format = "DeepSeek 官方导出 ZIP"
                            d_stats = {"archives": [], "raw": 0, "kept": 0, "filtered": 0, "skipped": 0}
                            ing.ingest_deepseek_archives(st, fp.parent, force=False, stats=d_stats, target_zip=fp)
                            sessions_imported = int(d_stats.get("kept") or 0)
                        else:
                            detected_format = "通用对话 ZIP"
                            sessions_imported, messages_imported = _parse_generic_json_conversations(
                                data, st, source_file=fp.name, bucket=bucket_override or "导入对话", is_external_upload=is_external_upload
                            )
                else:
                    # Generic ZIP containing .json / .md / .txt files
                    detected_format = "通用归档 ZIP"
                    for inner in names[:120]:
                        low = inner.lower()
                        if inner.endswith("/") or low.startswith("__macosx/"):
                            continue
                        if low.endswith(".json"):
                            try:
                                d_in = json.loads(zf.read(inner).decode("utf-8", errors="replace"))
                                s_c, m_c = _parse_generic_json_conversations(
                                    d_in, st, source_file=f"{fp.name}:{inner}", bucket=bucket_override or "导入归档", is_external_upload=is_external_upload
                                )
                                sessions_imported += s_c
                                messages_imported += m_c
                            except Exception:
                                continue
                        elif low.endswith((".md", ".txt", ".html")):
                            try:
                                s_c, m_c = _parse_markdown_or_text(
                                    zf.read(inner).decode("utf-8", errors="replace"),
                                    st,
                                    source_file=f"{fp.name}:{inner}",
                                    bucket=bucket_override or "导入归档",
                                    is_external_upload=is_external_upload,
                                )
                                sessions_imported += s_c
                                messages_imported += m_c
                            except Exception:
                                continue
        elif ext == ".json":
            data = json.loads(fp.read_text(encoding="utf-8", errors="replace"))
            if isinstance(data, list) and data and isinstance(data[0], dict) and "mapping" in data[0] and "current_node" in data[0]:
                detected_format = "ChatGPT JSON"
                sessions_imported, messages_imported = _parse_chatgpt_conversations(data, st, fp.name)
            elif isinstance(data, list) and data and isinstance(data[0], dict) and "chat_messages" in data[0]:
                detected_format = "Claude.ai JSON"
                sessions_imported, messages_imported = _parse_claude_ai_conversations(data, st, fp.name)
            else:
                detected_format = "通用对话 JSON"
                sessions_imported, messages_imported = _parse_generic_json_conversations(
                    data,
                    st,
                    source_file=str(fp),
                    bucket=bucket_override or "导入对话",
                    prefix=prefix_override or "imp",
                    is_external_upload=is_external_upload,
                )
        elif ext == ".jsonl":
            detected_format = "通用 JSONL"
            msgs: list[dict[str, Any]] = []
            for ln in fp.read_text(encoding="utf-8", errors="replace").splitlines():
                s = ln.strip()
                if not s.startswith("{"):
                    continue
                try:
                    obj = json.loads(s)
                except Exception:
                    continue
                role = str(obj.get("role") or (obj.get("message") or {}).get("role") or "")
                txt = _extract_text_blocks(obj.get("content") or (obj.get("message") or {}).get("content") or obj.get("text"))
                if role and txt.strip():
                    msgs.append({"role": role, "ts": _norm_ts(obj.get("timestamp") or obj.get("created_at")), "content": txt.strip()})
            if msgs:
                sid = f"{prefix_override or 'imp'}_{hashlib.sha1(str(fp).encode('utf-8')).hexdigest()[:14]}"
                dstr = _date_from_ts(msgs[0].get("ts", ""), fp.stat().st_mtime)
                if _store_session_clean(
                    st,
                    session_id=sid,
                    source_platform=f"{bucket_override or '导入对话'}/JSONL",
                    source_bucket=bucket_override or "导入对话",
                    title=fp.stem,
                    date_str=dstr,
                    messages=msgs,
                    is_external_upload=is_external_upload,
                    source_file=str(fp),
                ):
                    sessions_imported = 1
                    messages_imported = len(msgs)
                st.commit()
        elif ext in (".md", ".txt", ".html", ".htm"):
            detected_format = f"文本/笔记 ({ext})"
            sessions_imported, messages_imported = _parse_markdown_or_text(
                fp.read_text(encoding="utf-8", errors="replace"),
                st,
                source_file=str(fp),
                bucket=bucket_override or ("外部导入资料" if is_external_upload else "导入对话"),
                is_external_upload=is_external_upload,
            )
        else:
            return {"ok": False, "error": f"暂不支持的文件后缀：{ext}（支持 .zip / .json / .jsonl / .md / .txt / .html）"}

        return {
            "ok": True,
            "file": fp.name,
            "detected_format": detected_format,
            "sessions_imported": sessions_imported,
            "messages_imported": messages_imported,
        }
    except Exception as exc:
        return {"ok": False, "file": fp.name, "error": str(exc)}
    finally:
        if owns_store:
            st.close()


def run_universal_local_connectors(
    store: astore.ArchiveStore,
    *,
    full: bool = False,
    custom_dirs_file: Path = DEFAULT_CUSTOM_DIRS_FILE,
) -> dict[str, Any]:
    """执行全部 12 款新增主流本地 AI 工具 + 用户自定义目录的增量解析，并合流写入同一个 ArchiveStore。"""
    t0 = time.perf_counter()
    results: dict[str, Any] = {}
    specs = {s["id"]: s for s in get_connector_specs() if s["engine"] == "universal"}

    # 1. Claude Code
    cc_dir = specs["claude_code"]["paths"][0]
    if cc_dir.exists():
        results["claude_code"] = ingest_claude_code_jsonl(store, cc_dir, full=full)

    # 2. Cursor / Windsurf / Trae (VS Code fork state.vscdb)
    for cid, bucket, plat in (
        ("cursor", "Cursor", "Cursor/state.vscdb"),
        ("windsurf", "Windsurf", "Windsurf/state.vscdb"),
        ("trae", "Trae", "Trae/state.vscdb"),
    ):
        tot = {"files": 0, "kept": 0, "skipped": 0}
        for root_p in specs[cid]["paths"]:
            if not root_p.exists():
                continue
            for vdb in root_p.glob("**/state.vscdb"):
                if vdb.is_file():
                    r = _extract_vscdb_chats(vdb, bucket, plat, store, full)
                    tot["files"] += r["files"]
                    tot["kept"] += r["kept"]
                    tot["skipped"] += r["skipped"]
        if tot["files"] > 0:
            store.commit()
            results[cid] = tot

    # 3. VS Code Copilot Chat
    cop_dir = specs["vscode_copilot"]["paths"][0]
    if cop_dir.exists():
        r = ingest_vscode_copilot_json(store, cop_dir, full=full)
        if r["files"] > 0:
            results["vscode_copilot"] = r

    # 4. Cline & Roo Code
    for cid, bucket, pfx in (("cline", "Cline", "cline"), ("roo_code", "Roo Code", "roo")):
        c_dir = specs[cid]["paths"][0]
        if c_dir.exists():
            r = ingest_cline_or_roo_tasks(store, c_dir, bucket, pfx, full=full)
            if r["files"] > 0:
                results[cid] = r

    # 5. Gemini CLI / Continue / OpenCode / LM Studio & Jan
    for cid, bucket, pfx in (
        ("gemini_cli", "Gemini CLI", "gcli"),
        ("continue_dev", "Continue", "cont"),
        ("opencode", "OpenCode", "opcd"),
        ("lm_studio", "LM Studio", "lms"),
    ):
        tot = {"files": 0, "kept": 0, "skipped": 0}
        for rp in specs[cid]["paths"]:
            if rp.exists():
                r = ingest_generic_json_dir(store, rp, glob_pat=specs[cid]["glob"], bucket=bucket, prefix=pfx, full=full)
                tot["files"] += r["files"]
                tot["kept"] += r["kept"]
                tot["skipped"] += r["skipped"]
        if tot["files"] > 0:
            results[cid] = tot

    # 6. Aider
    aider_p = specs["aider"]["paths"][0]
    if aider_p.exists():
        results["aider"] = ingest_aider_markdown(store, aider_p, full=full)

    # 7. User-configured custom directories
    custom_kept = 0
    for cdir_str in load_custom_connector_dirs(custom_dirs_file):
        cdir = Path(cdir_str)
        if not cdir.exists():
            continue
        for fp in cdir.rglob("*"):
            if fp.is_file() and fp.suffix.lower() in (".zip", ".json", ".jsonl", ".md", ".txt"):
                fstat = fp.stat()
                ck_key = f"cust:{hashlib.sha1(str(fp).encode('utf-8')).hexdigest()[:14]}"
                if not full:
                    ck = store.get_checkpoint(ck_key)
                    if ck and ck["file_size"] == fstat.st_size and ck["mtime_ns"] == fstat.st_mtime_ns:
                        continue
                r = ingest_uploaded_file(fp, store=store, bucket_override=cdir.name or "自定义目录", prefix_override="cust")
                custom_kept += int(r.get("sessions_imported") or 0)
                store.set_checkpoint(ck_key, file_path=str(fp), file_size=fstat.st_size, mtime_ns=fstat.st_mtime_ns)
        store.commit()
    if custom_kept:
        results["custom_dirs"] = {"kept": custom_kept}

    return {
        "status": "UNIVERSAL_CONNECTORS_OK",
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "connectors": results,
        "total_new_sessions": sum(int(v.get("kept") or 0) for v in results.values()),
    }


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "detect"
    if cmd == "detect":
        print(json.dumps(detect_all_connectors(), ensure_ascii=False, indent=2))
        return 0
    if cmd == "scan":
        full = "--full" in sys.argv
        with astore.ArchiveStore(DEFAULT_DB_PATH) as st:
            res = run_universal_local_connectors(st, full=full)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
