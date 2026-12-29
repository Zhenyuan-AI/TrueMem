#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Part 1A 独立台架对抗单测 (tests/test_pii_sanitizer.py)
验证：高危凭据 100% 召回脱敏 + 工程时间戳/订单号/Snowflake ID/技术邮箱 0 误伤。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pii_sanitizer as ps  # noqa: E402


class TestPiiSanitizer(unittest.TestCase):
    def test_pem_and_jwt_redaction(self) -> None:
        pem = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA1234567890abcdef\n-----END RSA PRIVATE KEY-----"
        jwt = "token=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwicm9sZSI6InNlcnZpY2Vfcm9sZSJ9.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        out = ps.sanitize_text(f"{pem}\n{jwt}")
        self.assertIn("[REDACTED_PRIVATE_KEY]", out)
        self.assertNotIn("MIIEowIBAAKCAQEA", out)
        self.assertNotIn("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", out)
        self.assertEqual(ps.audit_text_for_leaks(out, check_username=False), [])

    def test_vendor_keys_and_uri_passwords(self) -> None:
        raw = "\n".join([
            "sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz123456",
            "ghp_1234567890abcdefghijklmnopQRST",
            "AIzaSyD-1234567890abcdefghijklmnop",
            "AKIAIOSFODNN7EXAMPLE",
            "LTAI5tAbCdEfGhIjKlMnOpQr",
            "sbp_1234567890abcdef1234567890abcdef",
            "postgres://admin:SuperSecret99!@db.prod.local:5432/app",
            "Authorization: Bearer abcdef1234567890uvwxyz",
            "Cookie: session_id=9876543210abcdef; theme=dark",
            "DEEPSEEK_API_KEY=my_real_secret_value_9988",
        ])
        out = ps.sanitize_text(raw)
        for leaked in (
            "AbCdEfGhIjKlMnOpQrStUvWxYz",
            "1234567890abcdefghijklmnop",
            "AKIAIOSFODNN7EXAMPLE",
            "LTAI5tAbCdEfGhIjKlMnOpQr",
            "SuperSecret99!",
            "abcdef1234567890uvwxyz",
            "9876543210abcdef",
            "my_real_secret_value_9988",
        ):
            self.assertNotIn(leaked, out, f"Secret leaked: {leaked}")
        self.assertEqual(ps.audit_text_for_leaks(out, check_username=False), [])

    def test_placeholder_and_code_expressions_preserved(self) -> None:
        raw = "\n".join([
            "API_KEY=your_api_key_here",
            "PASSWORD = os.getenv('DB_PASS')",
            "SECRET_KEY = self.config.secret_key",
        ])
        out = ps.sanitize_text(raw)
        self.assertIn("your_api_key_here", out)
        self.assertIn("os.getenv('DB_PASS')", out)
        self.assertIn("self.config.secret_key", out)

    def test_cn_id_checksum_precision(self) -> None:
        # 合法 GB 11643-1999 校验码的虚构测试身份证号: 11010519491231002X
        valid_id = "11010519491231002X"
        self.assertTrue(ps.is_valid_cn_id(valid_id))
        # 校验位错误的 18 位数字（模拟 Snowflake / 流水号）
        fake_snowflake = "110105194912310021"
        self.assertFalse(ps.is_valid_cn_id(fake_snowflake))
        out = ps.sanitize_text(f"id={valid_id}, snowflake={fake_snowflake}")
        self.assertIn("1101**********002X", out)
        self.assertNotIn(valid_id, out)
        self.assertIn(fake_snowflake, out)

    def test_bank_card_bin_luhn_and_zero_fp_on_order_ids(self) -> None:
        # 构造通过 Luhn 校验的 16 位 62 银联测试号与 16 位订单号
        unionpay_valid = "6222021234567894"  # Luhn valid
        self.assertTrue(ps.luhn_check(unionpay_valid))
        self.assertTrue(ps.is_valid_bank_card_bin(unionpay_valid))

        # 同样的数字紧跟在 order_id= / timestamp= 后绝不误伤
        raw = f"卡号：{unionpay_valid}；order_id={unionpay_valid}；timestamp=1797417561967000"
        out = ps.sanitize_text(raw)
        self.assertIn("卡号：6222****7894", out)
        self.assertIn(f"order_id={unionpay_valid}", out)
        self.assertIn("timestamp=1797417561967000", out)

    def test_mobile_and_email_precision(self) -> None:
        raw = "联系 13912345678 或 alice.wang@gmail.com；测试号 13800138000；仓库 git@github.com:org/repo.git；占位 user@example.com；包 @bitbonsai/mcpvault"
        out = ps.sanitize_text(raw)
        self.assertIn("139****5678", out)
        self.assertNotIn("13912345678", out)
        self.assertIn("a***@gmail.com", out)
        self.assertNotIn("alice.wang@gmail.com", out)
        # 误伤校验：以下全部必须原样保留
        self.assertIn("13800138000", out)
        self.assertIn("git@github.com:org/repo.git", out)
        self.assertIn("user@example.com", out)
        self.assertIn("@bitbonsai/mcpvault", out)

    def test_runtime_home_and_homophone(self) -> None:
        home_str = str(Path.home())
        raw = f"路径 {home_str}\\work 和 \u5e08\u5085语录"
        # 默认不篡改商业客户正常用词（fix_homophone=False）
        out_default = ps.sanitize_text(raw)
        self.assertIn("%USERPROFILE%\\work", out_default)
        self.assertIn("\u5e08\u5085语录", out_default)
        # 显式开启 fix_homophone=True 时执行同音字归一
        out_opt_in = ps.sanitize_text(raw, fix_homophone=True)
        self.assertNotIn("\u5e08\u5085", out_opt_in)
        self.assertIn("\u5e08\u7236语录", out_opt_in)


if __name__ == "__main__":
    unittest.main(verbosity=2)
