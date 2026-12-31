#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 原生母仓 PR 代码协同流水线（v6.6.0，零硬编码、零外部依赖、零明文密钥）。
彻底消除云端 Bot 直连 GitHub 的审批卡点与生产仓库风控：
  1. mirror_repo_to_public(): 将指定本地仓库脱敏镜像至 workspaces/_public/代码仓/<project>/（全员只读）；
  2. list_pr_submissions(): 扫描全队 workspaces/<bot>/pr/<project>/<pr_name>/ 待审 PR 列表；
  3. validate_pr_submission(): 执行路径安全、零明文密钥、零高危指令安检，并与镜像仓计算精确 unified diff；
  4. apply_pr_submission(): 经总管审定后支持 dry-run 预览与一键落盘至目标本地仓库，随后过 CI/单测推上线。
"""

from __future__ import annotations

import argparse
import datetime as dt
import difflib
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pii_sanitizer  # noqa: E402
import workspace_fs as wfs  # noqa: E402

TZ_CST = dt.timezone(dt.timedelta(hours=8))

SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", "data", "dist", "build",
    ".wrangler", ".vercel", ".venv", "venv", ".pytest_cache", ".mypy_cache",
    "legacy_personal", "vault", "knowledge", "ops_memory", "workspaces", "output", "reports",
}
ALLOW_DOTFILES = {".gitignore", ".env.example", ".assetsignore", ".editorconfig"}
SKIP_EXTS = {
    ".db", ".sqlite", ".sqlite3", ".pem", ".key", ".p12", ".pfx",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".mp4", ".mp3", ".wav", ".zip", ".tar", ".gz", ".exe", ".dll", ".pyc",
}
MAX_MIRROR_FILE_BYTES = 1024 * 1024

_PERSONAL_GMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@(?:gmail|qq|163|126|icloud|outlook|hotmail)\.com\b", re.IGNORECASE)
_DANGEROUS_CODE_PATTERNS = [
    (re.compile(r"rm\s+-rf\s+/(?:\s|$)", re.IGNORECASE), "包含高危删除命令 rm -rf /"),
    (re.compile(r"-----BEGIN\s+[A-Z ]*PRIVATE\s+KEY-----"), "包含私钥 PEM 块"),
    (re.compile(r"\beyJhIjoi[A-Za-z0-9+/=]{20,}"), "疑似包含 Cloudflare Tunnel Token 明文"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{20,}"), "疑似包含 GitHub Token 明文"),
    (re.compile(r"\b(?:tg_admin|tg_pool|tm)_[A-Za-z0-9_\-]{12,}"), "疑似包含 TrueMem/TrueGrid 内部明文密钥"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{18,}"), "疑似包含上游 API Key 明文"),
]


def _now_cst() -> str:
    return dt.datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _safe_name(raw: str, label: str = "名称") -> str:
    s = str(raw or "").strip()
    if not s or "/" in s or "\\" in s or ".." in s or "\x00" in s:
        raise ValueError(f"非法{label}：{raw!r}")
    if not re.fullmatch(r"[A-Za-z0-9._\-\u4e00-\u9fff]{1,64}", s):
        raise ValueError(f"{label}仅允许中英文、数字及 ._- ：{raw!r}")
    return s


def _git_short_sha(repo_dir: Path) -> str:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(repo_dir), "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
        return out
    except Exception:
        return ""


def _sanitize_mirror_content(text: str) -> tuple[str, bool]:
    """镜像源码脱敏：屏蔽明文密钥与个人邮箱，保留公开业务配置与完整可执行语法。"""
    c1 = pii_sanitizer.sanitize_text(text, redact_pii=False, fix_homophone=False)
    c2 = _PERSONAL_GMAIL_RE.sub("[PERSONAL_EMAIL_REDACTED]", c1)
    return c2, (c2 != text)


def collect_repo_mirror_files(repo_dir: Path, project_name: str) -> dict[str, Any]:
    """扫描本地仓库，收集全部可安全镜像的脱敏源码文件清单（内存态，可直接写盘或打包上传）。"""
    proj = _safe_name(project_name, "项目名")
    root = Path(repo_dir).resolve()
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError(f"仓库目录不存在：{root}")

    files_map: dict[str, str] = {}
    manifest_entries: list[dict[str, Any]] = []
    skipped: list[str] = []

    git_tracked_paths: list[Path] | None = None
    if (root / ".git").exists():
        try:
            ls_out = subprocess.check_output(
                ["git", "-C", str(root), "ls-files"],
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                timeout=5,
            )
            git_tracked_paths = [root / ln.strip() for ln in ls_out.splitlines() if ln.strip()]
        except Exception:
            git_tracked_paths = None

    candidate_paths = sorted(git_tracked_paths) if git_tracked_paths else sorted(root.rglob("*"))
    for p in candidate_paths:
        if not p.exists():
            continue
        rel_parts = p.relative_to(root).parts
        if any(
            part in SKIP_DIRS or (part.startswith(".") and not (i == len(rel_parts) - 1 and part in ALLOW_DOTFILES))
            for i, part in enumerate(rel_parts)
        ):
            continue
        if not p.is_file():
            continue
        if p.suffix.lower() in SKIP_EXTS:
            skipped.append(p.relative_to(root).as_posix())
            continue
        sz = p.stat().st_size
        if sz > MAX_MIRROR_FILE_BYTES:
            skipped.append(p.relative_to(root).as_posix())
            continue
        rel = p.relative_to(root).as_posix()
        raw_bytes = p.read_bytes()
        if b"\x00" in raw_bytes[:4096]:
            skipped.append(rel)
            continue
        try:
            txt = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            txt = raw_bytes.decode("utf-8", errors="replace")
        cleaned, redacted = _sanitize_mirror_content(txt)
        files_map[rel] = cleaned
        manifest_entries.append(
            {
                "path": rel,
                "bytes": len(cleaned.encode("utf-8")),
                "lines": len(cleaned.splitlines()),
                "sha256": hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:16],
                "redacted": redacted,
            }
        )

    git_sha = _git_short_sha(root)
    if not git_sha:
        digest_src = "\n".join(f"{e['path']}:{e['sha256']}" for e in manifest_entries)
        git_sha = "snap-" + hashlib.sha256(digest_src.encode("utf-8")).hexdigest()[:7]
    manifest = {
        "project": proj,
        "synced_at": _now_cst(),
        "commit": git_sha,
        "file_count": len(manifest_entries),
        "files": manifest_entries,
        "skipped_count": len(skipped),
    }
    files_map["_MANIFEST.json"] = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    return {"project": proj, "manifest": manifest, "files": files_map}


def build_public_code_readme(project_manifests: list[dict[str, Any]]) -> str:
    rows = "\n".join(
        f"| `{m.get('project') or m.get('project_id') or '-'}` | `{m.get('mirror_role') or 'git_pr_mirror'}` | `{m.get('commit') or m.get('version') or '-'}` | {m.get('file_count', m.get('mirrored_files', 0))} 个文件 | {m.get('synced_at') or m.get('mirrored_at') or ''} |"
        for m in project_manifests
    )
    return (
        "# TrueMem 母仓代码镜像区与原生 PR 提交流程（[R-034]）\n\n"
        "> **核心铁律**：全体伙伴不再直接向 GitHub 生产仓库提交代码（彻底消除审批卡点与账号风控）。\n"
        "> 本目录为现役开放协同项目的**只读脱敏源码镜像**（`canonical_release_mirror` 为发版包正本含 `_LATEST_RELEASE.json`，`git_pr_mirror` 为 Git 工作树 PR 基线），修改提交一律走「本人子仓 PR + 总管安检合并上线」闭环。\n\n"
        "## 一、当前已镜像项目\n\n"
        "| 镜像目录 | 定位角色 | 基线 Commit / 版本 | 文件数 | 最近同步时间 |\n"
        "|---|---|---|---|---|\n"
        f"{rows}\n\n"
        "## 二、4 步提交母仓 PR（0 审批弹窗 · 全程走 MCP 工具）\n\n"
        "1. **只读查看现役源码**：调用 `workspace_list(bot='_public', folder='代码仓/<项目名>', recursive=true)` 与 `workspace_read(bot='_public', path='代码仓/<项目名>/<文件路径>')`；\n"
        "2. **写入修改后文件至本人子仓 PR 目录**：\n"
        "   - 路径规范：`pr/<项目名>/<PR简称>/<相对文件路径>`（例如 `pr/MyLifeOS-TrueGrid/fix-timeout/truegrid/router.py`）；\n"
        "   - 必含说明文件：`pr/<项目名>/<PR简称>/PR_DESC.md`（写明：修改目标、改动文件清单、自测方法与预期效果）；\n"
        "3. **发 `#PR-MERGE` 工单送审**：调用 `archive_create_ticket(to='coordinator', ticket_ref='#PR-MERGE', title='[PR] <项目名>: <一句话说明>', status_text='PR目录：<本人代号>/pr/<项目名>/<PR简称>', goal=..., acceptance=...)`（服务端自动触发安检与交叉初审流转）；\n"
        "4. **自动门禁与合入上线**：系统自动运行 `pr_pipeline.py validate` 完成安全扫描与 diff 预检，经同伴交叉复核后由协调/管理席合入主干发布并回刷本镜像区。\n"
    )


def prune_stale_mirror_files(project_dir: Path, keep_rel_paths: set[str]) -> int:
    """清理镜像项目目录下已被上游移除的历史残留文件，确保目录实际文件数与 _MANIFEST.json 严格一致。"""
    pdir = Path(project_dir).resolve()
    if not pdir.exists() or not pdir.is_dir():
        return 0
    removed = 0
    for fp in sorted(pdir.rglob("*"), reverse=True):
        if fp.is_file():
            rel = fp.relative_to(pdir).as_posix()
            if rel not in keep_rel_paths:
                try:
                    fp.unlink()
                    removed += 1
                except OSError:
                    pass
        elif fp.is_dir():
            try:
                if not any(fp.iterdir()):
                    fp.rmdir()
            except OSError:
                pass
    return removed


def refresh_public_code_readme(workspaces_dir: Path) -> str:
    """从 _public/代码仓/*/_MANIFEST.json 单一事实源实时聚合重生成 README.md 索引。"""
    ws_root = Path(workspaces_dir).resolve()
    code_root = ws_root / "_public" / "代码仓"
    code_root.mkdir(parents=True, exist_ok=True)
    manifests: list[dict[str, Any]] = []
    for pdir in sorted(code_root.iterdir()):
        if not pdir.is_dir() or pdir.name.startswith("."):
            continue
        mf = pdir / "_MANIFEST.json"
        if mf.exists():
            try:
                manifests.append(json.loads(mf.read_text(encoding="utf-8")))
                continue
            except Exception:
                pass
        cnt = sum(1 for x in pdir.rglob("*") if x.is_file() and x.name != "_MANIFEST.json")
        manifests.append({"project": pdir.name, "commit": "-", "file_count": cnt, "synced_at": _now_cst()})
    readme_txt = build_public_code_readme(manifests)
    (code_root / "README.md").write_text(readme_txt, encoding="utf-8")
    return readme_txt


def mirror_repo_to_public(repo_dir: Path, project_name: str, workspaces_dir: Path) -> dict[str, Any]:
    """将本地仓库镜像落盘至 workspaces/_public/代码仓/<project_name>/，自动清理残留旧文件并重算总索引。"""
    pack = collect_repo_mirror_files(repo_dir, project_name)
    proj = pack["project"]
    ws_root = Path(workspaces_dir).resolve()
    dst_root = (ws_root / "_public" / "代码仓" / proj).resolve()
    dst_root.mkdir(parents=True, exist_ok=True)
    keep_paths = set(pack["files"].keys())
    pruned = prune_stale_mirror_files(dst_root, keep_paths)
    for rel, content in pack["files"].items():
        fp = (dst_root / rel).resolve()
        fp.relative_to(dst_root)
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8")
    refresh_public_code_readme(ws_root)
    return {
        "ok": True,
        "project": proj,
        "file_count": pack["manifest"]["file_count"],
        "total_written": len(pack["files"]),
        "pruned_stale": pruned,
        "commit": pack["manifest"]["commit"],
        "path": f"_public/代码仓/{proj}",
    }


def list_pr_submissions(workspaces_dir: Path) -> dict[str, Any]:
    """扫描全部 Bot 子仓 workspaces/<bot>/pr/<project>/<pr_name>/ 与已镜像项目清单。"""
    ws_root = Path(workspaces_dir).resolve()
    mirrored: list[dict[str, Any]] = []
    code_root = ws_root / "_public" / "代码仓"
    if code_root.exists():
        for pdir in sorted(code_root.iterdir()):
            if not pdir.is_dir() or pdir.name.startswith("."):
                continue
            mf = pdir / "_MANIFEST.json"
            if mf.exists():
                try:
                    mirrored.append(json.loads(mf.read_text(encoding="utf-8")))
                    continue
                except Exception:
                    pass
            mirrored.append({"project": pdir.name, "file_count": sum(1 for x in pdir.rglob("*") if x.is_file())})

    prs: list[dict[str, Any]] = []
    if ws_root.exists():
        for bdir in sorted(ws_root.iterdir()):
            if not bdir.is_dir() or bdir.name.startswith((".", "_")):
                continue
            pr_root = bdir / "pr"
            if not pr_root.exists() or not pr_root.is_dir():
                continue
            for proj_dir in sorted(pr_root.iterdir()):
                if not proj_dir.is_dir():
                    continue
                for pr_dir in sorted(proj_dir.iterdir()):
                    if not pr_dir.is_dir():
                        continue
                    files = [p.relative_to(pr_dir).as_posix() for p in sorted(pr_dir.rglob("*")) if p.is_file()]
                    code_files = [f for f in files if f not in ("PR_DESC.md", "PR_META.json")]
                    latest_m = max((p.stat().st_mtime for p in pr_dir.rglob("*") if p.is_file()), default=0.0)
                    prs.append(
                        {
                            "bot": bdir.name,
                            "project": proj_dir.name,
                            "pr_name": pr_dir.name,
                            "pr_path": f"{bdir.name}/pr/{proj_dir.name}/{pr_dir.name}",
                            "has_desc": "PR_DESC.md" in files or "PR_META.json" in files,
                            "file_count": len(files),
                            "code_file_count": len(code_files),
                            "files": files[:30],
                            "updated_at": dt.datetime.fromtimestamp(latest_m, tz=TZ_CST).strftime("%Y-%m-%d %H:%M:%S +08:00") if latest_m else "",
                        }
                    )
    prs.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    return {"ok": True, "mirrored_projects": mirrored, "pr_count": len(prs), "prs": prs}


def validate_pr_submission(
    workspaces_dir: Path,
    *,
    bot: str,
    project_name: str,
    pr_name: str,
) -> dict[str, Any]:
    """
    校验指定 Bot 提交的母仓 PR：
      1. 结构完整性（必含 PR_DESC.md 或 PR_META.json，至少含 1 个代码/文档改动文件）；
      2. 安全红线扫描（拦截明文密钥、私钥、危险删库命令、敏感隐藏文件）；
      3. 与 _public/代码仓/<project_name>/ 基线生成精确 unified diff 供总管审核。
    """
    b = wfs.safe_bot_id(bot)
    proj = _safe_name(project_name, "项目名")
    prn = _safe_name(pr_name, "PR名")
    ws_root = Path(workspaces_dir).resolve()
    pr_dir = (ws_root / b / "pr" / proj / prn).resolve()
    pr_dir.relative_to(ws_root)
    if not pr_dir.exists() or not pr_dir.is_dir():
        raise FileNotFoundError(f"PR 目录不存在：{b}/pr/{proj}/{prn}")

    base_dir = (ws_root / "_public" / "代码仓" / proj).resolve()
    issues: list[str] = []
    changed_files: list[dict[str, Any]] = []
    diffs: dict[str, str] = {}
    has_desc = False

    all_files = [p for p in sorted(pr_dir.rglob("*")) if p.is_file()]
    for fp in all_files:
        rel = fp.relative_to(pr_dir).as_posix()
        if rel in ("PR_DESC.md", "PR_META.json"):
            has_desc = True
        if any(part in SKIP_DIRS for part in fp.relative_to(pr_dir).parts):
            issues.append(f"禁止提交排除目录文件：{rel}")
            continue
        if fp.name.startswith(".env") and fp.name != ".env.example":
            issues.append(f"禁止提交环境密钥文件：{rel}")
            continue
        if fp.suffix.lower() in SKIP_EXTS:
            issues.append(f"禁止提交二进制/密钥扩展名文件：{rel}")
            continue
        raw_bytes = fp.read_bytes()
        if len(raw_bytes) > MAX_MIRROR_FILE_BYTES:
            issues.append(f"单文件超过 {MAX_MIRROR_FILE_BYTES // (1024 * 1024)}MB 上限：{rel}")
            continue
        if b"\x00" in raw_bytes[:4096]:
            issues.append(f"禁止提交二进制内容：{rel}")
            continue
        txt = raw_bytes.decode("utf-8", errors="replace")
        for pat, msg in _DANGEROUS_CODE_PATTERNS:
            if pat.search(txt):
                issues.append(f"安全拦截 [{rel}]：{msg}")
        if rel in ("PR_DESC.md", "PR_META.json"):
            continue
        base_fp = base_dir / rel
        if base_fp.exists() and base_fp.is_file():
            old_txt = base_fp.read_text(encoding="utf-8", errors="replace")
            old_norm = old_txt.replace("\r\n", "\n").replace("\r", "\n")
            new_norm = txt.replace("\r\n", "\n").replace("\r", "\n")
            action = "unchanged" if old_norm == new_norm else "modified"
            ud = "".join(
                difflib.unified_diff(
                    old_norm.splitlines(keepends=True),
                    new_norm.splitlines(keepends=True),
                    fromfile=f"a/{rel}",
                    tofile=f"b/{rel}",
                    n=2,
                )
            )
            diffs[rel] = ud[:8000]
        else:
            action = "added"
            lines_add = txt.splitlines()
            preview = "\n".join(f"+{ln}" for ln in lines_add[:80])
            more_note = f"\n... (共 {len(lines_add)} 行，已截断展示前 80 行)" if len(lines_add) > 80 else ""
            diffs[rel] = (f"--- /dev/null\n+++ b/{rel} ({len(lines_add)} lines)\n{preview}{more_note}\n")[:4000]
        changed_files.append({"path": rel, "action": action, "bytes": len(raw_bytes)})

    if not has_desc:
        issues.append("缺少 PR_DESC.md（或 PR_META.json）改动说明文件")
    if not changed_files:
        issues.append("PR 目录中除说明文档外未包含任何代码或文档改动文件")

    return {
        "ok": len(issues) == 0,
        "bot": b,
        "project": proj,
        "pr_name": prn,
        "has_desc": has_desc,
        "issue_count": len(issues),
        "issues": issues,
        "changed_files": changed_files,
        "diffs": diffs,
    }


def apply_pr_submission(
    workspaces_dir: Path,
    *,
    bot: str,
    project_name: str,
    pr_name: str,
    target_repo_dir: Path,
    dry_run: bool = True,
) -> dict[str, Any]:
    """将通过安全校验的母仓 PR 落盘到目标本地仓库（默认 dry_run=True 仅预览不写盘）。"""
    val = validate_pr_submission(workspaces_dir, bot=bot, project_name=project_name, pr_name=pr_name)
    if not val["ok"]:
        raise ValueError(f"PR 未通过安全与结构门禁：{'; '.join(val['issues'])}")
    ws_root = Path(workspaces_dir).resolve()
    pr_dir = (ws_root / val["bot"] / "pr" / val["project"] / val["pr_name"]).resolve()
    tgt = Path(target_repo_dir).resolve()
    if not tgt.exists() or not tgt.is_dir():
        raise FileNotFoundError(f"目标本地仓库不存在：{tgt}")

    applied: list[str] = []
    for item in val["changed_files"]:
        rel = item["path"]
        src_fp = (pr_dir / rel).resolve()
        dst_fp = (tgt / rel).resolve()
        dst_fp.relative_to(tgt)
        if not dry_run:
            dst_fp.parent.mkdir(parents=True, exist_ok=True)
            dst_fp.write_bytes(src_fp.read_bytes())
        applied.append(rel)

    return {
        "ok": True,
        "dry_run": dry_run,
        "bot": val["bot"],
        "project": val["project"],
        "pr_name": val["pr_name"],
        "target_repo": str(tgt),
        "applied_files": applied,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="TrueMem Native Code PR Pipeline CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_mir = sub.add_parser("mirror", help="Mirror a local repo into workspaces/_public/代码仓/<project>")
    p_mir.add_argument("--repo", required=True)
    p_mir.add_argument("--project", required=True)
    p_mir.add_argument("--workspaces", default=str(SCRIPTS_DIR.parent / "workspaces"))

    p_pack = sub.add_parser("pack-bundle", help="Pack multiple repos into a sanitized JSON mirror bundle")
    p_pack.add_argument("--spec", action="append", required=True, help="project=path")
    p_pack.add_argument("--out", required=True)

    p_list = sub.add_parser("list", help="List pending PR submissions across all Bots")
    p_list.add_argument("--workspaces", default=str(SCRIPTS_DIR.parent / "workspaces"))

    p_val = sub.add_parser("validate", help="Validate a Bot PR submission")
    p_val.add_argument("--workspaces", default=str(SCRIPTS_DIR.parent / "workspaces"))
    p_val.add_argument("--bot", required=True)
    p_val.add_argument("--project", required=True)
    p_val.add_argument("--pr", required=True)

    p_app = sub.add_parser("apply", help="Apply a validated PR to a local target repo")
    p_app.add_argument("--workspaces", default=str(SCRIPTS_DIR.parent / "workspaces"))
    p_app.add_argument("--bot", required=True)
    p_app.add_argument("--project", required=True)
    p_app.add_argument("--pr", required=True)
    p_app.add_argument("--target-repo", required=True)
    p_app.add_argument("--execute", action="store_true", help="Actually write files (default is dry-run)")

    args = ap.parse_args(argv)
    if args.cmd == "mirror":
        res = mirror_repo_to_public(Path(args.repo), args.project, Path(args.workspaces))
    elif args.cmd == "pack-bundle":
        projects: list[dict[str, Any]] = []
        manifests: list[dict[str, Any]] = []
        for item in args.spec:
            proj, rpath = item.split("=", 1)
            pack = collect_repo_mirror_files(Path(rpath), proj)
            projects.append(pack)
            manifests.append(pack["manifest"])
        bundle = {
            "generated_at": _now_cst(),
            "readme": build_public_code_readme(manifests),
            "projects": projects,
        }
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
        res = {"ok": True, "out": str(out_p), "projects": [m["project"] for m in manifests], "total_files": sum(len(p["files"]) for p in projects)}
    elif args.cmd == "list":
        res = list_pr_submissions(Path(args.workspaces))
    elif args.cmd == "validate":
        res = validate_pr_submission(Path(args.workspaces), bot=args.bot, project_name=args.project, pr_name=args.pr)
    else:
        res = apply_pr_submission(
            Path(args.workspaces),
            bot=args.bot,
            project_name=args.project,
            pr_name=args.pr,
            target_repo_dir=Path(args.target_repo),
            dry_run=not args.execute,
        )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
