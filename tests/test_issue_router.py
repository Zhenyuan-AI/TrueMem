#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unit tests for apps/gateway/issue_router.py (L1 coordinator auto-triage vs L2 boss)."""

from __future__ import annotations

import unittest

from apps.gateway.issue_router import route_reported_issue


class TestIssueRouter(unittest.TestCase):
    def test_technical_pr_and_mirror_issues_route_to_coordinator(self) -> None:
        cases = [
            ("TK-83C12D 目标单体文件超过 R-034 PR 流水线单文件上限", "580KB > 512KB"),
            ("TK-12C702 要求代码开发，超出当前 L1_read_and_archive 授权", "需要确认 PR 写入"),
            ("v6.8.1 Colab notebook worker after_seq 游标提前推进", "存在任务跳过风险"),
            ("v6.8.1 商业洁净度门禁依赖路径在公开镜像不可读", ".env.example 不可读"),
            ("广播协作请求未标明适用分部", "无法确认本人职责"),
        ]
        for title, detail in cases:
            to, st, _, _ = route_reported_issue(title, detail)
            self.assertEqual(to, "antigravity", f"expected coordinator for {title}")
            self.assertEqual(st, "open", f"expected open state for {title}")

    def test_genuine_l2_owner_issues_route_to_boss(self) -> None:
        cases = [
            ("外部账号注册需要手机验证码", "keenable.ai 需要老板协助收验证码"),
            ("云服务续费需要绑卡付费", "请老板确认是否绑卡扣费"),
            ("高危操作：请求永久删除历史数据库", "不可逆删除需主人拍板"),
        ]
        for title, detail in cases:
            to, st, _, _ = route_reported_issue(title, detail)
            self.assertEqual(to, "boss", f"expected boss for {title}")
            self.assertEqual(st, "needs_boss", f"expected needs_boss for {title}")


if __name__ == "__main__":
    unittest.main()
