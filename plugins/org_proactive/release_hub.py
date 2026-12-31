#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Multi-Project Controlled Release Distribution Registry
(plugins/org_proactive/release_hub.py).

Stores clean `.tar.gz` bundles under `ops_memory/releases_dist/<project_id>/`
(surviving code-only deploys) and serves manifest/tarball lookups for any registered project.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

_CST = timezone(timedelta(hours=8))
_MAX_BUNDLE_BYTES = 45_000_000

DEFAULT_DIMENSIONS: list[dict[str, str]] = [
    {
        "id": "install_upgrade",
        "title": "冷启动安装与一键无损升级核验",
        "focus": "执行 install.sh 首次安装校验 SHA-256，再执行 update.sh 验证幂等升级与本地配置无损保留。",
        "acceptance": "归档 .release_receipt.json 与 update.sh 输出并提交异人互审。",
    },
    {
        "id": "functional_core",
        "title": "核心功能与接口契约回归核验",
        "focus": "按项目 README 与本次变更说明逐项实测核心功能链路、边界输入与错误码返回。",
        "acceptance": "归档实测请求/响应证据；发现真实缺陷另建结构化 #BUG 单交异人复现。",
    },
    {
        "id": "security_perf",
        "title": "权限安全防线与运行性能核验",
        "focus": "验证未授权拦截、输入防注入/SSRF/路径防护、零明文凭据泄漏及常规负载响应耗时。",
        "acceptance": "归档正负向安全断言与耗时记录并提交异人互审。",
    },
]


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def validate_project_id(project_id: str) -> str:
    pid = str(project_id or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,39}", pid):
        raise ValueError(f"Invalid project_id: {project_id!r}")
    return pid


def validate_version(version: str) -> str:
    ver = str(version or "").strip()
    if ver.lower() != "latest":
        ver = ver.lstrip("vV")
    if ".." in ver or not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z._+-]{0,31}", ver):
        raise ValueError(f"Invalid version: {version!r}")
    return ver


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_json(path: Path, payload: Any) -> None:
    _atomic_write_bytes(path, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def normalize_dimensions(raw_dims: Any) -> list[dict[str, str]]:
    if not isinstance(raw_dims, list) or not raw_dims:
        return [dict(d) for d in DEFAULT_DIMENSIONS]
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_dims, start=1):
        if isinstance(item, str):
            did = re.sub(r"[^a-z0-9_-]+", "_", item.strip().lower()).strip("_") or f"dim_{idx}"
            item_d = {"id": did, "title": item.strip(), "focus": item.strip(), "acceptance": "归档实测证据并提交互审。"}
        elif isinstance(item, dict):
            did = re.sub(r"[^a-z0-9_-]+", "_", str(item.get("id") or f"dim_{idx}").strip().lower()).strip("_") or f"dim_{idx}"
            title = str(item.get("title") or did).strip()[:80]
            focus = str(item.get("focus") or item.get("description") or title).strip()[:500]
            acc = str(item.get("acceptance") or "归档实测证据与 .release_receipt.json 并提交异人互审。").strip()[:400]
            item_d = {"id": did[:40], "title": title, "focus": focus, "acceptance": acc}
        else:
            continue
        if item_d["id"] not in seen:
            seen.add(item_d["id"])
            out.append(item_d)
    return out or [dict(d) for d in DEFAULT_DIMENSIONS]


def _sync_bundle_to_public_mirror(ops_dir: Path, project_id: str, tar_path: Path, record: dict[str, Any]) -> int:
    """Auto-mirror clean text source files into `workspaces/_public/代码仓/<project_id>/` for zero-approval MCP audits."""
    ws_root = Path(ops_dir).parent / "workspaces"
    if not ws_root.is_dir() or not tar_path.is_file():
        return 0
    dst = ws_root / "_public" / "代码仓" / project_id
    if dst.exists():
        shutil.rmtree(dst, ignore_errors=True)
    dst.mkdir(parents=True, exist_ok=True)
    text_exts = {".py", ".md", ".txt", ".json", ".yml", ".yaml", ".toml", ".sh", ".html", ".css", ".js", ".mjs", ".ts", ".tsx", ".example"}
    allow_named = {"Dockerfile", "LICENSE", "VERSION", ".env.example", ".gitignore", ".editorconfig", ".assetsignore"}
    mirrored_list: list[str] = []
    skipped_binary_or_large: list[str] = []
    try:
        with tarfile.open(tar_path, "r:gz") as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                rel = PurePosixPath(m.name)
                if ".." in rel.parts or rel.is_absolute():
                    continue
                if rel.name.startswith(".env") and rel.name != ".env.example":
                    continue
                if m.size > 1_048_576 or (rel.suffix.lower() not in text_exts and rel.name not in allow_named):
                    skipped_binary_or_large.append(rel.as_posix())
                    continue
                out_f = dst / Path(*rel.parts)
                out_f.parent.mkdir(parents=True, exist_ok=True)
                fobj = tf.extractfile(m)
                if fobj is not None:
                    out_f.write_bytes(fobj.read())
                    mirrored_list.append(rel.as_posix())
        mirrored_list.append("_LATEST_RELEASE.json")
        mirrored_list.sort()
        skipped_binary_or_large.sort()
        latest_payload = {
            "project_id": project_id,
            "display_name": record.get("display_name") or project_id,
            "repo": record.get("repo") or "",
            "public_git_url": record.get("public_git_url") or "",
            "version": record.get("version") or "",
            "sha256": record.get("sha256") or "",
            "build_revision": int(record.get("build_revision") or 1),
            "supersedes_sha256": str(record.get("supersedes_sha256") or ""),
            "bundle_filename": record.get("bundle_filename") or "",
            "published_at": record.get("published_at") or _now_cst(),
            "entry_health_cmd": record.get("entry_health_cmd") or "",
            "test_command": record.get("test_command") or "",
            "test_dimensions": record.get("test_dimensions") or [],
        }
        _atomic_write_json(dst / "_LATEST_RELEASE.json", latest_payload)
        _atomic_write_json(dst / "_MANIFEST.json", {
            "project": project_id,
            "project_id": project_id,
            "mirror_role": "canonical_release_mirror",
            "version": record.get("version"),
            "commit": f"v{record.get('version')}",
            "sha256": record.get("sha256"),
            "repo": record.get("repo"),
            "file_count": len(mirrored_list),
            "mirrored_files": len(mirrored_list),
            "excluded_policy": "Files >1MB, non-text binaries, and live .env secrets are excluded from text mirror.",
            "excluded_count": len(skipped_binary_or_large),
            "excluded_files": skipped_binary_or_large[:100],
            "files": mirrored_list,
            "synced_at": _now_cst(),
            "mirrored_at": _now_cst(),
        })
        for alt in (ws_root / "_public" / "代码仓").iterdir():
            if alt.is_dir() and alt.name != project_id and (alt / "release_manifest.json").is_file():
                try:
                    am = json.loads((alt / "release_manifest.json").read_text(encoding="utf-8"))
                    if str(am.get("project_id") or "").strip().lower() == project_id:
                        _atomic_write_json(alt / "_LATEST_RELEASE.json", latest_payload)
                except Exception:
                    pass
        try:
            from scripts import pr_pipeline  # noqa: E402
            pr_pipeline.refresh_public_code_readme(ws_root)
        except Exception:
            pass
    except Exception:
        return len(mirrored_list)
    return len(mirrored_list)


def register_release_bundle(
    ops_dir: Path,
    *,
    project_id: str,
    manifest: dict[str, Any],
    bundle_bytes: bytes | None = None,
    published_by: str = "owner",
    overwrite_existing: bool = True,
) -> dict[str, Any]:
    """Validate and persist `<version>.tar.gz` + manifest under `ops_memory/releases_dist/<project_id>/`."""
    ops = Path(ops_dir)
    pid = validate_project_id(project_id or str(manifest.get("project_id") or ""))
    ver = validate_version(str(manifest.get("version") or ""))
    if ver.lower() == "latest":
        raise ValueError("Concrete semantic version is required when announcing a release")

    dist_dir = ops / "releases_dist" / pid
    dist_dir.mkdir(parents=True, exist_ok=True)
    tar_path = dist_dir / f"{ver}.tar.gz"
    meta_path = dist_dir / f"{ver}.json"
    prev_meta = _load_json(meta_path, {}) if meta_path.is_file() else {}
    if not overwrite_existing and tar_path.is_file() and isinstance(prev_meta, dict) and prev_meta.get("sha256"):
        return prev_meta

    if bundle_bytes is not None:
        if len(bundle_bytes) == 0:
            raise ValueError("Release bundle bytes cannot be empty")
        if len(bundle_bytes) > _MAX_BUNDLE_BYTES:
            raise ValueError(f"Release bundle exceeds {_MAX_BUNDLE_BYTES} bytes limit")
        actual_sha = hashlib.sha256(bundle_bytes).hexdigest()
        declared_sha = str(manifest.get("sha256") or "").strip().lower()
        if declared_sha and declared_sha != actual_sha:
            raise ValueError(f"Bundle SHA-256 mismatch: declared={declared_sha} actual={actual_sha}")
        _atomic_write_bytes(tar_path, bundle_bytes)
        size_bytes = len(bundle_bytes)
    else:
        if not tar_path.is_file():
            raise ValueError(f"Bundle not uploaded and missing on disk: {tar_path.name}")
        raw_existing = tar_path.read_bytes()
        actual_sha = hashlib.sha256(raw_existing).hexdigest()
        size_bytes = len(raw_existing)

    dims = normalize_dimensions(manifest.get("test_dimensions"))
    repo_val = str(manifest.get("repo") or "").strip()
    if repo_val and not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo_val):
        raise ValueError(f"Invalid GitHub repo slug: {repo_val!r}")

    now = _now_cst()
    pub_repo = bool(manifest.get("public_repo", False))
    pub_git_url = str(manifest.get("public_git_url") or "").strip()
    if pub_repo and not pub_git_url and repo_val:
        pub_git_url = f"https://github.com/{repo_val}.git"
    prev_sha = str(prev_meta.get("sha256") or "").strip() if isinstance(prev_meta, dict) else ""
    prev_rev = int(prev_meta.get("build_revision") or 1) if isinstance(prev_meta, dict) and prev_sha else 0
    supersedes_sha = prev_sha if (prev_sha and prev_sha != actual_sha) else ""
    build_rev = (prev_rev + 1) if supersedes_sha else (prev_rev or 1)
    record: dict[str, Any] = {
        "schema": "truemem.release_manifest.v1",
        "project_id": pid,
        "display_name": str(manifest.get("display_name") or pid).strip()[:80],
        "version": ver,
        "repo": repo_val,
        "public_repo": pub_repo,
        "public_git_url": pub_git_url,
        "test_command": str(manifest.get("test_command") or "python3 -m unittest discover -s tests").strip()[:240],
        "bundle_filename": f"{pid}-v{ver}.tar.gz",
        "sha256": actual_sha,
        "build_revision": build_rev,
        "supersedes_sha256": supersedes_sha,
        "size_bytes": size_bytes,
        "file_count": int(manifest.get("file_count") or 0),
        "entry_health_cmd": str(manifest.get("entry_health_cmd") or "").strip()[:240],
        "preserve_paths": list(manifest.get("preserve_paths") or [".env", "data", "ops_memory"]),
        "test_dimensions": dims,
        "changelog": str(manifest.get("changelog") or "").strip()[:2000],
        "fixed_issues": [int(x) for x in (manifest.get("fixed_issues") or []) if str(x).isdigit()],
        "published_by": str(published_by or "owner").strip()[:48],
        "published_at": now,
    }
    _atomic_write_json(dist_dir / f"{ver}.json", record)
    _atomic_write_json(dist_dir / "latest.json", record)

    reg_path = ops / "release_projects.json"
    reg = _load_json(reg_path, {"version": 1, "projects": {}})
    if not isinstance(reg, dict) or not isinstance(reg.get("projects"), dict):
        reg = {"version": 1, "projects": {}}
    prev_proj = reg["projects"].get(pid) if isinstance(reg["projects"].get(pid), dict) else {}
    versions_hist = list(prev_proj.get("versions") or [])
    if ver not in versions_hist:
        versions_hist.append(ver)
    reg["projects"][pid] = {
        "project_id": pid,
        "display_name": record["display_name"],
        "repo": repo_val or str(prev_proj.get("repo") or ""),
        "latest_version": ver,
        "sha256": actual_sha,
        "size_bytes": size_bytes,
        "dimensions_count": len(dims),
        "test_dimensions": dims,
        "versions": versions_hist[-30:],
        "updated_at": now,
    }
    reg["updated_at"] = now
    _atomic_write_json(reg_path, reg)
    _sync_bundle_to_public_mirror(ops, pid, tar_path, record)
    return record


def list_release_projects(ops_dir: Path) -> list[dict[str, Any]]:
    reg = _load_json(Path(ops_dir) / "release_projects.json", {})
    projs = reg.get("projects") if isinstance(reg, dict) and isinstance(reg.get("projects"), dict) else {}
    return [projs[k] for k in sorted(projs.keys()) if isinstance(projs[k], dict)]


def get_release_manifest(
    ops_dir: Path,
    project_id: str,
    version: str = "latest",
    *,
    hub_base_url: str = "",
) -> dict[str, Any]:
    pid = validate_project_id(project_id)
    ver = validate_version(version)
    dist_dir = Path(ops_dir) / "releases_dist" / pid
    meta_p = dist_dir / ("latest.json" if ver.lower() == "latest" else f"{ver}.json")
    if not meta_p.is_file():
        raise KeyError(f"Release not found: {pid}@{ver}")
    rec = dict(_load_json(meta_p, {}))
    cver = str(rec.get("version") or ver)
    base = hub_base_url.rstrip("/")
    rec["download_path"] = f"/v1/releases/{pid}/download/{cver}"
    rec["install_script_path"] = f"/v1/releases/{pid}/install.sh"
    pub_git = str(rec.get("public_git_url") or "").strip()
    if not pub_git and bool(rec.get("public_repo")) and rec.get("repo"):
        pub_git = f"https://github.com/{rec['repo']}.git"
    if pub_git:
        rec["public_git_url"] = pub_git
        rec["git_clone_command"] = f"git clone --depth 1 --branch v{cver} {pub_git} ~/apps/{pid}"
        rec["git_upgrade_command"] = f"cd ~/apps/{pid} && git fetch --tags && git checkout v{cver}"
    if base:
        rec["download_url"] = f"{base}{rec['download_path']}"
        rec["install_script_url"] = f"{base}{rec['install_script_path']}"
        if pub_git:
            rec["install_command"] = rec["git_clone_command"]
            rec["upgrade_command"] = rec["git_upgrade_command"]
        else:
            rec["install_command"] = (
                f'curl -fsSL -H "Authorization: Bearer $TRUEMEM_TOKEN" "{base}/v1/releases/{pid}/download/{cver}" -o {pid}-v{cver}.tar.gz'
            )
            rec["upgrade_command"] = f'bash "$HOME/apps/{pid}/update.sh"'
    return rec


def get_release_tarball_path(ops_dir: Path, project_id: str, version: str = "latest") -> tuple[Path, dict[str, Any]]:
    rec = get_release_manifest(ops_dir, project_id, version)
    pid = rec["project_id"]
    cver = validate_version(rec["version"])
    dist_dir = (Path(ops_dir) / "releases_dist" / pid).resolve()
    tar_p = (dist_dir / f"{cver}.tar.gz").resolve()
    tar_p.relative_to(dist_dir)
    if not tar_p.is_file():
        raise KeyError(f"Release tarball missing on disk: {pid}@{cver}")
    return tar_p, rec
