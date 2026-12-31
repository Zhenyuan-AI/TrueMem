#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Multi-Project Verified Bug Digest & Multi-Repo GitHub Issue Synchronizer
(plugins/org_proactive/release_feedback_digest.py).

Aggregates `#RELTEST-<PROJECT>-V<VER>` coverage and `#BUG-<PROJECT>-V<VER>` defect tickets
from `ops_memory/tickets.json`, enforces the peer-review verification gate (only independently
verified bugs enter `verified_bugs`), deduplicates by deterministic title/component fingerprint
into a per-project Fix Digest (`待修总包`), and idempotently syncs verified bugs to each
project's own GitHub repository (`release_projects.json[project_id].repo`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from plugins.org_proactive.release_hub import get_release_manifest, validate_project_id, validate_version

_CST = timezone(timedelta(hours=8))


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _ver_slug(version: str) -> str:
    return re.sub(r"[^0-9A-Za-z]+", "", version).upper() or "0"


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _bug_fingerprint(project_id: str, title: str) -> str:
    clean = str(title or "").lower()
    clean = re.sub(r"\[[^\]]*\]", " ", clean)
    clean = re.sub(r"#bug-[a-z0-9_-]+", " ", clean)
    clean = re.sub(r"v\d+(?:\.\d+)+", " ", clean)
    clean = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", clean).strip()
    norm = " ".join(clean.split()) or "untitled"
    return hashlib.sha256(f"{project_id}:{norm}".encode("utf-8")).hexdigest()[:16]


def _is_peer_verified_bug(ticket: dict[str, Any]) -> bool:
    if bool(ticket.get("verified_issue")):
        return True
    st = str(ticket.get("state") or "").strip().lower()
    if st != "done":
        return False
    creator = str(ticket.get("created_by") or "").strip().lower()
    reviewer = str(ticket.get("verified_by") or ticket.get("reviewer") or "").strip().lower()
    res_txt = str(ticket.get("result") or "")
    if any(k in res_txt for k in ("重复关闭", "无法复现", "未能复现", "未复现", "误报", "不成立")):
        return False
    return bool(reviewer) and reviewer != creator


def build_release_feedback_digest(
    ops_dir: Path,
    project_id: str,
    version: str = "latest",
) -> dict[str, Any]:
    """Compile per-project dimension test coverage + peer-verified deduplicated bug digest."""
    ops = Path(ops_dir)
    rec = get_release_manifest(ops, project_id, version)
    pid = validate_project_id(rec["project_id"])
    ver = validate_version(rec["version"])
    vslug = _ver_slug(ver)

    test_ref = f"#RELTEST-{pid.upper()}-V{vslug}"
    bug_ref_exact = f"#BUG-{pid.upper()}-V{vslug}"
    bug_ref_prefix = f"#BUG-{pid.upper()}"

    tks_raw = _load_json(ops / "tickets.json", [])
    tlist = tks_raw.get("tickets") if isinstance(tks_raw, dict) else (tks_raw if isinstance(tks_raw, list) else [])

    dim_items: list[dict[str, Any]] = []
    verified_groups: dict[str, dict[str, Any]] = {}
    pending_bugs: list[dict[str, Any]] = []

    for t in (tlist or []):
        if not isinstance(t, dict):
            continue
        tref = str(t.get("ticket_ref") or "").strip().upper()
        t_pid = str(t.get("project_id") or "").strip().lower()
        t_ver = str(t.get("release_version") or "").strip().lstrip("vV")
        st = str(t.get("state") or "open").strip().lower()

        if tref == test_ref or (t_pid == pid and t_ver == ver and str(t.get("dimension_id") or "")):
            dim_items.append({
                "ticket_id": str(t.get("id") or ""),
                "dimension_id": str(t.get("dimension_id") or ""),
                "title": str(t.get("title") or ""),
                "assignee": str(t.get("to") or t.get("assignee") or ""),
                "reviewer": str(t.get("reviewer") or ""),
                "state": st,
                "doc_session_id": str(t.get("doc_session_id") or ""),
            })
            continue

        is_matching_bug = (
            tref == bug_ref_exact
            or (tref.startswith(bug_ref_prefix) and (not t_ver or t_ver == ver))
            or (t_pid == pid and tref.startswith("#BUG"))
        )
        if not is_matching_bug:
            continue

        tid = str(t.get("id") or "")
        title = str(t.get("title") or "").strip()
        reporter = str(t.get("created_by") or t.get("to") or "").strip()
        reviewer = str(t.get("verified_by") or t.get("reviewer") or "").strip()
        fp = _bug_fingerprint(pid, title)

        if _is_peer_verified_bug(t):
            grp = verified_groups.get(fp)
            if grp is None:
                grp = {
                    "fingerprint": fp,
                    "project_id": pid,
                    "version": ver,
                    "title": title,
                    "priority": str(t.get("priority") or "normal"),
                    "summary": str(t.get("status_text") or "").strip()[:800],
                    "reproduction_and_goal": str(t.get("goal") or "").strip()[:1000],
                    "verification_result": str(t.get("result") or t.get("acceptance") or "").strip()[:800],
                    "ticket_ids": [],
                    "reporters": [],
                    "verifiers": [],
                    "evidence_refs": [],
                }
                verified_groups[fp] = grp
            if tid and tid not in grp["ticket_ids"]:
                grp["ticket_ids"].append(tid)
            if reporter and reporter not in grp["reporters"]:
                grp["reporters"].append(reporter)
            if reviewer and reviewer not in grp["verifiers"]:
                grp["verifiers"].append(reviewer)
            ev = str(t.get("doc_session_id") or t.get("evidence") or "").strip()
            if ev and ev not in grp["evidence_refs"]:
                grp["evidence_refs"].append(ev)
        else:
            pending_bugs.append({
                "fingerprint": fp,
                "ticket_id": tid,
                "title": title,
                "reporter": reporter,
                "reviewer": reviewer,
                "state": st,
            })

    ledger = _load_json(ops / "github_issue_sync_ledger.json", {"synced": {}})
    synced_map = ledger.get("synced") if isinstance(ledger, dict) and isinstance(ledger.get("synced"), dict) else {}
    verified_list = list(verified_groups.values())
    for item in verified_list:
        srec = synced_map.get(f"{pid}:{item['fingerprint']}")
        if isinstance(srec, dict):
            item["github_issue_number"] = srec.get("issue_number")
            item["github_issue_url"] = srec.get("issue_url")

    done_dims = sum(1 for d in dim_items if d["state"] == "done")
    rev_dims = sum(1 for d in dim_items if d["state"] == "review")
    digest = {
        "ok": True,
        "schema": "truemem.release_feedback_digest.v1",
        "project_id": pid,
        "display_name": rec.get("display_name") or pid,
        "repo": rec.get("repo") or "",
        "version": ver,
        "generated_at": _now_cst(),
        "coverage": {
            "dispatched_count": len(dim_items),
            "done_count": done_dims,
            "in_review_count": rev_dims,
            "pending_count": max(0, len(dim_items) - done_dims - rev_dims),
            "dimensions": dim_items,
        },
        "verified_bugs_count": len(verified_list),
        "verified_bugs": verified_list,
        "pending_review_bugs_count": len(pending_bugs),
        "pending_review_bugs": pending_bugs,
    }

    dig_dir = ops / "release_digests"
    _atomic_write_json(dig_dir / f"{pid}_v{ver}.json", digest)
    md_lines = [
        f"# {digest['display_name']} (`{pid}`) v{ver} — 实测待修总包",
        "",
        f"- **生成时间**：`{digest['generated_at']}`",
        f"- **目标代码仓**：`{digest['repo'] or '未绑定'}`",
        f"- **维度覆盖进度**：已完成 `{done_dims}/{len(dim_items)}`（待互审 `{rev_dims}`）",
        f"- **已互审确认真缺陷（去重后）**：`{len(verified_list)}` 条（另有 `{len(pending_bugs)}` 条待独立复现）",
        "",
        "## 一、已互审确认待修清单（Verified Bugs）",
    ]
    if not verified_list:
        md_lines.append("- 当前版本暂无已确认缺陷。")
    else:
        for idx, b in enumerate(verified_list, start=1):
            gh = f" · GitHub Issue #{b['github_issue_number']}" if b.get("github_issue_number") else ""
            md_lines.append(f"### {idx}. {b['title']} (`{b['fingerprint']}`{gh})")
            md_lines.append(f"- **关联单据**：`{', '.join(b['ticket_ids'])}` | **优先级**：`{b['priority']}`")
            if b["summary"]:
                md_lines.append(f"- **现象摘要**：{b['summary']}")
            if b["reproduction_and_goal"]:
                md_lines.append(f"- **复现与定位**：{b['reproduction_and_goal']}")
            if b["verification_result"]:
                md_lines.append(f"- **独立复现结论**：{b['verification_result']}")
            md_lines.append("")
    (dig_dir / f"{pid}_v{ver}.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    return digest


def _create_github_issue(repo: str, token: str, title: str, body: str, labels: list[str]) -> dict[str, Any]:
    url = f"https://api.github.com/repos/{repo}/issues"
    payload = {"title": title, "body": body, "labels": labels}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "TrueMem-Release-Hub/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def sync_verified_bugs_to_github(
    ops_dir: Path,
    project_id: str,
    version: str = "latest",
    *,
    repo_override: str = "",
    github_token: str = "",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Idempotently sync peer-verified deduplicated bugs for `(project_id, version)` to its GitHub repo."""
    ops = Path(ops_dir)
    digest = build_release_feedback_digest(ops, project_id, version)
    pid = digest["project_id"]
    ver = digest["version"]
    repo = str(repo_override or digest.get("repo") or "").strip()
    if not repo or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise ValueError(f"Project {pid!r} has no valid GitHub repo configured (expected 'owner/repo')")

    tok = str(github_token or os.environ.get("GITHUB_ISSUES_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    effective_dry = bool(dry_run) or not bool(tok)

    ledger_p = ops / "github_issue_sync_ledger.json"
    ledger = _load_json(ledger_p, {"version": 1, "synced": {}})
    if not isinstance(ledger, dict) or not isinstance(ledger.get("synced"), dict):
        ledger = {"version": 1, "synced": {}}

    created: list[dict[str, Any]] = []
    already_synced: list[dict[str, Any]] = []
    staged_payloads: list[dict[str, Any]] = []

    for bug in digest["verified_bugs"]:
        fp = bug["fingerprint"]
        lkey = f"{pid}:{fp}"
        if lkey in ledger["synced"]:
            already_synced.append(ledger["synced"][lkey])
            continue

        issue_title = f"[{pid} v{ver}] {bug['title']}"[:200]
        issue_body = (
            f"## Verified Release Defect (`{pid}` `v{ver}`)\n\n"
            f"- **Fingerprint**: `{fp}`\n"
            f"- **Priority**: `{bug['priority']}`\n"
            f"- **Independent Reproduction Count**: `{len(bug['ticket_ids'])}` (`{', '.join(bug['ticket_ids'])}`)\n\n"
            f"### Summary\n{bug['summary'] or 'See reproduction details below.'}\n\n"
            f"### Reproduction & Expected Behavior\n{bug['reproduction_and_goal'] or 'N/A'}\n\n"
            f"### Peer Verification Notes\n{bug['verification_result'] or 'Independently reproduced and approved.'}\n"
        )
        labels = ["verified-dogfood", f"project:{pid}", f"v{ver}"]

        if effective_dry:
            staged_payloads.append({"fingerprint": fp, "repo": repo, "title": issue_title, "labels": labels})
            continue

        gh_res = _create_github_issue(repo, tok, issue_title, issue_body, labels)
        rec = {
            "project_id": pid,
            "version": ver,
            "repo": repo,
            "fingerprint": fp,
            "issue_number": gh_res.get("number"),
            "issue_url": gh_res.get("html_url") or gh_res.get("url") or "",
            "ticket_ids": bug["ticket_ids"],
            "synced_at": _now_cst(),
        }
        ledger["synced"][lkey] = rec
        created.append(rec)

    if created:
        ledger["updated_at"] = _now_cst()
        _atomic_write_json(ledger_p, ledger)

    return {
        "ok": True,
        "project_id": pid,
        "version": ver,
        "repo": repo,
        "mode": "dry_run" if effective_dry else "live",
        "created_count": len(created),
        "created": created,
        "already_synced_count": len(already_synced),
        "already_synced": already_synced,
        "staged_payloads": staged_payloads,
    }
