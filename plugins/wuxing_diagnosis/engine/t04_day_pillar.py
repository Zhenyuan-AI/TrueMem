#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
T-04 日柱确定性核心算法（纯标准库，零网络）。
生产唯一公式：index0 = (JDN(公历民用日, 正午整数) + 49) % 60，其中 0 = 甲子 … 59 = 癸亥。
支持 day_boundary = "zi_chu"（默认 23:00 换日）与 "midnight"（00:00 换日）。
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

GAN = "甲乙丙丁戊己庚辛壬癸"
ZHI = "子丑寅卯辰巳午未申酉戌亥"

STEM_ELEMENT = {
    "甲": ("wood", "yang"),
    "乙": ("wood", "yin"),
    "丙": ("fire", "yang"),
    "丁": ("fire", "yin"),
    "戊": ("earth", "yang"),
    "己": ("earth", "yin"),
    "庚": ("metal", "yang"),
    "辛": ("metal", "yin"),
    "壬": ("water", "yang"),
    "癸": ("water", "yin"),
}

BRANCH_ELEMENT = {
    "子": "water", "丑": "earth", "寅": "wood", "卯": "wood",
    "辰": "earth", "巳": "fire", "午": "fire", "未": "earth",
    "申": "metal", "酉": "metal", "戌": "earth", "亥": "water",
}

ALGORITHM_VERSION = "t04-v1.0"


def jdn_from_civil(y: int, m: int, d: int) -> int:
    """Proleptic Gregorian calendar date to noon integer Julian Day Number."""
    a = (14 - m) // 12
    y2 = y + 4800 - a
    m2 = m + 12 * a - 3
    return d + (153 * m2 + 2) // 5 + 365 * y2 + y2 // 4 - y2 // 100 + y2 // 400 - 32045


def ganzhi_name(idx: int) -> str:
    idx60 = int(idx) % 60
    return GAN[idx60 % 10] + ZHI[idx60 % 12]


def day_pillar_index(jdn: int) -> int:
    """Unique production formula: (JDN + 49) mod 60 (0 = 甲子)."""
    return (int(jdn) + 49) % 60


def day_pillar(y: int, m: int, d: int, hh: int = 12, mm: int = 0, day_boundary: str = "zi_chu") -> dict[str, Any]:
    if day_boundary not in ("zi_chu", "midnight"):
        raise ValueError("day_boundary must be zi_chu|midnight")
    eff = date(y, m, d)
    if day_boundary == "zi_chu" and hh >= 23:
        eff = eff + timedelta(days=1)
    j = jdn_from_civil(eff.year, eff.month, eff.day)
    i = day_pillar_index(j)
    return {
        "effective_date": eff.isoformat(),
        "jdn": j,
        "index0": i,
        "ganzhi": ganzhi_name(i),
        "day_boundary": day_boundary,
    }


def parse_local_iso(local_iso: str) -> tuple[int, int, int, int, int]:
    """Parse local civil ISO string 'YYYY-MM-DDTHH:MM[:SS][...]' into (y, m, d, hh, mm)."""
    raw = str(local_iso or "").strip()
    if not raw:
        raise ValueError("local_iso must be non-empty")
    # Strip trailing Z or timezone offset for civil local date/time extraction
    base = raw[:19] if len(raw) >= 19 else raw
    dt = datetime.fromisoformat(base)
    return dt.year, dt.month, dt.day, dt.hour, dt.minute


def day_pillar_from_iso(local_iso: str, day_boundary: str = "zi_chu") -> dict[str, Any]:
    y, m, d, hh, mm = parse_local_iso(local_iso)
    return day_pillar(y, m, d, hh, mm, day_boundary=day_boundary)


def hour_pillar_from_day_stem(day_stem_idx: int, hh: int) -> tuple[str, int]:
    """Five-Rats-Escape (五鼠遁) hour pillar from day stem index (0..9) and civil hour (0..23)."""
    zhi_idx = ((hh + 1) // 2) % 12
    start_stem = (day_stem_idx % 5) * 2
    stem_idx = (start_stem + zhi_idx) % 10
    # Find sexagenary index0 matching (stem_idx, zhi_idx)
    idx0 = (6 * stem_idx - 5 * zhi_idx) % 60
    return GAN[stem_idx] + ZHI[zhi_idx], idx0
