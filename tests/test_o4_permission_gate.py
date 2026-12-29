#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O4 F04 零免责权限门禁（plugins/prescription_gate/permission_gate.py）防绕过单测。"""

from __future__ import annotations

import dataclasses
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from plugins.prescription_gate.permission_gate import PermissionGate, PermissionGateError


class TestO4PermissionGate(unittest.TestCase):
    def test_01_valid_receipt_consumed_once_and_replay_blocked(self) -> None:
        gate = PermissionGate(signing_secret="test-secret-key")
        rcpt = gate.issue_receipt(
            tenant_id="t0",
            approved_by="boss",
            action_scope="delete_data",
            target_descriptor="file:/tmp/demo.bak",
            ttl_sec=60.0,
            now=1000.0,
        )
        rid = gate.verify_and_consume(
            rcpt,
            expected_tenant_id="t0",
            expected_scope="delete_data",
            expected_target_descriptor="file:/tmp/demo.bak",
            now=1010.0,
        )
        self.assertEqual(rid, rcpt.receipt_id)
        # Replay must be rejected
        with self.assertRaises(PermissionGateError):
            gate.verify_and_consume(
                rcpt,
                expected_tenant_id="t0",
                expected_scope="delete_data",
                expected_target_descriptor="file:/tmp/demo.bak",
                now=1011.0,
            )

    def test_02_missing_expired_tampered_cross_tenant_wrong_target_all_blocked(self) -> None:
        gate = PermissionGate(signing_secret="test-secret-key")
        rcpt = gate.issue_receipt(
            tenant_id="t0",
            approved_by="boss",
            action_scope="effective_chart_commit",
            target_descriptor="chart:nc_001:rev2",
            ttl_sec=30.0,
            now=2000.0,
        )
        # Missing receipt
        with self.assertRaises(PermissionGateError):
            gate.verify_and_consume(None, expected_tenant_id="t0", expected_scope="effective_chart_commit", expected_target_descriptor="chart:nc_001:rev2", now=2005.0)
        # Cross-tenant
        with self.assertRaises(PermissionGateError):
            gate.verify_and_consume(rcpt, expected_tenant_id="t1", expected_scope="effective_chart_commit", expected_target_descriptor="chart:nc_001:rev2", now=2005.0)
        # Wrong scope
        with self.assertRaises(PermissionGateError):
            gate.verify_and_consume(rcpt, expected_tenant_id="t0", expected_scope="delete_data", expected_target_descriptor="chart:nc_001:rev2", now=2005.0)
        # Wrong target
        with self.assertRaises(PermissionGateError):
            gate.verify_and_consume(rcpt, expected_tenant_id="t0", expected_scope="effective_chart_commit", expected_target_descriptor="chart:nc_999:rev2", now=2005.0)
        # Expired
        with self.assertRaises(PermissionGateError):
            gate.verify_and_consume(rcpt, expected_tenant_id="t0", expected_scope="effective_chart_commit", expected_target_descriptor="chart:nc_001:rev2", now=2035.0)
        # Tampered signature
        bad_sig = dataclasses.replace(rcpt, signature="0" * 64)
        with self.assertRaises(PermissionGateError):
            gate.verify_and_consume(bad_sig, expected_tenant_id="t0", expected_scope="effective_chart_commit", expected_target_descriptor="chart:nc_001:rev2", now=2005.0)


if __name__ == "__main__":
    unittest.main()
