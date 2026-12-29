#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Clean Public Open-Source Snapshot Publisher (scripts/publish_public_oss.py).

Builds a spotless release snapshot via `build_clean_bundle`, verifies boundary &
commercial-hygiene gates INSIDE the unpacked snapshot, and pushes a clean commit
plus `v<VERSION>` tag to the target public GitHub repository with zero private
commit history leakage.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.build_release_bundle import build_clean_bundle  # noqa: E402


def _run(cmd: list[str], *, cwd: Path, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=str(cwd), text=True, capture_output=True, check=check)


def publish_public_snapshot(repo_root: Path, target_repo: str, *, push: bool = True) -> dict[str, object]:
    root = Path(repo_root).resolve()
    with tempfile.TemporaryDirectory(prefix="oss_pub_") as td:
        tmp = Path(td)
        out_dir = tmp / "dist"
        stage = tmp / "stage"
        stage.mkdir(parents=True, exist_ok=True)

        built = build_clean_bundle(root, out_dir)
        manifest = built["manifest"]
        ver = str(manifest["version"])
        tar_path = Path(built["bundle_path"])

        with tarfile.open(tar_path, "r:gz") as tf:
            tf.extractall(stage, filter="data")

        # Hard pre-publish verification INSIDE the unpacked public snapshot
        for gate_cmd in (
            [sys.executable, "-u", "-X", "utf8", "scripts/check_v7_boundaries.py"],
            [sys.executable, "-u", "-X", "utf8", "-m", "unittest", "tests/test_commercial_hygiene.py"],
        ):
            proc = _run(gate_cmd, cwd=stage, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"Public snapshot gate failed ({gate_cmd}):\n{proc.stdout}\n{proc.stderr}")

        remote_url = f"https://github.com/{target_repo.strip()}.git"
        _run(["git", "init", "-b", "main"], cwd=stage)
        _run(["git", "config", "user.name", "TrueMem Release Bot"], cwd=stage)
        _run(["git", "config", "user.email", "release@users.noreply.github.com"], cwd=stage)
        _run(["git", "remote", "add", "origin", remote_url], cwd=stage)

        # Preserve existing public history if repo already has commits; otherwise clean orphan root
        ls_rem = _run(["git", "ls-remote", "--heads", "origin", "main"], cwd=stage, check=False)
        if ls_rem.returncode == 0 and ls_rem.stdout.strip():
            _run(["git", "fetch", "--depth", "1", "origin", "main"], cwd=stage)
            _run(["git", "reset", "--soft", "FETCH_HEAD"], cwd=stage)

        _run(["git", "add", "-A"], cwd=stage)
        st_out = _run(["git", "status", "--porcelain"], cwd=stage).stdout.strip()
        if st_out:
            _run(["git", "commit", "-m", f"release: TrueMem v{ver} public open-source snapshot"], cwd=stage)
        _run(["git", "tag", "-f", f"v{ver}", "-m", f"TrueMem v{ver}"], cwd=stage)

        if push:
            _run(["git", "push", "origin", "main"], cwd=stage)
            _run(["git", "push", "-f", "origin", f"v{ver}"], cwd=stage)

        head_sha = _run(["git", "rev-parse", "--short", "HEAD"], cwd=stage).stdout.strip()
        return {
            "ok": True,
            "target_repo": target_repo,
            "version": ver,
            "tag": f"v{ver}",
            "commit": head_sha,
            "file_count": manifest["file_count"],
            "pushed": push,
        }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Publish clean zero-history snapshot to public GitHub repo.")
    ap.add_argument("--root", default=str(REPO_ROOT))
    ap.add_argument("--target-repo", required=True, help="Target public GitHub repo slug (owner/repo)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    res = publish_public_snapshot(Path(args.root), args.target_repo, push=not args.dry_run)
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
