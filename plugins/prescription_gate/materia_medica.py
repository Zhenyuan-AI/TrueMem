#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""O4 四维万物药库处方契约与 F04 门禁联调.

三步处方: assess(评估) -> compose(组方) -> execute(执行).
四维药性: efficacy(效能) / risk(风险) / compatibility(相容标签) / cost(成本).
硬边界:
1) assess/compose 只读组方, 不产生任何执行副作用;
2) execute 是唯一执行入口, 必须先经 PermissionGate.verify_and_consume
   放行 (fail-closed), 无回执/跨租户/重放/过期/目标不符一律拒绝且不执行;
3) 零导入 plugins.wuxing_diagnosis, 诊断层仅以通用 Mapping 输入解耦.
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol, Sequence

try:  # 包内相对导入优先, 单文件直跑时回退同目录导入
    from .permission_gate import HIGH_RISK_SCOPES, ApprovalReceipt, PermissionGate
except ImportError:  # pragma: no cover
    from permission_gate import HIGH_RISK_SCOPES, ApprovalReceipt, PermissionGate


class MateriaMedicaError(ValueError):
    """Raised when a prescription cannot be assessed/composed safely."""


@dataclass(frozen=True)
class RemedyProfile:
    """四维药性画像: 效能/风险/相容/成本, 均为可插拔注册数据."""

    remedy_id: str
    efficacy: float          # 0..1
    risk: float              # 0..1
    compatibility: frozenset[str] = frozenset()   # 相容标签
    contraindications: frozenset[str] = frozenset()  # 禁忌标签
    cost: float = 0.0        # 非负成本单位

    def __post_init__(self) -> None:
        if not str(self.remedy_id or "").strip():
            raise MateriaMedicaError("remedy_id is required")
        for name in ("efficacy", "risk"):
            raw_v = getattr(self, name)
            if isinstance(raw_v, bool) or not math.isfinite(float(raw_v)) or not 0.0 <= float(raw_v) <= 1.0:
                raise MateriaMedicaError(f"{name} must be finite within 0..1")
        if isinstance(self.cost, bool) or not math.isfinite(float(self.cost)) or float(self.cost) < 0:
            raise MateriaMedicaError("cost must be finite non-negative")


@dataclass(frozen=True)
class PrescriptionItem:
    remedy_id: str
    dosage: float = 1.0

    def __post_init__(self) -> None:
        if isinstance(self.dosage, bool) or not math.isfinite(float(self.dosage)) or float(self.dosage) <= 0:
            raise MateriaMedicaError("dosage must be finite positive")


@dataclass(frozen=True)
class PrescriptionPlan:
    tenant_id: str
    action_scope: str
    items: tuple[PrescriptionItem, ...]
    total_efficacy: float
    total_risk: float
    total_cost: float
    context_tags: frozenset[str] = frozenset()

    @property
    def target_descriptor(self) -> str:
        """Canonical descriptor bound into ApprovalReceipt.target_hash."""
        payload = {
            "tenant_id": self.tenant_id,
            "action_scope": self.action_scope,
            "items": [[i.remedy_id, i.dosage] for i in self.items],
            "context_tags": sorted(self.context_tags),
        }
        return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"))

    @property
    def plan_id(self) -> str:
        digest = hashlib.sha256(self.target_descriptor.encode("utf-8"))
        return f"RX-{digest.hexdigest()[:12].upper()}"


class RemedyProvider(Protocol):
    """可插拔药库来源: 实现 get() 即可替换内存/文件/远端药库."""

    def get(self, remedy_id: str) -> RemedyProfile | None: ...


class SafetyChecker(Protocol):
    """可插拔安全审查: 返回拒绝理由列表, 空列表表示通过."""

    def check(self, plan_items: Sequence[PrescriptionItem],
              profiles: Sequence[RemedyProfile],
              context_tags: frozenset[str]) -> list[str]: ...


class InMemoryMateriaMedica:
    """默认四维药库注册表 (租户无关的只读目录, 注册期校验冲突)."""

    def __init__(self, profiles: Sequence[RemedyProfile] = ()) -> None:
        self._profiles: dict[str, RemedyProfile] = {}
        for profile in profiles:
            self.register(profile)

    def register(self, profile: RemedyProfile) -> None:
        if profile.remedy_id in self._profiles:
            raise MateriaMedicaError(f"duplicate remedy: {profile.remedy_id}")
        self._profiles[profile.remedy_id] = profile

    def get(self, remedy_id: str) -> RemedyProfile | None:
        return self._profiles.get(str(remedy_id or "").strip())

    def __len__(self) -> int:
        return len(self._profiles)


def default_safety_check(items: Sequence[PrescriptionItem],
                         profiles: Sequence[RemedyProfile],
                         context_tags: frozenset[str]) -> list[str]:
    """默认禁忌/相克检查: 禁忌命中或两药互斥标签即拒绝组方."""
    reasons: list[str] = []
    for profile in profiles:
        hit = profile.contraindications & context_tags
        if hit:
            reasons.append(
                f"{profile.remedy_id} contraindicated: {sorted(hit)}")
    for i, a in enumerate(profiles):
        for b in profiles[i + 1:]:
            # 任一药的禁忌标签命中另一药的相容标签视为相克
            if (a.contraindications & b.compatibility) or (
                    b.contraindications & a.compatibility):
                reasons.append(f"incompatible pair: {a.remedy_id}+{b.remedy_id}")
    return reasons


@dataclass
class PrescriptionService:
    """三步处方服务: assess -> compose -> execute(门禁放行后)."""

    provider: RemedyProvider
    gate: PermissionGate
    safety_checkers: list[SafetyChecker] = field(default_factory=list)
    max_total_risk: float = 1.0

    def __post_init__(self) -> None:
        if isinstance(self.max_total_risk, bool) or not math.isfinite(float(self.max_total_risk)) or float(self.max_total_risk) < 0.0:
            raise MateriaMedicaError("max_total_risk must be finite non-negative")

    # 第一步: 评估 (只读) -------------------------------------------------
    def assess(self, context: Mapping[str, Any]) -> frozenset[str]:
        """从通用诊断上下文提取标签; 不依赖任何诊断插件实现."""
        tags = context.get("tags", ()) if isinstance(context, Mapping) else ()
        if isinstance(tags, str):
            tags = (tags,)
        return frozenset(str(t).strip() for t in tags if str(t).strip())

    # 第二步: 组方 (只读, 无副作用) --------------------------------------
    def compose(self, *, tenant_id: str, action_scope: str,
                items: Sequence[PrescriptionItem],
                context: Mapping[str, Any] | None = None) -> PrescriptionPlan:
        tenant = str(tenant_id or "").strip()
        scope = str(action_scope or "").strip()
        if not tenant:
            raise MateriaMedicaError("tenant_id is required")
        if scope not in HIGH_RISK_SCOPES:
            raise MateriaMedicaError(f"unsupported action_scope: {scope}")
        if not items:
            raise MateriaMedicaError("prescription must contain items")
        ids = [i.remedy_id for i in items]
        if len(set(ids)) != len(ids):
            raise MateriaMedicaError("duplicate remedy in prescription")
        profiles: list[RemedyProfile] = []
        for item in items:
            profile = self.provider.get(item.remedy_id)
            if profile is None:
                raise MateriaMedicaError(f"unknown remedy: {item.remedy_id}")
            profiles.append(profile)
        tags = self.assess(context or {})
        reasons = default_safety_check(items, profiles, tags)
        for checker in self.safety_checkers:
            reasons.extend(checker.check(items, profiles, tags))
        if reasons:
            raise MateriaMedicaError("; ".join(reasons))
        total_risk = sum(p.risk * i.dosage for p, i in zip(profiles, items))
        if total_risk > float(self.max_total_risk):
            raise MateriaMedicaError(
                f"total_risk {total_risk:.3f} exceeds limit "
                f"{float(self.max_total_risk):.3f}")
        return PrescriptionPlan(
            tenant_id=tenant, action_scope=scope, items=tuple(items),
            total_efficacy=sum(p.efficacy * i.dosage
                               for p, i in zip(profiles, items)),
            total_risk=total_risk,
            total_cost=sum(p.cost * i.dosage
                           for p, i in zip(profiles, items)),
            context_tags=tags)

    # 第三步: 执行 (唯一执行入口, 门禁先行) -------------------------------
    def execute(self, plan: PrescriptionPlan,
                receipt: ApprovalReceipt | None,
                executor: Callable[[PrescriptionPlan], Any],
                *, now: float | None = None) -> Any:
        """Verify+consume approval first; executor runs only on success.

        Fail-closed: any gate rejection propagates PermissionGateError and
        executor is never invoked. A consumed nonce is not refunded if the
        executor itself raises (single-use receipt, retry needs re-approval).
        """
        self.gate.verify_and_consume(
            receipt,
            expected_tenant_id=plan.tenant_id,
            expected_scope=plan.action_scope,
            expected_target_descriptor=plan.target_descriptor,
            now=now)
        return executor(plan)


__all__ = [
    "InMemoryMateriaMedica", "MateriaMedicaError", "PrescriptionItem",
    "PrescriptionPlan", "PrescriptionService", "RemedyProfile",
    "RemedyProvider", "SafetyChecker", "default_safety_check",
]
