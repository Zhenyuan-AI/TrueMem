#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
System-Level Reported-Issue Auto-Router (apps/gateway/issue_router.py).

Ensures routine L1 technical/mirror/PR/permission/department escalations are
automatically triaged to the coordinator (`antigravity` / active coordinator)
instead of piling up in the owner's `needs_boss` queue.
Only genuine L2 owner-boundary matters (billing/payment/card, destructive delete,
external account registration/SMS/CAPTCHA, or supreme rule/direction changes)
route to `boss` + `needs_boss`.
"""

from __future__ import annotations

_L2_OWNER_KEYWORDS = (
    "付费", "充值", "绑卡", "扣费", "付款", "账单", "购买", "续费", "开卡",
    "删库", "永久删除", "不可逆删除", "清库", "销毁数据",
    "外部账号", "外部注册", "手机号", "短信验证", "验证码", "实名认证", "google登录", "配对确认",
    "最高规则", "宪法", "方向拍板", "商业定价", "对外发布",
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
) -> tuple[str, str, str, str]:
    """Return (recipient, initial_state, goal_text, acceptance_text) for archive_report_issue."""
    combined = f"{title or ''} {detail or ''}".lower()
    if any(kw in combined for kw in _L2_OWNER_KEYWORDS):
        return (
            "boss",
            "needs_boss",
            "涉及 L2 主人边界（付费/预算/删库/外部账号/方向拍板），请老板在任务大厅批示后推进",
            "老板在任务大厅批示放行或关闭本异常单",
        )
    coord = str(coordinator_handle or "antigravity").strip() or "antigravity"
    return (
        coord,
        "open",
        "系统已自动分流至协调席统筹处理（L1 技术/协同/镜像/PR 边界问题，不阻塞老板）",
        "协调席或对应分部完成定位修复并闭环本异常单",
    )
