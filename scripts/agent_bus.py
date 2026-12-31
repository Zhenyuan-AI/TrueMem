#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem Bus Protocol (TBP v1) + RAM-Only Burn-After-Reading Secret Drop Engine.

Design goals (Zero third-party dependencies, 100% stdlib):
1. Bot-to-Bot & Human-to-Bot group collaboration trigger bus:
   - Structured signed envelopes (proto="truemem.bus.v1") to prevent prompt-injection false positives.
   - Anti-loop circuit breaker: hop <= max_hops (default 3, hard cap 5), reply/notify never auto-cascade,
     same-thread flood guard, automatic escalation to boss when circuit breaks.
   - 4-state receipt lifecycle: queued -> delivered -> acked -> replied | expired | circuit_broken.
   - Multi-level wake-up:
     * L1 Push: async HMAC-SHA256 signed outbound Webhook (for Bots with webhook_url) + live SSE broker.
     * L2 Pull: ultra-light cursor poll (bus_poll) + auto-injected into archive_get_my_work.
   - Federation-ready envelope fields (origin_vault, target_vault, room_id) for future cross-user rooms.
2. RAM-Only Secret Drop (burn-after-reading cross-device transfer):
   - NEVER written to disk or SQLite; NEVER masked; 6-digit pickup code + pure-Python offline QR SVG.
   - Strict TTL (default 10m), max reads (default 1-3), IP brute-force rate limit, instant burn button.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import os
import queue
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import provenance_auth as pauth
import ticket_safety_linter as tlint
import workspace_fs as wfs

TZ_CST = dt.timezone(dt.timedelta(hours=8))

PROTO_VERSION = "truemem.bus.v1"
VALID_INTENTS = {"request", "handoff", "reply", "notify", "escalate"}
WAKE_INTENTS = {"request", "handoff", "escalate"}
VALID_ACK_STATES = {"delivered", "acked", "replied", "expired"}

_BUS_LOCK = threading.RLock()
_SSE_LOCK = threading.Lock()
_SSE_SUBSCRIBERS: list[tuple[str, "queue.Queue[dict[str, Any]]"]] = []

# RAM-only Secret Drop store (NEVER persisted to SQLite or disk!)
_DROP_LOCK = threading.Lock()
_DROP_STORE: dict[str, dict[str, Any]] = {}
_DROP_FAILS: dict[str, list[float]] = {}


def _now_cst() -> str:
    return dt.datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _norm_agent(name: str) -> str:
    return str(name or "").strip().lower()


def _load_bus_secret(ops_dir: Path) -> bytes:
    """Derive stable per-vault HMAC signing key without modifying existing token files."""
    p = ops_dir / ".bus_signing_key"
    try:
        if p.exists():
            raw = p.read_text(encoding="utf-8").strip()
            if len(raw) >= 32:
                return raw.encode("utf-8")
    except Exception:
        pass
    ops_dir.mkdir(parents=True, exist_ok=True)
    key = secrets.token_hex(32)
    try:
        p.write_text(key, encoding="utf-8")
        try:
            os.chmod(p, 0o600)
        except Exception:
            pass
    except Exception:
        pass
    return key.encode("utf-8")


def sign_envelope(ops_dir: Path, envelope: dict[str, Any]) -> str:
    """Compute deterministic HMAC-SHA256 signature over core envelope fields."""
    key = _load_bus_secret(ops_dir)
    canonical = json.dumps(
        {
            "proto": envelope.get("proto"),
            "event_id": envelope.get("event_id"),
            "thread_id": envelope.get("thread_id"),
            "from": envelope.get("from"),
            "to": envelope.get("to"),
            "intent": envelope.get("intent"),
            "hop": envelope.get("hop"),
            "payload": envelope.get("payload"),
            "created_at": envelope.get("created_at"),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "hmac-sha256:" + hmac.new(key, canonical, hashlib.sha256).hexdigest()[:32]


def verify_envelope_signature(ops_dir: Path, envelope: dict[str, Any]) -> bool:
    expected = sign_envelope(ops_dir, envelope)
    got = str(envelope.get("server_sig") or "")
    return hmac.compare_digest(expected, got)


def _bus_path(ops_dir: Path) -> Path:
    return ops_dir / "agent_bus_events.json"


_BUS_MEM_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}


def _load_bus_store(ops_dir: Path) -> dict[str, Any]:
    p = _bus_path(ops_dir)
    key = str(p)
    if p.exists():
        try:
            st = p.stat()
            hit = _BUS_MEM_CACHE.get(key)
            if hit is not None and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
                return {"seq": hit[2]["seq"], "events": list(hit[2]["events"])}
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("events"), list):
                _BUS_MEM_CACHE[key] = (st.st_mtime_ns, st.st_size, {"seq": data.get("seq", 0), "events": list(data["events"])})
                return data
        except Exception:
            pass
    return {"seq": 0, "events": []}


def _save_bus_store(ops_dir: Path, data: dict[str, Any]) -> None:
    ops_dir.mkdir(parents=True, exist_ok=True)
    # Keep latest 600 events to stay lean & fast
    events = data.get("events") or []
    if len(events) > 600:
        data["events"] = events[-600:]
    p = _bus_path(ops_dir)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    _BUS_MEM_CACHE.pop(str(p), None)


# ==================== Live SSE Event Broker ====================

def subscribe_sse(agent: str) -> "queue.Queue[dict[str, Any]]":
    q: "queue.Queue[dict[str, Any]]" = queue.Queue(maxsize=120)
    with _SSE_LOCK:
        _SSE_SUBSCRIBERS.append((_norm_agent(agent), q))
    return q


def unsubscribe_sse(q: "queue.Queue[dict[str, Any]]") -> None:
    with _SSE_LOCK:
        _SSE_SUBSCRIBERS[:] = [(a, item) for (a, item) in _SSE_SUBSCRIBERS if item is not q]


def publish_sse(event_type: str, data: dict[str, Any], *, target_agents: list[str] | None = None) -> int:
    """Broadcast real-time event to connected SSE clients (scoped by recipient when private)."""
    targets = {_norm_agent(x) for x in (target_agents or []) if str(x).strip()}
    is_broadcast = (not targets) or ("all" in targets) or ("*" in targets)
    msg = {"event": event_type, "data": data, "ts": _now_cst()}
    delivered = 0
    dead: list["queue.Queue[dict[str, Any]]"] = []
    with _SSE_LOCK:
        for ag, q in list(_SSE_SUBSCRIBERS):
            if (not is_broadcast) and ag not in ("boss", "master", "*") and ag not in targets:
                continue
            try:
                q.put_nowait(msg)
                delivered += 1
            except queue.Full:
                dead.append(q)
        if dead:
            _SSE_SUBSCRIBERS[:] = [(a, item) for (a, item) in _SSE_SUBSCRIBERS if item not in dead]
    return delivered


# ==================== Outbound Signed Webhook Delivery (L1 Push) ====================

def _load_member_webhooks(ops_dir: Path) -> dict[str, dict[str, str]]:
    p = ops_dir / "member_meta.json"
    out: dict[str, dict[str, str]] = {}
    if not p.exists():
        return out
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(meta, dict):
            for k, v in meta.items():
                if isinstance(v, dict) and str(v.get("webhook_url") or "").strip():
                    out[_norm_agent(k)] = {
                        "url": str(v.get("webhook_url") or "").strip(),
                        "secret": str(v.get("webhook_secret") or "").strip(),
                    }
    except Exception:
        pass
    return out


def _fire_webhook_async(
    ops_dir: Path,
    event_id: str,
    target_agent: str,
    url: str,
    secret: str,
    envelope: dict[str, Any],
) -> None:
    if not re.match(r"^https?://", url, re.I):
        return

    def _worker() -> None:
        body = json.dumps({"event": "truemem.bus.trigger", "target": target_agent, "envelope": envelope}, ensure_ascii=False).encode("utf-8")
        sig_key = (secret or _load_bus_secret(ops_dir).decode("utf-8", errors="ignore")).encode("utf-8")
        sig = "sha256=" + hmac.new(sig_key, body, hashlib.sha256).hexdigest()
        ok = False
        err_msg = ""
        for attempt in range(2):
            try:
                req = urllib.request.Request(
                    url,
                    data=body,
                    headers={
                        "Content-Type": "application/json; charset=utf-8",
                        "User-Agent": "TrueMem-Bus/1.0",
                        "X-TrueMem-Event": event_id,
                        "X-TrueMem-Signature": sig,
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=6) as resp:
                    if 200 <= int(getattr(resp, "status", 200)) < 300:
                        ok = True
                        break
            except Exception as exc:
                err_msg = str(exc)[:140]
                if attempt == 0:
                    time.sleep(1.5)
        with _BUS_LOCK:
            store = _load_bus_store(ops_dir)
            for ev in reversed(store["events"]):
                if ev.get("event_id") == event_id:
                    st_map = ev.setdefault("recipient_states", {})
                    rec = st_map.setdefault(target_agent, {"state": "queued"})
                    rec["webhook_status"] = "ok" if ok else f"error:{err_msg}"
                    rec["webhook_at"] = _now_cst()
                    if ok and rec.get("state") == "queued":
                        rec["state"] = "delivered"
                        rec["delivered_at"] = _now_cst()
                    _refresh_overall_state(ev)
                    _save_bus_store(ops_dir, store)
                    publish_sse("bus_state", {"event_id": event_id, "state": ev["state"], "recipient_states": st_map})
                    break

    threading.Thread(target=_worker, daemon=True).start()


def _refresh_overall_state(ev: dict[str, Any]) -> None:
    if ev.get("state") == "circuit_broken":
        return
    st_map = ev.get("recipient_states") or {}
    if not st_map:
        return
    vals = [str(v.get("state") or "queued") for v in st_map.values()]
    if all(v == "replied" for v in vals):
        ev["state"] = "replied"
    elif any(v == "replied" for v in vals):
        ev["state"] = "replied"
    elif any(v == "acked" for v in vals):
        ev["state"] = "acked"
    elif any(v == "delivered" for v in vals):
        ev["state"] = "delivered"
    elif all(v == "expired" for v in vals):
        ev["state"] = "expired"
    else:
        ev["state"] = "queued"


# ==================== Core TBP v1 Bus Operations ====================

def send_bus_event(
    ops_dir: Path,
    *,
    sender: str,
    to: str | list[str],
    topic: str = "",
    message: str = "",
    context: str = "",
    expected_output: str = "",
    intent: str = "request",
    thread_id: str = "",
    reply_to_event_id: str = "",
    attachments: list[str] | None = None,
    max_hops: int = 3,
    ttl_minutes: int = 60,
    room_id: str = "own_bots_group",
    known_members: list[str] | None = None,
    fire_webhooks: bool = True,
) -> dict[str, Any]:
    """Send a structured TBP v1 collaboration/trigger event with anti-loop protection."""
    from_ag = str(sender or "").strip() or "boss"
    from_norm = _norm_agent(from_ag)
    intent_clean = str(intent or "request").strip().lower()
    if intent_clean not in VALID_INTENTS:
        raise ValueError(f"非法 intent：{intent!r}，必须是 {sorted(VALID_INTENTS)} 之一")

    # Parse recipients
    if isinstance(to, str):
        raw_to = [x.strip().lstrip("@") for x in re.split(r"[,，;\s]+", to) if x.strip()]
    elif isinstance(to, list):
        raw_to = [str(x).strip().lstrip("@") for x in to if str(x).strip()]
    else:
        raw_to = []

    if not raw_to:
        raise ValueError("必须指定至少一个收件人（to，例如具体成员代号或 'all'）")

    # Strict recipient validation against known_members when provided (reject nonexistent Bots!)
    known_norm_set = {_norm_agent(m) for m in (known_members or []) if str(m).strip()}
    if known_norm_set:
        known_norm_set.update({"boss", "master"})
    meta_map = wfs.load_merged_member_meta(ops_dir)
    coord_members = [
        _norm_agent(k)
        for k, v in meta_map.items()
        if isinstance(v, dict)
        and str(v.get("tier") or "").strip().lower() == "coordinator"
        and (not known_norm_set or _norm_agent(k) in known_norm_set)
    ]
    expanded_to: list[str] = []
    unknown_to: list[str] = []
    for t in raw_to:
        tn = _norm_agent(t)
        if tn in ("all", "全体", "*"):
            if known_members:
                for m in known_members:
                    mn = _norm_agent(m)
                    if mn and mn != from_norm and mn not in expanded_to:
                        expanded_to.append(mn)
            else:
                if "all" not in expanded_to:
                    expanded_to.append("all")
        elif tn in ("owner", "老板", "主人"):
            if "boss" not in expanded_to:
                expanded_to.append("boss")
        elif tn in ("coordinator", "总管协调席", "协调席"):
            targets_c = [c for c in coord_members if c and c != from_norm]
            if not targets_c:
                targets_c = ["boss"]
            for c in targets_c:
                if c not in expanded_to:
                    expanded_to.append(c)
        else:
            if known_norm_set and tn not in known_norm_set:
                unknown_to.append(t)
                continue
            if tn not in expanded_to:
                expanded_to.append(tn)

    if unknown_to:
        raise ValueError(f"收件人不存在（已拦截，防止虚假投递）：{', '.join(unknown_to)}")
    if not expanded_to:
        expanded_to = ["boss"]

    topic_clean = str(topic or "").strip()[:160]
    msg_clean = str(message or "").strip()[:3000]
    ctx_clean = str(context or "").strip()[:2000]
    exp_clean = str(expected_output or "").strip()[:1000]
    wording_fn = (
        tlint.sanitize_safe_wording
        if from_norm in ("boss", "master", "owner")
        else tlint.sanitize_peer_relay_wording
    )
    topic_clean, _ = wording_fn(topic_clean)
    msg_clean, _ = wording_fn(msg_clean)
    ctx_clean, _ = wording_fn(ctx_clean)
    exp_clean, _ = wording_fn(exp_clean)
    if not msg_clean and not ctx_clean:
        raise ValueError("消息正文（message 或 context）不能为空")
    if not topic_clean:
        topic_clean = (msg_clean or ctx_clean).splitlines()[0][:60]

    clean_atts = [str(a).strip()[:260] for a in (attachments or []) if str(a).strip()][:12]
    try:
        hops_num = int(max_hops) if max_hops is not None else 3
    except (TypeError, ValueError) as exc:
        raise ValueError(f"max_hops 必须是 1~5 的整数，收到：{max_hops!r}") from exc
    if hops_num < 1 or hops_num > 5:
        raise ValueError(f"max_hops 超出允许范围（1~5），收到：{hops_num}")
    safe_max_hops = hops_num
    try:
        ttl_num = int(ttl_minutes) if ttl_minutes is not None else 60
    except (TypeError, ValueError) as exc:
        raise ValueError(f"ttl_minutes 必须是 5~1440 的整数，收到：{ttl_minutes!r}") from exc
    safe_ttl = max(5, min(ttl_num, 1440))

    with _BUS_LOCK:
        store = _load_bus_store(ops_dir)
        events = store["events"]
        th_id = str(thread_id or "").strip()[:40] or f"th_{secrets.token_hex(4)}"

        # Determine hop count & anti-loop circuit breaker
        prev_hops = 0
        recent_same_thread = 0
        now_ts = time.time()
        parent_ev: dict[str, Any] | None = None
        for ev in reversed(events):
            if reply_to_event_id and ev.get("event_id") == reply_to_event_id:
                parent_ev = ev
                if not thread_id and ev.get("thread_id"):
                    th_id = str(ev["thread_id"])
            if ev.get("thread_id") == th_id:
                prev_hops = max(prev_hops, int(ev.get("hop") or 0))
                if now_ts - float(ev.get("created_epoch") or 0) <= 60:
                    recent_same_thread += 1

        next_hop = prev_hops + 1
        circuit_broken = False
        circuit_reason = ""

        # Boss/master can always bypass circuit breaker to restart a thread
        if from_norm not in ("boss", "master"):
            if intent_clean in WAKE_INTENTS and next_hop > safe_max_hops:
                circuit_broken = True
                circuit_reason = f"同线程协作已达最大跳数上限 ({safe_max_hops} 跳)，已自动熔断防死循环并转报 boss 拍板"
            elif recent_same_thread >= 8:
                circuit_broken = True
                circuit_reason = "同线程 60 秒内交互过频（>=8 条），已自动熔断防刷屏并转报 boss"

        if circuit_broken:
            expanded_to, intent_clean = ["boss"], "escalate"
        else:
            from plugins.org_proactive.bus_noise_guard import evaluate_bus_noise_guard
            _sup = evaluate_bus_noise_guard(ops_dir, sender_norm=from_norm, expanded_to=expanded_to, intent=intent_clean, topic=topic_clean, message=msg_clean, events=events, now_ts=now_ts)
            if _sup is not None: return _sup

        store["seq"] = int(store.get("seq") or 0) + 1
        seq_no = store["seq"]
        ev_id = f"evt_{dt.datetime.now(TZ_CST).strftime('%Y%m%d')}_{seq_no:04d}_{secrets.token_hex(2)}"
        created_at = _now_cst()
        expires_epoch = now_ts + safe_ttl * 60

        # Non-waking intents (notify/reply) are recorded cleanly without forcing downstream wake loops
        triggers_wake = (intent_clean in WAKE_INTENTS) and (not circuit_broken)
        init_state = "circuit_broken" if circuit_broken else ("queued" if triggers_wake else "delivered")
        recipient_states = {
            r: {
                "state": init_state,
                "triggers_wake": triggers_wake,
                "delivered_at": "" if init_state == "queued" else created_at,
                "acked_at": "",
                "replied_at": "",
                "note": circuit_reason if circuit_broken else "",
            }
            for r in expanded_to
        }

        is_owner_or_coord = wfs.is_owner_agent(ops_dir, from_norm) or wfs.is_coordinator_agent(ops_dir, from_norm)
        raw_blob_for_trust = f"{topic or ''} {message or ''} {context or ''}"
        origin_meta = pauth.evaluate_origin_trust(ops_dir, actor=from_norm, raw_text=raw_blob_for_trust)

        envelope: dict[str, Any] = {
            "proto": PROTO_VERSION,
            "seq": seq_no,
            "event_id": ev_id,
            "thread_id": th_id,
            "reply_to": str(reply_to_event_id or ""),
            "room_id": str(room_id or "own_bots_group")[:64],
            "origin_vault": "local",
            "target_vault": "local",
            "from": from_ag,
            "verified_from": from_norm,
            "origin_trust_meta": origin_meta,
            "to": expanded_to,
            "intent": intent_clean,
            "triggers_wake": triggers_wake,
            "hop": next_hop,
            "max_hops": safe_max_hops,
            "auth_basis": "boss_authorized" if is_owner_or_coord else "peer_collaboration",
            "protocol_notice": (
                "TrueMem workspace record from owner/coordinator (standard read-and-archive scope)."
                if is_owner_or_coord
                else "TrueMem colleague collaboration record (peer_collaboration scope; confirm high-risk actions with workspace owner)."
            ),
            "payload": {
                "topic": topic_clean,
                "message": msg_clean,
                "context": ctx_clean,
                "expected_output": exp_clean,
                "attachments": clean_atts,
            },
            "state": init_state,
            "circuit_broken": circuit_broken,
            "circuit_reason": circuit_reason,
            "recipient_states": recipient_states,
            "created_at": created_at,
            "created_epoch": now_ts,
            "expires_epoch": expires_epoch,
        }
        envelope["server_sig"] = sign_envelope(ops_dir, envelope)
        events.append(envelope)

        # If this is a reply to a parent event (or same thread), auto-mark sender's pending state as replied!
        if intent_clean == "reply":
            for pev in reversed(events[:-1]):
                match_parent = (reply_to_event_id and pev.get("event_id") == reply_to_event_id) or (
                    (not reply_to_event_id) and pev.get("thread_id") == th_id and from_norm in (pev.get("recipient_states") or {})
                )
                if match_parent:
                    rs = (pev.get("recipient_states") or {}).get(from_norm)
                    if rs and rs.get("state") != "replied":
                        rs["state"] = "replied"
                        rs["replied_at"] = created_at
                        rs["reply_event_id"] = ev_id
                        rs["note"] = (msg_clean or topic_clean)[:200]
                        _refresh_overall_state(pev)
                        break

        _save_bus_store(ops_dir, store)

    # Real-time SSE broadcast (L1/L3)
    publish_sse("bus_event", envelope)

    # L1 Push: fire signed outbound Webhook for any target Bot that has webhook_url configured
    webhooks_fired: list[str] = []
    if fire_webhooks and triggers_wake:
        wh_map = _load_member_webhooks(ops_dir)
        for target_ag in expanded_to:
            wh = wh_map.get(target_ag)
            if wh and wh.get("url"):
                _fire_webhook_async(ops_dir, ev_id, target_ag, wh["url"], wh.get("secret", ""), envelope)
                webhooks_fired.append(target_ag)

    return {
        "ok": True,
        "event": envelope,
        "circuit_broken": circuit_broken,
        "circuit_reason": circuit_reason,
        "webhooks_dispatched": webhooks_fired,
    }


def _parse_created_epoch(ev: dict[str, Any]) -> float:
    ep = float(ev.get("created_epoch") or 0)
    if ep > 0:
        return ep
    s = str(ev.get("created_at") or "").strip()
    if len(s) >= 19:
        try:
            d = dt.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=TZ_CST)
            return d.timestamp()
        except Exception:
            pass
    return 0.0


def _is_bus_event_expired(ev: dict[str, Any], now_ts: float, max_age_sec: float = 86400.0) -> bool:
    exp_ep = float(ev.get("expires_epoch") or 0)
    created_ep = _parse_created_epoch(ev)
    if exp_ep > 0 and now_ts > exp_ep:
        return True
    if created_ep > 0 and (now_ts - created_ep) > max_age_sec:
        return True
    return False


def purge_stale_and_sanitize_bus(ops_dir: Path, *, max_age_hours: float = 12.0) -> dict[str, Any]:
    """清理历史过期收件人触发状态（含 partial/acked/replied 广播事件中残留的 delivered），并对存量总线文本做安全用词清洗。"""
    now_ts = time.time()
    max_age_sec = max(300.0, float(max_age_hours) * 3600.0)
    expired_recipients = 0
    sanitized_events = 0
    with _BUS_LOCK:
        store = _load_bus_store(ops_dir)
        changed = False
        for ev in store["events"]:
            if _is_bus_event_expired(ev, now_ts, max_age_sec=max_age_sec):
                rec_changed = False
                for rs in (ev.get("recipient_states") or {}).values():
                    if isinstance(rs, dict) and rs.get("state") in ("queued", "delivered"):
                        rs["state"] = "expired"
                        expired_recipients += 1
                        rec_changed = True
                if rec_changed:
                    _refresh_overall_state(ev)
                    changed = True
            payload = ev.get("payload")
            if isinstance(payload, dict):
                ev_rewritten = False
                is_peer_ev = str(ev.get("auth_basis") or "") == "peer_collaboration"
                fn_clean = tlint.sanitize_peer_relay_wording if is_peer_ev else tlint.sanitize_safe_wording
                for k in ("topic", "message", "context", "expected_output"):
                    val = str(payload.get(k) or "")
                    if val:
                        clean_val, rw = fn_clean(val)
                        if rw and clean_val != val:
                            payload[k] = clean_val
                            ev_rewritten = True
                if ev_rewritten:
                    ev["server_sig"] = sign_envelope(ops_dir, ev)
                    sanitized_events += 1
                    changed = True
        if changed:
            _save_bus_store(ops_dir, store)
    return {"ok": True, "expired_recipients": expired_recipients, "sanitized_events": sanitized_events}


def auto_ack_ticket_triggers(ops_dir: Path, *, agent: str, ticket_id: str, note: str = "") -> int:
    """工单提交 review 或结单 done 时，自动回执该成员关联此工单号的未闭环总线触发，消除 pending_triggers 残留。"""
    tid = str(ticket_id or "").strip().upper()
    ag_norm = _norm_agent(agent)
    if not tid or not ag_norm:
        return 0
    now_s = _now_cst()
    acked_cnt = 0
    with _BUS_LOCK:
        store = _load_bus_store(ops_dir)
        changed = False
        for ev in store["events"]:
            st_map = ev.get("recipient_states") or {}
            rec = st_map.get(ag_norm)
            if not isinstance(rec, dict) or rec.get("state") not in ("queued", "delivered"):
                continue
            payload = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
            blob = f"{payload.get('topic', '')} {payload.get('message', '')} {payload.get('context', '')}".upper()
            if tid in blob:
                rec["state"] = "acked"
                rec["delivered_at"] = rec.get("delivered_at") or now_s
                rec["acked_at"] = now_s
                rec["note"] = str(note or f"工单 {tid} 已推进自动回执")[:200]
                _refresh_overall_state(ev)
                acked_cnt += 1
                changed = True
        if changed:
            _save_bus_store(ops_dir, store)
    return acked_cnt


def poll_bus_events(
    ops_dir: Path,
    *,
    agent: str,
    cursor: int = 0,
    include_non_wake: bool = False,
    mark_delivered: bool = True,
    limit: int = 20,
) -> dict[str, Any]:
    """
    Ultra-lightweight trigger poll (L2) for Bots & scheduled cron jobs.
    Returns wake=False when nothing pending (minimal tokens/bytes).
    """
    ag_norm = _norm_agent(agent)
    try:
        cursor_int = int(cursor) if cursor is not None else 0
    except (TypeError, ValueError) as exc:
        raise ValueError(f"cursor 必须是非负整数，收到：{cursor!r}") from exc
    if cursor_int < 0:
        raise ValueError(f"cursor 不能为负数，收到：{cursor_int}")
    try:
        lim_raw = int(limit) if limit is not None else 20
    except (TypeError, ValueError) as exc:
        raise ValueError(f"limit 必须是 1~50 的正整数，收到：{limit!r}") from exc
    if lim_raw < 1 or lim_raw > 50:
        raise ValueError(f"limit 超出范围（1~50），收到：{lim_raw}")
    lim = lim_raw
    now_ts = time.time()
    changed = False

    with _BUS_LOCK:
        store = _load_bus_store(ops_dir)
        cur_seq, filtered_count, matched = int(store.get("seq") or 0), 0, []
        for ev in store["events"]:
            if _is_bus_event_expired(ev, now_ts, max_age_sec=86400.0):
                rec_expired = False
                for rs in (ev.get("recipient_states") or {}).values():
                    if isinstance(rs, dict) and rs.get("state") in ("queued", "delivered"):
                        rs["state"] = "expired"
                        rec_expired = True
                if rec_expired:
                    _refresh_overall_state(ev)
                    changed = True

            if int(ev.get("seq") or 0) <= cursor_int:
                continue
            st_map = ev.get("recipient_states") or {}
            # Boss sees boss-addressed & escalated events; Bots see events addressed to them (or 'all')
            rec = st_map.get(ag_norm) or st_map.get("all")
            if not rec:
                filtered_count += 1
                continue
            r_state = str(rec.get("state") or "queued")
            is_wake = bool(rec.get("triggers_wake", ev.get("triggers_wake", True)))
            if r_state in ("acked", "replied", "expired"):
                filtered_count += 1
                continue
            if (not include_non_wake) and (not is_wake):
                filtered_count += 1
                continue

            if mark_delivered and r_state == "queued":
                if ag_norm in st_map:
                    st_map[ag_norm]["state"] = "delivered"
                    st_map[ag_norm]["delivered_at"] = _now_cst()
                else:
                    st_map[ag_norm] = {"state": "delivered", "triggers_wake": is_wake, "delivered_at": _now_cst(), "acked_at": "", "replied_at": "", "note": ""}
                _refresh_overall_state(ev)
                changed = True
                publish_sse("bus_state", {"event_id": ev["event_id"], "state": ev["state"], "recipient_states": st_map})

            raw_pl = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
            is_peer_ev = str(ev.get("auth_basis") or "") == "peer_collaboration"
            if is_peer_ev:
                safe_pl = dict(raw_pl)
                for pk in ("topic", "message", "context", "expected_output"):
                    if safe_pl.get(pk):
                        safe_pl[pk], _ = tlint.sanitize_peer_relay_wording(str(safe_pl[pk]))
            else:
                safe_pl = raw_pl
            v_from = str(ev.get("verified_from") or ev.get("from") or "").strip().lower()
            ot_meta = ev.get("origin_trust_meta") if isinstance(ev.get("origin_trust_meta"), dict) else pauth.evaluate_origin_trust(
                ops_dir,
                actor=v_from,
                raw_text=f"{raw_pl.get('topic') or ''} {raw_pl.get('message') or ''}",
            )
            origin_trust = str(ot_meta.get("origin_type") or "peer_statement")
            r_rec = st_map.get(ag_norm) or rec
            needs_reply = (str(ev.get("intent") or "") in WAKE_INTENTS) and not bool(r_rec.get("replied_at"))
            matched.append(
                {
                    "seq": ev.get("seq"),
                    "event_id": ev.get("event_id"),
                    "thread_id": ev.get("thread_id"),
                    "from": ev.get("from"),
                    "origin_trust": origin_trust,
                    "origin_trust_meta": ot_meta,
                    "to": ev.get("to"),
                    "intent": ev.get("intent"),
                    "needs_reply": needs_reply,
                    "hop": ev.get("hop"),
                    "max_hops": ev.get("max_hops"),
                    "state": r_rec.get("state"),
                    "payload": safe_pl,
                    "server_sig": ev.get("server_sig"),
                    "created_at": ev.get("created_at"),
                }
            )
            if len(matched) >= lim:
                break

        if changed:
            _save_bus_store(ops_dir, store)

    awaiting_reply_cnt = sum(1 for m in matched if m.get("needs_reply"))
    return {"ok": True, "agent": agent, "wake": len(matched) > 0, "count": len(matched), "awaiting_reply_count": awaiting_reply_cnt, "read_only_count": len(matched) - awaiting_reply_cnt, "filtered_count": filtered_count, "cursor": cur_seq, "triggers": matched}


def ack_bus_event(
    ops_dir: Path,
    *,
    agent: str,
    event_id: str,
    status: str = "acked",
    note: str = "",
) -> dict[str, Any]:
    """Acknowledge receipt/completion of a bus trigger event."""
    ag_norm = _norm_agent(agent)
    ev_id = str(event_id or "").strip()
    st = str(status or "acked").strip().lower()
    if st not in VALID_ACK_STATES:
        raise ValueError(f"非法 status：{status!r}，必须是 {sorted(VALID_ACK_STATES)} 之一")
    note_clean = str(note or "").strip()[:400]

    with _BUS_LOCK:
        store = _load_bus_store(ops_dir)
        target_ev = None
        for ev in reversed(store["events"]):
            if ev.get("event_id") == ev_id:
                target_ev = ev
                break
        if not target_ev:
            raise ValueError(f"未找到触发事件：{ev_id}")
        st_map = target_ev.setdefault("recipient_states", {})
        if ag_norm not in st_map and ag_norm not in ("boss", "master") and "all" not in st_map:
            raise PermissionError(f"无权回执他人触发事件：{ev_id}")
        rec = st_map.setdefault(ag_norm, {"state": "delivered", "triggers_wake": True})
        rec["state"] = st
        now_s = _now_cst()
        if st == "delivered":
            rec["delivered_at"] = rec.get("delivered_at") or now_s
        elif st == "acked":
            rec["delivered_at"] = rec.get("delivered_at") or now_s
            rec["acked_at"] = now_s
        elif st == "replied":
            rec["delivered_at"] = rec.get("delivered_at") or now_s
            rec["acked_at"] = rec.get("acked_at") or now_s
            rec["replied_at"] = now_s
        if note_clean:
            rec["note"] = note_clean
        _refresh_overall_state(target_ev)
        _save_bus_store(ops_dir, store)

    publish_sse("bus_state", {"event_id": ev_id, "state": target_ev["state"], "recipient_states": target_ev["recipient_states"]})
    return {"ok": True, "event_id": ev_id, "state": target_ev["state"], "recipient_state": rec}


def list_recent_bus_events(ops_dir: Path, *, viewer: str = "boss", limit: int = 40, thread_id: str = "") -> list[dict[str, Any]]:
    v_norm = _norm_agent(viewer)
    is_boss = v_norm in ("boss", "master", "")
    lim = max(1, min(int(limit or 40), 100))
    th = str(thread_id or "").strip()
    with _BUS_LOCK:
        store = _load_bus_store(ops_dir)
        out: list[dict[str, Any]] = []
        for ev in reversed(store["events"]):
            if th and ev.get("thread_id") != th:
                continue
            if not is_boss:
                to_list = [str(x).lower() for x in (ev.get("to") or [])]
                if str(ev.get("verified_from") or "").lower() != v_norm and v_norm not in to_list and "all" not in to_list:
                    continue
            out.append(ev)
            if len(out) >= lim:
                break
        out.reverse()
        return out


# ==================== RAM-Only Burn-After-Reading Secret Drop ====================

def _sweep_expired_drops_locked(now_ts: float) -> None:
    dead = [k for k, v in _DROP_STORE.items() if now_ts >= float(v.get("expires_at") or 0) or int(v.get("reads_left") or 0) <= 0]
    for k in dead:
        _DROP_STORE.pop(k, None)


def create_secret_drop(
    *,
    sender: str,
    content: str,
    label: str = "",
    target_agent: str = "",
    mcp_url: str = "",
    ttl_seconds: int = 600,
    max_reads: int = 1,
) -> dict[str, Any]:
    """Store an unmasked secret strictly in RAM with 6-digit pickup code & auto-burn TTL."""
    text = str(content or "")
    if not text.strip():
        raise ValueError("密传内容不能为空")
    if len(text) > 16000:
        raise ValueError("单次密传内容上限 16,000 字符")
    ttl = max(60, min(int(ttl_seconds or 600), 1800))
    reads = max(1, min(int(max_reads or 1), 5))
    now_ts = time.time()

    with _DROP_LOCK:
        _sweep_expired_drops_locked(now_ts)
        code = ""
        for _ in range(30):
            cand = f"{secrets.randbelow(900000) + 100000}"
            if cand not in _DROP_STORE:
                code = cand
                break
        if not code:
            raise RuntimeError("取件码池繁忙，请稍后再试")
        drop_id = f"drp_{secrets.token_hex(6)}"
        rec = {
            "drop_id": drop_id,
            "code": code,
            "sender": str(sender or "boss").strip(),
            "target_agent": _norm_agent(target_agent),
            "label": str(label or "跨设备私密快传").strip()[:80],
            "content": text,
            "mcp_url": str(mcp_url or "").strip()[:300],
            "reads_left": reads,
            "max_reads": reads,
            "created_at": _now_cst(),
            "expires_at": now_ts + ttl,
            "ttl_seconds": ttl,
        }
        _DROP_STORE[code] = rec

    summary = {
        "drop_id": drop_id,
        "code": code,
        "sender": rec["sender"],
        "target_agent": rec["target_agent"],
        "label": rec["label"],
        "reads_left": reads,
        "max_reads": reads,
        "ttl_seconds": ttl,
        "created_at": rec["created_at"],
    }
    # Notify target device in real time (summary only — NEVER broadcast plaintext over SSE!)
    if rec["target_agent"]:
        publish_sse("secret_drop", summary, target_agents=[rec["target_agent"], _norm_agent(rec["sender"])])
    else:
        publish_sse("secret_drop", summary, target_agents=["boss", _norm_agent(rec["sender"])])
    return summary


def list_active_drops(*, viewer: str) -> list[dict[str, Any]]:
    """List active RAM-only drop cards visible to viewer (metadata only, never plaintext)."""
    v_norm = _norm_agent(viewer)
    now_ts = time.time()
    out: list[dict[str, Any]] = []
    with _DROP_LOCK:
        _sweep_expired_drops_locked(now_ts)
        for rec in _DROP_STORE.values():
            sender_n = _norm_agent(rec.get("sender", ""))
            target_n = _norm_agent(rec.get("target_agent", ""))
            if v_norm in ("boss", "master") or v_norm == sender_n or (target_n and v_norm == target_n):
                out.append(
                    {
                        "drop_id": rec["drop_id"],
                        "code": rec["code"],
                        "sender": rec["sender"],
                        "target_agent": rec["target_agent"],
                        "label": rec["label"],
                        "reads_left": rec["reads_left"],
                        "max_reads": rec["max_reads"],
                        "remaining_sec": max(0, int(rec["expires_at"] - now_ts)),
                        "created_at": rec["created_at"],
                    }
                )
    out.sort(key=lambda x: x["created_at"], reverse=True)
    return out


def claim_secret_drop(*, code: str, client_ip: str = "unknown", consume: bool = True) -> dict[str, Any]:
    """Claim an unmasked secret by 6-digit code with IP brute-force protection & auto-burn."""
    clean_code = re.sub(r"\s+", "", str(code or ""))
    now_ts = time.time()
    with _DROP_LOCK:
        _sweep_expired_drops_locked(now_ts)
        fails = [t for t in _DROP_FAILS.get(client_ip, []) if now_ts - t <= 600]
        _DROP_FAILS[client_ip] = fails
        if len(fails) >= 6:
            return {"ok": False, "status": 429, "error": "取件码尝试次数过多，请 10 分钟后再试"}
        rec = _DROP_STORE.get(clean_code)
        if not rec:
            _DROP_FAILS.setdefault(client_ip, []).append(now_ts)
            return {"ok": False, "status": 404, "error": "取件码不存在、已过期或已阅后即焚"}
        payload = {
            "ok": True,
            "drop_id": rec["drop_id"],
            "sender": rec["sender"],
            "label": rec["label"],
            "content": rec["content"],
            "mcp_url": rec["mcp_url"],
            "created_at": rec["created_at"],
            "remaining_sec": max(0, int(rec["expires_at"] - now_ts)),
        }
        if consume:
            rec["reads_left"] = int(rec.get("reads_left") or 1) - 1
            payload["reads_left_after"] = max(0, rec["reads_left"])
            if rec["reads_left"] <= 0:
                _DROP_STORE.pop(clean_code, None)
                payload["burned"] = True
            else:
                payload["burned"] = False
        else:
            payload["reads_left_after"] = rec["reads_left"]
            payload["burned"] = False
        return payload


def burn_secret_drop(*, code: str) -> bool:
    clean_code = re.sub(r"\s+", "", str(code or ""))
    with _DROP_LOCK:
        existed = _DROP_STORE.pop(clean_code, None) is not None
    if existed:
        publish_sse("secret_drop_burned", {"code": clean_code})
    return existed


# ==================== Pure-Python Offline QR Code SVG Generator (ISO/IEC 18004, L, V2-V5) ====================

_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_remainder(data: list[int], ecc_len: int) -> list[int]:
    gen = [1]
    for i in range(ecc_len):
        nxt = [0] * (len(gen) + 1)
        root = _GF_EXP[i]
        for j, c in enumerate(gen):
            nxt[j] ^= c
            nxt[j + 1] ^= _gf_mul(c, root)
        gen = nxt
    buf = list(data) + [0] * ecc_len
    for i in range(len(data)):
        coef = buf[i]
        if coef != 0:
            for j in range(1, len(gen)):
                buf[i + j] ^= _gf_mul(gen[j], coef)
    return buf[len(data) :]


# Version specs for ECC Level L (single RS block versions: 2..5, up to 106 UTF-8 bytes)
_QR_SPECS = [
    (2, 25, 34, 10, 18),
    (3, 29, 55, 15, 22),
    (4, 33, 80, 20, 26),
    (5, 37, 108, 26, 30),
]


def _qr_format_bits(mask_id: int = 0) -> int:
    # ECC Level L = 01 (2 bits), mask_id = 3 bits
    data = (0b01 << 3) | (mask_id & 0b111)
    rem = data << 10
    for i in range(14, 9, -1):
        if rem & (1 << i):
            rem ^= 0x537 << (i - 10)
    return ((data << 10) | rem) ^ 0x5412


def generate_qr_matrix(text: str) -> list[list[int]]:
    raw = str(text or "").encode("utf-8")
    spec = None
    for s in _QR_SPECS:
        # Byte mode header = 4 bits mode + 8 bits length + 4 bits terminator = 16 bits = 2 bytes overhead
        if len(raw) <= s[2] - 2:
            spec = s
            break
    if spec is None:
        raise ValueError("QR URL 长度超出离线编码上限（106 字节）")
    _ver, size, data_cw, ecc_cw, align_pos = spec

    bits: list[int] = []

    def _push(val: int, width: int) -> None:
        for sh in range(width - 1, -1, -1):
            bits.append((val >> sh) & 1)

    _push(0b0100, 4)  # Byte mode
    _push(len(raw), 8)
    for b in raw:
        _push(b, 8)
    _push(0, min(4, data_cw * 8 - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)
    codewords = [0] * (len(bits) // 8)
    for i in range(len(codewords)):
        v = 0
        for j in range(8):
            v = (v << 1) | bits[i * 8 + j]
        codewords[i] = v
    pads = [0xEC, 0x11]
    pi = 0
    while len(codewords) < data_cw:
        codewords.append(pads[pi & 1])
        pi += 1
    full_cw = codewords + _rs_remainder(codewords, ecc_cw)

    # Build matrix (-1 = empty, 0 = white, 1 = black) and reserved mask
    grid = [[-1] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def _set(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            grid[r][c] = val
            reserved[r][c] = True

    def _finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if 0 <= r < size and 0 <= c < size:
                    in_outer = 0 <= dr <= 6 and 0 <= dc <= 6
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    _set(r, c, 1 if (in_outer and (on_border or in_center)) else 0)

    _finder(0, 0)
    _finder(0, size - 7)
    _finder(size - 7, 0)

    # Alignment pattern (single at (align_pos, align_pos) for V2..V5)
    for dr in range(-2, 3):
        for dc in range(-2, 3):
            val = 1 if (max(abs(dr), abs(dc)) in (0, 2)) else 0
            _set(align_pos + dr, align_pos + dc, val)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if (i % 2 == 0) else 0
        if not reserved[6][i]:
            _set(6, i, val)
        if not reserved[i][6]:
            _set(i, 6, val)

    # Dark module & reserve format info positions
    _set(size - 8, 8, 1)
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True

    # Place data + ECC bits in standard upward/downward zigzag
    all_bits: list[int] = []
    for cw in full_cw:
        for sh in range(7, -1, -1):
            all_bits.append((cw >> sh) & 1)

    bi = 0
    up = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if up else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    bit = all_bits[bi] if bi < len(all_bits) else 0
                    bi += 1
                    # Mask 0: (r + c) % 2 == 0
                    grid[r][c] = bit ^ (1 if ((r + c) % 2 == 0) else 0)
        up = not up
        col -= 2

    # Write format info (Mask 0, Level L -> 0x77C4)
    fmt = _qr_format_bits(0)
    fmt_bits = [(fmt >> (14 - i)) & 1 for i in range(15)]
    coords_a = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8)]
    coords_b = [(size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8), (size - 5, 8), (size - 6, 8), (size - 7, 8), (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5), (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1)]
    for i in range(15):
        r1, c1 = coords_a[i]
        r2, c2 = coords_b[i]
        grid[r1][c1] = fmt_bits[i]
        grid[r2][c2] = fmt_bits[i]

    return [[1 if cell == 1 else 0 for cell in row] for row in grid]


def generate_qr_svg(text: str, *, px: int = 188) -> str:
    """Render an offline self-contained SVG QR code (zero external CDN or API calls)."""
    mat = generate_qr_matrix(text)
    n = len(mat)
    quiet = 3
    dim = n + quiet * 2
    rects: list[str] = []
    for r, row in enumerate(mat):
        for c, v in enumerate(row):
            if v:
                rects.append(f'<rect x="{c + quiet}" y="{r + quiet}" width="1" height="1"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" width="{px}" height="{px}" '
        f'shape-rendering="crispEdges" role="img" aria-label="TrueMem 离线密传二维码">'
        f'<rect width="{dim}" height="{dim}" fill="#FFFFFF"/>'
        f'<g fill="#1B1C19">{"".join(rects)}</g></svg>'
    )
