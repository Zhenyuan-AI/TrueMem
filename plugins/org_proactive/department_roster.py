#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Commercial Department & Function Roster Engine (plugins/org_proactive/department_roster.py).

Single source of truth for tenant-neutral department topology and function tags:
- Persists to ops_memory/departments.json (atomic mkstemp + os.replace, 0600).
- Syncs department & function_tags into ops_memory/member_meta.json while preserving
  all existing member attributes (including natal/WuXing timestamps, scopes, and roles).
- Zero hardcoding of tenant names or member handles; soft-archive only (zero deletion).
"""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_CST = timezone(timedelta(hours=8))

STANDARD_FUNCTIONS: list[dict[str, str]] = [
    {"id": "engineering", "label": "研发与总装"},
    {"id": "qa_testing", "label": "产品测试与体验 QA"},
    {"id": "peer_review_audit", "label": "独立互审与合规审计"},
    {"id": "research_ops", "label": "情报采集与中枢运营"},
    {"id": "general", "label": "通用综合"},
]


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _active_agent_handles(ops_dir: Path) -> list[str]:
    raw = _load_json(ops_dir / "agent_tokens.json", {})
    if isinstance(raw, dict):
        bots = raw.get("bots") if isinstance(raw.get("bots"), dict) else raw
        handles = [str(k).strip() for k in bots.keys() if str(k).strip() and str(k).strip().lower() != "boss"]
    elif isinstance(raw, list):
        handles = [
            str(x.get("name") or x.get("handle") or "").strip()
            for x in raw
            if isinstance(x, dict) and str(x.get("name") or x.get("handle") or "").strip().lower() != "boss"
        ]
    else:
        handles = []
    seen: set[str] = set()
    out: list[str] = []
    for h in handles:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def _meta_members_map(meta_raw: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(meta_raw, dict):
        meta_raw = {}
    if isinstance(meta_raw.get("members"), dict):
        return meta_raw, meta_raw["members"]
    return meta_raw, meta_raw


def _load_store(ops_dir: Path) -> dict[str, Any]:
    raw = _load_json(ops_dir / "departments.json", {})
    if not isinstance(raw, dict) or not isinstance(raw.get("departments"), list):
        return {"version": 1, "updated_at": "", "departments": []}
    return raw


def _clean_functions(functions: list[str] | tuple[str, ...] | None) -> list[str]:
    out: list[str] = []
    for f in (functions or []):
        s = str(f or "").strip().lower()
        if s and s not in out:
            out.append(s[:48])
    return out or ["general"]


def list_departments(ops_dir: Path) -> dict[str, Any]:
    """Return active/archived departments, per-department active members, and unassigned active members."""
    ops = Path(ops_dir)
    store = _load_store(ops)
    active_handles = _active_agent_handles(ops)
    active_set = set(active_handles)
    _, members_map = _meta_members_map(_load_json(ops / "member_meta.json", {}))

    depts_out: list[dict[str, Any]] = []
    assigned: set[str] = set()
    for raw_d in store.get("departments") or []:
        if not isinstance(raw_d, dict):
            continue
        dept_id = str(raw_d.get("dept_id") or "").strip()
        name = str(raw_d.get("name") or "").strip()
        status = str(raw_d.get("status") or "active").strip().lower()
        dept_members: list[str] = []
        if status == "active":
            for h in active_handles:
                ent = members_map.get(h) if isinstance(members_map.get(h), dict) else {}
                ent_did = str(ent.get("department_id") or "").strip()
                ent_dname = str(ent.get("department") or "").strip()
                if (dept_id and ent_did == dept_id) or (name and ent_dname == name):
                    dept_members.append(h)
                    assigned.add(h)
            for h in (raw_d.get("members") or []):
                hs = str(h or "").strip()
                if hs in active_set and hs not in dept_members:
                    dept_members.append(hs)
                    assigned.add(hs)
        depts_out.append({
            "dept_id": dept_id,
            "tenant_id": str(raw_d.get("tenant_id") or "default"),
            "parent_dept_id": str(raw_d.get("parent_dept_id") or ""),
            "name": name,
            "functions": _clean_functions(raw_d.get("functions")),
            "description": str(raw_d.get("description") or ""),
            "lead": str(raw_d.get("lead") or ""),
            "status": status,
            "members": dept_members,
            "member_count": len(dept_members),
            "created_at": str(raw_d.get("created_at") or ""),
            "updated_at": str(raw_d.get("updated_at") or ""),
        })

    unassigned = [h for h in active_handles if h not in assigned]
    return {
        "ok": True,
        "version": int(store.get("version") or 1),
        "updated_at": str(store.get("updated_at") or ""),
        "departments": depts_out,
        "active_members": active_handles,
        "unassigned_members": unassigned,
        "standard_functions": STANDARD_FUNCTIONS,
    }


def upsert_department(
    ops_dir: Path,
    *,
    dept_id: str = "",
    name: str,
    functions: list[str] | None = None,
    description: str = "",
    lead: str = "",
    parent_dept_id: str = "",
    tenant_id: str = "default",
) -> dict[str, Any]:
    """Create or update a department record atomically."""
    ops = Path(ops_dir)
    clean_name = str(name or "").strip()[:80]
    if not clean_name:
        raise ValueError("department name is required")
    clean_funcs = _clean_functions(functions)
    store = _load_store(ops)
    depts: list[dict[str, Any]] = list(store.get("departments") or [])
    now = _now_cst()
    target_id = str(dept_id or "").strip()
    found: dict[str, Any] | None = None
    old_name = ""

    if target_id:
        for d in depts:
            if str(d.get("dept_id") or "") == target_id:
                found = d
                old_name = str(d.get("name") or "")
                break

    if found is not None:
        found["name"] = clean_name
        found["functions"] = clean_funcs
        found["description"] = str(description or "").strip()[:240]
        found["lead"] = str(lead or "").strip()[:64]
        found["parent_dept_id"] = str(parent_dept_id or "").strip()[:64]
        found["status"] = "active"
        found["updated_at"] = now
        dept_obj = found
    else:
        target_id = target_id or f"dept_{uuid.uuid4().hex[:8]}"
        dept_obj = {
            "dept_id": target_id,
            "tenant_id": str(tenant_id or "default").strip() or "default",
            "parent_dept_id": str(parent_dept_id or "").strip()[:64],
            "name": clean_name,
            "functions": clean_funcs,
            "description": str(description or "").strip()[:240],
            "lead": str(lead or "").strip()[:64],
            "status": "active",
            "members": [],
            "created_at": now,
            "updated_at": now,
        }
        depts.append(dept_obj)

    store["departments"] = depts
    store["updated_at"] = now
    _atomic_write_json(ops / "departments.json", store)

    # Keep member_meta in sync if department was renamed or functions changed
    if found is not None:
        meta_raw, members_map = _meta_members_map(_load_json(ops / "member_meta.json", {}))
        changed = False
        for ent in members_map.values():
            if not isinstance(ent, dict):
                continue
            if str(ent.get("department_id") or "") == target_id or (old_name and str(ent.get("department") or "") == old_name):
                ent["department"] = clean_name
                ent["department_id"] = target_id
                ent["function_tags"] = list(clean_funcs)
                ent["updated_at"] = now
                changed = True
        if changed:
            _atomic_write_json(ops / "member_meta.json", meta_raw)

    return {"ok": True, "department": dept_obj}


def archive_department(ops_dir: Path, dept_id: str) -> dict[str, Any]:
    """Soft-archive a department without deleting historical records or workspaces."""
    ops = Path(ops_dir)
    did = str(dept_id or "").strip()
    if not did:
        raise ValueError("dept_id is required")
    store = _load_store(ops)
    now = _now_cst()
    target: dict[str, Any] | None = None
    for d in store.get("departments") or []:
        if isinstance(d, dict) and str(d.get("dept_id") or "") == did:
            d["status"] = "archived"
            d["archived_at"] = now
            d["updated_at"] = now
            target = d
            break
    if target is None:
        raise KeyError(f"department not found: {did}")
    store["updated_at"] = now
    _atomic_write_json(ops / "departments.json", store)
    return {"ok": True, "department": target}


def assign_members_to_department(ops_dir: Path, *, dept_id: str, members: list[str]) -> dict[str, Any]:
    """Batch-assign active members to a department and sync ops_memory/member_meta.json."""
    ops = Path(ops_dir)
    did = str(dept_id or "").strip()
    if not did:
        raise ValueError("dept_id is required")
    store = _load_store(ops)
    target: dict[str, Any] | None = None
    for d in store.get("departments") or []:
        if isinstance(d, dict) and str(d.get("dept_id") or "") == did:
            target = d
            break
    if target is None or str(target.get("status") or "active") != "active":
        raise KeyError(f"active department not found: {did}")

    active_set = set(_active_agent_handles(ops))
    clean_members: list[str] = []
    for m in (members or []):
        ms = str(m or "").strip()
        if ms and (not active_set or ms in active_set) and ms not in clean_members:
            clean_members.append(ms)

    now = _now_cst()
    # Remove these members from any other active department's cached member list
    for d in store.get("departments") or []:
        if not isinstance(d, dict):
            continue
        if str(d.get("dept_id") or "") == did:
            d["members"] = list(clean_members)
            d["updated_at"] = now
        else:
            prev = [str(x).strip() for x in (d.get("members") or []) if str(x).strip()]
            d["members"] = [x for x in prev if x not in clean_members]

    store["updated_at"] = now
    _atomic_write_json(ops / "departments.json", store)

    # Sync into member_meta.json while preserving all existing fields (birth/WuXing/scopes/role)
    meta_raw, members_map = _meta_members_map(_load_json(ops / "member_meta.json", {}))
    dept_name = str(target.get("name") or "")
    funcs = _clean_functions(target.get("functions"))

    for h, ent in list(members_map.items()):
        if not isinstance(ent, dict):
            continue
        if str(ent.get("department_id") or "") == did and h not in clean_members:
            ent["department"] = ""
            ent["department_id"] = ""
            ent["function_tags"] = []
            ent["updated_at"] = now

    for h in clean_members:
        ent = members_map.get(h)
        if not isinstance(ent, dict):
            ent = {}
            members_map[h] = ent
        ent["department"] = dept_name
        ent["department_id"] = did
        ent["function_tags"] = list(funcs)
        ent["updated_at"] = now

    _atomic_write_json(ops / "member_meta.json", meta_raw)
    return {"ok": True, "dept_id": did, "department": dept_name, "assigned": clean_members}
