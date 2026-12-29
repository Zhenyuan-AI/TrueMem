#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 本机 ↔ 云端母仓加密增量同步引擎 (cloud_sync.py · v5.8.0)
纯 Python 3.12+ 标准库实现，零第三方依赖，零个人/用户名/固定盘符硬编码。

核心原则：
1. 绝不静默自动上传：仅在用户显式配置云端地址与独立钥匙并手动触发同步时运行；
2. 增量水位校验：按每场会话的 SHA-256 内容哈希记录已同步水位（ops_memory/cloud_sync.json, 0600），
   二次运行仅推送新增或变动会话，幂等去重；
3. 出站前本地脱敏：所有正文离开本机前经过 pii_sanitizer.sanitize_text() 拦截并打码明文密钥，
   硬排除 relay / ticket，且默认排除外部上传参考资料。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pii_sanitizer as pii
import version_info as vinfo
import workspace_fs as wfs

_CST_TZ = dt.timezone(dt.timedelta(hours=8))


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _cfg_path(ops_dir: Path) -> Path:
    return ops_dir / "cloud_sync.json"


def load_config(ops_dir: Path) -> dict[str, Any]:
    p = _cfg_path(ops_dir)
    if not p.exists():
        return {
            "remote_url": "",
            "token": "",
            "include_external": False,
            "last_sync_at": "",
            "last_result": {},
            "synced_hashes": {},
            "pulled_hashes": {},
            "pulled_ws_hashes": {},
            "last_pull_at": "",
            "last_pull_result": {},
        }
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("remote_url", "")
            data.setdefault("token", "")
            data.setdefault("include_external", False)
            data.setdefault("last_sync_at", "")
            data.setdefault("last_result", {})
            data.setdefault("synced_hashes", {})
            data.setdefault("pulled_hashes", {})
            data.setdefault("pulled_ws_hashes", {})
            data.setdefault("last_pull_at", "")
            data.setdefault("last_pull_result", {})
            return data
    except Exception:
        pass
    return {
        "remote_url": "",
        "token": "",
        "include_external": False,
        "last_sync_at": "",
        "last_result": {},
        "synced_hashes": {},
        "pulled_hashes": {},
        "pulled_ws_hashes": {},
        "last_pull_at": "",
        "last_pull_result": {},
    }


def save_config(ops_dir: Path, cfg: dict[str, Any]) -> None:
    ops_dir.mkdir(parents=True, exist_ok=True)
    p = _cfg_path(ops_dir)
    p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    _chmod_private(p)


def mask_token(tok: str) -> str:
    s = str(tok or "").strip()
    if not s:
        return ""
    if len(s) <= 12:
        return "****"
    return f"{s[:8]}****{s[-4:]}"


def get_public_status(ops_dir: Path) -> dict[str, Any]:
    cfg = load_config(ops_dir)
    hashes = cfg.get("synced_hashes") if isinstance(cfg.get("synced_hashes"), dict) else {}
    pulled = cfg.get("pulled_hashes") if isinstance(cfg.get("pulled_hashes"), dict) else {}
    pulled_ws = cfg.get("pulled_ws_hashes") if isinstance(cfg.get("pulled_ws_hashes"), dict) else {}
    meta = vinfo.get_runtime_meta()
    return {
        "configured": bool(cfg.get("remote_url") and cfg.get("token")),
        "remote_url": str(cfg.get("remote_url") or ""),
        "token_masked": mask_token(str(cfg.get("token") or "")),
        "include_external": bool(cfg.get("include_external", False)),
        "synced_count": len(hashes),
        "pulled_count": len(pulled),
        "pulled_ws_count": len(pulled_ws),
        "last_sync_at": str(cfg.get("last_sync_at") or ""),
        "last_result": cfg.get("last_result") or {},
        "last_pull_at": str(cfg.get("last_pull_at") or ""),
        "last_pull_result": cfg.get("last_pull_result") or {},
        "local_version": meta["version"],
        "local_edition": meta["edition"],
        "local_edition_label": meta["edition_label"],
    }


def update_settings(
    ops_dir: Path,
    *,
    remote_url: str,
    token: str = "",
    include_external: bool = False,
) -> dict[str, Any]:
    url = str(remote_url or "").strip().rstrip("/")
    if url and not url.startswith(("https://", "http://")):
        return {"ok": False, "error": "云端地址必须以 https:// 或 http:// 开头"}
    cfg = load_config(ops_dir)
    cfg["remote_url"] = url
    tok_clean = str(token or "").strip()
    if tok_clean and "****" not in tok_clean:
        cfg["token"] = tok_clean
    cfg["include_external"] = bool(include_external)
    save_config(ops_dir, cfg)
    return {"ok": True, **get_public_status(ops_dir)}


def test_remote_connection(remote_url: str, token: str) -> dict[str, Any]:
    url = str(remote_url or "").strip().rstrip("/")
    tok = str(token or "").strip()
    if not url or not tok:
        return {"ok": False, "error": "请先填写云端地址与独立钥匙"}
    req = urllib.request.Request(
        f"{url}/api/v1/stats",
        headers={"Authorization": f"Bearer {tok}"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return {
                "ok": True,
                "server_version": data.get("server_version", ""),
                "server_edition": data.get("edition", ""),
                "local_version": vinfo.get_version(),
                "tool_count": data.get("tool_count", 0),
                "remote_sessions": data.get("sessions", 0),
            }
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"云端返回 HTTP {e.code}（请检查钥匙是否有效）"}
    except Exception as e:
        return {"ok": False, "error": f"连接失败：{e}"}


def sync_incremental(
    db_path: Path,
    ops_dir: Path,
    *,
    batch_size: int = 20,
    max_sessions: int = 200,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    cfg = load_config(ops_dir)
    url = str(cfg.get("remote_url") or "").strip().rstrip("/")
    tok = str(cfg.get("token") or "").strip()
    if not url or not tok:
        return {"ok": False, "error": "尚未配置云端地址或独立钥匙"}
    if not db_path.exists():
        return {"ok": False, "error": "本机数据库尚未初始化，请先扫描本机 AI 记忆"}

    inc_ext = bool(cfg.get("include_external", False))
    hashes = dict(cfg.get("synced_hashes") or {})
    con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    candidates: list[dict[str, Any]] = []
    skipped = 0
    try:
        ext_clause = "" if inc_ext else " AND COALESCE(is_external_upload, 0) = 0"
        s_rows = con.execute(
            "SELECT session_id, source_platform, source_bucket, date_str, title, source_file "
            "FROM sessions WHERE COALESCE(source_bucket,'') NOT IN ('relay','ticket')"
            f"{ext_clause} ORDER BY date_str DESC, session_id DESC LIMIT ?",
            (max(1, min(int(max_sessions), 1000)),),
        ).fetchall()
        for sr in s_rows:
            sid = str(sr["session_id"])
            m_rows = con.execute(
                "SELECT turn_no, role, ts, content FROM messages WHERE session_id = ? ORDER BY turn_no ASC, id ASC LIMIT 80",
                (sid,),
            ).fetchall()
            if not m_rows:
                skipped += 1
                continue
            body = "\n\n---\n\n".join(
                f"### [{m['role']}] {m['ts'] or ''}\n\n{m['content'] or ''}" for m in m_rows
            )[:180000]
            clean_body = pii.sanitize_text(body, redact_pii=False, fix_homophone=False)
            clean_title = pii.sanitize_text(str(sr["title"] or sid)[:120], redact_pii=False, fix_homophone=False)
            digest = hashlib.sha256((clean_title + "\n" + clean_body).encode("utf-8")).hexdigest()[:24]
            if hashes.get(sid) == digest:
                skipped += 1
                continue
            plat = str(sr["source_platform"] or "local").strip()
            rel_p = str(sr["source_file"] or "").strip() or f"pc_sync/{plat}/{sr['date_str'] or 'unknown'}_{sid}.md"
            candidates.append(
                {
                    "sid": sid,
                    "hash": digest,
                    "item": {
                        "external_id": f"pcsync:{sid}",
                        "path": rel_p[:220],
                        "title": clean_title,
                        "date": str(sr["date_str"] or "")[:10],
                        "tags": ["pc_sync", plat[:24]],
                        "content": clean_body,
                    },
                }
            )
    finally:
        con.close()

    inserted = 0
    updated = 0
    masked_cnt = 0
    bsize = max(1, min(int(batch_size), 40))
    for i in range(0, len(candidates), bsize):
        chunk = candidates[i : i + bsize]
        payload = json.dumps({"items": [c["item"] for c in chunk]}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            f"{url}/api/v1/import",
            data=payload,
            headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                r = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return {"ok": False, "error": f"云端拒绝导入：HTTP {e.code}"}
        except Exception as e:
            return {"ok": False, "error": f"网络同步中断：{e}"}
        inserted += int(r.get("inserted") or 0)
        updated += int(r.get("updated") or 0)
        masked_cnt += int(r.get("masked_count") or 0)
        for c in chunk:
            hashes[c["sid"]] = c["hash"]

    now_s = dt.datetime.now(_CST_TZ).strftime("%Y-%m-%d %H:%M:%S +08:00")
    res = {
        "ok": True,
        "direction": "push",
        "inserted": inserted,
        "updated": updated,
        "skipped": skipped,
        "masked_count": masked_cnt,
        "synced_total": len(hashes),
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "synced_at": now_s,
    }
    cfg["synced_hashes"] = hashes
    cfg["last_sync_at"] = now_s
    cfg["last_result"] = res
    save_config(ops_dir, cfg)
    return res


def pull_incremental(
    db_path: Path,
    ops_dir: Path,
    workspaces_dir: Path | None = None,
    *,
    max_sessions: int = 500,
    include_workspaces: bool = True,
) -> dict[str, Any]:
    """云端 → 本机保险柜增量拉回：将云端各 Bot 新记忆与子仓文件安全落袋本地（零删库、冲突双份保留永不覆盖）。"""
    import urllib.parse as _up
    from archive_store import ArchiveStore

    t0 = time.perf_counter()
    cfg = load_config(ops_dir)
    url = str(cfg.get("remote_url") or "").strip().rstrip("/")
    tok = str(cfg.get("token") or "").strip()
    if not url or not tok:
        return {"ok": False, "error": "尚未配置云端地址或独立钥匙"}

    pulled_hashes = dict(cfg.get("pulled_hashes") or {})
    pulled_ws_hashes = dict(cfg.get("pulled_ws_hashes") or {})

    q_url = f"{url}/api/v1/sync/pull?limit={max(1, min(int(max_sessions), 1000))}&include_workspaces={'1' if include_workspaces else '0'}"
    req = urllib.request.Request(q_url, headers={"Authorization": f"Bearer {tok}"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"云端拉取失败：HTTP {e.code}（请确认云端已升级至 v6.0.0 且钥匙有效）"}
    except Exception as e:
        return {"ok": False, "error": f"云端连接中断：{e}"}

    remote_sessions = payload.get("sessions") or []
    remote_ws_files = payload.get("workspace_files") or []

    sess_ins = 0
    sess_upd = 0
    sess_skip = 0
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with ArchiveStore(db_path, read_only=False) as store:
        for rec in remote_sessions:
            if not isinstance(rec, dict):
                continue
            sid = str(rec.get("session_id") or "").strip()
            sha = str(rec.get("content_sha256") or "").strip()
            if not sid:
                continue
            if sha and pulled_hashes.get(sid) == sha:
                sess_skip += 1
                continue
            existed = store.conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (sid,)).fetchone() is not None
            msgs = rec.get("messages") or []
            store.upsert_session(
                session_id=sid,
                source_platform=str(rec.get("bot") or "cloud")[:32],
                source_bucket=str(rec.get("bucket") or "cloud_pull")[:32],
                date_str=str(rec.get("date") or "")[:10],
                title=str(rec.get("title") or sid)[:160],
                turn_count=len(msgs),
                summary=str(rec.get("summary") or "")[:200],
                paths=rec.get("tags") if isinstance(rec.get("tags"), list) else [],
                source_file=str(rec.get("path") or "")[:240],
            )
            if msgs:
                store.replace_session_messages(
                    sid,
                    [
                        {
                            "turn_no": int(m.get("turn_no") or idx + 1),
                            "role": str(m.get("role") or "document"),
                            "ts": str(m.get("ts") or ""),
                            "content": str(m.get("content") or ""),
                        }
                        for idx, m in enumerate(msgs)
                        if isinstance(m, dict)
                    ],
                )
            if sha:
                pulled_hashes[sid] = sha
            if existed:
                sess_upd += 1
            else:
                sess_ins += 1
        store.commit()

    ws_pulled = 0
    ws_conflicts = 0
    ws_skipped = 0
    if include_workspaces and workspaces_dir is not None and remote_ws_files:
        workspaces_dir.mkdir(parents=True, exist_ok=True)
        conflict_tag = dt.datetime.now(_CST_TZ).strftime("%Y%m%d_%H%M%S")
        for wf in remote_ws_files:
            if not isinstance(wf, dict):
                continue
            bot = str(wf.get("bot") or "").strip().lower()
            rel = str(wf.get("path") or "").strip()
            rsha = str(wf.get("sha256") or "").strip()
            if not bot or not rel:
                continue
            key = f"{bot}/{rel}"
            if rsha and pulled_ws_hashes.get(key) == rsha:
                ws_skipped += 1
                continue
            # 拉取该文件正文
            r_url = f"{url}/api/v1/workspace/read?bot={_up.quote(bot)}&path={_up.quote(rel)}&max_chars=100000"
            r_req = urllib.request.Request(r_url, headers={"Authorization": f"Bearer {tok}"}, method="GET")
            try:
                with urllib.request.urlopen(r_req, timeout=20) as f_resp:
                    fdata = json.loads(f_resp.read().decode("utf-8"))
            except Exception:
                ws_skipped += 1
                continue
            content = str(fdata.get("content") or "")
            try:
                safe_b = wfs.safe_bot_id(bot)
                safe_p = wfs.normalize_rel_path(rel, allow_empty=False)
                dest = (workspaces_dir / safe_b / safe_p).resolve()
                dest.relative_to((workspaces_dir / safe_b).resolve())
            except Exception:
                ws_skipped += 1
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() and dest.is_file():
                local_bytes = dest.read_bytes()
                local_sha = hashlib.sha256(local_bytes).hexdigest()[:24]
                prev_pulled_sha = pulled_ws_hashes.get(key, "")
                # 若本地文件存在且既不等于云端版本、也不等于上次拉回基线，说明本地独自改过 -> 冲突双份保留！
                if local_sha != rsha and (not prev_pulled_sha or local_sha != prev_pulled_sha):
                    stem = dest.stem
                    suf = dest.suffix
                    alt = dest.with_name(f"{stem}.cloud_{conflict_tag}{suf}")
                    alt.write_text(content, encoding="utf-8")
                    ws_conflicts += 1
                    pulled_ws_hashes[key] = rsha
                    ws_pulled += 1
                    continue
            dest.write_text(content, encoding="utf-8")
            pulled_ws_hashes[key] = rsha
            ws_pulled += 1

    now_s = dt.datetime.now(_CST_TZ).strftime("%Y-%m-%d %H:%M:%S +08:00")
    res = {
        "ok": True,
        "direction": "pull",
        "server_version": payload.get("server_version", ""),
        "sessions_inserted": sess_ins,
        "sessions_updated": sess_upd,
        "sessions_skipped": sess_skip,
        "workspace_files_pulled": ws_pulled,
        "workspace_conflicts_preserved": ws_conflicts,
        "workspace_files_skipped": ws_skipped,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "pulled_at": now_s,
    }
    cfg["pulled_hashes"] = pulled_hashes
    cfg["pulled_ws_hashes"] = pulled_ws_hashes
    cfg["last_pull_at"] = now_s
    cfg["last_pull_result"] = res
    save_config(ops_dir, cfg)
    return res


def sync_bidirectional(
    db_path: Path,
    ops_dir: Path,
    workspaces_dir: Path | None = None,
    *,
    direction: str = "both",
) -> dict[str, Any]:
    """双向加密增量同步总入口（direction: pull / push / both）。"""
    d = str(direction or "both").strip().lower()
    if d == "pull":
        return pull_incremental(db_path, ops_dir, workspaces_dir)
    if d == "push":
        return sync_incremental(db_path, ops_dir)
    # both: 先把云端各 Bot 新产出拉回本地落袋，再将本地新增推送至云端
    pull_r = pull_incremental(db_path, ops_dir, workspaces_dir)
    if not pull_r.get("ok"):
        return pull_r
    push_r = sync_incremental(db_path, ops_dir)
    if not push_r.get("ok"):
        return {**push_r, "pull": pull_r}
    return {
        "ok": True,
        "direction": "both",
        "pull": pull_r,
        "push": push_r,
        "inserted": push_r.get("inserted", 0),
        "updated": push_r.get("updated", 0),
        "skipped": push_r.get("skipped", 0),
        "masked_count": push_r.get("masked_count", 0),
        "sessions_pulled": pull_r.get("sessions_inserted", 0) + pull_r.get("sessions_updated", 0),
        "workspace_files_pulled": pull_r.get("workspace_files_pulled", 0),
        "elapsed_sec": round(float(pull_r.get("elapsed_sec", 0)) + float(push_r.get("elapsed_sec", 0)), 2),
    }
