#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O3 可插拔生态撮合与后天演化策略件（plugins/wuxing_diagnosis/engine/ecology_matcher.py）。
严格遵循「可拆卸、可替换、可回退」原则，零耦合数据库或 HTTP 层：
1) 相生接力（GENERATES）：木→火→土→金→水→木，用于推荐最佳上下游交棒搭档；
2) 相克制衡（OVERCOMES）：木→土→水→火→金→木，用于推荐最佳异构红队复核官（防同质化盲区）；
3) 后天履约演化（compute_acquired_evolution）：基于客观履约指标平滑修正后天有效盘，带可回溯增量与归一化。
"""

from __future__ import annotations

from typing import Any

from core.contracts.wuxing import WUXING_KEYS

# 相生：A 生 B（上下游顺畅接力）
GENERATES: dict[str, str] = {
    "wood": "fire",
    "fire": "earth",
    "earth": "metal",
    "metal": "water",
    "water": "wood",
}

# 相克：A 克 B（异构审校制衡；B 的盲区最适合由克 B 的 A 来把关）
OVERCOMES: dict[str, str] = {
    "wood": "earth",
    "earth": "water",
    "water": "fire",
    "fire": "metal",
    "metal": "wood",
}

OVERCOME_BY: dict[str, str] = {v: k for k, v in OVERCOMES.items()}


def _dom_element(profile: dict[str, Any]) -> str:
    dom = str(profile.get("dominant_element") or "").strip()
    if dom in WUXING_KEYS:
        return dom
    scores = profile.get("live_scores") or profile.get("natal_scores") or {}
    return max(WUXING_KEYS, key=lambda k: float(scores.get(k, 0.0)))


def recommend_handoff_peers(
    author_profile: dict[str, Any],
    peer_profiles: list[dict[str, Any]],
    *,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """按「相生接力」为当前 Bot 推荐最契合的下游交棒搭档。"""
    author_name = str(author_profile.get("bot") or "").strip().lower()
    author_el = _dom_element(author_profile)
    ideal_next = GENERATES[author_el]
    second_next = GENERATES[ideal_next]

    scored: list[tuple[float, str, dict[str, Any]]] = []
    for p in peer_profiles:
        pname = str(p.get("bot") or "").strip()
        if not pname or pname.lower() == author_name:
            continue
        p_el = _dom_element(p)
        p_scores = p.get("live_scores") or p.get("natal_scores") or {}
        base = float(p_scores.get(ideal_next, 0.2))
        if p_el == ideal_next:
            affinity = round(0.85 + base * 0.15, 4)
            relation = f"相生直连（{author_el}→{p_el}）"
        elif p_el == second_next:
            affinity = round(0.65 + base * 0.15, 4)
            relation = f"相生延伸（{author_el}→{ideal_next}→{p_el}）"
        else:
            affinity = round(0.35 + base * 0.20, 4)
            relation = f"常规协同（{author_el}/{p_el}）"
        scored.append((
            affinity,
            pname,
            {
                "bot": pname,
                "dominant_element": p_el,
                "affinity": affinity,
                "relation": relation,
                "advisory_only": True,
            },
        ))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [item[2] for item in scored[: max(1, int(limit))]]


def recommend_review_peers(
    author_profile: dict[str, Any],
    peer_profiles: list[dict[str, Any]],
    *,
    limit: int = 3,
) -> list[dict[str, Any]]:
    """按「相克制衡」为当前 Bot 推荐最能抓出其盲区的异构复核官。"""
    author_name = str(author_profile.get("bot") or "").strip().lower()
    author_el = _dom_element(author_profile)
    ideal_checker = OVERCOME_BY[author_el]

    scored: list[tuple[float, str, dict[str, Any]]] = []
    for p in peer_profiles:
        pname = str(p.get("bot") or "").strip()
        if not pname or pname.lower() == author_name:
            continue
        p_el = _dom_element(p)
        p_scores = p.get("live_scores") or p.get("natal_scores") or {}
        chk_power = float(p_scores.get(ideal_checker, 0.2))
        if p_el == ideal_checker:
            balance = round(0.88 + chk_power * 0.12, 4)
            relation = f"相克制衡（{p_el}克{author_el}，防同质化盲区）"
        elif p_el != author_el:
            balance = round(0.55 + chk_power * 0.20, 4)
            relation = f"异构复核（{p_el}审{author_el}）"
        else:
            balance = round(0.25 + chk_power * 0.10, 4)
            relation = f"同质提醒（同为{p_el}，建议优先选异构复核）"
        scored.append((
            balance,
            pname,
            {
                "bot": pname,
                "dominant_element": p_el,
                "balance_score": balance,
                "relation": relation,
                "advisory_only": True,
            },
        ))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [item[2] for item in scored[: max(1, int(limit))]]


def compute_acquired_evolution(
    natal_scores: dict[str, float],
    metrics: dict[str, Any],
    *,
    alpha: float = 0.20,
) -> dict[str, Any]:
    """根据客观履约成绩平滑更新后天有效盘（可逆、有界、归一 1.0）。

    metrics 支持字段：
    - done_count: 已闭环交付数（增强 fire 攻坚与 earth 收口）
    - bugs_caught: 审校抓出的真实缺陷数（增强 metal 审校与 water 洞察）
    - proposals_adopted: 被采纳的架构/方案数（增强 wood 开拓）
    - rework_count: 返工/打回数（轻微抑制过冲、增强 earth/metal 稳健校准）
    """
    a = min(0.5, max(0.0, float(alpha)))
    base = {k: max(0.05, float(natal_scores.get(k, 0.2))) for k in WUXING_KEYS}
    done_c = max(0, int(metrics.get("done_count") or 0))
    bugs_c = max(0, int(metrics.get("bugs_caught") or 0))
    prop_c = max(0, int(metrics.get("proposals_adopted") or 0))
    rework_c = max(0, int(metrics.get("rework_count") or 0))

    raw_delta = {
        "wood": min(0.15, prop_c * 0.03),
        "fire": min(0.15, done_c * 0.015) - min(0.08, rework_c * 0.02),
        "earth": min(0.15, done_c * 0.01 + rework_c * 0.015),
        "metal": min(0.18, bugs_c * 0.035 + rework_c * 0.01),
        "water": min(0.15, bugs_c * 0.02 + prop_c * 0.015),
    }

    blended = {k: max(0.05, min(0.55, base[k] + a * raw_delta[k])) for k in WUXING_KEYS}
    tot = sum(blended.values()) or 1.0
    effective = {k: round(blended[k] / tot, 6) for k in WUXING_KEYS}
    # Normalize rounding residual on largest key
    residual = round(1.0 - sum(effective.values()), 6)
    max_k = max(WUXING_KEYS, key=lambda k: effective[k])
    effective[max_k] = round(effective[max_k] + residual, 6)

    return {
        "natal_scores": {k: round(base[k], 6) for k in WUXING_KEYS},
        "effective_scores": effective,
        "applied_delta": {k: round(effective[k] - base[k], 6) for k in WUXING_KEYS},
        "alpha": a,
        "dominant_effective": max(WUXING_KEYS, key=lambda k: effective[k]),
        "advisory_only": True,
    }
