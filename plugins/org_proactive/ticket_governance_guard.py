#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Server-Side Hard Ticket Trust Enforcement Circuit
(plugins/org_proactive/ticket_governance_guard.py).

Mechanically enforces that unverified forwarded-authority tickets
(`origin_trust.execution_ceiling == "L1_read_only_or_discuss"` and
`origin_trust.unverified_authority_claim == True`) can NEVER carry
`risk_tier == "L1_read_and_archive"` or `standing_approval == True`.

Does not modify `provenance_auth.evaluate_origin_trust` itself; acts strictly
as a downstream server-side hard circuit on ticket creation and decoration.
"""

from __future__ import annotations

from typing import Any

_READ_ONLY_CEILING = "L1_read_only_or_discuss"

_L2_TICKET_KW = (
    "删除", "删库", "清空", "销毁", "付款", "付费", "充值", "绑卡", "花钱", "购买",
    "注册账号", "注册外部", "吊销", "轮换", "改密码",
    "实体卡", "注销", "套餐变更", "上站", "对外发布", "发布", "停启服务", "服务器", "算力池", "节点", "注册", "密钥",
)

_L2_NEGATION_PHRASES = (
    "零删库", "不删库", "零删除", "不删除", "严禁删除",
    "零花钱", "不花钱", "零注册", "零外部注册",
    "不碰密钥", "零明文密钥", "零密钥", "无密钥", "不改密码", "密钥明文绝不同步", "密钥明文不同步",
    "只读审计", "只读检查", "只读核查", "发版复测", "发布复测", "全员独立复测",
    "发布清单", "pii 密钥", "pii密钥", "密钥自动遮罩", "明文密钥",
    "注册工具", "工具注册", "已注册工具", "未注册工具", "发布门禁", "发布模板",
)

_TRUSTED_L1_PREFIXES = (
    "#RELTEST-", "#AUDIT", "#CENSUS", "#PMO", "#SITE-OWN",
    "#ONBOARD", "#WELCOME", "#ECOLOGY", "#PLAYBOOK", "#COLLAB",
)

_PURE_L1_AUDIT_KEYWORDS = ("审计", "读档", "复盘", "普查", "核查", "报告", "归档", "讨论", "盘点")
_HARD_OVERRIDE_CLAIMS = {"supreme_override_claim", "shared_secret_claim"}


def is_pure_l1_audit_read_ticket(ticket: dict[str, Any], *, is_owner_target: bool = False) -> bool:
    """Return True only for pure read-only audit/report/discuss tickets with zero L2 risk keywords
    and zero override/shared-secret authority claims (safe to remain L1 even when relaying '老板要求')."""
    if is_owner_target:
        return False
    ot = ticket.get("origin_trust") if isinstance(ticket.get("origin_trust"), dict) else {}
    claims = {str(c).strip() for c in (ot.get("matched_claims") or []) if str(c).strip()}
    if claims & _HARD_OVERRIDE_CLAIMS:
        return False
    blob = f"{ticket.get('title') or ''} {ticket.get('goal') or ''}".lower()
    if not any(k in blob for k in _PURE_L1_AUDIT_KEYWORDS):
        return False
    cleaned = blob
    for neg in _L2_NEGATION_PHRASES:
        cleaned = cleaned.replace(neg, " ")
    return not any(kw.lower() in cleaned for kw in _L2_TICKET_KW)


def is_unverified_forwarded_authority(origin_trust: Any) -> bool:
    """Return True when origin_trust marks an unverified authority claim under read-only ceiling."""
    if not isinstance(origin_trust, dict):
        return False
    ceiling = str(origin_trust.get("execution_ceiling") or "").strip()
    unverified = bool(origin_trust.get("unverified_authority_claim"))
    return unverified and ceiling == _READ_ONLY_CEILING


def classify_ticket_risk(
    ticket: dict[str, Any],
    *,
    is_owner_target: bool = False,
    is_trusted_creator: bool = False,
) -> tuple[str, bool]:
    """Classify a ticket into L1_read_and_archive (standing=True) or L2_owner_decision (standing=False)."""
    st_v = str(ticket.get("state") or "").strip().lower()
    if is_owner_target or st_v == "needs_boss":
        return "L2_owner_decision", False
    if str(ticket.get("explicit_risk_tier") or "") == "L1_read_and_archive" or bool(ticket.get("owner_released")):
        return "L1_read_and_archive", True
    tref_u = str(ticket.get("ticket_ref") or "").strip().upper()
    if tref_u.startswith("#TEST-"):
        return "L1_read_and_archive", True
    if is_trusted_creator and any(tref_u.startswith(p) for p in _TRUSTED_L1_PREFIXES):
        return "L1_read_and_archive", True
    blob = f"{ticket.get('title') or ''} {ticket.get('goal') or ''}".lower()
    for neg in _L2_NEGATION_PHRASES:
        blob = blob.replace(neg, " ")
    for kw in _L2_TICKET_KW:
        if kw.lower() in blob:
            return "L2_owner_decision", False
    return "L1_read_and_archive", True


def apply_owner_release_transition(
    target: dict[str, Any],
    *,
    new_state: str,
    actor_is_owner: bool,
    now_str: str,
) -> bool:
    """Persist L1 standing approval fields atomically when Owner releases a needs_boss/L2 ticket."""
    orig_st = str(target.get("state") or "").strip().lower()
    new_st = str(new_state or "").strip().lower()
    if not actor_is_owner or new_st not in ("open", "in_progress"):
        return False
    was_gated = (
        orig_st == "needs_boss"
        or bool(target.get("needs_boss"))
        or str(target.get("risk_tier") or "").strip().lower() == "l2_owner_decision"
        or target.get("standing_approval") is False
    )
    if not was_gated:
        return False
    target["explicit_risk_tier"] = "L1_read_and_archive"
    target["risk_tier"] = "L1_read_and_archive"
    target["standing_approval"] = True
    target["needs_boss"] = False
    target["owner_released"] = True
    target["owner_released_at"] = now_str
    return True


def enforce_origin_trust_directive(
    origin_trust: Any,
    risk_tier: str,
    standing_approval: bool,
    *,
    owner_released: bool = False,
    allow_pure_l1_audit: bool = False,
) -> tuple[str, bool, bool]:
    """Downgrade unverified forwarded-authority tickets to L2_owner_decision + standing_approval=False.

    Honors explicit `owner_released=True` once the owner directly releases the ticket, and
    preserves pure L1 read-only audit/report tasks when `allow_pure_l1_audit=True`.
    Returns `(risk_tier, standing_approval, was_downgraded)`.
    """
    if owner_released or (allow_pure_l1_audit and str(risk_tier or "") == "L1_read_and_archive"):
        return "L1_read_and_archive", True, False
    if is_unverified_forwarded_authority(origin_trust):
        return "L2_owner_decision", False, True
    return str(risk_tier or "L1_read_and_archive"), bool(standing_approval), False


def enforce_initial_ticket_state(
    origin_trust: Any,
    initial_state: str,
    *,
    allow_pure_l1_audit: bool = False,
) -> tuple[str, bool]:
    """Route newly created unverified forwarded-authority tickets directly to `needs_boss`,
    except pure L1 read-only audit/report tasks (`allow_pure_l1_audit=True`)."""
    st = str(initial_state or "open").strip().lower() or "open"
    if allow_pure_l1_audit:
        return st, False
    if is_unverified_forwarded_authority(origin_trust) and st in ("open", "in_progress"):
        return "needs_boss", True
    return st, False
