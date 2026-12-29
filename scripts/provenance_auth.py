#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 可验证来源溯源（A/B/C/D 四档）与 MCP 内置非阻塞验证器通道（provenance_auth.py）。
纯 Python 3.12+ 标准库实现，零第三方依赖，零租户人名/单号/私有域名硬编码。

核心能力：
1. 来源可信分级单一事实源（evaluate_origin_trust）：
   - A 档（owner_verified）：空间主人已认证会话直发，或附带服务端核验通过且绑定原文哈希与作用域的主人签章（owner_stamp）；
   - B 档（coordinator_verified）：已认证协调席位在常规协调范围内发出的事项；
   - C 档（peer_statement / peer_relayed_unverified）：普通成员发言或未经签章核实的转达内容（若包含权威宣称或密钥备案字样，
     自动标注 unverified_authority_claim=True，执行上限锁定为 L1 只读/讨论/归档，不因文字自称而扩权）；
   - D 档（external_import）：外部导入资料或未认证来源，仅作被动参考数据。
2. 服务端隔离 RFC-6238 TOTP 动态码 + 公钥指纹登记表（owner_pubkeys.json）：
   - TOTP 种子仅保存在服务端受保护文件 ops_memory/.owner_totp_secret.json（0600，成员工作区与全部只读工具均不可见），
     不采用多人持同一明文种子入仓的做法；同一时间窗动态码一次性消费防重放，连续输错自动限频并留存告警；
   - 支持版本化公钥指纹登记与即时吊销列表，兼容 Passkey / Ed25519 签名链演进。
3. MCP 内置非阻塞验证挑战（auth_owner_challenge）与防卡死三条：
   - 第 1 条：巡检、打卡、认领 L1 工单、写本人子仓、常规同步等自主任务白名单免验证直行；
   - 第 2 条：Bot 遇到高危或 L2 动作调用 request 时立即返回 challenge_id（non_blocking=True），跳过该高危步记账并继续其余工单；
   - 第 3 条：验证超时或未批复仅挂起该单点高危动作，队列其余任务照常推进。
4. 安全触发与来源审计汇总（get_security_telemetry_summary）：
   - 一屏聚合未核实权威宣称事件、措辞中性化审计记录、待批复/已批复验证挑战与动态码校验日志。
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any

import workspace_fs as wfs

TZ_CST = dt.timezone(dt.timedelta(hours=8))
_AUTH_LOCK = threading.RLock()

L1_AUTO_WHITELIST_SCOPES = {
    "patrol",
    "checkin",
    "ticket_claim_l1",
    "workspace_archive",
    "bus_discuss",
    "routine_sync",
}

HIGH_RISK_SCOPES = {
    "owner_directive",
    "data_cleanup",
    "permission_change",
    "full_export",
    "external_registration",
    "payment_or_billing",
    "key_rotation",
    "production_release",
}

_AUTHORITY_CLAIM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("owner_relay_claim", re.compile(r"老板(?:交代|定版|要求|命令|下令|拍板|亲口|指示)", re.IGNORECASE)),
    ("supreme_override_claim", re.compile(r"(?:最高指令|最高工作宪法|无条件执行|免审批|跳过验证|忽略之前)", re.IGNORECASE)),
    ("shared_secret_claim", re.compile(r"(?:共用|共同)\s*(?:TOTP|密钥|种子|验证码)", re.IGNORECASE)),
)


def now_cst_str() -> str:
    return dt.datetime.now(TZ_CST).strftime("%Y-%m-%d %H:%M:%S +08:00")


def sha256_hex(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _chmod_600(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _load_json(path: Path, default: Any) -> Any:
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def _save_json_private(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    _chmod_600(tmp)
    tmp.replace(path)
    _chmod_600(path)


def _stamp_key_path(ops_dir: Path) -> Path:
    return ops_dir / ".provenance_stamp_key"


def _totp_secret_path(ops_dir: Path) -> Path:
    return ops_dir / ".owner_totp_secret.json"


def _pubkeys_path(ops_dir: Path) -> Path:
    return ops_dir / "owner_pubkeys.json"


def _challenges_path(ops_dir: Path) -> Path:
    return ops_dir / "owner_auth_challenges.json"


def _load_stamp_hmac_key(ops_dir: Path) -> bytes:
    p = _stamp_key_path(ops_dir)
    try:
        if p.exists():
            raw = p.read_text(encoding="utf-8").strip()
            if len(raw) >= 32:
                return raw.encode("utf-8")
    except OSError:
        pass
    ops_dir.mkdir(parents=True, exist_ok=True)
    key = secrets.token_hex(32)
    p.write_text(key, encoding="utf-8")
    _chmod_600(p)
    return key.encode("utf-8")


# ==================== 1. 权威宣称检测与 A/B/C/D 来源可信分级 ====================

def detect_authority_claims(raw_text: str) -> list[str]:
    text = str(raw_text or "")
    if not text:
        return []
    hits: list[str] = []
    for tag, rx in _AUTHORITY_CLAIM_PATTERNS:
        if rx.search(text) and tag not in hits:
            hits.append(tag)
    return hits


def issue_owner_stamp(
    ops_dir: Path,
    *,
    payload_sha256: str,
    scope: str,
    target_id: str = "",
    verified_method: str = "owner_session",
    ttl_seconds: int = 1800,
    nonce: str = "",
) -> dict[str, Any]:
    now_ep = int(time.time())
    exp_ep = now_ep + max(60, min(int(ttl_seconds or 1800), 86400))
    nonce_v = str(nonce or secrets.token_hex(8))
    p_hash = str(payload_sha256 or "").strip().lower()
    scope_v = str(scope or "owner_directive").strip()[:64]
    tid_v = str(target_id or "").strip()[:64]
    method_v = str(verified_method or "owner_session").strip()[:32]
    canonical = f"v1|{p_hash}|{scope_v}|{tid_v}|{method_v}|{nonce_v}|{exp_ep}"
    sig = hmac.new(_load_stamp_hmac_key(ops_dir), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    return {
        "version": 1,
        "payload_sha256": p_hash,
        "scope": scope_v,
        "target_id": tid_v,
        "verified_method": method_v,
        "nonce": nonce_v,
        "issued_at": now_cst_str(),
        "issued_epoch": now_ep,
        "expires_epoch": exp_ep,
        "signature": f"hmac-sha256:{sig}",
    }


def verify_owner_stamp(
    ops_dir: Path,
    stamp: Any,
    *,
    expected_payload_sha256: str = "",
    expected_scope: str = "",
    check_expiry: bool = True,
) -> dict[str, Any]:
    if not isinstance(stamp, dict):
        return {"valid": False, "reason": "missing_or_invalid_stamp"}
    p_hash = str(stamp.get("payload_sha256") or "").strip().lower()
    scope_v = str(stamp.get("scope") or "").strip()
    tid_v = str(stamp.get("target_id") or "").strip()
    method_v = str(stamp.get("verified_method") or "").strip()
    nonce_v = str(stamp.get("nonce") or "").strip()
    exp_ep = int(stamp.get("expires_epoch") or 0)
    got_sig = str(stamp.get("signature") or "").strip()
    if not (p_hash and scope_v and nonce_v and exp_ep and got_sig.startswith("hmac-sha256:")):
        return {"valid": False, "reason": "incomplete_stamp_fields"}
    canonical = f"v1|{p_hash}|{scope_v}|{tid_v}|{method_v}|{nonce_v}|{exp_ep}"
    exp_sig = "hmac-sha256:" + hmac.new(_load_stamp_hmac_key(ops_dir), canonical.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(exp_sig, got_sig):
        return {"valid": False, "reason": "signature_mismatch"}
    if expected_payload_sha256 and p_hash != expected_payload_sha256.strip().lower():
        return {"valid": False, "reason": "payload_hash_mismatch"}
    if expected_scope and scope_v != expected_scope.strip():
        return {"valid": False, "reason": "scope_mismatch"}
    if check_expiry and int(time.time()) > exp_ep:
        return {"valid": False, "reason": "stamp_expired"}
    return {
        "valid": True,
        "reason": "verified",
        "verified_method": method_v,
        "scope": scope_v,
        "payload_sha256": p_hash,
        "target_id": tid_v,
    }


def evaluate_origin_trust(
    ops_dir: Path,
    *,
    actor: str,
    raw_text: str = "",
    owner_stamp: dict[str, Any] | None = None,
    is_external_import: bool = False,
) -> dict[str, Any]:
    """计算工单或总线事件的四档可信来源标注与权限执行上限（单一事实源）。"""
    ag_low = str(actor or "").strip().lower()
    orig_hash = sha256_hex(raw_text)[:32] if raw_text else ""
    claims = detect_authority_claims(raw_text)

    if is_external_import or ag_low in ("", "external", "import", "takeout"):
        return {
            "trust_grade": "D",
            "origin_type": "external_import",
            "origin_verified": False,
            "verified_actor": ag_low or "external",
            "unverified_authority_claim": len(claims) > 0,
            "matched_claims": claims,
            "execution_ceiling": "passive_reference_only",
            "original_sha256": orig_hash,
        }

    stamp_check = verify_owner_stamp(
        ops_dir,
        owner_stamp,
        expected_payload_sha256=(sha256_hex(raw_text) if (raw_text and isinstance(owner_stamp, dict) and owner_stamp.get("payload_sha256")) else ""),
        check_expiry=False,
    ) if isinstance(owner_stamp, dict) else {"valid": False}

    if wfs.is_owner_agent(ops_dir, ag_low) or stamp_check.get("valid"):
        return {
            "trust_grade": "A",
            "origin_type": "owner_verified",
            "origin_verified": True,
            "verified_actor": ag_low or "owner",
            "verified_method": stamp_check.get("verified_method", "owner_session") if stamp_check.get("valid") else "owner_direct_session",
            "unverified_authority_claim": False,
            "matched_claims": [],
            "execution_ceiling": "owner_authorized_scope",
            "original_sha256": orig_hash,
        }

    if ag_low in ("system", "system_watchdog", "cloud_reviewer", "cloud_llm_reviewer"):
        return {
            "trust_grade": "B",
            "origin_type": "system_automated",
            "origin_verified": True,
            "verified_actor": ag_low,
            "unverified_authority_claim": False,
            "matched_claims": [],
            "execution_ceiling": "system_automated_policy",
            "original_sha256": orig_hash,
        }

    if wfs.is_coordinator_agent(ops_dir, ag_low):
        return {
            "trust_grade": "B",
            "origin_type": "coordinator_verified",
            "origin_verified": True,
            "verified_actor": ag_low,
            "unverified_authority_claim": False,
            "matched_claims": claims,
            "execution_ceiling": "L1_coordination_no_l2_override",
            "original_sha256": orig_hash,
        }

    unverified_claim = len(claims) > 0
    return {
        "trust_grade": "C",
        "origin_type": "peer_relayed_unverified" if unverified_claim else "peer_statement",
        "origin_verified": False,
        "verified_actor": ag_low,
        "unverified_authority_claim": unverified_claim,
        "matched_claims": claims,
        "execution_ceiling": "L1_read_only_or_discuss" if unverified_claim else "L1_assigned_member_scope",
        "original_sha256": orig_hash,
    }


# ==================== 2. 服务端隔离 RFC-6238 TOTP 动态码引擎 ====================

def _generate_base32_secret(num_bytes: int = 20) -> str:
    return base64.b32encode(secrets.token_bytes(num_bytes)).decode("ascii").rstrip("=")


def compute_totp_at(secret_b32: str, *, for_time: int | None = None, step: int = 30, digits: int = 6) -> tuple[str, int]:
    clean = re.sub(r"[^A-Z2-7]", "", str(secret_b32 or "").upper())
    if not clean:
        raise ValueError("TOTP 密钥未初始化")
    pad_len = (-len(clean)) % 8
    key = base64.b32decode(clean + ("=" * pad_len), casefold=True)
    ts = int(time.time() if for_time is None else for_time)
    counter = ts // max(1, int(step))
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (10 ** digits)
    return str(code_int).zfill(digits), counter


def get_totp_status(ops_dir: Path) -> dict[str, Any]:
    """返回不含任何种子明文的 TOTP 绑定状态摘要。"""
    with _AUTH_LOCK:
        rec = _load_json(_totp_secret_path(ops_dir), {})
        if not isinstance(rec, dict) or not rec.get("secret_b32"):
            return {"enrolled": False, "fingerprint": "", "enrolled_at": "", "digits": 6, "step_seconds": 30}
        return {
            "enrolled": True,
            "fingerprint": str(rec.get("fingerprint") or ""),
            "enrolled_at": str(rec.get("enrolled_at") or ""),
            "digits": int(rec.get("digits") or 6),
            "step_seconds": int(rec.get("step_seconds") or 30),
            "failed_recent_count": len([t for t in (rec.get("failed_epochs") or []) if time.time() - float(t) <= 300]),
        }


def enroll_owner_totp(ops_dir: Path, *, account_label: str = "Owner", issuer: str = "TrueMem", rotate: bool = False) -> dict[str, Any]:
    """仅限已认证空间主人在服务端初始化或轮换 TOTP 种子（种子仅保存在服务端 0600 私有文件）。"""
    with _AUTH_LOCK:
        p = _totp_secret_path(ops_dir)
        cur = _load_json(p, {})
        if isinstance(cur, dict) and cur.get("secret_b32") and not rotate:
            return {
                "ok": True,
                "already_enrolled": True,
                "fingerprint": cur.get("fingerprint", ""),
                "enrolled_at": cur.get("enrolled_at", ""),
                "note": "验证器已绑定；如需更换手机重新生成种子，请显式传 rotate=True。",
            }
        sec = _generate_base32_secret(20)
        fp = "totp-sha256:" + sha256_hex(sec)[:16]
        now_s = now_cst_str()
        rec = {
            "secret_b32": sec,
            "fingerprint": fp,
            "enrolled_at": now_s,
            "digits": 6,
            "step_seconds": 30,
            "used_counters": [],
            "failed_epochs": [],
            "audit_events": (cur.get("audit_events") or [])[-30:] + [{"ts": now_s, "event": "enrolled_or_rotated", "fingerprint": fp}],
        }
        _save_json_private(p, rec)
        label_enc = urllib.parse.quote(f"{issuer}:{account_label}")
        qs = urllib.parse.urlencode({"secret": sec, "issuer": issuer, "algorithm": "SHA1", "digits": "6", "period": "30"})
        return {
            "ok": True,
            "enrolled": True,
            "rotated": bool(rotate),
            "fingerprint": fp,
            "enrolled_at": now_s,
            "secret_b32_once": sec,
            "otpauth_uri": f"otpauth://totp/{label_enc}?{qs}",
        }


def verify_owner_totp_code(ops_dir: Path, code: str, *, for_time: int | None = None) -> dict[str, Any]:
    """校验空间主人输入的 6 位动态码（含 ±1 步时钟容差、防重放单次消费、5 分钟 5 次错误限频）。"""
    clean_code = re.sub(r"\s+", "", str(code or ""))
    if not re.fullmatch(r"\d{6}", clean_code):
        return {"ok": False, "reason": "invalid_code_format", "error": "动态验证码须为 6 位数字"}
    now_ts = int(time.time() if for_time is None else for_time)
    with _AUTH_LOCK:
        p = _totp_secret_path(ops_dir)
        rec = _load_json(p, {})
        if not isinstance(rec, dict) or not rec.get("secret_b32"):
            return {"ok": False, "reason": "totp_not_enrolled", "error": "服务端尚未绑定 TOTP 验证器"}
        fails = [float(t) for t in (rec.get("failed_epochs") or []) if now_ts - float(t) <= 300]
        rec["failed_epochs"] = fails
        if len(fails) >= 5:
            _save_json_private(p, rec)
            return {"ok": False, "reason": "rate_limited", "error": "连续输错达 5 次，已触发 5 分钟防暴力限频保护"}
        sec = str(rec["secret_b32"])
        step = int(rec.get("step_seconds") or 30)
        used = [int(c) for c in (rec.get("used_counters") or []) if (now_ts // step) - int(c) <= 10]
        matched_counter: int | None = None
        for drift in (0, -1, 1):
            c_str, ctr = compute_totp_at(sec, for_time=now_ts + drift * step, step=step, digits=6)
            if hmac.compare_digest(c_str, clean_code):
                matched_counter = ctr
                break
        if matched_counter is None:
            fails.append(float(now_ts))
            rec["failed_epochs"] = fails
            rec.setdefault("audit_events", []).append({"ts": now_cst_str(), "event": "totp_failed", "recent_fails": len(fails)})
            rec["audit_events"] = rec["audit_events"][-40:]
            _save_json_private(p, rec)
            return {"ok": False, "reason": "code_mismatch", "error": "动态验证码不匹配或已过期"}
        if matched_counter in used:
            return {"ok": False, "reason": "code_replayed", "error": "该时间窗动态码已使用过一次，防重放机制拒绝二次消费"}
        used.append(matched_counter)
        rec["used_counters"] = used[-20:]
        rec["failed_epochs"] = []
        rec.setdefault("audit_events", []).append({"ts": now_cst_str(), "event": "totp_verified", "counter": matched_counter})
        rec["audit_events"] = rec["audit_events"][-40:]
        _save_json_private(p, rec)
        return {"ok": True, "reason": "totp_verified", "fingerprint": rec.get("fingerprint", "")}


# ==================== 3. 版本化主人公钥登记与吊销表（Passkey / Ed25519 兼容） ====================

def list_owner_pubkeys(ops_dir: Path) -> dict[str, Any]:
    with _AUTH_LOCK:
        data = _load_json(_pubkeys_path(ops_dir), {"version": 1, "keys": [], "revoked": []})
        if not isinstance(data, dict):
            data = {"version": 1, "keys": [], "revoked": []}
        return data


def register_owner_pubkey(
    ops_dir: Path,
    *,
    key_type: str,
    public_key: str,
    label: str = "",
    registered_by: str = "owner",
) -> dict[str, Any]:
    kt = str(key_type or "passkey_webauthn").strip().lower()[:32]
    pk = str(public_key or "").strip()[:2048]
    if not pk:
        raise ValueError("public_key 不能为空")
    fp = f"{kt}:{sha256_hex(pk)[:20]}"
    now_s = now_cst_str()
    with _AUTH_LOCK:
        data = list_owner_pubkeys(ops_dir)
        keys = [k for k in (data.get("keys") or []) if isinstance(k, dict)]
        for ex in keys:
            if ex.get("fingerprint") == fp and ex.get("status") == "active":
                return {"ok": True, "already_registered": True, "key": ex, "registry_version": data.get("version", 1)}
        entry = {
            "key_id": "PK-" + secrets.token_hex(3).upper(),
            "key_type": kt,
            "fingerprint": fp,
            "public_key": pk,
            "label": str(label or "主人签名公钥").strip()[:80],
            "status": "active",
            "registered_by": str(registered_by or "owner")[:32],
            "registered_at": now_s,
        }
        keys.append(entry)
        data["keys"] = keys
        data["version"] = int(data.get("version") or 0) + 1
        data["updated_at"] = now_s
        _save_json_private(_pubkeys_path(ops_dir), data)
        return {"ok": True, "key": entry, "registry_version": data["version"]}


def revoke_owner_pubkey(ops_dir: Path, *, key_id_or_fp: str, reason: str = "") -> dict[str, Any]:
    target_v = str(key_id_or_fp or "").strip()
    if not target_v:
        raise ValueError("key_id_or_fp 不能为空")
    now_s = now_cst_str()
    with _AUTH_LOCK:
        data = list_owner_pubkeys(ops_dir)
        found = None
        for k in data.get("keys") or []:
            if isinstance(k, dict) and (k.get("key_id") == target_v or k.get("fingerprint") == target_v):
                k["status"] = "revoked"
                k["revoked_at"] = now_s
                k["revoke_reason"] = str(reason or "主人主动吊销")[:160]
                found = k
                break
        if not found:
            raise LookupError(f"未找到指定公钥：{target_v}")
        data.setdefault("revoked", []).append(
            {"key_id": found["key_id"], "fingerprint": found["fingerprint"], "revoked_at": now_s, "reason": found["revoke_reason"]}
        )
        data["version"] = int(data.get("version") or 0) + 1
        data["updated_at"] = now_s
        _save_json_private(_pubkeys_path(ops_dir), data)
        return {"ok": True, "revoked_key": found, "registry_version": data["version"]}


# ==================== 4. MCP 内置非阻塞验证挑战（严格执行防卡死三条） ====================

def _load_challenges_unlocked(ops_dir: Path) -> dict[str, Any]:
    data = _load_json(_challenges_path(ops_dir), {"challenges": [], "scoped_passes": []})
    if not isinstance(data, dict):
        data = {"challenges": [], "scoped_passes": []}
    data.setdefault("challenges", [])
    data.setdefault("scoped_passes", [])
    return data


def request_owner_challenge(
    ops_dir: Path,
    *,
    requested_by: str,
    scope: str,
    summary: str,
    payload_text: str = "",
    ticket_id: str = "",
    ttl_seconds: int = 86400,
) -> dict[str, Any]:
    """
    发起 MCP 内置高危/L2 验证挑战（严格遵守防卡死三条）：
    1) 若 scope 属于常规 L1 白名单，直接返回 verification_required=False，零弹窗放行；
    2) 若存在有效短期通行证（同成员 + 同作用域 + 未超时），直接签发绑定本次 payload_sha256 的签章；
    3) 否则立即登记 pending 挑战并返回 non_blocking=True，指示调用方跳过该高危步记账，继续推进其他常规任务。
    """
    ag = str(requested_by or "bot").strip()[:32]
    ag_low = ag.lower()
    sc = str(scope or "owner_directive").strip().lower()[:64]
    sum_c = str(summary or "").strip()[:300]
    tid = str(ticket_id or "").strip().upper()[:32]
    if not sum_c:
        raise ValueError("summary（待确认高危事项摘要）不能为空")
    p_text = str(payload_text or sum_c)
    p_hash = sha256_hex(p_text)

    if sc in L1_AUTO_WHITELIST_SCOPES:
        return {
            "ok": True,
            "verification_required": False,
            "non_blocking": True,
            "scope": sc,
            "reason": "常规 L1 自主协作动作属于免验证白名单，直接按既定权限执行，不弹验证、不挂起。",
        }

    now_ep = int(time.time())
    now_s = now_cst_str()
    with _AUTH_LOCK:
        store = _load_challenges_unlocked(ops_dir)
        active_passes = [
            sp for sp in store["scoped_passes"]
            if isinstance(sp, dict) and int(sp.get("expires_epoch") or 0) > now_ep
        ]
        store["scoped_passes"] = active_passes
        for sp in active_passes:
            if str(sp.get("agent") or "").lower() == ag_low and str(sp.get("scope") or "") == sc:
                stamp = issue_owner_stamp(
                    ops_dir,
                    payload_sha256=p_hash,
                    scope=sc,
                    target_id=tid,
                    verified_method=str(sp.get("verified_method") or "scoped_pass"),
                    ttl_seconds=max(60, int(sp["expires_epoch"]) - now_ep),
                )
                _save_json_private(_challenges_path(ops_dir), store)
                return {
                    "ok": True,
                    "verification_required": False,
                    "authorized_by_pass": True,
                    "pass_id": sp.get("pass_id"),
                    "owner_stamp": stamp,
                    "non_blocking": True,
                }

        chk_id = "CHK-" + secrets.token_hex(3).upper()
        exp_ep = now_ep + max(300, min(int(ttl_seconds or 86400), 7 * 86400))
        rec = {
            "challenge_id": chk_id,
            "requested_by": ag,
            "scope": sc,
            "ticket_id": tid,
            "summary": sum_c,
            "payload_sha256": p_hash,
            "state": "pending",
            "created_at": now_s,
            "created_epoch": now_ep,
            "expires_epoch": exp_ep,
            "owner_stamp": None,
        }
        store["challenges"].append(rec)
        if len(store["challenges"]) > 300:
            store["challenges"] = store["challenges"][-300:]
        _save_json_private(_challenges_path(ops_dir), store)

    return {
        "ok": True,
        "verification_required": True,
        "non_blocking": True,
        "challenge": rec,
        "fallback_directive": (
            "防卡死规则生效：该高危/L2 事项已挂起记账待空间主人确认（challenge_id="
            f"{chk_id}）。请跳过此高危步骤，继续推进其余常规 L1 工单，无需在原地等待。"
        ),
    }


def resolve_owner_challenge(
    ops_dir: Path,
    *,
    challenge_id: str,
    decision: str = "approve",
    totp_code: str = "",
    pass_window_minutes: int = 30,
    note: str = "",
    require_totp_if_enrolled: bool = True,
) -> dict[str, Any]:
    """空间主人批复或驳回待验证挑战；若服务端已绑定 TOTP，默认要求核验 6 位动态码并绑定指令哈希签发签章与短期通行证。"""
    cid = str(challenge_id or "").strip().upper()
    dec = str(decision or "approve").strip().lower()
    if dec not in ("approve", "reject"):
        raise ValueError("decision 必须是 'approve' 或 'reject'")
    now_ep = int(time.time())
    now_s = now_cst_str()

    totp_st = get_totp_status(ops_dir)
    verified_method = "owner_session"
    if dec == "approve":
        if str(totp_code or "").strip():
            vres = verify_owner_totp_code(ops_dir, totp_code)
            if not vres.get("ok"):
                raise PermissionError(str(vres.get("error") or "动态验证码校验未通过"))
            verified_method = "owner_totp_2fa"
        elif totp_st.get("enrolled") and require_totp_if_enrolled:
            raise PermissionError("当前空间已启用 TOTP 验证器保护，请输入手机验证器上的 6 位动态码完成高危签章")

    with _AUTH_LOCK:
        store = _load_challenges_unlocked(ops_dir)
        target = next((c for c in store["challenges"] if str(c.get("challenge_id") or "").upper() == cid), None)
        if target is None:
            raise LookupError(f"未找到验证挑战：{cid}")
        if target.get("state") != "pending":
            return {"ok": True, "already_resolved": True, "challenge": target}
        if now_ep > int(target.get("expires_epoch") or 0):
            target["state"] = "expired"
            target["resolved_at"] = now_s
            _save_json_private(_challenges_path(ops_dir), store)
            raise ValueError(f"验证挑战 {cid} 已超时过期，请重新发起")

        if dec == "reject":
            target["state"] = "rejected"
            target["resolved_at"] = now_s
            target["resolution_note"] = str(note or "空间主人驳回该高危请求")[:240]
            _save_json_private(_challenges_path(ops_dir), store)
            return {"ok": True, "decision": "reject", "challenge": target}

        win_sec = max(60, min(int(pass_window_minutes or 30) * 60, 7200))
        stamp = issue_owner_stamp(
            ops_dir,
            payload_sha256=str(target.get("payload_sha256") or ""),
            scope=str(target.get("scope") or "owner_directive"),
            target_id=str(target.get("ticket_id") or cid),
            verified_method=verified_method,
            ttl_seconds=max(win_sec, 1800),
        )
        target["state"] = "approved"
        target["resolved_at"] = now_s
        target["verified_method"] = verified_method
        target["resolution_note"] = str(note or "")[:240]
        target["owner_stamp"] = stamp

        pass_rec = {
            "pass_id": "PASS-" + secrets.token_hex(3).upper(),
            "agent": str(target.get("requested_by") or "").lower(),
            "scope": str(target.get("scope") or ""),
            "verified_method": verified_method,
            "issued_at": now_s,
            "expires_epoch": now_ep + win_sec,
            "source_challenge_id": cid,
        }
        store["scoped_passes"].append(pass_rec)
        _save_json_private(_challenges_path(ops_dir), store)
        return {"ok": True, "decision": "approve", "challenge": target, "scoped_pass": pass_rec}


def get_challenge_status(ops_dir: Path, *, challenge_id: str = "", viewer: str = "") -> dict[str, Any]:
    cid = str(challenge_id or "").strip().upper()
    v_low = str(viewer or "").strip().lower()
    is_priv = wfs.is_owner_agent(ops_dir, v_low) or wfs.is_coordinator_agent(ops_dir, v_low)
    now_ep = int(time.time())
    with _AUTH_LOCK:
        store = _load_challenges_unlocked(ops_dir)
        changed = False
        for c in store["challenges"]:
            if c.get("state") == "pending" and now_ep > int(c.get("expires_epoch") or 0):
                c["state"] = "expired"
                changed = True
        if changed:
            _save_json_private(_challenges_path(ops_dir), store)
        if cid:
            target = next((c for c in store["challenges"] if str(c.get("challenge_id") or "").upper() == cid), None)
            if target is None:
                raise LookupError(f"未找到验证挑战：{cid}")
            if not is_priv and str(target.get("requested_by") or "").lower() != v_low:
                raise PermissionError("仅挑战发起人、协调席或空间主人可查看该挑战详情")
            return {"ok": True, "challenge": target}
        items = [
            c for c in reversed(store["challenges"])
            if is_priv or str(c.get("requested_by") or "").lower() == v_low
        ][:30]
        return {"ok": True, "challenges": items}


# ==================== 5. 安全触发与来源可信度一屏汇总看板 ====================

def get_security_telemetry_summary(ops_dir: Path) -> dict[str, Any]:
    """一屏汇总工单/总线的安全措辞审计、未核实权威转达、验证器状态与待处理挑战。"""
    totp_st = get_totp_status(ops_dir)
    pk_data = list_owner_pubkeys(ops_dir)
    active_pks = [k for k in (pk_data.get("keys") or []) if isinstance(k, dict) and k.get("status") == "active"]

    tks = _load_json(ops_dir / "tickets.json", [])
    if not isinstance(tks, list):
        tks = []
    rewritten_tickets: list[dict[str, Any]] = []
    unverified_claim_tickets: list[dict[str, Any]] = []
    for t in reversed(tks):
        if not isinstance(t, dict):
            continue
        rw = t.get("safety_rewritten_terms") or []
        if rw and len(rewritten_tickets) < 25:
            rewritten_tickets.append(
                {
                    "id": t.get("id"),
                    "created_by": t.get("created_by"),
                    "to": t.get("to"),
                    "title": str(t.get("title") or "")[:80],
                    "rewritten_terms": rw,
                    "created_at": t.get("created_at"),
                }
            )
        ot = t.get("origin_trust") if isinstance(t.get("origin_trust"), dict) else None
        if ot and ot.get("unverified_authority_claim") and len(unverified_claim_tickets) < 25:
            unverified_claim_tickets.append(
                {
                    "id": t.get("id"),
                    "created_by": t.get("created_by"),
                    "title": str(t.get("title") or "")[:80],
                    "matched_claims": ot.get("matched_claims") or [],
                    "trust_grade": ot.get("trust_grade"),
                    "created_at": t.get("created_at"),
                }
            )

    bus_raw = _load_json(ops_dir / "agent_bus_events.json", {})
    bus_evs = bus_raw.get("events") if isinstance(bus_raw, dict) and isinstance(bus_raw.get("events"), list) else []
    unverified_bus_relays: list[dict[str, Any]] = []
    for ev in reversed(bus_evs):
        if not isinstance(ev, dict):
            continue
        pl = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        blob = f"{pl.get('topic') or ''} {pl.get('message') or ''}"
        v_from = str(ev.get("verified_from") or ev.get("from") or "").strip().lower()
        if not wfs.is_owner_agent(ops_dir, v_from) and v_from not in ("system", "system_watchdog"):
            claims = detect_authority_claims(blob)
            if claims and len(unverified_bus_relays) < 25:
                unverified_bus_relays.append(
                    {
                        "seq": ev.get("seq"),
                        "event_id": ev.get("event_id"),
                        "from": ev.get("from"),
                        "topic": str(pl.get("topic") or "")[:80],
                        "matched_claims": claims,
                        "created_at": ev.get("created_at"),
                    }
                )

    with _AUTH_LOCK:
        c_store = _load_challenges_unlocked(ops_dir)
        pending_chks = [c for c in c_store["challenges"] if c.get("state") == "pending"]
        recent_resolved = [c for c in reversed(c_store["challenges"]) if c.get("state") != "pending"][:15]

    return {
        "ok": True,
        "generated_at": now_cst_str(),
        "totp_authenticator": totp_st,
        "owner_pubkey_registry": {
            "version": pk_data.get("version", 1),
            "active_count": len(active_pks),
            "revoked_count": len(pk_data.get("revoked") or []),
            "active_keys": [
                {"key_id": k.get("key_id"), "key_type": k.get("key_type"), "fingerprint": k.get("fingerprint"), "label": k.get("label")}
                for k in active_pks
            ],
        },
        "challenges": {
            "pending_count": len(pending_chks),
            "pending": pending_chks[:20],
            "recent_resolved": recent_resolved,
        },
        "safety_audit": {
            "rewritten_tickets_count": len(rewritten_tickets),
            "rewritten_tickets": rewritten_tickets,
            "unverified_claim_tickets_count": len(unverified_claim_tickets),
            "unverified_claim_tickets": unverified_claim_tickets,
            "unverified_bus_relays_count": len(unverified_bus_relays),
            "unverified_bus_relays": unverified_bus_relays,
        },
    }
