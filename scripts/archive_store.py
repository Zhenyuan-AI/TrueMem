#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
MyLifeOS M2 Tier-0 无损双轨全文库与单一事实源零件 (archive_store.py)
纯 Python 3.12+ 标准库 (sqlite3 + FTS5) 实现，零第三方依赖，零个人/业务/固定盘符硬编码。

核心职责（DOC-02 §4.4 Tier-0 原始证据仓，归属 M2）：
1. 单文件 SQLite (WAL 模式) 统一管理 7 张模块化表：
   - checkpoints    : 文件级字节偏移 / 4KB头Hash / SQLite WAL 感知真增量游标
   - sessions       : 跨 9 平台统一会话元数据（SSOT 主表）
   - messages + FTS : 100% 无损脱敏原文 + contentless CJK 空格预分词 FTS5（2字中文 <1ms，体积缩 4.8x）
   - agent_traces   : 纯结构化工具/技能/报错元数据轨（严禁存 .env 内容与大体积 stdout）
   - vault_nodes    : Obsidian Upsert 增量不可变路径清单（防双链断裂）
   - rule_usage_log : 规则真实命中日志（为 HOT/WARM/COLD 晋升提供真计数）
   - dream_state    : Dream 门控状态（支持 >=24h 且 >=5 新会话自动门控）
2. 写入前强制经 pii_sanitizer.sanitize_text() 脱敏；提供全库防泄漏审计探针 audit_db_for_leaks()。
3. 提供分页防爆 Token 的按需下钻查询 API（get_session_outline / get_turn_range / search_verbatim / get_agent_traces）。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pii_sanitizer as pii  # noqa: E402

DEFAULT_DB_PATH = REPO_ROOT / "knowledge" / "lossless_archive.db"

CJK_CHAR_RE = re.compile(r"([\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff])")
SAFE_ASCII_TOK_RE = re.compile(r"^[A-Za-z0-9_.\-\/]+\*?$")

MAX_ARGS_PREVIEW = 512
MAX_ERROR_PREVIEW = 1024

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS checkpoints (
    source_key        TEXT PRIMARY KEY,
    file_path         TEXT NOT NULL,
    file_size         INTEGER NOT NULL DEFAULT 0,
    mtime_ns          INTEGER NOT NULL DEFAULT 0,
    header_sha256     TEXT NOT NULL DEFAULT '',
    wal_size          INTEGER NOT NULL DEFAULT 0,
    wal_mtime_ns      INTEGER NOT NULL DEFAULT 0,
    last_byte_offset  INTEGER NOT NULL DEFAULT 0,
    last_rowid        INTEGER NOT NULL DEFAULT 0,
    meta_json         TEXT NOT NULL DEFAULT '{}',
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    session_id         TEXT PRIMARY KEY,
    source_platform    TEXT NOT NULL,
    source_bucket      TEXT NOT NULL,
    date_str           TEXT NOT NULL DEFAULT 'unknown',
    title              TEXT NOT NULL,
    cwd                TEXT NOT NULL DEFAULT '',
    is_external_upload INTEGER NOT NULL DEFAULT 0,
    turn_count         INTEGER NOT NULL DEFAULT 0,
    tool_call_count    INTEGER NOT NULL DEFAULT 0,
    error_count        INTEGER NOT NULL DEFAULT 0,
    skill_read_count   INTEGER NOT NULL DEFAULT 0,
    interrupted_count  INTEGER NOT NULL DEFAULT 0,
    compaction_count   INTEGER NOT NULL DEFAULT 0,
    summary            TEXT NOT NULL DEFAULT '',
    detail_preview     TEXT NOT NULL DEFAULT '',
    paths_json         TEXT NOT NULL DEFAULT '[]',
    raw_refs_json      TEXT NOT NULL DEFAULT '[]',
    weight             REAL NOT NULL DEFAULT 1.5,
    source_file        TEXT NOT NULL DEFAULT '',
    updated_at         TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sessions_date ON sessions(date_str);
CREATE INDEX IF NOT EXISTS idx_sessions_platform ON sessions(source_platform);
CREATE INDEX IF NOT EXISTS idx_sessions_bucket ON sessions(source_bucket);
CREATE INDEX IF NOT EXISTS idx_sessions_source_file ON sessions(source_file);

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    turn_no     INTEGER NOT NULL,
    role        TEXT NOT NULL,
    ts          TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL,
    char_len    INTEGER NOT NULL DEFAULT 0,
    UNIQUE(session_id, turn_no),
    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_session_turn ON messages(session_id, turn_no);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content,
    content='',
    contentless_delete=1,
    tokenize='unicode61'
);

CREATE TABLE IF NOT EXISTS agent_traces (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id    TEXT NOT NULL,
    seq           INTEGER NOT NULL,
    trace_kind    TEXT NOT NULL,
    tool_name     TEXT NOT NULL DEFAULT '',
    target_path   TEXT NOT NULL DEFAULT '',
    skill_name    TEXT NOT NULL DEFAULT '',
    is_error      INTEGER NOT NULL DEFAULT 0,
    exit_code     INTEGER,
    args_preview  TEXT NOT NULL DEFAULT '',
    error_preview TEXT NOT NULL DEFAULT '',
    source_file   TEXT NOT NULL DEFAULT '',
    byte_offset   INTEGER NOT NULL DEFAULT 0,
    ts            TEXT NOT NULL DEFAULT '',
    UNIQUE(session_id, seq),
    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_traces_session ON agent_traces(session_id, seq);
CREATE INDEX IF NOT EXISTS idx_traces_error ON agent_traces(is_error, tool_name);
CREATE INDEX IF NOT EXISTS idx_traces_skill ON agent_traces(skill_name);
CREATE INDEX IF NOT EXISTS idx_traces_kind ON agent_traces(trace_kind);

CREATE TABLE IF NOT EXISTS vault_nodes (
    node_key       TEXT PRIMARY KEY,
    rel_path       TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    node_type      TEXT NOT NULL DEFAULT 'record',
    updated_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rule_usage_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    rule_id    TEXT NOT NULL,
    ide_name   TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    used_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rule_usage_rule ON rule_usage_log(rule_id, used_at);

CREATE TABLE IF NOT EXISTS dream_state (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def now_iso() -> str:
    return dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def compute_file_header_sha256(path: Path, nbytes: int = 4096) -> str:
    try:
        with path.open("rb") as fh:
            return hashlib.sha256(fh.read(nbytes)).hexdigest()
    except OSError:
        return ""


def cjk_space_tokenize(text: str) -> str:
    """将每个 CJK 字符前后插空格，使 SQLite FTS5 unicode61 原生精确索引任意 2 字/N 字中文与中英混排词。"""
    if not text:
        return ""
    return re.sub(r"\s+", " ", CJK_CHAR_RE.sub(r" \1 ", text)).strip()


def build_fts_query(raw_query: str) -> str:
    """把用户输入查询安全重写为 CJK-safe FTS5 查询表达式，杜绝语法注入与 2 字中文 0 命中。"""
    q = (raw_query or "").strip()
    if not q:
        return ""
    tokens = [t for t in re.split(r"\s+", q) if t]
    clauses: list[str] = []
    for tok in tokens:
        if CJK_CHAR_RE.search(tok):
            spaced = cjk_space_tokenize(tok)
            safe_spaced = spaced.replace('"', "")
            if safe_spaced:
                clauses.append(f'"{safe_spaced}"')
        else:
            cleaned = re.sub(r'["\'^():;{}\[\]]+', "", tok).strip()
            if not cleaned:
                continue
            if cleaned.endswith("*") and len(cleaned) >= 2 and re.fullmatch(r"[A-Za-z0-9_]+", cleaned[:-1]):
                clauses.append(cleaned)
            else:
                clauses.append(f'"{cleaned}"')
    return " AND ".join(clauses)


def extract_snippet(raw_text: str, query: str, max_chars: int = 280) -> str:
    """从原始未加空格文本中围绕关键词精准截取可读片段。"""
    if not raw_text:
        return ""
    clean = re.sub(r"\s+", " ", raw_text).strip()
    if len(clean) <= max_chars:
        return clean
    tokens = [t.rstrip("*") for t in re.split(r"\s+", (query or "").strip()) if t]
    pos = -1
    low = clean.lower()
    for tok in tokens:
        if not tok:
            continue
        idx = low.find(tok.lower())
        if idx != -1:
            pos = idx
            break
    if pos == -1:
        return clean[: max_chars - 1].rstrip() + "…"
    half = max_chars // 2
    start = max(0, pos - half // 2)
    end = min(len(clean), start + max_chars)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    return f"{prefix}{clean[start:end].strip()}{suffix}"


def _sanitize_trace_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """强制结构化元数据策略：敏感文件仅留路径元数据，严禁落盘 .env 内容或大段 stdout。"""
    target_path = pii.sanitize_text(str(entry.get("target_path") or ""), redact_pii=False)[:300]
    sensitive = pii.is_sensitive_path(target_path)
    if sensitive:
        args_prev = "[SENSITIVE_PATH_METADATA_ONLY]"
        err_prev = "[SENSITIVE_PATH_METADATA_ONLY]" if entry.get("error_preview") else ""
    else:
        raw_args = str(entry.get("args_preview") or "")[: MAX_ARGS_PREVIEW * 2]
        raw_err = str(entry.get("error_preview") or "")[: MAX_ERROR_PREVIEW * 2]
        args_prev = pii.sanitize_text(raw_args)[:MAX_ARGS_PREVIEW]
        err_prev = pii.sanitize_text(raw_err)[:MAX_ERROR_PREVIEW]

    return {
        "seq": int(entry.get("seq", 0)),
        "trace_kind": str(entry.get("trace_kind") or "tool_call")[:64],
        "tool_name": pii.sanitize_text(str(entry.get("tool_name") or ""), redact_pii=False)[:120],
        "target_path": target_path,
        "skill_name": pii.sanitize_text(str(entry.get("skill_name") or ""), redact_pii=False)[:160],
        "is_error": 1 if entry.get("is_error") else 0,
        "exit_code": int(entry["exit_code"]) if entry.get("exit_code") is not None else None,
        "args_preview": args_prev,
        "error_preview": err_prev,
        "source_file": pii.sanitize_text(str(entry.get("source_file") or ""), redact_pii=False)[:300],
        "byte_offset": int(entry.get("byte_offset") or 0),
        "ts": str(entry.get("ts") or "")[:32],
    }


def connect_ro_safe(db_path: Path | str, *, timeout: float = 15.0) -> sqlite3.Connection:
    """跨 Windows/Linux WAL 模式安全只读连接：优先以 query_only=ON 打开以正常映射 -shm，只读文件系统回退 ?mode=ro。"""
    p = Path(db_path)
    try:
        con = sqlite3.connect(str(p), timeout=timeout)
        con.execute("PRAGMA query_only=ON")
        con.execute("PRAGMA temp_store=MEMORY")
        return con
    except sqlite3.OperationalError:
        try:
            return sqlite3.connect(f"file:{p.as_posix()}?mode=ro", uri=True, timeout=timeout)
        except sqlite3.OperationalError:
            return sqlite3.connect(f"file:{p.as_posix()}?mode=ro&immutable=1", uri=True, timeout=timeout)


class ArchiveStore:
    """Tier-0 无损双轨全文库与单一事实源封装。"""

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH, *, read_only: bool = False) -> None:
        self.db_path = Path(db_path)
        self.read_only = read_only
        if not read_only:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self.conn = sqlite3.connect(str(self.db_path), timeout=30.0)
            self.conn.row_factory = sqlite3.Row
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self.conn.execute("PRAGMA temp_store=MEMORY")
            self.conn.execute("PRAGMA mmap_size=268435456")
            self.conn.executescript(SCHEMA_SQL)
            self.conn.commit()
        else:
            self.conn = connect_ro_safe(self.db_path, timeout=15.0)
            self.conn.row_factory = sqlite3.Row

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    def __enter__(self) -> "ArchiveStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    # ---------------- Checkpoints ----------------
    def get_checkpoint(self, source_key: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM checkpoints WHERE source_key = ?", (source_key,)).fetchone()
        return dict(row) if row else None

    def set_checkpoint(
        self,
        source_key: str,
        *,
        file_path: str,
        file_size: int = 0,
        mtime_ns: int = 0,
        header_sha256: str = "",
        wal_size: int = 0,
        wal_mtime_ns: int = 0,
        last_byte_offset: int = 0,
        last_rowid: int = 0,
        meta: dict[str, Any] | None = None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO checkpoints (
                source_key, file_path, file_size, mtime_ns, header_sha256,
                wal_size, wal_mtime_ns, last_byte_offset, last_rowid, meta_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_key) DO UPDATE SET
                file_path=excluded.file_path,
                file_size=excluded.file_size,
                mtime_ns=excluded.mtime_ns,
                header_sha256=excluded.header_sha256,
                wal_size=excluded.wal_size,
                wal_mtime_ns=excluded.wal_mtime_ns,
                last_byte_offset=excluded.last_byte_offset,
                last_rowid=excluded.last_rowid,
                meta_json=excluded.meta_json,
                updated_at=excluded.updated_at
            """,
            (
                source_key,
                pii.sanitize_text(file_path, redact_pii=False),
                int(file_size),
                int(mtime_ns),
                header_sha256,
                int(wal_size),
                int(wal_mtime_ns),
                int(last_byte_offset),
                int(last_rowid),
                json.dumps(meta or {}, ensure_ascii=False),
                now_iso(),
            ),
        )

    # ---------------- Sessions ----------------
    def upsert_session(
        self,
        *,
        session_id: str,
        source_platform: str,
        source_bucket: str,
        date_str: str,
        title: str,
        cwd: str = "",
        is_external_upload: bool = False,
        turn_count: int = 0,
        tool_call_count: int = 0,
        error_count: int = 0,
        skill_read_count: int = 0,
        interrupted_count: int = 0,
        compaction_count: int = 0,
        summary: str = "",
        detail_preview: str = "",
        paths: list[str] | None = None,
        raw_refs: list[dict[str, Any]] | None = None,
        weight: float = 1.5,
        source_file: str = "",
    ) -> None:
        clean_paths = [pii.sanitize_text(str(p), redact_pii=False) for p in (paths or []) if p]
        self.conn.execute(
            """
            INSERT INTO sessions (
                session_id, source_platform, source_bucket, date_str, title, cwd,
                is_external_upload, turn_count, tool_call_count, error_count,
                skill_read_count, interrupted_count, compaction_count,
                summary, detail_preview, paths_json, raw_refs_json, weight, source_file, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                source_platform=excluded.source_platform,
                source_bucket=excluded.source_bucket,
                date_str=excluded.date_str,
                title=excluded.title,
                cwd=excluded.cwd,
                is_external_upload=excluded.is_external_upload,
                turn_count=excluded.turn_count,
                tool_call_count=excluded.tool_call_count,
                error_count=excluded.error_count,
                skill_read_count=excluded.skill_read_count,
                interrupted_count=excluded.interrupted_count,
                compaction_count=excluded.compaction_count,
                summary=excluded.summary,
                detail_preview=excluded.detail_preview,
                paths_json=excluded.paths_json,
                raw_refs_json=excluded.raw_refs_json,
                weight=excluded.weight,
                source_file=excluded.source_file,
                updated_at=excluded.updated_at
            """,
            (
                session_id,
                pii.sanitize_text(source_platform, redact_pii=False),
                pii.sanitize_text(source_bucket, redact_pii=False),
                date_str or "unknown",
                pii.sanitize_text(title).strip() or "(untitled)",
                pii.sanitize_text(cwd, redact_pii=False),
                1 if is_external_upload else 0,
                int(turn_count),
                int(tool_call_count),
                int(error_count),
                int(skill_read_count),
                int(interrupted_count),
                int(compaction_count),
                pii.sanitize_text(summary).strip(),
                pii.sanitize_text(detail_preview).strip()[:3200],
                json.dumps(clean_paths, ensure_ascii=False),
                json.dumps(raw_refs or [], ensure_ascii=False),
                round(float(weight), 2),
                pii.sanitize_text(source_file, redact_pii=False),
                now_iso(),
            ),
        )

    def delete_session(self, session_id: str) -> None:
        rows = self.conn.execute("SELECT id FROM messages WHERE session_id = ?", (session_id,)).fetchall()
        for r in rows:
            self.conn.execute("DELETE FROM messages_fts WHERE rowid = ?", (r["id"],))
        self.conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))

    def delete_sessions_by_source_file(self, source_file: str) -> int:
        clean_src = pii.sanitize_text(source_file, redact_pii=False)
        rows = self.conn.execute("SELECT session_id FROM sessions WHERE source_file = ?", (clean_src,)).fetchall()
        for r in rows:
            self.delete_session(r["session_id"])
        return len(rows)

    def get_session_progress(self, session_id: str) -> tuple[int, int]:
        m_max = self.conn.execute("SELECT COALESCE(MAX(turn_no), 0) FROM messages WHERE session_id = ?", (session_id,)).fetchone()[0]
        t_max = self.conn.execute("SELECT COALESCE(MAX(seq), 0) FROM agent_traces WHERE session_id = ?", (session_id,)).fetchone()[0]
        return int(m_max), int(t_max)

    def get_session_row(self, session_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        return dict(row) if row else None

    # ---------------- Messages (+ Contentless CJK FTS5) ----------------
    def replace_session_messages(self, session_id: str, messages: list[dict[str, Any]]) -> int:
        old_rows = self.conn.execute("SELECT id FROM messages WHERE session_id = ?", (session_id,)).fetchall()
        for r in old_rows:
            self.conn.execute("DELETE FROM messages_fts WHERE rowid = ?", (r["id"],))
        self.conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        return self.append_session_messages(session_id, messages)

    def append_session_messages(self, session_id: str, messages: list[dict[str, Any]]) -> int:
        cur = self.conn.cursor()
        inserted = 0
        for idx, msg in enumerate(messages, start=1):
            turn_no = int(msg.get("turn_no") or idx)
            role = str(msg.get("role") or "user")[:32]
            ts = str(msg.get("ts") or "")[:32]
            clean_content = pii.sanitize_text(str(msg.get("content") or "")).strip()
            if not clean_content:
                continue
            existing = cur.execute(
                "SELECT id FROM messages WHERE session_id = ? AND turn_no = ?",
                (session_id, turn_no),
            ).fetchone()
            if existing:
                cur.execute("DELETE FROM messages_fts WHERE rowid = ?", (existing["id"],))
                cur.execute(
                    "UPDATE messages SET role=?, ts=?, content=?, char_len=? WHERE id=?",
                    (role, ts, clean_content, len(clean_content), existing["id"]),
                )
                rowid = existing["id"]
            else:
                cur.execute(
                    "INSERT INTO messages (session_id, turn_no, role, ts, content, char_len) VALUES (?, ?, ?, ?, ?, ?)",
                    (session_id, turn_no, role, ts, clean_content, len(clean_content)),
                )
                rowid = cur.lastrowid
            cur.execute(
                "INSERT INTO messages_fts (rowid, content) VALUES (?, ?)",
                (rowid, cjk_space_tokenize(clean_content)),
            )
            inserted += 1
        return inserted

    # ---------------- Agent Traces (Structured Metadata Only) ----------------
    def replace_session_traces(self, session_id: str, traces: list[dict[str, Any]]) -> int:
        self.conn.execute("DELETE FROM agent_traces WHERE session_id = ?", (session_id,))
        return self.append_session_traces(session_id, traces)

    def append_session_traces(self, session_id: str, traces: list[dict[str, Any]]) -> int:
        cur = self.conn.cursor()
        inserted = 0
        for idx, tr in enumerate(traces, start=1):
            entry = dict(tr)
            if "seq" not in entry or entry["seq"] is None:
                entry["seq"] = idx
            clean = _sanitize_trace_entry(entry)
            cur.execute(
                """
                INSERT INTO agent_traces (
                    session_id, seq, trace_kind, tool_name, target_path, skill_name,
                    is_error, exit_code, args_preview, error_preview, source_file, byte_offset, ts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, seq) DO UPDATE SET
                    trace_kind=excluded.trace_kind,
                    tool_name=excluded.tool_name,
                    target_path=excluded.target_path,
                    skill_name=excluded.skill_name,
                    is_error=excluded.is_error,
                    exit_code=excluded.exit_code,
                    args_preview=excluded.args_preview,
                    error_preview=excluded.error_preview,
                    source_file=excluded.source_file,
                    byte_offset=excluded.byte_offset,
                    ts=excluded.ts
                """,
                (
                    session_id,
                    clean["seq"],
                    clean["trace_kind"],
                    clean["tool_name"],
                    clean["target_path"],
                    clean["skill_name"],
                    clean["is_error"],
                    clean["exit_code"],
                    clean["args_preview"],
                    clean["error_preview"],
                    clean["source_file"],
                    clean["byte_offset"],
                    clean["ts"],
                ),
            )
            inserted += 1
        return inserted

    # ---------------- Vault Nodes Manifest ----------------
    def get_vault_node(self, node_key: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM vault_nodes WHERE node_key = ?", (node_key,)).fetchone()
        return dict(row) if row else None

    def set_vault_node(self, node_key: str, rel_path: str, content_sha256: str, node_type: str = "record") -> None:
        self.conn.execute(
            """
            INSERT INTO vault_nodes (node_key, rel_path, content_sha256, node_type, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(node_key) DO UPDATE SET
                rel_path=excluded.rel_path,
                content_sha256=excluded.content_sha256,
                node_type=excluded.node_type,
                updated_at=excluded.updated_at
            """,
            (node_key, rel_path, content_sha256, node_type, now_iso()),
        )

    def get_all_vault_nodes(self) -> dict[str, dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM vault_nodes").fetchall()
        return {r["node_key"]: dict(r) for r in rows}

    # ---------------- Rule Usage & Dream State ----------------
    def log_rule_usage(self, rule_id: str, ide_name: str = "", session_id: str = "") -> None:
        if self.read_only:
            return
        self.conn.execute(
            "INSERT INTO rule_usage_log (rule_id, ide_name, session_id, used_at) VALUES (?, ?, ?, ?)",
            (rule_id[:120], ide_name[:64], session_id[:120], now_iso()),
        )

    def get_rule_usage_counts(self, days: int = 7) -> dict[str, int]:
        cutoff = (dt.datetime.now() - dt.timedelta(days=max(1, days))).strftime("%Y-%m-%dT%H:%M:%S")
        rows = self.conn.execute(
            "SELECT rule_id, COUNT(*) AS cnt FROM rule_usage_log WHERE used_at >= ? GROUP BY rule_id",
            (cutoff,),
        ).fetchall()
        return {r["rule_id"]: int(r["cnt"]) for r in rows}

    def get_dream_state(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM dream_state WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def set_dream_state(self, key: str, value: str) -> None:
        self.conn.execute(
            """
            INSERT INTO dream_state (key, value, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
            """,
            (key, str(value), now_iso()),
        )

    def commit(self) -> None:
        if not self.read_only:
            self.conn.commit()

    # ---------------- Paginated Read-Only Drill-Down APIs ----------------
    def search_verbatim(
        self,
        query: str,
        *,
        platform: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        exclude_external: bool = False,
        limit: int = 10,
        snippet_chars: int = 280,
    ) -> list[dict[str, Any]]:
        fts_q = build_fts_query(query)
        if not fts_q:
            return []
        cap = max(1, min(int(limit), 50))
        where = ["messages_fts MATCH ?"]
        params: list[Any] = [fts_q]
        if platform:
            where.append("LOWER(s.source_platform) LIKE ?")
            params.append(f"%{platform.lower()}%")
        if date_from:
            where.append("s.date_str >= ?")
            params.append(date_from)
        if date_to:
            where.append("s.date_str <= ?")
            params.append(date_to)
        if exclude_external:
            where.append("s.is_external_upload = 0")
        params.append(cap)

        sql = f"""
            SELECT m.session_id, m.turn_no, m.role, m.ts, m.content,
                   s.title, s.source_platform, s.source_bucket, s.date_str, s.is_external_upload,
                   bm25(messages_fts) AS rank
            FROM messages_fts
            JOIN messages m ON m.id = messages_fts.rowid
            JOIN sessions s ON s.session_id = m.session_id
            WHERE {' AND '.join(where)}
            ORDER BY rank ASC, s.date_str DESC
            LIMIT ?
        """
        rows = self.conn.execute(sql, params).fetchall()
        results: list[dict[str, Any]] = []
        for r in rows:
            results.append(
                {
                    "session_id": r["session_id"],
                    "turn_no": r["turn_no"],
                    "role": r["role"],
                    "ts": r["ts"],
                    "date_str": r["date_str"],
                    "source_platform": r["source_platform"],
                    "source_bucket": r["source_bucket"],
                    "is_external_upload": bool(r["is_external_upload"]),
                    "title": r["title"],
                    "snippet": extract_snippet(r["content"], query, max_chars=snippet_chars),
                }
            )
        return results

    def get_session_outline(self, session_id: str, *, max_turns: int = 40) -> dict[str, Any] | None:
        srow = self.conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if not srow:
            return None
        cap = max(1, min(int(max_turns), 200))
        mrows = self.conn.execute(
            "SELECT turn_no, role, ts, char_len, substr(content, 1, 140) AS head FROM messages WHERE session_id = ? ORDER BY turn_no ASC LIMIT ?",
            (session_id, cap),
        ).fetchall()
        total_msgs = self.conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,)).fetchone()[0]
        return {
            "session_id": srow["session_id"],
            "title": srow["title"],
            "source_platform": srow["source_platform"],
            "source_bucket": srow["source_bucket"],
            "date_str": srow["date_str"],
            "is_external_upload": bool(srow["is_external_upload"]),
            "total_messages_stored": int(total_msgs),
            "tool_call_count": int(srow["tool_call_count"]),
            "error_count": int(srow["error_count"]),
            "skill_read_count": int(srow["skill_read_count"]),
            "interrupted_count": int(srow["interrupted_count"]),
            "compaction_count": int(srow["compaction_count"]),
            "outline": [
                {
                    "turn_no": r["turn_no"],
                    "role": r["role"],
                    "ts": r["ts"],
                    "char_len": r["char_len"],
                    "preview": re.sub(r"\s+", " ", r["head"]).strip(),
                }
                for r in mrows
            ],
        }

    def get_turn_range(
        self,
        session_id: str,
        *,
        start_turn: int = 1,
        limit: int = 20,
        max_chars: int = 8000,
    ) -> dict[str, Any] | None:
        srow = self.conn.execute("SELECT session_id, title, source_platform, date_str, is_external_upload FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if not srow:
            return None
        cap_turns = max(1, min(int(limit), 100))
        cap_chars = max(500, min(int(max_chars), 32000))
        rows = self.conn.execute(
            "SELECT turn_no, role, ts, content, char_len FROM messages WHERE session_id = ? AND turn_no >= ? ORDER BY turn_no ASC LIMIT ?",
            (session_id, max(1, int(start_turn)), cap_turns),
        ).fetchall()
        turns: list[dict[str, Any]] = []
        used_chars = 0
        truncated_by_budget = False
        for r in rows:
            txt = r["content"]
            if used_chars + len(txt) > cap_chars and turns:
                truncated_by_budget = True
                break
            if len(txt) > cap_chars:
                txt = txt[:cap_chars] + "…[分页截断，请增大 max_chars]"
                truncated_by_budget = True
            turns.append({"turn_no": r["turn_no"], "role": r["role"], "ts": r["ts"], "content": txt, "char_len": r["char_len"]})
            used_chars += len(txt)
        next_turn = (turns[-1]["turn_no"] + 1) if turns else start_turn
        has_more = bool(
            self.conn.execute("SELECT 1 FROM messages WHERE session_id = ? AND turn_no >= ? LIMIT 1", (session_id, next_turn)).fetchone()
        )
        return {
            "session_id": srow["session_id"],
            "title": srow["title"],
            "source_platform": srow["source_platform"],
            "date_str": srow["date_str"],
            "is_external_upload": bool(srow["is_external_upload"]),
            "start_turn": start_turn,
            "returned_turns": len(turns),
            "next_turn": next_turn if has_more else None,
            "has_more": has_more,
            "truncated_by_budget": truncated_by_budget,
            "turns": turns,
        }

    def get_agent_traces(self, session_id: str, *, errors_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        cap = max(1, min(int(limit), 200))
        where = "session_id = ? AND is_error = 1" if errors_only else "session_id = ?"
        rows = self.conn.execute(
            f"SELECT seq, trace_kind, tool_name, target_path, skill_name, is_error, exit_code, args_preview, error_preview, source_file, byte_offset, ts FROM agent_traces WHERE {where} ORDER BY seq ASC LIMIT ?",
            (session_id, cap),
        ).fetchall()
        return [dict(r) for r in rows]

    def iter_all_sessions(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM sessions ORDER BY date_str DESC, session_id ASC").fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            out.append(
                {
                    "id": r["session_id"],
                    "level": 4,
                    "title": r["title"],
                    "source_platform": r["source_platform"],
                    "source_bucket": r["source_bucket"],
                    "is_external_upload": bool(r["is_external_upload"]),
                    "date_str": r["date_str"],
                    "summary": r["summary"],
                    "detail": r["detail_preview"],
                    "paths": json.loads(r["paths_json"] or "[]"),
                    "raw_refs": json.loads(r["raw_refs_json"] or "[]"),
                    "turns": int(r["turn_count"] or 1),
                    "weight": float(r["weight"] or 1.5),
                    "archive_session_id": r["session_id"],
                    "tool_call_count": int(r["tool_call_count"] or 0),
                    "error_count": int(r["error_count"] or 0),
                    "skill_read_count": int(r["skill_read_count"] or 0),
                    "interrupted_count": int(r["interrupted_count"] or 0),
                    "compaction_count": int(r["compaction_count"] or 0),
                }
            )
        return out

    def get_stats(self) -> dict[str, Any]:
        s_cnt = self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
        m_cnt = self.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        t_cnt = self.conn.execute("SELECT COUNT(*) FROM agent_traces").fetchone()[0]
        e_cnt = self.conn.execute("SELECT COUNT(*) FROM agent_traces WHERE is_error = 1").fetchone()[0]
        cp_cnt = self.conn.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]
        vn_cnt = self.conn.execute("SELECT COUNT(*) FROM vault_nodes").fetchone()[0]
        db_mb = round(self.db_path.stat().st_size / (1024 * 1024), 2) if self.db_path.exists() else 0.0
        by_bucket = {
            r["source_bucket"]: int(r["cnt"])
            for r in self.conn.execute("SELECT source_bucket, COUNT(*) AS cnt FROM sessions GROUP BY source_bucket").fetchall()
        }
        max_ok_date = (dt.date.today() + dt.timedelta(days=1)).isoformat()
        dates = self.conn.execute(
            "SELECT MIN(date_str), MAX(date_str) FROM sessions "
            "WHERE date_str GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]' "
            "AND date_str <= ? AND COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash')",
            (max_ok_date,),
        ).fetchone()
        return {
            "db_path": pii.sanitize_text(str(self.db_path), redact_pii=False),
            "db_size_mb": db_mb,
            "sessions": int(s_cnt),
            "messages": int(m_cnt),
            "agent_traces": int(t_cnt),
            "trace_errors": int(e_cnt),
            "checkpoints": int(cp_cnt),
            "vault_nodes": int(vn_cnt),
            "date_range": f"{dates[0] or 'unknown'} ~ {dates[1] or 'unknown'}",
            "by_bucket": by_bucket,
        }

    def audit_db_for_leaks(self) -> dict[str, Any]:
        """全库安全自检：扫描 messages 与 agent_traces 确认零未脱敏密钥、PEM、JWT 或本机用户名。"""
        msg_hits = 0
        trace_hits = 0
        samples: list[dict[str, Any]] = []

        for r in self.conn.execute("SELECT session_id, turn_no, content FROM messages"):
            leaks = pii.audit_text_for_leaks(r["content"])
            if leaks:
                msg_hits += len(leaks)
                if len(samples) < 10:
                    samples.append({"table": "messages", "session_id": r["session_id"], "turn_no": r["turn_no"], "leaks": leaks})

        for r in self.conn.execute("SELECT session_id, seq, args_preview, error_preview FROM agent_traces"):
            leaks = pii.audit_text_for_leaks(f"{r['args_preview']}\n{r['error_preview']}")
            if leaks:
                trace_hits += len(leaks)
                if len(samples) < 10:
                    samples.append({"table": "agent_traces", "session_id": r["session_id"], "seq": r["seq"], "leaks": leaks})

        return {
            "passed": (msg_hits == 0 and trace_hits == 0),
            "message_leak_hits": msg_hits,
            "trace_leak_hits": trace_hits,
            "samples": samples,
        }


if __name__ == "__main__":
    with ArchiveStore(DEFAULT_DB_PATH) as store:
        print(json.dumps({"status": "ARCHIVE_STORE_READY", "stats": store.get_stats()}, ensure_ascii=False, indent=2))
