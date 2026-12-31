#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Universal Ticket Taxonomy & Hard L2 Boundary Contracts (core/contracts/ticket_taxonomy.py).

Zero-dependency pure contract layer shared across storage (`plugins/storage_tenant`)
and governance (`plugins/org_proactive`) without violating ORCA [R-000] organ boundaries.
"""

from __future__ import annotations

from typing import Any

TICKET_KINDS: tuple[str, ...] = ("one_off", "standing", "bug", "release_test")

HARD_L2_BOUNDARIES: frozenset[str] = frozenset(
    {
        "money_payment",
        "external_legal_terms",
        "external_account_or_key",
        "irreversible_data_delete",
    }
)

_STANDING_MARKERS: tuple[str, ...] = (
    "常驻",
    "长期主责",
    "每日打卡",
    "巡检哨",
    "提案官",
    "互审副手",
    "周报追踪",
    "低频留守",
    "standing",
)

_HARD_L2_KEYWORDS: dict[str, tuple[str, ...]] = {
    "money_payment": ("付费", "充值", "绑卡", "扣款", "购买域名", "subscription", "billing", "payment", "stripe"),
    "external_legal_terms": ("退款条款", "法律条款", "服务协议", "对外合规声明", "terms of service", "refund policy"),
    "external_account_or_key": ("外部注册", "外站账号", "签发新密钥", "第三方api key", "external account", "external key"),
    "irreversible_data_delete": ("物理真删", "永久销毁", "不可逆删库", "drop database", "irreversible delete"),
}


def infer_ticket_kind(ticket: dict[str, Any]) -> str:
    """Return canonical ticket_kind (`one_off` | `standing` | `bug` | `release_test`)."""
    explicit = str(ticket.get("ticket_kind") or "").strip().lower()
    if explicit in TICKET_KINDS:
        return explicit

    tref = str(ticket.get("ticket_ref") or "").strip().upper()
    title = str(ticket.get("title") or "").strip()
    title_low = title.lower()

    if tref.startswith("#RELTEST-") or bool(str(ticket.get("release_version") or "").strip()):
        return "release_test"
    if tref.startswith("#BUG") or "[bug" in title_low or "缺陷" in title:
        return "bug"
    hay = f"{title_low} {tref.lower()}"
    if any(m in hay for m in _STANDING_MARKERS):
        return "standing"
    return "one_off"


def classify_hard_l2_boundary(ticket: dict[str, Any]) -> str:
    """Return the matched hard L2 boundary id if this ticket truly requires human owner pre-approval, else ''."""
    explicit = str(ticket.get("hard_l2_boundary") or "").strip().lower()
    if explicit in HARD_L2_BOUNDARIES:
        return explicit

    risk = str(ticket.get("risk_tier") or "").strip().upper()
    state = str(ticket.get("state") or "").strip().lower()
    if state in ("done", "closed", "cancelled", "rejected", "superseded", "archived"):
        return ""

    if not (bool(ticket.get("hard_l2")) or bool(ticket.get("needs_boss")) or risk == "L2" or state == "needs_boss"):
        return ""

    hay = f"{ticket.get('title') or ''} {ticket.get('goal') or ''} {ticket.get('status_text') or ''}".lower()
    for boundary, kws in _HARD_L2_KEYWORDS.items():
        if any(k in hay for k in kws):
            return boundary
    if bool(ticket.get("hard_l2")):
        return "external_account_or_key"
    return ""
