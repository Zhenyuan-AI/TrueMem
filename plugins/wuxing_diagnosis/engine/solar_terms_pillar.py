#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
O3-S4 精确节气表 · 年柱/月柱替换件（plugins/wuxing_diagnosis/engine/solar_terms_pillar.py）。

- 纯标准库、纯函数确定性：零网络、零文件外写、零系统时钟；同输入同表同输出；
- 按 O3-S4 详设 v1.0：立春换年、12 个「节(jie)」半开区间切月 [at_utc, next at_utc)、
  交节那一秒即属新月；比较统一在 UTC 整数秒上做，与时区/DST 无关；中气(qi)不切月；
- 表越界 / 缺下一节 / 缺下一立春 / 缺条一律 fail-closed 抛 SolarTermsError，不近似、不外推；
- WUXING_ENABLED=0 时整块零参与；
- 表须先过 S2 三件套校验：本模块验 V2 自洽 + manifest.sha256（原始字节）+ 年份完整；
  节气数值来源可热插拔注入，本模块不内置任何节气真值。

表结构（S2 件1 规范化）：dict{"terms":[{name, lon_deg, kind, at_utc}, ...]} 或行列表；
manifest（S2 件2）：dict{sha256, range?, precision_sec?, ...}，sha256 为表文件原始字节摘要。
"""

from __future__ import annotations

import bisect
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Any

SCHEMA_VERSION = "o3.solar-terms.v1"
ALGORITHM_VERSION = "o3-s4-solar-terms-v1"
INDEX0_STATUS = "provisional_standard_sexagenary_pending_k0_receipt"
GAN = "甲乙丙丁戊己庚辛壬癸"
ZHI = "子丑寅卯辰巳午未申酉戌亥"

# 24 节气：名, 太阳视黄经(度), kind（S2 件1 定值：每 15° 一格，立春 315°，春分 0°）
TERM_SPECS: tuple[tuple[str, int, str], ...] = (
    ("小寒", 285, "jie"), ("大寒", 300, "qi"), ("立春", 315, "jie"), ("雨水", 330, "qi"),
    ("惊蛰", 345, "jie"), ("春分", 0, "qi"), ("清明", 15, "jie"), ("谷雨", 30, "qi"),
    ("立夏", 45, "jie"), ("小满", 60, "qi"), ("芒种", 75, "jie"), ("夏至", 90, "qi"),
    ("小暑", 105, "jie"), ("大暑", 120, "qi"), ("立秋", 135, "jie"), ("处暑", 150, "qi"),
    ("白露", 165, "jie"), ("秋分", 180, "qi"), ("寒露", 195, "jie"), ("霜降", 210, "qi"),
    ("立冬", 225, "jie"), ("小雪", 240, "qi"), ("大雪", 255, "jie"), ("冬至", 270, "qi"),
)
TERM_KIND = {n: k for n, _, k in TERM_SPECS}
TERM_LON = {n: lon for n, lon, _ in TERM_SPECS}
# 节 → 月序 index（寅=0 … 丑=11），O3-S4 §二 月建表
JIE_MONTH_INDEX = {
    "立春": 0, "惊蛰": 1, "清明": 2, "立夏": 3, "芒种": 4, "小暑": 5,
    "立秋": 6, "白露": 7, "寒露": 8, "立冬": 9, "大雪": 10, "小寒": 11,
}
GAP_MIN_SEC = 1270080  # 14.7 天（S2 V2 告警下限）
GAP_MAX_SEC = 1365120  # 15.8 天（S2 V2 告警上限）
NEAR_BOUNDARY_SEC = 60
_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class SolarTermsError(ValueError):
    """节气表 / 年月柱 fail-closed 错误（不复用 WuxingContractError：本模块零内部依赖）。"""


def is_wuxing_enabled() -> bool:
    raw = str(os.environ.get("WUXING_ENABLED", "1")).strip().lower()
    return raw not in ("0", "false", "off", "no")


def _require_enabled() -> None:
    if not is_wuxing_enabled():
        raise SolarTermsError("WUXING_ENABLED=0: wuxing engine is disabled (solar terms zero participation)")


def _iso_z_to_utc_seconds(text: Any) -> int:
    if not isinstance(text, str) or not _UTC_RE.match(text):
        raise SolarTermsError(f"at_utc 须为到秒的 UTC ISO-8601 串 YYYY-MM-DDTHH:MM:SSZ：{text!r}")
    try:
        dt = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise SolarTermsError(f"at_utc 非合法日历时刻：{text!r}（{exc}）") from exc
    delta = dt - _EPOCH
    return int(delta.days * 86400 + delta.seconds)


def to_utc_seconds(iso_text: Any) -> int:
    """带时区的 ISO 瞬时 → UTC 整数秒；裸本地时间 fail-closed（M5：同时刻不同时区表示同结果）。"""
    _require_enabled()
    raw = str(iso_text or "").strip()
    if not raw:
        raise SolarTermsError("iso_text 不可为空")
    try:
        dt = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw)
    except ValueError as exc:
        raise SolarTermsError(f"iso_text 非法：{iso_text!r}") from exc
    if dt.tzinfo is None:
        raise SolarTermsError("瞬时须带时区偏移（如 +08:00 或 Z）；裸本地时间不接受")
    delta = dt.astimezone(timezone.utc) - _EPOCH
    return int(delta.days * 86400 + delta.seconds)


class SolarTermTable:
    """已校验的节气表快照（不可变视图）。"""

    def __init__(self, entries: list[dict[str, Any]], warnings: list[str], manifest: dict[str, Any] | None):
        self.entries = tuple(MappingProxyType(dict(e)) for e in entries)
        self.warnings = tuple(warnings)
        self.manifest = MappingProxyType(dict(manifest or {}))
        jie = [e for e in self.entries if e["kind"] == "jie"]
        self.jies = tuple(jie)
        self._jie_times = tuple(e["at_utc"] for e in jie)
        self._by_name_year = {(e["name"], e["year"]): e for e in entries}
        lc = [e for e in jie if e["name"] == "立春"]
        self._lc_times = tuple(e["at_utc"] for e in lc)
        self._lc_years = tuple(e["year"] for e in lc)
        years = sorted({e["year"] for e in entries})
        self.range_years = (years[0], years[-1])

    def __len__(self) -> int:
        return len(self.entries)


def _normalize_payload(payload: Any) -> tuple[list[Any], Any]:
    if isinstance(payload, dict):
        rows = payload.get("terms", payload.get("rows"))
        if rows is None:
            raise SolarTermsError("节气表须含 terms 数组")
        return rows, payload.get("range")
    return payload, None


def load_solar_terms_table(source: Any, manifest: dict[str, Any] | None = None) -> SolarTermTable:
    """加载并校验节气表。source: 文件路径 | 原始 bytes | dict{"terms":[...],"range":?} | 行列表。"""
    _require_enabled()
    raw_bytes: bytes | None = None
    if isinstance(source, (str, Path)):
        raw_bytes = Path(source).read_bytes()
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SolarTermsError(f"节气表文件不是合法 UTF-8 JSON：{exc}") from exc
    elif isinstance(source, (bytes, bytearray)):
        raw_bytes = bytes(source)
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SolarTermsError(f"节气表字节不是合法 UTF-8 JSON：{exc}") from exc
    else:
        payload = source
    rows, declared_range = _normalize_payload(payload)
    if manifest is not None:
        if not isinstance(manifest, dict):
            raise SolarTermsError("manifest 须为 dict")
        sha = manifest.get("sha256")
        if sha:
            if raw_bytes is None:
                raise SolarTermsError("manifest.sha256 校验需原始字节（传文件路径或 bytes），拒绝未校验加载")
            if hashlib.sha256(raw_bytes).hexdigest().lower() != str(sha).strip().lower():
                raise SolarTermsError("节气表 sha256 与 manifest 不符，拒绝加载")
        m_range = manifest.get("range")
        if m_range is not None:
            declared_range = m_range  # 形态校验统一在 _build_table 做，非法一律拒载
    return _build_table(rows, manifest or {}, declared_range)


def _build_table(rows: Any, manifest: dict[str, Any], declared_range: Any) -> SolarTermTable:
    if not isinstance(rows, (list, tuple)) or not rows:
        raise SolarTermsError("节气表 terms 为空")
    entries: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    for i, r in enumerate(rows, 1):
        if not isinstance(r, dict):
            raise SolarTermsError(f"第 {i} 行须为对象")
        name, at, kind, lon = r.get("name"), r.get("at_utc"), r.get("kind"), r.get("lon_deg")
        if name not in TERM_KIND:
            raise SolarTermsError(f"第 {i} 行未知节气名 {name!r}")
        if kind != TERM_KIND[name]:
            raise SolarTermsError(f"第 {i} 行 {name} 的 kind={kind!r} 应为 {TERM_KIND[name]!r}")
        if isinstance(lon, bool) or not isinstance(lon, (int, float)) or float(lon) != float(TERM_LON[name]):
            raise SolarTermsError(f"第 {i} 行 {name} 的 lon_deg={lon!r} 应为 {TERM_LON[name]}")
        ts = _iso_z_to_utc_seconds(at)
        year = int(at[:4])
        if (name, year) in seen:
            raise SolarTermsError(f"{year} 年 {name} 重复")
        seen.add((name, year))
        entries.append({"name": name, "kind": kind, "lon_deg": int(lon), "at_utc": ts, "at_utc_text": at, "year": year})
    entries.sort(key=lambda e: e["at_utc"])
    order = {n: i for i, (n, _, _) in enumerate(TERM_SPECS)}
    for a, b in zip(entries, entries[1:]):
        if a["at_utc"] == b["at_utc"]:
            raise SolarTermsError(f"交节时刻重复：{a['at_utc_text']}（{a['name']}/{b['name']}）")
        if (order[a["name"]] + 1) % 24 != order[b["name"]]:
            raise SolarTermsError(f"节气循环序错位：{a['name']}→{b['name']}（{b['at_utc_text']}）；24 节气须按固定循环序交替")
    years = sorted({e["year"] for e in entries})
    if declared_range is not None:
        ok_shape = (isinstance(declared_range, (list, tuple)) and len(declared_range) == 2
                    and all(isinstance(x, int) and not isinstance(x, bool) for x in declared_range)
                    and declared_range[0] <= declared_range[1])
        if not ok_shape:
            raise SolarTermsError(f"range 非法（须 [from_year, to_year] 整数且 lo<=hi）：{declared_range!r}")
        lo, hi = declared_range
        for y in range(lo, hi + 1):
            if y not in years:
                raise SolarTermsError(f"节气表覆盖不包含 {y} 年")
        if years[0] < lo or years[-1] > hi:
            raise SolarTermsError("节气表含越界年份")
    if years != list(range(years[0], years[-1] + 1)):
        raise SolarTermsError("节气表年份不连续（缺整年）")
    for y in years:
        ys = [e for e in entries if e["year"] == y]
        n_jie = sum(1 for e in ys if e["kind"] == "jie")
        n_qi = sum(1 for e in ys if e["kind"] == "qi")
        if len(ys) != 24 or n_jie != 12 or n_qi != 12 or {e["name"] for e in ys} != set(TERM_KIND):
            raise SolarTermsError(f"{y} 年节气不全：共 {len(ys)} 条（jie={n_jie}, qi={n_qi}），须 24 条 12 节 12 气")
    warnings: list[str] = []
    for a, b in zip(entries, entries[1:]):
        gap = b["at_utc"] - a["at_utc"]
        if not (GAP_MIN_SEC <= gap <= GAP_MAX_SEC):
            warnings.append(f"间距告警 {a['at_utc_text']}→{b['at_utc_text']} 间隔 {gap / 86400:.3f} 天不在 14.7–15.8")
    return SolarTermTable(entries, warnings, manifest)


def _coerce_table(table: Any) -> SolarTermTable:
    if not isinstance(table, SolarTermTable):
        raise SolarTermsError("table 须为 load_solar_terms_table 返回的 SolarTermTable")
    return table


def _check_t(t_utc: Any) -> int:
    if isinstance(t_utc, bool) or not isinstance(t_utc, int):
        raise SolarTermsError("t_utc 须为整数 UTC Unix 秒")
    return t_utc


def solar_term_at(table: SolarTermTable, term_id: str, year: int) -> int:
    """返 UTC Unix 秒；缺条 fail-closed。"""
    tbl = _coerce_table(table)
    _require_enabled()
    if isinstance(year, bool) or not isinstance(year, int):
        raise SolarTermsError("year 须为整数")
    e = tbl._by_name_year.get((term_id, year))
    if e is None:
        raise SolarTermsError(f"节气表覆盖不包含 {year} 年的 {term_id}")
    return e["at_utc"]


def _jie_gap(table: SolarTermTable, t_utc: int) -> int:
    i = bisect.bisect_right(table._jie_times, t_utc)
    cands = []
    if i > 0:
        cands.append(t_utc - table._jie_times[i - 1])
    if i < len(table._jie_times):
        cands.append(table._jie_times[i] - t_utc)
    return min(cands) if cands else 10 ** 18


def month_index_from_instant(table: SolarTermTable, t_utc: int) -> int:
    """最大且 ≤ t 的节 → 月序 0..11（寅=0）；越界或缺下一节 fail-closed。"""
    tbl = _coerce_table(table)
    _require_enabled()
    _check_t(t_utc)
    i = bisect.bisect_right(tbl._jie_times, t_utc) - 1
    if i < 0:
        raise SolarTermsError("节气表覆盖不包含该时刻（早于表中首个节）")
    if i + 1 >= len(tbl._jie_times):
        raise SolarTermsError("节气表缺下一节，fail-closed")
    return JIE_MONTH_INDEX[tbl.jies[i]["name"]]


def five_tigers_yin_stem(year_stem_idx: int) -> int:
    """五虎遁：年干 → 寅月天干 index（甲己丙/乙庚戊/丙辛庚/丁壬壬/戊癸甲）。"""
    _require_enabled()
    if isinstance(year_stem_idx, bool) or not isinstance(year_stem_idx, int) or not 0 <= year_stem_idx <= 9:
        raise SolarTermsError("year_stem_idx 须为 0..9 整数")
    return (year_stem_idx * 2 + 2) % 10


def five_tigers_month_pillar(year_stem_idx: int, month_index: int) -> dict[str, Any]:
    """纯算术：给定年干与月序（寅=0），返月干支（不含边界信息）。"""
    _require_enabled()
    if isinstance(month_index, bool) or not isinstance(month_index, int) or not 0 <= month_index <= 11:
        raise SolarTermsError("month_index 须为 0..11 整数")
    stem = (five_tigers_yin_stem(year_stem_idx) + month_index) % 10
    branch = (month_index + 2) % 12
    idx0 = (6 * stem - 5 * branch) % 60
    return {"gan_zhi": GAN[stem] + ZHI[branch], "stem_index": stem, "branch_index": branch,
            "index0": idx0, "index0_status": INDEX0_STATUS}


def year_pillar(table: SolarTermTable, t_utc: int) -> dict[str, Any]:
    """立春换年：最大且 ≤ t 的立春所在公历年干；等于交节秒即新年。

    须存在下一立春（与 month_index_from_instant 的「缺下一节」对称），否则 fail-closed 不外推；
    boundary_within_60s 取双侧最近立春距离（交节前 60 秒内同样标 True，与月柱对称）。
    """
    tbl = _coerce_table(table)
    _require_enabled()
    _check_t(t_utc)
    i = bisect.bisect_right(tbl._lc_times, t_utc) - 1
    if i < 0:
        raise SolarTermsError("节气表覆盖不包含该时刻（早于表中首个立春）")
    if i + 1 >= len(tbl._lc_times):
        raise SolarTermsError("节气表缺下一立春，fail-closed（不外推）")
    year = tbl._lc_years[i]
    idx0 = (year - 1984) % 60
    gap = min(t_utc - tbl._lc_times[i], tbl._lc_times[i + 1] - t_utc)
    return {"gan_zhi": GAN[idx0 % 10] + ZHI[idx0 % 12], "stem_index": idx0 % 10, "branch_index": idx0 % 12,
            "index0": idx0, "index0_status": INDEX0_STATUS, "year": year,
            "boundary_at_utc": tbl._lc_times[i], "boundary_within_60s": gap <= NEAR_BOUNDARY_SEC}


def month_pillar(table: SolarTermTable, t_utc: int) -> dict[str, Any]:
    """12 节半开区间 [当节, 下一节) 定月支；月干按先换年后的年干五虎遁。"""
    tbl = _coerce_table(table)
    _require_enabled()
    _check_t(t_utc)
    mi = month_index_from_instant(tbl, t_utc)
    yp = year_pillar(tbl, t_utc)
    p = five_tigers_month_pillar(yp["stem_index"], mi)
    j = bisect.bisect_right(tbl._jie_times, t_utc) - 1
    p.update({"month_index": mi, "boundary_at_utc": tbl._jie_times[j],
              "boundary_within_60s": _jie_gap(tbl, t_utc) <= NEAR_BOUNDARY_SEC})
    return p


def year_month_pillars(table: SolarTermTable, t_utc: int) -> dict[str, Any]:
    """热替换入口：一次给出年柱/月柱字典（可直接 PillarSlot(gan_zhi=..., index0=...)）。"""
    tbl = _coerce_table(table)
    _check_t(t_utc)
    return {"year": year_pillar(tbl, t_utc), "month": month_pillar(tbl, t_utc),
            "provenance": {"algorithm_version": ALGORITHM_VERSION, "table_range": list(tbl.range_years),
                           "table_sha256": str(tbl.manifest.get("sha256", "")),
                           "rule": "lichun_new_year__12_jie_half_open_utc", "tz_independent": True}}
