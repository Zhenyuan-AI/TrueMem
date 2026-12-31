#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Audit-Closure Governance & Trust Gates (plugins/org_proactive/audit_closure_gates.py).

Implements the remaining system-engineering closure gates under ORCA [R-000] (<=500 lines):
1. Stale `review` auto-reassignment (>24h untouched -> balanced active peer reviewer, G-4).
2. Cryptographically signed `owner_signed_release` tokens (HMAC-SHA256) for cross-window
   bot trust verification and one-time OAuth consent (P0-5 / G-7).
3. Canonical member-name case resolution against `member_meta.json` (P1-12).
4. Dynamic polling interval parsing (`polling_30m` / `polling_60m` / `polling_120m` / `on_demand`).
5. Request-scoped `window_tag` context variable for multi-window write provenance (P1-13).
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from plugins.org_proactive.governance_gates import select_balanced_peer_reviewer

_CST = timezone(timedelta(hours=8))
_RELEASES_FILE = "owner_signed_releases.json"
_SIGN_KEY_FILE = ".release_sign_key"
_WINDOW_TAG_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
_POLL_RE = re.compile(r"^polling_(\d+)(m|h)$", re.I)

WINDOW_TAG_VAR: contextvars.ContextVar[str] = contextvars.ContextVar("truemem_window_tag", default="")
_MEMBER_CASE_CACHE: dict[str, tuple[int, int, dict[str, str]]] = {}


def _now_cst() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _parse_ts(ts_str: str) -> float | None:
    s = str(ts_str or "").strip()
    if len(s) < 19:
        return None
    try:
        dt = datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=_CST)
        return dt.timestamp()
    except Exception:
        return None


def _atomic_write_json(path: Path, payload: Any, *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        with open(tmp, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        if private and os.name != "nt":
            os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def sanitize_window_tag(raw: Any) -> str:
    """Validate optional multi-window provenance tag (`X-TrueMem-Window-Tag`)."""
    val = str(raw or "").strip()
    return val if _WINDOW_TAG_RE.match(val) else ""


def current_window_tag() -> str:
    return sanitize_window_tag(WINDOW_TAG_VAR.get())


def parse_polling_interval_minutes(schedule_mode: Any) -> int:
    """Resolve schedule_mode into effective polling minutes (0 for on_demand)."""
    mode = str(schedule_mode or "").strip().lower()
    if mode in ("on_demand", "manual", "none", "off"):
        return 0
    m = _POLL_RE.match(mode)
    if m:
        val = int(m.group(1))
        return max(5, min(val * (60 if m.group(2).lower() == "h" else 1), 1440))
    return 30


def canonicalize_member_name(ops_dir: Path, raw_name: Any) -> str:
    """Resolve member handle case-insensitively to canonical `member_meta.json` key."""
    s = str(raw_name or "").strip()
    if not s:
        return ""
    low = s.lower()
    meta_p = Path(ops_dir) / "member_meta.json"
    key = str(meta_p)
    cmap: dict[str, str] = {}
    try:
        st = meta_p.stat()
        hit = _MEMBER_CASE_CACHE.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            cmap = hit[2]
        else:
            raw = json.loads(meta_p.read_text(encoding="utf-8"))
            members = raw.get("members", raw) if isinstance(raw, dict) else {}
            if isinstance(members, dict):
                cmap = {str(k).strip().lower(): str(k).strip() for k in members.keys() if str(k).strip()}
            _MEMBER_CASE_CACHE[key] = (st.st_mtime_ns, st.st_size, cmap)
    except Exception:
        return s
    return cmap.get(low, s)


def _get_or_create_sign_key(ops_dir: Path) -> bytes:
    kp = Path(ops_dir) / _SIGN_KEY_FILE
    if kp.is_file():
        raw = kp.read_text(encoding="utf-8").strip()
        if len(raw) >= 32:
            return raw.encode("utf-8")
    new_key = secrets.token_hex(32)
    kp.parent.mkdir(parents=True, exist_ok=True)
    kp.write_text(new_key + "\n", encoding="utf-8")
    if os.name != "nt":
        try:
            os.chmod(kp, 0o600)
        except OSError:
            pass
    return new_key.encode("utf-8")


def _sign_release_payload(key: bytes, rec: dict[str, Any]) -> str:
    msg = "|".join(
        str(rec.get(k) or "")
        for k in ("id", "scope", "ticket_id", "issued_by", "issued_epoch", "expires_epoch")
    ).encode("utf-8")
    return hmac.new(key, msg, hashlib.sha256).hexdigest()


def _load_releases(ops_dir: Path) -> list[dict[str, Any]]:
    fp = Path(ops_dir) / _RELEASES_FILE
    if not fp.is_file():
        return []
    try:
        raw = json.loads(fp.read_text(encoding="utf-8"))
        return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
    except Exception:
        return []


def issue_owner_signed_release(
    ops_dir: Path,
    *,
    scope: str,
    note: str = "",
    ticket_id: str = "",
    ttl_hours: float = 24.0,
    issued_by: str = "boss",
    one_time: bool = False,
) -> dict[str, Any]:
    """Mint a cryptographically signed owner release record for cross-window bot trust or one-time OAuth approval."""
    sc = str(scope or "").strip()[:64]
    if not sc:
        raise ValueError("scope is required")
    now_ep = int(time.time())
    ttl_sec = int(max(60.0, min(float(ttl_hours), 720.0) * 3600.0))
    exp_ep = now_ep + ttl_sec
    rid = f"rel_{secrets.token_hex(8)}"
    secret_code = f"tmrel_{secrets.token_urlsafe(18)}"
    code_hash = hashlib.sha256(secret_code.encode("utf-8")).hexdigest()
    rec: dict[str, Any] = {
        "id": rid,
        "scope": sc,
        "ticket_id": str(ticket_id or "").strip().upper()[:32],
        "note": str(note or "").strip()[:300],
        "issued_by": str(issued_by or "boss").strip()[:32],
        "issued_at": _now_cst(),
        "issued_epoch": now_ep,
        "expires_at": datetime.fromtimestamp(exp_ep, _CST).strftime("%Y-%m-%d %H:%M:%S +08:00"),
        "expires_epoch": exp_ep,
        "one_time": bool(one_time),
        "consumed": False,
        "revoked": False,
        "code_sha256": code_hash,
    }
    key = _get_or_create_sign_key(ops_dir)
    rec["hmac_sha256"] = _sign_release_payload(key, rec)
    items = [r for r in _load_releases(ops_dir) if int(r.get("expires_epoch") or 0) > now_ep and not r.get("revoked")]
    items.append(rec)
    _atomic_write_json(Path(ops_dir) / _RELEASES_FILE, items[-100:], private=True)
    return {
        "ok": True,
        "release_id": rid,
        "approval_code": secret_code,
        "scope": sc,
        "ticket_id": rec["ticket_id"],
        "expires_at": rec["expires_at"],
        "one_time": rec["one_time"],
        "hmac_sha256": rec["hmac_sha256"],
    }


def verify_owner_signed_release(
    ops_dir: Path,
    token_or_id: str,
    *,
    expected_scope: str = "",
    consume: bool = False,
) -> dict[str, Any]:
    """Verify an `owner_signed_release` by approval_code (`tmrel_*`) or release_id (`rel_*`)."""
    cand = str(token_or_id or "").strip()
    if not cand:
        return {"valid": False, "reason": "empty_token"}
    now_ep = int(time.time())
    key = _get_or_create_sign_key(ops_dir)
    items = _load_releases(ops_dir)
    cand_hash = hashlib.sha256(cand.encode("utf-8")).hexdigest()
    matched_idx = -1
    for idx, rec in enumerate(items):
        if hmac.compare_digest(str(rec.get("code_sha256") or ""), cand_hash) or hmac.compare_digest(str(rec.get("id") or ""), cand):
            matched_idx = idx
            break
    if matched_idx < 0:
        return {"valid": False, "reason": "not_found"}
    rec = items[matched_idx]
    if rec.get("revoked"):
        return {"valid": False, "reason": "revoked"}
    if rec.get("consumed"):
        return {"valid": False, "reason": "already_consumed"}
    if int(rec.get("expires_epoch") or 0) <= now_ep:
        return {"valid": False, "reason": "expired"}
    if expected_scope and str(rec.get("scope") or "") != expected_scope:
        return {"valid": False, "reason": "scope_mismatch"}
    expected_sig = _sign_release_payload(key, rec)
    if not hmac.compare_digest(str(rec.get("hmac_sha256") or ""), expected_sig):
        return {"valid": False, "reason": "signature_invalid"}
    if consume or rec.get("one_time"):
        rec["consumed"] = True
        rec["consumed_at"] = _now_cst()
        _atomic_write_json(Path(ops_dir) / _RELEASES_FILE, items, private=True)
    return {
        "valid": True,
        "release_id": rec["id"],
        "scope": rec["scope"],
        "ticket_id": rec.get("ticket_id", ""),
        "note": rec.get("note", ""),
        "issued_by": rec.get("issued_by", "boss"),
        "issued_at": rec.get("issued_at", ""),
        "expires_at": rec.get("expires_at", ""),
    }


def list_active_owner_releases(ops_dir: Path, *, limit: int = 10) -> list[dict[str, Any]]:
    """Return non-secret summary of active signed owner clearances visible to bots."""
    now_ep = int(time.time())
    key = _get_or_create_sign_key(ops_dir)
    out: list[dict[str, Any]] = []
    for rec in _load_releases(ops_dir):
        if rec.get("revoked") or rec.get("consumed") or rec.get("one_time"):
            continue
        if int(rec.get("expires_epoch") or 0) <= now_ep:
            continue
        if not hmac.compare_digest(str(rec.get("hmac_sha256") or ""), _sign_release_payload(key, rec)):
            continue
        out.append(
            {
                "release_id": rec["id"],
                "scope": rec["scope"],
                "ticket_id": rec.get("ticket_id", ""),
                "note": rec.get("note", ""),
                "issued_by": rec.get("issued_by", "boss"),
                "issued_at": rec.get("issued_at", ""),
                "expires_at": rec.get("expires_at", ""),
                "verified": True,
            }
        )
    return out[-max(1, min(limit, 30)) :]


def auto_reassign_stale_reviews(
    ops_dir: Path,
    *,
    stale_hours: float = 24.0,
    now_ts: float | None = None,
) -> list[dict[str, Any]]:
    """Reassign `review` tickets untouched for >`stale_hours` to the least-loaded active peer reviewer."""
    tp = Path(ops_dir) / "tickets.json"
    if not tp.is_file():
        return []
    try:
        raw = json.loads(tp.read_text(encoding="utf-8"))
        tickets = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
    except Exception:
        return []
    cur_ts = time.time() if now_ts is None else float(now_ts)
    cutoff_sec = max(3600.0, float(stale_hours) * 3600.0)
    reassigned: list[dict[str, Any]] = []
    for tk in tickets:
        if str(tk.get("state") or "").strip().lower() != "review":
            continue
        upd_ts = _parse_ts(str(tk.get("updated_at") or tk.get("created_at") or ""))
        if upd_ts is None or (cur_ts - upd_ts) < cutoff_sec:
            continue
        owner = str(tk.get("to") or "").strip()
        old_rev = str(tk.get("reviewer") or "").strip()
        # Exclude both author and current stale reviewer by passing a synthetic exclusion list via filtered tickets
        exclude_set = {x.lower() for x in (owner, old_rev) if x}
        alt_rev = _pick_alternate_reviewer(ops_dir, exclude_set, tickets)
        if not alt_rev or alt_rev.lower() == old_rev.lower():
            continue
        now_s = _now_cst()
        tk["reviewer"] = alt_rev
        tk["updated_at"] = now_s
        hist = tk.setdefault("history", [])
        if isinstance(hist, list):
            hist.append(
                {
                    "ts": now_s,
                    "by": "system_watchdog",
                    "state": "review",
                    "note": f"超 {int(stale_hours)}h 未审自动转派：{old_rev or '无'} -> {alt_rev}",
                }
            )
        reassigned.append({"id": tk.get("id"), "old_reviewer": old_rev, "new_reviewer": alt_rev})
    if reassigned:
        _atomic_write_json(tp, tickets)
    return reassigned


def _pick_alternate_reviewer(ops_dir: Path, exclude_low: set[str], tickets: list[dict[str, Any]]) -> str:
    # Delegate to select_balanced_peer_reviewer first; if it collides with stale reviewer, scan active pool directly
    first = select_balanced_peer_reviewer(ops_dir, next(iter(exclude_low), ""), tickets)
    if first and first.lower() not in exclude_low:
        return first
    ops = Path(ops_dir)
    try:
        toks = json.loads((ops / "agent_tokens.json").read_text(encoding="utf-8"))
        hbs = json.loads((ops / "heartbeats.json").read_text(encoding="utf-8")) if (ops / "heartbeats.json").is_file() else {}
    except Exception:
        return ""
    if not isinstance(toks, dict):
        return ""
    load_map: dict[str, int] = {}
    for tk in tickets:
        if str(tk.get("state") or "").lower() == "review":
            r = str(tk.get("reviewer") or "").strip().lower()
            if r:
                load_map[r] = load_map.get(r, 0) + 1
    now_t = time.time()
    cands: list[tuple[int, str]] = []
    for ag in toks.keys():
        al = str(ag).strip().lower()
        if not al or al in exclude_low or al in ("boss", "master", "antigravity", "system", "owner"):
            continue
        hb_rec = hbs.get(ag) or hbs.get(al) or {}
        ts_val = _parse_ts(str(hb_rec.get("last_checkin") or hb_rec.get("ts") or "")) if isinstance(hb_rec, dict) else None
        if ts_val is not None and (now_t - ts_val) <= 86400.0:
            cands.append((load_map.get(al, 0), str(ag)))
    cands.sort(key=lambda x: (x[0], x[1]))
    return cands[0][1] if cands else ""


def _domain_affinity_score(title: str, meta_entry: dict[str, Any]) -> int:
    """Score capability/department affinity between a review ticket and a candidate reviewer."""
    blob = f"{title or ''}".lower()
    caps = " ".join(str(x).lower() for x in (meta_entry.get("capabilities") or []))
    dept = str(meta_entry.get("department") or "").lower()
    role = str(meta_entry.get("role") or "").lower()
    profile = f"{caps} {dept} {role}"
    score = 0
    for kws, prof_kws in (
        (("安全", "脱敏", "鉴权", "oauth", "waf", "cvv", "ssl", "越权", "security"), ("security", "安全", "免疫", "permission")),
        (("ui", "手机", "390", "前端", "弹窗", "主题", "css", "按钮", "mobile"), ("ui", "mobile", "browser", "视觉", "界面")),
        (("镜像", "发版", "公开仓", "license", "readme", "release"), ("version", "release", "发版", "镜像", "ux")),
        (("热规则", "做梦", "五行", "记忆", "主权", "存储", "sqlite"), ("memory", "记忆", "存储", "审计", "规则")),
    ):
        if any(k in blob for k in kws) and any(pk in profile for pk in prof_kws):
            score += 2
    return score


def rebalance_overloaded_reviews(
    ops_dir: Path,
    *,
    max_per_reviewer: int = 3,
    online_window_hours: float = 24.0,
    now_ts: float | None = None,
) -> list[dict[str, Any]]:
    """S1 Built-in Watermark Rebalancer: redistribute excess `review` tickets (>max_per_reviewer)
    across online, low-load independent peers (`peer != to`) with capability affinity matching.
    """
    ops = Path(ops_dir)
    tp = ops / "tickets.json"
    if not tp.is_file():
        return []
    try:
        tickets = [x for x in json.loads(tp.read_text(encoding="utf-8")) if isinstance(x, dict)]
        toks = json.loads((ops / "agent_tokens.json").read_text(encoding="utf-8")) if (ops / "agent_tokens.json").is_file() else {}
        hbs = json.loads((ops / "heartbeats.json").read_text(encoding="utf-8")) if (ops / "heartbeats.json").is_file() else {}
        mm_raw = json.loads((ops / "member_meta.json").read_text(encoding="utf-8")) if (ops / "member_meta.json").is_file() else {}
        alumni_raw = json.loads((ops / "alumni_archive.json").read_text(encoding="utf-8")) if (ops / "alumni_archive.json").is_file() else {}
    except Exception:
        return []
    if not isinstance(toks, dict):
        return []
    members_meta = mm_raw.get("members", mm_raw) if isinstance(mm_raw, dict) else {}
    alumni_keys: set[str] = set()
    if isinstance(alumni_raw, dict):
        al_items = alumni_raw.get("alumni") or alumni_raw.get("members") or []
        if isinstance(al_items, list):
            alumni_keys = {str(x.get("agent") or x.get("handle") or "").strip().lower() for x in al_items if isinstance(x, dict)}
        elif isinstance(al_items, dict):
            alumni_keys = {str(k).strip().lower() for k in al_items.keys()}

    cur_ts = time.time() if now_ts is None else float(now_ts)
    max_age_sec = max(3600.0, float(online_window_hours) * 3600.0)
    cap = max(1, int(max_per_reviewer))

    # Build online eligible reviewer pool
    online_pool: list[str] = []
    for ag in toks.keys():
        al = str(ag).strip().lower()
        if not al or al in alumni_keys or al in ("boss", "master", "antigravity", "system", "owner"):
            continue
        m_cfg = members_meta.get(ag) or members_meta.get(al) or {}
        if isinstance(m_cfg, dict) and str(m_cfg.get("schedule_mode") or "").lower() == "on_demand":
            continue
        hb_rec = hbs.get(ag) or hbs.get(al) or {}
        ts_val = _parse_ts(str(hb_rec.get("last_checkin") or hb_rec.get("ts") or "")) if isinstance(hb_rec, dict) else None
        if ts_val is not None and (cur_ts - ts_val) <= max_age_sec:
            online_pool.append(str(ag))
    if len(online_pool) < 2:
        return []

    by_rev: dict[str, list[dict[str, Any]]] = {}
    for tk in tickets:
        if str(tk.get("state") or "").strip().lower() == "review":
            r = str(tk.get("reviewer") or "").strip()
            if r:
                by_rev.setdefault(r, []).append(tk)

    load: dict[str, int] = {ag: len(by_rev.get(ag, [])) for ag in online_pool}
    moved: list[dict[str, Any]] = []
    now_s = _now_cst()

    for old_rev, rev_tickets in sorted(by_rev.items(), key=lambda kv: -len(kv[1])):
        if len(rev_tickets) <= cap:
            continue
        # Move oldest tickets first until reviewer drops to cap
        ordered = sorted(rev_tickets, key=lambda x: str(x.get("updated_at") or x.get("created_at") or ""))
        excess = len(ordered) - cap
        for tk in ordered:
            if excess <= 0:
                break
            to_low = str(tk.get("to") or "").strip().lower()
            title_s = str(tk.get("title") or "")
            cands: list[tuple[int, int, str]] = []
            for peer in online_pool:
                pl = peer.lower()
                if pl == old_rev.lower() or pl == to_low:
                    continue
                if load.get(peer, 0) >= cap:
                    continue
                m_cfg = members_meta.get(peer) or members_meta.get(pl) or {}
                aff = _domain_affinity_score(title_s, m_cfg if isinstance(m_cfg, dict) else {})
                cands.append((load.get(peer, 0), -aff, peer))
            if not cands:
                break
            cands.sort()
            chosen = cands[0][2]
            tk["reviewer"] = chosen
            tk["updated_at"] = now_s
            hist = tk.setdefault("history", [])
            if isinstance(hist, list):
                hist.append(
                    {
                        "ts": now_s,
                        "by": "system_rebalancer",
                        "state": "review",
                        "note": f"待审水位超限(>{cap})系统自动均衡分流：{old_rev} -> {chosen}",
                    }
                )
            load[old_rev] = max(0, load.get(old_rev, len(rev_tickets)) - 1)
            load[chosen] = load.get(chosen, 0) + 1
            excess -= 1
            moved.append({"id": tk.get("id"), "old_reviewer": old_rev, "new_reviewer": chosen})

    if moved:
        _atomic_write_json(tp, tickets)
    return moved
