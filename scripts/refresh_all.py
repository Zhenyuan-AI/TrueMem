#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
MyLifeOS M2 + M3-Vault 一键端到端增量刷新与全链路红线自检总控脚本 (refresh_all.py — V2.2)
纯 Python 3.12+ 标准库实现，零第三方依赖，源码零个人/业务/固定盘符硬编码。

默认模式（增量极速模式，日常刷新 < 10 秒）：
1. full_pc_audit.py          -> 若 pc_audit_raw.json 不存在或超 24h 自动执行（或传 --full / --run-pc-audit）
2. ingest_raw_sources.py     -> 真增量断点续读写入 lossless_archive.db 并物化 raw_corpus.json（--full 全量）
3. sync_to_obsidian_vault.py -> Upsert 增量扩张 vault/（不可变路径、0 冗余写盘，保留 99_用户手写笔记/）
4. export_to_contracts.py    -> 导出 M2 三大契约文件 (output/)，可选 --publish-to <instance_dir> + DataBus 校验
5. 可选 --dream              -> 触发 Stage 4A 门控抽取 (dream_extract.py) + Stage 4C 硬门控校验 (dream_validate.py)
6. 全链路红线自检            -> 12 个通用脚本零硬编码 + Vault 顶层目录白名单(M4物理隔离) + 零明文密钥/错别字/用户名
                                + 可选 --audit-db 全库 SQLite 隐私审计 + ops_memory 硬门控复验
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import dream_validate as dval  # noqa: E402

DEFAULT_CORPUS_JSON = REPO_ROOT / "knowledge" / "raw_corpus.json"
DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DEFAULT_PC_AUDIT_DIR = REPO_ROOT / "knowledge" / "pc_audit"
DEFAULT_VAULT_DIR = REPO_ROOT / "vault"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "output"
DEFAULT_OPS_MEMORY_DIR = REPO_ROOT / "ops_memory"

WRONG_HOMOPHONE = "\u5e08\u5085"
RAW_SECRET_RE = re.compile(r"(?:sk-[A-Za-z0-9_-]{14,}|ghp_[A-Za-z0-9]{18,}|AIza[A-Za-z0-9_-]{18,}|xox[baprs]-[A-Za-z0-9-]{12,})")
FIXED_DRIVE_RE = re.compile(r"""(?:[rR]?["'`])[A-Za-z]:[/\\]""")

SPOILER_HINTS = (
    "00_ceo_rules",
    "01_profile",
    "04_open_loops",
    "05_decision_log",
    "06_ecosystem_blueprint",
    "00_full_understanding_profile_draft",
)

ALLOWED_VAULT_TOP_DIRS = {
    ".obsidian",
    "00_索引与多维表",
    "01_专题记忆图谱",
    "02_外部上传资料隔离区",
    "03_时间线记忆链",
    "04_AI对话原生节点",
    "05_电脑资产图谱_C盘D盘",
    "06_敏感配置客观定位",
    "99_用户手写笔记",
}

UNIVERSAL_SCRIPTS = (
    "pii_sanitizer.py",
    "archive_store.py",
    "full_pc_audit.py",
    "extract_dsh_zstd.mjs",
    "ingest_raw_sources.py",
    "sync_to_obsidian_vault.py",
    "export_to_contracts.py",
    "m2_archive_mcp.py",
    "mcp_http_server.py",
    "bootstrap_portable.py",
    "dream_extract.py",
    "dream_validate.py",
    "dream_agent.py",
    "universal_connectors.py",
    "proactive_hooks.py",
    "proactive_engine.py",
    "truemem_ui.py",
    "workspace_fs.py",
    "agent_bus.py",
    "bus_bridge.py",
    "cloud_sync.py",
    "cloud_ticket_reviewer.py",
    "org_ecology.py",
    "pr_pipeline.py",
    "release_rollout.py",
    "ticket_safety_linter.py",
    "vault_crypto.py",
    "version_info.py",
    "refresh_all.py",
)


def run_step(label: str, cmd: list[str]) -> tuple[float, str]:
    t0 = time.time()
    print(f"\n==> {label}", flush=True)
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace")
    elapsed = round(time.time() - t0, 2)
    if proc.stdout:
        print(proc.stdout.strip(), flush=True)
    if proc.returncode != 0:
        if proc.stderr:
            print(proc.stderr.strip(), file=sys.stderr, flush=True)
        raise RuntimeError(f"Step failed ({proc.returncode}): {label}")
    return elapsed, proc.stdout.strip()


def run_self_audit(
    vault_dir: Path,
    output_dir: Path,
    db_path: Path,
    ops_memory_dir: Path,
    *,
    audit_db: bool = False,
) -> dict[str, Any]:
    home_name = Path.home().name
    has_cjk_home = bool(home_name and len(home_name) >= 2 and any(ord(c) > 127 for c in home_name))

    # 1. 静态零硬编码扫描（全部通用脚本 + tests/ 单元测试，彻底杜绝个人用户名与固定盘符渗入仓库）
    hardcode_issues: list[str] = []
    audit_targets: list[tuple[str, Path]] = [(sname, SCRIPTS_DIR / sname) for sname in UNIVERSAL_SCRIPTS]
    tests_dir = REPO_ROOT / "tests"
    if tests_dir.exists():
        for tp in sorted(tests_dir.glob("*.py")):
            audit_targets.append((f"tests/{tp.name}", tp))
    for sname, sp in audit_targets:
        if not sp.exists():
            hardcode_issues.append(f"MISSING:{sname}")
            continue
        txt = sp.read_text(encoding="utf-8", errors="replace")
        if has_cjk_home and home_name in txt:
            hardcode_issues.append(f"USERNAME_IN:{sname}")
        for ln_no, line in enumerate(txt.splitlines(), start=1):
            if "FIXED_DRIVE_RE" in line:
                continue
            if FIXED_DRIVE_RE.search(line):
                hardcode_issues.append(f"FIXED_DRIVE:{sname}:{ln_no}")

    # 2. Vault 顶层目录白名单（物理杜绝 Dream / 运维记忆混入盲测库）
    vault_unexpected_dirs: list[str] = []
    if vault_dir.exists():
        for entry in vault_dir.iterdir():
            if entry.is_dir() and entry.name not in ALLOWED_VAULT_TOP_DIRS:
                vault_unexpected_dirs.append(entry.name)

    # 3. Vault 零剧透 / 零明文密钥 / 零用户名 / 零错别字扫描
    vault_files = list(vault_dir.rglob("*.md")) if vault_dir.exists() else []
    vault_spoiler = 0
    vault_secret = 0
    vault_homophone = 0
    vault_username = 0
    for fp in vault_files:
        rel_low = str(fp.relative_to(vault_dir)).lower()
        if rel_low.startswith("99_"):
            continue
        if any(h in rel_low for h in SPOILER_HINTS):
            vault_spoiler += 1
        txt = fp.read_text(encoding="utf-8", errors="replace")
        if RAW_SECRET_RE.search(txt):
            vault_secret += 1
        if WRONG_HOMOPHONE in txt:
            vault_homophone += 1
        if has_cjk_home and home_name in txt:
            vault_username += 1

    # 4. Output 契约产物隐私与零明文密钥扫描
    out_secret = 0
    out_username = 0
    for fn in ("raw_events.jsonl", "tool_registry.json", "bloat_manifest.json"):
        fp = output_dir / fn
        if not fp.exists():
            continue
        txt = fp.read_text(encoding="utf-8", errors="replace")
        if RAW_SECRET_RE.search(txt):
            out_secret += 1
        if has_cjk_home and home_name in txt:
            out_username += 1

    # 5. Tier-0 SQLite 无损库健康与可选全库隐私扫描
    db_audit: dict[str, Any] = {"checked": False, "passed": True}
    if db_path.exists():
        with astore.ArchiveStore(db_path, read_only=True) as st:
            if audit_db:
                res_db = st.audit_db_for_leaks()
                db_audit = {"checked": True, **res_db}
            else:
                db_audit = {"checked": False, "passed": True, "stats": st.get_stats()}

    # 6. 若已启用 ops_memory/HOT_RULES.md，联动执行 Dream 物理隔离与硬门控复验
    dream_check: dict[str, Any] = {"checked": False, "passed": True}
    if (ops_memory_dir / "HOT_RULES.md").exists():
        dv = dval.validate_dream_outputs(ops_memory_dir, db_path, vault_dir)
        dream_check = {"checked": True, "passed": dv["passed"], "errors": dv["errors"]}

    passed = (
        len(hardcode_issues) == 0
        and len(vault_unexpected_dirs) == 0
        and vault_spoiler == 0
        and vault_secret == 0
        and vault_homophone == 0
        and vault_username == 0
        and out_secret == 0
        and out_username == 0
        and bool(db_audit.get("passed", True))
        and bool(dream_check.get("passed", True))
    )
    return {
        "passed": passed,
        "universal_scripts_checked": len(UNIVERSAL_SCRIPTS),
        "hardcode_issues": hardcode_issues,
        "vault_unexpected_top_dirs": vault_unexpected_dirs,
        "vault_md_scanned": len(vault_files),
        "vault_spoiler_hits": vault_spoiler,
        "vault_raw_secret_hits": vault_secret,
        "vault_wrong_homophone_hits": vault_homophone,
        "vault_username_hits": vault_username,
        "output_raw_secret_hits": out_secret,
        "output_username_hits": out_username,
        "db_audit": db_audit,
        "dream_audit": dream_check,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MyLifeOS M2 + M3-Vault V2.2 一键增量刷新与全链路红线自检总控脚本")
    parser.add_argument("--incremental", action="store_true", help="显式增量模式（现为默认行为）")
    parser.add_argument("--full", action="store_true", help="全量重跑（全机普查 + 全量入库 + Vault 重建 + 全库 SQLite 隐私扫描）")
    parser.add_argument("--run-pc-audit", action="store_true", help="强制运行全机硬件/磁盘普查")
    parser.add_argument("--skip-pc-audit", action="store_true", help="强制跳过全机硬件/磁盘普查")
    parser.add_argument("--skip-ingest", action="store_true", help="跳过多平台对话摄取")
    parser.add_argument("--clean-vault", action="store_true", help="显式清零重建 Obsidian Vault（默认 Upsert 增量）")
    parser.add_argument("--dream", action="store_true", help="联动触发 Stage 4A Dream 门控证据抽取")
    parser.add_argument("--audit-db", action="store_true", help="对 lossless_archive.db 全量表执行正则泄漏扫描")
    parser.add_argument("--vault-dir", type=Path, default=DEFAULT_VAULT_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--ops-memory-dir", type=Path, default=DEFAULT_OPS_MEMORY_DIR)
    parser.add_argument("--publish-to", type=Path, default=None, help="可选：同步投递至总装中枢 instance 目录并用 DataBus(mode='real') 验证")
    parser.add_argument("--core-repo", type=Path, default=None, help="可选：总装中枢仓库根目录")
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    py = sys.executable

    timings: dict[str, float] = {}
    t_total = time.time()

    pc_json = DEFAULT_PC_AUDIT_DIR / "pc_audit_raw.json"
    pc_stale = (not pc_json.exists()) or ((time.time() - pc_json.stat().st_mtime) > 86400)
    should_pc_audit = (args.full or args.run_pc_audit or pc_stale) and (not args.skip_pc_audit)

    if should_pc_audit:
        timings["pc_audit_sec"], _ = run_step(
            "[1/6] 全机数字家底与安全排雷只读普查 (full_pc_audit.py)",
            [py, str(SCRIPTS_DIR / "full_pc_audit.py"), "--output-dir", str(DEFAULT_PC_AUDIT_DIR)],
        )

    if not args.skip_ingest:
        ing_cmd = [
            py,
            str(SCRIPTS_DIR / "ingest_raw_sources.py"),
            "--db-path",
            str(args.db_path),
            "--output-json",
            str(DEFAULT_CORPUS_JSON),
        ]
        if args.full:
            ing_cmd.append("--full")
        timings["ingest_sec"], _ = run_step(
            f"[2/6] 多平台对话双轨无损{'全量' if args.full else '真增量'}摄取 (ingest_raw_sources.py)",
            ing_cmd,
        )

    vault_cmd = [
        py,
        str(SCRIPTS_DIR / "sync_to_obsidian_vault.py"),
        "--corpus-json",
        str(DEFAULT_CORPUS_JSON),
        "--pc-audit-json",
        str(pc_json),
        "--db-path",
        str(args.db_path),
        "--vault-dir",
        str(args.vault_dir),
    ]
    if args.clean_vault or args.full:
        vault_cmd.append("--clean")
    timings["vault_sync_sec"], _ = run_step(
        f"[3/6] 原生 Obsidian Vault {'重建' if (args.clean_vault or args.full) else 'Upsert 增量同步'} (sync_to_obsidian_vault.py)",
        vault_cmd,
    )

    export_cmd = [
        py,
        str(SCRIPTS_DIR / "export_to_contracts.py"),
        "--corpus-json",
        str(DEFAULT_CORPUS_JSON),
        "--pc-audit-json",
        str(pc_json),
        "--output-dir",
        str(args.output_dir),
    ]
    if args.publish_to is not None:
        export_cmd.extend(["--publish-to", str(args.publish_to)])
    if args.core_repo is not None:
        export_cmd.extend(["--core-repo", str(args.core_repo)])
    timings["export_contracts_sec"], _ = run_step(
        "[4/6] 导出 M2 标准契约并校验 (export_to_contracts.py)",
        export_cmd,
    )

    if args.dream:
        timings["dream_extract_sec"], _ = run_step(
            "[5/6] Stage 4A Dream 门控证据抽取 (dream_extract.py)",
            [
                py,
                str(SCRIPTS_DIR / "dream_extract.py"),
                "--db-path",
                str(args.db_path),
                "--pc-audit-json",
                str(pc_json),
                "--ops-memory-dir",
                str(args.ops_memory_dir),
            ],
        )

    print("\n==> [6/6] 执行全链路红线自检 (12 脚本零硬编码 / Vault 白名单隔离 / 零明文密钥 / Dream 门控)", flush=True)
    t_aud = time.time()
    audit = run_self_audit(
        args.vault_dir,
        args.output_dir,
        args.db_path,
        args.ops_memory_dir,
        audit_db=(args.audit_db or args.full),
    )
    timings["self_audit_sec"] = round(time.time() - t_aud, 2)
    timings["total_sec"] = round(time.time() - t_total, 2)

    summary = {
        "status": "REFRESH_ALL_OK" if audit["passed"] else "REFRESH_ALL_AUDIT_FAILED",
        "mode": "full" if args.full else "incremental",
        "timings": timings,
        "self_audit": audit,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if audit["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
