#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Commercial Hygiene & De-Hardcoding Gate (tests/test_commercial_hygiene.py).
Ensures engine code and CI workflows remain tenant-neutral and free of hardcoded
employee handles, private domains, specific ticket IDs, personal names, or forbidden terms.
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
WORKFLOWS_DIR = REPO_ROOT / ".github" / "workflows"

# Core collaboration, server, UI, release, and workspace modules that must never hardcode IDE names as employee IDs
COLLAB_ENGINE_MODULES = {
    "agent_bus.py",
    "bus_bridge.py",
    "cloud_ticket_reviewer.py",
    "mcp_http_server.py",
    "org_ecology.py",
    "pr_pipeline.py",
    "proactive_engine.py",
    "release_rollout.py",
    "truemem_ui.py",
    "vault_crypto.py",
    "version_info.py",
    "workspace_fs.py",
}

FORBIDDEN_TWO_CHAR = "\u5171\u4eab"
GLOBAL_BANNED_RE = re.compile(
    r"(muse-\d|cloude-\d|\u9752\u7b80|mylifeos\.cv|TK-[0-9A-F]{6}|\u9ec4\u946b\u540d|\u9ec4\u8d1e\u5143|\u8d1e\u5143)",
    re.IGNORECASE,
)
COLLAB_EMPLOYEE_HANDLE_RE = re.compile(r"\b(antigravity|workbuddy)\b", re.IGNORECASE)


class TestCommercialHygiene(unittest.TestCase):
    def test_license_and_env_example_present_and_clean(self) -> None:
        lic = REPO_ROOT / "LICENSE"
        env_ex = REPO_ROOT / ".env.example"
        self.assertTrue(lic.exists(), "Commercial repository must include LICENSE")
        self.assertTrue(env_ex.exists(), "Commercial repository must include .env.example")
        for fp in (lic, env_ex):
            txt = fp.read_text(encoding="utf-8")
            self.assertNotIn(FORBIDDEN_TWO_CHAR, txt, f"Forbidden term in {fp.name}")
            self.assertIsNone(GLOBAL_BANNED_RE.search(txt), f"Tenant hardcoding in {fp.name}")

    def test_scripts_and_workflows_zero_tenant_hardcoding(self) -> None:
        targets = sorted(p for p in SCRIPTS_DIR.glob("*") if p.is_file() and p.suffix in (".py", ".mjs", ".ps1"))
        if WORKFLOWS_DIR.exists():
            targets.extend(sorted(p for p in WORKFLOWS_DIR.glob("*.yml") if p.is_file()))
        self.assertGreaterEqual(len(targets), 20)

        violations: list[str] = []
        for fp in targets:
            txt = fp.read_text(encoding="utf-8", errors="replace")
            for lineno, line in enumerate(txt.splitlines(), start=1):
                if FORBIDDEN_TWO_CHAR in line:
                    violations.append(f"{fp.name}:{lineno} contains forbidden 2-char word")
                m = GLOBAL_BANNED_RE.search(line)
                if m:
                    violations.append(f"{fp.name}:{lineno} hardcoded tenant token {m.group(0)!r}: {line.strip()[:90]}")
                if fp.name in COLLAB_ENGINE_MODULES:
                    m2 = COLLAB_EMPLOYEE_HANDLE_RE.search(line)
                    if m2:
                        violations.append(f"{fp.name}:{lineno} hardcoded bot handle {m2.group(0)!r}: {line.strip()[:90]}")

        self.assertEqual(violations, [], "Commercial hygiene violations:\n" + "\n".join(violations))

    def test_v7_organs_and_web_assets_zero_tenant_hardcoding(self) -> None:
        exts = {".py", ".js", ".ts", ".tsx", ".css", ".html", ".mjs"}
        skip_dirs = {"node_modules", "dist", "__pycache__"}
        violations: list[str] = []
        scanned = 0
        for sub in ("core", "plugins", "apps"):
            base = REPO_ROOT / sub
            if not base.exists():
                continue
            for fp in sorted(base.rglob("*")):
                if not fp.is_file() or fp.suffix not in exts:
                    continue
                if any(part in skip_dirs for part in fp.parts):
                    continue
                scanned += 1
                txt = fp.read_text(encoding="utf-8", errors="replace")
                rel = fp.relative_to(REPO_ROOT)
                for lineno, line in enumerate(txt.splitlines(), start=1):
                    if FORBIDDEN_TWO_CHAR in line:
                        violations.append(f"{rel}:{lineno} contains forbidden 2-char word")
                    m = GLOBAL_BANNED_RE.search(line)
                    if m:
                        violations.append(f"{rel}:{lineno} hardcoded tenant token {m.group(0)!r}: {line.strip()[:90]}")
        self.assertGreaterEqual(scanned, 20)
        self.assertEqual(violations, [], "V7 organ/web hygiene violations:\n" + "\n".join(violations))

    def test_legacy_personal_prototypes_removed_from_scripts_dir(self) -> None:
        retired = ("build_cognition_graph.py", "ingest_history.py", "serve_graph.py", "notify.py", "AUTOMATIONS_READY.md")
        for name in retired:
            self.assertFalse((SCRIPTS_DIR / name).exists(), f"Legacy personal file {name} still inside scripts/")

    def test_engine_zero_subproject_hardcoding(self) -> None:
        subproj_re = re.compile(r"(truesight|\u771f\u77b3)", re.IGNORECASE)
        violations: list[str] = []
        for sub in ("core", "plugins"):
            base = REPO_ROOT / sub
            if not base.exists():
                continue
            for fp in sorted(base.rglob("*.py")):
                if "__pycache__" in fp.parts:
                    continue
                rel = fp.relative_to(REPO_ROOT)
                for lineno, line in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                    m = subproj_re.search(line)
                    if m:
                        violations.append(f"{rel}:{lineno} hardcoded sub-project token {m.group(0)!r}")
        self.assertEqual(violations, [], "Sub-project hardcoding violations:\n" + "\n".join(violations))

    def test_ade_css_uses_theme_tokens_without_bare_hex(self) -> None:
        css_p = REPO_ROOT / "apps" / "web" / "src" / "ade" / "ade.css"
        self.assertTrue(css_p.is_file(), "ade.css must exist")
        txt = css_p.read_text(encoding="utf-8")
        var_defs = re.findall(r"(--ade-[a-z0-9-]+)\s*:", txt)
        self.assertGreaterEqual(len(set(var_defs)), 15, "ade.css must define >=15 semantic --ade-* theme tokens")
        self.assertIn('[data-theme="dark"]', txt, "ade.css must provide dark theme token overrides")
        # Strip theme token declaration blocks (:root { ... } and [data-theme="..."] { ... }) and assert zero bare hex literals remain
        stripped = re.sub(r"(?::root|\.ade-shell\[data-theme=\"[^\"]+\"\])\s*\{[^}]*\}", "", txt, flags=re.DOTALL)
        stripped = re.sub(r"/\*.*?\*/", "", stripped, flags=re.DOTALL)
        bare_hex = re.findall(r"#[0-9a-fA-F]{3,8}\b", stripped)
        self.assertEqual(bare_hex, [], f"ade.css component rules must not hardcode bare hex colors: {bare_hex}")

    def test_ade_tsx_zero_bare_symbol_glyphs_and_zero_v7_version_fallback(self) -> None:
        ade_dir = REPO_ROOT / "apps" / "web" / "src" / "ade"
        bad_glyph_re = re.compile(r"[◎⬡◈▤☾⚙✦★☆◆◇■□●○✎✕✓→←↑↓📁📄📎📱🤖🏢]")
        violations: list[str] = []
        for fp in sorted(ade_dir.glob("*.tsx")):
            txt = fp.read_text(encoding="utf-8")
            for lineno, line in enumerate(txt.splitlines(), start=1):
                found = bad_glyph_re.findall(line)
                if found:
                    violations.append(f"{fp.name}:{lineno} bare Unicode icon glyph {found}")
        shell_txt = (ade_dir / "AdeShell.tsx").read_text(encoding="utf-8")
        self.assertNotIn(": 'v7'", shell_txt, "AdeShell.tsx must not hardcode 'v7' version fallback")
        self.assertEqual(violations, [], "Bare Unicode icon glyph violations:\n" + "\n".join(violations))


if __name__ == "__main__":
    unittest.main(verbosity=2)
