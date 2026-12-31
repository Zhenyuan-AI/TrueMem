#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
System-Level Reported-Issue Auto-Router (apps/gateway/issue_router.py).

Ensures routine L1 technical/mirror/PR/permission/department escalations from
non-coordinator bots are automatically triaged to the active coordinator
instead of piling up in the owner's `needs_boss` queue.
Genuine L2 owner-boundary matters (billing/payment/card, destructive delete,
external account registration/SMS/CAPTCHA, supreme rule/direction decisions,
urgent/critical escalations, or escalations raised BY the coordinator itself)
route directly to `boss` + `needs_boss` (zero self-looping back to coordinator).
"""

from __future__ import annotations

import re
from typing import Any

_ISSUE_PREFIX_RE = re.compile(r"^(?:【员工上报\s*[·・]\s*[^】]{1,40}】\s*)+")
_ACTIVE_ISSUE_STATES = {"open", "in_progress", "needs_boss", "blocked"}


def format_issue_title(reporter_handle: str, title: str) -> str:
    """Format reported-issue title cleanly without doubling `【员工上报 · ...】` prefixes."""
    ag = str(reporter_handle or "api").strip()[:32] or "api"
    clean = _ISSUE_PREFIX_RE.sub("", str(title or "").strip()).strip()
    return f"【员工上报 · {ag}】{clean}"[:120]


def find_duplicate_issue_ticket(
    tickets: list[dict[str, Any]],
    *,
    reporter_handle: str,
    related_ticket_id: str,
    title: str,
) -> dict[str, Any] | None:
    """Find an existing active reported-issue ticket matching the same `related_ticket_id`
    or normalized `(reporter, title)` so repeated escalations merge idempotently."""
    rep_low = str(reporter_handle or "").strip().lower()
    rel_u = str(related_ticket_id or "").strip().upper()
    norm_t = _ISSUE_PREFIX_RE.sub("", str(title or "").strip()).strip().lower()
    for it in reversed(tickets or []):
        if not isinstance(it, dict):
            continue
        if str(it.get("state") or "").strip().lower() not in _ACTIVE_ISSUE_STATES:
            continue
        it_title = str(it.get("title") or "").strip()
        if not it_title.startswith("【员工上报"):
            continue
        it_ref = str(it.get("ticket_ref") or "").strip().upper()
        if rel_u and it_ref == rel_u:
            return it
        it_rep = str(it.get("created_by") or "").strip().lower()
        it_norm = _ISSUE_PREFIX_RE.sub("", it_title).strip().lower()
        if rep_low and it_rep == rep_low and norm_t and it_norm == norm_t:
            return it
    return None

_L2_OWNER_KEYWORDS = (
    "付费", "充值", "绑卡", "扣费", "付款", "账单", "购买", "续费", "开卡",
    "删库", "永久删除", "不可逆删除", "清库", "销毁数据",
    "外部账号", "外部注册", "手机号", "短信验证", "验证码", "实名认证", "google登录", "配对确认",
    "最高规则", "宪法", "方向拍板", "商业定价", "对外发布", "需拍板", "请老板", "主人拍板", "主人确认",
    "payment", "billing", "budget", "预算", "credit card", "captcha", "external account", "drop database",
)

_L1_TECH_OVERRIDE_KEYWORDS = (
    "只读镜像", "镜像不可读", "pr流水线", "r-034", "单文件上限", "行数棘轮",
    "after_seq", "游标", "单测", "测试失败", "商业洁净", "dotfiles",
    "分部", "职责", "l1_read_and_archive", "pr_author", "代码写入", "代码开发",
)


def route_reported_issue(
    title: str,
    detail: str,
    *,
    coordinator_handle: str = "antigravity",
    reporter_handle: str = "",
    severity: str = "high",
) -> tuple[str, str, str, str]:
    """Return (recipient, initial_state, goal_text, acceptance_text) for archive_report_issue."""
    combined = f"{title or ''} {detail or ''}".lower()
    coord = str(coordinator_handle or "antigravity").strip() or "antigravity"
    rep = str(reporter_handle or "").strip().lower()
    sev = str(severity or "high").strip().lower()

    is_coord_self_escalating = bool(rep) and rep == coord.lower()
    is_urgent = sev in ("critical", "urgent")
    if is_coord_self_escalating or is_urgent or any(kw in combined for kw in _L2_OWNER_KEYWORDS):
        return (
            "boss",
            "needs_boss",
            "涉及 L2 主人边界或协调席直报拍板事项，请老板在任务大厅批示后推进",
            "老板在任务大厅批示放行或关闭本异常单",
        )
    return (
        coord,
        "open",
        "系统已自动分流至协调席统筹处理（L1 技术/协同/镜像/PR 边界问题，不阻塞老板）",
        "协调席或对应分部完成定位修复并闭环本异常单",
    )
