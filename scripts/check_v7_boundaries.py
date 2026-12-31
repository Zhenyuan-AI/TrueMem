#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem v7.0 / v6.8+ 净土区与全仓 Orca 极细粒度微内核边界门禁 ([R-000]):
1) 净土区（core/、plugins/、apps/）任意代码文件不得超过 500 行；
2) 严格单向依赖：
   - core/ 不得 import plugins 或 apps；
   - plugins/<organ>/ 不得直接 import apps 或其他 plugins/<other_organ>（跨器官只经 core.contracts）；
3) 全部 14 个超 700 行历史脚本纳入只减不增行数棘轮（LEGACY_LINE_RATCHET）；
4) 版本与发版一致性：VERSION == scripts/version_info.py == STATUS.md 标题，且 releases/v<VERSION>-plan.md 必须存在；
5) 前端 /ade 路由单一真源：禁止在 routesManifest.ts 之外硬编码 /api/ 或 /v1/，且 ADE_ROUTES 每一项必须有真实组件消费（零空壳/零悬空路由）。
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAX_LINES = 500
NEW_ZONES = ("core", "plugins", "apps")
CODE_EXTS = {".py", ".ts", ".tsx", ".js", ".mjs"}

# [R-000] All 14 legacy scripts >=700 lines are FROZEN for expansion and may ONLY shrink.
LEGACY_LINE_RATCHET: dict[str, int] = {
    "scripts/agent_bus.py": 1186,
    "scripts/archive_store.py": 853,
    "scripts/dream_agent.py": 2329,
    "scripts/full_pc_audit.py": 1203,
    "scripts/ingest_raw_sources.py": 2596,
    "scripts/mcp_http_server.py": 6394,
    "scripts/org_ecology.py": 1258,
    "scripts/proactive_engine.py": 1836,
    "scripts/provenance_auth.py": 809,
    "scripts/release_rollout.py": 743,
    "scripts/sync_to_obsidian_vault.py": 1196,
    "scripts/truemem_ui.py": 3850,
    "scripts/universal_connectors.py": 1418,
    "scripts/workspace_fs.py": 1346,
}


def check_boundaries(repo_root: Path = ROOT, max_lines: int = MAX_LINES) -> list[str]:
    violations: list[str] = []
    for zone in NEW_ZONES:
        zdir = repo_root / zone
        if not zdir.exists():
            continue
        for p in sorted(zdir.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in CODE_EXTS:
                continue
            if "__pycache__" in p.parts or "node_modules" in p.parts or "dist" in p.parts:
                continue
            rel = p.relative_to(repo_root).as_posix()
            text = p.read_text(encoding="utf-8", errors="ignore")
            n_lines = len(text.splitlines())
            if n_lines > max_lines:
                violations.append(f"[MAX_LINES] {rel}: {n_lines} lines > {max_lines}")
            if p.suffix.lower() == ".py":
                try:
                    tree = ast.parse(text, filename=rel)
                except SyntaxError as exc:
                    violations.append(f"[SYNTAX] {rel}: {exc}")
                    continue
                imports: list[str] = []
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            imports.append(alias.name)
                    elif isinstance(node, ast.ImportFrom) and node.module:
                        imports.append(node.module)
                for mod in imports:
                    top = mod.split(".", 1)[0]
                    if zone == "core" and top in ("plugins", "apps"):
                        violations.append(f"[REVERSE_DEP] {rel} imports {mod} (core must not depend on {top})")
                    elif zone == "plugins":
                        if top == "apps":
                            violations.append(f"[REVERSE_DEP] {rel} imports {mod} (plugins must not depend on apps)")
                        elif top == "plugins":
                            parts = p.relative_to(repo_root / "plugins").parts
                            my_organ = parts[0] if len(parts) > 1 else ""
                            mod_parts = mod.split(".")
                            target_organ = mod_parts[1] if len(mod_parts) > 1 else ""
                            if my_organ and target_organ and target_organ != my_organ:
                                violations.append(
                                    f"[CROSS_ORGAN_DEP] {rel} imports {mod} (use core.contracts instead of cross-plugin import)"
                                )

    # Enforce VERSION == scripts/version_info.py == STATUS.md header + releases/v<VERSION>-plan.md
    vf = repo_root / "VERSION"
    vi = repo_root / "scripts" / "version_info.py"
    st_md = repo_root / "STATUS.md"
    if vf.is_file() and vi.is_file():
        v_txt = vf.read_text(encoding="utf-8").strip()
        m = re.search(r'return\s+"(\d+\.\d+\.\d+)"', vi.read_text(encoding="utf-8"))
        if m and m.group(1) != v_txt:
            violations.append(f"[VERSION_DRIFT] VERSION={v_txt} != scripts/version_info.py fallback={m.group(1)}")
        if st_md.is_file():
            head_line = (st_md.read_text(encoding="utf-8", errors="ignore").splitlines() or [""])[0]
            if f"v{v_txt}" not in head_line:
                violations.append(f"[STATUS_DRIFT] STATUS.md header does not reflect v{v_txt}: {head_line}")
        # Only enforce release plan file on real repo root (skip synthetic temp dirs in unit tests)
        if (repo_root / "releases").is_dir() or (repo_root / ".github").is_dir():
            plan_p = repo_root / "releases" / f"v{v_txt}-plan.md"
            if not plan_p.is_file():
                violations.append(f"[RELEASE_PLAN_MISSING] missing {plan_p.relative_to(repo_root).as_posix()} for v{v_txt}")

    # Enforce apps/web/src/ade/ uses routesManifest.ts with zero hardcoded paths and zero dead manifest routes
    ade_dir = repo_root / "apps" / "web" / "src" / "ade"
    manifest_p = ade_dir / "routesManifest.ts"
    if ade_dir.is_dir() and manifest_p.is_file():
        consumer_texts: list[str] = []
        for p in sorted(ade_dir.glob("*.ts*")):
            if p.name == "routesManifest.ts":
                continue
            txt = p.read_text(encoding="utf-8", errors="ignore")
            consumer_texts.append(txt)
            if re.search(r"""['"`](/api/|/v1/)""", txt):
                violations.append(
                    f"[HARDCODED_ROUTE] {p.relative_to(repo_root).as_posix()} hardcodes /api/ or /v1/ (use routePath)"
                )
        joined_consumers = "\n".join(consumer_texts)
        m_txt = manifest_p.read_text(encoding="utf-8", errors="ignore")
        m_block = re.search(r"ADE_ROUTES\s*=\s*\{(.*?)\}\s*as\s+const", m_txt, re.DOTALL)
        if m_block:
            declared_keys = re.findall(r"^\s*([a-zA-Z0-9_]+)\s*:\s*\{", m_block.group(1), re.MULTILINE)
            for rk in declared_keys:
                if f"routePath('{rk}'" not in joined_consumers and f'routePath("{rk}"' not in joined_consumers:
                    violations.append(f"[DEAD_ADE_ROUTE] ADE_ROUTES.{rk} has zero consumers in apps/web/src/ade/")
        ade_css = ade_dir / "ade.css"
        if ade_css.is_file():
            for ln, line in enumerate(ade_css.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                s = line.strip()
                if s.startswith("--ade-") or s.startswith("/*") or s.startswith("*"):
                    continue
                if re.search(r"#[0-9a-fA-F]{3,8}\b", s):
                    violations.append(f"[ADE_CSS_BARE_HEX] apps/web/src/ade/ade.css:{ln} contains hardcoded hex outside --ade-* tokens")

    # Enforce [R-000] legacy monolith line-count ratchet (shrink-only)
    for rel_path, max_allowed in LEGACY_LINE_RATCHET.items():
        fp = repo_root / rel_path
        if fp.is_file():
            cnt = len(fp.read_text(encoding="utf-8", errors="ignore").splitlines())
            if cnt > max_allowed:
                violations.append(
                    f"[MONOLITH_RATCHET] {rel_path}: {cnt} lines > ratchet ceiling {max_allowed} (extract to plugins/ or apps/)"
                )

    # Enforce S4 anti-island check: every non-init Python module in plugins/ MUST be reachable from prod code (apps/ or scripts/)
    legacy_island_allowlist = {
        "plugins/prescription_gate/materia_medica.py",
        "plugins/wuxing_diagnosis/providers/doctrine_provider.py",
    }
    plugins_dir = repo_root / "plugins"
    if plugins_dir.is_dir() and ((repo_root / "apps").is_dir() or (repo_root / "scripts").is_dir()):
        prod_blobs: list[str] = []
        for src_dir in ("apps", "scripts", "plugins"):
            sd = repo_root / src_dir
            if not sd.is_dir():
                continue
            for pf in sd.rglob("*.py"):
                if "__pycache__" in pf.parts:
                    continue
                prod_blobs.append(f"{pf.relative_to(repo_root).as_posix()}::{pf.read_text(encoding='utf-8', errors='ignore')}")
        for pf in sorted(plugins_dir.rglob("*.py")):
            if "__pycache__" in pf.parts or pf.name == "__init__.py":
                continue
            rel_p = pf.relative_to(repo_root).as_posix()
            if rel_p in legacy_island_allowlist:
                continue
            mod_stem = pf.stem
            # Allow CLI-entry backfill/sync scripts that declare `if __name__ == "__main__":`
            own_txt = pf.read_text(encoding="utf-8", errors="ignore")
            if 'if __name__ == "__main__":' in own_txt:
                continue
            referenced = any(
                (not blob.startswith(f"{rel_p}::")) and (mod_stem in blob)
                for blob in prod_blobs
            )
            if not referenced:
                violations.append(f"[ISLAND_PLUGIN_MODULE] {rel_p} has zero production references outside tests/")

    return violations


def main() -> int:
    errs = check_boundaries(ROOT)
    if errs:
        print("V7_BOUNDARY_CHECK_FAILED:")
        for e in errs:
            print(" ", e)
        return 1
    print("V7_BOUNDARY_CHECK_OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
