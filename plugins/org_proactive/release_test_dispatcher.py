#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Multi-Project 0-Token Dimension Test Ticket Dispatcher
(plugins/org_proactive/release_test_dispatcher.py).

Dispatches 1 non-overlapping external-user test ticket per project `test_dimension`
across active cloud testers, rotates load across simultaneous multi-project releases,
and assigns an independent peer reviewer (`reviewer != assignee`).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from plugins.org_proactive.governance_gates import check_daily_release_throttle, filter_active_online_candidates
from plugins.org_proactive.release_hub import get_release_manifest, normalize_dimensions
from plugins.org_proactive.ticket_lifecycle_engine import supersede_stale_release_tests

_CST = timezone(timedelta(hours=8))
_SKIP_ACCOUNTS = {"owner", "boss", "master", "qa_tester", "_public"}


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


def _select_testers_and_reviewers(ops_dir: Path, project_id: str, version: str) -> tuple[list[str], list[str], list[str]]:
    ops = Path(ops_dir)
    toks_raw = _load_json(ops / "agent_tokens.json", {})
    tok_map = toks_raw.get("bots") if isinstance(toks_raw, dict) and isinstance(toks_raw.get("bots"), dict) else (toks_raw if isinstance(toks_raw, dict) else {})
    all_members = [str(k).strip() for k in tok_map.keys() if str(k).strip()]

    meta_raw = _load_json(ops / "member_meta.json", {})
    members_meta = meta_raw.get("members") if isinstance(meta_raw, dict) and isinstance(meta_raw.get("members"), dict) else (meta_raw if isinstance(meta_raw, dict) else {})

    hb_raw = _load_json(ops / "heartbeats.json", {})
    hb_bots = hb_raw.get("bots") if isinstance(hb_raw, dict) and isinstance(hb_raw.get("bots"), dict) else (hb_raw if isinstance(hb_raw, dict) else {})

    tks_raw = _load_json(ops / "tickets.json", [])
    tlist = tks_raw.get("tickets") if isinstance(tks_raw, dict) else (tks_raw if isinstance(tks_raw, list) else [])
    load_map: dict[str, int] = {}
    for t in (tlist or []):
        if isinstance(t, dict) and str(t.get("state") or "").lower() in ("open", "in_progress"):
            ag = str(t.get("to") or t.get("assignee") or "").strip().lower()
            if ag:
                load_map[ag] = load_map.get(ag, 0) + 1

    eligible: list[str] = []
    reviewers: list[str] = []
    for m in all_members:
        ml = m.lower()
        if ml in _SKIP_ACCOUNTS or ml.startswith("qa_"):
            continue
        ent = members_meta.get(m) or members_meta.get(ml) or {}
        if not isinstance(ent, dict):
            ent = {}
        tier = str(ent.get("tier") or "").strip().lower()
        dtype = str(ent.get("device_type") or "mcp_remote").strip().lower()
        sched = str(ent.get("schedule_mode") or "").strip().lower()
        if tier in ("owner", "boss") or bool(ent.get("skip_release_test", False)):
            continue
        if sched == "on_demand" or (tier == "coordinator" and dtype == "local_pc"):
            continue
        eligible.append(m)
        caps = {str(x).strip().lower() for x in (ent.get("capabilities") or [])}
        ftags = {str(x).strip().lower() for x in (ent.get("function_tags") or [])}
        if "peer_review_audit" in ftags or "ticket_verifier" in caps or "qa_verifier" in caps or tier == "reviewer":
            reviewers.append(m)

    eligible, _skipped_offline = filter_active_online_candidates(ops, eligible, offline_hours=24.0)
    reviewers, _ = filter_active_online_candidates(ops, reviewers, offline_hours=24.0)

    def _rank(ag: str) -> tuple[int, int, str]:
        has_hb = 0 if ag in hb_bots or ag.lower() in hb_bots else 1
        cur_load = load_map.get(ag.lower(), 0)
        rot = hashlib.sha256(f"{project_id}:{version}:{ag}".encode("utf-8")).hexdigest()[:8]
        return (has_hb, cur_load, rot)

    ranked = sorted(eligible, key=_rank)
    if not reviewers:
        reviewers = list(reversed(ranked))
    return ranked, reviewers, all_members


def _append_ticket_and_bus(
    ops_dir: Path,
    *,
    assignee: str,
    reviewer: str,
    title: str,
    status_text: str,
    goal: str,
    acceptance: str,
    ticket_ref: str,
    project_id: str,
    version: str,
    dimension_id: str,
    all_members: list[str],
) -> str:
    ops = Path(ops_dir)
    root_cand = ops.parent
    scripts_dir = Path(__file__).resolve().parents[2] / "scripts"
    if str(scripts_dir) not in sys.path:
        sys.path.insert(0, str(scripts_dir))

    tk_id = ""
    if (root_cand / "workspaces").is_dir() and (root_cand / "knowledge").is_dir():
        try:
            import mcp_http_server as mhttp  # type: ignore

            orig = (mhttp.OPS, mhttp.WORKSPACES, mhttp.DB)
            mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = ops, root_cand / "workspaces", root_cand / "knowledge" / "lossless_archive.db"
            try:
                tk = mhttp.create_ticket(
                    created_by="owner",
                    to=assignee,
                    title=title,
                    status_text=status_text,
                    goal=goal,
                    acceptance=acceptance,
                    ticket_ref=ticket_ref,
                    priority="normal",
                    reviewer=reviewer,
                )
                tk_id = str(tk.get("id") or "")
            finally:
                mhttp.OPS, mhttp.WORKSPACES, mhttp.DB = orig
        except Exception:
            tk_id = ""

    tpath = ops / "tickets.json"
    raw_t = _load_json(tpath, [])
    is_wrapped = isinstance(raw_t, dict) and isinstance(raw_t.get("tickets"), list)
    tlist: list[dict[str, Any]] = raw_t["tickets"] if is_wrapped else (raw_t if isinstance(raw_t, list) else [])

    if tk_id:
        for item in tlist:
            if isinstance(item, dict) and str(item.get("id") or "") == tk_id:
                item["project_id"] = project_id
                item["release_version"] = version
                item["dimension_id"] = dimension_id
                item["ticket_kind"] = "release_test"
                break
        _atomic_write_json(tpath, raw_t if is_wrapped else tlist)
    else:
        tk_id = f"REL-{uuid.uuid4().hex[:6].upper()}"
        now = _now_cst()
        tlist.append({
            "id": tk_id,
            "created_by": "owner",
            "to": assignee,
            "assignee": assignee,
            "reviewer": reviewer,
            "title": title,
            "status_text": status_text,
            "goal": goal,
            "acceptance": acceptance,
            "ticket_ref": ticket_ref,
            "project_id": project_id,
            "release_version": version,
            "dimension_id": dimension_id,
            "ticket_kind": "release_test",
            "priority": "normal",
            "state": "open",
            "created_at": now,
            "updated_at": now,
        })
        _atomic_write_json(tpath, raw_t if is_wrapped else tlist)

    try:
        import agent_bus as abus  # type: ignore

        abus.send_bus_event(
            ops,
            sender="owner",
            to=[assignee],
            intent="request",
            topic=f"[{project_id} v{version}] 实测工单 {tk_id} ({dimension_id})",
            message=(
                f"事项：{project_id} v{version} 零审批实盘与源码镜像核验（维度：{dimension_id}，工单 {tk_id}）。"
                f"目标：{goal[:180]} 验收：{acceptance[:140]}"
            ),
            known_members=all_members,
        )
    except Exception:
        pass
    return tk_id


def dispatch_project_release_tests(
    ops_dir: Path,
    project_id: str,
    version: str = "latest",
    *,
    hub_base_url: str = "",
    force_dispatch: bool = False,
) -> dict[str, Any]:
    """Idempotently dispatch 1 non-overlapping ticket per project `test_dimension` across active cloud testers."""
    ops = Path(ops_dir)
    rec = get_release_manifest(ops, project_id, version, hub_base_url=hub_base_url)
    pid = rec["project_id"]
    ver = rec["version"]
    dkey = f"{pid}@{ver}"

    state_p = ops / "release_test_dispatches.json"
    state = _load_json(state_p, {"dispatches": {}})
    if not isinstance(state, dict) or not isinstance(state.get("dispatches"), dict):
        state = {"dispatches": {}}
    if dkey in state["dispatches"] and not force_dispatch:
        prev = state["dispatches"][dkey]
        return {"ok": True, "project_id": pid, "version": ver, "idempotent_skip": True, "dispatched": prev.get("tickets", [])}

    ok_freq, freq_reason = check_daily_release_throttle(ops, pid, ver, max_per_day=1, force=force_dispatch)
    if not ok_freq:
        return {"ok": True, "project_id": pid, "version": ver, "throttled": True, "reason": freq_reason, "dispatched": []}

    superseded_old = supersede_stale_release_tests(ops, pid, ver)

    testers, reviewers, all_members = _select_testers_and_reviewers(ops, pid, ver)
    if not testers:
        return {"ok": True, "project_id": pid, "version": ver, "dispatched": [], "note": "no_eligible_cloud_testers"}

    dims = normalize_dimensions(rec.get("test_dimensions"))
    vslug = _ver_slug(ver)
    test_ref = f"#RELTEST-{pid.upper()}-V{vslug}"
    bug_ref = f"#BUG-{pid.upper()}-V{vslug}"
    pub_git = str(rec.get("public_git_url") or "").strip()
    test_cmd = str(rec.get("test_command") or "python3 -m unittest discover -s tests").strip()
    if pub_git:
        install_hint = f"git clone --depth 1 --branch v{ver} {pub_git} ~/apps/{pid}"
        upgrade_hint = f"cd ~/apps/{pid} && git fetch --tags && git checkout v{ver}"
    else:
        install_hint = rec.get("install_command") or f"GET /v1/releases/{pid}/download/{ver}"
        upgrade_hint = rec.get("upgrade_command") or f"bash ~/apps/{pid}/update.sh"

    dispatched: list[dict[str, str]] = []
    for idx, dim in enumerate(dims):
        assignee = testers[idx % len(testers)]
        peer_rev = next((r for r in reviewers if r.lower() != assignee.lower()), "")
        if not peer_rev:
            peer_rev = next((t for t in testers if t.lower() != assignee.lower()), "")
        did = dim["id"]
        title = f"[{pid} v{ver} 实测·{did}] {dim['title']}"[:120]
        status_txt = (
            f"项目：{rec['display_name']} ({pid}) v{ver} 已自动部署至线上实机并同步母仓只读镜像 _public/代码仓/（SHA256 前12位：{rec['sha256'][:12]}）。"
            f"零审批实测方式：直接经母仓 MCP 读取源码镜像与在线接口/浏览器实测，无需在本机执行任何下载或安装脚本。"
            f"变更摘要：{rec.get('changelog') or f'见接口 GET /v1/releases/{pid}/latest'}"
        )[:800]
        goal = (
            f"1) 通过免审批通道（母仓 MCP 读取 _public/代码仓/ 最新镜像 + 访问线上已更新的实机接口/Web 控制台）核验 {pid} v{ver}（严禁因本地 Shell 限制卡等主人审批）；"
            f"2) 专注本维度【{dim['title']}】：{dim['focus']}；"
            f"3) 发现真实缺陷请新建 ticket_ref='{bug_ref}' 结构化缺陷单指派 coordinator 交异人复现；若已写好修复代码，直接写入本人子仓 pr/{pid}/ 并建 #PR-MERGE 单，本地开发端将自动审核合并并发布下一版。"
        )
        acceptance = (
            f"{dim['acceptance']} 报告写入本人子仓 qa/{pid}_v{vslug.lower()}_{did}.md 后提交 state='review' 交异人互审。"
        )
        tk_id = _append_ticket_and_bus(
            ops,
            assignee=assignee,
            reviewer=peer_rev,
            title=title,
            status_text=status_txt,
            goal=goal,
            acceptance=acceptance,
            ticket_ref=test_ref,
            project_id=pid,
            version=ver,
            dimension_id=did,
            all_members=all_members,
        )
        dispatched.append({"dimension_id": did, "assignee": assignee, "reviewer": peer_rev, "ticket_id": tk_id})

    state["dispatches"][dkey] = {
        "project_id": pid,
        "version": ver,
        "ticket_ref": test_ref,
        "bug_ticket_ref": bug_ref,
        "dispatched_at": _now_cst(),
        "tickets": dispatched,
    }
    _atomic_write_json(state_p, state)
    return {
        "ok": True,
        "project_id": pid,
        "version": ver,
        "idempotent_skip": False,
        "ticket_ref": test_ref,
        "bug_ticket_ref": bug_ref,
        "superseded_old_tests": superseded_old.get("superseded_ids", []),
        "dispatched": dispatched,
    }
