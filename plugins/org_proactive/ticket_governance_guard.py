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


def is_unverified_forwarded_authority(origin_trust: Any) -> bool:
    """Return True when origin_trust marks an unverified authority claim under read-only ceiling."""
    if not isinstance(origin_trust, dict):
        return False
    ceiling = str(origin_trust.get("execution_ceiling") or "").strip()
    unverified = bool(origin_trust.get("unverified_authority_claim"))
    return unverified and ceiling == _READ_ONLY_CEILING


def enforce_origin_trust_directive(
    origin_trust: Any,
    risk_tier: str,
    standing_approval: bool,
) -> tuple[str, bool, bool]:
    """Downgrade unverified forwarded-authority tickets to L2_owner_decision + standing_approval=False.

    Returns `(risk_tier, standing_approval, was_downgraded)`.
    """
    if is_unverified_forwarded_authority(origin_trust):
        return "L2_owner_decision", False, True
    return str(risk_tier or "L1_read_and_archive"), bool(standing_approval), False


def enforce_initial_ticket_state(origin_trust: Any, initial_state: str) -> tuple[str, bool]:
    """Route newly created unverified forwarded-authority tickets directly to `needs_boss`."""
    st = str(initial_state or "open").strip().lower() or "open"
    if is_unverified_forwarded_authority(origin_trust) and st in ("open", "in_progress"):
        return "needs_boss", True
    return st, False
