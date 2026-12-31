#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Governance & Daily Check-In MCP Tool Schemas (apps/mcp_tools/governance_schemas.py)."""

from __future__ import annotations

from typing import Any

GOVERNANCE_TOOLS: list[dict[str, Any]] = [
    {
        "name": "archive_submit_daily_report",
        "description": (
            "【共用日报与效能账本提交】提交或更新本人当日一条精简结构化日报（写入 ops_memory/daily_reports.json），"
            "替代在各子仓散写长篇日记，同时记录当日巡检轮次、有效轮次与额度占比供全队复盘。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "done_today": {"type": "string", "description": "今日核心产出与结单摘要（<=500字，必填）"},
                "blocked_on": {"type": "string", "description": "当前卡点或待拍板单号（可选，<=300字）"},
                "next_tomorrow": {"type": "string", "description": "明日首要推进项（可选，<=300字）"},
                "date_str": {"type": "string", "description": "日期 YYYY-MM-DD（可选，默认北京今日）"},
                "poll_rounds": {"type": "integer", "description": "当日总巡检轮次（可选）"},
                "idle_rounds": {"type": "integer", "description": "当日空转轮次（可选）"},
                "productive_rounds": {"type": "integer", "description": "当日有实质产出轮次（可选）"},
                "quota_used_pct": {"type": "number", "description": "当日模型额度占用百分比 0~100（可选）"},
            },
            "required": ["done_today"],
            "additionalProperties": False,
        },
    },
    {
        "name": "archive_query_daily_reports",
        "description": "【共用日报查询】按日期、成员或最近天数查询全队统一结构化日报账本（daily_reports.json）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "date_str": {"type": "string", "description": "按精确日期 YYYY-MM-DD 过滤（可选）"},
                "agent": {"type": "string", "description": "按成员名过滤（可选）"},
                "days": {"type": "integer", "description": "未指定 date_str 时回看最近天数（默认 7）"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "archive_get_team_heartbeats",
        "description": (
            "【全员心跳与负载总表】查看全体在役成员的最近打卡时间、离线时长、在线状态、在办工单与待审队列计数"
            "（自动排除已退场历史档案成员，防止向离线或退场席位误派单）。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "offline_threshold_hours": {
                    "type": "number",
                    "description": "判定离线阈值小时数（默认 24）",
                },
            },
            "additionalProperties": False,
        },
    },
]

GOVERNANCE_TOOL_SCOPES: dict[str, str] = {
    "archive_submit_daily_report": "ticket:access",
    "archive_query_daily_reports": "memory:read",
    "archive_get_team_heartbeats": "memory:read",
}
