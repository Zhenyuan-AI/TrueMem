#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O5 Team Squad Roster & Zero-Disconnect Display Name Manager (plugins/org_proactive/team_roster.py).

- Manages ops_memory/teams.json with (mtime_ns, size) in-memory cache (<1ms hot reads).
- Supports creating/updating/deleting named Bot Teams (Squads), auto-syncing intra-team
  workspace read grants, and exporting/importing sanitized Team Ecology Packs via team_pack.py.
- Supports zero-disconnect Bot display_name renaming (underlying agent_id, tokens, workspaces,
  and historical tickets remain untouched) while emitting a structured sync notice payload.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from core.contracts.teams import TeamRecord
from plugins.org_proactive.team_pack import export_team_pack, import_team_pack

_CST = timezone(timedelta(hours=8))
_TEAMS_CACHE: dict[str, tuple[int, int, list[dict[str, Any]]]] = {}
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._\-\u4e00-\u9fff]{1,64}$")


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _load_json_dict(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def list_teams(ops_dir: Path) -> list[dict[str, Any]]:
    """Return cached list of Team dicts from ops_memory/teams.json."""
    ops = Path(ops_dir)
    tp = ops / "teams.json"
    if not tp.is_file():
        return []
    try:
        st = tp.stat()
        key = str(tp)
        hit = _TEAMS_CACHE.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return [dict(x) for x in hit[2]]
        raw = json.loads(tp.read_text(encoding="utf-8"))
        items = raw.get("teams", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        clean = [dict(x) for x in items if isinstance(x, dict) and x.get("team_id")]
        _TEAMS_CACHE[key] = (st.st_mtime_ns, st.st_size, clean)
        return [dict(x) for x in clean]
    except Exception:
        return []


def upsert_team(
    ops_dir: Path,
    *,
    name: str,
    members: list[str],
    team_id: str = "",
    lead: str = "",
    project_goal: str = "",
) -> dict[str, Any]:
    """Create or update a named Bot Team and ensure intra-team workspace read grants."""
    ops = Path(ops_dir)
    nm = str(name or "").strip()
    if not nm or len(nm) > 64:
        raise ValueError("team name is required (1..64 chars)")
    clean_members: list[str] = []
    seen: set[str] = set()
    for m in members or []:
        ms = str(m or "").strip()
        if not ms or ms in ("boss", "_public") or ms.lower() in seen:
            continue
        if not _SAFE_ID_RE.match(ms):
            raise ValueError(f"invalid member handle: {ms!r}")
        seen.add(ms.lower())
        clean_members.append(ms)

    tid = str(team_id or "").strip()
    if tid and not re.fullmatch(r"[A-Za-z0-9_\-]{3,48}", tid):
        raise ValueError(f"invalid team_id: {tid!r}")
    now = _now_cst()
    teams = list_teams(ops)
    existing = next((t for t in teams if t.get("team_id") == tid), None) if tid else None
    if existing is None:
        tid = tid or f"team_{uuid.uuid4().hex[:8]}"
        rec = TeamRecord(
            team_id=tid,
            name=nm,
            lead=str(lead or (clean_members[0] if clean_members else "")).strip()[:64],
            members=tuple(clean_members),
            project_goal=str(project_goal or "").strip()[:280],
            created_at=now,
            updated_at=now,
        ).to_dict()
        teams.append(rec)
    else:
        existing["name"] = nm
        existing["lead"] = str(lead if lead is not None else existing.get("lead", "")).strip()[:64]
        existing["members"] = clean_members
        existing["project_goal"] = str(project_goal if project_goal is not None else existing.get("project_goal", "")).strip()[:280]
        existing["updated_at"] = now
        rec = dict(existing)

    _atomic_write_json(ops / "teams.json", {"teams": teams, "updated_at": now})
    _TEAMS_CACHE.pop(str(ops / "teams.json"), None)
    _sync_intra_team_grants(ops, tid, clean_members, now)
    return rec


def delete_team(ops_dir: Path, team_id: str) -> bool:
    """Delete a Team record without modifying member tokens or workspaces."""
    ops = Path(ops_dir)
    tid = str(team_id or "").strip()
    if not tid:
        return False
    teams = list_teams(ops)
    kept = [t for t in teams if t.get("team_id") != tid]
    if len(kept) == len(teams):
        return False
    _atomic_write_json(ops / "teams.json", {"teams": kept, "updated_at": _now_cst()})
    _TEAMS_CACHE.pop(str(ops / "teams.json"), None)
    _revoke_team_grants(ops, tid, keep_members=set())
    return True


def _revoke_team_grants(ops_dir: Path, team_id: str, keep_members: set[str]) -> None:
    """Revoke intra-team read grants for a deleted team or removed members."""
    gp = ops_dir / "workspace_grants.json"
    if not gp.is_file():
        return
    try:
        raw = json.loads(gp.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return
    except Exception:
        return
    keep_low = {m.lower() for m in keep_members}
    kept_grants = []
    changed = False
    for g in raw:
        if isinstance(g, dict) and str(g.get("team_id") or "") == team_id:
            o = str(g.get("owner") or "").lower()
            gr = str(g.get("grantee") or "").lower()
            if not keep_low or o not in keep_low or gr not in keep_low:
                changed = True
                continue
        kept_grants.append(g)
    if changed:
        _atomic_write_json(gp, kept_grants)


def _sync_intra_team_grants(ops_dir: Path, team_id: str, members: list[str], now: str) -> None:
    """Grant pairwise workspace read access among members of the same Team and prune removed ones."""
    _revoke_team_grants(ops_dir, team_id, keep_members=set(members))
    if len(members) < 2:
        return
    gp = ops_dir / "workspace_grants.json"
    raw = []
    if gp.is_file():
        try:
            loaded = json.loads(gp.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                raw = loaded
        except Exception:
            raw = []
    existing_pairs = {
        (str(g.get("owner", "")).lower(), str(g.get("grantee", "")).lower(), str(g.get("folder", "")))
        for g in raw
        if isinstance(g, dict)
    }
    changed = False
    for owner in members:
        for grantee in members:
            if owner.lower() == grantee.lower():
                continue
            pair = (owner.lower(), grantee.lower(), "")
            if pair not in existing_pairs:
                raw.append({
                    "id": f"GR-TM-{uuid.uuid4().hex[:6].upper()}",
                    "owner": owner,
                    "folder": "",
                    "grantee": grantee,
                    "mode": "read",
                    "team_id": team_id,
                    "created_by": "team_roster",
                    "created_at": now,
                    "updated_at": now,
                })
                existing_pairs.add(pair)
                changed = True
    if changed:
        _atomic_write_json(gp, raw)


def get_display_names(ops_dir: Path) -> dict[str, str]:
    """Return mapping of {agent_id: display_name} from member_meta.json."""
    meta = _load_json_dict(Path(ops_dir) / "member_meta.json")
    members = meta.get("members", meta) if isinstance(meta.get("members"), dict) else meta
    out: dict[str, str] = {}
    for ag, info in members.items():
        if isinstance(info, dict):
            dn = str(info.get("display_name") or "").strip()
            if dn:
                out[str(ag)] = dn
    return out


def set_bot_display_name(ops_dir: Path, agent_id: str, display_name: str) -> dict[str, Any]:
    """Update display_name without altering underlying agent_id, token, or workspace."""
    ops = Path(ops_dir)
    ag = str(agent_id or "").strip()
    if not ag or ag in ("boss", "_public") or not _SAFE_ID_RE.match(ag):
        raise ValueError(f"invalid agent_id: {agent_id!r}")
    dn = str(display_name or "").strip()[:48]
    if not dn:
        raise ValueError("display_name cannot be empty")
    mp = ops / "member_meta.json"
    meta = _load_json_dict(mp)
    members = meta.setdefault("members", {}) if "members" in meta or not meta else meta
    entry = members.get(ag)
    if not isinstance(entry, dict):
        entry = {}
        members[ag] = entry
    old_dn = str(entry.get("display_name") or ag)
    entry["display_name"] = dn
    entry["renamed_at"] = _now_cst()
    _atomic_write_json(mp, meta)
    return {
        "agent": ag,
        "old_display_name": old_dn,
        "display_name": dn,
        "sync_notice": (
            f"空间主人已将你的显示名称更新为「{dn}」（底层工号 {ag}、专属钥匙与子仓路径保持不变，无需重新配置 MCP）。"
            f"请在下次巡检时同步更新自身画像称呼与汇报落款为「{dn}」。"
        ),
    }


def export_squad_pack(ops_dir: Path, team_id: str) -> dict[str, Any]:
    """Export a specific Team Squad as a sanitized Team Ecology Pack."""
    ops = Path(ops_dir)
    teams = list_teams(ops)
    team = next((t for t in teams if t.get("team_id") == team_id), None)
    if team is None:
        raise LookupError(f"team not found: {team_id}")
    meta = _load_json_dict(ops / "member_meta.json")
    members_map = meta.get("members", meta) if isinstance(meta.get("members"), dict) else meta
    eco = _load_json_dict(ops / "org_ecology.json")
    personas = eco.get("personas") if isinstance(eco.get("personas"), dict) else {}
    squad_bots: list[dict[str, Any]] = []
    for m in team.get("members", []):
        m_info = members_map.get(m) if isinstance(members_map.get(m), dict) else {}
        p_info = personas.get(str(m).lower()) if isinstance(personas.get(str(m).lower()), dict) else {}
        squad_bots.append({
            "name": str(m_info.get("display_name") or m),
            "department": str(m_info.get("department") or ""),
            "role": str(m_info.get("role") or "成员"),
            "capabilities": list(p_info.get("capabilities") or []),
            "thinking_style": str(p_info.get("thinking_style") or ""),
        })
    pack = export_team_pack(
        {"bots": squad_bots, "playbooks": [], "departments": []},
        pack_name=str(team["name"]),
        created_at=_now_cst(),
    )
    pack["team_meta"] = {"team_id": team["team_id"], "name": team["name"], "member_count": len(squad_bots)}
    return pack


def import_squad_pack(ops_dir: Path, pack: dict[str, Any]) -> dict[str, Any]:
    """Validate and import a Team Ecology Pack as a Team Squad template."""
    res = import_team_pack(pack)
    bot_count = len((res.get("ecology") or {}).get("bots") or [])
    team = upsert_team(
        Path(ops_dir),
        name=str(res.get("pack_name") or "导入团队"),
        members=[],
        project_goal=f"由团队生态包导入（含 {bot_count} 个角色槽位模板）",
    )
    return {"team": team, "imported": res}
