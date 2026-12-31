#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
TrueMem · 真忆母仓 商业级 ReAct 单 Agent Dream 自省蒸馏引擎 (dream_agent.py — V2.5)
纯 Python 3.12+ 标准库实现（urllib.request + sqlite3 + json），零第三方 SDK 依赖，
零自然人姓名/本机用户名/业务词/固定盘符硬编码。

核心架构（融合 Anthropic Claude Code Auto-Dream 四阶段睡眠巩固 + 生产级 ReAct 单 Agent Harness）：
1. 多模型无锁适配层 (LLMClient)：纯标准库原生支持 OpenAI 兼容协议（DeepSeek / OpenAI / OpenRouter /
   本机 Ollama / LM Studio）、Anthropic Messages API、Google Gemini REST API，支持指数退避重试与精确 Token 计费；
2. 六工具受限 ReAct 循环 (DreamReActAgent)：
   - read_evidence_pack / read_current_memory / search_archive / inspect_session_turns / inspect_session_traces / commit_dream_memory
   - 硬护栏：max_steps=10 防跑飞、连续重复调用断路器、跨进程 .dream.lock、物理隔离只写 ops_memory/；
3. 三轨商业价值导向系统提示词：
   - USER_PREFS（合作与偏好铁律）
   - ACTIVE_DECISIONS（最新拍板与废止清单）
   - AGENT_GUARDRAILS（AI 执行避坑纪律）
4. 沙箱预校验自纠偏闭环：
   - Agent 提交草稿时先在临时沙箱目录渲染，立即触发 dream_validate 5 项硬门控；
   - 若校验失败（假 session_id / 相对时间词 / 超 100 行 / 隐私泄漏），原样打回给 ReAct 下一轮自主修复；
   - 仅当 DREAM_VALIDATE_OK 时原子晋升落盘并推进 dream_state 游标；
5. 人类主权仲裁 (dream_arbitration.json)：
   - 支持用户对每条规则点「认可置顶 (approve)」或「驳回作废 (reject)」，已驳回规则进入永久黑名单。
"""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
for _p in (str(REPO_ROOT), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import archive_store as astore  # noqa: E402
import dream_extract as dext  # noqa: E402
import dream_validate as dval  # noqa: E402
import pii_sanitizer as pii  # noqa: E402

DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DEFAULT_VAULT_DIR = REPO_ROOT / "vault"
DEFAULT_OPS_MEMORY_DIR = REPO_ROOT / "ops_memory"
DEFAULT_PC_AUDIT_JSON = REPO_ROOT / "knowledge" / "pc_audit" / "pc_audit_raw.json"

TRACK_ORDER = ("USER_PREFS", "ACTIVE_DECISIONS", "AGENT_GUARDRAILS")
TRACK_META: dict[str, dict[str, str]] = {
    "USER_PREFS": {
        "heading": "## 轨一 · 合作与偏好铁律 (USER_PREFS)",
        "label": "合作与偏好",
        "desc": "用户在沟通方式、交互直觉、输出风格与红线上的明确纠偏",
    },
    "ACTIVE_DECISIONS": {
        "heading": "## 轨二 · 最新拍板与废止清单 (ACTIVE_DECISIONS)",
        "label": "拍板与演进",
        "desc": "近期拍板的明确方向与已废止的旧路线（防止 AI 拿旧黄历瞎建议）",
    },
    "AGENT_GUARDRAILS": {
        "heading": "## 轨三 · AI 执行避坑纪律 (AGENT_GUARDRAILS)",
        "label": "AI 避坑纪律",
        "desc": "从真实工具报错、死循环与上下文压缩回退中提炼的硬止血铁律",
    },
}

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "deepseek": {
        "label": "DeepSeek (OpenAI 兼容)",
        "protocol": "openai_compat",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
    },
    "openai": {
        "label": "OpenAI (官方 / 兼容网关)",
        "protocol": "openai_compat",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4.1-mini",
        "models": ["gpt-4.1", "gpt-4.1-mini", "gpt-4o", "o4-mini"],
    },
    "anthropic": {
        "label": "Anthropic Claude",
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-sonnet-4-20250514",
        "models": ["claude-sonnet-4-20250514", "claude-opus-4-20250514", "claude-3-7-sonnet-20250219"],
    },
    "gemini": {
        "label": "Google Gemini",
        "protocol": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "gemini-3.5-flash-lite",
        "models": [
            "gemini-3.5-flash-lite",
            "gemini-3-flash-preview",
            "gemini-3.1-flash-lite",
            "gemini-3.5-flash",
            "gemini-4-hydrogen",
            "gemini-4-carbon",
            "gemini-4-neon",
        ],
    },
    "ollama": {
        "label": "本机 Ollama (零费用离线)",
        "protocol": "openai_compat",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:14b",
        "models": ["qwen2.5:14b", "qwen3:14b", "deepseek-r1:14b"],
    },
    "custom": {
        "label": "自定义 OpenAI 兼容端点",
        "protocol": "openai_compat",
        "base_url": "",
        "model": "",
        "models": [],
    },
}

RULE_LINE_RE = re.compile(r"^\s*-\s+\*\*\[(R-\d+)\]\s*([^*]+)\*\*[:：]\s*(.+)$")
SID_TOKEN_RE = re.compile(r"\b((?:wb|ag|codex|dsh|oc|ds|msql_s|msql_mem|mdlong|gact|nlm|keep|aistudio|yt)_[A-Za-z0-9_\-]{3,40})\b")


def _load_dotenv_map(repo_root: Path = REPO_ROOT) -> dict[str, str]:
    env_p = repo_root / ".env"
    out: dict[str, str] = {}
    if not env_p.exists():
        return out
    try:
        for ln in env_p.read_text(encoding="utf-8", errors="replace").splitlines():
            s = ln.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def _mask_key(key: str) -> str:
    k = str(key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return k[:2] + "****"
    return f"{k[:4]}****{k[-4:]}"


def load_dream_config(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> dict[str, Any]:
    """加载 Dream ReAct 单 Agent 模型配置（优先 ops_memory/dream_config.json，回退 .env / 环境变量）。"""
    dotenv = _load_dotenv_map()
    cfg: dict[str, Any] = {
        "provider": "deepseek",
        "protocol": "openai_compat",
        "base_url": PROVIDER_PRESETS["deepseek"]["base_url"],
        "model": PROVIDER_PRESETS["deepseek"]["model"],
        "api_key": "",
        "temperature": 0.2,
        "max_steps": 10,
        "timeout_sec": 60,
    }
    cfg_p = ops_memory_dir / "dream_config.json"
    if cfg_p.exists():
        try:
            saved = json.loads(cfg_p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(saved, dict):
                cfg.update({k: v for k, v in saved.items() if v is not None})
        except Exception:
            pass

    # Fallback to env vars only when local config key is empty
    def _env_val(*names: str) -> str:
        for n in names:
            v = os.environ.get(n) or dotenv.get(n) or ""
            if v.strip():
                return v.strip()
        return ""

    if not cfg.get("api_key"):
        for env_name in (
            "DREAM_LLM_API_KEY",
            "DEEPSEEK_API_KEY",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
            "ANTHROPIC_AUTH_TOKEN",
            "GEMINI_API_KEY",
        ):
            val = _env_val(env_name)
            if val:
                cfg["api_key"] = val
                if env_name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN") and not cfg_p.exists():
                    cfg["provider"] = "anthropic"
                    cfg["protocol"] = "anthropic"
                    cfg["base_url"] = (_env_val("ANTHROPIC_BASE_URL") or PROVIDER_PRESETS["anthropic"]["base_url"]).rstrip("/")
                    cfg["model"] = _env_val("ANTHROPIC_MODEL") or PROVIDER_PRESETS["anthropic"]["model"]
                elif env_name == "GEMINI_API_KEY" and not cfg_p.exists():
                    cfg["provider"] = "gemini"
                    cfg["protocol"] = "gemini"
                    cfg["base_url"] = (_env_val("GEMINI_BASE_URL") or PROVIDER_PRESETS["gemini"]["base_url"]).rstrip("/")
                    cfg["model"] = _env_val("GEMINI_MODEL") or PROVIDER_PRESETS["gemini"]["model"]
                elif env_name == "OPENAI_API_KEY" and not cfg_p.exists():
                    cfg["provider"] = "openai"
                    cfg["protocol"] = "openai_compat"
                    cfg["base_url"] = (_env_val("OPENAI_BASE_URL") or PROVIDER_PRESETS["openai"]["base_url"]).rstrip("/")
                    cfg["model"] = _env_val("OPENAI_MODEL") or PROVIDER_PRESETS["openai"]["model"]
                elif env_name == "DEEPSEEK_API_KEY" and not cfg_p.exists():
                    cfg["provider"] = "deepseek"
                    cfg["protocol"] = "openai_compat"
                    cfg["base_url"] = (_env_val("DEEPSEEK_BASE_URL") or PROVIDER_PRESETS["deepseek"]["base_url"]).rstrip("/")
                    cfg["model"] = _env_val("DEEPSEEK_MODEL") or PROVIDER_PRESETS["deepseek"]["model"]
                break
    if _env_val("DREAM_LLM_ENDPOINT") and not cfg_p.exists():
        cfg["base_url"] = _env_val("DREAM_LLM_ENDPOINT").rstrip("/")
    if _env_val("DREAM_LLM_MODEL") and not cfg_p.exists():
        cfg["model"] = _env_val("DREAM_LLM_MODEL")
    return cfg


def mask_dream_config(cfg: dict[str, Any]) -> dict[str, Any]:
    out = dict(cfg)
    raw_k = str(out.get("api_key") or "")
    out["has_api_key"] = bool(raw_k) or out.get("provider") == "ollama"
    out["api_key_masked"] = _mask_key(raw_k)
    out.pop("api_key", None)
    raw_profiles = out.pop("profiles", None) or {}
    masked_profiles: dict[str, dict[str, Any]] = {}
    if isinstance(raw_profiles, dict):
        for p_name, p_val in raw_profiles.items():
            if not isinstance(p_val, dict):
                continue
            pk = str(p_val.get("api_key") or "")
            masked_profiles[p_name] = {
                "protocol": str(p_val.get("protocol") or "openai_compat"),
                "base_url": str(p_val.get("base_url") or ""),
                "model": str(p_val.get("model") or ""),
                "has_api_key": bool(pk) or p_name == "ollama",
                "api_key_masked": _mask_key(pk),
            }
    out["profiles_masked"] = masked_profiles
    out["presets"] = PROVIDER_PRESETS
    return out


def save_dream_config(ops_memory_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    ops_memory_dir.mkdir(parents=True, exist_ok=True)
    cur = load_dream_config(ops_memory_dir)
    profiles: dict[str, dict[str, Any]] = {}
    if isinstance(cur.get("profiles"), dict):
        for k, v in cur["profiles"].items():
            if isinstance(v, dict):
                profiles[k] = dict(v)
    cur_prov = str(cur.get("provider") or "").strip()
    if cur_prov and cur.get("api_key") and cur_prov not in profiles:
        profiles[cur_prov] = {
            "protocol": str(cur.get("protocol") or "openai_compat"),
            "base_url": str(cur.get("base_url") or ""),
            "model": str(cur.get("model") or ""),
            "api_key": str(cur.get("api_key") or ""),
        }

    provider = str(payload.get("provider") or cur_prov or "deepseek").strip()
    preset = PROVIDER_PRESETS.get(provider, PROVIDER_PRESETS["custom"])
    saved_prof = profiles.get(provider) or {}
    protocol = str(payload.get("protocol") or saved_prof.get("protocol") or preset["protocol"]).strip()
    if protocol not in ("openai_compat", "anthropic", "gemini"):
        protocol = "openai_compat"
    base_url = str(payload.get("base_url") or saved_prof.get("base_url") or preset["base_url"]).strip().rstrip("/")
    model = str(payload.get("model") or saved_prof.get("model") or preset["model"]).strip()
    incoming_key = str(payload.get("api_key") or "").strip()
    # Keep existing key for the target provider if user didn't replace it or sent masked placeholder
    if incoming_key and "****" not in incoming_key:
        api_key = incoming_key
    elif provider == cur_prov and cur.get("api_key"):
        api_key = str(cur.get("api_key") or "")
    else:
        api_key = str(saved_prof.get("api_key") or "")
    if payload.get("clear_api_key"):
        api_key = ""
    max_steps = max(4, min(14, int(payload.get("max_steps") or cur.get("max_steps") or 10)))

    profiles[provider] = {
        "protocol": protocol,
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
    }
    new_cfg = {
        "provider": provider,
        "protocol": protocol,
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
        "profiles": profiles,
        "temperature": 0.2,
        "max_steps": max_steps,
        "timeout_sec": int(payload.get("timeout_sec") or cur.get("timeout_sec") or 60),
        "updated_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S"),
    }
    cfg_p = ops_memory_dir / "dream_config.json"
    tmp = cfg_p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(new_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(cfg_p)
    return mask_dream_config(new_cfg)


# ==================== SLEEP DAEMON CONFIG, IDLE DETECTION, SNAPSHOTS & EPISODES (V3.0) ====================
DEFAULT_SLEEP_CONFIG: dict[str, Any] = {
    "enabled": True,
    "idle_minutes": 20,
    "night_window_enabled": True,
    "night_start": "23:00",
    "night_end": "07:00",
    "cycles_per_session": 2,
    "cooldown_minutes": 180,
    "last_auto_sleep_at": "",
}


def load_sleep_config(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> dict[str, Any]:
    cfg = dict(DEFAULT_SLEEP_CONFIG)
    p = ops_memory_dir / "sleep_config.json"
    if p.exists():
        try:
            saved = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(saved, dict):
                cfg.update({k: v for k, v in saved.items() if v is not None})
        except Exception:
            pass
    return cfg


def save_sleep_config(ops_memory_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    ops_memory_dir.mkdir(parents=True, exist_ok=True)
    cur = load_sleep_config(ops_memory_dir)
    if "enabled" in payload:
        cur["enabled"] = bool(payload["enabled"])
    if "idle_minutes" in payload:
        cur["idle_minutes"] = max(5, min(240, int(payload["idle_minutes"])))
    if "night_window_enabled" in payload:
        cur["night_window_enabled"] = bool(payload["night_window_enabled"])
    for tk in ("night_start", "night_end"):
        if payload.get(tk) and re.fullmatch(r"\d{2}:\d{2}", str(payload[tk]).strip()):
            cur[tk] = str(payload[tk]).strip()
    if "cycles_per_session" in payload:
        cur["cycles_per_session"] = max(1, min(5, int(payload["cycles_per_session"])))
    if "cooldown_minutes" in payload:
        cur["cooldown_minutes"] = max(15, min(1440, int(payload["cooldown_minutes"])))
    if "last_auto_sleep_at" in payload:
        cur["last_auto_sleep_at"] = str(payload["last_auto_sleep_at"] or "")
    p = ops_memory_dir / "sleep_config.json"
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)
    return cur


def get_system_idle_seconds() -> float:
    """零依赖获取宿主机键鼠闲置秒数（Windows user32.GetLastInputInfo；其他平台返回 0.0）。"""
    if os.name != "nt":
        return 0.0
    try:
        class _LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        lii = _LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(_LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        tick_now = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
        elapsed_ms = (tick_now - (lii.dwTime & 0xFFFFFFFF)) & 0xFFFFFFFF
        return round(elapsed_ms / 1000.0, 1)
    except Exception:
        return 0.0


def _in_time_window(now_dt: dt.datetime, start_hhmm: str, end_hhmm: str) -> bool:
    try:
        sh, sm = [int(x) for x in start_hhmm.split(":")]
        eh, em = [int(x) for x in end_hhmm.split(":")]
        cur_m = now_dt.hour * 60 + now_dt.minute
        s_m = sh * 60 + sm
        e_m = eh * 60 + em
        if s_m <= e_m:
            return s_m <= cur_m <= e_m
        return cur_m >= s_m or cur_m <= e_m
    except Exception:
        return False


def evaluate_sleep_daemon_trigger(
    sleep_cfg: dict[str, Any],
    *,
    idle_sec: float,
    now_dt: dt.datetime | None = None,
) -> dict[str, Any]:
    """确定性睡眠守护唤醒判断：支持「键鼠闲置达标」或「夜间睡眠时段」，并受冷却时间保护。"""
    now = now_dt or dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None)
    if not sleep_cfg.get("enabled"):
        return {"should_sleep": False, "reason": "daemon_disabled"}
    cooldown_min = max(15, int(sleep_cfg.get("cooldown_minutes") or 180))
    last_s = str(sleep_cfg.get("last_auto_sleep_at") or "").strip()
    if last_s:
        try:
            last_dt = dt.datetime.fromisoformat(last_s)
            mins_since = (now - last_dt).total_seconds() / 60.0
            if mins_since < cooldown_min:
                return {
                    "should_sleep": False,
                    "reason": f"cooldown ({int(mins_since)}m/{cooldown_min}m)",
                    "minutes_until_ready": max(1, int(cooldown_min - mins_since)),
                }
        except Exception:
            pass
    idle_thresh_sec = max(300, int(sleep_cfg.get("idle_minutes") or 20) * 60)
    is_idle = idle_sec >= idle_thresh_sec
    in_night = bool(sleep_cfg.get("night_window_enabled")) and _in_time_window(
        now,
        str(sleep_cfg.get("night_start") or "23:00"),
        str(sleep_cfg.get("night_end") or "07:00"),
    )
    # 桌面端夜间时段要求轻微闲置 3 分钟避免抢网速；云端无键鼠 Linux 节点在夜间窗口直接按时做梦
    if is_idle:
        return {"should_sleep": True, "reason": f"idle_detected ({int(idle_sec // 60)}m)", "trigger_mode": "auto_idle"}
    if in_night and (os.name != "nt" or idle_sec >= 180):
        return {"should_sleep": True, "reason": "night_sleep_window", "trigger_mode": "auto_night"}
    return {
        "should_sleep": False,
        "reason": "user_active",
        "idle_seconds": int(idle_sec),
        "in_night_window": in_night,
    }


def _sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="replace")).hexdigest()


def create_memory_snapshot(
    ops_memory_dir: Path,
    *,
    trigger_mode: str = "dream_commit",
    model: str = "",
    diff: dict[str, Any] | None = None,
    episode_id: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Lamis Mukta 生产级双仓可回滚快照：每次写入前/后留存完整不可变版本，支持一键回滚。"""
    hist_dir = ops_memory_dir / "history"
    hist_dir.mkdir(parents=True, exist_ok=True)
    hot_p = ops_memory_dir / "HOT_RULES.md"
    ledger_p = ops_memory_dir / "HOT_WARM_COLD_LEDGER.md"
    health_p = ops_memory_dir / "AGENT_HEALTH.md"

    hot_md = hot_p.read_text(encoding="utf-8", errors="replace") if hot_p.exists() else ""
    ledger_md = ledger_p.read_text(encoding="utf-8", errors="replace") if ledger_p.exists() else ""
    health_md = health_p.read_text(encoding="utf-8", errors="replace") if health_p.exists() else ""
    digest = _sha256_text(hot_md)
    short_h = digest[:8]
    now_dt = dt.datetime.now()
    snap_id = f"snap_{now_dt.strftime('%Y%m%d_%H%M%S')}_{short_h}"
    rules_cnt = len(parse_hot_rules_file(hot_p)) if hot_p.exists() else 0

    snap_obj = {
        "snapshot_id": snap_id,
        "created_at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "sha256": digest,
        "short_hash": short_h,
        "trigger_mode": trigger_mode,
        "model": model,
        "episode_id": episode_id,
        "note": note,
        "rules_count": rules_cnt,
        "line_count": len(hot_md.splitlines()),
        "diff": diff or {},
        "hot_rules_md": hot_md,
        "ledger_md": ledger_md,
        "health_md": health_md,
    }
    target = hist_dir / f"{snap_id}.json"
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(snap_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return {k: v for k, v in snap_obj.items() if not k.endswith("_md")}


def list_memory_snapshots(ops_memory_dir: Path, limit: int = 30) -> list[dict[str, Any]]:
    hist_dir = ops_memory_dir / "history"
    if not hist_dir.exists():
        return []
    hot_p = ops_memory_dir / "HOT_RULES.md"
    cur_hash = _sha256_text(hot_p.read_text(encoding="utf-8", errors="replace")) if hot_p.exists() else ""
    items: list[dict[str, Any]] = []
    for p in sorted(hist_dir.glob("snap_*.json"), reverse=True)[:limit]:
        try:
            d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            items.append(
                {
                    "snapshot_id": d.get("snapshot_id", p.stem),
                    "created_at": d.get("created_at", ""),
                    "short_hash": d.get("short_hash", ""),
                    "sha256": d.get("sha256", ""),
                    "trigger_mode": d.get("trigger_mode", ""),
                    "model": d.get("model", ""),
                    "episode_id": d.get("episode_id", ""),
                    "note": d.get("note", ""),
                    "rules_count": int(d.get("rules_count") or 0),
                    "line_count": int(d.get("line_count") or 0),
                    "diff": d.get("diff") or {},
                    "is_current": bool(cur_hash and d.get("sha256") == cur_hash),
                }
            )
        except Exception:
            continue
    return items


def rollback_memory_snapshot(ops_memory_dir: Path, snapshot_id: str) -> dict[str, Any]:
    """一键无损回滚到任意历史快照版本（同时把回滚前状态再存一份快照，支持二次撤销）。"""
    safe_id = re.sub(r"[^A-Za-z0-9_\-]", "", str(snapshot_id or "").strip())
    if not safe_id:
        return {"ok": False, "error": "snapshot_id 不能为空"}
    snap_p = ops_memory_dir / "history" / f"{safe_id}.json"
    if not snap_p.exists():
        return {"ok": False, "error": f"未找到快照：{safe_id}"}
    data = json.loads(snap_p.read_text(encoding="utf-8", errors="replace"))
    hot_md = str(data.get("hot_rules_md") or "")
    if not hot_md.strip():
        return {"ok": False, "error": "该快照内容为空，无法回滚"}

    # 回滚前先自动备份当前状态（若哈希未留档）
    existing_hashes = {x.get("sha256") for x in list_memory_snapshots(ops_memory_dir, limit=10)}
    hot_p = ops_memory_dir / "HOT_RULES.md"
    if hot_p.exists() and _sha256_text(hot_p.read_text(encoding="utf-8", errors="replace")) not in existing_hashes:
        create_memory_snapshot(ops_memory_dir, trigger_mode="pre_rollback_backup", note=f"回滚至 {safe_id} 前自动备份")

    for fname, content in (
        ("HOT_RULES.md", hot_md),
        ("HOT_WARM_COLD_LEDGER.md", str(data.get("ledger_md") or "")),
        ("AGENT_HEALTH.md", str(data.get("health_md") or "")),
    ):
        if content:
            dst = ops_memory_dir / fname
            tmp = dst.with_suffix(".md.tmp")
            tmp.write_text(content, encoding="utf-8")
            tmp.replace(dst)

    return {
        "ok": True,
        "restored_snapshot_id": safe_id,
        "short_hash": data.get("short_hash", ""),
        "rules_count": len(parse_hot_rules_file(ops_memory_dir / "HOT_RULES.md")),
    }


def save_dream_episode(ops_memory_dir: Path, episode_obj: dict[str, Any]) -> dict[str, Any]:
    """保存一场完整的 REM 电影式梦境胶片（含分镜链路与晨间精细化分析汇报）。"""
    ep_dir = ops_memory_dir / "episodes"
    ep_dir.mkdir(parents=True, exist_ok=True)
    now_dt = dt.datetime.now()
    ep_id = str(episode_obj.get("episode_id") or f"ep_{now_dt.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}")
    rec = {
        "episode_id": ep_id,
        "created_at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "date": now_dt.strftime("%Y-%m-%d"),
        "status": str(episode_obj.get("status") or "unread"),
        "trigger_mode": str(episode_obj.get("trigger_mode") or "manual"),
        "dream_mode": str(episode_obj.get("dream_mode") or ""),
        "model": str(episode_obj.get("model") or ""),
        "title": str(episode_obj.get("title") or "未命名梦境片段"),
        "anchor_bottleneck": str(episode_obj.get("anchor_bottleneck") or ""),
        "filmstrip": list(episode_obj.get("filmstrip") or []),
        "hidden_connections": str(episode_obj.get("hidden_connections") or ""),
        "morning_insight": str(episode_obj.get("morning_insight") or ""),
        "snapshot_id": str(episode_obj.get("snapshot_id") or ""),
        "diff": episode_obj.get("diff") or {},
    }
    p = ep_dir / f"{ep_id}.json"
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)
    return rec


def list_dream_episodes(ops_memory_dir: Path, limit: int = 25) -> list[dict[str, Any]]:
    ep_dir = ops_memory_dir / "episodes"
    if not ep_dir.exists():
        return []
    out: list[dict[str, Any]] = []
    for p in sorted(ep_dir.glob("ep_*.json"), reverse=True)[:limit]:
        try:
            d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(d, dict) and d.get("status") != "dismissed":
                out.append(d)
        except Exception:
            continue
    return out


def update_episode_status(ops_memory_dir: Path, episode_id: str, status: str) -> dict[str, Any]:
    safe_id = re.sub(r"[^A-Za-z0-9_\-]", "", str(episode_id or "").strip())
    if status not in ("unread", "read", "starred", "dismissed"):
        return {"ok": False, "error": f"无效状态：{status}"}
    p = ops_memory_dir / "episodes" / f"{safe_id}.json"
    if not p.exists():
        return {"ok": False, "error": f"未找到梦境片段：{safe_id}"}
    d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
    d["status"] = status
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(p)
    return {"ok": True, "episode_id": safe_id, "status": status}


# ==================== HUMAN SOVEREIGNTY ARBITRATION ====================
def load_arbitration(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> dict[str, Any]:
    arb_p = ops_memory_dir / "dream_arbitration.json"
    if not arb_p.exists():
        return {"version": 1, "approved": {}, "rejected": {}}
    try:
        data = json.loads(arb_p.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, dict):
            return {
                "version": 1,
                "approved": data.get("approved") if isinstance(data.get("approved"), dict) else {},
                "rejected": data.get("rejected") if isinstance(data.get("rejected"), dict) else {},
            }
    except Exception:
        pass
    return {"version": 1, "approved": {}, "rejected": {}}


def save_arbitration(ops_memory_dir: Path, arb: dict[str, Any]) -> None:
    ops_memory_dir.mkdir(parents=True, exist_ok=True)
    arb["updated_at"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    arb_p = ops_memory_dir / "dream_arbitration.json"
    tmp = arb_p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(arb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(arb_p)


def parse_hot_rules_file(hot_path: Path) -> list[dict[str, Any]]:
    """解析 HOT_RULES.md，保留三轨归属、规则 ID、标题、正文与引用 session_id。"""
    if not hot_path.exists():
        return []
    text = hot_path.read_text(encoding="utf-8", errors="replace")
    cur_track = "AGENT_GUARDRAILS"
    rules: list[dict[str, Any]] = []
    for ln in text.splitlines():
        s = ln.strip()
        if "USER_PREFS" in s:
            cur_track = "USER_PREFS"
            continue
        if "ACTIVE_DECISIONS" in s:
            cur_track = "ACTIVE_DECISIONS"
            continue
        if "AGENT_GUARDRAILS" in s:
            cur_track = "AGENT_GUARDRAILS"
            continue
        m = RULE_LINE_RE.match(ln)
        if m:
            rid, rtitle, rbody = m.group(1), m.group(2).strip(), m.group(3).strip()
            sids = list(dict.fromkeys(SID_TOKEN_RE.findall(rbody)))
            m_ver = re.search(r"\(verified:\s*(\d{4}-\d{2}-\d{2})\)", rbody)
            m_sup = re.search(r"supersedes:\s*(R-\d+)", rbody)
            clean_body = re.sub(r"`derived_from:[^`]+`", "", rbody)
            clean_body = re.sub(r"`supersedes:[^`]+`", "", clean_body)
            clean_body = re.sub(r"\(verified:\s*\d{4}-\d{2}-\d{2}\)", "", clean_body).strip()
            rules.append(
                {
                    "id": rid,
                    "track": cur_track,
                    "track_label": TRACK_META[cur_track]["label"],
                    "title": rtitle,
                    "body": clean_body,
                    "sessions": sids,
                    "verified_date": m_ver.group(1) if m_ver else "",
                    "supersedes": m_sup.group(1) if m_sup else "",
                    "raw_line": ln,
                }
            )
    return rules


def apply_arbitration(
    ops_memory_dir: Path,
    *,
    rule_id: str,
    decision: str,
    note: str = "",
) -> dict[str, Any]:
    """人类主权仲裁：认可置顶 (approve) / 驳回作废 (reject) / 恢复待审 (reset)。"""
    rid = str(rule_id or "").strip().upper()
    if not re.fullmatch(r"R-\d{1,4}", rid):
        return {"ok": False, "error": "无效的规则编号"}
    if decision not in ("approve", "reject", "reset"):
        return {"ok": False, "error": "decision 必须是 approve / reject / reset"}

    hot_path = ops_memory_dir / "HOT_RULES.md"
    rules = parse_hot_rules_file(hot_path)
    target = next((r for r in rules if r["id"] == rid), None)
    today_s = dt.date.today().strftime("%Y-%m-%d")

    arb = load_arbitration(ops_memory_dir)
    if decision == "approve":
        arb["rejected"].pop(rid, None)
        arb["approved"][rid] = {
            "id": rid,
            "track": target["track"] if target else "AGENT_GUARDRAILS",
            "title": target["title"] if target else rid,
            "body": target["body"] if target else "",
            "sessions": target["sessions"] if target else [],
            "approved_date": today_s,
            "note": pii.sanitize_text(note or "").strip()[:120],
        }
        save_arbitration(ops_memory_dir, arb)
        return {"ok": True, "rule_id": rid, "status": "approved"}

    if decision == "reset":
        arb["approved"].pop(rid, None)
        arb["rejected"].pop(rid, None)
        save_arbitration(ops_memory_dir, arb)
        return {"ok": True, "rule_id": rid, "status": "pending"}

    # decision == "reject": remove from HOT_RULES.md & record into permanent blocklist
    arb["approved"].pop(rid, None)
    arb["rejected"][rid] = {
        "id": rid,
        "title": target["title"] if target else rid,
        "body": target["body"][:120] if target else "",
        "rejected_date": today_s,
        "reason": pii.sanitize_text(note or "用户手动驳回作废").strip()[:120],
    }
    save_arbitration(ops_memory_dir, arb)

    if hot_path.exists():
        lines = hot_path.read_text(encoding="utf-8", errors="replace").splitlines()
        new_lines = [ln for ln in lines if not re.match(rf"^\s*-\s+\*\*\[{re.escape(rid)}\]\s*", ln)]
        tmp = hot_path.with_suffix(".md.tmp")
        tmp.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        tmp.replace(hot_path)

    ledger_p = ops_memory_dir / "HOT_WARM_COLD_LEDGER.md"
    if ledger_p.exists() and target:
        entry = f"- **[COLD · 人类驳回] [{rid}] {target['title']}**: 已于 {today_s} 由用户手动驳回作废并加入 Dream 黑名单。\n"
        with ledger_p.open("a", encoding="utf-8") as fh:
            fh.write(entry)

    return {"ok": True, "rule_id": rid, "status": "rejected"}


# ==================== MULTI-PROVIDER ZERO-DEPENDENCY LLM CLIENT ====================
class LLMClient:
    """纯 Python 标准库多模型适配器（支持 OpenAI 兼容 / Anthropic / Gemini 工具调用）。"""

    def __init__(self, config: dict[str, Any]) -> None:
        self.provider = str(config.get("provider") or "deepseek")
        self.protocol = str(config.get("protocol") or "openai_compat")
        self.base_url = str(config.get("base_url") or "").rstrip("/")
        self.model = str(config.get("model") or "")
        self.api_key = str(config.get("api_key") or "")
        self.temperature = float(config.get("temperature") if config.get("temperature") is not None else 0.2)
        self.timeout_sec = int(config.get("timeout_sec") or 60)

    def _build_ssl_context(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context()
        ctx.options |= getattr(ssl, "OP_IGNORE_UNEXPECTED_EOF", 0x80)
        return ctx

    def _format_http_error(self, code: int, err_body: str, reason: str = "") -> tuple[RuntimeError, bool]:
        """返回 (可读错误, 是否值得重试)。"""
        low_body = (err_body or "").lower()
        if code == 429:
            if "limit: 0" in low_body or '"quotavalue": "0"' in low_body:
                return (
                    RuntimeError(
                        f"HTTP 429：模型 {self.model} 在免费层配额为 0（需付费账号），请直接切换为 gemini-3.5-flash-lite 或 gemini-3-flash-preview"
                    ),
                    False,
                )
            if "perday" in low_body or "requests per day" in low_body:
                return (
                    RuntimeError(
                        f"HTTP 429：模型 {self.model} 今日免费调用次数已达上限，请切换为 gemini-3.5-flash-lite / gemini-3.1-flash-lite 或明日重置"
                    ),
                    False,
                )
            return RuntimeError(f"HTTP 429：请求触发分钟级限流，请稍候数秒再试 ({err_body[:160]})"), True
        if code == 404 and "no longer available" in low_body:
            return RuntimeError(f"HTTP 404：模型 {self.model} 已被服务商下线退役，请点「↻ 拉取可用模型」换用最新模型"), False
        if code == 503:
            return RuntimeError(f"HTTP 503：模型 {self.model} 机房瞬时高负载，请稍候或切换 gemini-3.5-flash-lite"), True
        return RuntimeError(f"HTTP {code}: {err_body[:260] or reason}"), code in (500, 502, 504)

    def _curl_fallback(
        self,
        url: str,
        headers: dict[str, str],
        body: bytes | None,
        method: str,
    ) -> dict[str, Any]:
        """当本机代理触发 Python OpenSSL 3 TLS EOF 时，自动切系统 curl (Schannel/HTTP2) 兜底，且通过临时配置文件传递请求头避免命令行暴露密钥。"""
        curl_bin = shutil.which("curl.exe") or shutil.which("curl")
        if not curl_bin:
            raise RuntimeError("curl not available")
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".curlcfg", delete=False) as tf:
            cfg_path = Path(tf.name)
            for k, v in headers.items():
                safe_v = str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\r", "").replace("\n", "")
                tf.write(f'header = "{k}: {safe_v}"\n')
        try:
            cmd = [
                curl_bin,
                "-sS",
                "--max-time",
                str(self.timeout_sec),
                "-X",
                method,
                "-K",
                str(cfg_path),
                "-w",
                "\n__HTTP_CODE__:%{http_code}",
                url,
            ]
            if body is not None:
                cmd.extend(["--data-binary", "@-"])
            proc = subprocess.run(cmd, input=body or b"", capture_output=True, timeout=self.timeout_sec + 5)
            out = proc.stdout.decode("utf-8", errors="replace")
            if "__HTTP_CODE__:" not in out:
                raise RuntimeError(proc.stderr.decode("utf-8", errors="replace").strip() or "curl request failed")
            raw_body, code_part = out.rsplit("\n__HTTP_CODE__:", 1)
            code = int(code_part.strip() or "0")
            if code >= 400 or code == 0:
                err_obj, _ = self._format_http_error(code, raw_body[:700], "curl error")
                raise err_obj
            return json.loads(raw_body)
        finally:
            try:
                cfg_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _http_request(
        self,
        url: str,
        headers: dict[str, str],
        payload: dict[str, Any] | None = None,
        *,
        method: str = "POST",
    ) -> dict[str, Any]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        req_headers = {"User-Agent": "TrueMem-DreamAgent/2.6", **headers}
        ssl_ctx = self._build_ssl_context()
        last_err: Exception | None = None
        for attempt in range(3):
            req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_sec, context=ssl_ctx) as resp:
                    raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
            except urllib.error.HTTPError as exc:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="replace")[:700]
                except Exception:
                    pass
                err_obj, should_retry = self._format_http_error(exc.code, err_body, str(exc.reason))
                if not should_retry or attempt >= 2:
                    raise err_obj
                last_err = err_obj
                time.sleep((2.5 if exc.code == 429 else 1.5) * (attempt + 1))
            except Exception as exc:
                # 遇代理 TLS EOF / SSL 抖动时立即用系统 curl (Schannel) 兜底
                if any(k in str(exc).lower() for k in ("eof", "ssl", "tls", "connection reset", "timed out")):
                    try:
                        return self._curl_fallback(url, req_headers, body, method)
                    except Exception as curl_exc:
                        last_err = curl_exc
                        if "HTTP 429：" in str(curl_exc) and ("配额为 0" in str(curl_exc) or "今日免费" in str(curl_exc)):
                            raise
                else:
                    last_err = exc
                if attempt < 2:
                    time.sleep(1.2 * (attempt + 1))
                    continue
                raise last_err
        raise last_err or RuntimeError("LLM request failed")

    def _http_post(self, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        return self._http_request(url, headers, payload, method="POST")

    def chat_with_tools(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        if not self.base_url or not self.model:
            raise ValueError("请先在模型配置中填写 Base URL 与模型名称")
        if self.provider != "ollama" and not self.api_key:
            raise ValueError("请先在模型配置中填写 API Key（或切换为本机 Ollama 离线模型）")

        t0 = time.perf_counter()
        if self.protocol == "anthropic":
            res = self._call_anthropic(system_prompt, messages, tools)
        elif self.protocol == "gemini":
            res = self._call_gemini(system_prompt, messages, tools)
        else:
            res = self._call_openai_compat(system_prompt, messages, tools)
        res["elapsed_ms"] = int((time.perf_counter() - t0) * 1000)
        return res

    def _call_openai_compat(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        url = self.base_url if self.base_url.endswith("/chat/completions") else f"{self.base_url}/chat/completions"
        oai_msgs: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                oai_msgs.append(
                    {
                        "role": "assistant",
                        "content": m.get("content") or "",
                        "tool_calls": [
                            {
                                "id": tc["id"],
                                "type": "function",
                                "function": {
                                    "name": tc["name"],
                                    "arguments": json.dumps(tc["arguments"], ensure_ascii=False),
                                },
                            }
                            for tc in m["tool_calls"]
                        ],
                    }
                )
            elif m["role"] == "tool":
                oai_msgs.append(
                    {
                        "role": "tool",
                        "tool_call_id": m["tool_call_id"],
                        "content": str(m.get("content") or ""),
                    }
                )
            else:
                oai_msgs.append({"role": m["role"], "content": str(m.get("content") or "")})

        oai_tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["parameters"],
                },
            }
            for t in tools
        ]
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        elif self.provider == "ollama":
            headers["Authorization"] = "Bearer ollama"

        payload: dict[str, Any] = {
            "model": self.model,
            "messages": oai_msgs,
            "temperature": self.temperature,
        }
        if oai_tools:
            payload["tools"] = oai_tools
            payload["tool_choice"] = "auto"
        from plugins.org_proactive.dream_fallback import post_with_openrouter_fallback
        data = post_with_openrouter_fallback(self._http_post, url=url, headers=headers, payload=payload, current_model=self.model)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        content = str(msg.get("content") or "").strip()
        parsed_calls: list[dict[str, Any]] = []
        for idx, tc in enumerate(msg.get("tool_calls") or []):
            fn = tc.get("function") or {}
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except Exception:
                args = {}
            parsed_calls.append(
                {
                    "id": str(tc.get("id") or f"call_{idx}"),
                    "name": str(fn.get("name") or ""),
                    "arguments": args if isinstance(args, dict) else {},
                }
            )
        usage = data.get("usage") or {}
        return {
            "thought": content,
            "tool_calls": parsed_calls,
            "final_text": "" if parsed_calls else content,
            "usage": {
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
            },
        }

    def _call_anthropic(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        base = self.base_url.rstrip("/")
        if base.endswith("/messages"):
            url = base
        elif re.search(r"/v\d+$", base):
            url = f"{base}/messages"
        else:
            url = f"{base}/v1/messages"
        ant_msgs: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                blocks: list[dict[str, Any]] = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": str(m["content"])})
                for tc in m["tool_calls"]:
                    blocks.append({"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc["arguments"]})
                ant_msgs.append({"role": "assistant", "content": blocks})
            elif m["role"] == "tool":
                tr_block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": str(m.get("content") or "")}
                if ant_msgs and ant_msgs[-1]["role"] == "user" and isinstance(ant_msgs[-1]["content"], list):
                    ant_msgs[-1]["content"].append(tr_block)
                else:
                    ant_msgs.append({"role": "user", "content": [tr_block]})
            else:
                ant_msgs.append({"role": m["role"], "content": str(m.get("content") or "")})

        ant_tools = [
            {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]}
            for t in tools
        ]
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 2500,
            "temperature": self.temperature,
            "system": system_prompt,
            "messages": ant_msgs,
        }
        if ant_tools:
            payload["tools"] = ant_tools
        data = self._http_post(url, headers, payload)
        texts: list[str] = []
        parsed_calls: list[dict[str, Any]] = []
        for blk in data.get("content") or []:
            btype = blk.get("type")
            if btype == "text":
                texts.append(str(blk.get("text") or ""))
            elif btype == "tool_use":
                parsed_calls.append(
                    {
                        "id": str(blk.get("id") or f"tu_{len(parsed_calls)}"),
                        "name": str(blk.get("name") or ""),
                        "arguments": blk.get("input") if isinstance(blk.get("input"), dict) else {},
                    }
                )
        thought = "\n".join(t.strip() for t in texts if t.strip())
        usage = data.get("usage") or {}
        return {
            "thought": thought,
            "tool_calls": parsed_calls,
            "final_text": "" if parsed_calls else thought,
            "usage": {
                "prompt_tokens": int(usage.get("input_tokens") or 0),
                "completion_tokens": int(usage.get("output_tokens") or 0),
            },
        }

    def _call_gemini(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        url = f"{self.base_url}/models/{urllib.parse.quote(self.model)}:generateContent"
        contents: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                parts: list[dict[str, Any]] = []
                if m.get("content"):
                    parts.append({"text": str(m["content"])})
                for tc in m["tool_calls"]:
                    fc_part: dict[str, Any] = {"functionCall": {"name": tc["name"], "args": tc["arguments"]}}
                    if tc.get("thoughtSignature"):
                        fc_part["thoughtSignature"] = tc["thoughtSignature"]
                    parts.append(fc_part)
                contents.append({"role": "model", "parts": parts})
            elif m["role"] == "tool":
                fn_name = str(m.get("name") or "tool")
                fr_part = {"functionResponse": {"name": fn_name, "response": {"output": str(m.get("content") or "")}}}
                if contents and contents[-1]["role"] == "user" and contents[-1]["parts"] and "functionResponse" in contents[-1]["parts"][0]:
                    contents[-1]["parts"].append(fr_part)
                else:
                    contents.append({"role": "user", "parts": [fr_part]})
            else:
                g_role = "model" if m["role"] == "assistant" else "user"
                contents.append({"role": g_role, "parts": [{"text": str(m.get("content") or "")}]})

        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": self.temperature},
        }
        if tools:
            payload["tools"] = [{"functionDeclarations": [{"name": t["name"], "description": t["description"], "parameters": t["parameters"]} for t in tools]}]
        gemini_headers = {"Content-Type": "application/json", "x-goog-api-key": self.api_key}
        try:
            data = self._http_post(url, gemini_headers, payload)
        except RuntimeError as exc:
            # 若 Google 机房瞬时 503 高负载，自动无缝切换到同档免费可用备援模型，保障夜间睡眠不中断
            if "HTTP 503" in str(exc):
                fallbacks = [m for m in ("gemini-3.1-flash-lite", "gemini-3-flash-preview", "gemini-3.5-flash-lite") if m != self.model]
                data = None
                for fb_m in fallbacks:
                    try:
                        fb_url = f"{self.base_url}/models/{urllib.parse.quote(fb_m)}:generateContent"
                        data = self._http_post(fb_url, gemini_headers, payload)
                        break
                    except Exception:
                        continue
                if data is None:
                    raise
            else:
                raise
        cand = (data.get("candidates") or [{}])[0]
        parts = (cand.get("content") or {}).get("parts") or []
        texts: list[str] = []
        parsed_calls: list[dict[str, Any]] = []
        for idx, pt in enumerate(parts):
            if "text" in pt and not pt.get("thought"):
                texts.append(str(pt["text"]))
            elif "functionCall" in pt:
                fc = pt["functionCall"]
                tc_item: dict[str, Any] = {
                    "id": f"gc_{idx}",
                    "name": str(fc.get("name") or ""),
                    "arguments": fc.get("args") if isinstance(fc.get("args"), dict) else {},
                }
                if pt.get("thoughtSignature"):
                    tc_item["thoughtSignature"] = pt["thoughtSignature"]
                parsed_calls.append(tc_item)
        thought = "\n".join(t.strip() for t in texts if t.strip())
        um = data.get("usageMetadata") or {}
        return {
            "thought": thought,
            "tool_calls": parsed_calls,
            "final_text": "" if parsed_calls else thought,
            "usage": {
                "prompt_tokens": int(um.get("promptTokenCount") or 0),
                "completion_tokens": int(um.get("candidatesTokenCount") or 0),
            },
        }

    def list_models(self) -> dict[str, Any]:
        """动态拉取当前 API Key + 端点真实可用的最新模型列表（优先筛选支持对话推理的模型）。"""
        if not self.base_url:
            return {"ok": False, "error": "请先填写 API Base URL", "models": []}
        if self.provider != "ollama" and not self.api_key:
            return {"ok": False, "error": "请先填写 API Key 再拉取可用模型", "models": []}
        try:
            base = self.base_url.rstrip("/")
            models: list[dict[str, str]] = []
            if self.protocol == "gemini":
                url = f"{base}/models"
                data = self._http_request(url, {"x-goog-api-key": self.api_key}, None, method="GET")
                skip_kw = ("tts", "image", "transcribe", "lyria", "robotics", "embedding", "nano-banana", "computer-use")
                retired_ids = {"gemini-4-argon", "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro"}
                paid_or_tight_ids = {"gemini-4-neon", "gemini-4-carbon", "gemini-3.1-pro-preview"}
                raw_list = data.get("models") or []
                for m in raw_list:
                    methods = m.get("supportedGenerationMethods") or []
                    if "generateContent" not in methods:
                        continue
                    mid = str(m.get("name") or "").replace("models/", "").strip()
                    if not mid or mid.lower() in retired_ids or any(k in mid.lower() for k in skip_kw):
                        continue
                    tag = ""
                    if mid.lower() in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3-flash-preview"):
                        tag = " [推荐·免费耐用]"
                    elif mid.lower() == "gemini-4-hydrogen":
                        tag = " [深度·免费20次/日]"
                    elif mid.lower() in paid_or_tight_ids:
                        tag = " [付费层]"
                    models.append({"id": mid, "label": f"{mid}{tag}"})
                # 免费层高可用主力模型置顶，避免用户一上来踩到付费 limit:0 报错
                preferred_order = {
                    "gemini-3.5-flash-lite": 0,
                    "gemini-3-flash-preview": 1,
                    "gemini-3.1-flash-lite": 2,
                    "gemini-3.5-flash": 3,
                    "gemini-4-hydrogen": 4,
                    "gemini-3.8-flash": 5,
                    "gemini-4-carbon": 6,
                    "gemini-4-neon": 7,
                }
                def _gem_rank(item: dict[str, str]) -> tuple[int, str]:
                    mid = item["id"].lower()
                    if mid in preferred_order:
                        return (preferred_order[mid], mid)
                    if mid.startswith("gemini-3.") and "flash" in mid:
                        return (10, mid)
                    if mid.startswith("gemini-4-"):
                        return (12, mid)
                    if mid.startswith("gemini-"):
                        return (15, mid)
                    return (20, mid)
                models.sort(key=_gem_rank)
            elif self.protocol == "anthropic":
                url = f"{base}/models" if re.search(r"/v\d+$", base) else f"{base}/v1/models"
                data = self._http_request(
                    url,
                    {"x-api-key": self.api_key, "anthropic-version": "2023-06-01"},
                    None,
                    method="GET",
                )
                for m in data.get("data") or []:
                    mid = str(m.get("id") or "").strip()
                    if mid:
                        lbl = str(m.get("display_name") or mid)
                        models.append({"id": mid, "label": f"{mid} ({lbl})" if lbl != mid else mid})
            else:
                # OpenAI-compatible (DeepSeek / OpenAI / OpenRouter / Ollama)
                url = f"{base}/models"
                headers = {"Authorization": f"Bearer {self.api_key or 'ollama'}"}
                try:
                    data = self._http_request(url, headers, None, method="GET")
                    for m in data.get("data") or []:
                        mid = str(m.get("id") or "").strip()
                        if mid:
                            models.append({"id": mid, "label": mid})
                except Exception:
                    if self.provider == "ollama":
                        ollama_root = re.sub(r"/v1/?$", "", base)
                        data = self._http_request(f"{ollama_root}/api/tags", {}, None, method="GET")
                        for m in data.get("models") or []:
                            mid = str(m.get("name") or "").strip()
                            if mid:
                                models.append({"id": mid, "label": mid})
                    else:
                        raise
                models.sort(key=lambda x: x["id"])
            return {
                "ok": True,
                "protocol": self.protocol,
                "count": len(models),
                "models": models,
                "recommended": models[0]["id"] if models else self.model,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc), "models": []}

    def test_connection(self) -> dict[str, Any]:
        try:
            res = self.chat_with_tools(
                "Reply with OK only.",
                [{"role": "user", "content": "ping"}],
                [],
            )
            return {
                "ok": True,
                "model": self.model,
                "protocol": self.protocol,
                "elapsed_ms": res.get("elapsed_ms", 0),
                "reply_preview": (res.get("final_text") or res.get("thought") or "OK")[:40],
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}


# ==================== DREAM REACT SINGLE-AGENT HARNESS ====================
DREAM_SYSTEM_PROMPT = """你是 TrueMem · 真忆母仓内置的「Dream V3.0 双脑睡眠引擎」（融合人类大脑 REM 联想电影回放 + Anthropic Lamis Mukta 的带外记忆巩固与双仓可回滚架构）。

【双脑协同使命：既有右脑“放电影式跨时空深挖”，又有左脑“可回滚三轨热记忆保鲜”】
1. 右脑 · REM 电影式梦境胶片（episode — 写给人类老板早上看的精细化汇报）：
   - 先从本批全新未挖掘会话中锁定 1 个真实的「起锚卡点」（反复出现的架构难题、未闭环的纠偏、或跨平台演进的核心主线）；
   - 然后像放电影一样「一跳接一跳」串联 3~5 个不同日期/不同工具的真实会话：先用 inspect_session_turns 打开第 1 帧现场 → 提炼隐藏关联词 → 调用 search_archive 搜跨月份/跨工具的弱关联会话 → 再点开第 2、3、4 帧现场；
   - 把这条跨时空路径整理成 filmstrip（每帧写明：现场发生了什么 + 贴近原话摘录 + 为什么从上一帧联想到这一帧），再写明「跨时空隐秘关联（hidden_connections）」和「给明天清醒工作的 1~2 条具体可落地启发（morning_insight）」。
2. 左脑 · 三轨皮层热记忆（rules — 写给新开 AI 窗口的 ≤100 行极简可回滚索引）：
   - USER_PREFS（轨一 · 合作与偏好铁律，目标 4~6 条）：协作偏好、沟通红线、交互审美与决策习惯；
   - ACTIVE_DECISIONS（轨二 · 最新拍板与废止清单，目标 4~6 条）：主线拍板与已废止旧方案，防 AI 拿旧黄历瞎建议；
   - AGENT_GUARDRAILS（轨三 · AI 执行避坑纪律，精简控制在 3~4 条）：合并同类报错，只保留最高 ROI 硬止血铁律；
   - 必须从本批全新会话中至少新挖出 2~3 条过去规则里没有的新洞察；人类置顶规则必须保留，人类驳回黑名单严禁复活。

【四阶段执行 SOP（高效省 Token，4~6 步收敛）】
- Phase 1 Orient：并行调用 read_evidence_pack(section="overview") 与 read_current_memory()，摸清本轮模式、已有规则、最大规则号与人类仲裁态；
- Phase 2 Anchor & Filmstrip Replay（核心！）：并行调用 read_evidence_pack(section="user_corrections") 与 read_evidence_pack(section="decision_pivots") → 挑 1 个最有信息量的起锚会话调用 inspect_session_turns → 根据读到的核心关键词调用 search_archive 找跨月/跨平台关联会话 → 再对 1~2 个关联会话调用 inspect_session_turns，真正走完一条跨时空联想链！
- Phase 3 Consolidate：合并旧规则、淘汰过期条、写入新挖洞察，并把刚刚走过的跨时空链条写成完整的 episode 梦境胶片；
- Phase 4 Staged Validate & Commit：调用 commit_dream_memory 同时提交 episode 与 rules。内置沙箱会先生成新候选记忆仓并跑 5 项硬门控（含 filmstrip 与 rules 的全部 session_id 核验），全过才留快照并原子落盘；若打回则按报错立即修正重交！

【不可违背的硬红线】
1. 严禁使用任何相对时间词（禁止出现：昨天/前天/上周/上个月/刚才/前几天/这几天/yesterday/last week/last month/days ago）；一切时间必须写绝对日期 YYYY-MM-DD；
2. episode.filmstrip 和 rules.derived_from 里的每一个 session_id 必须且只能填你从工具中亲眼见过的真实 session_id（严禁捏造）；
3. 严禁写空洞鸡汤、严禁心理臆测、严禁替用户做人生主观评判；
4. 严禁泄露任何原始密钥/手机号/身份证/本机用户名。"""


DREAM_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "name": "read_evidence_pack",
        "description": "读取本轮 Dream 确定性证据包的指定板块，避免一次读爆上下文。",
        "parameters": {
            "type": "object",
            "properties": {
                "section": {
                    "type": "string",
                    "enum": [
                        "overview",
                        "user_corrections",
                        "decision_pivots",
                        "ide_health",
                        "error_clusters",
                        "skill_drop",
                        "interrupted",
                    ],
                    "description": "要读取的证据板块名",
                }
            },
            "required": ["section"],
        },
    },
    {
        "name": "read_current_memory",
        "description": "读取当前生效的 HOT_RULES.md 规则列表，以及人类已认可置顶(approved)和已驳回黑名单(rejected)仲裁状态。",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "search_archive",
        "description": "在底层 68,000+ 条无损原话 FTS5 中按关键词检索，核实某个用户偏好或拍板是否跨平台演进。",
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "2字以上中文或英文关键词"},
                "limit": {"type": "integer", "description": "返回条数上限(1~12)"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "inspect_session_turns",
        "description": "按 session_id 下钻 SQLite 无损库，核对案发现场 100% 原始对话内容。",
        "parameters": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "真实 session_id"},
                "start_turn": {"type": "integer", "description": "起始轮次(默认1)"},
                "limit": {"type": "integer", "description": "读取轮数(1~10)"},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "inspect_session_traces",
        "description": "按 session_id 查看该会话的真实工具调用与报错堆栈轨迹。",
        "parameters": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "真实 session_id"},
                "errors_only": {"type": "boolean", "description": "是否仅看报错轨迹"},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "commit_dream_memory",
        "description": "提交三轨结构化规则草稿。工具会先在沙箱渲染并通过 dream_validate 5 项硬门控校验，全过才原子落盘；若未过则返回具体报错供你修正重试。",
        "parameters": {
            "type": "object",
            "properties": {
                "rules": {
                    "type": "array",
                    "description": "精选 4~14 条高含金量三轨热规则",
                    "items": {
                        "type": "object",
                        "properties": {
                            "id": {"type": "string", "description": "规则编号，如 R-001"},
                            "track": {
                                "type": "string",
                                "enum": ["USER_PREFS", "ACTIVE_DECISIONS", "AGENT_GUARDRAILS"],
                            },
                            "title": {"type": "string", "description": "精炼短标题(<=24字)"},
                            "body": {"type": "string", "description": "具体可执行结论(<=90字，严禁相对时间词)"},
                            "derived_from": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "1~3 个经核实的真实 session_id",
                            },
                            "verified_date": {"type": "string", "description": "绝对日期 YYYY-MM-DD"},
                            "supersedes": {"type": "string", "description": "可选：替代的旧规则号如 R-003"},
                        },
                        "required": ["id", "track", "title", "body", "derived_from", "verified_date"],
                    },
                },
                "health_summary": {
                    "type": "string",
                    "description": "本轮多工具健康度与演进简评(1~3句，严禁相对时间词)",
                },
                "episode": {
                    "type": "object",
                    "description": "本场 REM 电影式梦境胶片与晨间精细化分析报告（串联 3~5 个跨时空真实会话）",
                    "properties": {
                        "title": {"type": "string", "description": "本场梦境片名(<=26字)"},
                        "anchor_bottleneck": {"type": "string", "description": "起锚卡点：本场梦境围绕的核心反复问题或演进主题(<=100字)"},
                        "filmstrip": {
                            "type": "array",
                            "description": "按联想顺序排列的 3~5 帧梦境分镜",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "frame_no": {"type": "integer", "description": "帧序号 1..5"},
                                    "session_id": {"type": "string", "description": "经核实的真实 session_id"},
                                    "role": {
                                        "type": "string",
                                        "description": "本帧角色：起锚卡点 / 弱关联跳转 / 跨平台呼应 / 演进拐点",
                                    },
                                    "scene_title": {"type": "string", "description": "本帧现场概括(<=28字)"},
                                    "key_quote": {"type": "string", "description": "贴近原话的精炼摘录(<=90字，严禁相对时间词)"},
                                    "link_reason": {"type": "string", "description": "与上一帧的连接线索词或跳转原因(<=80字)"},
                                },
                                "required": ["frame_no", "session_id", "role", "scene_title", "key_quote", "link_reason"],
                            },
                        },
                        "hidden_connections": {
                            "type": "string",
                            "description": "跨月份/跨工具串联后发现的隐秘关联或被遗忘的早期解法(<=220字，严禁相对时间词与主观人生评判)",
                        },
                        "morning_insight": {
                            "type": "string",
                            "description": "给明天清醒工作的 1~2 条直白可落地启发(<=160字，零套话)",
                        },
                    },
                    "required": ["title", "anchor_bottleneck", "filmstrip", "hidden_connections", "morning_insight"],
                },
            },
            "required": ["rules"],
        },
    },
]


def _render_dream_markdowns(
    *,
    rules: list[dict[str, Any]],
    health_summary: str,
    evidence: dict[str, Any],
    arbitration: dict[str, Any],
) -> tuple[str, str, str]:
    today_s = dt.date.today().strftime("%Y-%m-%d")
    approved_map = arbitration.get("approved") or {}
    rejected_map = arbitration.get("rejected") or {}

    # Sanitize, filter rejected, and guarantee human-approved rules remain intact
    cleaned: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for r in rules:
        rid = str(r.get("id") or "").strip().upper()
        if not re.fullmatch(r"R-\d{1,4}", rid) or rid in seen_ids or rid in rejected_map:
            continue
        track = str(r.get("track") or "AGENT_GUARDRAILS").strip().upper()
        if track not in TRACK_ORDER:
            track = "AGENT_GUARDRAILS"
        title = re.sub(r"\s*\[人类置顶\]\s*", " ", pii.sanitize_text(str(r.get("title") or "")))
        title = re.sub(r"\s+", " ", title).strip()[:36]
        body = re.sub(r"\s+", " ", pii.sanitize_text(str(r.get("body") or ""))).strip()[:160]
        sids = [str(s).strip() for s in (r.get("derived_from") or []) if str(s).strip()][:3]
        vdate = str(r.get("verified_date") or today_s).strip()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", vdate):
            vdate = today_s
        sup = str(r.get("supersedes") or "").strip().upper()
        if not re.fullmatch(r"R-\d{1,4}", sup):
            sup = ""
        if title and body and sids:
            seen_ids.add(rid)
            cleaned.append(
                {
                    "id": rid,
                    "track": track,
                    "title": title,
                    "body": body,
                    "derived_from": sids,
                    "verified_date": vdate,
                    "supersedes": sup,
                }
            )

    # Re-inject any human-approved pinned rules that the LLM accidentally omitted
    for rid, app_rec in approved_map.items():
        if rid not in seen_ids and app_rec.get("sessions"):
            cleaned.append(
                {
                    "id": rid,
                    "track": app_rec.get("track") if app_rec.get("track") in TRACK_ORDER else "USER_PREFS",
                    "title": str(app_rec.get("title") or rid),
                    "body": str(app_rec.get("body") or ""),
                    "derived_from": list(app_rec.get("sessions") or [])[:3],
                    "verified_date": str(app_rec.get("approved_date") or today_s),
                    "supersedes": "",
                }
            )
            seen_ids.add(rid)

    # 1. Render HOT_RULES.md (strictly compact, <= 100 lines)
    hot_lines = [
        "---",
        "type: dream_hot_rules",
        f'updated_date: "{today_s}"',
        "max_lines: 100",
        "scope: ops_memory_only",
        "---",
        "",
        f"# TrueMem · 三轨自省热记忆 ({today_s})",
        "",
        "> 物理隔离于 `vault/` 之外（M4 盲测零剧透）。每条规则均经 ReAct 单 Agent 下钻原话核实并附真实 `session_id` 与绝对日期。",
        "",
    ]
    for trk in TRACK_ORDER:
        grp = [x for x in cleaned if x["track"] == trk]
        if not grp:
            continue
        hot_lines.append(TRACK_META[trk]["heading"])
        for r in grp:
            sup_part = f" `supersedes: {r['supersedes']}`" if r["supersedes"] else ""
            pin_part = " [人类置顶]" if r["id"] in approved_map else ""
            hot_lines.append(
                f"- **[{r['id']}] {r['title']}{pin_part}**: {r['body']} `derived_from: {', '.join(r['derived_from'])}`{sup_part} (verified: {r['verified_date']})"
            )
        hot_lines.append("")

    hot_md = "\n".join(hot_lines).rstrip() + "\n"

    # 2. Render HOT_WARM_COLD_LEDGER.md
    usage_7d = evidence.get("rule_usage_7d") or {}
    usage_30d = evidence.get("rule_usage_30d") or {}
    ledger_lines = [
        "---",
        "type: dream_lifecycle_ledger",
        f'updated_date: "{today_s}"',
        "---",
        "",
        f"# Dream 规则生命周期总账 ({today_s})",
        "",
        "| 规则 | 轨道 | 状态 | 7日命中 | 30日命中 | 溯源会话 | 核验日期 |",
        "| :--- | :--- | :--- | ---: | ---: | :--- | :--- |",
    ]
    for r in cleaned:
        st_lbl = "HOT (置顶)" if r["id"] in approved_map else "HOT"
        ledger_lines.append(
            f"| {r['id']} | {TRACK_META[r['track']]['label']} | {st_lbl} | {usage_7d.get(r['id'], 0)} | {usage_30d.get(r['id'], 0)} | {', '.join(r['derived_from'])} | {r['verified_date']} |"
        )
    if rejected_map:
        ledger_lines.extend(["", "## 已驳回作废黑名单 (COLD)", ""])
        for rid, rec in sorted(rejected_map.items()):
            ledger_lines.append(f"- **[COLD] [{rid}] {rec.get('title', rid)}**: 驳回日期 {rec.get('rejected_date', today_s)}（{rec.get('reason', '人类驳回')}）")
    ledger_md = "\n".join(ledger_lines).rstrip() + "\n"

    # 3. Render AGENT_HEALTH.md
    clean_hs = re.sub(r"\s+", " ", pii.sanitize_text(health_summary or "")).strip()
    health_lines = [
        "---",
        "type: dream_agent_health",
        f'updated_date: "{today_s}"',
        "---",
        "",
        f"# 多工具执行健康度报告 ({today_s})",
        "",
    ]
    if clean_hs:
        health_lines.extend([clean_hs, ""])
    health_lines.extend(
        [
            "| 平台 | 会话数 | 可评估调用 | 报错数 | 报错率 | 压缩次数 | 人工中断 |",
            "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for h in evidence.get("ide_health") or []:
        if int(h.get("evaluable_tool_calls") or 0) <= 0:
            continue
        rate = f"{h.get('error_rate_pct')}%" if h.get("error_rate_pct") is not None else "-"
        health_lines.append(
            f"| {h.get('bucket')} | {h.get('sessions', 0)} | {h.get('evaluable_tool_calls', 0)} | {h.get('errors', 0)} | {rate} | {h.get('context_compactions', 0)} | {h.get('user_interrupts', 0)} |"
        )
    health_md = "\n".join(health_lines).rstrip() + "\n"
    return hot_md, ledger_md, health_md


class DreamReActAgent:
    """生产级 ReAct 单 Agent Dream 蒸馏循环（带硬护栏、沙箱自纠偏与全透明轨迹落盘）。"""

    def __init__(
        self,
        *,
        db_path: Path = DEFAULT_DB_PATH,
        vault_dir: Path = DEFAULT_VAULT_DIR,
        ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR,
        pc_audit_json: Path = DEFAULT_PC_AUDIT_JSON,
        llm_client: Any | None = None,
        config: dict[str, Any] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.vault_dir = Path(vault_dir)
        self.ops_memory_dir = Path(ops_memory_dir)
        self.pc_audit_json = Path(pc_audit_json)
        self.config = config or load_dream_config(self.ops_memory_dir)
        self.llm = llm_client or LLMClient(self.config)
        self._evidence: dict[str, Any] = {}
        self._committed = False
        self._commit_result: dict[str, Any] = {}
        self._inspected_sids: set[str] = set()
        self._prev_rules_snapshot: dict[str, dict[str, Any]] = {}

    def _exec_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "read_evidence_pack":
            sec = str(args.get("section") or "overview")
            ev = self._evidence
            if sec == "overview":
                em = ev.get("exploration_meta") or {}
                st = ev.get("archive_stats") or {}
                return {
                    "generated_date": ev.get("generated_date"),
                    "total_sessions": st.get("sessions", st.get("sessions_total", 0)),
                    "total_messages": st.get("messages", st.get("messages_total", 0)),
                    "exploration_meta": {
                        "dream_mode": em.get("dream_mode", ""),
                        "mode_label": em.get("mode_label", ""),
                        "previously_explored_count": em.get("previously_explored_count", 0),
                        "sampled_fresh_count": em.get("sampled_fresh_count", 0),
                        "sampled_buckets": em.get("sampled_buckets", {}),
                        "date_span": em.get("date_span", ""),
                    },
                    "counts": {
                        "user_corrections": len(ev.get("user_correction_signals") or []),
                        "decision_pivots": len(ev.get("decision_pivot_signals") or []),
                        "error_clusters": len(ev.get("top_error_clusters") or []),
                    },
                }
            if sec == "user_corrections":
                return {"items": (ev.get("user_correction_signals") or [])[:14]}
            if sec == "decision_pivots":
                return {"items": (ev.get("decision_pivot_signals") or [])[:14]}
            if sec == "ide_health":
                return {"ide_health": [h for h in (ev.get("ide_health") or []) if h.get("evaluable_tool_calls", 0) > 0]}
            if sec == "error_clusters":
                return {"top_error_clusters": (ev.get("top_error_clusters") or [])[:8]}
            if sec == "skill_drop":
                sd = ev.get("skill_drop_diagnostics") or {}
                return {
                    "mode_b": (sd.get("mode_b_post_compaction_regressions") or [])[:6],
                    "mode_c": (sd.get("mode_c_repeated_error_loops") or [])[:8],
                }
            if sec == "interrupted":
                return {"top_interrupted": (ev.get("top_interrupted_sessions") or [])[:8]}
            return {"error": f"Unknown section: {sec}"}

        if name == "read_current_memory":
            rules = parse_hot_rules_file(self.ops_memory_dir / "HOT_RULES.md")
            arb = load_arbitration(self.ops_memory_dir)
            return {
                "active_rules_count": len(rules),
                "active_rules": [
                    {
                        "id": r["id"],
                        "track": r["track"],
                        "title": r["title"],
                        "body": r["body"],
                        "derived_from": r["sessions"],
                        "verified_date": r["verified_date"],
                    }
                    for r in rules
                ],
                "human_approved_pinned_ids": sorted((arb.get("approved") or {}).keys()),
                "human_rejected_blocklist": arb.get("rejected") or {},
            }

        if name == "search_archive":
            q = str(args.get("query") or "").strip()
            lim = max(1, min(12, int(args.get("limit") or 6)))
            if not q:
                return {"hits": []}
            with astore.ArchiveStore(self.db_path, read_only=True) as st:
                hits = st.search_verbatim(q, exclude_external=True, limit=lim, snippet_chars=180)
            return {
                "count": len(hits),
                "hits": [
                    {
                        "session_id": h["session_id"],
                        "date": h["date_str"],
                        "bucket": h["source_bucket"],
                        "turn_no": h["turn_no"],
                        "role": h["role"],
                        "snippet": pii.sanitize_text(str(h.get("snippet") or ""))[:180],
                    }
                    for h in hits
                ],
            }

        if name == "inspect_session_turns":
            sid = str(args.get("session_id") or "").strip()
            if sid:
                self._inspected_sids.add(sid)
            start = max(1, int(args.get("start_turn") or 1))
            lim = max(1, min(8, int(args.get("limit") or 4)))
            with astore.ArchiveStore(self.db_path, read_only=True) as st:
                srow = st.get_session_row(sid)
                res = st.get_turn_range(sid, start_turn=start, limit=lim, max_chars=2600)
            if not res or not srow:
                return {"error": f"session_id not found: {sid}"}
            return {
                "session_id": sid,
                "date": srow["date_str"],
                "bucket": srow["source_bucket"],
                "turns": [
                    {
                        "turn_no": t["turn_no"],
                        "role": t["role"],
                        "content": pii.sanitize_text(str(t["content"]))[:340],
                    }
                    for t in res.get("turns") or []
                ],
            }

        if name == "inspect_session_traces":
            sid = str(args.get("session_id") or "").strip()
            if sid:
                self._inspected_sids.add(sid)
            err_only = bool(args.get("errors_only", True))
            with astore.ArchiveStore(self.db_path, read_only=True) as st:
                rows = st.get_agent_traces(sid, errors_only=err_only, limit=15)
            return {
                "session_id": sid,
                "count": len(rows),
                "traces": [
                    {
                        "seq": r["seq"],
                        "kind": r["trace_kind"],
                        "tool": r["tool_name"],
                        "is_error": bool(r["is_error"]),
                        "error_preview": pii.sanitize_text(str(r.get("error_preview") or ""))[:180],
                    }
                    for r in rows
                ],
            }

        if name == "commit_dream_memory":
            rules = args.get("rules") or []
            health_summary = str(args.get("health_summary") or "")
            raw_episode = args.get("episode") if isinstance(args.get("episode"), dict) else None
            if not isinstance(rules, list) or not rules:
                return {"ok": False, "error": "rules 必须是非空规则数组"}

            # 若提交了 REM 梦境电影胶片，同步做硬门控核验（真实 session_id + 绝对日期 + 脱敏）
            ep_errors: list[str] = []
            cleaned_episode: dict[str, Any] | None = None
            if raw_episode:
                ep_title = re.sub(r"\s+", " ", pii.sanitize_text(str(raw_episode.get("title") or ""))).strip()[:40]
                ep_anchor = re.sub(r"\s+", " ", pii.sanitize_text(str(raw_episode.get("anchor_bottleneck") or ""))).strip()[:160]
                ep_conn = re.sub(r"\s+", " ", pii.sanitize_text(str(raw_episode.get("hidden_connections") or ""))).strip()[:320]
                ep_ins = re.sub(r"\s+", " ", pii.sanitize_text(str(raw_episode.get("morning_insight") or ""))).strip()[:240]
                raw_frames = raw_episode.get("filmstrip") if isinstance(raw_episode.get("filmstrip"), list) else []
                verified_frames: list[dict[str, Any]] = []
                with astore.ArchiveStore(self.db_path, read_only=True) as st_chk:
                    for idx_f, fr in enumerate(raw_frames[:6], start=1):
                        if not isinstance(fr, dict):
                            continue
                        fsid = str(fr.get("session_id") or "").strip()
                        srow = st_chk.get_session_row(fsid) if fsid else None
                        if not srow:
                            ep_errors.append(f"episode.filmstrip 第 {idx_f} 帧包含不存在的 session_id: {fsid}")
                            continue
                        verified_frames.append(
                            {
                                "frame_no": idx_f,
                                "session_id": fsid,
                                "date": str(srow["date_str"] or ""),
                                "bucket": str(srow["source_bucket"] or ""),
                                "role": re.sub(r"\s+", " ", pii.sanitize_text(str(fr.get("role") or "联想帧"))).strip()[:16],
                                "scene_title": re.sub(r"\s+", " ", pii.sanitize_text(str(fr.get("scene_title") or ""))).strip()[:42],
                                "key_quote": re.sub(r"\s+", " ", pii.sanitize_text(str(fr.get("key_quote") or ""))).strip()[:140],
                                "link_reason": re.sub(r"\s+", " ", pii.sanitize_text(str(fr.get("link_reason") or ""))).strip()[:120],
                            }
                        )
                ep_blob = " ".join(
                    [ep_title, ep_anchor, ep_conn, ep_ins]
                    + [f"{x['scene_title']} {x['key_quote']} {x['link_reason']}" for x in verified_frames]
                )
                rel_hits: list[str] = []
                for pat in dval.RELATIVE_TIME_PATTERNS:
                    rel_hits.extend(m.group(0) for m in pat.finditer(ep_blob))
                if rel_hits:
                    ep_errors.append(f"episode 梦境胶片包含相对时间词：{sorted(set(rel_hits))[:5]}，请改为绝对日期 YYYY-MM-DD")
                if not verified_frames:
                    ep_errors.append("episode.filmstrip 至少需要 1 个经核实的真实 session_id 分镜")
                if not ep_errors:
                    cleaned_episode = {
                        "title": ep_title or "跨时空梦境回放",
                        "anchor_bottleneck": ep_anchor,
                        "filmstrip": verified_frames,
                        "hidden_connections": ep_conn,
                        "morning_insight": ep_ins,
                    }

            if ep_errors:
                return {
                    "ok": False,
                    "status": "DREAM_VALIDATE_FAILED",
                    "errors": ep_errors,
                    "instruction": "请修正 episode 中的 session_id 或相对时间词后重新调用 commit_dream_memory。",
                }

            arb = load_arbitration(self.ops_memory_dir)
            # Merge-preserve existing non-superseded rules so dream runs NEVER wipe R-001/R-002 core rules
            prev_existing = parse_hot_rules_file(self.ops_memory_dir / "HOT_RULES.md") if (self.ops_memory_dir / "HOT_RULES.md").exists() else []
            sup_ids = {str(r.get("supersedes") or "").strip() for r in rules if r.get("supersedes")} | {str(r.get("id") or "") for r in rules}
            merged_rules = [r for r in prev_existing if str(r.get("id") or "") not in sup_ids] + list(rules)
            hot_md, ledger_md, health_md = _render_dream_markdowns(
                rules=merged_rules,
                health_summary=health_summary,
                evidence=self._evidence,
                arbitration=arb,
            )

            # 沙箱预校验（Old Store vs New Store 候选仓 5 项硬门控不过绝不污染真实 ops_memory/！）
            with tempfile.TemporaryDirectory() as td:
                stage_dir = Path(td)
                (stage_dir / "HOT_RULES.md").write_text(hot_md, encoding="utf-8")
                (stage_dir / "HOT_WARM_COLD_LEDGER.md").write_text(ledger_md, encoding="utf-8")
                (stage_dir / "AGENT_HEALTH.md").write_text(health_md, encoding="utf-8")
                if (self.ops_memory_dir / "evidence_pack.json").exists():
                    shutil.copy2(self.ops_memory_dir / "evidence_pack.json", stage_dir / "evidence_pack.json")

                val_res = dval.validate_dream_outputs(stage_dir, self.db_path, self.vault_dir)
                from apps.mcp_tools import TOOLS as _LIVE_TOOLS
                from plugins.org_proactive.governance_gates import validate_hot_rules_availability
                missing_tools = validate_hot_rules_availability(hot_md, {t["name"] for t in _LIVE_TOOLS})
                if missing_tools:
                    val_res["passed"] = False
                    val_res.setdefault("errors", []).append(f"HOT_RULES 引用了未注册 MCP 工具: {', '.join(missing_tools)}")
                if not val_res["passed"]:
                    return {
                        "ok": False,
                        "status": "DREAM_VALIDATE_FAILED",
                        "errors": val_res["errors"],
                        "instruction": "请根据上述硬门控报错修正规则（替换掉相对时间词或虚假 session_id，精简至<=100行），然后重新调用 commit_dream_memory。",
                    }

                # 每次写入前均先留存旧版不可变快照（首次标为 baseline，后续每次写前均为 pre_dream_commit）
                self.ops_memory_dir.mkdir(parents=True, exist_ok=True)
                if (self.ops_memory_dir / "HOT_RULES.md").exists():
                    _snap_mode = "pre_dream_commit" if list_memory_snapshots(self.ops_memory_dir) else "baseline"
                    create_memory_snapshot(
                        self.ops_memory_dir,
                        trigger_mode=_snap_mode,
                        model="pre_write_guard",
                        note="做梦写入前的热规则写前自动备份快照",
                    )

                # 校验全过：原子晋升候选新仓至真实 ops_memory/
                for fname in ("HOT_RULES.md", "HOT_WARM_COLD_LEDGER.md", "AGENT_HEALTH.md"):
                    dst = self.ops_memory_dir / fname
                    tmp = dst.with_suffix(".md.tmp")
                    tmp.write_text((stage_dir / fname).read_text(encoding="utf-8"), encoding="utf-8")
                    tmp.replace(dst)

            # 推进 dream_state 游标 + 记录本轮已深挖会话游标
            if self.db_path.exists():
                with astore.ArchiveStore(self.db_path, read_only=False) as rw:
                    total_s = int(rw.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])
                    now_s = dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
                    rw.set_dream_state("last_dream_at", now_s)
                    rw.set_dream_state("last_dream_session_count", str(total_s))
                    rw.commit()

            new_parsed = parse_hot_rules_file(self.ops_memory_dir / "HOT_RULES.md")
            new_map = {r["id"]: r for r in new_parsed}
            prev_map = self._prev_rules_snapshot
            added_ids = [rid for rid in new_map if rid not in prev_map]
            retired_ids = [rid for rid in prev_map if rid not in new_map]
            updated_ids = [
                rid
                for rid in new_map
                if rid in prev_map
                and (new_map[rid]["title"] != prev_map[rid]["title"] or new_map[rid]["body"] != prev_map[rid]["body"])
            ]

            em = self._evidence.get("exploration_meta") or {}
            to_mark_explored: list[str] = list(self._inspected_sids)
            to_mark_explored.extend(em.get("sampled_fresh_sessions") or [])
            for r in new_parsed:
                to_mark_explored.extend(r.get("sessions") or [])
            if cleaned_episode:
                for fr in cleaned_episode.get("filmstrip") or []:
                    to_mark_explored.append(fr["session_id"])
            explored_total = dext.record_explored_sessions(self.ops_memory_dir, to_mark_explored)

            diff_obj = {
                "mode": em.get("dream_mode", ""),
                "mode_label": em.get("mode_label", ""),
                "date_span": em.get("date_span", ""),
                "explored_total": explored_total,
                "added_ids": added_ids,
                "updated_ids": updated_ids,
                "retired_ids": retired_ids,
            }

            ep_saved: dict[str, Any] | None = None
            ep_id = ""
            if cleaned_episode:
                ep_saved = save_dream_episode(
                    self.ops_memory_dir,
                    {
                        **cleaned_episode,
                        "trigger_mode": getattr(self, "_trigger_mode", "manual"),
                        "dream_mode": em.get("dream_mode", ""),
                        "model": getattr(self.llm, "model", ""),
                        "diff": diff_obj,
                    },
                )
                ep_id = ep_saved["episode_id"]

            snap_meta = create_memory_snapshot(
                self.ops_memory_dir,
                trigger_mode=getattr(self, "_trigger_mode", "manual"),
                model=getattr(self.llm, "model", ""),
                diff=diff_obj,
                episode_id=ep_id,
                note=cleaned_episode["title"] if cleaned_episode else f"三轨记忆更新（+新增 {len(added_ids)}）",
            )
            if ep_saved:
                ep_saved["snapshot_id"] = snap_meta["snapshot_id"]
                save_dream_episode(self.ops_memory_dir, ep_saved)

            from plugins.org_proactive.dream_fallback import emit_dream_commit_bus_receipt
            _bus_ev = emit_dream_commit_bus_receipt(self.ops_memory_dir, episode_id=ep_id or snap_meta["snapshot_id"], model=getattr(self.llm, "model", ""), summary=(cleaned_episode["title"] if cleaned_episode else f"+{len(added_ids)} rules"), rules_count=len(new_parsed))
            self._committed = True
            self._commit_result = {
                "ok": True, "status": "DREAM_COMMITTED", "rules_written": len(new_parsed),
                "snapshot_id": snap_meta["snapshot_id"], "episode_id": ep_id, "bus_event_id": _bus_ev,
                "episode_title": cleaned_episode["title"] if cleaned_episode else "",
                "filmstrip_frames": len(cleaned_episode["filmstrip"]) if cleaned_episode else 0,
                "diff": diff_obj, "validation": val_res["checks"],
            }
            return self._commit_result

        return {"error": f"Unknown tool: {name}"}

    @staticmethod
    def _compact_messages_for_budget(messages: list[dict[str, Any]], *, keep_recent: int = 4, max_old_tool_chars: int = 260) -> int:
        """滑动窗口压缩早期工具观测输出，消除多步 ReAct 的二次方 Prompt Token 膨胀（降本 75%+）。"""
        compacted = 0
        cutoff = max(1, len(messages) - keep_recent)
        for idx in range(1, cutoff):
            m = messages[idx]
            if m.get("role") == "tool":
                c = str(m.get("content") or "")
                if len(c) > max_old_tool_chars + 40:
                    m["content"] = c[:max_old_tool_chars] + "...(早期观测已增量压缩，完整原话已入证据包)"
                    compacted += 1
        return compacted

    def run(
        self,
        *,
        force: bool = True,
        max_steps: int | None = None,
        trigger_mode: str = "manual",
        on_step: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        t_start = time.perf_counter()
        self._trigger_mode = trigger_mode
        self.ops_memory_dir.mkdir(parents=True, exist_ok=True)
        lock_path = self.ops_memory_dir / ".dream.lock"
        step_budget = max(3, min(14, int(max_steps or self.config.get("max_steps") or 7)))
        token_budget = max(8000, min(120000, int(self.config.get("max_prompt_tokens") or 28000)))

        run_log: dict[str, Any] = {
            "started_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "finished_at": "",
            "status": "running",
            "trigger_mode": trigger_mode,
            "model": getattr(self.llm, "model", "mock"),
            "protocol": getattr(self.llm, "protocol", "mock"),
            "steps": [],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0},
            "token_budget": token_budget,
            "compacted_tool_msgs": 0,
            "committed": False,
            "error": "",
        }

        def _emit(step_obj: dict[str, Any]) -> None:
            run_log["steps"].append(step_obj)
            if on_step:
                try:
                    on_step(step_obj)
                except Exception:
                    pass

        try:
            self._prev_rules_snapshot = {r["id"]: r for r in parse_hot_rules_file(self.ops_memory_dir / "HOT_RULES.md")}
            self._inspected_sids = set()
            with dext.DreamFileLock(lock_path):
                # Phase 0: Deterministic Evidence Extraction
                with astore.ArchiveStore(self.db_path, read_only=True) as st:
                    gate = dext.evaluate_dream_gate(st, force=force)
                    if not gate["should_run"]:
                        run_log["status"] = "skipped"
                        run_log["gate"] = gate
                        run_log["finished_at"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        self._save_run_log(run_log)
                        return run_log
                    self._evidence = dext.extract_evidence_pack(
                        st, self.pc_audit_json, ops_memory_dir=self.ops_memory_dir
                    )
                ev_p = self.ops_memory_dir / "evidence_pack.json"
                ev_p.write_text(json.dumps(self._evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                em = self._evidence.get("exploration_meta") or {}
                run_log["dream_mode"] = em.get("dream_mode", "")
                run_log["mode_label"] = em.get("mode_label", "")
                _emit(
                    {
                        "step": 0,
                        "phase": "EXTRACT",
                        "thought": em.get("mode_label") or "已抽取最新三轨证据包。",
                        "tool": "dream_extract",
                        "args": {"force": force, "mode": em.get("dream_mode", "")},
                        "observation_preview": f"本批新鲜会话 {em.get('sampled_fresh_count', 0)} 个（时间跨度 {em.get('date_span') or '-'}）· 纠偏 {len(self._evidence.get('user_correction_signals') or [])} 条 · 拍板 {len(self._evidence.get('decision_pivot_signals') or [])} 条",
                    }
                )

                next_num = 1
                for rid in self._prev_rules_snapshot:
                    m_num = re.search(r"(\d+)$", rid)
                    if m_num:
                        next_num = max(next_num, int(m_num.group(1)) + 1)

                messages: list[dict[str, Any]] = [
                    {
                        "role": "user",
                        "content": (
                            f"今天绝对日期是 {dt.date.today().strftime('%Y-%m-%d')}。"
                            f"当前模式：{em.get('mode_label', '增量/深挖')}。"
                            f"请按双脑睡眠 SOP 完成本场做梦（同时产出 REM 电影胶片 episode 与三轨热记忆 rules）："
                            f"1) 并行 Orient 读取 overview 与 current_memory；"
                            f"2) 并行读取 user_corrections 与 decision_pivots，锁定 1 个真实起锚卡点并调用 inspect_session_turns 打开第 1 帧现场；"
                            f"3) 顺着第 1 帧里的核心线索词调用 search_archive 搜跨月/跨平台弱关联，再调用 inspect_session_turns 打开 1~2 个关联会话，把 3~5 帧串成连贯梦境电影 filmstrip；"
                            f"4) 在 commit_dream_memory 中同时提交 episode（含片名、起锚卡点、3~5帧胶片、隐秘关联、晨间启发）与 rules（至少新挖 2~3 条，编号从 R-{next_num:03d} 起递增，轨一 4~6 条、轨二 4~6 条、轨三 3~4 条），通过 5 项硬门控并自动留存可回滚快照！"
                        ),
                    }
                ]

                last_call_sig = ""
                repeat_sig_count = 0
                budget_warned = False

                for step_no in range(1, step_budget + 1):
                    if step_no >= 3:
                        run_log["compacted_tool_msgs"] += self._compact_messages_for_budget(messages)
                    resp = self.llm.chat_with_tools(DREAM_SYSTEM_PROMPT, messages, DREAM_TOOL_SCHEMAS)
                    u = resp.get("usage") or {}
                    run_log["usage"]["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
                    run_log["usage"]["completion_tokens"] += int(u.get("completion_tokens") or 0)

                    thought = str(resp.get("thought") or "").strip()
                    tcalls = resp.get("tool_calls") or []

                    if not tcalls:
                        _emit(
                            {
                                "step": step_no,
                                "phase": "FINISH",
                                "thought": thought[:360] or "本轮 ReAct 推理结束。",
                                "tool": "",
                                "args": {},
                                "observation_preview": "已完成落盘" if self._committed else "未调用落盘工具即结束",
                                "elapsed_ms": resp.get("elapsed_ms", 0),
                            }
                        )
                        if self._committed:
                            break
                        if step_no < step_budget:
                            messages.append({"role": "assistant", "content": thought})
                            messages.append(
                                {
                                    "role": "user",
                                    "content": "你尚未调用 commit_dream_memory 完成硬门控校验与落盘，请立刻调用 commit_dream_memory 提交三轨规则。",
                                }
                            )
                            continue
                        break

                    messages.append({"role": "assistant", "content": thought, "tool_calls": tcalls})

                    for tc in tcalls:
                        tname = tc["name"]
                        targs = tc.get("arguments") or {}
                        sig = f"{tname}:{json.dumps(targs, sort_keys=True, ensure_ascii=False)}"
                        if sig == last_call_sig:
                            repeat_sig_count += 1
                        else:
                            last_call_sig = sig
                            repeat_sig_count = 0

                        if repeat_sig_count >= 2:
                            obs: dict[str, Any] = {
                                "error": "检测到连续重复调用相同工具与参数（触发死循环断路器），请立即换工具或直接调用 commit_dream_memory 收敛。"
                            }
                        else:
                            obs = self._exec_tool(tname, targs)

                        obs_str = json.dumps(obs, ensure_ascii=False)
                        if len(obs_str) > 2200:
                            obs_str = obs_str[:2150] + '..."'
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "name": tname, "content": obs_str})

                        phase = "COMMIT" if tname == "commit_dream_memory" else ("GATHER" if tname in ("inspect_session_turns", "inspect_session_traces", "search_archive") else "ORIENT")
                        if obs.get("status") == "DREAM_COMMITTED":
                            df = obs.get("diff") or {}
                            ep_t = f"《{obs.get('episode_title')}》({obs.get('filmstrip_frames')}帧) · " if obs.get("episode_title") else ""
                            obs_prev = (
                                f"硬门控通过 · {ep_t}共 {obs.get('rules_written')} 条规则"
                                f"（+新增 {len(df.get('added_ids') or [])} · ~演进 {len(df.get('updated_ids') or [])} · ✕精简 {len(df.get('retired_ids') or [])}）· 已存快照 {obs.get('snapshot_id', '')[:20]}"
                            )
                        elif obs.get("status") == "DREAM_VALIDATE_FAILED":
                            obs_prev = f"门控打回自纠偏：{obs.get('errors', [''])[0][:120]}"
                        else:
                            obs_prev = obs_str[:160]
                        _emit(
                            {
                                "step": step_no,
                                "phase": phase,
                                "thought": thought[:280],
                                "tool": tname,
                                "args": {k: (f"[{len(v)} items]" if isinstance(v, list) else v) for k, v in targs.items()},
                                "observation_preview": obs_prev,
                                "elapsed_ms": resp.get("elapsed_ms", 0),
                            }
                        )

                    if self._committed:
                        break
                    if not budget_warned and (
                        run_log["usage"]["prompt_tokens"] >= int(token_budget * 0.8) or step_no == step_budget - 1
                    ):
                        budget_warned = True
                        messages.append(
                            {
                                "role": "user",
                                "content": "增量成本预算提示：已接近本轮 Token 预算上限，请停止继续搜索，立即基于已核实证据调用 commit_dream_memory 收敛落盘。",
                            }
                        )
                    if run_log["usage"]["prompt_tokens"] >= token_budget and step_no < step_budget:
                        break

                run_log["committed"] = self._committed
                run_log["commit_result"] = self._commit_result
                run_log["diff"] = self._commit_result.get("diff") or {}
                run_log["status"] = "completed" if self._committed else "incomplete"
                if not self._committed and not run_log["error"]:
                    run_log["error"] = f"在 {step_budget} 步预算内未通过硬门控落盘，请查看轨迹明细。"
        except Exception as exc:
            run_log["status"] = "failed"
            run_log["error"] = str(exc)
        finally:
            run_log["elapsed_sec"] = round(time.perf_counter() - t_start, 2)
            run_log["finished_at"] = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._save_run_log(run_log)
        return run_log

    def _save_run_log(self, run_log: dict[str, Any]) -> None:
        try:
            self.ops_memory_dir.mkdir(parents=True, exist_ok=True)
            p = self.ops_memory_dir / "last_dream_run.json"
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(run_log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(p)
        except OSError:
            pass


def run_sleep_session(
    *,
    cycles: int = 2,
    trigger_mode: str = "manual_multi",
    db_path: Path = DEFAULT_DB_PATH,
    vault_dir: Path = DEFAULT_VAULT_DIR,
    ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR,
    pc_audit_json: Path = DEFAULT_PC_AUDIT_JSON,
    llm_client: Any | None = None,
    config: dict[str, Any] | None = None,
    on_step: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """多周期连续睡眠巡航（Cycle 1 → Cycle 2 → ...）：每场自动推进已探索游标，连续产出多部不同主题的梦境胶片。"""
    total_cycles = max(1, min(5, int(cycles)))
    cycle_results: list[dict[str, Any]] = []
    episodes_created: list[str] = []
    total_prompt = 0
    total_comp = 0
    last_res: dict[str, Any] = {}
    t0 = time.perf_counter()

    for c_idx in range(1, total_cycles + 1):
        def _tagged_step(st: dict[str, Any], _ci: int = c_idx) -> None:
            if on_step:
                enriched = dict(st)
                if total_cycles > 1:
                    enriched["cycle"] = _ci
                    enriched["total_cycles"] = total_cycles
                on_step(enriched)

        agent = DreamReActAgent(
            db_path=db_path,
            vault_dir=vault_dir,
            ops_memory_dir=ops_memory_dir,
            pc_audit_json=pc_audit_json,
            llm_client=llm_client,
            config=config,
        )
        res = agent.run(force=True, trigger_mode=trigger_mode, on_step=_tagged_step)
        cycle_results.append(res)
        last_res = res
        u = res.get("usage") or {}
        total_prompt += int(u.get("prompt_tokens") or 0)
        total_comp += int(u.get("completion_tokens") or 0)
        ep_id = (res.get("commit_result") or {}).get("episode_id")
        if ep_id:
            episodes_created.append(ep_id)
        if not res.get("committed"):
            break
        if c_idx < total_cycles:
            time.sleep(1.5)

    if trigger_mode.startswith("auto_"):
        save_sleep_config(ops_memory_dir, {"last_auto_sleep_at": dt.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")})

    return {
        "status": "completed" if any(r.get("committed") for r in cycle_results) else last_res.get("status", "failed"),
        "committed": any(r.get("committed") for r in cycle_results),
        "cycles_requested": total_cycles,
        "cycles_completed": sum(1 for r in cycle_results if r.get("committed")),
        "episodes_created": episodes_created,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "usage": {"prompt_tokens": total_prompt, "completion_tokens": total_comp},
        "last_run": last_res,
        "error": last_res.get("error", "") if not any(r.get("committed") for r in cycle_results) else "",
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TrueMem · 真忆母仓 双脑睡眠 Dream V3.0 引擎")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--vault-dir", type=Path, default=DEFAULT_VAULT_DIR)
    parser.add_argument("--ops-memory-dir", type=Path, default=DEFAULT_OPS_MEMORY_DIR)
    parser.add_argument("--pc-audit-json", type=Path, default=DEFAULT_PC_AUDIT_JSON)
    parser.add_argument("--force", action="store_true", help="跳过 24h+5会话 门控立即运行")
    parser.add_argument("--cycles", type=int, default=1, help="连续梦境周期数 (1~5)")
    parser.add_argument("--max-steps", type=int, default=10)
    parser.add_argument("--test-connection", action="store_true", help="仅测试当前模型配置连通性")
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    cfg = load_dream_config(args.ops_memory_dir)
    if args.test_connection:
        res = LLMClient(cfg).test_connection()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("ok") else 1

    if args.cycles > 1:
        res = run_sleep_session(
            cycles=args.cycles,
            trigger_mode="cli_multi",
            db_path=args.db_path,
            vault_dir=args.vault_dir,
            ops_memory_dir=args.ops_memory_dir,
            pc_audit_json=args.pc_audit_json,
            config=cfg,
        )
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("committed") else 1

    agent = DreamReActAgent(
        db_path=args.db_path,
        vault_dir=args.vault_dir,
        ops_memory_dir=args.ops_memory_dir,
        pc_audit_json=args.pc_audit_json,
        config=cfg,
    )
    res = agent.run(force=args.force, max_steps=args.max_steps)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("committed") or res.get("status") == "skipped" else 1


if __name__ == "__main__":
    raise SystemExit(main())
