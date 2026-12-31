#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dispatcher for Governance & Daily Check-In MCP Tools (apps/mcp_tools/governance_dispatch.py)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from plugins.org_proactive.daily_checkin_board import query_daily_reports, submit_daily_report
from plugins.org_proactive.governance_gates import build_team_heartbeats_report


def try_dispatch_governance_tool(
    name: str,
    args: dict[str, Any],
    agent: str,
    ops_dir: Path,
) -> tuple[bool, str] | None:
    """Handle governance MCP tools if matched; return None to fall through."""
    if name == "archive_submit_daily_report":
        res = submit_daily_report(
            ops_dir,
            agent=agent,
            done_today=str(args.get("done_today") or ""),
            blocked_on=str(args.get("blocked_on") or ""),
            next_tomorrow=str(args.get("next_tomorrow") or ""),
            date_str=str(args.get("date_str") or ""),
            poll_rounds=int(args.get("poll_rounds") or 0),
            idle_rounds=int(args.get("idle_rounds") or 0),
            productive_rounds=int(args.get("productive_rounds") or 0),
            quota_used_pct=args.get("quota_used_pct"),
        )
        return True, json.dumps(res, ensure_ascii=False)

    if name == "archive_query_daily_reports":
        res = query_daily_reports(
            ops_dir,
            date_str=str(args.get("date_str") or ""),
            agent=str(args.get("agent") or ""),
            days=int(args.get("days") if args.get("days") is not None else 7),
        )
        return True, json.dumps(res, ensure_ascii=False)

    if name == "archive_get_team_heartbeats":
        thresh = float(args.get("offline_threshold_hours") if args.get("offline_threshold_hours") is not None else 24.0)
        res = build_team_heartbeats_report(ops_dir, offline_threshold_hours=max(0.5, min(thresh, 720.0)))
        return True, json.dumps(res, ensure_ascii=False)

    return None
