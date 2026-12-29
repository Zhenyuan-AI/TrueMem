#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O3 Implicit WuXing Classifier for Memory Documents and Tickets
(plugins/wuxing_diagnosis/engine/wuxing_classifier.py).

Maps domains, task natures, and knowledge topics onto the unified 5-element coordinate system:
- wood  (木): 架构、设计、方案、开荒、创新、规划、跨模块
- fire  (火): 编码、前端、推进、攻坚、性能、提速、上线
- earth (土): 存储、数据库、合并、归档、台账、协调、打包
- metal (金): 质检、审计、门禁、安全、复核、缺陷、边界
- water (水): 检索、做梦、调研、日志、推演、算法、洞察

Strictly detachable: returns None when WUXING_ENABLED=0.
"""

from __future__ import annotations

import os
from typing import Iterable

from core.contracts.teams import EcologyTag
from core.contracts.wuxing import WUXING_KEYS

ELEMENT_KEYWORDS: dict[str, tuple[str, ...]] = {
    "wood": (
        "架构", "设计", "方案", "开荒", "创新", "规划", "提案", "原型", "生态", "蓝图",
        "architecture", "design", "rfc", "proposal", "plan", "scaffold",
    ),
    "fire": (
        "编码", "前端", "界面", "推进", "攻坚", "性能", "提速", "流畅", "上线", "渲染",
        "ade", "vite", "react", "ui", "perf", "ship", "feature", "gpu",
    ),
    "earth": (
        "存储", "数据库", "合并", "合入", "归档", "台账", "协调", "打包", "备份", "同步",
        "sqlite", "wal", "storage", "merge", "ledger", "team", "sync", "backup",
    ),
    "metal": (
        "质检", "审计", "门禁", "安全", "复核", "缺陷", "边界", "权限", "红队", "校验",
        "qa", "audit", "gate", "security", "boundary", "verify", "guard", "fix",
    ),
    "water": (
        "检索", "做梦", "调研", "日志", "推演", "算法", "洞察", "向量", "节气", "记忆",
        "search", "dream", "research", "trace", "embed", "algorithm", "memory",
    ),
}


def _is_enabled() -> bool:
    raw = str(os.environ.get("WUXING_ENABLED", "1")).strip().lower()
    return raw not in ("0", "false", "off", "no")


def classify_text_wuxing(
    title: str,
    body: str = "",
    tags: Iterable[str] = (),
) -> EcologyTag | None:
    """Classify a memory note or ticket into normalized 5-element scores (advisory_only=True)."""
    if not _is_enabled():
        return None
    combined = " ".join([str(title or ""), str(body or ""), " ".join(str(t) for t in (tags or ()))]).lower()
    raw_hits: dict[str, float] = {k: 0.2 for k in WUXING_KEYS}
    matched_total = 0
    for el, words in ELEMENT_KEYWORDS.items():
        for w in words:
            if w in combined:
                # Title hits carry slightly higher weight
                weight = 1.5 if w in str(title or "").lower() else 1.0
                raw_hits[el] += weight
                matched_total += 1
    tot = sum(raw_hits.values()) or 1.0
    scores = {k: round(raw_hits[k] / tot, 4) for k in WUXING_KEYS}
    primary = max(WUXING_KEYS, key=lambda k: scores[k])
    conf = min(0.95, round(0.35 + 0.12 * matched_total, 4))
    return EcologyTag(
        primary_element=primary,
        scores=scores,
        confidence=conf,
        advisory_only=True,
    )
