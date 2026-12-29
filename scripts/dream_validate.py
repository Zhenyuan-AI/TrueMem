#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
MyLifeOS Stage 4C Dream 输出硬门控校验器 (dream_validate.py)
纯 Python 3.12+ 标准库实现，零第三方依赖，零个人/业务/固定盘符硬编码。

强制机械校验红线（任何一项不通过即返回非零退出码）：
1. 物理隔离校验：vault/ 目录下严禁出现任何 Dream / ops_memory / HOT_RULES 文件；
2. 精简上限校验：ops_memory/HOT_RULES.md 必须存在且行数 <= 100 行；
3. 真实溯源校验：HOT_RULES.md 与 HOT_WARM_COLD_LEDGER.md 中引用的所有 session_id 必须真实存在于 lossless_archive.db；
4. 绝对日期铁律（对标 Claude Code Auto-Dream）：所有运维产出文件（不含协议说明书 DREAM_CONSOLIDATION_SKILL.md）
   严禁出现相对时间词（昨天/前天/上周/上个月/刚才/yesterday/last week/last month/days ago）；
5. 脱敏防泄漏校验：调用 pii_sanitizer.audit_text_for_leaks() 扫描所有 ops_memory/ 产出文件，必须 0 命中。

通过全部 5 项校验且传入 --commit-state 时，向 ArchiveStore.dream_state 写入最新 last_dream_at 与 last_dream_session_count。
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

import archive_store as astore  # noqa: E402
import pii_sanitizer as pii  # noqa: E402

DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DEFAULT_OPS_MEMORY_DIR = REPO_ROOT / "ops_memory"
DEFAULT_VAULT_DIR = REPO_ROOT / "vault"

MAX_HOT_RULES_LINES = 100

RELATIVE_TIME_PATTERNS = [
    re.compile(r"(昨天|前天|大前天|上周|上星期|上个月|刚才|前几天|这几天|昨天晚上|今天早些时候)"),
    re.compile(r"\b(yesterday|last\s+week|last\s+month|few\s+days\s+ago|earlier\s+today)\b", re.IGNORECASE),
]

SESSION_ID_REF_RE = re.compile(
    r"\b((?:wb|ag|codex|dsh|oc|ds|msql_s|msql_mem|mdlong|gact|nlm|keep|aistudio|yt|cc|cursor|windsu|trae|cop|cline|roo|gcli|aider|cont|opcd|lms|cgpt|clai|imp|cust)_[A-Za-z0-9_\-]{3,40})\b"
)

FORBIDDEN_VAULT_NAMES = ("07_Dream", "ops_memory", "HOT_RULES.md", "AGENT_HEALTH.md", "HOT_WARM_COLD_LEDGER.md")


def validate_dream_outputs(
    ops_memory_dir: Path,
    db_path: Path,
    vault_dir: Path,
    *,
    max_hot_lines: int = MAX_HOT_RULES_LINES,
) -> dict[str, Any]:
    errors: list[str] = []
    checks: dict[str, Any] = {}

    # 1. 物理隔离校验：vault/ 零 Dream 文件
    vault_leaks: list[str] = []
    if vault_dir.exists():
        for name in FORBIDDEN_VAULT_NAMES:
            if (vault_dir / name).exists():
                vault_leaks.append(name)
        for p in vault_dir.rglob("HOT_RULES.md"):
            vault_leaks.append(p.relative_to(vault_dir).as_posix())
    if vault_leaks:
        errors.append(f"M4 blind-test isolation violated: Dream artifacts inside vault/: {vault_leaks}")
    checks["vault_physical_isolation_ok"] = len(vault_leaks) == 0

    # 2. HOT_RULES.md 存在性及 <=100 行上限校验
    hot_path = ops_memory_dir / "HOT_RULES.md"
    if not hot_path.exists():
        errors.append(f"Missing required file: {hot_path.name}")
        checks["hot_rules_lines"] = 0
    else:
        hot_lines = hot_path.read_text(encoding="utf-8", errors="replace").splitlines()
        checks["hot_rules_lines"] = len(hot_lines)
        if len(hot_lines) > max_hot_lines:
            errors.append(f"HOT_RULES.md exceeds {max_hot_lines} lines limit ({len(hot_lines)} lines)")
        if len(hot_lines) == 0:
            errors.append("HOT_RULES.md is empty")

    # 3. 收集所有 ops_memory 产出文件（排除协议说明书 DREAM_CONSOLIDATION_SKILL.md）
    md_files = [
        p
        for p in sorted(ops_memory_dir.glob("*.md"))
        if p.name != "DREAM_CONSOLIDATION_SKILL.md"
    ]
    checks["checked_markdown_files"] = [p.name for p in md_files]

    # 4. 相对时间词禁令 + PII/密钥防泄漏扫描 + session_id 真实性校验
    relative_hits: list[dict[str, Any]] = []
    pii_hits: list[dict[str, Any]] = []
    cited_sids: set[str] = set()

    for fp in md_files:
        text = fp.read_text(encoding="utf-8", errors="replace")
        for idx, ln in enumerate(text.splitlines(), start=1):
            for pat in RELATIVE_TIME_PATTERNS:
                m = pat.search(ln)
                if m:
                    relative_hits.append({"file": fp.name, "line": idx, "token": m.group(0)})
        leaks = pii.audit_text_for_leaks(text)
        if leaks:
            pii_hits.append({"file": fp.name, "leaks": leaks})
        for m in SESSION_ID_REF_RE.finditer(text):
            cited_sids.add(m.group(1))

    ev_path = ops_memory_dir / "evidence_pack.json"
    if ev_path.exists():
        ev_leaks = pii.audit_text_for_leaks(ev_path.read_text(encoding="utf-8", errors="replace"))
        if ev_leaks:
            pii_hits.append({"file": ev_path.name, "leaks": ev_leaks})

    if relative_hits:
        errors.append(f"Relative timestamp words forbidden (use absolute YYYY-MM-DD): {relative_hits[:5]}")
    if pii_hits:
        errors.append(f"PII/secret leaks detected in ops_memory: {pii_hits[:5]}")

    checks["relative_date_hits"] = len(relative_hits)
    checks["pii_leak_hits"] = len(pii_hits)
    checks["cited_session_ids_count"] = len(cited_sids)

    missing_sids: list[str] = []
    if not cited_sids and hot_path.exists():
        errors.append("No real session_id citations found in ops_memory outputs (every rule must cite derived_from session_id)")
    elif cited_sids and db_path.exists():
        with astore.ArchiveStore(db_path, read_only=True) as st:
            for sid in sorted(cited_sids):
                found = st.conn.execute("SELECT 1 FROM sessions WHERE session_id = ? LIMIT 1", (sid,)).fetchone()
                if not found:
                    missing_sids.append(sid)
    if missing_sids:
        errors.append(f"Cited session_ids not found in lossless_archive.db: {missing_sids[:10]}")
    checks["invalid_session_ids"] = missing_sids

    return {
        "status": "DREAM_VALIDATE_OK" if not errors else "DREAM_VALIDATE_FAILED",
        "passed": len(errors) == 0,
        "errors": errors,
        "checks": checks,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MyLifeOS Stage 4C Dream 输出硬门控校验器")
    parser.add_argument("--ops-memory-dir", type=Path, default=DEFAULT_OPS_MEMORY_DIR)
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--vault-dir", type=Path, default=DEFAULT_VAULT_DIR)
    parser.add_argument("--max-hot-lines", type=int, default=MAX_HOT_RULES_LINES)
    parser.add_argument("--commit-state", action="store_true", help="校验全通过后，更新 dream_state 门控游标")
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    res = validate_dream_outputs(
        args.ops_memory_dir,
        args.db_path,
        args.vault_dir,
        max_hot_lines=args.max_hot_lines,
    )
    if res["passed"] and args.commit_state and args.db_path.exists():
        with astore.ArchiveStore(args.db_path, read_only=False) as rw:
            total_s = int(rw.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
            now_s = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
            rw.set_dream_state("last_dream_at", now_s)
            rw.set_dream_state("last_dream_session_count", str(total_s))
            rw.commit()
        res["dream_state_committed"] = {"last_dream_at": now_s, "last_dream_session_count": total_s}

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
