#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O3 隐性系统层 Bot 五行生态驱动引擎（plugins/wuxing_diagnosis/engine/bot_ecology_driver.py）。
职责：
1) 每个 Bot 驻扎/接入母仓时，自动以其入驻时空（或 Boss 显式设定的出厂时间）生成稳定先天盘；
2) 每天/每年自动叠加当下流日能量，实时计算该 Bot 当日的有效五行分布与决策/协作倾向；
3) 隐性注入上游组织生态（ecology_hint）并供前端「点开 Bot 即看实时属性面板」消费；
4) 严格遵守 advisory_only=True 与 WUXING_ENABLED=0 零参与隔离。
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from core.contracts.wuxing import WUXING_KEYS, BirthInput
from plugins.wuxing_diagnosis.engine.reference_engine import ReferenceWuxingEngine, is_wuxing_enabled
from plugins.wuxing_diagnosis.engine.t04_day_pillar import parse_local_iso

_CST = timezone(timedelta(hours=8))

# Process-local memory cache keyed by (ops_dir, bot_name, day_key, meta_mtime_ns, hb_mtime_ns, persist_birth)
_LIVE_PROFILE_CACHE: dict[tuple[str, str, str, int, int, bool], dict[str, Any]] = {}
_LIVE_PROFILE_CACHE_MAX = 512


def _file_mtime_ns(path: Path) -> int:
    try:
        st = path.stat()
        return int(st.st_mtime_ns)
    except OSError:
        return 0


def clear_live_profile_cache() -> None:
    """Clear in-memory Bot live profile cache (e.g. after birth time update or tests)."""
    _LIVE_PROFILE_CACHE.clear()

ELEMENT_LABELS = {
    "wood": "木",
    "fire": "火",
    "earth": "土",
    "metal": "金",
    "water": "水",
}

DAILY_STANCE_MAP: dict[str, dict[str, str]] = {
    "wood": {
        "archetype": "开拓探索型",
        "decision_bias": "今日木气偏旺，适合架构破题、发散探索、提出新方案与跨模块串接。",
        "preferred_tasks": "方案起草 / 架构设计 / 跨分部协同",
        "watchout": "注意收口边界，避免同时新开过多支线。",
    },
    "fire": {
        "archetype": "攻坚推进型",
        "decision_bias": "今日火气偏旺，适合高强度编码、冲锋攻坚、快速把阻塞切片推上线。",
        "preferred_tasks": "核心编码 / 性能排障 / 快速交付",
        "watchout": "提交前多复核边界与单测，避免操之过急。",
    },
    "earth": {
        "archetype": "稳健收口型",
        "decision_bias": "今日土气偏旺，适合合龙收尾、数据对账、文档归档与稳定性加固。",
        "preferred_tasks": "合并集成 / 对账核验 / 运维兜底",
        "watchout": "遇到阻塞点及时主动上报，不过度保守拖延。",
    },
    "metal": {
        "archetype": "锐利审校型",
        "decision_bias": "今日金气偏旺，适合红队审计、代码复核、挑刺抓虫与权限/边界裁剪。",
        "preferred_tasks": "代码复核 / 安全审计 / 缺陷回归",
        "watchout": "给出问题的同时附带最小可行修复建议。",
    },
    "water": {
        "archetype": "沉潜洞察型",
        "decision_bias": "今日水气偏旺，适合底层调研、复杂日志排查、记忆蒸馏与抽象建模。",
        "preferred_tasks": "根因分析 / 深度调研 / 记忆沉淀",
        "watchout": "调研形成阶段结论后及时落盘同步，避免久思不出。",
    },
}


def _now_cst_iso() -> str:
    return datetime.now(_CST).strftime("%Y-%m-%dT%H:%M:%S+08:00")


def _normalize_iso_string(raw: str) -> str:
    txt = str(raw or "").strip().replace(" ", "T")
    if not txt:
        return ""
    if "T" not in txt and len(txt) == 10:
        txt = f"{txt}T09:00:00"
    # Validate parseable civil date/time
    y, m, d, hh, mm = parse_local_iso(txt)
    return f"{y:04d}-{m:02d}-{d:02d}T{hh:02d}:{mm:02d}:00+08:00"


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _members_ref(meta: dict[str, Any]) -> dict[str, Any]:
    if isinstance(meta.get("members"), dict):
        return meta["members"]
    return meta


def resolve_bot_birth_info(ops_dir: Path, bot_name: str, *, persist: bool = True) -> dict[str, str]:
    """Resolve Bot factory birth timestamp: Boss explicit > join/first_checkin > auto-assign now."""
    ops = Path(ops_dir)
    meta_p = ops / "member_meta.json"
    meta = _load_json(meta_p)
    members = _members_ref(meta)
    entry = members.get(bot_name) if isinstance(members.get(bot_name), dict) else {}

    tz = str(entry.get("birth_time_zone") or "Asia/Shanghai").strip() or "Asia/Shanghai"
    explicit = _normalize_iso_string(str(entry.get("birth_local_iso") or ""))
    if explicit:
        return {
            "birth_local_iso": explicit,
            "time_zone": tz,
            "birth_source": str(entry.get("birth_source") or "boss_set"),
        }

    # Try member registration timestamp or heartbeat timestamp
    candidate = ""
    source = "auto_join"
    for k in ("registered_at", "created_at", "joined_at"):
        if entry.get(k):
            try:
                candidate = _normalize_iso_string(str(entry[k]))
                if candidate:
                    break
            except Exception:
                pass
    if not candidate:
        hb = _load_json(ops / "heartbeats.json")
        hrec = hb.get(bot_name) if isinstance(hb.get(bot_name), dict) else {}
        for k in ("first_checkin", "last_checkin"):
            if hrec.get(k):
                try:
                    candidate = _normalize_iso_string(str(hrec[k]))
                    if candidate:
                        source = "auto_first_checkin"
                        break
                except Exception:
                    pass
    if not candidate:
        candidate = _now_cst_iso()
        source = "auto_now"

    if persist and bot_name and bot_name not in ("_public", "boss"):
        if not isinstance(members.get(bot_name), dict):
            members[bot_name] = {}
        members[bot_name]["birth_local_iso"] = candidate
        members[bot_name]["birth_time_zone"] = tz
        members[bot_name]["birth_source"] = source
        try:
            _save_json(meta_p, meta)
        except OSError:
            pass
    return {"birth_local_iso": candidate, "time_zone": tz, "birth_source": source}


def set_bot_birth_iso(ops_dir: Path, bot_name: str, birth_local_iso: str, time_zone: str = "Asia/Shanghai") -> dict[str, str]:
    """Allow Boss to explicitly set or adjust a Bot's factory birth timestamp."""
    bn = str(bot_name or "").strip()
    if not bn:
        raise ValueError("bot_name is required")
    norm = _normalize_iso_string(birth_local_iso)
    if not norm:
        raise ValueError("birth_local_iso is required")
    tz = str(time_zone or "Asia/Shanghai").strip() or "Asia/Shanghai"
    meta_p = Path(ops_dir) / "member_meta.json"
    meta = _load_json(meta_p)
    members = _members_ref(meta)
    if not isinstance(members.get(bn), dict):
        members[bn] = {}
    members[bn]["birth_local_iso"] = norm
    members[bn]["birth_time_zone"] = tz
    members[bn]["birth_source"] = "boss_set"
    _save_json(meta_p, meta)
    clear_live_profile_cache()
    return {"birth_local_iso": norm, "time_zone": tz, "birth_source": "boss_set"}


def compute_bot_live_profile(
    ops_dir: Path,
    bot_name: str,
    *,
    now_local_iso: str | None = None,
    persist_birth: bool = True,
) -> dict[str, Any] | None:
    """Compute a Bot's congenital DNA + live daily transit energy + daily decision stance."""
    if not is_wuxing_enabled():
        return None
    bn = str(bot_name or "").strip()
    if not bn:
        return None
    ops = Path(ops_dir)
    now_iso = _normalize_iso_string(now_local_iso) if now_local_iso else _now_cst_iso()
    day_key = now_iso[:10]
    meta_mtime = _file_mtime_ns(ops / "member_meta.json")
    hb_mtime = _file_mtime_ns(ops / "heartbeats.json")
    cache_key = (str(ops), bn, day_key, meta_mtime, hb_mtime, bool(persist_birth))
    cached = _LIVE_PROFILE_CACHE.get(cache_key)
    if cached is not None:
        return dict(cached)

    binfo = resolve_bot_birth_info(ops, bn, persist=persist_birth)

    eng = ReferenceWuxingEngine()
    bi = BirthInput(birth_local_iso=binfo["birth_local_iso"], time_zone=binfo["time_zone"], day_boundary="zi_chu")
    chart = eng.compute_natal_chart(bi)
    transit = eng.compute_transit(chart, now_iso)

    natal_scores = {k: round(float(getattr(chart.natal_wuxing_scores, k)), 4) for k in WUXING_KEYS}
    live_raw = {k: natal_scores[k] * 0.70 + float(transit.flow.get(k, 0.0)) * 0.30 for k in WUXING_KEYS}
    tot = sum(live_raw.values()) or 1.0
    live_scores = {k: round(live_raw[k] / tot, 4) for k in WUXING_KEYS}

    dom_el = max(WUXING_KEYS, key=lambda k: live_scores[k])
    weak_el = min(WUXING_KEYS, key=lambda k: live_scores[k])
    stance = DAILY_STANCE_MAP[dom_el]

    result = {
        "bot": bn,
        "birth_local_iso": binfo["birth_local_iso"],
        "birth_source": binfo["birth_source"],
        "time_zone": binfo["time_zone"],
        "today_local_iso": now_iso,
        "today_day_pillar": {"gan_zhi": transit.day_pillar.gan_zhi, "index0": transit.day_pillar.index0},
        "pillars": {
            "year": {"gan_zhi": chart.pillars.year.gan_zhi, "index0": chart.pillars.year.index0},
            "month": {"gan_zhi": chart.pillars.month.gan_zhi, "index0": chart.pillars.month.index0},
            "day": {"gan_zhi": chart.pillars.day.gan_zhi, "index0": chart.pillars.day.index0},
            "hour": {"gan_zhi": chart.pillars.hour.gan_zhi, "index0": chart.pillars.hour.index0},
        },
        "day_master": {
            "stem": chart.day_master.stem,
            "element": chart.day_master.element,
            "element_zh": ELEMENT_LABELS[chart.day_master.element],
            "yin_yang": chart.day_master.yin_yang,
        },
        "natal_scores": natal_scores,
        "live_scores": live_scores,
        "yin_yang_vector": {
            "polarity": chart.yin_yang_vector.polarity,
            "temperature": chart.yin_yang_vector.temperature,
            "density": chart.yin_yang_vector.density,
            "velocity": chart.yin_yang_vector.velocity,
        },
        "dominant_element": dom_el,
        "dominant_element_zh": ELEMENT_LABELS[dom_el],
        "weak_element": weak_el,
        "weak_element_zh": ELEMENT_LABELS[weak_el],
        "daily_stance": stance,
        "certainty_level": chart.certainty.level,
        "advisory_only": True,
    }
    if len(_LIVE_PROFILE_CACHE) >= _LIVE_PROFILE_CACHE_MAX:
        _LIVE_PROFILE_CACHE.clear()
    # Re-read meta_mtime in case persist_birth updated member_meta.json
    final_meta_mtime = _file_mtime_ns(ops / "member_meta.json")
    _LIVE_PROFILE_CACHE[(str(ops), bn, day_key, final_meta_mtime, hb_mtime, bool(persist_birth))] = result
    return dict(result)
