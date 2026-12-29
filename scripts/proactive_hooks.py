#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
TrueMem · 真忆母仓 个人主动引擎 — 第三层：零 Token 机械钩子层 (proactive_hooks.py — V5.0)
纯 Python 3.12+ 标准库实现（sqlite3 + json + datetime + pathlib），零第三方依赖，
零 AI Token 消耗，零自然人姓名/本机用户名/业务词/固定盘符硬编码，100% 只读探查。

核心工程原则（三层分治中的第三层）：
- 机械条件的探测全由纯代码完成，不耗费 1 个大模型 Token；
- 只有当真实数据变化、对话安静窗口命中、报错突增、追踪到期或定时脉冲到达时，才向第一层运行时发出触发信号；
- 所有钩子状态持久化在物理隔离的 ops_memory/engine/hooks_state.json（绝不触碰 vault/）。
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import dream_agent as dagent  # noqa: E402

DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DEFAULT_ENGINE_DIR = REPO_ROOT / "ops_memory" / "engine"

HOOK_TYPES: dict[str, dict[str, str]] = {
    "quiet_after_chat": {
        "label": "对话安静后回看钩子",
        "desc": "检测到本机 AI 刚有密集对话写入、且随后安静达到设定分钟数时触发",
    },
    "new_sessions": {
        "label": "新记忆增量钩子",
        "desc": "当无损母仓新入库会话数达到设定阈值时触发",
    },
    "error_spike": {
        "label": "AI 报错突增钩子",
        "desc": "当多工具执行轨迹中新增报错数达到阈值时触发，驱动 AI 进化避坑",
    },
    "tracker_due": {
        "label": "追踪项到期钩子",
        "desc": "当用户点选「追踪」的长线事项到达复查时间点时触发",
    },
    "schedule_pulse": {
        "label": "早中晚与夜间脉冲钩子",
        "desc": "在设定的早/中/晚巡视时间窗或键鼠闲置窗口触发（带冷却防刷屏）",
    },
}


def default_hooks_state() -> dict[str, Any]:
    return {
        "last_seen_sessions": 0,
        "last_seen_errors": 0,
        "last_db_mtime": 0.0,
        "last_activity_ts": 0.0,
        "quiet_reviewed_for_mtime": 0.0,
        "last_pulse_slots": {},
        "updated_at": "",
    }


def load_hooks_state(engine_dir: Path = DEFAULT_ENGINE_DIR) -> dict[str, Any]:
    p = engine_dir / "hooks_state.json"
    st = default_hooks_state()
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict):
                st.update(raw)
        except Exception:
            pass
    return st


def save_hooks_state(state: dict[str, Any], engine_dir: Path = DEFAULT_ENGINE_DIR) -> None:
    engine_dir.mkdir(parents=True, exist_ok=True)
    out = dict(state)
    out["updated_at"] = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
    (engine_dir / "hooks_state.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")


def _read_db_counters(db_path: Path) -> dict[str, Any]:
    """只读快速读取母仓会话数、报错数与最新落盘时间（< 5ms）。"""
    if not db_path.exists():
        return {"exists": False, "sessions": 0, "errors": 0, "db_mtime": 0.0}
    try:
        db_mtime = db_path.stat().st_mtime
        wal = Path(str(db_path) + "-wal")
        if wal.exists():
            db_mtime = max(db_mtime, wal.stat().st_mtime)
    except OSError:
        db_mtime = 0.0

    try:
        uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
        try:
            sess = int(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
            errs = int(conn.execute("SELECT COUNT(*) FROM agent_traces WHERE is_error = 1").fetchone()[0])
        finally:
            conn.close()
        return {"exists": True, "sessions": sess, "errors": errs, "db_mtime": db_mtime}
    except Exception:
        return {"exists": True, "sessions": 0, "errors": 0, "db_mtime": db_mtime}


def _load_due_trackers(engine_dir: Path, now_dt: dt.datetime) -> list[dict[str, Any]]:
    tp = engine_dir / "trackers.json"
    if not tp.exists():
        return []
    try:
        data = json.loads(tp.read_text(encoding="utf-8", errors="replace"))
        items = data.get("trackers") if isinstance(data, dict) else []
    except Exception:
        return []
    due: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or item.get("status") != "active":
            continue
        nxt = str(item.get("next_check_at") or "").strip()
        if not nxt:
            due.append(item)
            continue
        try:
            ndt = dt.datetime.strptime(nxt[:19], "%Y-%m-%d %H:%M:%S")
            if ndt <= now_dt:
                due.append(item)
        except ValueError:
            due.append(item)
    return due


def probe_all_hooks(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    engine_dir: Path = DEFAULT_ENGINE_DIR,
    now_ts: float | None = None,
    idle_seconds: float | None = None,
    quiet_minutes: int = 15,
    new_session_threshold: int = 3,
    error_spike_threshold: int = 5,
    pulse_hours: tuple[int, ...] = (8, 13, 21),
    persist_activity: bool = True,
) -> dict[str, Any]:
    """
    一次性机械探查全部 5 个零 Token 钩子状态，返回每个钩子的实测指标与触发判定。
    绝不调用任何 LLM，耗时 < 15ms。
    """
    now_t = float(now_ts if now_ts is not None else time.time())
    now_dt = (
        dt.datetime.fromtimestamp(now_t)
        if now_ts is not None
        else dt.datetime.fromtimestamp(now_t, dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None)
    )
    today_key = now_dt.strftime("%Y-%m-%d")
    idle_sec = float(idle_seconds if idle_seconds is not None else dagent.get_system_idle_seconds())

    counters = _read_db_counters(db_path)
    state = load_hooks_state(engine_dir)

    # First-time baseline initialization (avoid false spike on very first boot)
    dirty_state = False
    if state["last_seen_sessions"] == 0 and counters["sessions"] > 0 and not state.get("updated_at"):
        state["last_seen_sessions"] = counters["sessions"]
        state["last_seen_errors"] = counters["errors"]
        state["last_db_mtime"] = counters["db_mtime"]
        state["quiet_reviewed_for_mtime"] = counters["db_mtime"]
        dirty_state = True

    if counters["db_mtime"] > float(state.get("last_db_mtime") or 0.0) + 1.0:
        state["last_db_mtime"] = counters["db_mtime"]
        state["last_activity_ts"] = counters["db_mtime"]
        dirty_state = True

    if dirty_state and persist_activity:
        save_hooks_state(state, engine_dir)

    # 1. quiet_after_chat: recently active within 3h AND quiet for >= quiet_minutes AND not yet reviewed
    db_mtime = float(counters["db_mtime"] or 0.0)
    reviewed_mtime = float(state.get("quiet_reviewed_for_mtime") or 0.0)
    quiet_elapsed_min = round(max(0.0, (now_t - db_mtime) / 60.0), 1) if db_mtime > 0 else 0.0
    has_unreviewed_chat = db_mtime > reviewed_mtime + 1.0
    quiet_triggered = bool(
        counters["exists"]
        and counters["sessions"] > 0
        and has_unreviewed_chat
        and quiet_minutes <= quiet_elapsed_min <= 240.0
    )
    if not counters["exists"] or counters["sessions"] == 0:
        quiet_reason = "母仓暂无会话数据"
    elif not has_unreviewed_chat:
        quiet_reason = f"最新对话已回看（距上次写入 {quiet_elapsed_min} 分钟）"
    elif quiet_elapsed_min < quiet_minutes:
        quiet_reason = f"检测到新对话活跃中，安静满 {quiet_minutes} 分钟后自动触发（当前 {quiet_elapsed_min}m）"
    elif quiet_elapsed_min > 240.0:
        quiet_reason = f"距上次写入已超 4 小时（{quiet_elapsed_min}m），转由定时脉冲接管"
    else:
        quiet_reason = f"对话安静已满 {quiet_elapsed_min} 分钟，命中「静默后回看」条件"

    # 2. new_sessions: delta since last acknowledged baseline
    sess_delta = max(0, int(counters["sessions"]) - int(state.get("last_seen_sessions") or 0))
    new_sess_triggered = bool(counters["sessions"] > 0 and sess_delta >= max(1, int(new_session_threshold)))
    new_sess_reason = (
        f"新增 {sess_delta} 场会话，已达阈值（{new_session_threshold} 场）"
        if new_sess_triggered
        else f"距上次处理新增 {sess_delta} / {new_session_threshold} 场会话"
    )

    # 3. error_spike: new tool errors delta
    err_delta = max(0, int(counters["errors"]) - int(state.get("last_seen_errors") or 0))
    err_triggered = bool(counters["sessions"] > 0 and err_delta >= max(1, int(error_spike_threshold)))
    err_reason = (
        f"新增 {err_delta} 处工具执行报错，已达进化诊断阈值（{error_spike_threshold} 处）"
        if err_triggered
        else f"距上次诊断新增 {err_delta} / {error_spike_threshold} 处工具报错"
    )

    # 4. tracker_due: active user-subscribed trackers whose next_check_at <= now
    due_trackers = _load_due_trackers(engine_dir, now_dt)
    tracker_triggered = len(due_trackers) > 0
    tracker_reason = (
        f"有 {len(due_trackers)} 项正在追踪的事项到达复查时间"
        if tracker_triggered
        else "当前无到期追踪项（无变化保持安静）"
    )

    # 5. schedule_pulse: morning / noon / evening slot (each fires at most once per day) OR idle >= 20m at night
    pulse_slots = state.get("last_pulse_slots") or {}
    cur_hour = now_dt.hour
    active_slot = ""
    for h in pulse_hours:
        if h <= cur_hour <= h + 1:
            slot_key = f"{today_key}@{h:02d}"
            if not pulse_slots.get(slot_key):
                active_slot = slot_key
                break
    is_idle_night = (cur_hour >= 23 or cur_hour < 7) and idle_sec >= 1200
    night_slot = f"{today_key}@night"
    if not active_slot and is_idle_night and not pulse_slots.get(night_slot):
        active_slot = night_slot

    pulse_triggered = bool(counters["sessions"] > 0 and active_slot)
    pulse_reason = (
        f"命中巡视脉冲窗口 {active_slot}（键鼠闲置 {int(idle_sec // 60)} 分钟）"
        if pulse_triggered
        else f"等待下一巡视窗口（早/中/晚 {', '.join(f'{h:02d}:00' for h in pulse_hours)} · 当前闲置 {int(idle_sec // 60)} 分钟）"
    )

    hooks = {
        "quiet_after_chat": {
            "id": "quiet_after_chat",
            **HOOK_TYPES["quiet_after_chat"],
            "triggered": quiet_triggered,
            "reason": quiet_reason,
            "metric": {"quiet_minutes": quiet_elapsed_min, "threshold": quiet_minutes, "unreviewed": has_unreviewed_chat},
        },
        "new_sessions": {
            "id": "new_sessions",
            **HOOK_TYPES["new_sessions"],
            "triggered": new_sess_triggered,
            "reason": new_sess_reason,
            "metric": {"delta": sess_delta, "threshold": new_session_threshold, "total": counters["sessions"]},
        },
        "error_spike": {
            "id": "error_spike",
            **HOOK_TYPES["error_spike"],
            "triggered": err_triggered,
            "reason": err_reason,
            "metric": {"delta": err_delta, "threshold": error_spike_threshold, "total": counters["errors"]},
        },
        "tracker_due": {
            "id": "tracker_due",
            **HOOK_TYPES["tracker_due"],
            "triggered": tracker_triggered,
            "reason": tracker_reason,
            "metric": {"due_count": len(due_trackers), "due_ids": [t.get("tracker_id", "") for t in due_trackers[:10]]},
        },
        "schedule_pulse": {
            "id": "schedule_pulse",
            **HOOK_TYPES["schedule_pulse"],
            "triggered": pulse_triggered,
            "reason": pulse_reason,
            "metric": {"active_slot": active_slot, "idle_minutes": int(idle_sec // 60)},
        },
    }

    return {
        "probed_at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "db_sessions": counters["sessions"],
        "db_errors": counters["errors"],
        "idle_seconds": int(idle_sec),
        "any_triggered": any(h["triggered"] for h in hooks.values()),
        "triggered_ids": [k for k, v in hooks.items() if v["triggered"]],
        "hooks": hooks,
    }


def acknowledge_hook(
    hook_id: str,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    engine_dir: Path = DEFAULT_ENGINE_DIR,
    slot_key: str = "",
) -> dict[str, Any]:
    """驱动器成功执行后推进对应钩子水位，防止同一变化被重复触发。"""
    counters = _read_db_counters(db_path)
    state = load_hooks_state(engine_dir)
    if hook_id == "quiet_after_chat":
        state["quiet_reviewed_for_mtime"] = counters["db_mtime"]
        state["last_db_mtime"] = counters["db_mtime"]
    elif hook_id == "new_sessions":
        state["last_seen_sessions"] = counters["sessions"]
    elif hook_id == "error_spike":
        state["last_seen_errors"] = counters["errors"]
    elif hook_id == "schedule_pulse" and slot_key:
        slots = dict(state.get("last_pulse_slots") or {})
        slots[slot_key] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        # Keep only recent 20 slots
        if len(slots) > 20:
            for k in sorted(slots.keys())[:-20]:
                slots.pop(k, None)
        state["last_pulse_slots"] = slots
    save_hooks_state(state, engine_dir)
    return state


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(probe_all_hooks(), ensure_ascii=False, indent=2))
