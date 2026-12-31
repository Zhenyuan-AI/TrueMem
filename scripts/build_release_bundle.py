#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Multi-Project Clean Release Bundler & Announcer (scripts/build_release_bundle.py).

Packs a deterministic, secret-free `.tar.gz` distribution bundle from any project root
that provides `release_manifest.json` (or CLI overrides), computes its SHA-256 digest,
verifies zero `.env` / runtime database / credential leakage, and optionally publishes
the bundle directly to `POST /v1/releases/<project_id>/announce`.
"""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_CST = timezone(timedelta(hours=8))

EXCLUDED_TOP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "inbox",
    "ops_memory",
    "knowledge",
    "vault",
    "workspaces",
    "output",
    "releases_dist",
    "releases_dist_local",
    "reports",
    "docs",
    "scratch",
    "_legacy_archive",
    "legacy_personal",
    "_worktrees",
    ".worktrees",
    "logs",
    "tmp",
    "temp",
    ".idea",
    ".vscode",
}

EXCLUDED_DIR_NAMES = {
    "__pycache__",
    "node_modules",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}

EXCLUDED_EXACT_FILES = {
    ".env",
    ".env.local",
    ".env.production",
    "GEMINI.md",
    ".DS_Store",
    "Thumbs.db",
    ".mcp_token",
    "00_CEO_RULES.md",
    "01_PROFILE.md",
    "02_PROJECTS_MAP.md",
    "03_ASSETS_INDEX.md",
    "04_OPEN_LOOPS.md",
    "05_DECISION_LOG.md",
    "06_ECOSYSTEM_BLUEPRINT.md",
    "cognition-graph.html",
    "opc-dashboard.html",
}

EXCLUDED_SUFFIXES = (
    ".pyc",
    ".pyo",
    ".pyd",
    ".db",
    ".db-wal",
    ".db-shm",
    ".sqlite",
    ".sqlite3",
    ".pem",
    ".key",
    ".pfx",
    ".p12",
    ".bak",
    ".tmp",
    ".log",
)

SECRET_SCAN_EXTS = {".py", ".sh", ".js", ".ts", ".tsx", ".mjs", ".json", ".yml", ".yaml", ".toml", ".env"}
INLINE_SECRET_RE = re.compile(
    r"(-----BEGIN (?:RSA |EC |OPENSSH |PRIVATE )?PRIVATE KEY-----|"
    r"ghp_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}|"
    r"sk-[A-Za-z0-9]{32,}|AKIA[0-9A-Z]{16})"
)


def _should_exclude(rel_posix: str, include_roots: set[str] | None = None) -> bool:
    parts = rel_posix.split("/")
    if not parts:
        return True
    top = parts[0]
    if include_roots and top not in include_roots and rel_posix not in include_roots and not any(rel_posix.startswith(r.rstrip("/") + "/") for r in include_roots):
        return True
    if top in EXCLUDED_TOP_DIRS or top.startswith(("site-", "bot-")):
        return True
    if any(p in EXCLUDED_DIR_NAMES for p in parts[:-1]):
        return True
    fname = parts[-1]
    if fname in EXCLUDED_EXACT_FILES:
        return True
    if fname.startswith(".env.") and fname != ".env.example":
        return True
    low = fname.lower()
    if any(low.endswith(sfx) for sfx in EXCLUDED_SUFFIXES) or ".bak." in low:
        return True
    return False


def build_clean_bundle(
    repo_root: Path,
    out_dir: Path,
    *,
    project_id: str = "",
    version: str = "",
    repo_slug: str = "",
    changelog: str = "",
) -> dict[str, Any]:
    """Build `<project_id>-v<version>.tar.gz` and `<project_id>-v<version>.manifest.json`."""
    root = Path(repo_root).resolve()
    manifest_file = root / "release_manifest.json"
    raw_manifest: dict[str, Any] = {}
    if manifest_file.is_file():
        raw_manifest = json.loads(manifest_file.read_text(encoding="utf-8"))

    pid = str(project_id or raw_manifest.get("project_id") or root.name).strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,39}", pid):
        raise ValueError(f"Invalid project_id: {pid!r}")

    ver = str(version or raw_manifest.get("version") or "").strip()
    if not ver:
        vfile_rel = str(raw_manifest.get("version_file") or "VERSION").strip()
        vfile = root / vfile_rel
        if vfile.is_file():
            ver = vfile.read_text(encoding="utf-8").strip()
    ver = ver.lstrip("vV")
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._+-]{0,31}", ver):
        raise ValueError(f"Invalid version: {ver!r}")

    repo_val = str(repo_slug or raw_manifest.get("repo") or os.environ.get("GITHUB_REPOSITORY") or "").strip()
    inc_raw = raw_manifest.get("include_paths")
    include_roots = {str(x).strip().strip("/") for x in inc_raw if str(x).strip()} if isinstance(inc_raw, list) and inc_raw else None
    files_to_pack: list[tuple[str, Path]] = []
    secret_hits: list[str] = []

    for fp in sorted(root.rglob("*")):
        if not fp.is_file() or fp.is_symlink():
            continue
        rel = fp.relative_to(root).as_posix()
        if _should_exclude(rel, include_roots):
            continue
        fsize = fp.stat().st_size
        if fsize > 15_000_000:
            raise ValueError(f"Refusing to pack oversized file (>15MB) into source bundle: {rel} ({fsize} bytes)")
        if fp.suffix.lower() in SECRET_SCAN_EXTS and fsize <= 2_000_000:
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            m = INLINE_SECRET_RE.search(txt)
            if m and "tests/" not in rel and not rel.startswith("tests/"):
                secret_hits.append(f"{rel} ({m.group(0)[:18]}...)")
        files_to_pack.append((rel, fp))

    if secret_hits:
        raise ValueError("Refusing to pack release bundle due to secret pattern hits: " + "; ".join(secret_hits))
    if not files_to_pack:
        raise ValueError(f"No eligible files found to bundle under {root}")

    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    bundle_name = f"{pid}-v{ver}.tar.gz"
    bundle_path = out_dir / bundle_name

    buf = io.BytesIO()
    with gzip.GzipFile(filename=bundle_name, mode="wb", fileobj=buf, mtime=0) as gz:
        with tarfile.open(mode="w", fileobj=gz, format=tarfile.PAX_FORMAT) as tf:
            for rel, fp in files_to_pack:
                data = fp.read_bytes()
                ti = tarfile.TarInfo(name=rel)
                ti.size = len(data)
                ti.mtime = 0
                ti.uid = 0
                ti.gid = 0
                ti.uname = "root"
                ti.gname = "root"
                is_exec = rel.endswith(".sh") or data.startswith(b"#!")
                ti.mode = 0o755 if is_exec else 0o644
                tf.addfile(ti, io.BytesIO(data))

    raw_bytes = buf.getvalue()
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    bundle_path.write_bytes(raw_bytes)

    manifest_out: dict[str, Any] = {
        "schema": "truemem.release_manifest.v1",
        "project_id": pid,
        "display_name": str(raw_manifest.get("display_name") or pid),
        "version": ver,
        "repo": repo_val,
        "public_repo": bool(raw_manifest.get("public_repo", False)),
        "public_git_url": str(raw_manifest.get("public_git_url") or ""),
        "test_command": str(raw_manifest.get("test_command") or "python3 -m unittest discover -s tests"),
        "bundle_filename": bundle_name,
        "sha256": sha256,
        "size_bytes": len(raw_bytes),
        "file_count": len(files_to_pack),
        "entry_health_cmd": str(raw_manifest.get("entry_health_cmd") or ""),
        "preserve_paths": list(raw_manifest.get("preserve_paths") or [".env", "data", "ops_memory"]),
        "test_dimensions": list(raw_manifest.get("test_dimensions") or []),
        "changelog": str(changelog or raw_manifest.get("changelog") or "").strip(),
        "built_at": datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00"),
    }
    manifest_out_path = out_dir / f"{pid}-v{ver}.manifest.json"
    manifest_out_path.write_text(json.dumps(manifest_out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {
        "ok": True,
        "bundle_path": str(bundle_path),
        "manifest_path": str(manifest_out_path),
        "manifest": manifest_out,
    }


def announce_bundle(
    hub_base_url: str,
    bearer_token: str,
    bundle_path: Path,
    manifest: dict[str, Any],
    *,
    auto_dispatch: bool = True,
) -> dict[str, Any]:
    """Upload bundle + manifest to `POST /v1/releases/<project_id>/announce`."""
    pid = manifest["project_id"]
    url = f"{hub_base_url.rstrip('/')}/v1/releases/{pid}/announce"
    payload = {
        "manifest": manifest,
        "bundle_b64": base64.b64encode(Path(bundle_path).read_bytes()).decode("ascii"),
        "auto_dispatch": bool(auto_dispatch),
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {bearer_token.strip()}",
            "User-Agent": "TrueMem-Release-Client/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build clean multi-project release tarball and optionally announce to hub.")
    ap.add_argument("--root", default=".", help="Project root directory")
    ap.add_argument("--out-dir", default="releases_dist_local", help="Output directory for tarball & manifest")
    ap.add_argument("--project-id", default="", help="Override project_id")
    ap.add_argument("--version", default="", help="Override version")
    ap.add_argument("--repo", default="", help="Override GitHub owner/repo slug")
    ap.add_argument("--changelog", default="", help="Short release summary")
    ap.add_argument("--announce-url", default="", help="Hub base URL to POST /v1/releases/<project>/announce")
    ap.add_argument("--token-env", default="TRUEMEM_TOKEN", help="Env var holding Bearer token for announce")
    ap.add_argument("--register-ops-dir", default="", help="Directly register bundle into local ops_memory dir")
    ap.add_argument("--dispatch-tests", action="store_true", help="Dispatch dimension test tickets after local register")
    ap.add_argument("--no-dispatch", action="store_true", help="Upload release without dispatching test tickets")
    args = ap.parse_args(argv)

    res = build_clean_bundle(
        Path(args.root),
        Path(args.out_dir),
        project_id=args.project_id,
        version=args.version,
        repo_slug=args.repo,
        changelog=args.changelog,
    )
    if args.register_ops_dir:
        repo_root = Path(__file__).resolve().parent.parent
        if str(repo_root) not in sys.path:
            sys.path.insert(0, str(repo_root))
        from plugins.org_proactive.release_hub import register_release_bundle
        from plugins.org_proactive.release_test_dispatcher import dispatch_project_release_tests

        ops_p = Path(args.register_ops_dir).resolve()
        reg_rec = register_release_bundle(
            ops_p,
            project_id=res["manifest"]["project_id"],
            manifest=res["manifest"],
            bundle_bytes=Path(res["bundle_path"]).read_bytes(),
            published_by="ci",
            overwrite_existing=True,
        )
        res["registered"] = reg_rec
        if args.dispatch_tests:
            pub_url = os.environ.get("TRUEMEM_PUBLIC_URL", "").strip()
            res["dispatch"] = dispatch_project_release_tests(
                ops_p,
                reg_rec["project_id"],
                reg_rec["version"],
                hub_base_url=pub_url,
            )
    if args.announce_url:
        tok = os.environ.get(args.token_env, "").strip()
        if not tok:
            raise SystemExit(f"Missing token in environment variable {args.token_env}")
        ann = announce_bundle(
            args.announce_url,
            tok,
            Path(res["bundle_path"]),
            res["manifest"],
            auto_dispatch=not args.no_dispatch,
        )
        res["announce"] = ann
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
