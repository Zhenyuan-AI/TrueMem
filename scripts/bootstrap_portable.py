#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
MyLifeOS 4 大 IDE 零硬编码一键配置与自检器 (bootstrap_portable.py)
纯 Python 3.12+ 标准库实现，零个人姓名/用户名/业务词/固定盘符硬编码。

覆盖 4 大本地 AI IDE / CLI 工具：
1. Antigravity  (JSON mcpServers)
2. WorkBuddy    (JSON mcpServers, %USERPROFILE%\.workbuddy\mcp.json)
3. Codex Desktop/CLI (TOML [mcp_servers.*], %USERPROFILE%\.codex\config.toml)
4. DeepSeek Harness / DSH (JSON mcpServers)

核心原则：
- 默认只读诊断模式（--dry-run，不修改工作区外任何 IDE 配置文件）；
- 所有路径全部于运行时动态解析（当前仓库根、当前 Python 解释器、当前 Vault 与无损库路径）；
- 同步生成两套接入配置：标准工作台模式（含热规则读取）与 M4 盲测隔离模式（--blind-mode）；
- 将可移植配置包写入本仓 output/portable_mcp_configs.json 方便随时核对或迁移换机。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import pii_sanitizer as pii  # noqa: E402


def resolve_runtime_paths(repo_root: Path) -> dict[str, str]:
    py_exe = str(Path(sys.executable).resolve())
    npx_cmd = "npx.cmd" if sys.platform == "win32" else "npx"
    vault_dir = str((repo_root / "vault").resolve())
    db_path = str((repo_root / "knowledge" / "lossless_archive.db").resolve())
    ops_dir = str((repo_root / "ops_memory").resolve())
    mcp_script = str((repo_root / "scripts" / "m2_archive_mcp.py").resolve())
    return {
        "repo_root": str(repo_root.resolve()),
        "python": py_exe,
        "npx": npx_cmd,
        "vault_dir": vault_dir,
        "db_path": db_path,
        "ops_memory_dir": ops_dir,
        "mcp_script": mcp_script,
    }


def build_mcp_entries(paths: dict[str, str], *, blind_mode: bool = False) -> dict[str, Any]:
    archive_args = ["-u", "-X", "utf8", paths["mcp_script"], "--db-path", paths["db_path"], "--ops-memory-dir", paths["ops_memory_dir"]]
    if blind_mode:
        archive_args.append("--blind-mode")
    return {
        "mcpvault": {
            "command": paths["npx"],
            "args": ["-y", "@bitbonsai/mcpvault", paths["vault_dir"]],
        },
        "mylifeos-m2-archive": {
            "command": paths["python"],
            "args": archive_args,
        },
    }


def render_codex_toml(entries: dict[str, Any]) -> str:
    lines: list[str] = []
    for name, cfg in entries.items():
        cmd = str(cfg["command"]).replace("\\", "\\\\")
        args_str = ", ".join('"' + str(a).replace("\\", "\\\\") + '"' for a in cfg["args"])
        lines.append(f'[mcp_servers."{name}"]')
        lines.append(f'command = "{cmd}"')
        lines.append(f"args = [{args_str}]")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def detect_ide_configs(home: Path) -> list[dict[str, Any]]:
    candidates = [
        ("Antigravity", home / ".gemini" / "antigravity" / "mcp_config.json", "json"),
        ("WorkBuddy", home / ".workbuddy" / "mcp.json", "json"),
        ("Codex", home / ".codex" / "config.toml", "toml"),
        ("DSH", home / ".dsh" / "mcp.json", "json"),
    ]
    out: list[dict[str, Any]] = []
    for ide, cfg_path, fmt in candidates:
        exists = cfg_path.exists()
        has_mcpvault = False
        has_archive = False
        if exists:
            try:
                raw = cfg_path.read_text(encoding="utf-8", errors="replace")
                has_mcpvault = "mcpvault" in raw.lower()
                has_archive = "mylifeos-m2-archive" in raw.lower() or "m2_archive_mcp.py" in raw.lower()
            except OSError:
                pass
        out.append(
            {
                "ide": ide,
                "config_path": pii.sanitize_text(str(cfg_path), redact_pii=False),
                "format": fmt,
                "exists": exists,
                "has_mcpvault": has_mcpvault,
                "has_m2_archive": has_archive,
            }
        )
    return out


def check_runtime_health(paths: dict[str, str]) -> dict[str, Any]:
    db_file = Path(paths["db_path"])
    vault_dir = Path(paths["vault_dir"])
    ops_dir = Path(paths["ops_memory_dir"])
    db_stats: dict[str, Any] = {}
    if db_file.exists():
        try:
            with astore.ArchiveStore(db_file, read_only=True) as st:
                db_stats = st.get_stats()
        except Exception as exc:
            db_stats = {"error": str(exc)}

    return {
        "python_ok": Path(paths["python"]).exists(),
        "node_ok": shutil.which("node") is not None,
        "npx_ok": shutil.which(paths["npx"]) is not None,
        "vault_exists": vault_dir.exists(),
        "db_exists": db_file.exists(),
        "db_stats": db_stats,
        "ops_memory_exists": ops_dir.exists(),
        "hot_rules_exists": (ops_dir / "HOT_RULES.md").exists(),
        "dream_outside_vault_ok": not (vault_dir / "07_Dream").exists() and not (vault_dir / "ops_memory").exists(),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MyLifeOS 4 大 IDE 零硬编码一键配置与健康自检器")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--write-bundle", type=Path, default=REPO_ROOT / "output" / "portable_mcp_configs.json", help="输出可移植配置包路径（本仓 output/ 内）")
    parser.add_argument("--no-write-bundle", action="store_true", help="仅打印检查结果，不写配置包")
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    paths = resolve_runtime_paths(args.repo_root)
    std_entries = build_mcp_entries(paths, blind_mode=False)
    blind_entries = build_mcp_entries(paths, blind_mode=True)

    bundle = {
        "version": "M2-Portable-Bootstrap-v2.2",
        "health": check_runtime_health(paths),
        "detected_ides": detect_ide_configs(Path.home()),
        "standard_mcp_json": {"mcpServers": std_entries},
        "m4_blind_test_mcp_json": {"mcpServers": blind_entries},
        "codex_toml_standard": render_codex_toml(std_entries),
        "codex_toml_m4_blind": render_codex_toml(blind_entries),
        "global_rules_pointer": (
            "Shared Memory Protocol: Use mcpvault for macro topic/timeline overview; "
            "use mylifeos-m2-archive (archive_search_verbatim / archive_get_turns) for lossless drill-down; "
            "call archive_get_hot_rules(ide_name=...) at session start for operational rules (never enabled in M4 blind-test)."
        ),
    }

    if not args.no_write_bundle:
        args.write_bundle.parent.mkdir(parents=True, exist_ok=True)
        args.write_bundle.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                "status": "BOOTSTRAP_PORTABLE_OK",
                "bundle_path": None if args.no_write_bundle else str(args.write_bundle),
                "health": bundle["health"],
                "detected_ides": bundle["detected_ides"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
