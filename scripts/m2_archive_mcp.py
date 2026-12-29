#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
MyLifeOS M2 Tier-0 无损原文按需下钻 MCP Server & CLI 查看器 (m2_archive_mcp.py)
纯 Python 3.12+ 标准库实现，零第三方依赖，零个人/业务/固定盘符硬编码。

核心特性：
1. 严格遵循 MCP stdio 协议（newline-delimited JSON-RPC 2.0，\n-LF 帧定界，非 Content-Length）；
2. Windows 下强制 msvcrt.setmode(O_BINARY) + sys.stdin/stdout.buffer 读写 UTF-8 + 立即 flush，
   绝不向 stdout 打印任何日志，对无 id 的 notification 严格静默不回包；
3. 工具前缀统一为 archive_*（与 mcpvault 及 DOC-02 C03 零命名冲突）：
   - archive_get_stats
   - archive_search_verbatim  (CJK 2字+中英混排 FTS5 毫秒检索)
   - archive_get_outline      (会话轮次目录与行为计数概览)
   - archive_get_turns        (分页防爆 Token 逐字原文下钻，默认 max_chars=8000)
   - archive_get_trace        (结构化工具调用/技能读取/报错元数据轨)
   - archive_get_hot_rules    (读取独立 ops_memory/HOT_RULES.md 并记录真实命中计数；--blind-mode 下物理禁用)
4. 同步提供人类可读 CLI 模式 (--cli stats|search|outline|show|trace)，随时命令行直查原话。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402

DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DEFAULT_OPS_MEMORY_DIR = REPO_ROOT / "ops_memory"
SERVER_NAME = "mylifeos-m2-archive"
SERVER_VERSION = "2.2.0"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

RULE_ID_RE = re.compile(r"\b(R-\d{2,4})\b")


def _log_stderr(msg: str) -> None:
    try:
        sys.stderr.write(f"[{SERVER_NAME}] {msg}\n")
        sys.stderr.flush()
    except Exception:
        pass


def build_tool_definitions(blind_mode: bool) -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = [
        {
            "name": "archive_get_stats",
            "description": "Get Tier-0 lossless archive statistics (sessions, verbatim messages, agent traces, errors, date range, DB size).",
            "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        },
        {
            "name": "archive_search_verbatim",
            "description": "Full-text search across 100% verbatim sanitized conversation history (supports 2-char Chinese, mixed CJK+ASCII, and English prefix queries).",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query (Chinese/English keywords)."},
                    "platform": {"type": "string", "description": "Optional platform filter substring (e.g. DeepSeek, WorkBuddy, OpenClaw, Codex, Antigravity, DSH, Gemini)."},
                    "date_from": {"type": "string", "description": "Optional start date YYYY-MM-DD."},
                    "date_to": {"type": "string", "description": "Optional end date YYYY-MM-DD."},
                    "exclude_external": {"type": "boolean", "description": "If true, exclude external uploads (is_external_upload=true).", "default": False},
                    "limit": {"type": "integer", "description": "Max results (1-50, default 10).", "default": 10},
                    "snippet_chars": {"type": "integer", "description": "Snippet length per hit (default 280).", "default": 280},
                },
                "required": ["query"],
            },
        },
        {
            "name": "archive_get_outline",
            "description": "Get session metadata, tool/error/interrupt counts, and turn-by-turn short preview outline without loading full text.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string", "description": "Archive session_id (from Obsidian frontmatter archive_session_id or search results)."},
                    "max_turns": {"type": "integer", "description": "Max outline rows (1-200, default 40).", "default": 40},
                },
                "required": ["session_id"],
            },
        },
        {
            "name": "archive_get_turns",
            "description": "Read paginated verbatim conversation turns for a session with strict max_chars budget guard to prevent token overflow.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string", "description": "Archive session_id."},
                    "start_turn": {"type": "integer", "description": "1-based starting turn number (default 1).", "default": 1},
                    "limit": {"type": "integer", "description": "Max turns per page (1-100, default 20).", "default": 20},
                    "max_chars": {"type": "integer", "description": "Character budget guard (500-32000, default 8000).", "default": 8000},
                },
                "required": ["session_id"],
            },
        },
        {
            "name": "archive_get_trace",
            "description": "Inspect structured agent execution traces (tool calls, skill reads, tool errors, user interrupts, context compactions) for a session.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string", "description": "Archive session_id."},
                    "errors_only": {"type": "boolean", "description": "If true, return only error traces.", "default": False},
                    "limit": {"type": "integer", "description": "Max trace rows (1-200, default 50).", "default": 50},
                },
                "required": ["session_id"],
            },
        },
    ]
    if not blind_mode:
        tools.append(
            {
                "name": "archive_get_hot_rules",
                "description": "Read active operational HOT_RULES.md from sibling ops_memory/ (strictly outside M4 blind-test vault) and log real rule hits.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "ide_name": {"type": "string", "description": "Calling IDE or agent name (e.g. antigravity, workbuddy, codex, dsh).", "default": ""},
                        "session_id": {"type": "string", "description": "Optional current session_id for audit logging.", "default": ""},
                    },
                },
            }
        )
    return tools


class ArchiveMCPHandler:
    def __init__(self, db_path: Path, ops_memory_dir: Path, *, blind_mode: bool = False) -> None:
        self.db_path = Path(db_path)
        self.ops_memory_dir = Path(ops_memory_dir)
        self.blind_mode = blind_mode
        self.tools = build_tool_definitions(blind_mode)

    def _open_ro(self) -> astore.ArchiveStore:
        if not self.db_path.exists():
            raise FileNotFoundError(f"Archive DB not found: {self.db_path}")
        return astore.ArchiveStore(self.db_path, read_only=True)

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        args = arguments or {}
        if name == "archive_get_stats":
            with self._open_ro() as st:
                return st.get_stats()

        if name == "archive_search_verbatim":
            query = str(args.get("query") or "").strip()
            if not query:
                raise ValueError("query is required")
            with self._open_ro() as st:
                hits = st.search_verbatim(
                    query,
                    platform=args.get("platform"),
                    date_from=args.get("date_from"),
                    date_to=args.get("date_to"),
                    exclude_external=bool(args.get("exclude_external", False)),
                    limit=int(args.get("limit", 10)),
                    snippet_chars=int(args.get("snippet_chars", 280)),
                )
            return {"query": query, "count": len(hits), "hits": hits}

        if name == "archive_get_outline":
            sid = str(args.get("session_id") or "").strip()
            if not sid:
                raise ValueError("session_id is required")
            with self._open_ro() as st:
                res = st.get_session_outline(sid, max_turns=int(args.get("max_turns", 40)))
            if res is None:
                return {"found": False, "session_id": sid}
            return {"found": True, **res}

        if name == "archive_get_turns":
            sid = str(args.get("session_id") or "").strip()
            if not sid:
                raise ValueError("session_id is required")
            with self._open_ro() as st:
                res = st.get_turn_range(
                    sid,
                    start_turn=int(args.get("start_turn", 1)),
                    limit=int(args.get("limit", 20)),
                    max_chars=int(args.get("max_chars", 8000)),
                )
            if res is None:
                return {"found": False, "session_id": sid}
            return {"found": True, **res}

        if name == "archive_get_trace":
            sid = str(args.get("session_id") or "").strip()
            if not sid:
                raise ValueError("session_id is required")
            with self._open_ro() as st:
                rows = st.get_agent_traces(
                    sid,
                    errors_only=bool(args.get("errors_only", False)),
                    limit=int(args.get("limit", 50)),
                )
            return {"session_id": sid, "count": len(rows), "traces": rows}

        if name == "archive_get_hot_rules":
            if self.blind_mode:
                raise PermissionError("archive_get_hot_rules is disabled in --blind-mode (M4 blind-test isolation)")
            hot_file = self.ops_memory_dir / "HOT_RULES.md"
            if not hot_file.exists():
                return {"exists": False, "content": "", "logged_rules": []}
            content = hot_file.read_text(encoding="utf-8", errors="replace")
            rule_ids = list(dict.fromkeys(RULE_ID_RE.findall(content)))
            ide_name = str(args.get("ide_name") or "").strip()
            sess_id = str(args.get("session_id") or "").strip()
            if rule_ids and self.db_path.exists():
                try:
                    with astore.ArchiveStore(self.db_path, read_only=False) as rw:
                        for rid in rule_ids:
                            rw.log_rule_usage(rid, ide_name=ide_name, session_id=sess_id)
                        rw.commit()
                except Exception as exc:
                    _log_stderr(f"rule_usage_log skipped: {exc}")
            return {"exists": True, "line_count": len(content.splitlines()), "logged_rules": rule_ids, "content": content}

        raise KeyError(f"Unknown tool: {name}")

    def handle_jsonrpc(self, req: dict[str, Any]) -> dict[str, Any] | None:
        # JSON-RPC 2.0 notification (no 'id') -> MUST NOT emit any response!
        has_id = "id" in req
        req_id = req.get("id")
        method = str(req.get("method") or "")
        params = req.get("params") or {}

        if not has_id:
            return None

        if method == "initialize":
            client_ver = str(params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": client_ver,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": self.tools}}

        if method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") or {}
            try:
                data = self.call_tool(tname, targs)
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    },
                }
            except PermissionError as exc:
                return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": str(exc)}}
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }


def run_stdio_server(handler: ArchiveMCPHandler) -> int:
    if sys.platform == "win32":
        import msvcrt

        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)

    in_buf = sys.stdin.buffer
    out_buf = sys.stdout.buffer

    while True:
        raw_line = in_buf.readline()
        if not raw_line:
            break
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception as exc:
            err_resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": f"Parse error: {exc}"}}
            out_buf.write((json.dumps(err_resp, ensure_ascii=False) + "\n").encode("utf-8"))
            out_buf.flush()
            continue

        if not isinstance(req, dict):
            continue
        resp = handler.handle_jsonrpc(req)
        if resp is not None:
            out_buf.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
            out_buf.flush()
    return 0


def run_cli(handler: ArchiveMCPHandler, argv: list[str]) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sub = argparse.ArgumentParser(prog="m2_archive_mcp --cli")
    sp = sub.add_subparsers(dest="cmd", required=True)

    sp.add_parser("stats", help="查看无损库总体统计")

    p_search = sp.add_parser("search", help="全文检索无损原话")
    p_search.add_argument("query", type=str)
    p_search.add_argument("--platform", type=str, default=None)
    p_search.add_argument("--date-from", type=str, default=None)
    p_search.add_argument("--date-to", type=str, default=None)
    p_search.add_argument("--exclude-external", action="store_true")
    p_search.add_argument("--limit", type=int, default=10)

    p_out = sp.add_parser("outline", help="查看单会话轮次大纲")
    p_out.add_argument("session_id", type=str)
    p_out.add_argument("--max-turns", type=int, default=40)

    p_show = sp.add_parser("show", help="分页查看单会话无损原话")
    p_show.add_argument("session_id", type=str)
    p_show.add_argument("--start", type=int, default=1)
    p_show.add_argument("--limit", type=int, default=20)
    p_show.add_argument("--max-chars", type=int, default=8000)

    p_tr = sp.add_parser("trace", help="查看单会话 Agent 行为轨迹")
    p_tr.add_argument("session_id", type=str)
    p_tr.add_argument("--errors-only", action="store_true")
    p_tr.add_argument("--limit", type=int, default=50)

    cargs = sub.parse_args(argv)
    if cargs.cmd == "stats":
        out = handler.call_tool("archive_get_stats", {})
    elif cargs.cmd == "search":
        out = handler.call_tool(
            "archive_search_verbatim",
            {
                "query": cargs.query,
                "platform": cargs.platform,
                "date_from": cargs.date_from,
                "date_to": cargs.date_to,
                "exclude_external": cargs.exclude_external,
                "limit": cargs.limit,
            },
        )
    elif cargs.cmd == "outline":
        out = handler.call_tool("archive_get_outline", {"session_id": cargs.session_id, "max_turns": cargs.max_turns})
    elif cargs.cmd == "show":
        out = handler.call_tool(
            "archive_get_turns",
            {"session_id": cargs.session_id, "start_turn": cargs.start, "limit": cargs.limit, "max_chars": cargs.max_chars},
        )
    else:
        out = handler.call_tool(
            "archive_get_trace",
            {"session_id": cargs.session_id, "errors_only": cargs.errors_only, "limit": cargs.limit},
        )
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="MyLifeOS M2 Tier-0 Binary Stdio MCP Server & CLI")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--ops-memory-dir", type=Path, default=DEFAULT_OPS_MEMORY_DIR)
    parser.add_argument("--blind-mode", action="store_true", help="M4 盲测模式：物理隐藏并禁用 archive_get_hot_rules")
    parser.add_argument("--cli", nargs=argparse.REMAINDER, help="人类可读 CLI 查看模式 (stats|search|outline|show|trace)")
    args = parser.parse_args()

    handler = ArchiveMCPHandler(args.db_path, args.ops_memory_dir, blind_mode=args.blind_mode)
    if args.cli:
        return run_cli(handler, args.cli)
    return run_stdio_server(handler)


if __name__ == "__main__":
    raise SystemExit(main())
