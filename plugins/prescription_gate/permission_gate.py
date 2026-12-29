#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O4 万物药库与安全免疫部 — F04 零免责权限门禁（plugins/prescription_gate/permission_gate.py）。
硬边界：
1) 所有高危动作（删除数据、外部写操作、资金/付费、凭证签发）必须持有经人类签批的 ApprovalReceipt；
2) HMAC-SHA256 验签 + 单次 nonce 防重放 + TTL 过期拦截 + tenant_id/action_scope/target_hash 三重强绑定；
3) 零导入 plugins.wuxing_diagnosis（严格遵守单向依赖与软层隔离）。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass

HIGH_RISK_SCOPES = (
    "delete_data",
    "external_write",
    "billing_charge",
    "credential_issue",
    "effective_chart_commit",
)


class PermissionGateError(PermissionError):
    """Raised when a high-risk action fails zero-waiver PermissionGate verification."""


@dataclass(frozen=True)
class ApprovalReceipt:
    receipt_id: str
    tenant_id: str
    approved_by: str
    action_scope: str
    target_hash: str
    nonce: str
    issued_at: float
    expires_at: float
    signature: str


def compute_target_hash(target_descriptor: str) -> str:
    return hashlib.sha256(str(target_descriptor or "").encode("utf-8")).hexdigest()


class PermissionGate:
    """Zero-waiver human-signed approval gate with anti-replay and tenant isolation."""

    def __init__(self, signing_secret: str | None = None) -> None:
        self._secret = (signing_secret or secrets.token_hex(32)).encode("utf-8")
        self._used_nonces: set[str] = set()

    def _sign_fields(
        self,
        receipt_id: str,
        tenant_id: str,
        approved_by: str,
        action_scope: str,
        target_hash: str,
        nonce: str,
        issued_at: float,
        expires_at: float,
    ) -> str:
        msg = f"{receipt_id}|{tenant_id}|{approved_by}|{action_scope}|{target_hash}|{nonce}|{issued_at:.3f}|{expires_at:.3f}"
        return hmac.new(self._secret, msg.encode("utf-8"), hashlib.sha256).hexdigest()

    def issue_receipt(
        self,
        *,
        tenant_id: str,
        approved_by: str,
        action_scope: str,
        target_descriptor: str,
        ttl_sec: float = 300.0,
        now: float | None = None,
    ) -> ApprovalReceipt:
        tid = str(tenant_id or "").strip()
        approver = str(approved_by or "").strip()
        scope = str(action_scope or "").strip()
        if not tid or not approver:
            raise ValueError("tenant_id and approved_by are required")
        if scope not in HIGH_RISK_SCOPES:
            raise ValueError(f"unsupported action_scope: {scope}")
        ts = float(now if now is not None else time.time())
        exp = ts + max(1.0, float(ttl_sec))
        rid = f"APR-{secrets.token_hex(6).upper()}"
        nonce = secrets.token_hex(12)
        thash = compute_target_hash(target_descriptor)
        sig = self._sign_fields(rid, tid, approver, scope, thash, nonce, ts, exp)
        return ApprovalReceipt(
            receipt_id=rid,
            tenant_id=tid,
            approved_by=approver,
            action_scope=scope,
            target_hash=thash,
            nonce=nonce,
            issued_at=ts,
            expires_at=exp,
            signature=sig,
        )

    def verify_and_consume(
        self,
        receipt: ApprovalReceipt | None,
        *,
        expected_tenant_id: str,
        expected_scope: str,
        expected_target_descriptor: str,
        now: float | None = None,
    ) -> str:
        """Fail-closed verification; consumes single-use nonce on success and returns receipt_id."""
        if receipt is None:
            raise PermissionGateError("missing approval receipt")
        if receipt.tenant_id != expected_tenant_id:
            raise PermissionGateError("cross-tenant receipt rejected")
        if receipt.action_scope != expected_scope:
            raise PermissionGateError("action_scope mismatch")
        if receipt.target_hash != compute_target_hash(expected_target_descriptor):
            raise PermissionGateError("target_hash mismatch")
        ts = float(now if now is not None else time.time())
        if ts > receipt.expires_at:
            raise PermissionGateError("approval receipt expired")
        if receipt.nonce in self._used_nonces:
            raise PermissionGateError("approval receipt replay rejected")
        expected_sig = self._sign_fields(
            receipt.receipt_id,
            receipt.tenant_id,
            receipt.approved_by,
            receipt.action_scope,
            receipt.target_hash,
            receipt.nonce,
            receipt.issued_at,
            receipt.expires_at,
        )
        if not hmac.compare_digest(expected_sig, receipt.signature):
            raise PermissionGateError("approval receipt signature invalid")
        self._used_nonces.add(receipt.nonce)
        return receipt.receipt_id
