#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 独立子仓文件夹与按目录定向授权引擎（v5.9.0）。
纯 Python 标准库实现，零个人/用户名/固定盘符硬编码，严格遵守老板两大红线：
1. 每 Bot 独立专属子仓目录（workspaces/<bot>/），绝无全局池；跨 Bot 访问仅支持按单个文件夹粒度显式授权。
2. 零直接删除能力：不向任何 Bot 暴露删除/清空文件接口，历史轨道与子仓数据永久受保护。
3. 两层分离：Bot 自由在自己子仓按项目分文件夹存表格/日志/产出（不强行解析）；
   老板主动一键触发 ingest_workspaces_to_archive()，才将各子仓增量解析汇入历史年轮与最新简报。
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

import pii_sanitizer

_CST_TZ = dt.timezone(dt.timedelta(hours=8))
_GRANT_LOCK = threading.Lock()
_INGEST_LOCK = threading.Lock()

MAX_WRITE_BYTES = 2 * 1024 * 1024  # 单文件上限 2MB
TABLE_EXTENSIONS = {".csv", ".tsv"}
TEXT_EXTENSIONS = {
    ".md", ".markdown", ".txt", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".toml", ".ini", ".log", ".html", ".htm", ".xml", ".py", ".js", ".ts", ".sql",
}
CONNECTOR_ARCHIVE_EXTENSIONS = {".zip"}


def now_cst_str() -> str:
    return dt.datetime.now(_CST_TZ).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _load_json(path: Path, default: Any) -> Any:
    try:
        if not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    _chmod_private(path)


def safe_bot_id(name: str) -> str:
    raw = str(name or "").strip().lower()
    if not raw:
        raise ValueError("Bot 名称不能为空")
    if "/" in raw or "\\" in raw or ".." in raw or "\x00" in raw:
        raise ValueError("Bot 名称含非法路径字符")
    cleaned = re.sub(r'[<>:"|?*\x00-\x1f]+', "", raw).strip(". ")
    if not cleaned:
        raise ValueError("Bot 名称不合法")
    return cleaned[:48]


def normalize_rel_path(raw_path: str, *, allow_empty: bool = False) -> str:
    raw_in = str(raw_path or "").strip()
    if raw_in.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[/\\]", raw_in):
        raise ValueError("禁止使用绝对路径（不能以 / 或盘符开头），请提供子仓内相对路径")
    s = raw_in.replace("\\", "/").strip("/")
    if not s:
        if allow_empty:
            return ""
        raise ValueError("路径不能为空")
    parts: list[str] = []
    for seg in s.split("/"):
        seg = seg.strip()
        if not seg or seg == ".":
            continue
        if seg == ".." or "\x00" in seg or re.search(r'[<>:"|?*\x00-\x1f]', seg):
            raise ValueError(f"路径包含非法片段：{seg}")
        if len(seg.encode("utf-8")) > 180:
            raise ValueError("单级文件或目录名过长（UTF-8 上限 180 字节，约 60 个汉字），请缩短名称")
        parts.append(seg)
    if not parts:
        if allow_empty:
            return ""
        raise ValueError("路径不能为空")
    if len(parts) > 12:
        raise ValueError("文件夹嵌套层级最多 12 层")
    return "/".join(parts)


def _bot_root(workspaces_dir: Path, bot: str) -> Path:
    b = safe_bot_id(bot)
    root = (workspaces_dir / b).resolve()
    ws_res = workspaces_dir.resolve()
    try:
        root.relative_to(ws_res)
    except ValueError as exc:
        raise PermissionError("非法子仓路径") from exc
    return root


def _resolve_inside(bot_root: Path, rel_path: str) -> Path:
    norm = normalize_rel_path(rel_path, allow_empty=True)
    target = (bot_root / norm).resolve() if norm else bot_root.resolve()
    try:
        target.relative_to(bot_root.resolve())
    except ValueError as exc:
        raise PermissionError("路径越界，禁止访问子仓外部目录") from exc
    return target


# ==================== 1. 按文件夹粒度定向授权 ====================

def _grants_path(ops_dir: Path) -> Path:
    return ops_dir / "workspace_grants.json"


def load_folder_grants(ops_dir: Path) -> list[dict[str, Any]]:
    with _GRANT_LOCK:
        raw = _load_json(_grants_path(ops_dir), [])
        return [dict(x) for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []


def save_folder_grant(
    ops_dir: Path,
    *,
    owner: str,
    folder: str,
    grantee: str,
    mode: str = "read",
    created_by: str = "boss",
) -> dict[str, Any]:
    """老板为指定 Bot 开通访问另一 Bot 单个文件夹的定向授权（read / write，永不含删除）。"""
    own = safe_bot_id(owner)
    grt = safe_bot_id(grantee)
    if own == grt:
        raise ValueError("本人对自有子仓已有完整读写权限，无需重复授权")
    fld = normalize_rel_path(folder, allow_empty=False)
    md = str(mode or "read").strip().lower()
    if md not in ("read", "write"):
        md = "read"
    now = now_cst_str()
    with _GRANT_LOCK:
        raw = _load_json(_grants_path(ops_dir), [])
        items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        existing = next(
            (x for x in items if str(x.get("owner", "")).lower() == own and str(x.get("folder", "")) == fld and str(x.get("grantee", "")).lower() == grt),
            None,
        )
        if existing is not None:
            existing["mode"] = md
            existing["updated_at"] = now
            rec = dict(existing)
        else:
            rec = {
                "id": "GR-" + secrets.token_hex(3).upper(),
                "owner": own,
                "folder": fld,
                "grantee": grt,
                "mode": md,
                "created_by": str(created_by or "boss")[:32],
                "created_at": now,
                "updated_at": now,
            }
            items.append(rec)
        _save_json(_grants_path(ops_dir), items)
    return rec


def revoke_folder_grant(ops_dir: Path, grant_id: str) -> bool:
    gid = str(grant_id or "").strip()
    if not gid:
        return False
    with _GRANT_LOCK:
        raw = _load_json(_grants_path(ops_dir), [])
        items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        new_items = [x for x in items if str(x.get("id", "")) != gid]
        if len(new_items) == len(items):
            return False
        _save_json(_grants_path(ops_dir), new_items)
        return True


def _folder_covers(granted_folder: str, rel_path: str) -> bool:
    g = granted_folder.strip("/")
    r = rel_path.strip("/")
    return r == g or r.startswith(g + "/")


_SAFE_DOT = {".env.example", ".gitignore", ".editorconfig", ".assetsignore", ".release_receipt.json"}
_SAFE_DOT_DIRS = {".github"}

def _is_private_rel_path(rel_path: str) -> bool:
    parts = [p.strip().lower() for p in str(rel_path or "").replace("\\", "/").strip("/").split("/") if p.strip()]
    return any(p in ("private_only", "_private") or (p.startswith(".") and p not in _SAFE_DOT_DIRS and not (i == len(parts) - 1 and p in _SAFE_DOT)) for i, p in enumerate(parts))


OWNER_ROLES = {"owner", "boss", "master"}


def load_merged_member_meta(ops_dir: Path) -> dict[str, dict[str, Any]]:
    """大小写不敏感归一读取 member_meta.json（单一事实源，合并历史大小写重复键）。"""
    meta_p = ops_dir / "member_meta.json"
    if not meta_p.exists():
        return {}
    try:
        md = json.loads(meta_p.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(md, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for k, v in md.items():
        if not isinstance(v, dict):
            continue
        kl = str(k).strip().lower()
        if not kl:
            continue
        cur = out.get(kl, {})
        prev_cb = [str(x).strip().lower() for x in (cur.get("connected_bots") or []) if str(x).strip()]
        new_cb = [str(x).strip().lower() for x in (v.get("connected_bots") or []) if str(x).strip()]
        prev_caps = [str(x).strip().lower() for x in (cur.get("capabilities") or []) if str(x).strip()]
        new_caps = [str(x).strip().lower() for x in (v.get("capabilities") or []) if str(x).strip()]
        cur.update(v)
        if prev_cb or new_cb:
            cur["connected_bots"] = list(dict.fromkeys(prev_cb + new_cb))
        if prev_caps or new_caps:
            cur["capabilities"] = list(dict.fromkeys(prev_caps + new_caps))
        out[kl] = cur
    return out


def _lookup_member_meta(ops_dir: Path, actor: str) -> dict[str, Any] | None:
    """大小写不敏感读取 member_meta.json 中指定工位的档案。"""
    act = str(actor or "").strip().lower()
    if not act:
        return None
    return load_merged_member_meta(ops_dir).get(act)


def is_owner_agent(ops_dir: Path, actor: str) -> bool:
    act = str(actor or "").strip().lower()
    if act in OWNER_ROLES:
        return True
    m = _lookup_member_meta(ops_dir, act)
    return bool(isinstance(m, dict) and str(m.get("tier") or "").strip().lower() in ("owner", "boss"))


def is_coordinator_agent(ops_dir: Path, actor: str) -> bool:
    act = str(actor or "").strip().lower()
    if not act:
        return False
    if is_owner_agent(ops_dir, act):
        return True
    m = _lookup_member_meta(ops_dir, act)
    if not isinstance(m, dict):
        return False
    tier = str(m.get("tier") or "").strip().lower()
    return tier == "coordinator"


def is_reviewer_agent(ops_dir: Path, actor: str) -> bool:
    act = str(actor or "").strip().lower()
    if not act:
        return False
    if is_coordinator_agent(ops_dir, act):
        return True
    m = _lookup_member_meta(ops_dir, act)
    if not isinstance(m, dict):
        return False
    tier = str(m.get("tier") or "").strip().lower()
    caps = {str(x).strip().lower() for x in (m.get("capabilities") or []) if str(x).strip()}
    return tier == "reviewer" or "reviewer" in caps


def list_known_agents(workspaces_dir: Path | None, ops_dir: Path) -> set[str]:
    known: set[str] = set()
    toks_p = ops_dir / "agent_tokens.json"
    if toks_p.exists():
        try:
            td = json.loads(toks_p.read_text(encoding="utf-8"))
            if isinstance(td, dict):
                known.update(str(k).strip().lower() for k in td.keys() if str(k).strip())
        except Exception:
            pass
    known.update(load_merged_member_meta(ops_dir).keys())
    if workspaces_dir is not None and workspaces_dir.exists():
        for d in workspaces_dir.iterdir():
            if d.is_dir() and not d.name.startswith("."):
                known.add(d.name.strip().lower())
    return known


def resolve_coordinator_recipient(ops_dir: Path, *, fallback: str = "all") -> str:
    """动态解析当前工作区实例中承担协调席（tier=coordinator）的工位代号；若无专职协调席则回退给团队自治池。"""
    toks_p = ops_dir / "agent_tokens.json"
    canon_map: dict[str, str] = {}
    if toks_p.exists():
        try:
            td = json.loads(toks_p.read_text(encoding="utf-8"))
            if isinstance(td, dict):
                canon_map = {str(k).strip().lower(): str(k).strip() for k in td.keys() if str(k).strip()}
        except Exception:
            pass
    meta = load_merged_member_meta(ops_dir)
    for kl, ent in meta.items():
        tier = str(ent.get("tier") or "").strip().lower()
        caps = {str(x).strip().lower() for x in (ent.get("capabilities") or []) if str(x).strip()}
        if tier == "coordinator" or "coordinator" in caps:
            if not canon_map or kl in canon_map:
                return canon_map.get(kl, kl)
    for kl, ent in meta.items():
        if str(ent.get("tier") or "").strip().lower() == "reviewer":
            if not canon_map or kl in canon_map:
                return canon_map.get(kl, kl)
    return fallback


def evaluate_workspace_access(ops_dir: Path, viewer: str) -> dict[str, Any]:
    """权限单一事实源（SSOT）：统一输出有效读取边界、授权子仓集合与标准化 grants 列表，消除展示与实际执行双口径。"""
    ag = str(viewer or "").strip().lower()
    explicit_in = [
        {**dict(g), "direction": "inbound"}
        for g in load_folder_grants(ops_dir)
        if str(g.get("grantee", "")).strip().lower() == ag
    ]
    if not ag or is_owner_agent(ops_dir, ag):
        return {
            "viewer": ag,
            "is_owner": True,
            "global_public_read": True,
            "allowed_workspaces": None,
            "authorized_workspaces": ["*"],
            "effective_read_scope": "owner_full_access",
            "effective_grants": [
                {"id": "POLICY-OWNER-ALL", "owner": "*", "folder": "*", "grantee": ag or "owner", "mode": "write", "source": "owner_role", "direction": "inbound"},
                *explicit_in,
            ],
        }
    all_meta = load_merged_member_meta(ops_dir)
    ent = all_meta.get(ag)
    if ent is None:
        return {
            "viewer": ag,
            "is_owner": False,
            "global_public_read": True,
            "allowed_workspaces": None,
            "authorized_workspaces": ["*"],
            "effective_read_scope": "all_public_workspaces_except_private_only",
            "effective_grants": [
                {"id": "POLICY-LEGACY-GLOBAL-READ", "owner": "*", "folder": "*", "grantee": ag, "mode": "read", "source": "legacy_compat", "direction": "inbound", "exclude": ["private_only", "_private"]},
                *explicit_in,
            ],
        }
    allowed: set[str] = {ag, "_public"}
    dept_low = str(ent.get("department") or "").strip().lower()
    dept_peer_read = bool(ent.get("dept_peer_read", False))
    conn_depts = {str(d).strip().lower() for d in (ent.get("connected_departments") or []) if str(d).strip()}
    conn_bots = [str(b).strip().lower() for b in (ent.get("connected_bots") or []) if str(b).strip()]
    is_global = any(b in ("*", "all", "全部") for b in conn_bots)
    if is_global:
        return {
            "viewer": ag,
            "is_owner": False,
            "global_public_read": True,
            "allowed_workspaces": None,
            "authorized_workspaces": ["*"],
            "effective_read_scope": "all_public_workspaces_except_private_only",
            "effective_grants": [
                {"id": "POLICY-GLOBAL-PUBLIC-READ", "owner": "*", "folder": "*", "grantee": ag, "mode": "read", "source": "connected_bots_wildcard", "direction": "inbound", "exclude": ["private_only", "_private"]},
                *explicit_in,
            ],
        }
    for peer_name, p_entry in all_meta.items():
        p_dept = str(p_entry.get("department") or "").strip().lower()
        if dept_peer_read and dept_low and p_dept == dept_low:
            allowed.add(peer_name)
        if p_dept and p_dept in conn_depts:
            allowed.add(peer_name)
    for pb in conn_bots:
        if pb:
            allowed.add(pb)
    for g in explicit_in:
        own_g = str(g.get("owner") or "").strip().lower()
        if own_g:
            allowed.add(own_g)
    synth_grants: list[dict[str, Any]] = []
    connected_peers = sorted(x for x in allowed if x not in (ag, "_public"))
    for peer in connected_peers:
        synth_grants.append(
            {"id": f"POLICY-PEER-{peer.upper()}", "owner": peer, "folder": "*", "grantee": ag, "mode": "read", "source": "connected_workspace", "direction": "inbound", "exclude": ["private_only", "_private"]}
        )
    synth_grants.extend(explicit_in)
    eff_scope = "connected_workspaces_and_public" if (connected_peers or explicit_in) else "own_and_public_only"
    return {
        "viewer": ag,
        "is_owner": False,
        "global_public_read": False,
        "allowed_workspaces": allowed,
        "authorized_workspaces": sorted(allowed | {"_public"}),
        "effective_read_scope": eff_scope,
        "effective_grants": synth_grants,
    }


def check_folder_access(
    ops_dir: Path,
    *,
    actor: str,
    owner: str,
    rel_path: str,
    need_write: bool = False,
) -> tuple[bool, list[dict[str, Any]]]:
    """校验 actor 对 owner 子仓内 rel_path 的访问权限；返回 (allowed, matching_grants)。"""
    act = str(actor or "").strip().lower()
    own = safe_bot_id(owner)
    if is_owner_agent(ops_dir, act) or act == own:
        return True, []
    # 严禁跨工位查看或写入 private_only / _private / 隐藏路径
    if _is_private_rel_path(rel_path):
        return False, []
    # Lightweight team public folder (_public):
    # - Read: every authenticated member can read.
    # - Write: owner/coordinator roles have full write; reviewer role may write inside collaboration dropbox subfolders.
    if own == "_public":
        if not need_write:
            return True, [{
                "id": "POLICY-PUBLIC-BOARD-READ",
                "owner": "_public",
                "folder": "*",
                "grantee": act,
                "mode": "read",
                "exclude": ["private_only", "_private"],
                "source": "public_board",
            }]
        if is_coordinator_agent(ops_dir, act):
            return True, [{
                "id": "POLICY-PUBLIC-BOARD-WRITE",
                "owner": "_public",
                "folder": "*",
                "grantee": act,
                "mode": "write",
                "exclude": ["private_only", "_private"],
                "source": "coordinator_role",
            }]
        norm_pub = normalize_rel_path(rel_path, allow_empty=True)
        top_seg = norm_pub.split("/", 1)[0] if norm_pub else ""
        reviewer_dropboxes = ("任务切片", "算力切片", "公共交接", "events", "组织契约")
        if top_seg in reviewer_dropboxes and is_reviewer_agent(ops_dir, act):
            return True, [{
                "id": f"POLICY-PUBLIC-DROPBOX-{top_seg}",
                "owner": "_public",
                "folder": top_seg,
                "grantee": act,
                "mode": "write",
                "exclude": [],
                "source": "reviewer_dropbox",
            }]
        return False, []
    if not need_write:
        pol = evaluate_workspace_access(ops_dir, act)
        if pol["global_public_read"] or (pol["allowed_workspaces"] is not None and own in pol["allowed_workspaces"]):
            # Check if access came via root wildcard/peer connection vs narrow folder grant only
            m = _lookup_member_meta(ops_dir, act)
            if pol["global_public_read"]:
                return True, [{
                    "id": "POLICY-GLOBAL-PUBLIC-READ",
                    "owner": "*",
                    "folder": "*",
                    "grantee": act,
                    "mode": "read",
                    "exclude": ["private_only", "_private"],
                    "source": "connected_bots_wildcard",
                }]
            if isinstance(m, dict):
                cbots = {str(x).strip().lower() for x in (m.get("connected_bots") or []) if str(x).strip()}
                dept_low = str(m.get("department") or "").strip().lower()
                conn_depts = {str(x).strip().lower() for x in (m.get("connected_departments") or []) if str(x).strip()}
                own_meta = _lookup_member_meta(ops_dir, own) or {}
                own_dept = str(own_meta.get("department") or "").strip().lower()
                if own in cbots or (bool(m.get("dept_peer_read")) and dept_low and own_dept == dept_low) or (own_dept and own_dept in conn_depts):
                    return True, [{"id": f"POLICY-PEER-{own.upper()}", "owner": own, "folder": "", "grantee": act, "mode": "read", "exclude": [], "source": "connected_workspace"}]
    grants = [
        g for g in load_folder_grants(ops_dir)
        if str(g.get("owner", "")).lower() == own and str(g.get("grantee", "")).lower() == act
    ]
    if not grants:
        return False, []
    norm = normalize_rel_path(rel_path, allow_empty=True)
    if not norm and not need_write:
        # 查看对方根目录时，仅列出已获授权的文件夹入口
        return True, grants
    matched = [g for g in grants if _folder_covers(str(g.get("folder", "")), norm)]
    if not matched:
        return False, grants
    if need_write:
        ok_w = any(str(g.get("mode", "read")).lower() == "write" for g in matched)
        return ok_w, matched
    return True, matched


# ==================== 2. 表格在线预览解析 ====================

def _parse_md_table(text: str) -> dict[str, Any] | None:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    for idx in range(len(lines) - 1):
        if "|" in lines[idx] and re.fullmatch(r"\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?", lines[idx + 1]):
            def _split_row(line: str) -> list[str]:
                s = line.strip()
                if s.startswith("|"):
                    s = s[1:]
                if s.endswith("|"):
                    s = s[:-1]
                return [c.strip() for c in s.split("|")]

            headers = _split_row(lines[idx])
            rows: list[list[str]] = []
            j = idx + 2
            while j < len(lines) and "|" in lines[j]:
                cells = _split_row(lines[j])
                if len(cells) < len(headers):
                    cells.extend([""] * (len(headers) - len(cells)))
                rows.append(cells[: len(headers)])
                j += 1
            if headers and rows:
                return {"format": "markdown", "headers": headers, "rows": rows[:200], "total_rows": len(rows)}
    return None


def parse_table_preview(rel_path: str, content: str) -> dict[str, Any] | None:
    """将 CSV / TSV / Markdown 表格 / JSON 对象数组解析为结构化表格，供网页端在线预览。"""
    ext = Path(rel_path).suffix.lower()
    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        try:
            reader = list(csv.reader(io.StringIO(content), delimiter=delim))
            reader = [r for r in reader if any(c.strip() for c in r)]
            if len(reader) >= 1:
                headers = reader[0]
                rows = reader[1:]
                return {"format": ext.lstrip("."), "headers": headers, "rows": rows[:200], "total_rows": len(rows)}
        except Exception:
            return None
    if ext == ".json":
        try:
            obj = json.loads(content)
            if isinstance(obj, list) and obj and all(isinstance(x, dict) for x in obj[:50]):
                headers: list[str] = []
                for item in obj[:50]:
                    for k in item.keys():
                        ks = str(k)
                        if ks not in headers:
                            headers.append(ks)
                rows = [
                    [
                        json.dumps(item.get(h), ensure_ascii=False)
                        if isinstance(item.get(h), (dict, list))
                        else str(item.get(h, ""))
                        for h in headers
                    ]
                    for item in obj[:200]
                ]
                return {"format": "json", "headers": headers, "rows": rows, "total_rows": len(obj)}
        except Exception:
            return None
    if ext in (".md", ".markdown", ".txt", ""):
        return _parse_md_table(content)
    return None


# ==================== 3. 子仓文件夹核心读写（零删除） ====================

def _entry_meta(bot_root: Path, p: Path) -> dict[str, Any]:
    rel = p.relative_to(bot_root).as_posix()
    st = p.stat()
    mtime_str = dt.datetime.fromtimestamp(st.st_mtime, tz=_CST_TZ).strftime("%Y-%m-%d %H:%M")
    is_dir = p.is_dir()
    ext = "" if is_dir else p.suffix.lower()
    return {
        "name": p.name,
        "path": rel,
        "kind": "dir" if is_dir else "file",
        "size": 0 if is_dir else int(st.st_size),
        "updated_at": mtime_str,
        "ext": ext,
        "is_table": (not is_dir) and (ext in TABLE_EXTENSIONS),
    }


def list_workspace(
    workspaces_dir: Path,
    ops_dir: Path,
    *,
    viewer: str,
    target_bot: str = "",
    folder: str = "",
    recursive: bool = False,
) -> dict[str, Any]:
    act_low = str(viewer or "").strip().lower()
    owner = safe_bot_id(target_bot or viewer)
    norm_folder = normalize_rel_path(folder, allow_empty=True)
    # 防止查询不存在的目标工号时静默 mkdir 污染子仓目录树（幽灵命名空间保护）
    if owner not in (act_low, "_public"):
        known = list_known_agents(workspaces_dir, ops_dir)
        if known and owner not in known and not (workspaces_dir / owner).exists():
            raise LookupError(f"目标工作区不存在：{owner}")
    ok, grants = check_folder_access(ops_dir, actor=viewer, owner=owner, rel_path=norm_folder, need_write=False)
    if not ok:
        raise PermissionError(f"无权查看「{owner}」子仓目录「{norm_folder or '/'}」；请联系管理员按文件夹或连线策略授权")

    broot = _bot_root(workspaces_dir, owner)
    if owner in (act_low, "_public"):
        broot.mkdir(parents=True, exist_ok=True)
    pol = evaluate_workspace_access(ops_dir, act_low)

    # 非本人且非管理员访问对方根目录时，仅当没有整仓/公共根目录只读权时才回落为显式文件夹授权清单
    has_root_read = any(str(g.get("folder", "")).strip("/") in ("", "*") for g in grants)
    if not is_owner_agent(ops_dir, act_low) and act_low != owner and not norm_folder and not has_root_read:
        entries: list[dict[str, Any]] = []
        for g in grants:
            gf = str(g.get("folder", "")).strip("/")
            if not gf or _is_private_rel_path(gf):
                continue
            gp = _resolve_inside(broot, gf)
            if not gp.exists():
                continue
            em = _entry_meta(broot, gp)
            em["grant_mode"] = str(g.get("mode", "read"))
            entries.append(em)
        entries.sort(key=lambda x: x["path"])
        return {
            "bot": owner,
            "folder": "",
            "entries": entries,
            "granted_only": True,
            "effective_read_scope": pol["effective_read_scope"],
            "authorized_workspaces": pol["authorized_workspaces"],
            "grants": grants,
        }

    cur_dir = _resolve_inside(broot, norm_folder)
    if not cur_dir.exists():
        eff_grants = pol["effective_grants"] if act_low == owner else (
            [g for g in load_folder_grants(ops_dir) if str(g.get("owner", "")).lower() == owner]
            if is_owner_agent(ops_dir, act_low)
            else (grants or pol["effective_grants"])
        )
        return {
            "bot": owner,
            "folder": norm_folder,
            "entries": [],
            "granted_only": False,
            "effective_read_scope": pol["effective_read_scope"],
            "authorized_workspaces": pol["authorized_workspaces"],
            "grants": eff_grants,
        }
    if not cur_dir.is_dir():
        raise ValueError(f"「{norm_folder}」不是文件夹")

    hide_private = (not is_owner_agent(ops_dir, act_low)) and (act_low != owner)
    entries = []
    if recursive:
        for p in sorted(cur_dir.rglob("*")):
            if p.name.startswith(".") and not ((p.is_file() and p.name.lower() in _SAFE_DOT) or (p.is_dir() and p.name.lower() in _SAFE_DOT_DIRS)):
                continue
            rel_p = p.relative_to(broot).as_posix()
            if hide_private and _is_private_rel_path(rel_p):
                continue
            entries.append(_entry_meta(broot, p))
            if len(entries) >= 500:
                break
    else:
        children = [p for p in cur_dir.iterdir() if (not p.name.startswith(".")) or (p.is_file() and p.name.lower() in _SAFE_DOT) or (p.is_dir() and p.name.lower() in _SAFE_DOT_DIRS)]
        children.sort(key=lambda p: (0 if p.is_dir() else 1, p.name.lower()))
        for p in children[:300]:
            rel_p = p.relative_to(broot).as_posix()
            if hide_private and _is_private_rel_path(rel_p):
                continue
            entries.append(_entry_meta(broot, p))

    # 单一事实源授权列表：grants 严格保留入站授权（direction="inbound"，与 my_profile.granted_folders 100% 同集），出站单独放 outbound_grants（direction="outbound"）。
    outgoing_grants = [
        {**dict(g), "direction": "outbound"} for g in load_folder_grants(ops_dir)
        if str(g.get("owner", "")).lower() == owner
    ]
    if act_low == owner:
        combined_grants = list(pol["effective_grants"])
    elif is_owner_agent(ops_dir, act_low):
        target_pol = evaluate_workspace_access(ops_dir, owner)
        combined_grants = list(outgoing_grants)
        if target_pol["global_public_read"] and owner != "_public":
            combined_grants.extend(g for g in target_pol["effective_grants"] if str(g.get("source") or "") == "connected_bots_wildcard")
    else:
        combined_grants = [{**dict(g), "direction": str(g.get("direction") or "inbound")} for g in (grants or pol["effective_grants"])]
        seen_gids = {str(g.get("id") or "") for g in combined_grants}
        for og in outgoing_grants:
            if str(og.get("grantee") or "").strip().lower() == act_low and str(og.get("id") or "") not in seen_gids:
                combined_grants.append({**og, "direction": "inbound"})
                seen_gids.add(str(og.get("id") or ""))

    return {
        "bot": owner,
        "folder": norm_folder,
        "entries": entries,
        "granted_only": (not is_owner_agent(ops_dir, act_low)) and (act_low != owner) and (not has_root_read),
        "effective_read_scope": pol["effective_read_scope"],
        "authorized_workspaces": pol["authorized_workspaces"],
        "grants": combined_grants,
        "outbound_grants": outgoing_grants if (act_low == owner or is_owner_agent(ops_dir, act_low)) else [],
    }


def read_workspace_file(
    workspaces_dir: Path,
    ops_dir: Path,
    *,
    viewer: str,
    rel_path: str,
    target_bot: str = "",
    offset_chars: int = 0,
    max_chars: int = 30000,
) -> dict[str, Any]:
    owner = safe_bot_id(target_bot or viewer)
    norm = normalize_rel_path(rel_path, allow_empty=False)
    ok, _ = check_folder_access(ops_dir, actor=viewer, owner=owner, rel_path=norm, need_write=False)
    if not ok:
        raise PermissionError(f"无权读取「{owner}」子仓文件「{norm}」；请联系老板按文件夹授权")
    broot = _bot_root(workspaces_dir, owner)
    fp = _resolve_inside(broot, norm)
    if not fp.exists() or not fp.is_file():
        raise LookupError(f"文件不存在：{owner}/{norm}")
    st = fp.stat()
    raw_bytes = fp.read_bytes()
    try:
        full_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        full_text = raw_bytes.decode("utf-8", errors="replace")
    try:
        off = int(offset_chars) if offset_chars is not None else 0
        cap = int(max_chars) if max_chars is not None else 30000
    except (TypeError, ValueError) as exc:
        raise ValueError("offset_chars 与 max_chars 必须是整数") from exc
    if off < 0:
        raise ValueError(f"offset_chars 不能为负数，收到：{off}")
    if cap < 1 or cap > 100000:
        raise ValueError(f"max_chars 必须在 1~100000 之间，收到：{cap}")
    chunk = full_text[off : off + cap]
    table_preview = parse_table_preview(norm, full_text) if off == 0 and len(full_text) <= 500_000 else None
    return {
        "bot": owner,
        "path": norm,
        "name": fp.name,
        "ext": fp.suffix.lower(),
        "size": int(st.st_size),
        "updated_at": dt.datetime.fromtimestamp(st.st_mtime, tz=_CST_TZ).strftime("%Y-%m-%d %H:%M:%S +08:00"),
        "total_chars": len(full_text),
        "offset_chars": off,
        "has_more": (off + len(chunk)) < len(full_text),
        "content": chunk,
        "table_preview": table_preview,
    }


def write_workspace_file(
    workspaces_dir: Path,
    ops_dir: Path,
    *,
    actor: str,
    rel_path: str,
    content: str,
    target_bot: str = "",
    append: bool = False,
) -> dict[str, Any]:
    owner = safe_bot_id(target_bot or actor)
    norm = normalize_rel_path(rel_path, allow_empty=False)
    ok, _ = check_folder_access(ops_dir, actor=actor, owner=owner, rel_path=norm, need_write=True)
    if not ok:
        raise PermissionError(f"无权写入「{owner}」子仓文件「{norm}」；仅可写入本人子仓或获老板写入授权的文件夹")
    raw_text = str(content or "")
    cleaned = pii_sanitizer.sanitize_text(raw_text, redact_pii=True, fix_homophone=False)
    masked = cleaned != raw_text
    if len(cleaned.encode("utf-8")) > MAX_WRITE_BYTES:
        raise ValueError(f"单文件最大支持 {MAX_WRITE_BYTES // (1024 * 1024)}MB，请拆分文件")
    broot = _bot_root(workspaces_dir, owner)
    fp = _resolve_inside(broot, norm)
    if fp.exists() and fp.is_dir():
        raise ValueError("目标路径是一个文件夹，请指定具体文件名")
    fp.parent.mkdir(parents=True, exist_ok=True)
    existed = fp.exists()
    if append and existed:
        prev = fp.read_text(encoding="utf-8", errors="replace")
        sep = "\n" if prev and not prev.endswith("\n") else ""
        new_text = prev + sep + cleaned
        if len(new_text.encode("utf-8")) > MAX_WRITE_BYTES:
            raise ValueError("追加后超过单文件 2MB 上限，请新建按日/分卷文件")
        fp.write_text(new_text, encoding="utf-8")
        action = "appended"
    else:
        fp.write_text(cleaned, encoding="utf-8")
        action = "updated" if existed else "created"
    st = fp.stat()
    _daily_bridged = False
    try:
        from plugins.org_proactive.bus_noise_guard import bridge_daily_workspace_note
        _daily_bridged = bridge_daily_workspace_note(ops_dir, owner=owner, rel_path=norm, content=cleaned) is not None
    except Exception:
        _daily_bridged = False
    return {
        "ok": True,
        "bot": owner,
        "path": norm,
        "action": action,
        "size": int(st.st_size),
        "updated_at": dt.datetime.fromtimestamp(st.st_mtime, tz=_CST_TZ).strftime("%Y-%m-%d %H:%M:%S +08:00"),
        "masked_secrets": masked,
        "daily_report_bridged": _daily_bridged,
        "note": "已保存到专属子仓文件区（不强行解析；待老板一键汇入时再进入历史年轮）",
    }


def mkdir_workspace(
    workspaces_dir: Path,
    ops_dir: Path,
    *,
    actor: str,
    folder: str,
    target_bot: str = "",
) -> dict[str, Any]:
    owner = safe_bot_id(target_bot or actor)
    norm = normalize_rel_path(folder, allow_empty=False)
    ok, _ = check_folder_access(ops_dir, actor=actor, owner=owner, rel_path=norm, need_write=True)
    if not ok:
        raise PermissionError(f"无权在「{owner}」子仓新建文件夹「{norm}」")
    broot = _bot_root(workspaces_dir, owner)
    dp = _resolve_inside(broot, norm)
    if dp.exists() and dp.is_file():
        raise ValueError("同名文件已存在，无法建文件夹")
    dp.mkdir(parents=True, exist_ok=True)
    return {"ok": True, "bot": owner, "folder": norm}


def _summarize_one_dir(bdir: Path, bkey: str, grants: list[dict[str, Any]]) -> dict[str, Any]:
    f_cnt = 0
    d_cnt = 0
    total_bytes = 0
    latest_m = 0.0
    top_folders: list[str] = []
    if bdir.exists() and bdir.is_dir():
        for p in bdir.iterdir():
            if p.is_dir() and not p.name.startswith("."):
                top_folders.append(p.name)
        for p in bdir.rglob("*"):
            if p.name.startswith("."):
                continue
            if p.is_dir():
                d_cnt += 1
            elif p.is_file():
                f_cnt += 1
                try:
                    st = p.stat()
                    total_bytes += int(st.st_size)
                    if st.st_mtime > latest_m:
                        latest_m = st.st_mtime
                except OSError:
                    pass
    return {
        "bot": bkey,
        "files": f_cnt,
        "dirs": d_cnt,
        "bytes": total_bytes,
        "top_folders": sorted(top_folders)[:12],
        "updated_at": dt.datetime.fromtimestamp(latest_m, tz=_CST_TZ).strftime("%Y-%m-%d %H:%M") if latest_m else "",
        "grants_out": sum(1 for g in grants if str(g.get("owner", "")).lower() == bkey),
        "grants_in": sum(1 for g in grants if str(g.get("grantee", "")).lower() == bkey),
    }


def summarize_single_workspace(workspaces_dir: Path, ops_dir: Path, bot: str) -> dict[str, Any]:
    """仅汇总单个指定 Bot 子仓（避免每次 archive_get_my_work 扫遍全部子仓与大型代码镜像）。"""
    bkey = safe_bot_id(bot)
    grants = load_folder_grants(ops_dir)
    if not workspaces_dir.exists():
        return {"bot": bkey, "files": 0, "dirs": 0, "bytes": 0, "top_folders": [], "updated_at": "", "grants_out": 0, "grants_in": 0}
    target_dir = workspaces_dir / bkey
    if not target_dir.exists():
        for cand in workspaces_dir.iterdir():
            if cand.is_dir() and cand.name.lower() == bkey:
                target_dir = cand
                break
    return _summarize_one_dir(target_dir, bkey, grants)


def summarize_workspaces(workspaces_dir: Path, ops_dir: Path) -> dict[str, dict[str, Any]]:
    """汇总各 Bot 子仓的文件数、文件夹数、总大小与最近更新时间。"""
    out: dict[str, dict[str, Any]] = {}
    if not workspaces_dir.exists():
        return out
    grants = load_folder_grants(ops_dir)
    for bdir in sorted(workspaces_dir.iterdir()):
        if not bdir.is_dir() or bdir.name.startswith("."):
            continue
        bkey = bdir.name.lower()
        out[bkey] = _summarize_one_dir(bdir, bkey, grants)
    return out


# ==================== 4. 老板一键「扫描全部子仓 → 汇入历史年轮 + 刷新简报」 ====================

_DATE_YMD_RE = re.compile(r"(?<!\d)(20\d{2})[-_./](0[1-9]|1[0-2])[-_./](0[1-9]|[12]\d|3[01])(?!\d)")
_TIME_HM_RE = re.compile(r"(?<!\d)([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?!\d)")


def _extract_date_and_time(rel_path: str, content: str, mtime_dt: dt.datetime) -> tuple[str, str]:
    max_ok = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    date_s = ""
    from_content = False
    for src in (rel_path, content[:1000]):
        for m in _DATE_YMD_RE.finditer(src):
            cand = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
            if "2020-01-01" <= cand <= max_ok:
                date_s = cand
                from_content = True
                break
        if date_s:
            break
    mtime_date = mtime_dt.strftime("%Y-%m-%d")
    if not date_s or date_s > mtime_date:
        date_s = mtime_date
    m_tm = _TIME_HM_RE.search(content[:600])
    if m_tm:
        hm = f"{m_tm.group(1)}:{m_tm.group(2)}:{m_tm.group(3) or '00'}"
        cand_ts = f"{date_s} {hm} +08:00"
        now_str = dt.datetime.now(_CST_TZ).strftime("%Y-%m-%d %H:%M:%S +08:00")
        if cand_ts <= now_str:
            return date_s, cand_ts
    if (not from_content) or date_s == mtime_date:
        return date_s, f"{date_s} {mtime_dt.strftime('%H:%M:%S')} +08:00"
    return date_s, date_s


def _extract_title(rel_path: str, content: str) -> str:
    body = content
    if body.startswith("---"):
        m = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n?", body, re.S)
        if m:
            fm = m.group(1)
            tm = re.search(r"^\s*title\s*:\s*['\"]?(.+?)['\"]?\s*$", fm, re.M)
            if tm and tm.group(1).strip():
                return tm.group(1).strip()[:120]
            body = body[m.end() :]
    for ln in body.splitlines()[:25]:
        s = ln.strip()
        if s.startswith("#"):
            h = s.lstrip("#").strip(" *`—–-:")
            if h and len(h) >= 2:
                return h[:120]
    stem = Path(rel_path).stem
    folder = Path(rel_path).parent.as_posix()
    if folder and folder != ".":
        return f"[{folder}] {stem}"[:120]
    return stem[:120]


def _parse_file_turns(rel_path: str, content: str, default_ts: str) -> list[dict[str, Any]]:
    ext = Path(rel_path).suffix.lower()
    # 1. JSONL 多轮记录
    if ext == ".jsonl":
        turns: list[dict[str, Any]] = []
        for ln in content.splitlines():
            s = ln.strip()
            if not s or not s.startswith("{"):
                continue
            try:
                obj = json.loads(s)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            txt = str(obj.get("content") or obj.get("text") or obj.get("message") or "").strip()
            if not txt:
                continue
            role = str(obj.get("role") or obj.get("sender") or "user").strip().lower()
            if role not in ("user", "assistant", "system", "document"):
                role = "user"
            turns.append({"turn_no": len(turns) + 1, "role": role, "ts": str(obj.get("ts") or obj.get("timestamp") or default_ts)[:32], "content": txt})
        if turns:
            return turns

    # 2. Markdown 显式对话标题切分
    pat = re.compile(r"^#{1,4}\s*\[?(user|assistant|用户|老板|助手|ai)\]?[^\n]*$", re.IGNORECASE | re.MULTILINE)
    matches = list(pat.finditer(content))
    if len(matches) >= 2:
        turns = []
        for idx, m in enumerate(matches):
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(content)
            body = content[start:end].strip()
            if not body:
                continue
            rtok = m.group(1).lower()
            role = "user" if rtok in ("user", "用户", "老板") else "assistant"
            hdr = m.group(0)
            tm_m = _TIME_HM_RE.search(hdr)
            ts_v = f"{default_ts[:10]} {tm_m.group(1)}:{tm_m.group(2)}:{tm_m.group(3) or '00'} +08:00" if tm_m else default_ts
            turns.append({"turn_no": len(turns) + 1, "role": role, "ts": ts_v, "content": body})
        if turns:
            return turns

    return [{"turn_no": 1, "role": "document", "ts": default_ts, "content": content}]


def rebuild_latest_brief(db_path: Path, ops_dir: Path, workspaces_dir: Path | None = None) -> dict[str, Any]:
    """根据当前数据库与子仓实况，自动刷新最新人话简报 brief-YYYY-MM-DD.md（解决简报长期停更问题）。"""
    today = dt.datetime.now(_CST_TZ).strftime("%Y-%m-%d")
    now_s = now_cst_str()
    ops_dir.mkdir(parents=True, exist_ok=True)
    total_s = 0
    total_m = 0
    plats: dict[str, int] = {}
    recent_rows: list[tuple[str, str, str]] = []
    if db_path.exists():
        con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            total_s = int(
                con.execute(
                    "SELECT COUNT(*) FROM sessions WHERE COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash')"
                ).fetchone()[0]
                or 0
            )
            total_m = int(
                con.execute(
                    "SELECT COUNT(*) FROM messages m LEFT JOIN sessions s ON s.session_id=m.session_id "
                    "WHERE COALESCE(s.source_bucket,'') NOT IN ('relay','ticket','trash')"
                ).fetchone()[0]
                or 0
            )
            for r in con.execute(
                "SELECT LOWER(TRIM(source_platform)) AS p, COUNT(*) c FROM sessions "
                "WHERE COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash') "
                "GROUP BY LOWER(TRIM(source_platform)) ORDER BY c DESC"
            ).fetchall():
                plats[str(r["p"] or "unknown")] = int(r["c"] or 0)
            max_ok = (dt.date.today() + dt.timedelta(days=1)).isoformat()
            for r in con.execute(
                "SELECT date_str, source_platform, title FROM sessions "
                "WHERE COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash') "
                "AND (date_str <= ? OR date_str = '') "
                "ORDER BY date_str DESC, updated_at DESC LIMIT 12",
                (max_ok,),
            ).fetchall():
                recent_rows.append((str(r["date_str"] or ""), str(r["source_platform"] or ""), str(r["title"] or "")[:80]))
        finally:
            con.close()

    tks = _load_json(ops_dir / "tickets.json", [])
    tks = [x for x in tks if isinstance(x, dict)] if isinstance(tks, list) else []
    open_tks = [t for t in tks if str(t.get("state", "")) in ("open", "in_progress", "review", "needs_boss", "blocked")]

    ws_sum = summarize_workspaces(workspaces_dir, ops_dir) if workspaces_dir else {}
    # 隐私隔离：全队简报仅展示各工位统计量，绝不泄露具体子目录名（如 private_only 等私有目录）
    ws_lines = [
        f"- `{b}`：{info['files']} 个文件 / {info['dirs']} 个文件夹"
        for b, info in sorted(ws_sum.items())
    ]

    lines = [
        f"# TrueMem 母仓最新简报 · {today}",
        "",
        f"> 自动生成时间：{now_s}｜历史年轮共收录 **{total_s}** 场记忆 / **{total_m}** 条原话",
        "",
        "## 一、各 Bot / 来源记忆分布",
        *(f"- **{k}**：{v} 场" for k, v in list(plats.items())[:20]),
        "",
        "## 二、各 Bot 专属子仓文件区",
        *(ws_lines or ["- 暂无子仓文件（各 Bot 可用 `workspace_mkdir` / `workspace_write` 在自己子仓建项目文件夹存表格与日志）"]),
        "",
        f"## 三、当前未闭环工单（{len(open_tks)} 张）",
        *(
            f"- [{t.get('state')}] **{t.get('id')}**（{t.get('created_by')} → {t.get('to')}）：{t.get('title')}"
            for t in reversed(open_tks[-15:])
        ),
        *([] if open_tks else ["- 当前无未闭环工单"]),
        "",
        "## 四、最近入库记录",
        *(f"- [{d}] ({p}) {ti}" for d, p, ti in recent_rows),
        "",
    ]
    out_path = ops_dir / f"brief-{today}.md"
    out_path.write_text("\n".join(lines), encoding="utf-8")
    _chmod_private(out_path)
    return {"date": today, "path": str(out_path), "sessions": total_s, "messages": total_m}


def list_all_workspace_file_hashes(
    workspaces_dir: Path,
    *,
    allowed_bots: set[str] | None = None,
) -> list[dict[str, Any]]:
    """供云端 → 本地双向增量同步枚举可见子仓文件指纹（仅文本/数据文件，排除隐藏文件）。"""
    out: list[dict[str, Any]] = []
    if not workspaces_dir.exists():
        return out
    for bdir in sorted(workspaces_dir.iterdir()):
        if not bdir.is_dir() or bdir.name.startswith("."):
            continue
        bkey = bdir.name.lower()
        if allowed_bots is not None and bkey not in allowed_bots:
            continue
        for fp in sorted(bdir.rglob("*")):
            if not fp.is_file() or fp.name.startswith("."):
                continue
            try:
                raw = fp.read_bytes()
                st = fp.stat()
            except OSError:
                continue
            rel = fp.relative_to(bdir).as_posix()
            out.append(
                {
                    "bot": bkey,
                    "path": rel,
                    "size": int(st.st_size),
                    "sha256": hashlib.sha256(raw).hexdigest()[:24],
                    "updated_at": dt.datetime.fromtimestamp(st.st_mtime, tz=_CST_TZ).strftime("%Y-%m-%d %H:%M:%S +08:00"),
                }
            )
            if len(out) >= 2000:
                return out
    return out


def _is_multi_session_json(raw_bytes: bytes) -> bool:
    """识别 ChatGPT / Claude / DeepSeek 或多会话导出 JSON，交由 universal_connectors 拆会话解析。"""
    try:
        data = json.loads(raw_bytes.decode("utf-8", errors="replace"))
    except Exception:
        return False
    if isinstance(data, list) and data and isinstance(data[0], dict):
        first = data[0]
        if any(k in first for k in ("mapping", "chat_messages", "messages", "turns", "conversation")):
            return True
    if isinstance(data, dict) and any(k in data for k in ("conversations", "chats", "sessions")):
        return True
    return False


def ingest_workspaces_to_archive(
    workspaces_dir: Path,
    ops_dir: Path,
    db_path: Path,
    *,
    target_bot: str = "",
    force: bool = False,
) -> dict[str, Any]:
    """老板主动一键触发：增量扫描各 Bot 专属子仓文件（含 .zip/.json 导出包直通 universal_connectors）→ 汇入历史年轮并刷新简报。"""
    from archive_store import ArchiveStore
    import universal_connectors as uconn

    t0 = time.time()
    state_path = ops_dir / "workspace_ingest_state.json"
    bot_filter = safe_bot_id(target_bot) if str(target_bot or "").strip() else ""

    with _INGEST_LOCK:
        state = _load_json(state_path, {})
        if not isinstance(state, dict):
            state = {}
        bots_scanned: list[str] = []
        files_scanned = 0
        ingested = 0
        updated = 0
        skipped = 0
        details: list[dict[str, Any]] = []

        if workspaces_dir.exists():
            bot_dirs = [
                p for p in sorted(workspaces_dir.iterdir())
                if p.is_dir() and not p.name.startswith(".") and (not bot_filter or p.name.lower() == bot_filter)
            ]
            store = ArchiveStore(db_path, read_only=False) if bot_dirs else None
            try:
                for bdir in bot_dirs:
                    bot_name = bdir.name.lower()
                    bots_scanned.append(bot_name)
                    for fp in sorted(bdir.rglob("*")):
                        if not fp.is_file() or fp.name.startswith("."):
                            continue
                        ext = fp.suffix.lower()
                        if ext not in TEXT_EXTENSIONS and ext not in CONNECTOR_ARCHIVE_EXTENSIONS:
                            skipped += 1
                            continue
                        rel = fp.relative_to(bdir).as_posix()
                        files_scanned += 1
                        raw_bytes = fp.read_bytes()
                        if not raw_bytes.strip():
                            skipped += 1
                            continue
                        sha = hashlib.sha256(raw_bytes).hexdigest()
                        state_key = f"{bot_name}/{rel}"
                        prev = state.get(state_key)
                        if not force and isinstance(prev, dict) and prev.get("sha256") == sha:
                            skipped += 1
                            continue

                        # 1. ZIP 压缩包或多会话导出 JSON：直通 universal_connectors 标准引擎解析
                        if ext == ".zip" or (ext == ".json" and _is_multi_session_json(raw_bytes)):
                            ures = uconn.ingest_uploaded_file(
                                fp,
                                store=store,
                                bucket_override=bot_name,
                                prefix_override=f"ws_{bot_name}",
                                is_external_upload=False,
                            )
                            s_cnt = int(ures.get("sessions_imported") or 0)
                            if ures.get("ok") and s_cnt > 0:
                                state[state_key] = {
                                    "sha256": sha,
                                    "format": ures.get("detected_format", ext),
                                    "sessions_imported": s_cnt,
                                    "ingested_at": now_cst_str(),
                                }
                                ingested += s_cnt
                                details.append(
                                    {
                                        "bot": bot_name,
                                        "path": rel,
                                        "format": ures.get("detected_format", ext),
                                        "sessions_imported": s_cnt,
                                        "action": "connector_ingested",
                                    }
                                )
                                continue
                            if ext == ".zip":
                                skipped += 1
                                continue

                        # 2. 常规文本/表格/日志/MD/JSONL 文件（统一启用 PII/CVV 脱敏 + 导入完整性防截断校验）
                        raw_text = raw_bytes.decode("utf-8", errors="replace")
                        cleaned = pii_sanitizer.sanitize_text(raw_text, redact_pii=True, fix_homophone=False)
                        mtime_dt = dt.datetime.fromtimestamp(fp.stat().st_mtime, tz=_CST_TZ)
                        date_s, ts_full = _extract_date_and_time(rel, cleaned, mtime_dt)
                        title = _extract_title(rel, cleaned)
                        turns = _parse_file_turns(rel, cleaned, ts_full)
                        from plugins.memory_chain.data_sovereignty import validate_import_completeness
                        imp_chk = validate_import_completeness(cleaned, turns)
                        if not imp_chk.get("ok"):
                            details.append({"bot": bot_name, "path": rel, "action": "rejected_truncated", "warnings": imp_chk.get("warnings", [])})
                            skipped += 1
                            continue
                        summary = re.sub(r"\s+", " ", cleaned)[:180]
                        sid = "ws_" + hashlib.sha256(state_key.encode("utf-8")).hexdigest()[:16]
                        existed = store.conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (sid,)).fetchone() is not None
                        folder_tag = Path(rel).parent.as_posix()
                        tags = [folder_tag] if folder_tag and folder_tag != "." else []

                        store.upsert_session(
                            session_id=sid,
                            source_platform=bot_name,
                            source_bucket="workspace_ingest",
                            date_str=date_s,
                            title=title,
                            turn_count=len(turns),
                            summary=summary,
                            detail_preview=cleaned[:400],
                            paths=tags,
                            source_file=rel,
                        )
                        store.replace_session_messages(sid, turns)
                        state[state_key] = {
                            "sha256": sha,
                            "session_id": sid,
                            "date": date_s,
                            "ingested_at": now_cst_str(),
                        }
                        if existed:
                            updated += 1
                        else:
                            ingested += 1
                        details.append({"bot": bot_name, "path": rel, "session_id": sid, "date": date_s, "title": title, "action": "updated" if existed else "ingested"})
                if store is not None:
                    store.commit()
            finally:
                if store is not None:
                    store.close()
        _save_json(state_path, state)

    brief_info = rebuild_latest_brief(db_path, ops_dir, workspaces_dir)
    return {
        "ok": True,
        "bots_scanned": bots_scanned,
        "files_scanned": files_scanned,
        "ingested": ingested,
        "updated": updated,
        "skipped": skipped,
        "brief_date": brief_info["date"],
        "elapsed_sec": round(time.time() - t0, 2),
        "details": details[:40],
    }
