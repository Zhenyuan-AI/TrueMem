#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 远程 MCP + REST API + 自演化组织生态 + 五维协作工单 + 团队通讯服务（HTTP，Bearer 独立钥匙 + Scope 权限 · v6.7.0）。
纯 Python 3.12+ 标准库实现，零第三方依赖，零个人/用户名/固定盘符/密钥/私有域名硬编码。

核心能力与商业安全防线（兼容既有钥匙与长期配对码，不使已配对设备失效）：
1. 搜索与统计硬隔离：archive_search_verbatim / GET /api/v1/search 强制排除 source_bucket='relay'/'ticket'，
   避免任何 AI 靠关键词搜索穿透团队通讯录或 [私密] 消息。
2. Scope 权限模型（ops_memory/member_meta.json，0600）：
   - 既有白名单成员（agent_tokens.json 中无 meta 记录者）自动保留兼容权限；
   - 新增 Bot 默认开通本人工作区读写与工单通道（["memory:read", "memory:write", "ticket:access"]），relay:access 默认关闭，须管理员显式勾选；
   - 新增 Bot 仅在授予 relay:access 时签发 24h 一次性/短期配对码，同时返回一次可复制 MCP 配置片段。
3. 结构化目标式工单 + 五维正交协作配方（ops_memory/tickets.json + collab_playbooks.json，0600）：
   - 协作任务以强类型 JSON 字段（to/title/status_text/goal/acceptance/ticket_ref + 可选 collab 配方）独立存储与分发；
   - 支持单人直办、母单切片池瓜分自动汇聚、上下游工序链自动交棒、交卷前盲封会审及同题盲写择优。
4. 写入前密钥自动打码：relay / memory / ticket 全部经过 pii_sanitizer.sanitize_text() 拦截明文密钥（含 tm_ 前缀）。
5. 既有防线全保留：hmac.compare_digest 常量时间比对、强制绑定真实身份防伪造、pair 按 IP 限流、
   追加式审计日志 audit_log.jsonl（0600）、1MB 请求体上限（413）及标准安全响应头（含 CSP）。
"""

from __future__ import annotations

import argparse
import base64
import datetime
import hashlib
import hmac
import html as _html
import io
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse, urlunparse

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from core.env_loader import load_dotenv_if_present; load_dotenv_if_present(ROOT)  # noqa: E402

import agent_bus  # noqa: E402
import archive_store  # noqa: E402
import org_ecology  # noqa: E402
import pii_sanitizer  # noqa: E402
import pr_pipeline  # noqa: E402
import provenance_auth  # noqa: E402
import ticket_safety_linter  # noqa: E402
import version_info  # noqa: E402
import workspace_fs  # noqa: E402

DB = ROOT / "knowledge" / "lossless_archive.db"
OPS = ROOT / "ops_memory"
WORKSPACES = ROOT / "workspaces"
TOKEN = os.environ.get("TRUEMEM_MCP_TOKEN", "")

MAX_JSON_BODY_BYTES = 1 * 1024 * 1024
PAIR_FAIL_LIMIT = 5
PAIR_WINDOW_SEC = 300.0
PAIR_LOCK_SEC = 300.0
NEW_BOT_PAIR_TTL_SEC = 86400.0
SERVER_VERSION = version_info.get_version()

VALID_SCOPES = ("memory:read", "memory:write", "ticket:access", "relay:access")
DEFAULT_NEW_BOT_SCOPES = ["memory:read", "memory:write", "ticket:access"]
LEGACY_WHITELIST_SCOPES = ["memory:read", "memory:write", "ticket:access", "relay:access"]
VALID_DEVICE_TYPES = ("mcp_remote", "local_pc", "hardware")
VALID_TIERS = ("executor", "reviewer", "coordinator", "owner", "boss")
VALID_TICKET_STATES = ("open", "in_progress", "review", "done", "superseded", "blocked", "needs_boss")
VALID_PRIORITIES = ("normal", "high", "urgent")
SUPREME_DIRECTIVE = (
    "工作区边界说明：(1)每位成员独立拥有专属工作区与专属联络区，跨工位查看仅按同部门授权或上下游部门定向连线显式开放；"
    "(2)所有已归档数据受持久保护、无直接删除接口，如需清理重复或测试记录，请调用 archive_propose_cleanup 列出清单报空间主人确认后执行软隐藏。"
)

from apps.mcp_tools import TOOL_SCOPES as _TOOL_SCOPES, TOOLS  # noqa: E402

_PAIR_LOCK = threading.Lock()
_PAIR_FAILS: dict[str, dict] = {}
_AUDIT_LOCK = threading.Lock()
_META_LOCK = threading.Lock()
_TICKET_LOCK = threading.Lock()
_HEARTBEAT_LOCK = threading.Lock()
_SCHED_LOCK = threading.Lock()
_OAUTH_LOCK = threading.Lock()
_QA_SSO_LOCK = threading.Lock()
OAUTH_CODE_TTL_SEC = 300.0
DEFAULT_SCHED_TZ_OFFSET_HOURS = 8


def is_qa_sandbox_enabled(ops_dir: Path | None = None) -> bool:
    """商业安全默认关闭前端 QA 免密沙箱，仅在显式配置环境变量或 ops_memory/qa_sandbox_config.json 开启时放行。"""
    env_flag = str(os.environ.get("TRUEMEM_ENABLE_QA_SANDBOX") or "").strip().lower()
    if env_flag in ("1", "true", "yes", "on"):
        return True
    if env_flag in ("0", "false", "no", "off"):
        return False
    cfg = _load_json_safe((ops_dir or OPS) / "qa_sandbox_config.json", {})
    return bool(isinstance(cfg, dict) and cfg.get("enabled") is True)


def issue_qa_sandbox_ticket(agent: str, *, ttl_minutes: int = 120, public_base_url: str = "") -> dict:
    """为已认证在岗 Bot 签发限时前端 QA 演练沙箱免密直达链接（仅存票据 SHA-256 哈希，响应不返回任何密码字段）。"""
    if not is_qa_sandbox_enabled(OPS):
        raise PermissionError("当前母仓空间未启用前端 QA 演练沙箱（商业版默认关闭；管理员可通过 TRUEMEM_ENABLE_QA_SANDBOX=1 或 ops_memory/qa_sandbox_config.json 按需开启）")
    ag_raw = str(agent or "").strip()
    ag_norm = re.sub(r"[^0-9A-Za-z_\-\u4e00-\u9fff]+", "_", ag_raw.lower()).strip("_")[:32] or "bot"
    qa_user = f"qa_{ag_norm}"
    if ttl_minutes is None or isinstance(ttl_minutes, bool):
        raise ValueError("ttl_minutes 必须是 15~240 之间的整数")
    try:
        ttl_m = int(ttl_minutes)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"ttl_minutes 必须是 15~240 之间的整数，收到：{ttl_minutes!r}") from exc
    if ttl_m < 15 or ttl_m > 240:
        raise ValueError(f"ttl_minutes 超出允许范围（15~240 分钟），收到：{ttl_m}")
    now_t = time.time()
    exp_t = now_t + ttl_m * 60
    ticket = "tmqasso_" + secrets.token_urlsafe(24)
    ticket_sha = hashlib.sha256(ticket.encode("utf-8")).hexdigest()
    exp_cst = datetime.datetime.fromtimestamp(exp_t, datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S +08:00")

    p = OPS / "qa_sso_tickets.json"
    with _QA_SSO_LOCK:
        raw = _load_json_safe(p, {})
        store = raw if isinstance(raw, dict) else {}
        store = {k: v for k, v in store.items() if isinstance(v, dict) and float(v.get("exp") or 0) > now_t}
        store[qa_user] = {
            "agent": ag_raw or ag_norm,
            "username": qa_user,
            "role": "qa_sandbox",
            "ticket_sha256": ticket_sha,
            "exp": exp_t,
            "expires_at": exp_cst,
            "created_at": _utc_now_str(),
        }
        _save_json_private(p, store)

    from core.public_url import resolve_public_base_url
    base = resolve_public_base_url(public_base_url, require_public=True)
    append_audit("qa_ticket_issue", agent=ag_raw or ag_norm, path="archive_get_qa_login_link", status=200, detail=f"qa_user={qa_user} ttl_m={ttl_m}")
    return {
        "ok": True,
        "qa_username": qa_user,
        "role": "qa_sandbox",
        "sso_url": f"{base}/qa-sso?ticket={ticket}",
        "login_url": f"{base}/login",
        "expires_in_minutes": ttl_m,
        "expires_at": exp_cst,
        "sandbox_rules": (
            "QA 演练沙箱模式：全 7 大页面与全部业务按钮均可真实点击验证；"
            "后端对写请求自动走 dry_run 演练路径，不改动真实生产数据、不暴露真实钥匙，点击轨迹记入安全审计日志。"
        ),
    }


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


def _chmod_private(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _const_eq(a: str, b: str) -> bool:
    """常量时间比对（UTF-8 bytes），彻底避免中文字符触发 hmac.compare_digest TypeError。"""
    return hmac.compare_digest(str(a).encode("utf-8"), str(b).encode("utf-8"))


def _make_member_token(name: str) -> str:
    """生成纯 ASCII 独立钥匙（适配 HTTP Authorization 头标准，兼容中文 Bot 名称）。"""
    slug = "".join(c for c in name if c.isascii() and c.isalnum())[:16]
    if not slug:
        slug = "bot" + secrets.token_hex(3)
    return f"tm_{slug}_{secrets.token_urlsafe(24)}"


def _save_json_private(path: Path, obj: object) -> None:
    OPS.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    _chmod_private(path)


def _load_json_safe(path: Path, default: object) -> object:
    try:
        if not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _sanitize_for_storage(text: str) -> tuple[str, bool]:
    """写入前拦截并不可逆打码明文密钥（保留正常业务内容与格式）。"""
    raw = str(text or "")
    cleaned = pii_sanitizer.sanitize_text(raw, redact_pii=False, fix_homophone=False)
    return cleaned, (cleaned != raw)


_CST_TZ = datetime.timezone(datetime.timedelta(hours=8))


def _utc_now_str() -> str:
    """统一返回带时区的北京时间字符串（YYYY-MM-DD HH:MM:SS +08:00），杜绝同屏 UTC/CST 混用。"""
    return datetime.datetime.now(_CST_TZ).strftime("%Y-%m-%d %H:%M:%S +08:00")


def reset_pair_rate_limits() -> None:
    """供测试清理按 IP 配对限流状态。"""
    with _PAIR_LOCK:
        _PAIR_FAILS.clear()


def _check_pair_rate_limit(ip: str) -> tuple[bool, int]:
    now = time.time()
    with _PAIR_LOCK:
        rec = _PAIR_FAILS.get(ip)
        if not rec:
            return True, 0
        locked_until = float(rec.get("locked_until") or 0.0)
        if locked_until > now:
            return False, max(1, int(locked_until - now))
        if now - float(rec.get("first_ts") or now) > PAIR_WINDOW_SEC:
            _PAIR_FAILS.pop(ip, None)
            return True, 0
        return True, 0


def _record_pair_failure(ip: str) -> int:
    now = time.time()
    with _PAIR_LOCK:
        rec = _PAIR_FAILS.get(ip)
        if not rec or (now - float(rec.get("first_ts") or now) > PAIR_WINDOW_SEC):
            rec = {"count": 1, "first_ts": now, "locked_until": 0.0}
        else:
            rec["count"] = int(rec.get("count") or 0) + 1
        if rec["count"] >= PAIR_FAIL_LIMIT:
            rec["locked_until"] = now + PAIR_LOCK_SEC
        _PAIR_FAILS[ip] = rec
        return int(rec["count"])


def _clear_pair_failure(ip: str) -> None:
    with _PAIR_LOCK:
        _PAIR_FAILS.pop(ip, None)


def append_audit(action: str, *, agent: str = "", ip: str = "", path: str = "", status: int = 200, detail: str = "") -> None:
    """追加式安全审计日志（严禁记录任何明文钥匙、配对码或 [私密] 消息正文）。"""
    try:
        OPS.mkdir(parents=True, exist_ok=True)
        af = OPS / "audit_log.jsonl"
        entry = {
            "ts": _utc_now_str(),
            "action": str(action)[:40],
            "agent": str(agent)[:32],
            "ip": str(ip)[:64],
            "path": str(path)[:80],
            "status": int(status),
            "detail": str(detail)[:140],
        }
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        with _AUDIT_LOCK:
            with af.open("a", encoding="utf-8") as fh:
                fh.write(line)
            _chmod_private(af)
    except Exception:
        pass


def read_audit_tail(lim: int = 50) -> list[dict]:
    af = OPS / "audit_log.jsonl"
    if not af.exists():
        return []
    lim = max(1, min(int(lim), 200))
    try:
        lines = af.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    out: list[dict] = []
    for ln in reversed(lines[-lim:]):
        try:
            out.append(json.loads(ln))
        except Exception:
            continue
    return out


def _last_active_map() -> dict[str, str]:
    af = OPS / "audit_log.jsonl"
    if not af.exists():
        return {}
    out: dict[str, str] = {}
    try:
        lines = af.read_text(encoding="utf-8", errors="replace").splitlines()
        for ln in lines[-2000:]:
            try:
                ev = json.loads(ln)
                ag = str(ev.get("agent") or "").strip().lower()
                ts = str(ev.get("ts") or "")
                if ag and ts:
                    out[ag] = ts
            except Exception:
                continue
    except OSError:
        pass
    return out


def member_meta() -> dict[str, dict]:
    return workspace_fs.load_merged_member_meta(OPS)


def _save_member_meta(meta: dict[str, dict]) -> None:
    with _META_LOCK:
        _save_json_private(OPS / "member_meta.json", meta)


def normalize_scopes(raw_scopes: object, *, default: list[str] | None = None) -> list[str]:
    if raw_scopes is None:
        return list(default if default is not None else DEFAULT_NEW_BOT_SCOPES)
    if not isinstance(raw_scopes, list):
        raise ValueError("scopes 必须是数组")
    cleaned = [str(s).strip() for s in raw_scopes if str(s).strip() in VALID_SCOPES]
    # 保持顺序去重
    return list(dict.fromkeys(cleaned))


def _clean_str_list(raw: object, *, max_items: int = 24, max_len: int = 40) -> list[str]:
    if isinstance(raw, str):
        parts = [p.strip()[:max_len] for p in re.split(r"[,，;；\n]+", raw) if p.strip()]
    elif isinstance(raw, list):
        parts = [str(p).strip()[:max_len] for p in raw if str(p).strip()]
    else:
        return []
    return list(dict.fromkeys(parts))[:max_items]


def get_agent_profile(agent: str) -> dict:
    """读取单个员工完整工位档案（含职级、部门、同部门互看开关、上下游定向连线与考勤周期）。"""
    ag = str(agent or "").strip().lower()
    if ag in ("boss", "master"):
        return {
            "agent": ag,
            "role": "公司老板（最高决策权限）",
            "tier": "boss",
            "department": "总办",
            "dept_peer_read": True,
            "connected_departments": [],
            "connected_bots": [],
            "expected_checkin_hours": 0,
            "schedule_mode": "on_demand",
            "device_type": "mcp_remote",
            "scopes": list(LEGACY_WHITELIST_SCOPES),
            "is_legacy": False,
        }
    meta = member_meta()
    entry = meta.get(ag)
    if not isinstance(entry, dict):
        # 兼容性红线：既有存量白名单成员未写入 meta 时，维持原权限直至老板分配部门与连线
        return {
            "agent": ag,
            "role": "",
            "tier": "reviewer",
            "department": "",
            "dept_peer_read": False,
            "connected_departments": [],
            "connected_bots": [],
            "expected_checkin_hours": 24,
            "schedule_mode": "polling_30m",
            "device_type": "mcp_remote",
            "scopes": list(LEGACY_WHITELIST_SCOPES),
            "is_legacy": True,
        }
    tier = str(entry.get("tier") or "executor").strip().lower()
    if tier not in VALID_TIERS:
        tier = "executor"
    try:
        chk_h = max(0, min(int(entry.get("expected_checkin_hours", 24)), 720))
    except Exception:
        chk_h = 24
    raw_sm = str(entry.get("schedule_mode") or "").strip().lower()
    dtype_v = str(entry.get("device_type") or "mcp_remote").strip().lower()
    if raw_sm not in ("polling_30m", "on_demand"):
        raw_sm = "on_demand" if (chk_h == 0 or tier in ("owner", "boss") or (tier == "coordinator" and dtype_v == "local_pc")) else "polling_30m"
    if raw_sm == "on_demand":
        chk_h = 0
    return {
        "agent": ag,
        "role": str(entry.get("role") or ""),
        "tier": tier,
        "department": str(entry.get("department") or "").strip()[:40],
        "dept_peer_read": bool(entry.get("dept_peer_read", False)),
        "connected_departments": _clean_str_list(entry.get("connected_departments")),
        "connected_bots": [x.lower() for x in _clean_str_list(entry.get("connected_bots"))],
        "capabilities": [x.lower() for x in _clean_str_list(entry.get("capabilities"))],
        "expected_checkin_hours": chk_h,
        "schedule_mode": raw_sm,
        "device_type": str(entry.get("device_type") or "mcp_remote"),
        "scopes": [str(s) for s in entry.get("scopes", []) if str(s) in VALID_SCOPES]
        if isinstance(entry.get("scopes"), list)
        else list(DEFAULT_NEW_BOT_SCOPES),
        "is_legacy": False,
    }


def get_visible_workspaces(agent: str) -> set[str] | None:
    """统一委托 workspace_fs.evaluate_workspace_access 作为唯一权限真相源（SSOT）。"""
    ag = str(agent or "").strip().lower()
    if not ag:
        return None
    pol = workspace_fs.evaluate_workspace_access(OPS, ag)
    return pol["allowed_workspaces"]


def _heartbeats_path() -> Path:
    return OPS / "heartbeats.json"


def load_heartbeats() -> dict[str, dict]:
    raw = _load_json_safe(_heartbeats_path(), {})
    return raw if isinstance(raw, dict) else {}


def record_checkin(
    agent: str,
    *,
    status: str = "ok",
    note: str = "",
    open_count: int | None = None,
    preserve_active_status: bool = False,
) -> dict:
    ag = str(agent or "").strip().lower()
    if not ag:
        raise ValueError("agent 不能为空")
    st_val = str(status if status is not None and str(status).strip() else "ok").strip().lower()
    valid_statuses = ("ok", "working", "blocked", "idle", "error")
    if st_val not in valid_statuses:
        raise ValueError(f"非法 status：{status!r}，必须是 {valid_statuses} 之一")
    note_c, _ = _sanitize_for_storage(str(note or "").strip()[:240])
    now = _utc_now_str()
    with _HEARTBEAT_LOCK:
        hb = load_heartbeats()
        prev = hb.get(ag) if isinstance(hb.get(ag), dict) else {}
        final_status = st_val
        if preserve_active_status and str(prev.get("status") or "") in ("working", "blocked"):
            final_status = str(prev.get("status"))
        final_open_cnt = int(open_count) if open_count is not None else None
        if final_open_cnt is None:
            try:
                final_open_cnt = len(list_tickets(to=ag, state="open", limit=100, viewer=ag, exact_to=True))
            except Exception:
                final_open_cnt = int(prev.get("open_count", 0))
        rec = {
            "agent": ag,
            "last_checkin": now,
            "status": final_status,
            "note": note_c or prev.get("note", ""),
            "open_count": final_open_cnt,
            "checkin_count": int(prev.get("checkin_count", 0)) + 1,
        }
        hb[ag] = rec
        _save_json_private(_heartbeats_path(), hb)
    return rec


def get_agent_scopes(agent: str) -> list[str]:
    return get_agent_profile(agent)["scopes"]


def has_scope(agent: str, scope: str) -> bool:
    return scope in get_agent_scopes(agent)


def pair_cfg() -> list[dict] | dict:
    raw = _load_json_safe(OPS / "pair.json", [])
    return raw if isinstance(raw, (list, dict)) else []


def agent_tokens() -> dict[str, str]:
    raw = _load_json_safe(OPS / "agent_tokens.json", {})
    return raw if isinstance(raw, dict) else {}


def _schedules_path() -> Path:
    return OPS / "schedules.json"


def load_schedules() -> list[dict]:
    with _SCHED_LOCK:
        raw = _load_json_safe(_schedules_path(), [])
        return [dict(x) for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []


def save_schedule(req: dict, *, created_by: str = "boss") -> dict:
    """新建或更新周期工单自动放单规则（daily / weekly / interval_hours）。"""
    sid = str(req.get("id") or "").strip()[:32]
    name = str(req.get("name") or "").strip()[:80]
    to_c = str(req.get("to") or "").strip()[:40]
    title_c, _ = _sanitize_for_storage(str(req.get("title") or "").strip()[:120])
    status_c, _ = _sanitize_for_storage(str(req.get("status_text") or "").strip()[:600])
    goal_c, _ = _sanitize_for_storage(str(req.get("goal") or "").strip()[:600])
    acc_c, _ = _sanitize_for_storage(str(req.get("acceptance") or "").strip()[:600])
    cadence = str(req.get("cadence") or "daily").strip().lower()
    if cadence not in ("daily", "weekly", "interval_hours"):
        cadence = "daily"
    run_time = str(req.get("run_time") or "09:00").strip()[:5]
    if not re.fullmatch(r"\d{2}:\d{2}", run_time):
        run_time = "09:00"
    raw_wd = req.get("weekdays")
    weekdays: list[int] = []
    if isinstance(raw_wd, list):
        for w in raw_wd:
            try:
                wi = int(w)
                if 1 <= wi <= 7:
                    weekdays.append(wi)
            except Exception:
                pass
    elif isinstance(raw_wd, str) and raw_wd.strip():
        for p in re.split(r"[,，\s]+", raw_wd.strip()):
            try:
                wi = int(p)
                if 1 <= wi <= 7:
                    weekdays.append(wi)
            except Exception:
                pass
    weekdays = sorted(set(weekdays)) or [1, 2, 3, 4, 5]
    try:
        interval_h = max(1, min(int(req.get("interval_hours") or 24), 720))
    except Exception:
        interval_h = 24
    prio = str(req.get("priority") or "normal").strip().lower()
    if prio not in VALID_PRIORITIES:
        prio = "normal"
    reviewer = str(req.get("reviewer") or "").strip()[:32]
    department = str(req.get("department") or "").strip()[:40]
    if not department and to_c.lower() not in ("all", "全体", "boss", "master"):
        department = get_agent_profile(to_c).get("department", "")
    enabled = bool(req.get("enabled", True))
    skip_if_open = bool(req.get("skip_if_open", True))
    if not to_c or not title_c or not goal_c or not acc_c:
        raise ValueError("收件员工、事项、目标、验收标准均为必填项")

    now = _utc_now_str()
    with _SCHED_LOCK:
        raw = _load_json_safe(_schedules_path(), [])
        items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        existing = next((x for x in items if sid and str(x.get("id")) == sid), None)
        if existing is None:
            sid = "SCH-" + secrets.token_hex(3).upper()
            rec = {
                "id": sid,
                "name": name or title_c[:40],
                "to": to_c,
                "reviewer": reviewer,
                "department": department,
                "priority": prio,
                "cadence": cadence,
                "run_time": run_time,
                "weekdays": weekdays,
                "interval_hours": interval_h,
                "title": title_c,
                "status_text": status_c,
                "goal": goal_c,
                "acceptance": acc_c,
                "enabled": enabled,
                "skip_if_open": skip_if_open,
                "created_by": created_by,
                "created_at": now,
                "updated_at": now,
                "last_run_at": "",
                "last_run_slot": "",
                "last_ticket_id": "",
                "run_count": 0,
            }
            items.append(rec)
        else:
            existing.update(
                {
                    "name": name or existing.get("name") or title_c[:40],
                    "to": to_c,
                    "reviewer": reviewer,
                    "department": department,
                    "priority": prio,
                    "cadence": cadence,
                    "run_time": run_time,
                    "weekdays": weekdays,
                    "interval_hours": interval_h,
                    "title": title_c,
                    "status_text": status_c,
                    "goal": goal_c,
                    "acceptance": acc_c,
                    "enabled": enabled,
                    "skip_if_open": skip_if_open,
                    "updated_at": now,
                }
            )
            rec = dict(existing)
        _save_json_private(_schedules_path(), items)
    return rec


def toggle_schedule(schedule_id: str, enabled: bool) -> dict:
    sid = str(schedule_id or "").strip()
    with _SCHED_LOCK:
        raw = _load_json_safe(_schedules_path(), [])
        items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        target = next((x for x in items if str(x.get("id")) == sid), None)
        if target is None:
            raise LookupError("周期规则不存在")
        target["enabled"] = bool(enabled)
        target["updated_at"] = _utc_now_str()
        _save_json_private(_schedules_path(), items)
        return dict(target)


def delete_schedule(schedule_id: str) -> bool:
    sid = str(schedule_id or "").strip()
    with _SCHED_LOCK:
        raw = _load_json_safe(_schedules_path(), [])
        items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        new_items = [x for x in items if str(x.get("id")) != sid]
        if len(new_items) == len(items):
            return False
        _save_json_private(_schedules_path(), new_items)
        return True


def _is_ticket_still_open(ticket_id: str) -> bool:
    if not ticket_id:
        return False
    with _TICKET_LOCK:
        items = _load_tickets_unlocked()
    for it in items:
        if str(it.get("id")) == ticket_id:
            return str(it.get("state") or "") in ("open", "in_progress")
    return False


def _spawn_ticket_for_schedule(sch: dict, *, now_local: datetime.datetime, slot: str, triggered_by: str) -> dict:
    date_tag = now_local.strftime("%Y-%m-%d")
    title = f"[{date_tag}] {sch.get('title', '')}"[:120]
    t = create_ticket(
        created_by=triggered_by,
        to=str(sch.get("to") or ""),
        title=title,
        status_text=str(sch.get("status_text") or f"周期规则 {sch.get('id')} 自动放单（{date_tag}）"),
        goal=str(sch.get("goal") or ""),
        acceptance=str(sch.get("acceptance") or ""),
        ticket_ref=str(sch.get("id") or ""),
        priority=str(sch.get("priority") or "normal"),
        reviewer=str(sch.get("reviewer") or ""),
        department=str(sch.get("department") or ""),
    )
    return t


def run_schedule_now(schedule_id: str, *, triggered_by: str = "boss", now_utc: datetime.datetime | None = None) -> dict:
    sid = str(schedule_id or "").strip()
    now_u = now_utc or datetime.datetime.now(datetime.timezone.utc)
    now_local = now_u + datetime.timedelta(hours=DEFAULT_SCHED_TZ_OFFSET_HOURS)
    slot = now_local.strftime("%Y-%m-%d")
    with _SCHED_LOCK:
        raw = _load_json_safe(_schedules_path(), [])
        items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        target = next((x for x in items if str(x.get("id")) == sid), None)
        if target is None:
            raise LookupError("周期规则不存在")
        t = _spawn_ticket_for_schedule(target, now_local=now_local, slot=slot, triggered_by=triggered_by)
        target["last_run_at"] = now_u.strftime("%Y-%m-%d %H:%M:%S")
        target["last_run_slot"] = slot
        target["last_ticket_id"] = t["id"]
        target["run_count"] = int(target.get("run_count") or 0) + 1
        target["updated_at"] = now_u.strftime("%Y-%m-%d %H:%M:%S")
        _save_json_private(_schedules_path(), items)
    append_audit("schedule_fire", agent=triggered_by, path="/api/v1/schedules/run", status=201, detail=f"sch={sid} tk={t['id']} to={t['to']}")
    return {"schedule": dict(target), "ticket": t}


def tick_due_schedules(now_utc: datetime.datetime | None = None) -> list[dict]:
    """后台周期放单心跳：检查所有已启用规则，到点自动生成结构化工单（含幂等防重与未闭环跳过保护）。"""
    now_u = now_utc or datetime.datetime.now(datetime.timezone.utc)
    now_local = now_u + datetime.timedelta(hours=DEFAULT_SCHED_TZ_OFFSET_HOURS)
    today_slot = now_local.strftime("%Y-%m-%d")
    hhmm = now_local.strftime("%H:%M")
    iso_wd = now_local.isoweekday()
    fired: list[dict] = []
    with _SCHED_LOCK:
        raw = _load_json_safe(_schedules_path(), [])
        items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
        changed = False
        for sch in items:
            if not sch.get("enabled", True):
                continue
            cad = str(sch.get("cadence") or "daily")
            due = False
            slot = today_slot
            if cad == "daily":
                if hhmm >= str(sch.get("run_time") or "09:00") and str(sch.get("last_run_slot") or "") != today_slot:
                    due = True
            elif cad == "weekly":
                wds = sch.get("weekdays") if isinstance(sch.get("weekdays"), list) else [1, 2, 3, 4, 5]
                if iso_wd in wds and hhmm >= str(sch.get("run_time") or "09:00") and str(sch.get("last_run_slot") or "") != today_slot:
                    due = True
            elif cad == "interval_hours":
                iv_h = max(1, int(sch.get("interval_hours") or 24))
                last_at = str(sch.get("last_run_at") or "")
                slot = now_u.strftime("%Y-%m-%dT%H")
                if not last_at:
                    due = True
                else:
                    try:
                        prev_dt = datetime.datetime.strptime(last_at[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
                        if (now_u - prev_dt).total_seconds() >= iv_h * 3600:
                            due = True
                    except Exception:
                        due = True
            if not due:
                continue
            if sch.get("skip_if_open", True) and _is_ticket_still_open(str(sch.get("last_ticket_id") or "")):
                sch["last_run_slot"] = slot
                sch["last_skip_reason"] = "上一周期工单尚未完成，已跳过防堆积"
                changed = True
                continue
            try:
                t = _spawn_ticket_for_schedule(sch, now_local=now_local, slot=slot, triggered_by="scheduler")
                sch["last_run_at"] = now_u.strftime("%Y-%m-%d %H:%M:%S")
                sch["last_run_slot"] = slot
                sch["last_ticket_id"] = t["id"]
                sch["last_skip_reason"] = ""
                sch["run_count"] = int(sch.get("run_count") or 0) + 1
                sch["updated_at"] = now_u.strftime("%Y-%m-%d %H:%M:%S")
                changed = True
                fired.append({"schedule_id": sch["id"], "ticket_id": t["id"], "to": t["to"]})
                append_audit("schedule_fire", agent="scheduler", path="cron", status=201, detail=f"sch={sch['id']} tk={t['id']} to={t['to']}")
            except Exception:
                continue
        if changed:
            _save_json_private(_schedules_path(), items)
    return fired


def _oauth_path() -> Path:
    return OPS / "oauth_state.json"


def _load_oauth_unlocked() -> dict:
    raw = _load_json_safe(_oauth_path(), {})
    if not isinstance(raw, dict):
        raw = {}
    raw.setdefault("clients", {})
    raw.setdefault("codes", {})
    return raw


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(str(verifier).encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def oauth_register_client(req: dict) -> dict:
    cname = str(req.get("client_name") or "MCP Client").strip()[:80]
    r_uris = req.get("redirect_uris")
    if not isinstance(r_uris, list) or not r_uris:
        raise ValueError("redirect_uris 必须是非空数组")
    clean_uris = [str(u).strip()[:300] for u in r_uris if str(u).strip().startswith(("http://", "https://"))]
    if not clean_uris:
        raise ValueError("redirect_uris 必须包含有效的 http/https 地址")
    cid = "tmc_" + secrets.token_urlsafe(16)
    rec = {
        "client_id": cid,
        "client_name": cname,
        "redirect_uris": clean_uris,
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "created_at": _utc_now_str(),
    }
    with _OAUTH_LOCK:
        st = _load_oauth_unlocked()
        st["clients"][cid] = rec
        _save_json_private(_oauth_path(), st)
    return rec


def _verify_boss_approval(secret_in: str) -> bool:
    """Verify OAuth consent using ONLY short-lived one-time pairing codes, signed one-time releases, or TOTP (NEVER master boss key)."""
    cand = str(secret_in or "").strip()
    if not cand:
        return False
    # Explicitly reject long-lived master boss/server tokens on OAuth consent pages
    if TOKEN and _const_eq(cand, TOKEN):
        return False
    for bn in ("boss", "master"):
        bt = str(agent_tokens().get(bn) or "")
        if bt and _const_eq(cand, bt):
            return False
    # 1. One-time short-lived pairing code from pair.json (consumed immediately on match)
    cfg = pair_cfg()
    items = cfg if isinstance(cfg, list) else ([cfg] if isinstance(cfg, dict) and cfg else [])
    now_t = time.time()
    for idx, it in enumerate(items):
        if isinstance(it, dict) and str(it.get("agent") or "").lower() in ("boss", "master") and it.get("code") and now_t < float(it.get("exp") or 0):
            if _const_eq(cand, str(it["code"])):
                if isinstance(cfg, list):
                    rem = [x for j, x in enumerate(items) if j != idx]
                    _save_json_private(OPS / "pair.json", rem)
                return True
    # 2. Signed one-time owner_signed_release (scope=oauth_approve) or RFC-6238 TOTP 6-digit code
    from plugins.org_proactive.audit_closure_gates import verify_owner_signed_release
    if verify_owner_signed_release(OPS, cand, expected_scope="oauth_approve", consume=True).get("valid"):
        return True
    return len(cand) == 6 and cand.isdigit() and bool(provenance_auth.verify_owner_totp_code(OPS, cand).get("ok"))


def oauth_issue_code(
    *,
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    code_challenge_method: str,
    agent_name: str,
    department: str,
    tier: str,
    scopes: list[str],
    boss_secret: str,
) -> str:
    if not _verify_boss_approval(boss_secret):
        raise PermissionError("授权码无效或已失效（仅接受一次性老板配对码、签名放行码或 TOTP 动态码，严禁使用主钥匙）")
    if str(code_challenge_method or "S256").upper() != "S256" or len(str(code_challenge or "")) < 20:
        raise ValueError("OAuth 2.1 强制要求 PKCE S256 code_challenge")
    ag = str(agent_name or "").strip().lower()
    if not ag or not all(c.isalnum() or c in "-_" for c in ag):
        raise ValueError("员工代号只能包含中英文、数字、- 或 _")
    eff_scopes = normalize_scopes(scopes, default=DEFAULT_NEW_BOT_SCOPES)
    now_t = time.time()
    code = "tmcode_" + secrets.token_urlsafe(24)
    with _OAUTH_LOCK:
        st = _load_oauth_unlocked()
        # 清理过期授权码
        st["codes"] = {k: v for k, v in st["codes"].items() if isinstance(v, dict) and float(v.get("exp") or 0) > now_t}
        if client_id in st["clients"]:
            reg_uris = st["clients"][client_id].get("redirect_uris") or []
            if redirect_uri not in reg_uris:
                raise ValueError("redirect_uri 与注册客户端不匹配")
        elif not redirect_uri.startswith(("http://", "https://")):
            raise ValueError("无效的 redirect_uri")
        st["codes"][code] = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": code_challenge,
            "agent": ag,
            "department": str(department or "").strip()[:40],
            "tier": tier if tier in VALID_TIERS else "executor",
            "scopes": eff_scopes,
            "exp": now_t + OAUTH_CODE_TTL_SEC,
        }
        _save_json_private(_oauth_path(), st)
    return code


def oauth_exchange_token(*, code: str, code_verifier: str, redirect_uri: str = "", client_id: str = "") -> dict:
    c_in = str(code or "").strip()
    v_in = str(code_verifier or "").strip()
    if not c_in or not v_in:
        raise ValueError("缺少 code 或 code_verifier")
    now_t = time.time()
    with _OAUTH_LOCK:
        st = _load_oauth_unlocked()
        rec = st["codes"].pop(c_in, None)
        _save_json_private(_oauth_path(), st)
    if not isinstance(rec, dict) or float(rec.get("exp") or 0) <= now_t:
        raise ValueError("授权码无效或已过期")
    if client_id and rec.get("client_id") and client_id != rec.get("client_id"):
        raise ValueError("client_id 不匹配")
    if redirect_uri and rec.get("redirect_uri") and redirect_uri != rec.get("redirect_uri"):
        raise ValueError("redirect_uri 不匹配")
    if not _const_eq(_pkce_s256(v_in), str(rec.get("code_challenge") or "")):
        raise PermissionError("PKCE code_verifier 校验失败")

    ag = str(rec["agent"])
    toks = agent_tokens()
    if ag not in toks:
        toks[ag] = _make_member_token(ag)
        _save_json_private(OPS / "agent_tokens.json", toks)
    meta = member_meta()
    prev = meta.get(ag) if isinstance(meta.get(ag), dict) else {}
    meta[ag] = {
        "role": prev.get("role") or "OAuth 2.1 接入员工",
        "tier": rec.get("tier") or prev.get("tier") or "executor",
        "department": rec.get("department") or prev.get("department") or "",
        "dept_peer_read": bool(prev.get("dept_peer_read", False)),
        "connected_departments": prev.get("connected_departments", []),
        "connected_bots": prev.get("connected_bots", []),
        "expected_checkin_hours": int(prev.get("expected_checkin_hours", 24)),
        "device_type": "mcp_remote",
        "scopes": rec.get("scopes") or DEFAULT_NEW_BOT_SCOPES,
        "created_at": prev.get("created_at") or _utc_now_str(),
        "updated_at": _utc_now_str(),
    }
    _save_member_meta(meta)
    return {
        "access_token": toks[ag],
        "token_type": "Bearer",
        "scope": " ".join(meta[ag]["scopes"]),
        "agent": ag,
    }


from apps.gateway.oauth_consent_html import OAUTH_CONSENT_PAGE  # noqa: E402


def _tickets_path() -> Path:
    return OPS / "tickets.json"


_TICKETS_MEM_CACHE: dict[str, tuple[int, int, list[dict]]] = {}


def _load_tickets_unlocked() -> list[dict]:
    p = _tickets_path()
    key = str(p)
    try:
        st = p.stat()
        sig = (st.st_mtime_ns, st.st_size)
        hit = _TICKETS_MEM_CACHE.get(key)
        if hit is not None and hit[0] == sig[0] and hit[1] == sig[1]:
            return [dict(x) for x in hit[2]]
    except OSError:
        sig = None
    raw = _load_json_safe(p, [])
    items = [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
    if sig is not None:
        _TICKETS_MEM_CACHE[key] = (sig[0], sig[1], [dict(x) for x in items])
    return items


_PUBLIC_DEPTS = {"公共任务区", "公共区", "public", "public_board"}


_PUBLIC_CLAIM_STALE_MINUTES = 120

def _classify_ticket_risk(t: dict) -> tuple[str, bool]:
    """区分 L1 常规只读/归档任务与 L2 需主人拍板事项（委托 plugins/org_proactive/ticket_governance_guard）。"""
    from plugins.org_proactive.ticket_governance_guard import classify_ticket_risk
    to_v = str(t.get("to") or "").strip().lower()
    creator_low = str(t.get("created_by") or "").strip().lower()
    trusted = workspace_fs.is_owner_agent(OPS, creator_low) or workspace_fs.is_coordinator_agent(OPS, creator_low)
    return classify_ticket_risk(t, is_owner_target=(to_v in workspace_fs.OWNER_ROLES), is_trusted_creator=trusted)


def _attach_execution_directive(t: dict) -> dict:
    """为工单附加中性、客观的风险分级、来源可信四档溯源与流转元数据（全状态保留 risk_tier、standing_approval 与 origin_trust）。"""
    out = dict(t)
    st = str(out.get("state") or "").strip().lower()
    if st in ("done", "superseded"):
        out.setdefault("risk_tier", "L1_read_and_archive")
        out.setdefault("standing_approval", True)
        out.setdefault("origin_trust", {"origin_type": "archived_terminal"})
        out["workflow_hint"] = "completed" if st == "done" else "superseded"
        return out
    tier, standing = _classify_ticket_risk(out)
    out["risk_tier"] = tier
    out["standing_approval"] = standing
    tref_u = str(out.get("ticket_ref") or "").strip().upper()
    out["is_persistent_duty"] = bool(
        any(tref_u.startswith(p) for p in ("#SITE-OWN", "#PMO-", "#LONG-TERM"))
        or "长期" in str(out.get("title") or "")
    )
    if not isinstance(out.get("origin_trust"), dict):
        raw_blob = f"{out.get('title') or ''} {out.get('status_text') or ''} {out.get('goal') or ''}"
        out["origin_trust"] = provenance_auth.evaluate_origin_trust(OPS, actor=str(out.get("created_by") or "api"), raw_text=raw_blob, owner_stamp=out.get("owner_stamp") if isinstance(out.get("owner_stamp"), dict) else None)
    from plugins.org_proactive.ticket_governance_guard import enforce_origin_trust_directive, is_pure_l1_audit_read_ticket
    pure_l1 = is_pure_l1_audit_read_ticket(out, is_owner_target=(str(out.get("to") or "").strip().lower() in workspace_fs.OWNER_ROLES))
    tier, standing, _ = enforce_origin_trust_directive(out["origin_trust"], tier, standing, owner_released=bool(out.get("owner_released")), allow_pure_l1_audit=pure_l1)
    out["risk_tier"], out["standing_approval"] = tier, standing
    if st in ("open", "in_progress", "needs_boss"):
        out["workflow_hint"] = (
            "standard_read_archive_review"
            if standing
            else "awaiting_owner_decision"
        )
    elif st == "review":
        out["workflow_hint"] = "awaiting_review"
    elif st == "done":
        out["workflow_hint"] = "completed"
    elif st == "superseded":
        out["workflow_hint"] = "superseded"
    return out


def _parse_ticket_ts(ts_str: str) -> float | None:
    s = str(ts_str or "").strip()
    if not s:
        return None
    head = s[:19].replace("T", " ")
    try:
        d = datetime.datetime.strptime(head, "%Y-%m-%d %H:%M:%S")
        tz = datetime.timezone.utc if s.endswith("Z") else datetime.timezone(datetime.timedelta(hours=8))
        return d.replace(tzinfo=tz).timestamp()
    except ValueError:
        return None


def _release_stale_public_claims_unlocked(items: list[dict], *, stale_minutes: int = _PUBLIC_CLAIM_STALE_MINUTES) -> list[dict]:
    """自动释放超时占坑且零进展的公共池工单；对已有交付证据/已完成结果的工单自动转入待核验或保留原领办人防重复执行。"""
    now_ts = time.time()
    now_s = _utc_now_str()
    released: list[dict] = []
    changed = False
    for it in items:
        if not isinstance(it, dict):
            continue
        if str(it.get("state") or "").strip().lower() != "in_progress":
            continue
        if it.get("originally_public") is False:
            continue
        if not _is_public_ticket(it):
            continue
        if str(it.get("doc_session_id") or "").strip():
            continue
        to_v = str(it.get("to") or "").strip()
        if not to_v or to_v.lower() in ("all", "全体", "public", *workspace_fs.OWNER_ROLES) or workspace_fs.is_coordinator_agent(OPS, to_v):
            continue
        ref_ts = _parse_ticket_ts(str(it.get("updated_at") or it.get("claimed_at") or ""))
        if ref_ts is None:
            continue
        age_min = (now_ts - ref_ts) / 60.0
        if age_min < max(15, int(stale_minutes)):
            continue
        prev_owner = to_v
        ev_s = str(it.get("evidence") or "").strip()
        res_s = str(it.get("result") or "").strip()
        if ev_s or res_s:
            # 已有实质推进记录：若出现收尾/全量完成信号则自动转入 review 待核验；否则保留原执行人避免被重复领取重筛
            done_cues = ("收尾", "已完成", "全部完成", "100/100", "筛满", "已归档", "已交付")
            if any(k in res_s for k in done_cues) and (ev_s or len(res_s) >= 12):
                it["state"] = "review"
                it["updated_at"] = now_s
                it["updated_by"] = "system_watchdog"
                note = f"执行人 {prev_owner} 已填写完成结果与证据但超时未切状态，自动转入 review 待核验（防重复执行）"
                hist = it.get("history") if isinstance(it.get("history"), list) else []
                hist.append({"ts": now_s, "by": "system_watchdog", "state": "review", "note": note})
                it["history"] = hist[-20:]
                changed = True
            continue
        it["state"] = "open"
        it["to"] = "all"
        it["claimed_at"] = ""
        it["updated_at"] = now_s
        it["updated_by"] = "system_watchdog"
        note = f"原认领人 {prev_owner} 超时 {int(age_min)} 分钟未推进，已自动释放回公共池供其他伙伴接力"
        hist = it.get("history") if isinstance(it.get("history"), list) else []
        hist.append({"ts": now_s, "by": "system_watchdog", "state": "open", "note": note})
        it["history"] = hist[-20:]
        released.append({"id": it.get("id"), "prev_owner": prev_owner, "age_min": int(age_min), "title": it.get("title", "")})
        changed = True
    if changed:
        _save_json_private(_tickets_path(), items)
    return released


def _is_public_ticket(t: dict) -> bool:
    """判定是否为全队可见的公共任务区工单（严格排除定向工单与仅标题提及公共二字的测试单）。"""
    dept = str(t.get("department") or "").strip().lower()
    to_v = str(t.get("to") or "").strip().lower()
    ref_v = str(t.get("ticket_ref") or "").strip().upper()
    return (
        to_v in ("all", "全体", "public")
        or dept in _PUBLIC_DEPTS
        or "#PUBLIC" in ref_v
    )


def _is_public_claimable_ticket(t: dict) -> bool:
    """严格判定可被任意空闲伙伴抢领的公共单：兼容 to 或 assignee 为 all/全体/public 且 state=open。"""
    to_v = str(t.get("to") or t.get("assignee") or "").strip().lower()
    st_v = str(t.get("state") or "").strip().lower()
    return to_v in ("all", "全体", "public") and st_v == "open"


def list_tickets(
    *,
    to: str = "",
    state: str = "",
    ticket_ref: str = "",
    limit: int = 50,
    viewer: str = "",
    exact_to: bool | None = None,
    _preloaded_items: list[dict] | None = None,
) -> list[dict]:
    try:
        lim_raw = int(limit) if limit is not None else 50
    except (TypeError, ValueError) as exc:
        raise ValueError(f"limit 必须是正整数，收到：{limit!r}") from exc
    if lim_raw < 1 or lim_raw > 200:
        raise ValueError(f"limit 超出范围（1~200），收到：{lim_raw}")
    lim = lim_raw
    to_f = str(to or "").strip().lower()
    st_f = str(state or "").strip().lower()
    ref_f = str(ticket_ref or "").strip().lower()
    if st_f and st_f not in VALID_TICKET_STATES:
        raise ValueError(f"非法 state：{state!r}，必须是 {VALID_TICKET_STATES} 之一")
    v_f = str(viewer or "").strip().lower()
    is_boss_viewer = (not v_f) or workspace_fs.is_owner_agent(OPS, v_f)
    allowed_ws = None if is_boss_viewer else get_visible_workspaces(v_f)
    if _preloaded_items is not None:
        items = _preloaded_items
        _released = []
    else:
        with _TICKET_LOCK:
            items = _load_tickets_unlocked()
            _released = _release_stale_public_claims_unlocked(items)
    if _released:
        coord_dest = workspace_fs.resolve_coordinator_recipient(OPS, fallback="boss")
        for rel in _released:
            try:
                agent_bus.send_bus_event(
                    OPS,
                    sender="system",
                    to=[coord_dest],
                    intent="notify",
                    topic=f"占坑超时已释放 {rel['id']}",
                    message=f"公共单 {rel['id']}（{rel['title'][:40]}）原由 {rel['prev_owner']} 认领超 {rel['age_min']} 分钟未交卷，已自动释放回公共池。",
                    known_members=list(agent_tokens().keys()),
                )
            except Exception:
                pass
    out: list[dict] = []
    for t in reversed(items):
        t_to = str(t.get("to") or "").strip().lower()
        t_by = str(t.get("created_by") or "").strip().lower()
        t_rev = str(t.get("reviewer") or "").strip().lower()
        is_pub = _is_public_ticket(t)
        # 最小权限 + 部门/定向连线可见 + 全仓只读视野(allowed_ws is None) + 公共任务区全队可见
        if not is_boss_viewer:
            peer_visible = (allowed_ws is None) or (t_to in allowed_ws)
            if (not is_pub) and t_to not in (v_f, "all", "全体") and t_by != v_f and t_rev != v_f and not peer_visible:
                continue
        if to_f:
            strict_match = (to_f not in ("all", "全体", "public")) if exact_to is None else bool(exact_to)
            if strict_match:
                if t_to != to_f:
                    continue
            elif t_to not in (to_f, "all", "全体"):
                continue
        if st_f and str(t.get("state") or "").strip().lower() != st_f:
            continue
        if ref_f and ref_f not in str(t.get("ticket_ref") or "").strip().lower():
            continue
        t_view = t if is_boss_viewer else org_ecology.mask_ticket_for_blind_seal(_attach_execution_directive(t), items, v_f, OPS)
        out.append(t_view)
        if len(out) >= lim:
            break
    return out


_RSI_DAILY_GAP_CAP = 2


def _norm_tk_title(title: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(title or "")).lower()[:28]


def _count_today_self_gap_tickets(items: list[dict], creator_low: str) -> int:
    today_s = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
    cnt = 0
    for it in items:
        if not isinstance(it, dict):
            continue
        if str(it.get("created_by") or "").strip().lower() != creator_low:
            continue
        ref = str(it.get("ticket_ref") or "").upper()
        to_v = str(it.get("to") or "").strip().lower()
        if ("#RSI-GAP" in ref or to_v in ("all", "全体", "public")) and str(it.get("created_at") or "").startswith(today_s):
            cnt += 1
    return cnt


def _normalize_ticket_recipient(to_raw: str) -> str:
    """将精确代号、coordinator 角色别名或唯一前缀工号归一化为 agent_tokens.json 中的规范代号（防止子单漏收）。"""
    cand = str(to_raw or "").strip()[:40]
    low = cand.lower()
    if not low or low in ("all", "全体", "public", *workspace_fs.OWNER_ROLES):
        return cand
    if low == "coordinator":
        return workspace_fs.resolve_coordinator_recipient(OPS, fallback="boss")
    toks = agent_tokens()
    if not toks:
        return cand
    low_map = {str(k).strip().lower(): str(k).strip() for k in toks.keys() if str(k).strip()}
    if low in low_map:
        return low_map[low]
    sep_matches = [v for k, v in low_map.items() if k.startswith(low + "-") or k.startswith(low + "_")]
    if len(sep_matches) == 1:
        return sep_matches[0]
    pref_matches = [v for k, v in low_map.items() if k.startswith(low)]
    if len(pref_matches) == 1:
        return pref_matches[0]
    return cand


def _auto_validate_pr_hook(creator: str, ref_c: str, title_c: str, status_c: str, goal_c: str) -> dict | None:
    """当成员提交 #PR-* 工单时，自动定位其子仓 pr/<project>/<pr_name>/ 并执行 PR 安全门禁与基线校验。"""
    if not ref_c.upper().startswith("#PR-"):
        return None
    pr_root = WORKSPACES / creator.lower() / "pr"
    if not pr_root.exists():
        return None
    blob = f"{title_c} {status_c} {goal_c}"
    candidates: list[tuple[float, str, str]] = []
    for pdir in pr_root.iterdir():
        if not pdir.is_dir() or pdir.name.startswith("."):
            continue
        for sub in pdir.iterdir():
            if not sub.is_dir() or sub.name.startswith("."):
                continue
            mt = sub.stat().st_mtime
            bonus = 1e9 if (pdir.name in blob and sub.name in blob) else (5e8 if pdir.name in blob else 0.0)
            candidates.append((mt + bonus, pdir.name, sub.name))
    if not candidates:
        return None
    candidates.sort(key=lambda x: -x[0])
    _, proj, pr_name = candidates[0]
    try:
        res = pr_pipeline.validate_pr_submission(WORKSPACES, bot=creator, project_name=proj, pr_name=pr_name)
        return {
            "ok": bool(res.get("ok")),
            "project": proj,
            "pr_name": pr_name,
            "changed_files": res.get("changed_files") or [],
            "issue_count": int(res.get("issue_count") or 0),
            "issues": (res.get("issues") or [])[:8],
            "base_commit": res.get("base_commit") or "",
        }
    except Exception as exc:
        return {"ok": False, "project": proj, "pr_name": pr_name, "error": str(exc)}


def create_ticket(
    *,
    created_by: str,
    to: str,
    title: str,
    status_text: str = "",
    goal: str,
    acceptance: str,
    ticket_ref: str = "",
    priority: str = "normal",
    reviewer: str = "",
    department: str = "",
    initial_state: str = "open",
    playbook: str = "",
    slices: list | None = None,
    pipeline_stages: list[dict] | None = None,
    lead_agent: str = "",
    collab_group: str = "",
    blind_until_submit: bool | None = None,
    required_capability: str = "",
) -> dict:
    creator_low = str(created_by or "api").strip().lower()[:32]
    to_c = _normalize_ticket_recipient(to)
    to_low = to_c.lower()
    is_public_gap = to_low in ("all", "全体", "public")
    # RSI 自治防死循环：
    # - 允许全员向协调席（coordinator）提需求/Bug 单、向主人提反馈、自建待办，以及在发现项目缺口时向公共池(to='all')建 #RSI-GAP 补漏单；
    # - 禁止普通执行岗之间直接点对点互派私人单（防互派死循环）。
    creator_prof = get_agent_profile(creator_low)
    ref_raw_u = str(ticket_ref or "").strip().upper()
    is_coord_target = workspace_fs.is_coordinator_agent(OPS, to_low) or str(to or "").strip().lower() == "coordinator"
    is_priv_creator = workspace_fs.is_owner_agent(OPS, creator_low) or workspace_fs.is_coordinator_agent(OPS, creator_low)
    if (
        not creator_prof["is_legacy"]
        and creator_prof["tier"] == "executor"
        and not is_coord_target
        and not ref_raw_u.startswith("#PR-")
        and to_low not in (*workspace_fs.OWNER_ROLES, creator_low, "all", "全体", "public")
    ):
        raise PermissionError("普通执行岗可向协调席(coordinator)提需求/Bug、提交 #PR-MERGE 代码单、向主人反馈、自建待办或向公共池(to='all')提 #RSI-GAP 补漏单，不可直接点名向其他队友派单（防协作死循环）")

    raw_origin_blob = f"{title or ''} {status_text or ''} {goal or ''} {acceptance or ''}"
    origin_meta = provenance_auth.evaluate_origin_trust(
        OPS,
        actor=str(created_by or "api"),
        raw_text=raw_origin_blob,
    )
    title_c, m1 = _sanitize_for_storage(str(title or "").strip()[:160])
    status_c, m2 = _sanitize_for_storage(_clip_ellipsis(status_text, 2400))
    goal_c, m3 = _sanitize_for_storage(str(goal or "").strip()[:2400])
    acc_c, m4 = _sanitize_for_storage(str(acceptance or "").strip()[:2000])
    linted = ticket_safety_linter.lint_ticket_payload(title=title_c, status_text=status_c, goal=goal_c, acceptance=acc_c)
    from plugins.org_proactive.governance_gates import lint_ticket_safety_copy, normalize_bug_ticket_ref
    linted2 = lint_ticket_safety_copy(title=linted["title"], status_text=linted["status_text"], goal=linted["goal"], acceptance=linted["acceptance"])
    title_c, status_c, goal_c, acc_c = linted2["title"], linted2["status_text"], linted2["goal"], linted2["acceptance"]
    ref_c = normalize_bug_ticket_ref(title_c, str(ticket_ref or "").strip()[:40])
    if is_public_gap and not is_priv_creator and not ref_c:
        ref_c = "#RSI-GAP"
    prio = str(priority or "normal").strip().lower()
    if prio not in VALID_PRIORITIES:
        prio = "normal"
    rev_c = _normalize_ticket_recipient(reviewer)[:32] if str(reviewer or "").strip() else ""
    dept_c = str(department or "").strip()[:40]
    if is_public_gap and not dept_c:
        dept_c = "公共任务区"
    elif not dept_c and to_low not in ("all", "全体", *workspace_fs.OWNER_ROLES):
        dept_c = get_agent_profile(to_low).get("department", "")
    st_init = str(initial_state or "open").strip().lower()
    if st_init not in VALID_TICKET_STATES:
        st_init = "open"
    from plugins.org_proactive.ticket_governance_guard import enforce_initial_ticket_state, is_pure_l1_audit_read_ticket
    pure_l1_init = is_pure_l1_audit_read_ticket({"title": title_c, "goal": goal_c, "origin_trust": origin_meta}, is_owner_target=(to_c.lower() in workspace_fs.OWNER_ROLES))
    st_init, _ = enforce_initial_ticket_state(origin_meta, st_init, allow_pure_l1_audit=pure_l1_init)
    if not to_c or not title_c or not goal_c or not acc_c:
        raise ValueError("to / title / goal / acceptance 均为必填项")

    pr_val = _auto_validate_pr_hook(str(created_by or ""), ref_c, title_c, status_c, goal_c)
    if pr_val and pr_val.get("ok") and not rev_c:
        # 自动从在岗 reviewer 池指派一名异人初审员（优先选择具备 ticket_verifier/qa_verifier 能力且在线轮询的席位），挂接 on_pr_submitted 事件驱动
        all_m = member_meta()
        scored_revs: list[tuple[int, str]] = []
        for ag_k, m_ent in sorted(all_m.items()):
            if not isinstance(m_ent, dict):
                continue
            if str(m_ent.get("tier") or "").lower() != "reviewer":
                continue
            if ag_k in (creator_low, to_low, *workspace_fs.OWNER_ROLES):
                continue
            caps = {str(c).strip().lower() for c in (m_ent.get("capabilities") or []) if str(c).strip()}
            is_on_demand = str(m_ent.get("schedule_mode") or "").strip().lower() == "on_demand"
            has_ver_cap = "ticket_verifier" in caps or "qa_verifier" in caps
            rank = (2 if is_on_demand else 0) + (0 if has_ver_cap else 1)
            scored_revs.append((rank, ag_k))
        if scored_revs:
            scored_revs.sort(key=lambda x: (x[0], x[1]))
            rev_c = _normalize_ticket_recipient(scored_revs[0][1])[:32]

    now = _utc_now_str()
    tid = "TK-" + secrets.token_hex(3).upper()
    item = {
        "id": tid,
        "to": to_c,
        "title": title_c,
        "status_text": status_c,
        "goal": goal_c,
        "acceptance": acc_c,
        "ticket_ref": ref_c,
        "priority": prio,
        "reviewer": rev_c,
        "department": dept_c,
        "state": st_init,
        "created_by": str(created_by or "api")[:32],
        "created_at": now,
        "updated_at": now,
        "claimed_at": "",
        "originally_public": bool(is_public_gap),
        "doc_session_id": "",
        "result": "",
        "evidence": "",
        "history": [{"ts": now, "by": str(created_by or "api")[:32], "state": st_init, "note": "创建工单"}],
        "masked_secrets": bool(m1 or m2 or m3 or m4),
        "safety_rewritten_terms": linted["rewritten_terms"],
        "origin_trust": origin_meta,
    }
    if pr_val is not None:
        item["pr_validation"] = pr_val
    org_ecology.attach_playbook_metadata(
        OPS,
        item,
        playbook_name=playbook,
        slices=slices,
        pipeline_stages=pipeline_stages,
        lead_agent=_normalize_ticket_recipient(lead_agent) if lead_agent else "",
        collab_group=collab_group,
        blind_until_submit=blind_until_submit,
        required_capability=required_capability,
    )
    with _TICKET_LOCK:
        items = _load_tickets_unlocked()
        if is_public_gap and not is_priv_creator:
            used_today = _count_today_self_gap_tickets(items, creator_low)
            if used_today >= _RSI_DAILY_GAP_CAP:
                raise PermissionError(f"防互刷死循环护栏：每人每日最多自发向公共池新建 {_RSI_DAILY_GAP_CAP} 条 #RSI-GAP 补漏单（今日已建 {used_today} 条），请优先消化现有待办。")
            new_fp = _norm_tk_title(title_c)
            for ex in items:
                if str(ex.get("state") or "") in ("open", "in_progress", "review") and new_fp and _norm_tk_title(str(ex.get("title") or "")) == new_fp:
                    return dict(ex)
        items.append(item)
        _save_json_private(_tickets_path(), items)

    if pr_val and pr_val.get("ok") and rev_c:
        try:
            agent_bus.send_bus_event(
                OPS,
                sender=str(created_by or "system"),
                to=[rev_c],
                intent="handoff",
                topic=f"[PR 安检通过 · 待异人初审] {tid}",
                message=f"代码变更 PR {pr_val['project']}/{pr_val['pr_name']} 已自动通过安全门禁（{len(pr_val['changed_files'])} 文件），请协助初审工单 {tid}。",
                thread_id=f"tk_{tid.lower()}",
                known_members=list(agent_tokens().keys()),
            )
        except Exception:
            pass
    if pr_val is not None:
        _fire_collab_event_hooks("on_pr_submitted", summary=f"{tid} {title_c}", source_ticket_id=tid)
    return item


def update_ticket(
    *,
    ticket_id: str,
    updated_by: str,
    state: str | None = None,
    result: str | None = None,
    evidence: str | None = None,
    doc_session_id: str | None = None,
) -> dict:
    tid = str(ticket_id or "").strip()
    if not tid:
        raise ValueError("id 不能为空")
    masked = False
    updater = str(updated_by or "api").strip()[:32]
    upd_low = updater.lower()
    pipeline_wake_target = ""
    pipeline_wake_msg = ""
    fan_in_wake_target = ""
    fan_in_wake_msg = ""
    is_admin_closer = (
        workspace_fs.is_owner_agent(OPS, upd_low)
        or workspace_fs.is_coordinator_agent(OPS, upd_low)
        or upd_low in {"cloud_reviewer", "cloud_llm_reviewer"}
    )
    with _TICKET_LOCK:
        items = _load_tickets_unlocked()
        target = None
        for it in items:
            if str(it.get("id")) == tid:
                target = it
                break
        if target is None:
            raise LookupError("工单不存在")
        now = _utc_now_str()
        hist_note_parts: list[str] = []

        # 先处理 result / evidence / doc_session_id，以便工序链交棒与并行汇聚快照能读到本棒最新交付物
        if result is not None:
            res_c, m1 = _sanitize_for_storage(str(result).strip()[:800])
            target["result"] = res_c
            masked = masked or m1
            if res_c:
                hist_note_parts.append(res_c[:100])
        if evidence is not None:
            ev_c, m2 = _sanitize_for_storage(str(evidence).strip()[:800])
            target["evidence"] = ev_c
            masked = masked or m2
        if doc_session_id is not None and str(doc_session_id).strip():
            dsid = str(doc_session_id).strip()[:80]
            if DB.exists():
                con_chk = archive_store.connect_ro_safe(DB)
                try:
                    exists = con_chk.execute("select 1 from sessions where session_id = ? limit 1", (dsid,)).fetchone()
                finally:
                    con_chk.close()
                if not exists:
                    raise ValueError(f"doc_session_id 不存在：{dsid}（请先调用 archive_write_document 归档后再绑定真实 session_id）")
            target["doc_session_id"] = dsid

        if state is not None and str(state).strip():
            st_val = str(state).strip().lower()
            if st_val not in VALID_TICKET_STATES:
                raise ValueError(f"state 必须是 {VALID_TICKET_STATES}")
            rev_low = str(target.get("reviewer") or "").strip().lower()
            to_low = str(target.get("to") or "").strip().lower()
            orig_st = str(target.get("state") or "").strip().lower()
            if orig_st == "superseded" and st_val != "superseded" and not is_admin_closer:
                raise PermissionError("该工单已被新版本替代（superseded），无需继续认领或提交")
            # [R-036]: 服务端拦截越权关单（主人 L2 单 / 协调席缺陷与 PR 合入单 / 验收官自审自关 / 非验收官关他人单）
            if st_val in ("done", "superseded") and not is_admin_closer:
                if to_low in workspace_fs.OWNER_ROLES or orig_st == "needs_boss" or _classify_ticket_risk(target)[0] == "L2_owner_decision":
                    raise PermissionError("严禁越权关闭主人拍板单（L2 / needs_boss），请整理清单呈报主人决定")
                tref_is_pr = str(target.get("ticket_ref") or "").strip().upper().startswith("#PR-")
                is_designated_peer_rev = bool(rev_low and upd_low == rev_low and upd_low != to_low and not tref_is_pr)
                to_meta = workspace_fs.load_merged_member_meta(OPS).get(to_low) or {}
                to_is_local_coord = to_low == "coordinator" or (
                    workspace_fs.is_coordinator_agent(OPS, to_low)
                    and (
                        str(to_meta.get("device_type") or "").strip().lower() == "local_pc"
                        or str(to_meta.get("schedule_mode") or "").strip().lower() == "on_demand"
                    )
                )
                if tref_is_pr or (to_is_local_coord and not is_designated_peer_rev):
                    raise PermissionError("系统研发缺陷单与 #PR-MERGE 代码合入单仅可由协调席（coordinator）或主人核验关闭")
                if is_designated_peer_rev and st_val == "done":
                    if not (str(target.get("result") or "").strip() or str(target.get("evidence") or "").strip() or str(target.get("doc_session_id") or "").strip()):
                        raise ValueError("独立审核官验收关单必须附带非空复核结论或证据（[R-036]）")
                upd_prof = get_agent_profile(upd_low)
                is_reviewer = str(upd_prof.get("tier") or "").strip().lower() == "reviewer"
                if upd_low == to_low:
                    if is_reviewer or rev_low:
                        if st_val == "superseded":
                            raise PermissionError("本人不可自关本人名下工单，请交互审验收人核验处理")
                        st_val = "review"
                        hist_note_parts.append("本人不可自审自关，已自动转入 review 待互审验收人核验")
                elif to_low not in ("all", "全体", "public", ""):
                    if not (is_reviewer or (rev_low and upd_low == rev_low)):
                        raise PermissionError("仅验收官（reviewer）或指定验收人可核实关闭他人提交的工单")
            # 设有下一棒验收人时，执行人交卷选 done 自动转入 review 待验收人核验
            if st_val == "done" and rev_low and not (is_admin_closer or upd_low == rev_low):
                upd_prof2 = get_agent_profile(upd_low)
                if str(upd_prof2.get("tier") or "").strip().lower() != "reviewer" or upd_low == to_low:
                    st_val = "review"
                    hist_note_parts.append(f"已提交成果，自动流转验收人 {target.get('reviewer')} 核验")

            # 五维协作原语 1：上下游工序链（pipeline_chain）自动交棒
            collab_obj = target.get("collab") if isinstance(target.get("collab"), dict) else None
            if (
                collab_obj
                and collab_obj.get("handoff") == "pipeline_chain"
                and isinstance(collab_obj.get("pipeline_stages"), list)
                and st_val in ("review", "done")
                and (upd_low == to_low or not to_low or to_low in ("all", "全体", "public"))
            ):
                stages_list = collab_obj["pipeline_stages"]
                cur_idx = int(collab_obj.get("current_stage_index") or 0)
                if 0 <= cur_idx < len(stages_list):
                    stages_list[cur_idx]["state"] = "done"
                    stages_list[cur_idx]["result"] = str(target.get("result") or "")[:300]
                    stages_list[cur_idx]["doc_session_id"] = str(target.get("doc_session_id") or "")
                    stages_list[cur_idx]["completed_at"] = now
                    if cur_idx + 1 < len(stages_list):
                        nxt_idx = cur_idx + 1
                        nxt_stage = stages_list[nxt_idx]
                        nxt_stage["state"] = "active"
                        collab_obj["current_stage_index"] = nxt_idx
                        nxt_to = _normalize_ticket_recipient(str(nxt_stage.get("to") or "all")) or "all"
                        target["to"] = nxt_to
                        target["claimed_at"] = ""
                        st_val = "open"
                        step_note = f"工序 #{cur_idx + 1}({stages_list[cur_idx].get('stage')}) 完成，自动交棒工序 #{nxt_idx + 1}({nxt_stage.get('stage')}) -> {nxt_to}"
                        hist_note_parts.append(step_note)
                        if nxt_to.lower() not in ("all", "全体", "public"):
                            pipeline_wake_target = nxt_to
                            pipeline_wake_msg = f"工单 {tid}（{target.get('title','')}）已完成上一棒「{stages_list[cur_idx].get('stage')}」（交付：{str(target.get('result') or '')[:140]}），现自动流转至您负责下一棒「{nxt_stage.get('stage')}」。"

            if st_val == "in_progress" and not target.get("claimed_at"):
                target["claimed_at"] = now
            # 公共任务认领：若原工单面向 all/public 且尚无人认领，认领人将其置为 in_progress 时自动锁定归属防撞单
            if st_val == "in_progress" and str(target.get("to") or "").strip().lower() in ("all", "全体", "public") and not workspace_fs.is_owner_agent(OPS, upd_low):
                target["to"] = updater
                hist_note_parts.append(f"{updater} 主动认领公共任务")
            if st_val == "review":
                from plugins.org_proactive.governance_gates import select_balanced_peer_reviewer, validate_review_evidence
                validate_review_evidence(target, is_admin=is_admin_closer)
                if not str(target.get("reviewer") or "").strip():
                    auto_rev = select_balanced_peer_reviewer(OPS, str(target.get("to") or ""), items)
                    if auto_rev:
                        target["reviewer"] = auto_rev
                        hist_note_parts.append(f"自动均衡分派验收人 {auto_rev}")
            from plugins.org_proactive.ticket_governance_guard import apply_owner_release_transition
            if apply_owner_release_transition(target, new_state=st_val, actor_is_owner=workspace_fs.is_owner_agent(OPS, upd_low), now_str=now):
                hist_note_parts.append("主人已正式放行：explicit_risk_tier=L1_read_and_archive, standing_approval=true")
            target["state"] = st_val

            # 五维协作原语 2：并行会审/比稿同题组（fan_in_reduce + group_id）全员交齐自动唤醒汇总牵头人
            if (
                collab_obj
                and collab_obj.get("handoff") == "fan_in_reduce"
                and collab_obj.get("group_id")
                and st_val in ("review", "done")
            ):
                grp_id = str(collab_obj["group_id"])
                grp_tks = [
                    x for x in items
                    if isinstance(x, dict)
                    and isinstance(x.get("collab"), dict)
                    and str(x["collab"].get("group_id") or "") == grp_id
                ]
                if grp_tks and all(str(x.get("state") or "") in ("review", "done") for x in grp_tks):
                    already_notified = any(bool(x["collab"].get("fan_in_notified")) for x in grp_tks)
                    if not already_notified:
                        for x in grp_tks:
                            x["collab"]["fan_in_notified"] = True
                        lead_raw = str(collab_obj.get("lead_agent") or target.get("created_by") or "coordinator")
                        lead_resolved = _normalize_ticket_recipient(lead_raw)
                        digest_lines = [
                            f"- {x.get('id')} ({x.get('to')}): {str(x.get('result') or '')[:140]}"
                            + (f" [doc:{x.get('doc_session_id')}]" if x.get("doc_session_id") else "")
                            for x in grp_tks
                        ]
                        fan_in_wake_target = lead_resolved
                        fan_in_wake_msg = f"协作组 {grp_id} 全部 {len(grp_tks)} 份独立结论已交齐（盲封已自动解锁），请汇总收口（如存在不可调和分歧可调 org_manage_collab(action='resolve_council', outcome='conflict_escalate') 呈报主人）：\n" + "\n".join(digest_lines)

        target["updated_at"] = now
        target["updated_by"] = updater
        hist = target.get("history") if isinstance(target.get("history"), list) else []
        hist.append(
            {
                "ts": now,
                "by": updater,
                "state": str(target.get("state") or ""),
                "note": " · ".join(hist_note_parts)[:180] or f"状态更新为 {target.get('state')}",
            }
        )
        target["history"] = hist[-20:]
        if masked:
            target["masked_secrets"] = True
        _save_json_private(_tickets_path(), items)
        res_out = dict(target)

    if pipeline_wake_target:
        try:
            agent_bus.send_bus_event(
                OPS,
                sender=updater,
                to=[pipeline_wake_target],
                intent="handoff",
                topic=f"[工序链自动交棒] {tid}",
                message=pipeline_wake_msg,
                thread_id=f"tk_{tid.lower()}",
                known_members=list(agent_tokens().keys()),
            )
        except Exception:
            pass
    if fan_in_wake_target:
        try:
            agent_bus.send_bus_event(
                OPS,
                sender="system",
                to=[fan_in_wake_target],
                intent="handoff",
                topic=f"[会审/比稿全员交齐 · 自动汇聚] {tid}",
                message=fan_in_wake_msg[:2200],
                thread_id=f"tk_{tid.lower()}",
                known_members=list(agent_tokens().keys()),
            )
        except Exception:
            pass
    # 工单交卷 review、结单 done 或已替代 superseded 后，自动回执关联的 pending_triggers
    if str(res_out.get("state") or "") in ("review", "done", "superseded"):
        for ack_ag in {updater, str(res_out.get("to") or "").strip()}:
            if ack_ag and ack_ag.lower() not in ("all", "全体", "public"):
                try:
                    agent_bus.auto_ack_ticket_triggers(OPS, agent=ack_ag, ticket_id=tid, note=f"工单 {tid} 进入 {res_out.get('state')} 自动回执")
                except Exception:
                    pass
    # 实时把工单进度/交付回执镜像到团队群
    try:
        st_now = str(res_out.get("state") or "")
        res_txt = str(res_out.get("result") or "").strip()
        doc_sid = str(res_out.get("doc_session_id") or "").strip()
        if st_now in ("in_progress", "review", "done", "blocked") or res_txt:
            st_cn = {"in_progress": "进行中", "review": "待验收", "done": "已完成", "blocked": "阻塞"}.get(st_now, st_now)
            lines = [f"[工单回执 {res_out.get('id')}] 状态→{st_cn} · {res_out.get('title', '')}"]
            if res_txt:
                lines.append(f"回执：{res_txt[:240]}")
            if doc_sid:
                lines.append(f"交付原文：{doc_sid}")
            relay_post(updater, "\n".join(lines), trigger_bus=False)
    except Exception:
        pass
    return _attach_execution_directive(res_out) if not workspace_fs.is_owner_agent(OPS, upd_low) else res_out


def stats() -> dict:
    tool_names = [t["name"] for t in TOOLS]
    if not DB.exists():
        return {"messages": 0, "sessions": 0, "platforms": {}, "server_version": SERVER_VERSION, "tool_count": len(TOOLS), "tool_names": tool_names}
    toks_low = {str(k).strip().lower(): str(k).strip() for k in agent_tokens().keys()}
    con = archive_store.connect_ro_safe(DB)
    con.row_factory = sqlite3.Row
    try:
        n = con.execute(
            "select count(*) c from messages m left join sessions s on s.session_id=m.session_id "
            "where coalesce(s.source_bucket,'') not in ('relay','ticket','trash')"
        ).fetchone()["c"]
        s = con.execute(
            "select count(*) c from sessions where coalesce(source_bucket,'') not in ('relay','ticket','trash')"
        ).fetchone()["c"]
        plats: dict[str, int] = {}
        for r in con.execute(
            "select source_platform, count(*) c from sessions "
            "where coalesce(source_bucket,'') not in ('relay','ticket','trash') group by source_platform"
        ):
            raw_p = str(r["source_platform"] or "unknown").strip()
            canon = toks_low.get(raw_p.lower(), raw_p)
            plats[canon] = plats.get(canon, 0) + int(r["c"] or 0)
    finally:
        con.close()
    ws_sum = workspace_fs.summarize_workspaces(WORKSPACES, OPS)
    rt = version_info.get_runtime_meta()
    return {
        "messages": n,
        "sessions": s,
        "platforms": plats,
        "workspace_files": sum(v["files"] for v in ws_sum.values()),
        "server_version": SERVER_VERSION,
        "edition": rt["edition"],
        "edition_label": rt["edition_label"],
        "sync_protocol": rt["sync_protocol"],
        "tool_count": len(TOOLS),
        "tool_names": tool_names,
    }


def _extract_search_tokens(q: str) -> list[str]:
    """将长句按中文虚词/助词边界与英数词元切分，消除跨词噪声碎片，供精确检索未命中时自动降级召回。"""
    raw = str(q or "").strip()
    if not raw:
        return []
    tokens: list[str] = []
    for m in re.findall(r"[A-Za-z0-9_#-]{2,}", raw):
        tokens.append(m)
    stop = {"必须", "进行", "需要", "可以", "关于", "一个", "这个", "那个", "如何", "怎么", "什么", "我们", "你们", "他们", "已经", "所有", "因为", "所以", "如果"}
    cjk_cleaned = re.sub(r"[的了在与和对将把及或以为并但而等呢吗吧是有要这那被让给向从到]+", " ", raw)
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}", cjk_cleaned):
        if len(seg) <= 4:
            if seg not in stop:
                tokens.append(seg)
        else:
            for i in range(0, len(seg) - 1, 2):
                cand = seg[i : i + 2]
                if len(cand) == 2 and cand not in stop:
                    tokens.append(cand)
    return list(dict.fromkeys(tokens))[:10]


def _make_match_snippet(content: str, terms: list[str], max_len: int = 500) -> str:
    """围绕首次命中位置居中截取摘要，确保调用方在 snippet 中直接看到命中原句。"""
    txt = str(content or "")
    if len(txt) <= max_len:
        return txt
    low = txt.lower()
    hit_pos = -1
    for t in terms:
        tl = str(t or "").strip().lower()
        if not tl:
            continue
        pos = low.find(tl)
        if pos != -1:
            hit_pos = pos
            break
    if hit_pos == -1 or hit_pos < (max_len - 80):
        return txt[:max_len]
    start = max(0, hit_pos - 120)
    end = min(len(txt), start + max_len)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(txt) else ""
    return prefix + txt[start:end] + suffix


def search_structured(q: str, lim: int = 10, offset: int = 0, *, viewer: str = "") -> dict:
    q_clean = str(q or "").strip()
    try:
        lim_raw = int(lim) if lim is not None else 10
        off_raw = int(offset) if offset is not None else 0
    except (TypeError, ValueError) as exc:
        raise ValueError(f"limit / offset 必须是整数，收到：limit={lim!r}, offset={offset!r}") from exc
    if lim_raw < 1 or lim_raw > 50:
        raise ValueError(f"limit 超出范围（1~50），收到：{lim_raw}")
    if off_raw < 0:
        raise ValueError(f"offset 不能为负数，收到：{off_raw}")
    lim = lim_raw
    offset = off_raw
    allowed_ws = get_visible_workspaces(viewer) if viewer else None
    scope_ws_list = sorted(allowed_ws) if allowed_ws is not None else ["*"]
    if not DB.exists() or not q_clean:
        return {
            "results": [],
            "total": 0,
            "offset": offset,
            "match_mode": "empty",
            "scope_workspaces": scope_ws_list,
            "hint": "请输入检索关键词",
        }
    if not re.search(r"[0-9A-Za-z\u4e00-\u9fff]", q_clean):
        return {
            "results": [],
            "total": 0,
            "offset": offset,
            "match_mode": "invalid_query",
            "scope_workspaces": scope_ws_list,
            "hint": "检索词不含有效文字或数字，请至少输入 1 个中文、字母或数字",
        }
    def _esc_like(s: str) -> str:
        return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    ws_sql = ""
    ws_params: list[str] = []
    if allowed_ws is not None:
        ws_list = sorted(allowed_ws)
        placeholders = ",".join(["?"] * len(ws_list))
        ws_sql = f" and lower(trim(s.source_platform)) in ({placeholders})"
        ws_params = ws_list
    con = archive_store.connect_ro_safe(DB)
    con.row_factory = sqlite3.Row
    try:
        # 1. 精确子串检索（按 session_id 去重，转义 SQL LIKE 通配符，硬排除 relay/ticket/trash）
        q_like = f"%{_esc_like(q_clean)}%"
        raw_rows = con.execute(
            "select m.session_id, s.title, s.source_platform, s.date_str, s.source_file, m.role, m.content full_content "
            "from messages m left join sessions s on s.session_id=m.session_id "
            f"where (m.content like ? escape '\\' or s.title like ? escape '\\') and coalesce(s.source_bucket,'') not in ('relay','ticket','trash'){ws_sql} "
            "order by m.id desc limit 400",
            [q_like, q_like, *ws_params],
        ).fetchall()
        viewer_low = str(viewer or "").strip().lower()
        from plugins.org_proactive.governance_gates import get_blind_sealed_session_ids
        sealed_sids = get_blind_sealed_session_ids(OPS, viewer_low) if viewer_low else set()
        deduped: list[dict] = []
        seen_sids: set[str] = set()
        for r in raw_rows:
            doc_owner = str(r["source_platform"] or "").strip().lower()
            sf = str(r["source_file"] or "")
            # private_only/_private 隔离：禁止向非归属工位且非管理员泄露私有目录文档
            if viewer_low and viewer_low not in (*workspace_fs.OWNER_ROLES, doc_owner) and workspace_fs._is_private_rel_path(sf):
                continue
            sid = str(r["session_id"])
            if sid in seen_sids or sid in sealed_sids:
                continue
            seen_sids.add(sid)
            item_d = {
                "session_id": sid,
                "title": r["title"],
                "source_platform": r["source_platform"],
                "date_str": r["date_str"],
                "source_file": r["source_file"],
                "role": r["role"],
                "snippet": _make_match_snippet(str(r["full_content"] or ""), [q_clean], 500),
            }
            deduped.append(item_d)
        if deduped:
            return {
                "results": deduped[offset : offset + lim],
                "total": len(deduped),
                "offset": offset,
                "match_mode": "exact",
                "scope_workspaces": scope_ws_list,
                "hint": "",
            }

        # 2. 长句未命中时自动拆词降级召回
        toks = _extract_search_tokens(q_clean)
        if not toks:
            return {
                "results": [],
                "total": 0,
                "offset": offset,
                "match_mode": "empty",
                "scope_workspaces": scope_ws_list,
                "hint": "未命中；建议缩短为 2-4 字核心词重试（注：团队通讯录与工单不参与记忆搜索，领单请用 archive_get_my_work）",
            }
        clauses = " OR ".join(["(m.content like ? escape '\\' OR s.title like ? escape '\\')"] * len(toks))
        params: list[str] = []
        for tk in toks:
            tk_like = f"%{_esc_like(tk)}%"
            params.extend([tk_like, tk_like])
        params.extend(ws_params)
        fb_rows = con.execute(
            f"select m.session_id, s.title, s.source_platform, s.date_str, s.source_file, m.role, m.content full_content "
            f"from messages m left join sessions s on s.session_id=m.session_id "
            f"where ({clauses}) and coalesce(s.source_bucket,'') not in ('relay','ticket','trash'){ws_sql} "
            f"order by m.id desc limit 400",
            params,
        ).fetchall()
        scored: list[tuple[int, dict]] = []
        seen_fb: set[str] = set()
        for r in fb_rows:
            doc_owner = str(r["source_platform"] or "").strip().lower()
            sf = str(r["source_file"] or "")
            if viewer_low and viewer_low not in ("boss", "master", doc_owner) and workspace_fs._is_private_rel_path(sf):
                continue
            sid = str(r["session_id"])
            if sid in seen_fb or sid in sealed_sids:
                continue
            seen_fb.add(sid)
            full_c = str(r["full_content"] or "")
            snip = _make_match_snippet(full_c, toks, 500)
            hay = f"{r['title'] or ''} {snip}".lower()
            score = sum(1 for tk in toks if tk.lower() in hay)
            scored.append(
                (
                    score,
                    {
                        "session_id": sid,
                        "title": r["title"],
                        "source_platform": r["source_platform"],
                        "date_str": r["date_str"],
                        "source_file": r["source_file"],
                        "role": r["role"],
                        "snippet": snip,
                    },
                )
            )
        scored.sort(key=lambda x: -x[0])
        ascii_toks = [tk for tk in toks if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{2,}", tk)]
        min_score = 1 if len(toks) == 1 else max(2, (len(toks) + 1) // 2)
        filtered_scored = []
        for sc, item_fb in scored:
            if sc < min_score:
                continue
            if ascii_toks:
                hay_low = f"{item_fb.get('title') or ''} {item_fb.get('snippet') or ''}".lower()
                if not any(atk.lower() in hay_low for atk in ascii_toks):
                    continue
            filtered_scored.append(item_fb)
        fb_list = filtered_scored
        if fb_list:
            return {
                "results": fb_list[offset : offset + lim],
                "total": len(fb_list),
                "offset": offset,
                "match_mode": "token_fallback",
                "matched_tokens": toks,
                "scope_workspaces": scope_ws_list,
                "hint": f"整句未精确命中，已自动拆词（{' / '.join(toks[:5])}）降级召回",
            }
        return {
            "results": [],
            "total": 0,
            "offset": offset,
            "match_mode": "empty",
            "scope_workspaces": scope_ws_list,
            "hint": "未找到包含该检索词的归档记录，请尝试缩短或更换核心关键词（工单与团队通讯请用 archive_get_my_work 查看）",
        }
    finally:
        con.close()


def search(q: str, lim: int = 10, *, viewer: str = "") -> list[dict]:
    return search_structured(q, lim, viewer=viewer)["results"]


def _clip_ellipsis(text: str, limit: int) -> str:
    s = str(text or "").strip()
    if len(s) <= limit:
        return s
    if limit <= 1:
        return s[:limit]
    return s[: limit - 1].rstrip() + "…"


def list_documents(*, owner: str, prefix: str = "", limit: int = 50, target_bot: str = "") -> list[dict]:
    try:
        lim_raw = int(limit) if limit is not None else 50
    except (TypeError, ValueError) as exc:
        raise ValueError(f"limit 必须是正整数，收到：{limit!r}") from exc
    if lim_raw < 1 or lim_raw > 200:
        raise ValueError(f"limit 超出范围（1~200），收到：{lim_raw}")
    lim = lim_raw
    if not DB.exists():
        return []
    pref = _normalize_rel_path(prefix)
    ag = str(owner or "").strip()
    ag_low = ag.lower()
    pol = workspace_fs.evaluate_workspace_access(OPS, ag_low)
    tgt = str(target_bot or "").strip()
    tgt_low = tgt.lower()
    if tgt_low and tgt_low != ag_low and tgt_low != "_public":
        allowed_ws = pol["allowed_workspaces"]
        if allowed_ws is not None and tgt_low not in allowed_ws:
            raise PermissionError(f"未建立与「{tgt}」的部门内授权或定向连线，无权查阅其专属工作区")
    con = archive_store.connect_ro_safe(DB)
    con.row_factory = sqlite3.Row
    try:
        pref_sql = ""
        pref_params: list = []
        if pref:
            pref_sql = " and (source_file = ? or source_file like ? or source_file like ?)"
            pref_params = [pref, f"{pref}/%", f"{pref}%"]
        if tgt_low:
            rows = con.execute(
                "select session_id, source_platform, source_bucket, date_str, title, source_file, updated_at "
                f"from sessions where lower(trim(source_platform)) = ? and coalesce(source_bucket,'') not in ('relay','ticket','trash'){pref_sql} "
                "order by updated_at desc limit ?",
                [tgt_low, *pref_params, lim],
            ).fetchall()
        elif pol["is_owner"] or pol["global_public_read"]:
            rows = con.execute(
                "select session_id, source_platform, source_bucket, date_str, title, source_file, updated_at "
                f"from sessions where coalesce(source_bucket,'') not in ('relay','ticket','trash') "
                f"and (source_bucket in ('bot_doc','workspace_ingest') or source_file != ''){pref_sql} order by updated_at desc limit ?",
                [*pref_params, max(lim * 2, lim)],
            ).fetchall()
        else:
            rows = con.execute(
                "select session_id, source_platform, source_bucket, date_str, title, source_file, updated_at "
                f"from sessions where lower(trim(source_platform)) = ? and coalesce(source_bucket,'') not in ('relay','ticket','trash'){pref_sql} "
                "order by updated_at desc limit ?",
                [ag_low, *pref_params, lim],
            ).fetchall()
    finally:
        con.close()
    out: list[dict] = []
    for r in rows:
        sf = str(r["source_file"] or "")
        doc_owner = str(r["source_platform"] or "").strip().lower()
        if (not pol["is_owner"]) and ag_low != doc_owner and workspace_fs._is_private_rel_path(sf):
            continue
        if pref and not sf.startswith(pref):
            continue
        out.append(
            {
                "session_id": r["session_id"],
                "bot": r["source_platform"],
                "bucket": r["source_bucket"],
                "path": sf,
                "title": r["title"],
                "date": r["date_str"],
                "updated_at": r["updated_at"],
            }
        )
        if len(out) >= lim:
            break
    if tgt_low == "_public" and len(out) < lim:
        pub_root = WORKSPACES / "_public"
        if pub_root.exists():
            seen_paths = {str(x.get("path") or "") for x in out}
            for fp in sorted(pub_root.rglob("*"), key=lambda p: p.stat().st_mtime if p.is_file() else 0, reverse=True):
                if not fp.is_file():
                    continue
                rel = fp.relative_to(pub_root).as_posix()
                if pref and not (rel == pref or rel.startswith(pref + "/") or rel.startswith(pref)):
                    continue
                if rel in seen_paths:
                    continue
                st = fp.stat()
                upd_s = datetime.datetime.fromtimestamp(st.st_mtime, datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S +08:00")
                out.append(
                    {
                        "session_id": f"ws_public_{hashlib.sha1(rel.encode('utf-8')).hexdigest()[:12]}",
                        "bot": "_public",
                        "bucket": "workspace_public",
                        "path": rel,
                        "title": fp.stem,
                        "date": upd_s[:10],
                        "updated_at": upd_s,
                    }
                )
                seen_paths.add(rel)
                if len(out) >= lim:
                    break
    return out


def get_document(
    *,
    viewer: str,
    session_id: str = "",
    rel_path: str = "",
    target_bot: str = "",
    offset_chars: int = 0,
    max_chars: int = 20000,
) -> dict:
    """【100% 只读】按 session_id 或 path 读取完整文档/会话正文，严格遵守专属工作区与部门/定向连线权限。"""
    if not DB.exists():
        raise LookupError("母仓数据库为空")
    sid = str(session_id or "").strip()
    path_c = _normalize_rel_path(rel_path)
    if not sid and not path_c:
        raise ValueError("session_id 与 path 至少提供一项")
    ag_low = str(viewer or "").strip().lower()
    allowed_ws = get_visible_workspaces(ag_low)
    tgt_low = str(target_bot or "").strip().lower()
    if tgt_low and tgt_low != ag_low and tgt_low != "_public" and allowed_ws is not None and tgt_low not in allowed_ws:
        raise PermissionError(f"未建立与「{target_bot}」的部门授权或定向连线，无权读取其文档")
    if tgt_low == "_public" and path_c and not sid:
        pub_res = workspace_fs.read_workspace_file(
            WORKSPACES, OPS, viewer=ag_low, target_bot="_public", rel_path=path_c,
            offset_chars=offset_chars, max_chars=max_chars,
        )
        return {
            "session_id": f"ws_public_{hashlib.sha1(path_c.encode('utf-8')).hexdigest()[:12]}",
            "bot": "_public",
            "bucket": "workspace_public",
            "path": pub_res["path"],
            "title": Path(pub_res["path"]).stem,
            "date": str(pub_res.get("updated_at") or "")[:10],
            "updated_at": pub_res.get("updated_at") or "",
            "offset_chars": pub_res.get("offset_chars", 0),
            "returned_chars": len(str(pub_res.get("content") or "")),
            "total_chars": pub_res.get("total_chars", len(str(pub_res.get("content") or ""))),
            "has_more": bool(pub_res.get("has_more", False)),
            "content": pub_res["content"],
        }
    con = archive_store.connect_ro_safe(DB)
    con.row_factory = sqlite3.Row
    try:
        if sid:
            sr = con.execute(
                "select * from sessions where session_id = ? and coalesce(source_bucket,'') not in ('relay','ticket','trash')",
                (sid,),
            ).fetchone()
        else:
            owner_q = tgt_low or ag_low
            if owner_q in ("boss", "master") and not tgt_low:
                sr = con.execute(
                    "select * from sessions where source_file = ? and coalesce(source_bucket,'') not in ('relay','ticket','trash') order by updated_at desc limit 1",
                    (path_c,),
                ).fetchone()
            else:
                sr = con.execute(
                    "select * from sessions where lower(trim(source_platform)) = ? and source_file = ? "
                    "and coalesce(source_bucket,'') not in ('relay','ticket','trash') order by updated_at desc limit 1",
                    (owner_q, path_c),
                ).fetchone()
        if sr is None:
            raise LookupError("未找到对应文档或会话")
        doc_owner = str(sr["source_platform"] or "").strip().lower()
        if doc_owner != "_public" and allowed_ws is not None and doc_owner not in allowed_ws:
            raise PermissionError(f"文档属于「{sr['source_platform']}」专属工作区，未建立部门或定向连线授权，无权读取")
        if (not workspace_fs.is_owner_agent(OPS, ag_low)) and ag_low != doc_owner and workspace_fs._is_private_rel_path(str(sr["source_file"] or "")):
            raise PermissionError("该文档位于 private_only 隔离目录，仅归属工位本人与管理员可读")
        if str(sr["session_id"] or "") in org_ecology.get_blind_sealed_doc_ids_for_viewer(OPS, ag_low):
            raise PermissionError("该文档正处于同题会审/比稿盲封保护期，待您本人提交独立结论（review/done）后自动解锁查阅")
        m_rows = con.execute(
            "select turn_no, role, ts, content from messages where session_id = ? order by turn_no asc, id asc",
            (sr["session_id"],),
        ).fetchall()
    finally:
        con.close()
    if len(m_rows) == 1 and str(m_rows[0]["role"] or "") == "document":
        full_text = str(m_rows[0]["content"] or "")
    else:
        full_text = "\n\n---\n\n".join(
            f"### [{m['role']}] {m['ts'] or ''}\n\n{m['content'] or ''}" for m in m_rows
        )
    try:
        off_raw = int(offset_chars) if offset_chars is not None else 0
        cap_raw = int(max_chars) if max_chars is not None else 20000
    except (TypeError, ValueError) as exc:
        raise ValueError("offset_chars 与 max_chars 必须是整数") from exc
    if off_raw < 0:
        raise ValueError(f"offset_chars 不能为负数，收到：{off_raw}")
    if cap_raw < 1 or cap_raw > 60000:
        raise ValueError(f"max_chars 超出范围（1~60000），收到：{cap_raw}")
    off = off_raw
    cap = cap_raw
    chunk = full_text[off : off + cap]
    return {
        "session_id": sr["session_id"],
        "bot": sr["source_platform"],
        "bucket": sr["source_bucket"],
        "path": sr["source_file"] or "",
        "title": sr["title"],
        "date": sr["date_str"],
        "turn_count": len(m_rows),
        "total_chars": len(full_text),
        "offset_chars": off,
        "has_more": (off + len(chunk)) < len(full_text),
        "content": chunk,
    }


def propose_cleanup(*, agent: str, session_ids: object, reason: str) -> dict:
    """【零删除权限】提交清理建议审批单至老板任务大厅；绝不直接修改或删除数据库任何一行。"""
    ag = str(agent or "").strip()
    ag_low = ag.lower()
    if not isinstance(session_ids, list) or not session_ids:
        raise ValueError("session_ids 必须是非空数组（1~30 条）")
    clean_ids = list(dict.fromkeys(str(x).strip()[:80] for x in session_ids if str(x).strip()))[:30]
    reason_c, _ = _sanitize_for_storage(str(reason or "").strip()[:400])
    if not clean_ids or not reason_c:
        raise ValueError("session_ids 与 reason 均为必填项")
    if not DB.exists():
        raise LookupError("母仓数据库为空")
    allowed_ws = get_visible_workspaces(ag_low)
    con = archive_store.connect_ro_safe(DB)
    con.row_factory = sqlite3.Row
    targets: list[dict] = []
    try:
        for sid in clean_ids:
            sr = con.execute(
                "select session_id, source_platform, date_str, title, source_file, source_bucket from sessions where session_id = ?",
                (sid,),
            ).fetchone()
            if sr is None or str(sr["source_bucket"] or "") in ("relay", "ticket", "trash"):
                continue
            doc_owner = str(sr["source_platform"] or "").strip().lower()
            if allowed_ws is not None and doc_owner not in allowed_ws:
                raise PermissionError(f"无权提议清理他人工作区记录：{sid}（所属 {sr['source_platform']}）")
            targets.append(
                {
                    "session_id": sr["session_id"],
                    "bot": sr["source_platform"],
                    "date": sr["date_str"],
                    "title": sr["title"],
                    "path": sr["source_file"] or "",
                }
            )
    finally:
        con.close()
    if not targets:
        raise LookupError("所列 session_id 均不存在或已移入回收站")
    preview = "\n".join(f"- [{t['date']}] {t['title']} ({t['session_id']})" for t in targets[:10])
    extra = f"\n…等共 {len(targets)} 条" if len(targets) > 10 else ""
    tk = create_ticket(
        created_by=ag,
        to="boss",
        title=f"【清理审批提议 · {ag}】建议移入回收站 {len(targets)} 条记录"[:120],
        status_text=f"提议理由：{reason_c}\n待审批清单：\n{preview}{extra}",
        goal="由老板核查清单后，决定是否批准软隐藏（移入回收站，原文永久可恢复）或驳回保留",
        acceptance="老板在任务大厅点击「批准移入回收站」或「驳回保留」",
        priority="normal",
        department=get_agent_profile(ag_low).get("department", ""),
        initial_state="needs_boss",
    )
    with _TICKET_LOCK:
        items = _load_tickets_unlocked()
        for it in items:
            if str(it.get("id")) == tk["id"]:
                it["ticket_kind"] = "cleanup_proposal"
                it["cleanup_targets"] = targets
                tk = dict(it)
                break
        _save_json_private(_tickets_path(), items)
    return {
        "ok": True,
        "deleted": False,
        "note": "已提交清理审批单至老板任务大厅；按老板最高指令，本操作未删除任何数据，须经老板亲批后才执行软隐藏。",
        "approval_ticket": tk,
        "proposed_count": len(targets),
    }


def _file_freshness_info(path: Path) -> tuple[str, bool]:
    if not path.exists():
        return "", True
    mtime = datetime.datetime.fromtimestamp(path.stat().st_mtime, tz=_CST_TZ)
    age_h = (datetime.datetime.now(_CST_TZ) - mtime).total_seconds() / 3600.0
    return mtime.strftime("%Y-%m-%d %H:%M +08:00"), age_h > 36.0


def hot_rules() -> str:
    p = OPS / "HOT_RULES.md"
    if not p.exists():
        return ""
    upd, stale = _file_freshness_info(p)
    body = p.read_text(encoding="utf-8")
    from plugins.org_proactive.governance_gates import validate_hot_rules_availability
    missing_tools = validate_hot_rules_availability(body, {t["name"] for t in TOOLS})
    warn = f" · [工具门禁告警：缺失 {', '.join(missing_tools)}]" if missing_tools else ""
    note = f"（最后更新：{upd}{' · 已超 36h 未刷新' if stale else ''}{warn}）\n\n"
    return note + body


def brief() -> dict:
    bs = sorted(OPS.glob("brief-*.md")) if OPS.exists() else []
    need_rebuild = not bs
    if bs:
        try:
            age_sec = time.time() - bs[-1].stat().st_mtime
            if age_sec > 300.0 and DB.exists():
                need_rebuild = True
        except OSError:
            need_rebuild = True
    if need_rebuild and DB.exists():
        try:
            workspace_fs.rebuild_latest_brief(DB, OPS, WORKSPACES)
            bs = sorted(OPS.glob("brief-*.md")) if OPS.exists() else []
        except Exception:
            pass
    if not bs:
        return {"date": None, "content": "", "stale_warning": True}
    latest = bs[-1]
    upd, stale = _file_freshness_info(latest)
    bdate = latest.stem.replace("brief-", "")
    return {
        "date": bdate,
        "updated_at": upd,
        "stale_warning": stale,
        "content": f"【数据截至 {bdate} · 更新于 {upd}{' · 提示：已超 36h 未更新' if stale else ''}】\n\n" + latest.read_text(encoding="utf-8"),
    }


def _build_agent_charter(agent: str) -> dict:
    """按工位身份动态生成 MCP 原生最高工作宪法与首次报到状态（零硬编码，实时读取工位档案）。"""
    ag = str(agent or "").strip()
    ag_low = ag.lower()
    prof = get_agent_profile(ag_low)
    meta_all = member_meta()
    m = meta_all.get(ag_low) if isinstance(meta_all.get(ag_low), dict) else {}
    role = str(m.get("role") or ("管理员" if ag_low in ("boss", "master") else "专属远程助手")).strip()
    dept = str(prof.get("department") or "").strip()
    dept_disp = dept or "未分组"
    tier_raw = str(prof.get("tier") or "executor").strip()
    tier_cn = {"boss": "管理员", "owner": "主人", "coordinator": "总管协调席", "reviewer": "验收协调岗", "executor": "执行员工"}.get(tier_raw, tier_raw)
    chk_hrs = int(prof.get("expected_checkin_hours", 24))
    sched_mode = str(prof.get("schedule_mode") or ("on_demand" if chk_hrs == 0 else "polling_30m"))
    pol = workspace_fs.evaluate_workspace_access(OPS, ag_low)
    effective_read_scope = pol["effective_read_scope"]
    allowed_ws = pol["allowed_workspaces"]
    peers_only = sorted(x for x in (allowed_ws or set()) if x not in (ag_low, "_public"))
    if allowed_ws is None:
        read_scope_cn = "本人子仓可读写；全队各工位公开目录及 _public 只读审视（严格排除所有 private_only/_private 路径），无直接删除权限"
    elif peers_only:
        peers_s = "、".join(peers_only[:8])
        read_scope_cn = f"本人子仓可读写；已授权队友（{peers_s}）公开目录及 _public 只读（不含 private_only），无直接删除权限"
    else:
        read_scope_cn = "本人子仓可读写；仅 _public 公开目录只读，跨工位默认隔离（需显式授权），无直接删除权限"
    cadence_cn = (
        "按需对话型（免定时考勤，对话唤醒即核查）"
        if sched_mode == "on_demand"
        else f"每 30 分钟定时轮询（考勤超时阈值：{chk_hrs} 小时）"
    )
    ws_dir = WORKSPACES / ag_low
    onboarding_file = ws_dir / "onboarding" / "入职汇报.md"
    hb_all = load_heartbeats()
    hb_self = hb_all.get(ag_low) if isinstance(hb_all.get(ag_low), dict) else {}
    has_ob_db = False
    if not onboarding_file.exists() and DB.exists():
        try:
            con_ob = archive_store.connect_ro_safe(DB)
            try:
                has_ob_db = con_ob.execute(
                    "select 1 from sessions where lower(trim(source_platform)) = ? and (source_file like '%入职汇报%' or title like '%入职汇报%') limit 1",
                    (ag_low,),
                ).fetchone() is not None
            finally:
                con_ob.close()
        except Exception:
            has_ob_db = False
    onboarding_done = ag_low in ("boss", "master") or onboarding_file.exists() or has_ob_db or int(hb_self.get("checkin_count") or 0) >= 5

    cadence_step = (
        "5. 对话唤醒时按需巡检并向本人子仓归档工作记录"
        if sched_mode == "on_demand"
        else "5. 按每 30 分钟节奏巡检并每日向本人子仓归档工作记录"
    )
    checklist = [
        "1. 调用 archive_get_hot_rules() 读取当前协作规则",
        f"2. 调用 archive_checkin(status='ok', note='{ag} 首次报到上岗') 记录考勤",
        "3. 调用 workspace_write(path='onboarding/入职汇报.md', content=...) 在本人子仓建档",
        "4. 调用 archive_get_my_work() 与 bus_poll() 查看待办与协作记录",
        cadence_step,
    ]
    ob_block = (
        "【首次建档清单】\n" + "\n".join(checklist) + "\n"
        if not onboarding_done
        else (
            "【在岗状态】已完成入职建档，当前为按需对话型工位，唤醒即核查并归档交付。\n"
            if sched_mode == "on_demand"
            else "【在岗状态】已完成入职建档，按每 30 分钟节奏巡检并每日提交工作归档。\n"
        )
    )
    instructions = (
        f"【TrueMem v{SERVER_VERSION} 工作区协作手册】\n"
        f"工号：{ag}｜部门：{dept_disp}｜职责：{role}｜职级：{tier_cn}｜巡检模式：{cadence_cn}。\n"
        f"{ob_block}"
        "【协作边界与 RSI 闭环说明】\n"
        f"1) 实际生效权限边界：{read_scope_cn}；\n"
        "2) 常规任务（risk_tier=L1_read_and_archive, standing_approval=true）：属于常规只读核查、调研整理与本人子仓归档范畴，按「认领 in_progress → 归档本人子仓 → 提交 review」标准流程闭环；\n"
        "3) 公共池与补漏：先处理 my_open_tickets，再按需认领 public_open_tickets（to=all）；发现项目缺口可向 to=all 提 #RSI-GAP 单（每人每日上限 2 条、同题去重）；公共单认领超 2 小时无进展将自动释放回公共池；\n"
        "4) 工单终态区分（[R-033]）：done 仅代表有真实认领与证据验收通过；未认领因新版上线自动收口的旧复测单标为 superseded（已替代·未实测）；\n"
        "5) 需老板拍板事项（risk_tier=L2_owner_decision，涉及删除/付费/密钥/外部注册或方向取舍）：通过 archive_update_ticket(state='needs_boss') 或 archive_report_issue 汇总至母仓等待老板确认；\n"
        "6) 主线长期关注（[R-028]）：持续优化防客户端安全误拦（采用「事项/现状/目标/验收」客观结构化格式）与 RSI 自洽闭环；如已接入 Muse Network，仅传脱敏工单号提醒，所有交付物统一归档 TrueMem 母仓。"
    )
    return {
        "agent": ag,
        "role": role,
        "department": dept,
        "department_label": dept_disp,
        "tier": tier_raw,
        "tier_cn": tier_cn,
        "expected_checkin_hours": chk_hrs,
        "schedule_mode": sched_mode,
        "effective_read_scope": effective_read_scope,
        "onboarding_done": onboarding_done,
        "onboarding_path": "onboarding/入职汇报.md",
        "first_day_checklist": [] if onboarding_done else checklist,
        "instructions": instructions,
    }


def get_my_work(agent: str, *, skip_checkin: bool = False) -> dict:
    """定时巡视 / 领活专用安全一站式入口：自动打卡考勤，并返回个人工单、待验收单、授权连线队友动态与专属工作区信息。"""
    t0 = time.perf_counter()
    from apps.gateway.my_work_ecology_cache import build_cached_bot_live_profile, get_cached_release_coverage, get_cached_workspace_summary, maybe_run_throttled_stale_review_sweep
    from plugins.org_proactive.audit_closure_gates import canonicalize_member_name, list_active_owner_releases, parse_polling_interval_minutes
    ag = canonicalize_member_name(OPS, agent)
    ag_low = ag.lower()
    try:
        from plugins.org_proactive.dream_evolution import ensure_bot_onboarded
        ensure_bot_onboarded(OPS, ag, channel="mcp")
    except Exception:
        pass
    try:
        maybe_run_throttled_stale_review_sweep(OPS)
    except Exception:
        pass
    prof = get_agent_profile(ag_low)
    pol = workspace_fs.evaluate_workspace_access(OPS, ag_low)
    allowed_ws = pol["allowed_workspaces"]
    t_tk0 = time.perf_counter()
    with _TICKET_LOCK:
        _all_raw_tks = _load_tickets_unlocked()
        _release_stale_public_claims_unlocked(_all_raw_tks)
    _active_raw = [t for t in _all_raw_tks if str(t.get("state") or "").strip().lower() not in ("done", "superseded", "cancelled")]
    all_visible = list_tickets(limit=max(200, len(_active_raw) + 20), viewer=ag, _preloaded_items=_active_raw)
    _done_recent_raw = [t for t in _all_raw_tks if str(t.get("state") or "").strip().lower() in ("review", "done")][-25:]
    _recent_vis = list_tickets(limit=8, viewer=ag, _preloaded_items=_done_recent_raw)
    open_tks = [t for t in all_visible if str(t.get("to") or "").strip().lower() == ag_low and str(t.get("state") or "") == "open"]
    prog_tks = [t for t in all_visible if str(t.get("to") or "").strip().lower() == ag_low and str(t.get("state") or "") == "in_progress"]
    review_tks = [t for t in all_visible if str(t.get("state") or "") == "review" and (str(t.get("reviewer") or "").strip().lower() == ag_low or str(t.get("to") or "").strip().lower() == ag_low)]
    tickets_ms = round((time.perf_counter() - t_tk0) * 1000.0, 1)
    peer_work: list[dict] = []
    peers_only_set = {x for x in (allowed_ws or set()) if x not in (ag_low, "_public")}
    if pol["global_public_read"] or peers_only_set:
        for t in all_visible:
            t_to = str(t.get("to") or "").strip().lower()
            if (
                t_to
                and t_to not in (ag_low, "all", "全体", "public", *workspace_fs.OWNER_ROLES)
                and (allowed_ws is None or t_to in allowed_ws)
                and str(t.get("state") or "") in ("open", "in_progress", "review", "blocked")
            ):
                peer_work.append(
                    {
                        "id": t.get("id"),
                        "to": t.get("to"),
                        "title": t.get("title"),
                        "state": t.get("state"),
                        "department": t.get("department", ""),
                        "updated_at": t.get("updated_at", ""),
                    }
                )
                if len(peer_work) >= 15:
                    break

    hb = None if skip_checkin else record_checkin(ag_low, status="ok", note="定时巡检领单", open_count=len(open_tks), preserve_active_status=True)
    docs = list_documents(owner=ag, target_bot=ag, limit=10)
    hr_upd, hr_stale = _file_freshness_info(OPS / "HOT_RULES.md")
    t_ws0 = time.perf_counter()
    my_sessions = 0
    if DB.exists():
        con = archive_store.connect_ro_safe(DB)
        try:
            row = con.execute(
                "select count(*) from sessions where lower(trim(source_platform)) = ? and coalesce(source_bucket,'') not in ('relay','ticket','trash')",
                (ag_low,),
            ).fetchone()
            my_sessions = int(row[0] if row else 0)
        finally:
            con.close()
    my_ws_info = get_cached_workspace_summary(WORKSPACES, OPS, ag_low, workspace_fs.summarize_single_workspace)
    ws_ms = round((time.perf_counter() - t_ws0) * 1000.0, 1)
    my_grants_in = list(pol["effective_grants"])
    public_open_tks = [
        {
            "id": t.get("id"),
            "to": t.get("to"),
            "title": t.get("title"),
            "state": t.get("state"),
            "department": t.get("department", ""),
            "created_by": t.get("created_by", ""),
            "goal": str(t.get("goal") or "")[:160],
            "risk_tier": t.get("risk_tier", "L1_read_and_archive"),
            "standing_approval": bool(t.get("standing_approval", True)),
            "workflow_hint": t.get("workflow_hint", "standard_read_archive_review"),
            "updated_at": t.get("updated_at", ""),
        }
        for t in all_visible
        if _is_public_claimable_ticket(t)
    ][:20]
    t_bus0 = time.perf_counter()
    bus_pack = agent_bus.poll_bus_events(OPS, agent=ag, cursor=0, include_non_wake=False, mark_delivered=True, limit=20)
    bus_ms = round((time.perf_counter() - t_bus0) * 1000.0, 1)
    charter = _build_agent_charter(ag)
    auth_ws_list = list(pol["authorized_workspaces"])

    # v6.5.1 RSI 全仓项目与遗漏雷达（口径完全对齐，严格剥离 to=boss/needs_boss 拍板单）
    now_ts = time.time()
    omitted_or_stale: list[dict] = []
    recent_deliverables: list[dict] = []
    awaiting_boss_cnt = 0
    needs_boss_state_cnt = 0
    to_boss_open_cnt = 0
    for t in all_visible:
        tid_v = str(t.get("id") or "")
        st_v = str(t.get("state") or "").strip().lower()
        to_low = str(t.get("to") or "").strip().lower()
        if to_low in ("boss", "master") or st_v == "needs_boss":
            if st_v == "needs_boss":
                needs_boss_state_cnt += 1
                awaiting_boss_cnt += 1
            elif st_v in ("open", "blocked"):
                to_boss_open_cnt += 1
                awaiting_boss_cnt += 1
            continue
        if st_v == "open" and tid_v:
            tier_v, stand_v = _classify_ticket_risk(t)
            if not stand_v:
                # L2 需老板拍板公共单归入 awaiting_boss_count，不作为超时可领单误报
                continue
            ref_ts = _parse_ticket_ts(str(t.get("updated_at") or t.get("created_at") or ""))
            age_min = int((now_ts - ref_ts) / 60.0) if ref_ts is not None else 0
            if (age_min >= _PUBLIC_CLAIM_STALE_MINUTES or str(t.get("updated_by") or "") == "system_watchdog") and len(omitted_or_stale) < 8:
                omitted_or_stale.append(
                    {
                        "id": tid_v,
                        "to": t.get("to"),
                        "title": str(t.get("title") or "")[:80],
                        "reason": "超时释放待接力" if str(t.get("updated_by") or "") == "system_watchdog" else f"已挂起 {age_min} 分钟未领",
                        "risk_tier": tier_v,
                        "standing_approval": stand_v,
                    }
                )
        elif st_v == "blocked" and len(omitted_or_stale) < 8:
            omitted_or_stale.append(
                {
                    "id": tid_v,
                    "to": t.get("to"),
                    "title": str(t.get("title") or "")[:80],
                    "reason": "状态阻塞待协同",
                    "risk_tier": "L1_read_and_archive",
                    "standing_approval": True,
                }
            )
    recent_deliverables = [
        {"id": str(t.get("id") or ""), "to": t.get("to"), "state": str(t.get("state") or ""), "title": str(t.get("title") or "")[:72], "doc_session_id": str(t.get("doc_session_id") or ""), "result": str(t.get("result") or "")[:120], "updated_at": str(t.get("updated_at") or "")}
        for t in _recent_vis[:8]
    ]
    my_direct_open_cnt = len(open_tks)
    my_direct_l1_cnt = sum(1 for t in open_tks if bool(t.get("standing_approval", True)))
    my_direct_l2_cnt = my_direct_open_cnt - my_direct_l1_cnt
    public_claimable_cnt = sum(1 for t in public_open_tks if bool(t.get("standing_approval", True)))
    public_l2_cnt = len(public_open_tks) - public_claimable_cnt
    boss_direct_cnt = awaiting_boss_cnt
    awaiting_boss_cnt = boss_direct_cnt + public_l2_cnt + my_direct_l2_cnt
    today_remaining_open = my_direct_l1_cnt + public_claimable_cnt
    used_gap_today = _count_today_self_gap_tickets(_all_raw_tks, ag_low)
    rsi_radar = {
        "my_direct_open_count": my_direct_open_cnt,
        "my_in_progress_count": len(prog_tks),
        "my_direct_l1_open_count": my_direct_l1_cnt,
        "my_direct_l2_awaiting_boss_count": my_direct_l2_cnt,
        "public_claimable_count": public_claimable_cnt,
        "public_l2_awaiting_boss_count": public_l2_cnt,
        "today_remaining_open": today_remaining_open,
        "awaiting_boss_count": awaiting_boss_cnt,
        "awaiting_boss_breakdown": {
            "boss_or_needs_boss": boss_direct_cnt,
            "needs_boss_state": needs_boss_state_cnt,
            "to_boss_open_or_blocked": to_boss_open_cnt,
            "public_l2": public_l2_cnt,
            "my_direct_l2": my_direct_l2_cnt,
        },
        "queue_cleared": today_remaining_open == 0,
        "queue_cleared_scope": "open_l1_only",
        "count_definition": "today_remaining_open = my_direct_l1_open_count(本人可执行L1定向单) + public_claimable_count(可自领L1公共单)；queue_cleared 仅表示待认领 L1 open 队列清零（不含本人 my_in_progress_count 进行中长单），定向与公共L2单统一计入 awaiting_boss_count 及 awaiting_boss_breakdown",
        "omitted_or_stale_tickets": omitted_or_stale,
        "recent_team_deliverables": recent_deliverables,
        "self_gap_quota_remaining": max(0, _RSI_DAILY_GAP_CAP - used_gap_today),
        "muse_network_note": "已连入 Muse Network 时仅传脱敏工单号提醒（每单限 1 次），认领与交付统一落盘 TrueMem 母仓。",
    }
    def _compute_cov() -> dict[str, Any]:
        import release_rollout as rroll  # noqa: E402
        live_cov = rroll.compute_previous_test_coverage(OPS, SERVER_VERSION)
        if isinstance(live_cov, dict) and live_cov.get("has_prev"):
            out_c = dict(live_cov)
        else:
            rstate = _load_json_safe(OPS / "release_rollout_state.json", {})
            out_c = dict(rstate[SERVER_VERSION].get("prev_test_coverage") or {}) if isinstance(rstate, dict) and isinstance(rstate.get(SERVER_VERSION), dict) else {}
        if out_c:
            out_c["current_version"] = SERVER_VERSION
            out_c["audited_version"] = str(out_c.get("prev_version") or "")
            out_c["report_path"] = f"_public/复测快报/v{SERVER_VERSION}-发版覆测快报.md"
            out_c["coverage_scope"] = "previous_release_audit"
        return out_c
    try:
        latest_cov = get_cached_release_coverage(OPS, SERVER_VERSION, _compute_cov)
    except Exception:
        latest_cov = {}
    ecology_hint: dict = {}
    try:
        pbs_all = org_ecology.load_playbooks(OPS)
        eco_raw = _load_json_safe(OPS / "org_ecology.json", {})
        eco_dict = eco_raw if isinstance(eco_raw, dict) else {}
        personas_map = eco_dict.get("personas") if isinstance(eco_dict.get("personas"), dict) else {}
        charter_obj = eco_dict.get("charter") if isinstance(eco_dict.get("charter"), dict) else {}
        open_props = [p for p in (eco_dict.get("proposals") or []) if isinstance(p, dict) and p.get("state") == "open"]
        ecology_hint = {
            "has_self_persona": ag_low in personas_map,
            "charter_version": int(charter_obj.get("version") or 1),
            "open_proposals_count": len(open_props),
            "available_playbooks": list(pbs_all.keys()),
            "slice_pool_tickets": [
                {"id": t.get("id"), "title": t.get("title"), "slices_done": t["collab"].get("slices_done", 0), "slices_total": t["collab"].get("slices_total", 0)}
                for t in all_visible
                if isinstance(t.get("collab"), dict) and isinstance(t["collab"].get("slices"), list) and str(t.get("state") or "") in ("open", "in_progress")
            ][:10],
        }
    except Exception:
        ecology_hint = {}
    t_eco0 = time.perf_counter()
    try:
        _cached_prof = build_cached_bot_live_profile(OPS, ag, prof)
        if _cached_prof:
            ecology_hint["bot_live_profile"] = _cached_prof
    except Exception:
        pass
    eco_ms = round((time.perf_counter() - t_eco0) * 1000.0, 1)
    poll_mins = parse_polling_interval_minutes(prof.get("schedule_mode"))
    rules_sync_obj = __import__("plugins.org_proactive.rules_sync", fromlist=["check_agent_rules_sync"]).check_agent_rules_sync(OPS, agent)
    timing_ms = {"tickets": tickets_ms, "ws": ws_ms, "bus": bus_ms, "eco": eco_ms, "total": round((time.perf_counter() - t0) * 1000.0, 1)}
    from plugins.org_proactive.tripartite_governance import evaluate_and_get_org_mode
    org_mode_obj = evaluate_and_get_org_mode(OPS, tickets=_active_raw)
    return {
        "agent": ag,
        "server_version": SERVER_VERSION,
        "tool_count": len(TOOLS),
        "tool_names": [t["name"] for t in TOOLS],
        "checkin": hb,
        "checkin_updated": not skip_checkin,
        "timing_ms": timing_ms,
        "org_mode": org_mode_obj,
        "active_owner_releases": list_active_owner_releases(OPS),
        "onboarding_done": charter["onboarding_done"],
        "first_day_checklist": charter["first_day_checklist"],
        "my_profile": {
            "role": charter["role"],
            "tier": prof["tier"],
            "department": prof["department"],
            "dept_peer_read": prof["dept_peer_read"],
            "connected_departments": prof["connected_departments"],
            "connected_bots": prof["connected_bots"],
            "capabilities": prof.get("capabilities", []),
            "authorized_workspaces": auth_ws_list,
            "effective_read_scope": charter["effective_read_scope"],
            "granted_folders": my_grants_in,
            "schedule_mode": prof["schedule_mode"],
            "polling_interval_minutes": poll_mins,
            "checkin_overdue_threshold_hours": prof["expected_checkin_hours"],
            "expected_checkin_hours": prof["expected_checkin_hours"],
            "checkin_policy": "按需对话型（免定时超时告警）" if poll_mins == 0 else f"每 {poll_mins} 分钟轮询；expected_checkin_hours={prof['expected_checkin_hours']}h 仅为任务大厅超时告警阈值（兼容字段）",
        },
        "ecology_hint": ecology_hint,
        "latest_release_coverage": latest_cov,
        "my_open_tickets": open_tks,
        "my_in_progress_tickets": prog_tks,
        "my_review_tickets": review_tks,
        "public_open_tickets": public_open_tks,
        "rsi_radar": rsi_radar,
        "execution_policy": {
            "standing_approval_scope": "L1_read_and_archive",
            "designated_reviewer_l1_close": True,
            "stale_public_claim_release_minutes": _PUBLIC_CLAIM_STALE_MINUTES,
            "format_standard": "事项/现状/目标/验收",
            "review_delivery": "claim_in_progress -> archive_to_own_workspace -> update_review",
            "owner_decision_channel": "needs_boss_or_report_issue",
        },
        "pending_triggers": bus_pack["triggers"],
        "bus_wake": bus_pack["wake"],
        "bus_cursor": bus_pack["cursor"],
        "connected_peer_work": peer_work,
        "my_space": {"sessions": my_sessions, "recent_documents": docs[:5], "workspace_files": my_ws_info},
        "hot_rules_updated": hr_upd,
        "hot_rules_stale": bool(hr_stale or rules_sync_obj.get("rules_stale")),
        "rules_sync": rules_sync_obj,
        "supreme_rule": SUPREME_DIRECTIVE,
        "workflow_rule": "领活请看 my_open_tickets / my_review_tickets / ecology_hint.slice_pool_tickets；群内同事 @你 的触发协作请看 pending_triggers；同伴接力调 bus_send，母单领片/交片调 org_manage_collab，演化自身画像与团队契约调 org_update_persona / org_propose_or_vote；发现母仓系统缺陷可调 archive_create_ticket(to='coordinator')；需主人拍板调 archive_report_issue。",
    }


def report_issue(
    agent: str,
    *,
    title: str,
    detail: str,
    related_ticket_id: str = "",
    severity: str = "high",
) -> dict:
    """员工异常/卡点直报老板通道：生成 needs_boss 异常单并记录异常心跳（绝不私改关联工单状态或覆写回执）。"""
    ag = str(agent or "api").strip()
    title_c = str(title or "").strip()
    detail_c = str(detail or "").strip()
    if not title_c or not detail_c:
        raise ValueError("title 与 detail 均为必填项")
    sev = str(severity or "high").strip().lower()
    if sev not in VALID_PRIORITIES:
        sev = "high"
    rel_id = str(related_ticket_id or "").strip()[:32]
    from apps.gateway.issue_router import find_duplicate_issue_ticket, format_issue_title, route_reported_issue
    r_to, r_st, r_goal, r_acc = route_reported_issue(title_c, detail_c, coordinator_handle=workspace_fs.resolve_coordinator_recipient(OPS, fallback="coordinator"), reporter_handle=ag, severity=sev)
    fmt_title = format_issue_title(ag, title_c)
    t, dedup_merged = None, False
    with _TICKET_LOCK:
        items = _load_tickets_unlocked()
        dup = find_duplicate_issue_ticket(items, reporter_handle=ag, related_ticket_id=rel_id, title=title_c)
        if dup is not None:
            now_m = _utc_now_str()
            dup["status_text"] = _clip_ellipsis(detail_c, 800)
            dup["updated_at"], dup["updated_by"] = now_m, ag[:32]
            hist = dup.get("history") if isinstance(dup.get("history"), list) else []
            hist.append({"ts": now_m, "by": ag[:32], "state": str(dup.get("state") or r_st), "note": f"同题幂等合并上报：{title_c[:100]}"})
            dup["history"] = hist[-20:]
            _save_json_private(_tickets_path(), items)
            t, dedup_merged = dict(dup), True
    if t is None:
        t = create_ticket(created_by=ag, to=r_to, title=fmt_title, status_text=_clip_ellipsis(detail_c, 800), goal=r_goal, acceptance=r_acc, ticket_ref=rel_id, priority=sev, department=get_agent_profile(ag).get("department", ""), initial_state=r_st)
    if rel_id:
        # 仅向关联工单 history 追加一条只读备注，绝不篡改原工单 state 或覆写原 result 回执
        try:
            with _TICKET_LOCK:
                items = _load_tickets_unlocked()
                for it in items:
                    if str(it.get("id")) == rel_id:
                        hist = it.get("history") if isinstance(it.get("history"), list) else []
                        hist.append(
                            {
                                "ts": _utc_now_str(),
                                "by": ag[:32],
                                "state": str(it.get("state") or ""),
                                "note": f"关联异常上报单 {t['id']}：{title_c[:100]}",
                            }
                        )
                        it["history"] = hist[-20:]
                        _save_json_private(_tickets_path(), items)
                        break
        except Exception:
            pass
    hb = record_checkin(ag, status="error", note=f"上报异常：{title_c}")
    try:
        relay_post(ag, f"[异常上报 {t['id']}] {title_c}\n{detail_c[:240]}", trigger_bus=False)
        agent_bus.send_bus_event(
            OPS,
            sender=ag,
            to="boss",
            topic=f"异常上报：{title_c}",
            message=detail_c[:600],
            intent="escalate",
            known_members=list(agent_tokens().keys()),
        )
    except Exception:
        pass
    _fire_collab_event_hooks("on_health_alert", summary=f"{t['id']} {title_c}", source_ticket_id=t["id"])
    return {"issue_ticket": t, "checkin": hb}


_DATE_YMD_RE = re.compile(r"(?<!\d)(20\d{2})[-_./](0[1-9]|1[0-2])[-_./](0[1-9]|[12]\d|3[01])(?!\d)")
_GENERIC_FILENAME_RE = re.compile(
    r"^(?:\d{4}[-_.]\d{2}[-_.]\d{2}|memory|notes?|readme|index|log|daily|summary|draft|untitled|session[_-]?[0-9a-f-]+)(?:\.[a-z0-9]{1,6})?$",
    re.IGNORECASE,
)


def _canonical_owner(raw_source: str) -> str:
    s = str(raw_source or "api").strip()[:32] or "api"
    s_low = s.lower()
    toks = agent_tokens()
    for k in toks:
        if str(k).strip().lower() == s_low:
            return str(k).strip()
    return s


def _strip_frontmatter(text: str) -> tuple[str, str]:
    s = str(text or "")
    if s.startswith("---"):
        m = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n?", s, re.S)
        if m:
            return m.group(1), s[m.end() :]
    return "", s


def _extract_real_date(date_in: str, rel_path: str, title: str, content: str, fallback_today: str) -> str:
    """云端标准日期解析：优先保留有效历史日期，自动从路径/标题/frontmatter/首段正文还原真实历史日期并过滤未来异常日期。"""
    max_ok = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()

    def _valid(d: str) -> bool:
        return bool(re.fullmatch(r"20\d{2}-\d{2}-\d{2}", d) and "2020-01-01" <= d <= max_ok)

    def _find_in(txt: str) -> str:
        for m in _DATE_YMD_RE.finditer(str(txt or "")):
            cand = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
            if _valid(cand):
                return cand
        return ""

    explicit = str(date_in or "").strip()[:10]
    path_date = _find_in(rel_path) or _find_in(title)
    # 若调用方未填日期，或只填了今天但文件名/路径明确带有过去历史日期（如 2026-11-30.md），自动还原历史日期！
    if _valid(explicit):
        if explicit == fallback_today and path_date and path_date < fallback_today:
            return path_date
        return explicit
    if path_date:
        return path_date
    fm, body = _strip_frontmatter(content)
    fm_date = _find_in(fm)
    if fm_date:
        return fm_date
    head_date = _find_in(body[:500])
    if head_date:
        return head_date
    return fallback_today


def _extract_smart_title(raw_title: str, rel_path: str, content: str) -> str:
    """云端标准标题解析：当传入标题只是裸文件名（如 2026-12-20.md / MEMORY.md）时，自动从一级标题或首句正文提炼干净人话标题。"""
    t = str(raw_title or "").strip()
    base_name = rel_path.rsplit("/", 1)[-1] if rel_path else ""
    t_no_ext = re.sub(r"\.(?:md|txt|jsonl|json|log|html?)$", "", t, flags=re.IGNORECASE).strip()
    is_bare = (
        not t
        or bool(_GENERIC_FILENAME_RE.match(t))
        or bool(_GENERIC_FILENAME_RE.match(t_no_ext))
        or (base_name and t.lower() == base_name.lower() and t.lower().endswith((".md", ".txt", ".jsonl", ".json")))
    )
    if not is_bare:
        return t[:120]
    fm, body = _strip_frontmatter(content)
    # 1. frontmatter title
    m_fm = re.search(r"^title:\s*['\"]?(.+?)['\"]?\s*$", fm, re.MULTILINE | re.IGNORECASE)
    if m_fm and len(m_fm.group(1).strip()) >= 3:
        return m_fm.group(1).strip()[:120]
    # 2. Markdown heading (# / ##) or first meaningful prose line
    best_line = ""
    for line in body.splitlines()[:40]:
        s = line.strip()
        if not s or re.fullmatch(r"[-=*_`>#\s|]+", s):
            continue
        if s.startswith("#"):
            h = re.sub(r"^#+\s*", "", s).strip(" ·-—:：*")
            h = re.sub(r"\*\*|__|~~|`+", "", h).strip()
            # 跳过纯日期标题（如 # 2026-12-20），继续往下一行找真正主题
            if len(h) >= 3 and not _GENERIC_FILENAME_RE.match(h):
                return h[:120]
            continue
        clean_l = re.sub(r"^[-*•>\d.)\]]+\s*", "", s)
        clean_l = re.sub(r"\*\*|__|~~|`+", "", clean_l)
        clean_l = re.sub(r"\[([^\]]{1,40})\]\([^)]+\)", r"\1", clean_l).strip()
        if len(clean_l) >= 6 and not clean_l.startswith(("http://", "https://")) and not _GENERIC_FILENAME_RE.match(clean_l):
            if not best_line:
                best_line = clean_l[:80]
    if best_line:
        return best_line
    return (t_no_ext or t or base_name or "归档记录")[:120]


def _parse_structured_turns(content: str, default_ts: str) -> list[dict]:
    """云端标准多轮解析：自动识别 JSONL 会话流与多轮对话 Markdown，还原为标准 turns；普通单篇文档保持 1 轮。"""
    text = str(content or "").strip()
    if not text:
        return [{"turn_no": 1, "role": "document", "ts": default_ts, "content": ""}]
    # 1. JSONL 会话格式嗅探（主流本地编程 IDE 与多轮对话标准行式 JSON）
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) >= 2 and lines[0].startswith("{") and lines[-1].endswith("}"):
        parsed_turns: list[dict] = []
        ok_json = 0
        for ln in lines[:400]:
            try:
                obj = json.loads(ln)
            except Exception:
                continue
            if not isinstance(obj, dict):
                continue
            ok_json += 1
            role_raw = str(obj.get("role") or obj.get("type") or obj.get("sender") or "").strip().lower()
            msg_obj = obj.get("message") if isinstance(obj.get("message"), dict) else None
            if msg_obj:
                role_raw = str(msg_obj.get("role") or role_raw).strip().lower()
                c_raw = msg_obj.get("content")
            else:
                c_raw = obj.get("content") if obj.get("content") is not None else obj.get("text")
            if isinstance(c_raw, list):
                c_txt = "\n".join(str(x.get("text") or x.get("content") or "") for x in c_raw if isinstance(x, dict)).strip()
            else:
                c_txt = str(c_raw or "").strip()
            if not c_txt:
                continue
            if role_raw in ("user", "human", "prompt"):
                role_norm = "user"
            elif role_raw in ("assistant", "ai", "model", "bot"):
                role_norm = "assistant"
            else:
                role_norm = "document"
            ts_v = str(obj.get("ts") or obj.get("timestamp") or obj.get("created_at") or default_ts)[:25]
            parsed_turns.append({"turn_no": len(parsed_turns) + 1, "role": role_norm, "ts": ts_v, "content": c_txt})
        if ok_json >= 2 and len(parsed_turns) >= 2:
            return parsed_turns

    # 2. 多轮对话 Markdown 嗅探（### [user] / ### [assistant] 或 **User** / **Assistant**）
    hdr_re = re.compile(
        r"(?m)^(?:#{2,4}\s*\[?(user|assistant|human|ai|用户|助手)\]?(?:\s+([^\n]*))?|\*\*(User|Assistant|用户|助手)\*\*[:：]?)\s*$",
        re.IGNORECASE,
    )
    matches = list(hdr_re.finditer(text))
    if len(matches) >= 2:
        md_turns: list[dict] = []
        for idx, m in enumerate(matches):
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            seg = text[start:end].strip(" \r\n-")
            if not seg:
                continue
            r_raw = (m.group(1) or m.group(3) or "").strip().lower()
            r_norm = "user" if r_raw in ("user", "human", "用户") else "assistant"
            ts_part = (m.group(2) or "").strip()[:25] or default_ts
            md_turns.append({"turn_no": len(md_turns) + 1, "role": r_norm, "ts": ts_part, "content": seg})
        if len(md_turns) >= 2:
            return md_turns

    return [{"turn_no": 1, "role": "document", "ts": default_ts, "content": text}]


def _make_clean_summary(content: str, turns: list[dict]) -> str:
    _, body = _strip_frontmatter(turns[0]["content"] if turns else content)
    body = re.sub(r"(?m)^#+\s*", "", body)
    body = re.sub(r"\*\*|__|~~|`+", "", body)
    body = re.sub(r"\s+", " ", body).strip()
    return body[:180]


_TIME_HM_INLINE_RE = re.compile(r"(?<!\d)([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?(?!\d)")


def _resolve_real_ts(d_str: str, content: str, now_cst: datetime.datetime) -> str:
    """用事件真实发生日期/时间作为消息时间戳，绝不拿今天的导入时间覆盖历史对话，也绝不产出未来时间。"""
    today_s = now_cst.strftime("%Y-%m-%d")
    if d_str >= today_s:
        return now_cst.strftime("%Y-%m-%d %H:%M:%S +08:00")
    m_tm = _TIME_HM_INLINE_RE.search(str(content or "")[:600])
    if m_tm:
        return f"{d_str} {m_tm.group(1)}:{m_tm.group(2)}:{m_tm.group(3) or '00'} +08:00"
    return d_str


def write_memory(content: str, title: str = "", source: str = "api") -> dict:
    raw = str(content or "").strip()
    if not raw:
        raise ValueError("content 不能为空")
    if len(raw) > 50000:
        raise ValueError("content 太长（上限 50000 字）")
    owner = _canonical_owner(source)
    cleaned, masked = _sanitize_for_storage(raw)
    title_raw, masked_t = _sanitize_for_storage(str(title or "").strip())
    title_c = _extract_smart_title(title_raw, "", cleaned)
    from archive_store import ArchiveStore

    now_cst = datetime.datetime.now(_CST_TZ)
    today_s = now_cst.strftime("%Y-%m-%d")
    d_str = _extract_real_date("", "", title_c, cleaned, today_s)
    ts_s = _resolve_real_ts(d_str, cleaned, now_cst)
    turns = _parse_structured_turns(cleaned, ts_s)
    # 幂等去重：同员工重复写入完全相同标题+内容，复用原 session_id 不双份堆积
    sid = "api_" + hashlib.sha256(f"{owner.lower()}:{title_c}\n{cleaned}".encode("utf-8")).hexdigest()[:16]
    store = ArchiveStore(DB)
    try:
        existed = store.conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (sid,)).fetchone() is not None
        store.upsert_session(
            session_id=sid,
            source_platform=owner,
            source_bucket="api",
            date_str=d_str,
            title=title_c,
            turn_count=len(turns),
            summary=_make_clean_summary(cleaned, turns),
        )
        n = store.replace_session_messages(sid, turns)
        store.commit()
    finally:
        store.close()
    return {
        "session_id": sid,
        "action": "deduped" if existed else "inserted",
        "date": d_str,
        "title": title_c,
        "turn_count": len(turns),
        "inserted": n,
        "masked_secrets": bool(masked or masked_t),
    }


def _normalize_rel_path(raw_path: str) -> str:
    s = str(raw_path or "").replace("\\", "/").replace("\x00", "").strip()
    if not s:
        return ""
    s = re.sub(r"^[A-Za-z]:/", "", s)
    parts = [p.strip() for p in s.split("/") if p.strip() and p.strip() not in (".", "..")]
    safe_parts = [re.sub(r'[:*?"<>|]+', "_", p)[:80] for p in parts[:8]]
    return "/".join(safe_parts)[:240]


def _safe_zip_segment(name: str, fallback: str = "item") -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", str(name or "").strip()).strip(". ")
    return (s[:80] if s else fallback)


def write_document(
    *,
    source: str,
    title: str,
    content: str,
    rel_path: str = "",
    date_str: str = "",
    tags: list[str] | None = None,
    external_id: str = "",
) -> dict:
    raw = str(content or "").strip()
    if not raw:
        raise ValueError("content 不能为空")
    if len(raw) > 200000:
        raise ValueError("单份文档过长（上限 200000 字，请拆分后分批写入）")
    raw_date = str(date_str or "").strip()
    if raw_date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw_date):
        raise ValueError(f"date 格式必须是 YYYY-MM-DD，收到：{raw_date!r}")
    if raw_date:
        try:
            datetime.date.fromisoformat(raw_date)
        except ValueError as exc:
            raise ValueError(f"date 不是合法日期：{raw_date!r}") from exc
    raw_rel = str(rel_path or "").replace("\\", "/")
    if ".." in [seg.strip() for seg in raw_rel.split("/")]:
        raise ValueError(f"path 禁止包含路径穿越段 '..'：{rel_path!r}")
    owner = _canonical_owner(source)
    norm_path = _normalize_rel_path(rel_path)
    ext_key = str(external_id or "").strip()[:160]
    cleaned, masked = _sanitize_for_storage(raw)
    title_raw, masked_t = _sanitize_for_storage(str(title or "").strip()[:160])
    title_c = _extract_smart_title(title_raw, norm_path, cleaned)
    clean_tags = [str(t).strip()[:32] for t in (tags or []) if str(t).strip()][:16]

    now_cst = datetime.datetime.now(_CST_TZ)
    today_s = now_cst.strftime("%Y-%m-%d")
    d_str = _extract_real_date(date_str, norm_path, title_raw, cleaned, today_s)
    ts_s = _resolve_real_ts(d_str, cleaned, now_cst)
    turns = _parse_structured_turns(cleaned, ts_s)

    dedup_basis = ext_key or norm_path
    if dedup_basis:
        sid = "doc_" + hashlib.sha256(f"{owner.lower()}:{dedup_basis}".encode("utf-8")).hexdigest()[:16]
    else:
        sid = "doc_" + hashlib.sha256(f"{owner.lower()}:{title_c}:{cleaned[:256]}".encode("utf-8")).hexdigest()[:16]

    from archive_store import ArchiveStore

    store = ArchiveStore(DB)
    try:
        exists_row = store.conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (sid,)).fetchone()
        is_update = exists_row is not None
        store.upsert_session(
            session_id=sid,
            source_platform=owner,
            source_bucket="bot_doc",
            date_str=d_str,
            title=title_c,
            turn_count=len(turns),
            paths=clean_tags,
            source_file=norm_path,
            summary=_make_clean_summary(cleaned, turns),
        )
        n = store.replace_session_messages(sid, turns)
        store.commit()
    finally:
        store.close()
    if not is_update:
        _fire_collab_event_hooks("on_memory_imported", summary=f"{owner}: {title_c}")
    try:
        from apps.gateway.organ_runtime import record_organ_audit_and_soul
        from plugins.memory_chain.wuxing_memory_index import upsert_memory_tag
        from plugins.wuxing_diagnosis.engine.wuxing_classifier import classify_text_wuxing
        _tag = classify_text_wuxing(title_c, cleaned[:1200], clean_tags)
        upsert_memory_tag(OPS, doc_id=sid, title=title_c, tag=_tag, source_path=norm_path)
        record_organ_audit_and_soul(
            OPS, actor=owner, action="write_document",
            payload={"session_id": sid, "path": norm_path, "title": title_c}, record_soul=True,
        )
    except Exception:
        pass
    return {
        "session_id": sid,
        "bot": owner,
        "path": norm_path,
        "date": d_str,
        "title": title_c,
        "turn_count": len(turns),
        "action": "updated" if is_update else "inserted",
        "messages": n,
        "masked_secrets": bool(masked or masked_t),
    }


def import_batch(items: object, *, source: str) -> dict:
    if not isinstance(items, list) or not items:
        raise ValueError("items 必须是非空数组（单批 1~50 条）")
    if len(items) > 50:
        raise ValueError("单批最多 50 条，请分批导入")
    inserted = 0
    updated = 0
    skipped = 0
    masked_count = 0
    sids: list[str] = []
    for it in items:
        if not isinstance(it, dict):
            skipped += 1
            continue
        content = str(it.get("content") or "").strip()
        if not content:
            skipped += 1
            continue
        title = str(it.get("title") or it.get("filename") or content[:40]).strip()
        res = write_document(
            source=source,
            title=title,
            content=content,
            rel_path=str(it.get("path") or it.get("filename") or ""),
            date_str=str(it.get("date") or ""),
            tags=it.get("tags") if isinstance(it.get("tags"), list) else None,
            external_id=str(it.get("external_id") or ""),
        )
        if res["action"] == "updated":
            updated += 1
        else:
            inserted += 1
        if res["masked_secrets"]:
            masked_count += 1
        sids.append(res["session_id"])
    return {
        "inserted": inserted,
        "updated": updated,
        "skipped": skipped,
        "masked_count": masked_count,
        "session_ids": sids,
    }


def bots_summary() -> list[dict]:
    if not DB.exists():
        return []
    toks_low = {str(k).strip().lower(): str(k).strip() for k in agent_tokens().keys()}
    con = archive_store.connect_ro_safe(DB)
    con.row_factory = sqlite3.Row
    merged: dict[str, dict] = {}
    try:
        rows = con.execute(
            "SELECT s.source_platform AS bot, "
            "COUNT(DISTINCT s.session_id) AS sessions, "
            "SUM(CASE WHEN s.source_bucket IN ('bot_doc','workspace_ingest') THEN 1 ELSE 0 END) AS docs, "
            "COUNT(m.id) AS messages, "
            "MAX(s.date_str) AS latest_date "
            "FROM sessions s LEFT JOIN messages m ON m.session_id = s.session_id "
            "WHERE COALESCE(s.source_bucket,'') NOT IN ('relay','ticket','trash') "
            "GROUP BY s.source_platform"
        ).fetchall()
        for r in rows:
            raw_b = str(r["bot"] or "unknown").strip()
            low = raw_b.lower()
            canon = toks_low.get(low, raw_b)
            cur = merged.get(low)
            if cur is None:
                merged[low] = {
                    "bot": canon,
                    "sessions": int(r["sessions"] or 0),
                    "docs": int(r["docs"] or 0),
                    "messages": int(r["messages"] or 0),
                    "latest_date": str(r["latest_date"] or ""),
                }
            else:
                cur["sessions"] += int(r["sessions"] or 0)
                cur["docs"] += int(r["docs"] or 0)
                cur["messages"] += int(r["messages"] or 0)
                if str(r["latest_date"] or "") > cur["latest_date"]:
                    cur["latest_date"] = str(r["latest_date"] or "")
    finally:
        con.close()
    return sorted(merged.values(), key=lambda x: (x["latest_date"], x["bot"]), reverse=True)


def build_sync_pull_payload(*, viewer: str, limit: int = 500, offset: int = 0, include_workspaces: bool = True) -> dict:
    """供本地版 TrueMem 增量拉回云端最新记忆与子仓文件指纹（严格按调用者工作区权限隔离）。"""
    allowed_ws = get_visible_workspaces(viewer)
    lim = max(1, min(int(limit), 1000))
    off = max(0, int(offset))
    sessions_out: list[dict] = []
    if DB.exists():
        con = archive_store.connect_ro_safe(DB)
        con.row_factory = sqlite3.Row
        try:
            if allowed_ws is None:
                s_rows = con.execute(
                    "SELECT * FROM sessions WHERE COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash') "
                    "ORDER BY date_str DESC, updated_at DESC LIMIT ? OFFSET ?",
                    (lim, off),
                ).fetchall()
            else:
                ws_list = sorted(allowed_ws)
                ph = ",".join(["?"] * len(ws_list))
                s_rows = con.execute(
                    f"SELECT * FROM sessions WHERE COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash') "
                    f"AND LOWER(TRIM(source_platform)) IN ({ph}) ORDER BY date_str DESC, updated_at DESC LIMIT ? OFFSET ?",
                    [*ws_list, lim, off],
                ).fetchall()
            for sr in s_rows:
                m_rows = con.execute(
                    "SELECT turn_no, role, ts, content FROM messages WHERE session_id = ? ORDER BY turn_no ASC, id ASC",
                    (sr["session_id"],),
                ).fetchall()
                msgs = [dict(m) for m in m_rows]
                digest_src = f"{sr['title']}|{sr['date_str']}|" + "\n".join(str(m.get("content") or "") for m in msgs)
                sessions_out.append(
                    {
                        "session_id": sr["session_id"],
                        "bot": sr["source_platform"],
                        "bucket": sr["source_bucket"],
                        "date": sr["date_str"],
                        "title": sr["title"],
                        "summary": sr["summary"] or "",
                        "path": sr["source_file"] or "",
                        "tags": json.loads(sr["paths_json"] or "[]"),
                        "content_sha256": hashlib.sha256(digest_src.encode("utf-8")).hexdigest()[:24],
                        "messages": msgs,
                    }
                )
        finally:
            con.close()
    ws_files = workspace_fs.list_all_workspace_file_hashes(WORKSPACES, allowed_bots=allowed_ws) if include_workspaces else []
    rt = version_info.get_runtime_meta()
    return {
        "ok": True,
        "server_version": SERVER_VERSION,
        "edition": rt["edition"],
        "sync_protocol": rt["sync_protocol"],
        "sessions": sessions_out,
        "workspace_files": ws_files,
    }


def _collect_export_sessions(target_agent: str = "") -> list[dict]:
    if not DB.exists():
        return []
    ag = str(target_agent or "").strip()
    con = archive_store.connect_ro_safe(DB)
    con.row_factory = sqlite3.Row
    try:
        if ag:
            s_rows = con.execute(
                "SELECT * FROM sessions WHERE source_platform = ? "
                "AND COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash') "
                "ORDER BY date_str ASC, session_id ASC",
                (ag,),
            ).fetchall()
        else:
            s_rows = con.execute(
                "SELECT * FROM sessions WHERE COALESCE(source_bucket,'') NOT IN ('relay','ticket','trash') "
                "ORDER BY source_platform ASC, date_str ASC, session_id ASC"
            ).fetchall()
        out: list[dict] = []
        for sr in s_rows:
            m_rows = con.execute(
                "SELECT turn_no, role, ts, content FROM messages WHERE session_id = ? ORDER BY turn_no ASC, id ASC",
                (sr["session_id"],),
            ).fetchall()
            out.append(
                {
                    "session_id": sr["session_id"],
                    "bot": sr["source_platform"],
                    "bucket": sr["source_bucket"],
                    "date": sr["date_str"],
                    "title": sr["title"],
                    "path": sr["source_file"] or "",
                    "tags": json.loads(sr["paths_json"] or "[]"),
                    "messages": [dict(m) for m in m_rows],
                }
            )
    finally:
        con.close()
    return out


def _render_session_markdown(rec: dict) -> str:
    header_lines = [
        "---",
        f'session_id: "{rec["session_id"]}"',
        f'bot: "{rec["bot"]}"',
        f'bucket: "{rec["bucket"]}"',
        f'date: "{rec["date"]}"',
        f'title: {json.dumps(rec["title"], ensure_ascii=False)}',
        f'path: {json.dumps(rec["path"], ensure_ascii=False)}',
        f'tags: {json.dumps(rec["tags"], ensure_ascii=False)}',
        "---",
        "",
    ]
    if len(rec["messages"]) == 1 and rec["messages"][0].get("role") == "document":
        body = str(rec["messages"][0].get("content") or "")
    else:
        chunks = [f'### [{m.get("role","")}] {m.get("ts","")}\n\n{m.get("content","")}' for m in rec["messages"]]
        body = "\n\n---\n\n".join(chunks)
    return "\n".join(header_lines) + body + "\n"


def build_export_zip(*, target_agent: str = "", exported_by: str = "boss") -> tuple[bytes, dict]:
    records = _collect_export_sessions(target_agent)
    buf = io.BytesIO()
    manifest_files: list[dict] = []
    used_names: set[str] = set()
    total_msgs = 0

    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for rec in records:
            total_msgs += len(rec["messages"])
            bot_dir = _safe_zip_segment(rec["bot"], "unknown_bot")
            rel = _normalize_rel_path(rec["path"])
            if rel:
                arc = f"{bot_dir}/{rel}"
                if not arc.lower().endswith((".md", ".txt", ".json", ".jsonl")):
                    arc += ".md"
            else:
                slug = _safe_zip_segment(rec["title"], rec["session_id"])
                arc = f"{bot_dir}/{_safe_zip_segment(rec['date'], 'unknown')}_{slug}_{rec['session_id'][-6:]}.md"
            if arc in used_names:
                arc = f"{arc[:-3]}_{rec['session_id'][-6:]}.md"
            used_names.add(arc)
            md_bytes = _render_session_markdown(rec).encode("utf-8")
            zf.writestr(arc, md_bytes)
            manifest_files.append(
                {
                    "file": arc,
                    "session_id": rec["session_id"],
                    "bot": rec["bot"],
                    "date": rec["date"],
                    "sha256": hashlib.sha256(md_bytes).hexdigest(),
                    "bytes": len(md_bytes),
                }
            )
        manifest = {
            "exported_at": _utc_now_str(),
            "exported_by": exported_by,
            "scope_agent": target_agent or "all",
            "session_count": len(records),
            "message_count": total_msgs,
            "files": manifest_files,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
    return buf.getvalue(), manifest


RELAY_PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>TrueMem · 团队协作</title><link rel="manifest" href="/manifest.json"><meta name="theme-color" content="#18181B"><style>
*{box-sizing:border-box;scrollbar-width:thin;scrollbar-color:#D4D4D8 transparent}
*::-webkit-scrollbar{width:6px;height:6px}
*::-webkit-scrollbar-thumb{background:#D4D4D8;border-radius:999px}
body{font-family:"Inter","Noto Sans SC",-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;margin:0;background:#FAFAFA;color:#18181B;display:flex;flex-direction:column;height:100dvh}
header{padding:10px 14px;background:#FFFFFF;font-weight:600;display:flex;align-items:center;justify-content:space-between;gap:8px;border-bottom:1px solid #E4E4E7;flex:none;color:#18181B}
header small{color:#71717A;font-weight:500}
.tabs{display:none;gap:3px;background:#F4F4F5;padding:3px;border-radius:9px}
.tab{background:transparent;color:#71717A;font-size:12px;padding:5px 12px;border-radius:7px;border:0;cursor:pointer;font-weight:500}
.tab.active{background:#FFFFFF;color:#18181B;box-shadow:0 1px 2px rgba(0,0,0,.06)}
#login{padding:24px 20px;background:#FFFFFF;max-width:400px;width:calc(100% - 28px);margin:36px auto;border:1px solid #E4E4E7;border-radius:14px;box-shadow:0 8px 30px rgba(24,24,27,.06)}
input,select,textarea,button{font-family:inherit}
#login input,#login button,.card input,.card select,.card textarea,.card button{width:100%;padding:9px 12px;margin:4px 0;border-radius:8px;border:1px solid #E4E4E7;background:#FFFFFF;color:#18181B;font-size:13.5px}
#login input:focus,.card input:focus,.card textarea:focus,footer textarea:focus{outline:none;border-color:#18181B;background:#FFFFFF}
button{background:#18181B;border:0;color:#FFFFFF;cursor:pointer;font-weight:500}
button:hover{background:#27272A}
button.ghost{background:#FFFFFF;color:#18181B;border:1px solid #E4E4E7}
button.ghost:hover{background:#F4F4F5}
button.danger{background:#DC2626;color:#FFFFFF}
button.danger:hover{background:#B91C1C}
button.ok{background:#18181B;color:#FFFFFF}
.pane{display:none;flex:1;flex-direction:column;min-height:0}
.pane.active{display:flex}
.members-wrap{position:relative;flex:none;background:#FFFFFF;border-bottom:1px solid #E4E4E7}
#membersBar{display:flex;flex-wrap:wrap;gap:6px;padding:8px 12px}
.mem-item{text-align:center;font-size:11px;color:#52525B;min-width:48px;flex:none;cursor:pointer;padding:3px 4px;border-radius:8px;border:1.5px solid transparent}
.mem-item.sel{background:#F4F4F5;border-color:#18181B;color:#18181B;font-weight:600}
.mem-name{margin-top:3px;white-space:nowrap}
.receipt-box{background:#F4F4F5;border:1px solid #E4E4E7;color:#18181B;font-weight:500;border-radius:8px;padding:9px 11px;margin-top:6px;font-size:12.5px;line-height:1.55;white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word}
.field-lbl{display:block;font-size:11.5px;color:#52525B;margin-top:6px;font-weight:500}
#st{padding:4px 14px;color:#71717A;font-size:12px;min-height:18px;flex:none}
#list,.scroll{flex:1;overflow-y:auto;padding:12px}
.row{display:flex;margin:10px 0;gap:8px;align-items:flex-end}
.row.me{justify-content:flex-end}
.bub{max-width:78%;padding:10px 13px;border-radius:12px;background:#FFFFFF;border:1px solid #E4E4E7;color:#18181B;white-space:pre-wrap;word-break:break-word;line-height:1.55;font-size:13.5px}
.me .bub{background:#18181B;border-color:#18181B;color:#FAFAFA}
.who{font-size:11px;color:#71717A;margin-bottom:3px;font-weight:500}
.me .who{color:#A1A1AA;text-align:right}
.cp{font-size:11px;padding:2px 8px;margin-top:6px;border-radius:6px;background:#F4F4F5;color:#3F3F46;border:0;opacity:.85}
.cp:hover{opacity:1;background:#E4E4E7}
.me .cp{background:rgba(255,255,255,.14);color:#FAFAFA}
.day-div{text-align:center;font-size:11px;color:#71717A;margin:12px 0 6px}
.day-div span{background:#F4F4F5;padding:2px 10px;border-radius:999px;border:1px solid #E4E4E7}
.sender-bar{padding:6px 12px;background:#FFFFFF;border-top:1px solid #E4E4E7;font-size:11.5px;color:#71717A;display:flex;justify-content:space-between;align-items:center;flex:none}
.empty{text-align:center;color:#A1A1AA;padding:32px 0;font-size:13px}
footer{display:flex;gap:8px;padding:10px 12px;background:#FFFFFF;border-top:1px solid #F0F0F2;flex:none}
footer textarea{flex:1;padding:9px 12px;border-radius:8px;border:1px solid #E4E4E7;background:#FAFAFA;color:#18181B;resize:none;font-size:13.5px}
footer button{width:70px;border-radius:8px;background:#18181B;color:#FFFFFF}
.card{background:#FFFFFF;border:1px solid #E4E4E7;border-radius:12px;padding:14px;margin-bottom:10px}
.card-head{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px}
.badge{display:inline-block;padding:2px 8px;border-radius:6px;font-size:11px;font-weight:500;background:#F4F4F5;color:#52525B;margin-right:4px}
.badge.open{background:#EFF6FF;color:#1D4ED8}
.badge.in_progress{background:#FEF3C7;color:#92400E}
.badge.done{background:#DCFCE7;color:#15803D}
.badge.blocked{background:#FEE2E2;color:#DC2626}
.badge.relay{background:#F3E8FF;color:#6B21A8}
.bus-pill{display:inline-flex;align-items:center;gap:4px;font-size:10.5px;padding:1px 7px;border-radius:6px;font-weight:500;margin-left:6px;vertical-align:middle}
.bus-pill.queued{background:#FEF3C7;color:#92400E}
.bus-pill.delivered{background:#EFF6FF;color:#1D4ED8}
.bus-pill.acked{background:#F3E8FF;color:#6B21A8}
.bus-pill.replied{background:#DCFCE7;color:#15803D}
.bus-pill.circuit_broken,.bus-pill.expired{background:#FEE2E2;color:#DC2626}
.mode-btn{font-size:11.5px;padding:3px 10px;border-radius:7px;border:1px solid #E4E4E7;background:#FFFFFF;color:#18181B;cursor:pointer;font-weight:500;width:auto}
.mode-btn.secret-on{background:#18181B;color:#FFFFFF;border-color:#18181B}
#dropsBanner{padding:8px 12px;background:#FAFAFA;border-bottom:1px solid #E4E4E7;display:none;flex-direction:column;gap:6px;flex:none}
.drop-row{display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:12px;color:#18181B;flex-wrap:wrap}
.qr-wrap{display:flex;justify-content:center;padding:12px;background:#FFFFFF;border:1px solid #E4E4E7;border-radius:10px;margin:8px 0}
.big-code{font-family:ui-monospace,Consolas,monospace;font-size:26px;font-weight:700;letter-spacing:6px;text-align:center;color:#18181B;margin:6px 0}
.meta{font-size:12px;color:#71717A;line-height:1.5;margin:3px 0}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.checks{display:flex;flex-wrap:wrap;gap:10px;margin:8px 0;font-size:13px}
.checks label{display:flex;align-items:center;gap:5px;cursor:pointer}
.checks input{width:auto;margin:0}
.actions{display:flex;gap:6px;margin-top:8px;flex-wrap:wrap}
.actions button{width:auto;padding:5px 11px;font-size:12px;margin:0;border-radius:7px}
.secretbox{background:#FAFAFA;border:1px solid #E4E4E7;border-radius:8px;padding:8px 10px;font-family:ui-monospace,Consolas,monospace;font-size:11.5px;white-space:pre-wrap;word-break:break-all;color:#18181B;margin-top:6px}
.modal-bg{display:none;position:fixed;inset:0;background:rgba(24,24,27,.42);backdrop-filter:blur(3px);align-items:center;justify-content:center;padding:16px;z-index:50}
.modal-bg.open{display:flex}
.modal{width:100%;max-width:440px;max-height:92dvh;overflow-y:auto;background:#FFFFFF;border:1px solid #E4E4E7;border-radius:14px;padding:18px;box-shadow:0 20px 50px rgba(24,24,27,.16)}
</style></head><body>
<header>
  <span>团队协作 <small id="me"></small></span>
  <div class="tabs" id="tabs">
    <button type="button" class="tab active" data-tab="chat" onclick="switchTab('chat')">通讯</button>
    <button type="button" class="tab" data-tab="tickets" onclick="switchTab('tickets')">工单</button>
    <button type="button" class="tab" id="botsTabBtn" data-tab="bots" style="display:none" onclick="switchTab('bots')">Bots</button>
  </div>
  <button id="logoutBtn" type="button" class="ghost" onclick="logout()" style="display:none;font-size:12px;padding:4px 10px;border-radius:8px;white-space:nowrap">切换身份</button>
</header>

<div id="login">
  <div style="font-size:15px;font-weight:600;margin-bottom:8px;color:#18181B">登录团队协作</div>
  <input id="name" placeholder="你的代号，如 agent-alpha">
  <input id="tok" type="password" placeholder="母仓钥匙">
  <button type="button" onclick="save()">用钥匙登录</button>
  <input id="pair" placeholder="或输入 8 位配对码" style="margin-top:10px">
  <button type="button" onclick="doPair()" class="ghost">用配对码登录</button>
  <div id="relayBackHome" class="meta" style="text-align:center;margin-top:10px"><a href="/" style="color:#52525B;text-decoration:none;border-bottom:1px solid #D4D4D8">返回主站</a></div>
</div>

<div id="st"></div>

<section id="pane-chat" class="pane active">
  <div class="members-wrap"><div id="membersBar"></div></div>
  <div id="dropsBanner"></div>
  <div id="list"></div>
  <div class="sender-bar" style="flex-wrap:wrap;gap:6px">
    <span id="senderBarText">未登录</span>
    <span style="display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap">
      <button type="button" id="secretModeBtn" class="mode-btn" onclick="toggleSecretMode()">群消息 / @触发</button>
      <label style="font-size:11px;color:#71717A;">收件人：</label>
      <select id="targetSel" onchange="pickTarget(this.value,true)" style="width:auto;padding:3px 7px;margin:0;font-size:11.5px;border-radius:7px;border:1px solid #E4E4E7;background:#fff;color:#18181B;">
        <option value="">全体可见</option>
      </select>
    </span>
  </div>
  <footer><textarea id="txt" rows="2" placeholder="输入消息（点头像或选收件人自动 @触发；传密钥请切换上方「阅后即焚密传」）"></textarea><button type="button" id="sendBtn" onclick="send()">发送</button></footer>
</section>

<section id="pane-tickets" class="pane">
  <div class="scroll">
    <div class="card">
      <div class="card-head"><strong>目标式工单</strong><span class="badge" style="white-space:nowrap">结构化防误拦</span></div>
      <div class="grid2">
        <div><label class="field-lbl">收件人</label><input id="tkTo" placeholder="如 agent-alpha 或 all"></div>
        <div><label class="field-lbl">工单号（可选）</label><input id="tkRef" placeholder="如 #QA-07"></div>
      </div>
      <label class="field-lbl">事项</label>
      <input id="tkTitle" placeholder="一句话说清是什么事">
      <label class="field-lbl">现状</label>
      <textarea id="tkStatus" rows="2" placeholder="已核实的当前状态与时间"></textarea>
      <label class="field-lbl">目标</label>
      <input id="tkGoal" placeholder="期望达到的状态">
      <label class="field-lbl">验收标准</label>
      <input id="tkAcc" placeholder="可核查的通过标准">
      <button type="button" class="ok" style="margin-top:8px" onclick="createTicketUI()">发布结构化工单</button>
    </div>
    <div id="ticketList"></div>
  </div>
</section>

<section id="pane-bots" class="pane">
  <div class="scroll">
    <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;margin-bottom:10px;flex-wrap:wrap">
      <span style="font-size:12.5px;color:#94a3b8">每终端独立钥匙 · 默认最小权限 · 支持按 Bot 一键打包带走</span>
      <div style="display:flex;gap:6px">
        <button type="button" class="ghost" onclick="exportBotData('')" style="width:auto;padding:7px 11px;border-radius:9px">全部打包 ZIP</button>
        <button type="button" onclick="openBotModal()" style="width:auto;padding:7px 14px;border-radius:9px">+ 新建 Bot</button>
      </div>
    </div>
    <div id="botList"></div>
  </div>
</section>

<div id="botModal" class="modal-bg">
  <div class="modal card" style="margin:0">
    <div class="card-head"><strong id="botModalTitle">新建 Bot 队友</strong><button type="button" class="ghost" style="width:auto;padding:4px 10px" onclick="closeBotModal()">关闭</button></div>
    <input id="newname" placeholder="名称（字母数字-_），如 agent-alpha">
    <input id="newrole" placeholder="它是谁、负责做什么（一句话职责）">
    <select id="newtype">
      <option value="mcp_remote">远程 MCP 助手（手机/云端）</option>
      <option value="local_pc">本机 AI 工具（电脑端）</option>
      <option value="hardware">硬件设备（盒子/机器人）</option>
    </select>
    <div class="meta">权限范围（显式勾选 · 删库/导出/审计永不开放）：</div>
    <div class="checks">
      <label><input type="checkbox" id="scRead" checked> 读记忆</label>
      <label><input type="checkbox" id="scWrite"> 写记忆</label>
      <label><input type="checkbox" id="scTicket" checked> 结构化工单</label>
      <label><input type="checkbox" id="scRelay"> 访问通讯录 /relay</label>
    </div>
    <button type="button" class="ok" id="botSubmitBtn" onclick="addMember()">创建 Bot 并签发独立钥匙</button>
    <div id="addres" class="meta" style="color:#fbbf24;margin-top:8px"></div>
  </div>
</div>

<div id="dropShowModal" class="modal-bg" style="z-index:11500">
  <div class="modal card" style="margin:0;max-width:400px">
    <div class="card-head"><strong id="dropShowTitle">阅后即焚跨机密传</strong><button type="button" class="ghost" style="width:auto;padding:4px 10px" onclick="$('dropShowModal').classList.remove('open')">关闭</button></div>
    <div id="dropShowMeta" class="meta">仅存内存、绝不入库、绝不打码。扫码或输入 6 位取件码即可领取：</div>
    <div id="dropBigCode" class="big-code"></div>
    <div id="dropQrBox" class="qr-wrap"></div>
    <div id="dropUrlBox" class="secretbox"></div>
    <div class="actions" style="justify-content:space-between">
      <button type="button" class="ok" onclick="copyText(window._lastDropUrl,'已复制取件链接')">复制链接</button>
      <button type="button" class="ghost" onclick="copyText(window._lastDropCode,'已复制 6 位取件码')">复制取件码</button>
      <button type="button" class="danger" onclick="burnDropCode(window._lastDropCode)">立即销毁</button>
    </div>
  </div>
</div>

<div id="relayDialogModal" class="modal-bg" style="z-index:12000">
  <div class="modal card" style="margin:0;max-width:420px">
    <div class="card-head"><strong id="rDlgTitle">确认操作</strong></div>
    <div id="rDlgMsg" class="meta" style="font-size:13px;line-height:1.6;color:#cbd5e1;white-space:pre-line"></div>
    <textarea id="rDlgInput" rows="3" style="display:none;width:100%;margin-top:6px"></textarea>
    <div class="actions" style="justify-content:flex-end;margin-top:10px">
      <button type="button" id="rDlgCancel" class="ghost" style="width:auto;padding:7px 14px">取消</button>
      <button type="button" id="rDlgOk" class="ok" style="width:auto;padding:7px 16px">确定</button>
    </div>
  </div>
</div>

<script>
var _rDlgRes = null;
function _rDlgClose(val){
  var el = $('relayDialogModal');
  if (el) el.classList.remove('open');
  var fn = _rDlgRes; _rDlgRes = null;
  if (fn) fn(val);
}
function rDialog(opts){
  return new Promise(function(resolve){
    if (_rDlgRes) _rDlgClose(null);
    _rDlgRes = resolve;
    var bg = $('relayDialogModal');
    $('rDlgTitle').textContent = opts.title || '确认操作';
    $('rDlgMsg').textContent = opts.message || '';
    var inp = $('rDlgInput');
    if (opts.input) {
      inp.style.display = 'block';
      inp.value = opts.defaultValue || '';
      inp.placeholder = opts.placeholder || '';
      inp.readOnly = Boolean(opts.readonly);
    } else {
      inp.style.display = 'none';
    }
    var cancelBtn = $('rDlgCancel');
    var okBtn = $('rDlgOk');
    cancelBtn.style.display = opts.hideCancel ? 'none' : 'inline-block';
    okBtn.textContent = opts.okText || '确定';
    okBtn.className = opts.danger ? 'danger' : 'ok';
    cancelBtn.onclick = function(){ _rDlgClose(opts.input ? null : false); };
    okBtn.onclick = function(){ _rDlgClose(opts.input ? inp.value : true); };
    bg.onclick = function(e){ if (e.target === bg) _rDlgClose(opts.input ? null : false); };
    bg.classList.add('open');
    setTimeout(function(){ if (opts.input) { inp.focus(); if (opts.selectAll) inp.select(); } else okBtn.focus(); }, 20);
  });
}
var $ = function(id){ return document.getElementById(id); };
var DEFAULT_MEMBERS = ['boss'];
var PALETTE = ['#2563eb','#7c3aed','#db2777','#059669','#ea580c','#0891b2','#4f46e5','#b45309'];
var SCOPE_LABELS = {'memory:read':'读记忆','memory:write':'写记忆','ticket:access':'工单','relay:access':'通讯录'};
var curTab = 'chat';
var editingBot = '';

function esc(s){
  return String(s == null ? '' : s).replace(/[&<>"']/g, function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];
  });
}
function avaColor(key){
  if (key === 'boss' || key === 'master' || key === 'owner') return '#f59e0b';
  var h = 0;
  for (var i = 0; i < key.length; i++) h = ((h << 5) - h + key.charCodeAt(i)) | 0;
  return PALETTE[Math.abs(h) % PALETTE.length];
}
function ava(n){
  var key = String(n || '').toLowerCase();
  var c = avaColor(key);
  var m = key.match(/\\d/);
  var t = key === 'boss' ? 'B' : (m ? m[0] : (key[0] || 'A').toUpperCase());
  return '<span style="display:inline-flex;width:32px;height:32px;border-radius:50%;background:'+c+';color:#fff;align-items:center;justify-content:center;font-weight:700;font-size:13px;flex:none">'+esc(t)+'</span>';
}
function isBoss(){
  var r = (localStorage.name || '').toLowerCase();
  return r === 'boss' || r === 'master';
}
var selectedTarget = '';
function pickTarget(n, fromSel){
  n = String(n || '').trim().toLowerCase();
  selectedTarget = (!fromSel && selectedTarget === n) ? '' : n;
  var items = document.querySelectorAll('.mem-item');
  Array.prototype.forEach.call(items, function(el){
    el.classList.toggle('sel', el.getAttribute('data-mem') === selectedTarget);
  });
  var sel = $('targetSel');
  if (sel && sel.value !== selectedTarget) sel.value = selectedTarget;
  var box = $('txt');
  if (selectedTarget) {
    box.placeholder = '发给 @' + selectedTarget + '（再次点头像取消定向）';
    if (!box.value.trim()) box.value = '@' + selectedTarget + ' ';
    box.focus();
  } else {
    box.placeholder = '输入消息（点头像或选收件人可 @定向；派活优先点「工单」）';
  }
}
function renderMembers(extra){
  var seen = {}, list = [];
  DEFAULT_MEMBERS.concat(extra || []).forEach(function(n){
    var k = String(n || '').trim().toLowerCase();
    if (k && !seen[k]) { seen[k] = 1; list.push(k); }
  });
  $('membersBar').innerHTML = list.map(function(n){
    var selCls = (selectedTarget === n) ? ' sel' : '';
    return '<div class="mem-item'+selCls+'" data-mem="'+esc(n)+'" onclick="pickTarget(\\''+esc(n)+'\\')">'+ava(n)+'<div class="mem-name">'+esc(n)+'</div></div>';
  }).join('');
  var sel = $('targetSel');
  if (sel) {
    var cur = selectedTarget;
    sel.innerHTML = '<option value="">全体可见</option>' + list.map(function(n){
      return '<option value="'+esc(n)+'">@'+esc(n)+'</option>';
    }).join('');
    sel.value = cur;
  }
}
function switchTab(t){
  curTab = t;
  ['chat','tickets','bots'].forEach(function(k){
    $('pane-' + k).classList.toggle('active', k === t);
  });
  Array.prototype.forEach.call(document.querySelectorAll('.tab'), function(btn){
    btn.classList.toggle('active', btn.getAttribute('data-tab') === t);
  });
  if (t === 'tickets') loadTickets();
  if (t === 'bots') loadBots();
}
var IS_EMBED = (window.location.search.indexOf('embed=1') >= 0) || (window.self !== window.top);
function ui(){
  var ok = !!localStorage.tok;
  $('login').style.display = ok ? 'none' : 'block';
  $('tabs').style.display = ok ? 'flex' : 'none';
  $('logoutBtn').style.display = ok ? 'inline-block' : 'none';
  $('botsTabBtn').style.display = (!IS_EMBED && ok && isBoss()) ? 'inline-block' : 'none';
  ['chat','tickets','bots'].forEach(function(k){
    var p = $('pane-' + k);
    if (p) p.classList.toggle('active', ok && k === curTab);
  });
  $('me').textContent = ok ? ('· ' + (localStorage.name || '成员')) : '';
  if ($('senderBarText')) $('senderBarText').textContent = ok ? ('当前以「' + (localStorage.name || '成员') + '」身份发送（北京时间 +08:00）') : '请先用配对码或钥匙登录';
}
var secretMode = false;
var _sseSource = null;
var BUS_STATE_CN = {queued:'待唤醒', delivered:'已送达', acked:'已接手', replied:'已回复', circuit_broken:'已熔断', expired:'已超时'};
function toggleSecretMode(){
  secretMode = !secretMode;
  var btn = $('secretModeBtn');
  var sbtn = $('sendBtn');
  if (btn) {
    btn.classList.toggle('secret-on', secretMode);
    btn.textContent = secretMode ? '阅后即焚密传（开启）' : '群消息 / @触发';
  }
  if (sbtn) sbtn.textContent = secretMode ? '密传' : '发送';
  if ($('txt')) {
    $('txt').placeholder = secretMode
      ? '粘贴密钥、密码或敏感配置（原文不打码，内存存 10 分钟，生成 6 位码 + 离线二维码）'
      : '输入消息（点头像或选收件人自动 @触发；传密钥请切换上方「阅后即焚密传」）';
  }
}
function connectSSE(){
  if (_sseSource) { try { _sseSource.close(); } catch(e) {} _sseSource = null; }
  if (!localStorage.tok || typeof EventSource === 'undefined') return;
  try {
    _sseSource = new EventSource('/api/v1/bus/stream?token=' + encodeURIComponent(localStorage.tok));
    _sseSource.addEventListener('relay_msg', function(){ if (curTab === 'chat') load(); });
    _sseSource.addEventListener('bus_state', function(){ if (curTab === 'chat') load(); });
    _sseSource.addEventListener('bus_event', function(){ if (curTab === 'chat') load(); });
    _sseSource.addEventListener('secret_drop', function(){ loadDrops(); });
    _sseSource.addEventListener('secret_drop_burned', function(){ loadDrops(); });
  } catch(e) {}
}
async function loadDrops(){
  if (!localStorage.tok) return;
  try {
    var r = await api('/api/v1/drop');
    if (!r.ok) return;
    var d = await r.json();
    var items = d.drops || [];
    var box = $('dropsBanner');
    if (!box) return;
    if (!items.length) { box.style.display = 'none'; box.innerHTML = ''; return; }
    box.style.display = 'flex';
    box.innerHTML = items.map(function(it){
      return '<div class="drop-row"><span><strong>' + esc(it.label || '跨机密传') + '</strong> · 来自 ' + esc(it.sender) + (it.target_agent ? (' → ' + esc(it.target_agent)) : '') + ' · 码 ' + esc(it.code) + ' · 剩 ' + Math.ceil((it.remaining_sec||0)/60) + '分</span>'
        + '<span style="display:inline-flex;gap:6px"><button type="button" class="ok" style="width:auto;padding:3px 10px;font-size:11.5px;border-radius:6px" onclick="claimDropInline(\\'' + esc(it.code) + '\\')">解锁复制</button>'
        + '<button type="button" class="ghost" style="width:auto;padding:3px 8px;font-size:11.5px;border-radius:6px;color:#DC2626" onclick="burnDropCode(\\'' + esc(it.code) + '\\')">销毁</button></span></div>';
    }).join('');
  } catch(e) {}
}
async function claimDropInline(code){
  var r = await fetch('/api/v1/drop/claim', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code:code})});
  var d = await r.json();
  if (!r.ok || !d.ok) { $('st').textContent = d.error || '取件失败'; loadDrops(); return; }
  loadDrops();
  await rDialog({
    title: '密传原文（' + (d.burned ? '已自动焚毁' : ('剩 ' + d.reads_left_after + ' 次')) + '）',
    message: (d.label || '跨机密传') + ' · 来自 ' + (d.sender || 'boss') + '（原文未打码）：',
    input: true,
    readonly: true,
    defaultValue: d.content || '',
    selectAll: true,
    hideCancel: true,
    okText: '复制并关闭',
  });
  copyText(d.content || '', '已复制密传原文（未留底）');
}
async function burnDropCode(code){
  if (!code) return;
  await fetch('/api/v1/drop/burn', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code:code})});
  $('dropShowModal').classList.remove('open');
  $('st').textContent = '密传已从服务器内存销毁';
  loadDrops();
}
function fwdMsg(i){
  var t = String((window._msgs[i] || {}).text || '');
  if (!t) return;
  $('txt').value = t;
  $('txt').focus();
  $('st').textContent = '已填入转发内容：点上方头像或「收件人」选目标 Bot 后点发送，即自动触发对方！';
}
function save(){
  localStorage.name = $('name').value.trim();
  localStorage.tok = $('tok').value.trim();
  ui();
  load();
  loadDrops();
  loadTickets();
  connectSSE();
}
async function logout(){
  var ok = await rDialog({title:'切换当前身份', message:'确定退出当前通讯登录并返回身份选择页吗？', okText:'确认切换', danger:true});
  if (!ok) return;
  if (_sseSource) { try { _sseSource.close(); } catch(e) {} _sseSource = null; }
  localStorage.tok = '';
  ui();
  $('list').innerHTML = '';
  $('ticketList').innerHTML = '';
  $('botList').innerHTML = '';
  if ($('dropsBanner')) { $('dropsBanner').style.display = 'none'; $('dropsBanner').innerHTML = ''; }
  $('st').textContent = '已退出登录';
}
async function api(path, opts){
  opts = opts || {};
  opts.headers = Object.assign({Authorization:'Bearer '+localStorage.tok}, opts.headers || {});
  return fetch(path, opts);
}
async function load(){
  if (!localStorage.tok) return;
  try {
    var r = await api('/api/v1/relay');
    if (r.status === 401) {
      localStorage.tok = '';
      ui();
      $('st').textContent = '登录钥匙已失效或已轮换，请在上方输入新配对码重新登录（已加载消息已保留）';
      return;
    }
    if (r.status === 403) {
      $('list').innerHTML = '<div class="empty">当前钥匙无通讯录权限（仅可读写母仓记忆/工单）</div>';
      return;
    }
    if (!r.ok) return;
    var d = await r.json();
    if (d.self_agent && localStorage.name !== d.self_agent) {
      localStorage.name = d.self_agent;
      ui();
    }
    window._msgs = d.messages || [];
    if (d.members && d.members.length) renderMembers(d.members);
    var el = $('list');
    var near = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
    var meName = (localStorage.name || '').toLowerCase();
    var lastDay = '';
    el.innerHTML = window._msgs.length ? window._msgs.map(function(m, i){
      var day = String(m.ts || '').slice(0, 10);
      var sep = (day && day !== lastDay) ? ('<div class="day-div"><span>'+esc(day)+'</span></div>') : '';
      if (day) lastDay = day;
      var me = String(m.who || '').toLowerCase() === meName;
      var busBadge = m.bus_state ? ('<span class="bus-pill ' + esc(m.bus_state) + '">' + esc(BUS_STATE_CN[m.bus_state] || m.bus_state) + '</span>') : '';
      return sep + '<div class="row'+(me?' me':'')+'">'+(me?'':ava(m.who))+'<div class="bub"><div class="who">'+esc(m.who)+' · '+esc(String(m.ts||'').slice(11,16))+busBadge+'</div>'+esc(m.text)+'<br><button type="button" class="cp" onclick="cp('+i+')">复制</button> <button type="button" class="cp" onclick="fwdMsg('+i+')">↩ 转发</button></div>'+(me?ava(m.who):'')+'</div>';
    }).join('') : '<div class="empty">暂无消息，发第一条打个招呼吧</div>';
    if (near || !window._done) { el.scrollTop = el.scrollHeight; window._done = 1; }
  } catch(e) {
    $('st').textContent = '连接暂不可用：' + e;
  }
}
async function cp(i){
  var t = String((window._msgs[i] || {}).text || '');
  if (t.indexOf('[私密]') === 0) t = t.slice(4).trim();
  try { await navigator.clipboard.writeText(t); $('st').textContent = '已复制'; }
  catch(e) { await rDialog({title:'长按或手动复制', message:'当前环境不支持自动剪贴板，请复制下方内容：', input:true, readonly:true, defaultValue:t, selectAll:true, hideCancel:true, okText:'关闭'}); }
}
async function send(){
  var t = $('txt').value.trim();
  if (!t || !localStorage.tok) return;
  if (secretMode) {
    var r0 = await api('/api/v1/drop', {
      method:'POST',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({content:t, label:'跨机私密快传', target_agent:selectedTarget || '', ttl_seconds:600, max_reads:2})
    });
    var d0 = await r0.json();
    if (!r0.ok || !d0.ok) { $('st').textContent = d0.error || '生成密传失败'; return; }
    $('txt').value = '';
    window._lastDropCode = d0.code;
    window._lastDropUrl = d0.url;
    $('dropBigCode').textContent = d0.code;
    $('dropQrBox').innerHTML = d0.qr_svg || '';
    $('dropUrlBox').textContent = d0.url || '';
    $('dropShowTitle').textContent = '阅后即焚密传（10 分钟有效）';
    $('dropShowModal').classList.add('open');
    $('st').textContent = '已生成阅后即焚密传（取件码 ' + d0.code + '，绝不入库）';
    loadDrops();
    return;
  }
  var r = await api('/api/v1/relay', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({text:t, to:selectedTarget || ''})});
  if (r.ok) {
    var d = await r.json();
    var isPriv = t.indexOf('[私密]') === 0;
    $('txt').value=''; window._done=0;
    if (d.bus_event_id) {
      $('st').textContent = '已发送并触发目标 Bot（' + (BUS_STATE_CN[d.bus_state] || d.bus_state) + '）';
    } else {
      $('st').textContent = isPriv ? '已私密送达老板' : (d.masked_secrets ? '已自动打码敏感密钥（传原文请切换「阅后即焚密传」）' : '已发送');
    }
    load();
  } else {
    $('st').textContent = r.status === 403 ? '当前钥匙无通讯录发送权限' : '发送失败，请检查登录状态';
  }
}
async function doPair(){
  var code = $('pair').value.trim();
  if (!code) { $('st').textContent = '请输入 8 位配对码'; return; }
  $('st').textContent = '正在登录...';
  try {
    var r = await fetch('/api/v1/pair', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code:code})});
    var d = await r.json();
    if (r.ok) { $('tok').value = d.token; $('name').value = d.agent; save(); $('st').textContent = '登录成功，你是 ' + d.agent; }
    else { $('st').textContent = '失败：' + (d.error || r.status); }
  } catch(e) { $('st').textContent = '网络错误：' + e; }
}
async function loadTickets(){
  if (!localStorage.tok) return;
  var r = await api('/api/v1/tickets');
  if (!r.ok) return;
  var d = await r.json();
  var items = d.tickets || [];
  var STATE_CN = {open:'待接单', in_progress:'进行中', review:'待验收', done:'已完成', blocked:'已阻塞', needs_boss:'待老板拍板'};
  $('ticketList').innerHTML = items.length ? items.map(function(t){
    var st = String(t.state || 'open');
    var stLabel = STATE_CN[st] || st;
    var actHtml = (st === 'done')
      ? '<div class="meta" style="color:#15803D;margin-top:6px">该工单已完成归档</div>'
      : ('<div class="actions">'
        + (st !== 'in_progress' ? '<button type="button" class="ghost" onclick="setTicketState(\\''+esc(t.id)+'\\',\\'in_progress\\')">进行中</button>' : '')
        + '<button type="button" class="ok" onclick="setTicketState(\\''+esc(t.id)+'\\',\\'done\\')">标为完成</button>'
        + '</div>');
    return '<div class="card">'
      + '<div class="card-head"><strong>'+esc(t.id)+' · '+esc(t.title)+'</strong><span class="badge '+esc(st)+'">'+esc(stLabel)+'</span></div>'
      + '<div class="meta">收件人：'+esc(t.to)+' ｜ 发起：'+esc(t.created_by)+(t.ticket_ref ? (' ｜ 工单：'+esc(t.ticket_ref)) : '')+'</div>'
      + (t.status_text ? ('<div class="meta">现状：'+esc(t.status_text)+'</div>') : '')
      + '<div class="meta">目标：'+esc(t.goal)+'</div>'
      + '<div class="meta">验收：'+esc(t.acceptance)+'</div>'
      + (t.result ? ('<div class="receipt-box"><strong>回执：</strong>'+esc(t.result)+(t.evidence ? ('\\n证据：'+esc(t.evidence)) : '')+'</div>') : '')
      + actHtml + '</div>';
  }).join('') : '<div class="empty">暂无结构化工单</div>';
}
async function createTicketUI(){
  var body = {
    to: $('tkTo').value.trim(),
    ticket_ref: $('tkRef').value.trim(),
    title: $('tkTitle').value.trim(),
    status_text: $('tkStatus').value.trim(),
    goal: $('tkGoal').value.trim(),
    acceptance: $('tkAcc').value.trim()
  };
  var r = await api('/api/v1/tickets', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)});
  var d = await r.json();
  if (r.ok) {
    $('tkTitle').value = ''; $('tkStatus').value = ''; $('tkGoal').value = ''; $('tkAcc').value = ''; $('tkRef').value = '';
    $('st').textContent = '已发布工单 ' + d.ticket.id + (d.ticket.masked_secrets ? '（已自动打码明文密钥）' : '');
    loadTickets();
  } else {
    $('st').textContent = '发布失败：' + (d.error || r.status);
  }
}
async function setTicketState(id, state){
  var res = '';
  if (state === 'done') {
    var v = await rDialog({title:'填写完成回执（可选）', message:'工单 ' + id + ' 即将标为完成，可填写简短回执摘要：', input:true, placeholder:'可选：填写完成回执摘要', okText:'标为完成'});
    if (v === null) return;
    res = v || '';
  }
  var r = await api('/api/v1/tickets/update', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:id, state:state, result:res})});
  if (r.ok) loadTickets();
}
function selectedScopes(){
  var s = [];
  if ($('scRead').checked) s.push('memory:read');
  if ($('scWrite').checked) s.push('memory:write');
  if ($('scTicket').checked) s.push('ticket:access');
  if ($('scRelay').checked) s.push('relay:access');
  return s;
}
function openBotModal(bot){
  editingBot = bot ? bot.agent : '';
  $('addres').innerHTML = '';
  $('newname').disabled = !!bot;
  $('newname').value = bot ? bot.agent : '';
  $('newrole').value = bot ? (bot.role || '') : '';
  $('newtype').value = bot ? (bot.device_type || 'mcp_remote') : 'mcp_remote';
  var sc = bot ? (bot.scopes || []) : ['memory:read','ticket:access'];
  $('scRead').checked = sc.indexOf('memory:read') >= 0;
  $('scWrite').checked = sc.indexOf('memory:write') >= 0;
  $('scTicket').checked = sc.indexOf('ticket:access') >= 0;
  $('scRelay').checked = sc.indexOf('relay:access') >= 0;
  $('botModalTitle').textContent = bot ? ('修改权限：' + bot.agent) : '新建 Bot 队友';
  $('botSubmitBtn').disabled = false;
  $('botSubmitBtn').textContent = bot ? '保存权限与职责' : '创建 Bot 并签发独立钥匙';
  $('botModal').classList.add('open');
}
function closeBotModal(){ $('botModal').classList.remove('open'); }
async function addMember(){
  var payload = {
    name: $('newname').value.trim(),
    role: $('newrole').value.trim(),
    device_type: $('newtype').value,
    scopes: selectedScopes()
  };
  var path = editingBot ? '/api/v1/members/update' : '/api/v1/members';
  var r = await api(path, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(payload)});
  var d = await r.json();
  if (!r.ok) { $('addres').textContent = '失败：' + (d.error || r.status); return; }
  if (editingBot) {
    $('addres').textContent = '已更新 ' + d.agent + ' 权限';
    closeBotModal();
  } else {
    var base = window.location.origin;
    var mcpUrl = base + '/mcp';
    var tok = d.token || '<填入独立钥匙>';
    var cfgObj = {mcpServers:{truemem:{url:mcpUrl,headers:{Authorization:'Bearer ' + tok}}}};
    var cfgStr = JSON.stringify(cfgObj, null, 2);
    var guide = 'TrueMem 记忆母仓标准接入信息（' + d.agent + '）\\n'
      + '1. MCP 地址: ' + mcpUrl + '\\n'
      + '2. 认证方式: Bearer token\\n'
      + '3. Token（纯钥匙，不含 Bearer）: ' + tok + '\\n'
      + 'REST 基址: ' + base + '/api/v1\\n'
      + '可用权限: ' + ((d.scopes || []).join(', ') || '无')
      + (d.pair_code ? ('\\n24h 通讯录配对码: ' + d.pair_code + '（页面: ' + base + '/relay）') : '\\n通讯录 /relay: 未授权');
    window._lastBotUrl = mcpUrl;
    window._lastBotTok = tok;
    window._lastBotCfg = cfgStr;
    window._lastBotGuide = guide;
    var html = '<div style="margin-bottom:6px">已创建 <strong>' + esc(d.agent) + '</strong> · <span style="color:#DC2626">关闭前请复制保存钥匙</span></div>'
      + (d.pair_code ? ('<div class="meta">24h 通讯录配对码：<strong>' + esc(d.pair_code) + '</strong>（登录页 ' + esc(base + '/relay') + '）</div>') : '<div class="meta">未勾选通讯录权限（仅 MCP 记忆 / 工单可用）</div>')
      + '<div class="meta" style="color:#e2e8f0;margin-top:8px"><strong>第 1 步：复制 MCP 地址</strong></div>'
      + '<div class="secretbox" style="color:#93c5fd">' + esc(mcpUrl) + '</div>'
      + '<div class="actions"><button type="button" class="ok" onclick="copyText(window._lastBotUrl,\\'已复制 MCP 地址\\')">复制 MCP 地址</button></div>'
      + '<div class="meta" style="color:#e2e8f0;margin-top:8px"><strong>第 2 步：认证方式选 Bearer token，粘贴下面纯 Token（不含 Bearer）</strong></div>'
      + '<div class="secretbox">' + esc(tok) + '</div>'
      + '<div class="actions">'
      + '<button type="button" class="ok" onclick="copyText(window._lastBotTok,\\'已复制纯 Token（可直接粘贴到 Bearer token 框）\\')">复制纯 Token</button>'
      + '<button type="button" class="ghost" onclick="copyText(window._lastBotGuide,\\'已复制完整接入说明\\')">复制完整说明</button>'
      + '</div>'
      + '<details style="margin-top:10px"><summary class="meta" style="cursor:pointer;color:#93c5fd">高级：MCP JSON 配置（Claude / Cursor / Codex 用）</summary>'
      + '<div class="secretbox" style="color:#93c5fd">' + esc(cfgStr) + '</div>'
      + '<div class="actions"><button type="button" class="ghost" onclick="copyText(window._lastBotCfg,\\'已复制 MCP JSON 配置\\')">复制 MCP JSON</button></div>'
      + '</details>';
    $('addres').innerHTML = html;
    $('botSubmitBtn').disabled = true;
    $('botSubmitBtn').textContent = '已创建（如需再建请先关闭弹窗）';
  }
  loadBots();
  load();
}
function copyText(txt, okMsg){
  try { navigator.clipboard.writeText(String(txt || '')).then(function(){ $('st').textContent = okMsg || '已复制'; }); }
  catch(e) { rDialog({title:'手动复制内容', message:'当前环境不支持自动剪贴板，请复制下方内容：', input:true, readonly:true, defaultValue:String(txt || ''), selectAll:true, hideCancel:true, okText:'关闭'}); }
}
function showConnGuide(agentName){
  var base = window.location.origin;
  var mcpUrl = base + '/mcp';
  var guide = 'TrueMem 记忆母仓标准接入模板（' + agentName + '）\\n'
    + 'MCP HTTP 地址: ' + mcpUrl + '\\n'
    + 'REST 基址: ' + base + '/api/v1\\n'
    + '鉴权请求头: Authorization: Bearer <填入独立钥匙>\\n'
    + '常用接口: GET /api/v1/stats | GET /api/v1/search?q=关键词 | GET/POST /api/v1/tickets';
  window._lastBotGuide = guide;
  copyText(guide, '已复制 ' + agentName + ' 的连接地址与模板（钥匙请从创建时保存处填入）');
}
async function exportBotData(agentName){
  if (!localStorage.tok) return;
  var q = agentName ? ('?agent=' + encodeURIComponent(agentName) + '&format=zip') : '?format=zip';
  $('st').textContent = '正在打包导出 ' + (agentName || '全部数据') + '...';
  try {
    var r = await api('/api/v1/export' + q);
    if (!r.ok) { $('st').textContent = '导出失败：HTTP ' + r.status; return; }
    var blob = await r.blob();
    var a = document.createElement('a');
    var url = URL.createObjectURL(blob);
    a.href = url;
    a.download = 'truemem_' + (agentName || 'all') + '.zip';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function(){ URL.revokeObjectURL(url); }, 1000);
    $('st').textContent = '已打包下载 ' + (agentName || '全部 Bot') + ' 数据（已写入导出审计日志）';
  } catch(e) {
    $('st').textContent = '导出异常：' + e;
  }
}
async function loadBots(){
  if (!localStorage.tok || !isBoss()) return;
  var r = await api('/api/v1/members');
  if (!r.ok) return;
  var d = await r.json();
  var sumMap = {};
  try {
    var sr = await api('/api/v1/bots/summary');
    if (sr.ok) {
      var sd = await sr.json();
      (sd.bots || []).forEach(function(x){ sumMap[String(x.bot || '').toLowerCase()] = x; });
    }
  } catch(e) {}
  window._bots = d.members || [];
  $('botList').innerHTML = window._bots.map(function(b, idx){
    var badges = (b.scopes || []).map(function(s){
      return '<span class="badge '+(s==='relay:access'?'relay':'')+'">'+esc(SCOPE_LABELS[s] || s)+'</span>';
    }).join('');
    var stat = sumMap[String(b.agent || '').toLowerCase()] || {sessions:0, docs:0, messages:0};
    return '<div class="card">'
      + '<div class="card-head"><div style="display:flex;align-items:center;gap:8px">'+ava(b.agent)+'<strong>'+esc(b.agent)+'</strong>'+(b.legacy_whitelist?'<span class="badge">存量白名单</span>':'')+'</div><span class="meta">'+esc(b.device_type||'mcp_remote')+'</span></div>'
      + (b.role ? ('<div class="meta">职责：'+esc(b.role)+'</div>') : '')
      + '<div style="margin:6px 0">'+badges+'</div>'
      + '<div class="meta">归档：'+esc(stat.docs)+' 文档 / '+esc(stat.sessions)+' 会话 / '+esc(stat.messages)+' 条消息</div>'
      + '<div class="meta">最后活跃：'+esc(b.last_active || '暂无')+' ｜ 配对码：'+(b.has_pair_code?'已配置':'未签发')+'</div>'
      + '<div class="actions">'
      + '<button type="button" class="ok" onclick="exportBotData(\\''+esc(b.agent)+'\\')">打包下载 ZIP</button>'
      + '<button type="button" class="ghost" onclick="showConnGuide(\\''+esc(b.agent)+'\\')">复制 MCP 地址</button>'
      + '<button type="button" class="ghost" onclick="openBotModal(window._bots['+idx+'])">改权限</button>'
      + '<button type="button" class="ghost" onclick="resetBotPair(\\''+esc(b.agent)+'\\')">重置配对码</button>'
      + (b.agent==='boss'||b.agent==='master'?'':'<button type="button" class="danger" onclick="revokeBot(\\''+esc(b.agent)+'\\')">吊销</button>')
      + '</div></div>';
  }).join('');
}
async function resetBotPair(name){
  var r = await api('/api/v1/members/reset-pair', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:name, rotate_token:false})});
  var d = await r.json();
  $('st').textContent = r.ok ? (name + ' 新配对码：' + d.pair_code + '（原钥匙保留未变）') : ('失败：' + (d.error || r.status));
  if (r.ok) loadBots();
}
async function revokeBot(name){
  var ok = await rDialog({title:'确认吊销停用', message:'确认吊销 ' + name + ' 的全部钥匙与配对码？（不影响历史记忆与其他助手）', danger:true, okText:'确认吊销'});
  if (!ok) return;
  var r = await api('/api/v1/members/revoke', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({name:name})});
  if (r.ok) { $('st').textContent = '已吊销 ' + name; loadBots(); }
}
async function tryBootstrapMainAuth(){
  if (localStorage.tok) return;
  try {
    var r = await fetch('/api/relay/bootstrap');
    if (r.ok) {
      var d = await r.json();
      if (d && d.ok && d.token && d.agent) {
        localStorage.tok = d.token;
        localStorage.name = d.agent;
        ui();
        load();
        loadDrops();
        loadTickets();
        connectSSE();
      }
    }
  } catch(e) {}
}
$('name').value = localStorage.name || '';
$('tok').value = localStorage.tok || '';
renderMembers([]);
ui();
if (localStorage.tok) { load(); loadDrops(); connectSSE(); } else { tryBootstrapMainAuth(); }
setInterval(function(){ if (curTab === 'chat' && localStorage.tok) { load(); loadDrops(); } }, 8000);
</script></body></html>"""


def _normalize_relay_ts_cst(ts_raw: str) -> str:
    s = str(ts_raw or "").strip()
    if not s or "+08:00" in s:
        return s
    try:
        dt_u = datetime.datetime.strptime(s[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
        return dt_u.astimezone(_CST_TZ).strftime("%Y-%m-%d %H:%M:%S +08:00")
    except Exception:
        return s


def relay_list(lim: int = 50, agent: str = "") -> list[dict]:
    if not DB.exists():
        return []
    cap = max(1, min(int(lim or 50), 200))
    con = archive_store.connect_ro_safe(DB)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            "select s.source_platform who, m.ts, m.content from messages m "
            "join sessions s on s.session_id=m.session_id "
            "where s.source_bucket='relay' order by m.id desc limit ?",
            (cap,),
        ).fetchall()
    finally:
        con.close()
    ag_low = str(agent or "").strip().lower()
    # 加载最新触发总线状态映射，用于在群聊气泡上实时显示 待唤醒/已送达/已接手/已回复 徽章
    bus_map: dict[str, dict] = {}
    try:
        for ev in agent_bus.list_recent_bus_events(OPS, viewer="boss", limit=120):
            eid = str(ev.get("event_id") or "")
            if eid:
                bus_map[eid] = ev
    except Exception:
        pass
    out = []
    for r in reversed(rows):
        c = str(r["content"] or "")
        who = str(r["who"] or "")
        if c.startswith("[") and "] " in c:
            who, c = c[1:].split("] ", 1)
        bus_id = ""
        m_bus = re.search(r"\s*\[bus:(evt_[A-Za-z0-9_]+)\]\s*$", c)
        if m_bus:
            bus_id = m_bus.group(1)
            c = c[: m_bus.start()].rstrip()
        # 纵深防御：即使历史旧库曾残留明文密钥，读取输出层也强制二次打码
        c, _ = _sanitize_for_storage(c)
        if c.startswith("[私密]") and (not workspace_fs.is_owner_agent(OPS, ag_low)) and ag_low != who.strip().lower() and f"@{ag_low}" not in c.lower():
            continue
        item = {"who": who, "ts": _normalize_relay_ts_cst(r["ts"]), "text": c}
        if bus_id:
            item["bus_event_id"] = bus_id
            ev_obj = bus_map.get(bus_id)
            if ev_obj:
                item["bus_state"] = str(ev_obj.get("state") or "queued")
                item["bus_thread_id"] = str(ev_obj.get("thread_id") or "")
                item["bus_intent"] = str(ev_obj.get("intent") or "")
                item["bus_to"] = ev_obj.get("to") or []
                item["bus_hop"] = int(ev_obj.get("hop") or 1)
        out.append(item)
    return out


def relay_post(who: str, text: str, *, trigger_bus: bool = True, explicit_to: str = "", intent: str = "request") -> dict:
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("text 不能为空")
    cleaned, masked = _sanitize_for_storage(raw)
    from archive_store import ArchiveStore

    if explicit_to:
        first_to = explicit_to.split(",")[0].strip().lstrip("@")
        if first_to and not cleaned.startswith(f"@{first_to}") and not cleaned.startswith("[私密]"):
            cleaned = f"@{first_to} {cleaned}"
    now_cst = datetime.datetime.now(_CST_TZ)
    sid = "relay_" + hashlib.sha256((now_cst.isoformat() + cleaned).encode("utf-8")).hexdigest()[:16]
    bus_event: dict | None = None
    if trigger_bus and not cleaned.startswith("[私密]"):
        known = list(agent_tokens().keys())
        known_low = {k.lower(): k for k in known}
        mentions: list[str] = []
        if explicit_to:
            for item in re.split(r"[,，;\s]+", explicit_to):
                nm = item.strip().lstrip("@").lower()
                if nm and nm not in mentions:
                    mentions.append(nm)
        for m in re.finditer(r"@([A-Za-z0-9_\-\u4e00-\u9fff]+)", cleaned):
            nm = m.group(1).strip().lower()
            if nm in known_low or nm in ("all", "全体"):
                if nm not in mentions:
                    mentions.append(nm)
        if mentions:
            try:
                bres = agent_bus.send_bus_event(
                    OPS,
                    sender=str(who or "boss"),
                    to=mentions,
                    topic=cleaned.splitlines()[0][:60],
                    message=cleaned,
                    intent=intent or "request",
                    known_members=known,
                )
                bus_event = bres.get("event")
            except Exception:
                bus_event = None

    bus_tag = f" [bus:{bus_event['event_id']}]" if bus_event else ""
    store = ArchiveStore(DB)
    try:
        store.upsert_session(
            session_id=sid,
            source_platform=str(who or "成员")[:32],
            source_bucket="relay",
            date_str=now_cst.strftime("%Y-%m-%d"),
            title=cleaned[:40],
            turn_count=1,
        )
        n = store.append_session_messages(
            sid,
            [{"turn_no": 1, "role": "document", "ts": now_cst.strftime("%Y-%m-%d %H:%M:%S +08:00"), "content": f"[{who}] {cleaned}{bus_tag}"}],
        )
        store.commit()
    finally:
        store.close()
    try:
        agent_bus.publish_sse(
            "relay_msg",
            {
                "who": str(who or "成员"),
                "ts": now_cst.strftime("%Y-%m-%d %H:%M:%S +08:00"),
                "text": cleaned,
                "bus_event_id": bus_event["event_id"] if bus_event else "",
                "bus_state": bus_event["state"] if bus_event else "",
            },
        )
    except Exception:
        pass
    return {
        "session_id": sid,
        "inserted": n,
        "masked_secrets": masked,
        "bus_event_id": bus_event["event_id"] if bus_event else "",
        "bus_state": bus_event["state"] if bus_event else "",
    }


def _fire_collab_event_hooks(event_type: str, *, summary: str, source_ticket_id: str = "") -> list[dict]:
    """触发已注册的声明式事件钩子，按配方自动建单并记入生态运行账本。"""
    fired: list[dict] = []
    try:
        rules = org_ecology.match_and_record_triggers(OPS, event_type=event_type, summary=summary, ticket_id=source_ticket_id)
        for r in rules:
            tk = create_ticket(
                created_by="system",
                to=str(r.get("to") or "all"),
                title=f"[事件触发 · {r['name']}] {r['title_template']}"[:120],
                status_text=f"触发事件：{event_type}｜摘要：{summary[:300]}",
                goal=str(r.get("goal_template") or "按配方完成核查与归档"),
                acceptance="按配方完成处理并提交验收",
                ticket_ref=f"#HOOK-{str(r['name']).upper()[:16]}",
                playbook=str(r.get("playbook") or "solo_direct"),
            )
            fired.append({"rule": r["name"], "ticket_id": tk["id"]})
    except Exception:
        pass
    return fired


def _handle_org_propose_or_vote(actor: str, args: dict) -> dict:
    """处理组织演化提案/投票/撤回，并对触碰底线的 L2 提案自动生成 needs_boss 拍板单，对生效的 L1 约定广播群公告。"""
    res = org_ecology.propose_or_vote(
        OPS,
        actor=actor,
        action=args.get("action", "propose"),
        kind=args.get("kind", "workflow_norm"),
        title=args.get("title", ""),
        rationale=args.get("rationale", ""),
        proposed_rule=args.get("proposed_rule", ""),
        playbook_spec=args.get("playbook_spec") if isinstance(args.get("playbook_spec"), dict) else None,
        proposal_id=str(args.get("proposal_id") or ""),
        stance=args.get("stance", "endorse"),
        comment=args.get("comment", ""),
        quorum=args.get("quorum", 2),
    )
    prop = res.get("proposal") or {}
    if res.get("needs_owner_escalation"):
        esc_tk = create_ticket(
            created_by=actor,
            to="boss",
            title=f"【组织契约提案待拍板 · {prop.get('id')}】{prop.get('title', '')}"[:120],
            status_text=f"提案人：{actor}｜类型：{prop.get('kind')}\n提案依据：{prop.get('rationale', '')}",
            goal=f"拟定条款：{prop.get('proposed_rule', '')}",
            acceptance="主人在任务大厅批示放行（生效入宪）或驳回",
            ticket_ref="#ORG-PROPOSAL",
            priority="high",
            initial_state="needs_boss",
        )
        res["escalation_ticket"] = esc_tk
    elif res.get("ratified") or prop.get("state") == "ratified":
        try:
            relay_post(
                actor,
                f"[组织契约已生效 · {prop.get('id')}] {prop.get('title')}\n约定：{str(prop.get('proposed_rule') or '')[:240]}",
                trigger_bus=False,
            )
        except Exception:
            pass
    return res


def _handle_org_manage_collab(actor: str, args: dict) -> dict:
    """五维协作配方执行器：保存自定义配方 / 母单切片原子认领与提交（满员秒唤汇总） / 盲封会审或比稿收口与分歧呈报。"""
    act = str(args.get("action") or "").strip().lower()
    if act == "save_playbook":
        pb = org_ecology.save_custom_playbook(
            OPS,
            author=actor,
            name=str(args.get("name") or ""),
            title=str(args.get("title") or ""),
            description=str(args.get("description") or ""),
            dispatch=str(args.get("dispatch") or "assigned"),
            visibility=str(args.get("visibility") or "transparent"),
            handoff=str(args.get("handoff") or "single_step"),
            resolution=str(args.get("resolution") or "peer_review"),
            trigger=str(args.get("trigger") or "manual_or_bot"),
            default_stages=args.get("default_stages") if isinstance(args.get("default_stages"), list) else None,
        )
        return {"ok": True, "action": "save_playbook", "playbook": pb}

    if act in ("claim_slice", "submit_slice"):
        dsid = str(args.get("doc_session_id") or "").strip()
        if act == "submit_slice" and dsid and DB.exists():
            con_chk = archive_store.connect_ro_safe(DB)
            try:
                ex = con_chk.execute("select 1 from sessions where session_id = ? limit 1", (dsid,)).fetchone()
            finally:
                con_chk.close()
            if not ex:
                raise ValueError(f"doc_session_id 不存在：{dsid}（请先调 archive_write_document 归档后再绑定真实 session_id）")
        res = org_ecology.claim_or_submit_slice(
            OPS,
            ticket_id=str(args.get("ticket_id") or ""),
            agent=actor,
            action=("claim" if act == "claim_slice" else "submit"),
            slice_id=str(args.get("slice_id") or ""),
            result=str(args.get("result") or ""),
            doc_session_id=dsid,
            ticket_lock=_TICKET_LOCK,
        )
        if act == "submit_slice":
            try:
                sl = res.get("slice") or {}
                relay_post(
                    actor,
                    f"[切片交付 {res.get('ticket_id')} · {sl.get('slice_id')}] 进度 {res.get('slices_done')}/{res.get('slices_total')}\n{str(sl.get('result') or '')[:200]}",
                    trigger_bus=False,
                )
            except Exception:
                pass
            if res.get("fan_in_ready"):
                lead_raw = str(res.get("lead_agent") or "coordinator")
                lead_dest = _normalize_ticket_recipient(lead_raw)
                try:
                    bres = agent_bus.send_bus_event(
                        OPS,
                        sender=actor,
                        to=[lead_dest],
                        intent="handoff",
                        topic=f"[切片全员交齐 · 自动汇聚] {res['ticket_id']}",
                        message=f"母单 {res['ticket_id']} 全部 {res['slices_total']} 个切片已完成，请牵头收口汇聚：\n{res.get('fan_in_digest', '')}",
                        thread_id=f"tk_{str(res['ticket_id']).lower()}",
                        known_members=list(agent_tokens().keys()),
                    )
                    res["fan_in_bus_event_id"] = str((bres.get("event") or {}).get("event_id") or "")
                except Exception:
                    pass
        return res

    if act == "resolve_council":
        outcome = str(args.get("outcome") or "consensus").strip().lower()
        if outcome not in ("consensus", "winner", "conflict_escalate"):
            raise ValueError("outcome 必须是 'consensus'、'winner' 或 'conflict_escalate'")
        summary = str(args.get("summary") or args.get("result") or "").strip()
        winner = str(args.get("winner_agent") or "").strip()
        tid = str(args.get("ticket_id") or "").strip()
        if outcome in ("consensus", "winner"):
            if not summary:
                raise ValueError("会审/比稿收口必须提供 summary 结论摘要")
            if winner:
                org_ecology.record_best_of_n_winner(OPS, _normalize_ticket_recipient(winner))
            if tid:
                update_ticket(
                    ticket_id=tid,
                    updated_by=actor,
                    result=f"[会审收口 · {outcome}" + (f" · 录用 {winner}" if winner else "") + f"] {summary}"[:780],
                    doc_session_id=str(args.get("doc_session_id") or "").strip() or None,
                )
            else:
                try:
                    relay_post(actor, f"[会审共识收口]{' 胜出：' + winner if winner else ''}\n{summary[:280]}", trigger_bus=False)
                except Exception:
                    pass
            return {"ok": True, "action": "resolve_council", "outcome": outcome, "winner_agent": winner, "summary": summary}

        opt_a = str(args.get("option_a") or "").strip()
        opt_b = str(args.get("option_b") or "").strip()
        if not summary or (not opt_a and not opt_b):
            raise ValueError("conflict_escalate 必须提供 summary 以及方案对比 option_a / option_b")
        title_in = str(args.get("title") or summary).strip()[:72]
        esc_tk = create_ticket(
            created_by=actor,
            to="boss",
            title=f"【多方会审分歧呈报】{title_in}",
            status_text=f"会审背景：{summary[:500]}\n\n方案 A：{opt_a[:500]}\n\n方案 B：{opt_b[:500]}",
            goal="团队多方盲评后存在原则或取舍分歧，已浓缩为 A/B 对比卡请主人拍板定夺",
            acceptance="主人在任务大厅批示选定方案 A、方案 B 或折中指示",
            ticket_ref="#COUNCIL-AB",
            priority="high",
            initial_state="needs_boss",
        )
        return {"ok": True, "action": "resolve_council", "outcome": "conflict_escalate", "escalation_ticket": esc_tk}

    if act == "list_triggers":
        eco = org_ecology.get_ecology_snapshot(DB, WORKSPACES, OPS, viewer=actor)
        return {"ok": True, "action": "list_triggers", "trigger_rules": eco.get("trigger_rules", []), "recent_trigger_runs": eco.get("recent_trigger_runs", [])}

    if act == "register_trigger":
        tr = org_ecology.register_collab_trigger(
            OPS,
            author=actor,
            name=str(args.get("name") or ""),
            event_type=str(args.get("trigger") or args.get("event_type") or ""),
            playbook=str(args.get("playbook") or "solo_direct"),
            to=str(args.get("to") or "all"),
            title_template=str(args.get("title") or ""),
            goal_template=str(args.get("description") or args.get("goal") or args.get("summary") or ""),
            enabled=bool(args.get("enabled", True)),
        )
        return {"ok": True, "action": "register_trigger", "trigger_rule": tr}

    raise ValueError(f"不支持的 org_manage_collab action：{act!r}")


def _bus_send_and_mirror(sender: str, args: dict) -> dict:
    """Send TBP v1 event AND mirror a clean summary bubble into the live Team Group."""
    msg_clean, masked = _sanitize_for_storage(str(args.get("message") or ""))
    ctx_clean, m2 = _sanitize_for_storage(str(args.get("context") or ""))
    topic_clean, m3 = _sanitize_for_storage(str(args.get("topic") or ""))
    exp_clean, m4 = _sanitize_for_storage(str(args.get("expected_output") or ""))
    known = list(agent_tokens().keys())
    res = agent_bus.send_bus_event(
        OPS,
        sender=sender,
        to=args.get("to") or "",
        topic=topic_clean,
        message=msg_clean,
        context=ctx_clean,
        expected_output=exp_clean,
        intent=str(args.get("intent") or "request"),
        thread_id=str(args.get("thread_id") or ""),
        reply_to_event_id=str(args.get("reply_to_event_id") or ""),
        attachments=args.get("attachments") if isinstance(args.get("attachments"), list) else None,
        max_hops=args.get("max_hops") if "max_hops" in args and args.get("max_hops") is not None else 3,
        known_members=known,
    )
    if res.get("suppressed"): res["masked_secrets"] = bool(masked or m2 or m3 or m4); return res
    ev = res["event"]
    # Mirror into live group chat so Boss sees every Bot-to-Bot message in real time
    try:
        intent_cn = {"request": "协作请求", "handoff": "接力交棒", "reply": "回复交付", "notify": "同步告知", "escalate": "升级报老板"}.get(ev["intent"], ev["intent"])
        to_str = " ".join(f"@{x}" for x in (ev.get("to") or []))
        lines = [f"{to_str} [{intent_cn} · {ev['thread_id']}] {ev['payload'].get('topic', '')}".strip()]
        if ev["payload"].get("message"):
            lines.append(str(ev["payload"]["message"])[:600])
        if ev["payload"].get("attachments"):
            lines.append("附件：" + ", ".join(ev["payload"]["attachments"][:6]))
        if ev.get("circuit_broken"):
            lines.append(f"[熔断提醒] {ev.get('circuit_reason', '')}")
        mirror_txt = "\n".join(lines) + f" [bus:{ev['event_id']}]"
        from archive_store import ArchiveStore

        now_cst = datetime.datetime.now(_CST_TZ)
        sid = "relay_" + hashlib.sha256((now_cst.isoformat() + ev["event_id"]).encode("utf-8")).hexdigest()[:16]
        st = ArchiveStore(DB)
        try:
            st.upsert_session(session_id=sid, source_platform=sender[:32], source_bucket="relay", date_str=now_cst.strftime("%Y-%m-%d"), title=mirror_txt[:40], turn_count=1)
            st.append_session_messages(sid, [{"turn_no": 1, "role": "document", "ts": now_cst.strftime("%Y-%m-%d %H:%M:%S +08:00"), "content": f"[{sender}] {mirror_txt}"}])
            st.commit()
        finally:
            st.close()
        agent_bus.publish_sse("relay_msg", {"who": sender, "ts": now_cst.strftime("%Y-%m-%d %H:%M:%S +08:00"), "text": mirror_txt, "bus_event_id": ev["event_id"], "bus_state": ev["state"]})
    except Exception:
        pass
    res["masked_secrets"] = bool(masked or m2 or m3 or m4)
    return res


def call(name: str, args: dict, agent: str = "api", *, public_base_url: str = "") -> tuple[bool, str]:
    req_scope = _TOOL_SCOPES.get(name)
    if req_scope is None:
        return False, f"unknown tool {name}"
    if not has_scope(agent, req_scope):
        return False, f"forbidden: missing scope {req_scope}"
    from apps.mcp_tools.schema_validator import validate_tool_args
    _val_err = validate_tool_args(name, args, TOOLS)
    if _val_err:
        return False, _val_err
    args = args if isinstance(args, dict) else {}
    try:
        from apps.mcp_tools.governance_dispatch import try_dispatch_governance_tool
        _gov_res = try_dispatch_governance_tool(name, args, agent, OPS)
        if _gov_res is not None:
            return _gov_res
        if name == "archive_get_hot_rules":
            __import__("plugins.org_proactive.rules_sync", fromlist=["record_rules_ack"]).record_rules_ack(OPS, agent)
            return True, hot_rules() or "暂无热规则"
        if name == "archive_get_brief":
            return True, brief()["content"] or "暂无简报"
        if name == "archive_get_stats":
            return True, json.dumps(stats(), ensure_ascii=False)
        if name == "archive_get_my_work":
            return True, json.dumps(get_my_work(agent), ensure_ascii=False)
        if name == "archive_checkin":
            raw_st = args.get("status") if "status" in args else "ok"
            hb = record_checkin(agent, status=raw_st, note=str(args.get("note") or ""))
            open_cnt = len(list_tickets(to=agent, state="open", limit=30, viewer=agent))
            rev_cnt = len(
                [
                    t
                    for t in list_tickets(limit=80, viewer=agent)
                    if str(t.get("reviewer") or "").strip().lower() == str(agent).strip().lower() and str(t.get("state") or "") == "review"
                ]
            )
            charter = _build_agent_charter(agent)
            return True, json.dumps(
                {
                    "checkin": hb,
                    "open_tickets": open_cnt,
                    "review_tickets": rev_cnt,
                    "identity_card": {
                        "agent": charter["agent"],
                        "department": charter["department"],
                        "role": charter["role"],
                        "tier": charter["tier_cn"],
                        "expected_checkin_hours": charter["expected_checkin_hours"],
                        "schedule_mode": charter["schedule_mode"],
                        "effective_read_scope": charter["effective_read_scope"],
                    },
                    "onboarding_done": charter["onboarding_done"],
                    "first_day_checklist": charter["first_day_checklist"],
                },
                ensure_ascii=False,
            )
        if name == "archive_report_issue":
            res = report_issue(
                agent,
                title=str(args.get("title") or ""),
                detail=str(args.get("detail") or ""),
                related_ticket_id=str(args.get("related_ticket_id") or ""),
                severity=str(args.get("severity") or "high"),
            )
            return True, json.dumps(res, ensure_ascii=False)
        if name == "archive_list_documents":
            raw_lim = args.get("limit") if "limit" in args and args.get("limit") is not None else 50
            return True, json.dumps(
                {
                    "documents": list_documents(
                        owner=agent,
                        prefix=args.get("prefix", ""),
                        limit=raw_lim,
                        target_bot=str(args.get("bot") or ""),
                    )
                },
                ensure_ascii=False,
            )
        if name == "archive_get_document":
            return True, json.dumps(
                get_document(
                    viewer=agent,
                    session_id=str(args.get("session_id") or ""),
                    rel_path=str(args.get("path") or ""),
                    target_bot=str(args.get("bot") or ""),
                    offset_chars=int(args.get("offset_chars") or 0),
                    max_chars=int(args.get("max_chars") or 20000),
                ),
                ensure_ascii=False,
            )
        if name == "archive_propose_cleanup":
            return True, json.dumps(
                propose_cleanup(
                    agent=agent,
                    session_ids=args.get("session_ids"),
                    reason=str(args.get("reason") or ""),
                ),
                ensure_ascii=False,
            )
        if name == "archive_search_verbatim":
            return True, json.dumps(
                search_structured(args.get("query", ""), args.get("limit", 10), args.get("offset", 0), viewer=agent),
                ensure_ascii=False,
            )
        if name == "archive_write_memory":
            return True, json.dumps(write_memory(args.get("content"), args.get("title", ""), agent), ensure_ascii=False)
        if name == "archive_write_document":
            res = write_document(
                source=agent,
                title=str(args.get("title") or ""),
                content=str(args.get("content") or ""),
                rel_path=str(args.get("path") or ""),
                date_str=str(args.get("date") or ""),
                tags=args.get("tags") if isinstance(args.get("tags"), list) else None,
                external_id=str(args.get("external_id") or ""),
            )
            return True, json.dumps(res, ensure_ascii=False)
        if name == "archive_import_batch":
            res = import_batch(args.get("items"), source=agent)
            return True, json.dumps(res, ensure_ascii=False)
        if name == "archive_list_tickets":
            req_lim = args.get("limit", 50)
            all_matched = list_tickets(to=args.get("to", ""), state=args.get("state", ""), ticket_ref=args.get("ticket_ref", ""), limit=200, viewer=agent)
            tks_res = all_matched[: int(req_lim) if req_lim is not None else 50]
            allowed_v = get_visible_workspaces(agent) if str(agent or "").lower() not in ("", "boss", "master") else None
            scope_lbl = "all_team_visible" if allowed_v is None else ",".join(sorted(allowed_v))
            return True, json.dumps({"tickets": tks_res, "total": len(all_matched), "returned": len(tks_res), "truncated": len(all_matched) > len(tks_res), "scope": scope_lbl}, ensure_ascii=False)
        if name == "archive_create_ticket":
            it = create_ticket(
                created_by=agent,
                to=args.get("to", ""),
                title=args.get("title", ""),
                status_text=args.get("status_text", ""),
                goal=args.get("goal", ""),
                acceptance=args.get("acceptance", ""),
                ticket_ref=args.get("ticket_ref", ""),
                priority=str(args.get("priority") or "normal"),
                reviewer=str(args.get("reviewer") or ""),
                department=str(args.get("department") or ""),
                playbook=str(args.get("playbook") or ""),
                slices=args.get("slices") if isinstance(args.get("slices"), list) else None,
                pipeline_stages=args.get("pipeline_stages") if isinstance(args.get("pipeline_stages"), list) else None,
                lead_agent=str(args.get("lead_agent") or ""),
                collab_group=str(args.get("collab_group") or ""),
                blind_until_submit=args.get("blind_until_submit") if isinstance(args.get("blind_until_submit"), bool) else None,
                required_capability=str(args.get("required_capability") or ""),
            )
            return True, json.dumps({"ticket": it}, ensure_ascii=False)
        if name == "archive_update_ticket":
            it = update_ticket(
                ticket_id=args.get("id", ""),
                updated_by=agent,
                state=args.get("state"),
                result=args.get("result"),
                evidence=args.get("evidence"),
                doc_session_id=args.get("doc_session_id"),
            )
            return True, json.dumps({"ticket": it}, ensure_ascii=False)
        if name in ("workspace_list", "workspace_read", "workspace_write", "workspace_mkdir"):
            if "owner" in args and str(args.get("owner") or "").strip():
                raise ValueError("不支持 owner 参数；如需访问已授权队友子仓，请使用 bot 参数")
        if name == "workspace_list":
            res = workspace_fs.list_workspace(
                WORKSPACES,
                OPS,
                viewer=agent,
                target_bot=str(args.get("bot") or ""),
                folder=str(args.get("folder") or ""),
                recursive=bool(args.get("recursive", False)),
            )
            return True, json.dumps(res, ensure_ascii=False)
        if name == "workspace_read":
            res = workspace_fs.read_workspace_file(
                WORKSPACES,
                OPS,
                viewer=agent,
                rel_path=str(args.get("path") or ""),
                target_bot=str(args.get("bot") or ""),
                offset_chars=args.get("offset_chars") if "offset_chars" in args and args.get("offset_chars") is not None else 0,
                max_chars=args.get("max_chars") if "max_chars" in args and args.get("max_chars") is not None else 30000,
            )
            return True, json.dumps(res, ensure_ascii=False)
        if name == "workspace_write":
            res = workspace_fs.write_workspace_file(
                WORKSPACES,
                OPS,
                actor=agent,
                rel_path=str(args.get("path") or ""),
                content=str(args.get("content") or ""),
                target_bot=str(args.get("bot") or ""),
                append=bool(args.get("append", False)),
            )
            return True, json.dumps(res, ensure_ascii=False)
        if name == "workspace_mkdir":
            res = workspace_fs.mkdir_workspace(
                WORKSPACES,
                OPS,
                actor=agent,
                folder=str(args.get("folder") or ""),
                target_bot=str(args.get("bot") or ""),
            )
            return True, json.dumps(res, ensure_ascii=False)
        if name == "bus_send":
            sender = "boss" if agent == "master" else agent
            res = _bus_send_and_mirror(sender, args)
            return True, json.dumps(res, ensure_ascii=False)
        if name == "bus_poll":
            res = agent_bus.poll_bus_events(
                OPS,
                agent=("boss" if agent == "master" else agent),
                cursor=args.get("cursor") if "cursor" in args and args.get("cursor") is not None else 0,
                include_non_wake=bool(args.get("include_non_wake", False)),
                mark_delivered=True,
                limit=args.get("limit") if "limit" in args and args.get("limit") is not None else 20,
            )
            return True, json.dumps(res, ensure_ascii=False)
        if name == "bus_ack":
            res = agent_bus.ack_bus_event(
                OPS,
                agent=("boss" if agent == "master" else agent),
                event_id=str(args.get("event_id") or ""),
                status=str(args.get("status") or "acked"),
                note=str(args.get("note") or ""),
            )
            return True, json.dumps(res, ensure_ascii=False)
        if name == "archive_get_qa_login_link":
            res = issue_qa_sandbox_ticket(
                agent=("boss" if agent == "master" else agent),
                ttl_minutes=args.get("ttl_minutes") if "ttl_minutes" in args and args.get("ttl_minutes") is not None else 120,
                public_base_url=public_base_url,
            )
            return True, json.dumps(res, ensure_ascii=False)
        if name == "org_get_ecology":
            actor_name = "boss" if agent == "master" else agent
            res = org_ecology.get_ecology_snapshot(DB, WORKSPACES, OPS, viewer=actor_name)
            return True, json.dumps(res, ensure_ascii=False)
        if name == "org_update_persona":
            actor_name = "boss" if agent == "master" else agent
            rec = org_ecology.update_persona(
                OPS,
                agent=actor_name,
                persona_summary=args.get("persona_summary"),
                thinking_style=args.get("thinking_style", ""),
                capabilities=args.get("capabilities"),
                domains=args.get("domains"),
                preferred_playbooks=args.get("preferred_playbooks"),
                user_insight_basis=args.get("user_insight_basis", ""),
            )
            return True, json.dumps({"ok": True, "persona": rec}, ensure_ascii=False)
        if name == "org_propose_or_vote":
            actor_name = "boss" if agent == "master" else agent
            res = _handle_org_propose_or_vote(actor_name, args)
            return True, json.dumps(res, ensure_ascii=False)
        if name == "org_manage_collab":
            actor_name = "boss" if agent == "master" else agent
            res = _handle_org_manage_collab(actor_name, args)
            return True, json.dumps(res, ensure_ascii=False)
        if name == "auth_owner_challenge":
            actor_name = "boss" if agent == "master" else agent
            act = str(args.get("action") or "request").strip().lower()
            if act == "request":
                res = provenance_auth.request_owner_challenge(
                    OPS,
                    requested_by=actor_name,
                    scope=str(args.get("scope") or "owner_directive"),
                    summary=str(args.get("summary") or ""),
                    payload_text=str(args.get("payload_text") or ""),
                    ticket_id=str(args.get("ticket_id") or ""),
                )
            elif act == "status":
                res = provenance_auth.get_challenge_status(
                    OPS,
                    challenge_id=str(args.get("challenge_id") or ""),
                    viewer=actor_name,
                )
            elif act == "verify_stamp":
                res = provenance_auth.verify_owner_stamp(
                    OPS,
                    args.get("owner_stamp"),
                    expected_payload_sha256=(
                        provenance_auth.sha256_hex(str(args.get("payload_text")))
                        if args.get("payload_text")
                        else ""
                    ),
                    expected_scope=str(args.get("scope") or ""),
                )
            elif act == "list_pubkeys":
                pk_d = provenance_auth.list_owner_pubkeys(OPS)
                res = {
                    "ok": True,
                    "version": pk_d.get("version", 1),
                    "keys": [
                        {
                            "key_id": k.get("key_id"),
                            "key_type": k.get("key_type"),
                            "fingerprint": k.get("fingerprint"),
                            "label": k.get("label"),
                            "status": k.get("status"),
                            "registered_at": k.get("registered_at"),
                        }
                        for k in (pk_d.get("keys") or [])
                        if isinstance(k, dict)
                    ],
                    "revoked": pk_d.get("revoked") or [],
                }
            elif act == "telemetry":
                res = provenance_auth.get_security_telemetry_summary(OPS)
            else:
                raise ValueError(f"不支持的 auth_owner_challenge action：{act!r}")
            return True, json.dumps(res, ensure_ascii=False)
        return False, f"unknown tool {name}"
    except (PermissionError, ValueError, LookupError, OSError) as e:
        return False, str(e)


DROP_PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>TrueMem · 跨机安全取件</title><link rel="manifest" href="/manifest.json"><style>
*{box-sizing:border-box}
body{margin:0;min-height:100dvh;display:flex;align-items:center;justify-content:center;padding:18px;background:#FAFAFA;color:#18181B;font-family:"Inter","Noto Sans SC",-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}
.card{width:100%;max-width:420px;background:#FFFFFF;border:1px solid #E4E4E7;border-radius:14px;padding:24px 22px;box-shadow:0 8px 30px rgba(24,24,27,.06);display:flex;flex-direction:column;gap:12px}
.brand{display:flex;align-items:center;gap:8px;font-weight:600;font-size:14.5px;color:#18181B}
.dot{width:8px;height:8px;border-radius:50%;background:#18181B}
h1{margin:2px 0 0;font-size:19px;font-weight:600}
.sub{margin:0;font-size:12.5px;color:#71717A;line-height:1.55}
.code-in{width:100%;padding:12px 14px;border-radius:10px;border:1.5px solid #E4E4E7;background:#FAFAFA;font-size:24px;letter-spacing:6px;text-align:center;font-weight:700;color:#18181B;font-family:ui-monospace,Consolas,monospace}
.code-in:focus{outline:none;border-color:#18181B;background:#FFFFFF}
button{width:100%;padding:10px 14px;border:0;border-radius:8px;font-size:13.5px;font-weight:500;cursor:pointer}
.btn-main{background:#18181B;color:#FFFFFF}
.btn-main:hover{background:#27272A}
.btn-sec{background:#18181B;color:#FFFFFF}
.btn-ghost{background:#FFFFFF;color:#18181B;border:1px solid #E4E4E7}
.btn-ghost:hover{background:#F4F4F5}
.err{background:#FEF2F2;border:1px solid #FECACA;color:#DC2626;padding:8px 11px;border-radius:8px;font-size:12.5px;display:none}
.okbar{background:#F0FDF4;border:1px solid #BBF7D0;color:#15803D;padding:8px 11px;border-radius:8px;font-size:12.5px;display:none}
.secret{background:#FAFAFA;border:1px solid #E4E4E7;border-radius:8px;padding:11px 12px;font-family:ui-monospace,Consolas,monospace;font-size:12.5px;line-height:1.6;word-break:break-all;white-space:pre-wrap;color:#18181B;user-select:all;-webkit-user-select:all}
.meta{font-size:12px;color:#71717A}
</style></head><body>
<div class="card">
  <div class="brand"><span class="dot"></span>TrueMem · 跨机密传</div>
  <h1>安全领取私密内容</h1>
  <p class="sub">纯内存临时存储，绝不入库。默认领取 1 次后自动销毁；若发送方设置了多次可领，您也可复制后点「立即销毁」。</p>
  <div id="errBox" class="err"></div>
  <div id="okBox" class="okbar"></div>
  <div id="claimForm" style="display:flex;flex-direction:column;gap:10px">
    <input id="codeInput" class="code-in" inputmode="numeric" maxlength="8" placeholder="6 位取件码">
    <button type="button" class="btn-main" onclick="claimNow()">解锁查看原文</button>
  </div>
  <div id="resultBox" style="display:none;flex-direction:column;gap:10px">
    <div id="resMeta" class="meta"></div>
    <div id="mcpWrap" style="display:none;flex-direction:column;gap:6px">
      <div class="meta"><strong>MCP 地址</strong></div>
      <div id="resMcp" class="secret"></div>
      <button type="button" class="btn-ghost" onclick="copyField('resMcp','已复制 MCP 地址')">复制 MCP 地址</button>
    </div>
    <div class="meta"><strong>原文内容</strong></div>
    <div id="resContent" class="secret"></div>
    <button type="button" class="btn-sec" onclick="copyField('resContent','已复制原文到剪贴板')">复制原文</button>
    <button type="button" id="burnBtn" class="btn-ghost" style="color:#DC2626;border-color:#FECACA" onclick="askBurnConfirm()">立即销毁</button>
    <div id="burnConfirmBox" style="display:none;flex-direction:column;gap:8px;padding:10px 12px;border-radius:8px;background:#FEF2F2;border:1px solid #FECACA">
      <div class="meta" style="color:#991B1B;font-weight:600">确认立即销毁服务器内存副本吗？销毁后无法再次凭此取件码查看，请确认您已复制完毕。</div>
      <div style="display:flex;gap:8px">
        <button type="button" class="btn-ghost" onclick="cancelBurnConfirm()">取消</button>
        <button type="button" class="btn-main" style="background:#DC2626" onclick="burnNow()">确认彻底销毁</button>
      </div>
    </div>
  </div>
  <div class="meta" style="text-align:center;margin-top:4px"><a href="/relay" style="color:#52525B;text-decoration:none;border-bottom:1px solid #D4D4D8">返回团队协作</a></div>
</div>
<script>
var _curCode = '';
function showMsg(id, txt){
  var el = document.getElementById(id);
  el.textContent = txt || '';
  el.style.display = txt ? 'block' : 'none';
}
async function claimNow(){
  showMsg('errBox', ''); showMsg('okBox', '');
  var code = (document.getElementById('codeInput').value || '').replace(/\\s+/g, '');
  if (code.length < 6) { showMsg('errBox', '请输入 6 位数字取件码'); return; }
  try {
    var r = await fetch('/api/v1/drop/claim', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code:code})});
    var d = await r.json();
    if (!r.ok || !d.ok) { showMsg('errBox', d.error || '取件失败'); return; }
    _curCode = code;
    document.getElementById('claimForm').style.display = 'none';
    document.getElementById('resultBox').style.display = 'flex';
    document.getElementById('resMeta').textContent = (d.label || '跨机密传') + ' · 来自 ' + (d.sender || 'boss') + (d.burned ? ' · 服务器副本已焚毁' : (' · 剩余可领 ' + d.reads_left_after + ' 次'));
    document.getElementById('resContent').textContent = d.content || '';
    if (d.mcp_url) {
      document.getElementById('resMcp').textContent = d.mcp_url;
      document.getElementById('mcpWrap').style.display = 'flex';
    }
    if (d.burned) document.getElementById('burnBtn').style.display = 'none';
    showMsg('okBox', d.burned ? '已解锁，服务器内存中的副本已销毁。' : '已解锁，复制后可点击立即销毁。');
  } catch(e) { showMsg('errBox', '网络异常：' + e.message); }
}
async function copyField(id, msg){
  var txt = document.getElementById(id).textContent || '';
  try { await navigator.clipboard.writeText(txt); showMsg('okBox', msg); }
  catch(e) {
    var range = document.createRange();
    range.selectNodeContents(document.getElementById(id));
    var sel = window.getSelection();
    sel.removeAllRanges(); sel.addRange(range);
    showMsg('okBox', '已全选原文，请长按或按 Ctrl+C 复制');
  }
}
function askBurnConfirm(){
  var b = document.getElementById('burnConfirmBox');
  if (b) b.style.display = 'flex';
}
function cancelBurnConfirm(){
  var b = document.getElementById('burnConfirmBox');
  if (b) b.style.display = 'none';
}
async function burnNow(){
  if (!_curCode) return;
  await fetch('/api/v1/drop/burn', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({code:_curCode})}).catch(function(){});
  document.getElementById('burnBtn').style.display = 'none';
  cancelBurnConfirm();
  showMsg('okBox', '已彻底销毁服务器内存副本。');
}
(function(){
  var q = new URLSearchParams(window.location.search);
  var c = q.get('c') || q.get('code') || '';
  if (c) document.getElementById('codeInput').value = c.replace(/\\D/g, '').slice(0, 6);
})();
</script></body></html>"""

PWA_MANIFEST = json.dumps(
    {
        "name": "TrueMem · 真忆通讯录",
        "short_name": "TrueMem",
        "start_url": "/relay",
        "display": "standalone",
        "background_color": "#F7F5F0",
        "theme_color": "#5C4A3A",
        "description": "个人主权记忆母仓 · 跨手机密传与多 Bot 实时协作群",
    },
    ensure_ascii=False,
)


class Handler(BaseHTTPRequestHandler):
    def parse_request(self) -> bool:
        self._req_t0 = time.perf_counter()
        self._timing_sent = False
        return super().parse_request()

    def end_headers(self) -> None:
        if not getattr(self, "_timing_sent", False) and os.environ.get("TRUEMEM_SERVER_TIMING", "1") != "0":
            t0 = getattr(self, "_req_t0", None)
            if t0 is not None:
                dur_ms = max(0.0, (time.perf_counter() - t0) * 1000.0)
                self.send_header("Server-Timing", f"app;dur={dur_ms:.2f}")
            self._timing_sent = True
        super().end_headers()

    def log_message(self, *a) -> None:
        return

    def _client_ip(self) -> str:
        cf_ip = (self.headers.get("CF-Connecting-IP") or "").strip()
        if cf_ip:
            return cf_ip[:64]
        xr_ip = (self.headers.get("X-Real-IP") or "").strip()
        if xr_ip:
            return xr_ip[:64]
        xff = (self.headers.get("X-Forwarded-For") or "").strip()
        if xff:
            return xff.split(",")[0].strip()[:64]
        return str(self.client_address[0])[:64] if self.client_address else "unknown"

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self' 'unsafe-inline' data: blob:; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'self'; object-src 'none'; base-uri 'self'",
        )
        self.send_header("Cache-Control", "no-store")

    def _json(self, code: int, obj: dict, *, extra_headers: dict[str, str] | None = None) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for hk, hv in (extra_headers or {}).items():
            self.send_header(hk, hv)
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> tuple[bool, dict | None]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self._json(400, {"error": "bad content-length"})
            return False, None
        if length < 0 or length > MAX_JSON_BODY_BYTES:
            self._json(413, {"error": "payload too large"})
            return False, None
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            obj = json.loads(raw or b"{}")
            if not isinstance(obj, dict):
                self._json(400, {"error": "json root must be object"})
                return False, None
            return True, obj
        except Exception:
            self._json(400, {"error": "bad json"})
            return False, None

    def _public_origin(self) -> str:
        proto = (self.headers.get("X-Forwarded-Proto") or "http").split(",")[0].strip()
        host = (self.headers.get("Host") or f"127.0.0.1:{self.server.server_address[1]}").strip()
        return f"{proto}://{host}"

    def _html(self, code: int, html_text: str) -> None:
        body = html_text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _auth(self, *, allow_query_token: bool = False) -> bool:
        h = self.headers.get("Authorization", "")
        u_parsed = urlparse(self.path)
        u_path = u_parsed.path
        www_hdr = f'Bearer resource_metadata="{self._public_origin()}/.well-known/oauth-protected-resource"'
        presented = ""
        h_s = h.strip()
        if h_s.lower().startswith("bearer "):
            presented = h_s[7:].strip()
        elif h_s.startswith("tm_"):
            presented = h_s
        elif allow_query_token:
            presented = parse_qs(u_parsed.query).get("token", [""])[0].strip()
        if not presented:
            append_audit("auth_missing", ip=self._client_ip(), path=u_path, status=401)
            body = json.dumps({"error": "unauthorized", "reason": "missing_token", "hint": "请在请求头提供 Authorization: Bearer <独立钥匙>"}, ensure_ascii=False).encode("utf-8")
            self.send_response(401)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("WWW-Authenticate", www_hdr)
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)
            return False
        from plugins.org_proactive.token_audience_guard import verify_token_audience
        aud_ok, aud_reason = verify_token_audience(presented, expected_origin=self._public_origin(), public_url=os.environ.get("TRUEMEM_PUBLIC_URL", ""), oauth_state=_load_oauth_unlocked())
        if not aud_ok:
            append_audit("auth_aud_rejected", ip=self._client_ip(), path=u_path, status=401, detail=aud_reason)
            self._json(401, {"error": "unauthorized", "reason": aud_reason, "hint": "令牌受众(aud)与当前 MCP 服务不匹配"})
            return False
        from plugins.org_proactive.audit_closure_gates import WINDOW_TAG_VAR, sanitize_window_tag
        WINDOW_TAG_VAR.set(sanitize_window_tag(self.headers.get("X-TrueMem-Window-Tag", "")))
        if TOKEN and _const_eq(presented, TOKEN):
            self.agent = "master"
            return True
        matched_agent = ""
        for name, tok in agent_tokens().items():
            if tok and _const_eq(presented, str(tok)):
                matched_agent = name
        if matched_agent:
            self.agent = matched_agent
            return True
        append_audit("auth_failed", ip=self._client_ip(), path=u_path, status=401)
        body = json.dumps(
            {"error": "unauthorized", "reason": "invalid_or_revoked_token", "hint": "钥匙无效、已被轮换或已吊销；请管理员在员工工位「连接配置」查看或轮换"},
            ensure_ascii=False,
        ).encode("utf-8")
        self.send_response(401)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("WWW-Authenticate", www_hdr)
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)
        return False

    def _require_boss(self) -> bool:
        if getattr(self, "agent", "") not in ("boss", "master"):
            append_audit("forbidden", agent=getattr(self, "agent", ""), ip=self._client_ip(), path=urlparse(self.path).path, status=403)
            self._json(403, {"error": "只有 boss 能执行此操作"})
            return False
        return True

    def _require_scope(self, scope: str) -> bool:
        ag = getattr(self, "agent", "")
        if not has_scope(ag, scope):
            append_audit("scope_denied", agent=ag, ip=self._client_ip(), path=urlparse(self.path).path, status=403, detail=scope)
            self._json(403, {"error": f"当前钥匙缺少权限 {scope}"})
            return False
        return True

    def do_HEAD(self) -> None:
        u = urlparse(self.path)
        self.send_response(200 if u.path in ("/relay", "/mcp", "/.well-known/oauth-protected-resource", "/.well-known/oauth-authorization-server") else 401)
        self.send_header("Content-Type", "text/html; charset=utf-8" if u.path == "/relay" else "application/json; charset=utf-8")
        self._security_headers()
        self.end_headers()

    def do_GET(self) -> None:
        u = urlparse(self.path)
        if u.path == "/relay":
            self._html(200, RELAY_PAGE)
            return
        if u.path == "/drop":
            self._html(200, DROP_PAGE)
            return
        if u.path == "/manifest.json":
            raw_m = PWA_MANIFEST.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/manifest+json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw_m)))
            self._security_headers()
            self.end_headers()
            self.wfile.write(raw_m)
            return
        if u.path == "/api/v1/bus/stream":
            if not self._auth(allow_query_token=True):
                return
            agent = getattr(self, "agent", "")
            sub_q = agent_bus.subscribe_sse("boss" if agent == "master" else agent)
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "keep-alive")
                self.send_header("X-Accel-Buffering", "no")
                self._security_headers()
                self.end_headers()
                hello = f"event: hello\ndata: {json.dumps({'agent': agent, 'proto': agent_bus.PROTO_VERSION}, ensure_ascii=False)}\n\n"
                self.wfile.write(hello.encode("utf-8"))
                self.wfile.flush()
                deadline = time.time() + 180.0
                while time.time() < deadline:
                    try:
                        msg = sub_q.get(timeout=15.0)
                        frame = f"event: {msg['event']}\ndata: {json.dumps(msg['data'], ensure_ascii=False)}\n\n"
                        self.wfile.write(frame.encode("utf-8"))
                        self.wfile.flush()
                    except Exception:
                        self.wfile.write(b": keepalive\n\n")
                        self.wfile.flush()
            except Exception:
                pass
            finally:
                agent_bus.unsubscribe_sse(sub_q)
            return
        if u.path == "/.well-known/oauth-protected-resource":
            origin = self._public_origin()
            self._json(
                200,
                {
                    "resource": f"{origin}/mcp",
                    "authorization_servers": [origin],
                    "bearer_methods_supported": ["header"],
                    "scopes_supported": list(VALID_SCOPES),
                },
            )
            return
        if u.path == "/.well-known/oauth-authorization-server":
            origin = self._public_origin()
            self._json(
                200,
                {
                    "issuer": origin,
                    "authorization_endpoint": f"{origin}/oauth/authorize",
                    "token_endpoint": f"{origin}/oauth/token",
                    "registration_endpoint": f"{origin}/oauth/register",
                    "response_types_supported": ["code"],
                    "grant_types_supported": ["authorization_code"],
                    "code_challenge_methods_supported": ["S256"],
                    "token_endpoint_auth_methods_supported": ["none"],
                    "scopes_supported": list(VALID_SCOPES),
                },
            )
            return
        if u.path == "/oauth/authorize":
            q0 = parse_qs(u.query)
            cid = q0.get("client_id", [""])[0]
            ruri = q0.get("redirect_uri", [""])[0]
            st_val = q0.get("state", [""])[0]
            chal = q0.get("code_challenge", [""])[0]
            cmeth = q0.get("code_challenge_method", ["S256"])[0]
            cname = cid or "外部 MCP 应用"
            with _OAUTH_LOCK:
                cli = _load_oauth_unlocked().get("clients", {}).get(cid)
                if isinstance(cli, dict) and cli.get("client_name"):
                    cname = str(cli["client_name"])
            page = (
                OAUTH_CONSENT_PAGE.replace("__CLIENT__", _html.escape(cname))
                .replace("__ERR__", "")
                .replace("__CID__", _html.escape(cid))
                .replace("__RURI__", _html.escape(ruri))
                .replace("__STATE__", _html.escape(st_val))
                .replace("__CHAL__", _html.escape(chal))
                .replace("__CMETH__", _html.escape(cmeth))
            )
            self._html(200, page)
            return
        if not self._auth():
            return
        q = parse_qs(u.query)
        agent = getattr(self, "agent", "")
        ip = self._client_ip()
        try:
            if u.path == "/mcp":
                accept = (self.headers.get("Accept") or "").lower()
                if "text/event-stream" in accept or q.get("stream", [""])[0] == "1":
                    payload = (
                        f": truemem-mcp v{SERVER_VERSION} tools={len(TOOLS)}\n"
                        f"event: message\n"
                        f"data: {json.dumps({'jsonrpc': '2.0', 'method': 'notifications/tools/list_changed', 'params': {'server_version': SERVER_VERSION, 'tool_count': len(TOOLS)}}, ensure_ascii=False)}\n\n"
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Accel-Buffering", "no")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                self._json(200, {"name": "truemem", "version": SERVER_VERSION, "tool_count": len(TOOLS), "tool_names": [t["name"] for t in TOOLS]})
            elif u.path == "/api/v1/stats":
                if not self._require_scope("memory:read"):
                    return
                self._json(200, stats())
            elif u.path == "/api/v1/sync/pull":
                if not self._require_scope("memory:read"):
                    return
                inc_ws = q.get("include_workspaces", ["1"])[0] not in ("0", "false")
                res_p = build_sync_pull_payload(
                    viewer=agent,
                    limit=int(q.get("limit", ["500"])[0]),
                    offset=int(q.get("offset", ["0"])[0]),
                    include_workspaces=inc_ws,
                )
                append_audit("sync_pull", agent=agent, ip=ip, path=u.path, status=200, detail=f"sess={len(res_p['sessions'])} ws={len(res_p['workspace_files'])}")
                self._json(200, res_p)
            elif u.path == "/api/v1/workspace/list":
                if not self._require_scope("memory:read"):
                    return
                self._json(
                    200,
                    workspace_fs.list_workspace(
                        WORKSPACES,
                        OPS,
                        viewer=agent,
                        target_bot=q.get("bot", [""])[0],
                        folder=q.get("folder", [""])[0],
                        recursive=q.get("recursive", [""])[0] in ("1", "true"),
                    ),
                )
            elif u.path == "/api/v1/workspace/read":
                if not self._require_scope("memory:read"):
                    return
                self._json(
                    200,
                    workspace_fs.read_workspace_file(
                        WORKSPACES,
                        OPS,
                        viewer=agent,
                        rel_path=q.get("path", [""])[0],
                        target_bot=q.get("bot", [""])[0],
                        offset_chars=int(q.get("offset_chars", ["0"])[0]),
                        max_chars=int(q.get("max_chars", ["30000"])[0]),
                    ),
                )
            elif u.path == "/api/v1/workspace/grants":
                if not self._require_boss():
                    return
                self._json(200, {"grants": workspace_fs.load_folder_grants(OPS)})
            elif u.path == "/api/v1/search":
                if not self._require_scope("memory:read"):
                    return
                qv = q.get("q", [""])[0]
                append_audit("search", agent=agent, ip=ip, path=u.path, detail=f"q_len={len(qv)}")
                self._json(200, search_structured(qv, int(q.get("limit", ["10"])[0]), int(q.get("offset", ["0"])[0]), viewer=agent))
            elif u.path == "/api/v1/my-work":
                if not self._require_scope("ticket:access"):
                    return
                from apps.gateway.my_work_ecology_cache import format_server_timing
                skip_chk = q.get("skip_checkin", ["0"])[0] in ("1", "true", "yes")
                res_mw = get_my_work(agent, skip_checkin=skip_chk)
                self._json(200, res_mw, extra_headers={"Server-Timing": format_server_timing(res_mw.get("timing_ms") or {})})
            elif u.path == "/api/v1/documents":
                if not self._require_scope("memory:read"):
                    return
                self._json(
                    200,
                    {
                        "documents": list_documents(
                            owner=agent,
                            prefix=q.get("prefix", [""])[0],
                            limit=int(q.get("limit", ["50"])[0]),
                            target_bot=q.get("bot", [""])[0],
                        )
                    },
                )
            elif u.path == "/api/v1/document":
                if not self._require_scope("memory:read"):
                    return
                self._json(
                    200,
                    get_document(
                        viewer=agent,
                        session_id=q.get("session_id", [""])[0],
                        rel_path=q.get("path", [""])[0],
                        target_bot=q.get("bot", [""])[0],
                        offset_chars=int(q.get("offset_chars", ["0"])[0]),
                        max_chars=int(q.get("max_chars", ["20000"])[0]),
                    ),
                )
            elif u.path == "/api/v1/hot-rules":
                if not self._require_scope("memory:read"):
                    return
                self._json(200, {"content": hot_rules()})
            elif u.path == "/api/v1/brief":
                if not self._require_scope("memory:read"):
                    return
                self._json(200, brief())
            elif u.path == "/api/v1/tickets":
                if not self._require_scope("ticket:access"):
                    return
                self._json(
                    200,
                    {
                        "tickets": list_tickets(
                            to=q.get("to", [""])[0],
                            state=q.get("state", [""])[0],
                            limit=int(q.get("limit", ["50"])[0]),
                            viewer=agent,
                        )
                    },
                )
            elif u.path == "/api/v1/relay":
                if not self._require_scope("relay:access"):
                    return
                lim_r = int(q.get("limit", ["50"])[0] or "50")
                self._json(
                    200,
                    {
                        "self_agent": agent,
                        "scopes": get_agent_scopes(agent),
                        "messages": relay_list(lim=lim_r, agent=agent),
                        "members": sorted(agent_tokens().keys()),
                    },
                )
            elif u.path == "/api/v1/members":
                if not self._require_boss():
                    return
                toks = agent_tokens()
                meta = member_meta()
                active = _last_active_map()
                hbs = load_heartbeats()
                cfg = pair_cfg()
                items = cfg if isinstance(cfg, list) else ([cfg] if isinstance(cfg, dict) and cfg else [])
                paired_agents = {str(it.get("agent")) for it in items if isinstance(it, dict) and it.get("code")}
                out = []
                for name in sorted(toks.keys()):
                    m = meta.get(name) if isinstance(meta.get(name), dict) else None
                    prof = get_agent_profile(name)
                    hb = hbs.get(name.lower(), {}) if isinstance(hbs.get(name.lower()), dict) else {}
                    out.append(
                        {
                            "agent": name,
                            "role": prof["role"],
                            "tier": prof["tier"],
                            "department": prof["department"],
                            "dept_peer_read": prof["dept_peer_read"],
                            "connected_departments": prof["connected_departments"],
                            "connected_bots": prof["connected_bots"],
                            "expected_checkin_hours": prof["expected_checkin_hours"],
                            "device_type": prof["device_type"],
                            "scopes": prof["scopes"],
                            "has_pair_code": name in paired_agents,
                            "last_active": active.get(name, ""),
                            "last_checkin": hb.get("last_checkin", ""),
                            "checkin_status": hb.get("status", ""),
                            "legacy_whitelist": m is None,
                        }
                    )
                self._json(200, {"members": out})
            elif u.path == "/api/v1/audit":
                if not self._require_boss():
                    return
                self._json(200, {"events": read_audit_tail(int(q.get("limit", ["50"])[0]))})
            elif u.path == "/api/v1/schedules":
                if not self._require_boss():
                    return
                self._json(200, {"schedules": load_schedules()})
            elif u.path == "/api/v1/bots/summary":
                if not self._require_boss():
                    return
                self._json(200, {"bots": bots_summary()})
            elif u.path == "/api/v1/bus/poll":
                if not self._require_scope("ticket:access"):
                    return
                res_bp = agent_bus.poll_bus_events(
                    OPS,
                    agent=("boss" if agent == "master" else agent),
                    cursor=int(q.get("cursor", ["0"])[0] or "0"),
                    include_non_wake=q.get("include_non_wake", ["0"])[0] in ("1", "true"),
                    mark_delivered=q.get("mark_delivered", ["1"])[0] not in ("0", "false"),
                    limit=int(q.get("limit", ["20"])[0] or "20"),
                )
                self._json(200, res_bp)
            elif u.path == "/api/v1/bus/events":
                if not self._require_scope("ticket:access"):
                    return
                evs = agent_bus.list_recent_bus_events(
                    OPS,
                    viewer=("boss" if agent == "master" else agent),
                    limit=int(q.get("limit", ["40"])[0] or "40"),
                    thread_id=q.get("thread_id", [""])[0],
                )
                self._json(200, {"events": evs})
            elif u.path == "/api/v1/drop":
                drops = agent_bus.list_active_drops(viewer=("boss" if agent == "master" else agent))
                self._json(200, {"drops": drops})
            elif u.path == "/api/v1/ecology":
                if not self._require_scope("memory:read"):
                    return
                actor_name = "boss" if agent == "master" else agent
                self._json(200, org_ecology.get_ecology_snapshot(DB, WORKSPACES, OPS, viewer=actor_name))
            elif u.path == "/api/v1/security/telemetry":
                if not self._require_scope("memory:read"):
                    return
                self._json(200, provenance_auth.get_security_telemetry_summary(OPS))
            elif u.path == "/api/v1/export":
                if not self._require_boss():
                    return
                target_ag = q.get("agent", [""])[0].strip()
                fmt = q.get("format", ["zip"])[0].strip().lower()
                if fmt == "json":
                    recs = _collect_export_sessions(target_ag)
                    manifest = {
                        "exported_at": _utc_now_str(),
                        "exported_by": agent,
                        "scope_agent": target_ag or "all",
                        "session_count": len(recs),
                        "message_count": sum(len(x["messages"]) for x in recs),
                        "sessions": recs,
                    }
                    append_audit("data_export", agent=agent, ip=ip, path=u.path, status=200, detail=f"target={target_ag or 'all'} format=json count={len(recs)}")
                    self._json(200, manifest)
                else:
                    zip_bytes, manifest = build_export_zip(target_agent=target_ag, exported_by=agent)
                    append_audit("data_export", agent=agent, ip=ip, path=u.path, status=200, detail=f"target={target_ag or 'all'} format=zip files={len(manifest['files'])}")
                    fname = f"truemem_{_safe_zip_segment(target_ag or 'all', 'all')}.zip"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/zip")
                    self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(fname)}")
                    self.send_header("Content-Length", str(len(zip_bytes)))
                    self._security_headers()
                    self.end_headers()
                    self.wfile.write(zip_bytes)
            else:
                self._json(
                    404,
                    {
                        "error": "not found",
                        "endpoints": [
                            "GET /relay",
                            "POST /api/v1/pair",
                            "GET /api/v1/members",
                            "POST /api/v1/members",
                            "POST /api/v1/members/update",
                            "POST /api/v1/members/revoke",
                            "POST /api/v1/members/reset-pair",
                            "GET /api/v1/audit",
                            "GET /api/v1/stats",
                            "GET /api/v1/search?q=",
                            "GET /api/v1/hot-rules",
                            "GET /api/v1/brief",
                            "GET /api/v1/tickets",
                            "POST /api/v1/tickets",
                            "POST /api/v1/tickets/update",
                            "GET /api/v1/relay",
                            "POST /api/v1/relay",
                            "POST /api/v1/memories",
                        ],
                    },
                )
        except PermissionError as e:
            self._json(403, {"error": str(e)})
        except LookupError as e:
            self._json(404, {"error": str(e)})
        except ValueError as e:
            self._json(400, {"error": str(e)})
        except Exception as e:
            self._json(500, {"error": str(e)})

    def do_PUT(self) -> None:
        self._json(405, {"error": "method not allowed"})

    do_DELETE = do_PUT

    def do_POST(self) -> None:
        u = urlparse(self.path)
        ip = self._client_ip()

        if u.path == "/api/v1/drop/claim":
            ok_body, req = self._read_json_body()
            if not ok_body or req is None:
                return
            res_c = agent_bus.claim_secret_drop(
                code=str(req.get("code") or ""),
                client_ip=ip,
                consume=bool(req.get("consume", True)),
            )
            st_code = int(res_c.pop("status", 200)) if not res_c.get("ok") else 200
            append_audit("secret_drop_claim", ip=ip, path=u.path, status=st_code, detail="ok" if res_c.get("ok") else res_c.get("error", ""))
            self._json(st_code, res_c)
            return

        if u.path == "/api/v1/drop/burn":
            ok_body, req = self._read_json_body()
            if not ok_body or req is None:
                return
            burned = agent_bus.burn_secret_drop(code=str(req.get("code") or ""))
            self._json(200, {"ok": True, "burned": burned})
            return

        if u.path == "/oauth/register":
            ok_body, req = self._read_json_body()
            if not ok_body or req is None:
                return
            try:
                rec = oauth_register_client(req)
                append_audit("oauth_register", ip=ip, path=u.path, status=201, detail=f"client={rec['client_id']}")
                self._json(201, rec)
            except ValueError as e:
                self._json(400, {"error": "invalid_client_metadata", "error_description": str(e)})
            return

        if u.path == "/oauth/authorize":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > MAX_JSON_BODY_BYTES:
                    self._json(413, {"error": "payload too large"})
                    return
                raw_b = self.rfile.read(length).decode("utf-8", errors="replace")
                ctype = (self.headers.get("Content-Type") or "").lower()
                if "application/json" in ctype:
                    form_j = json.loads(raw_b or "{}")
                    cid = str(form_j.get("client_id") or "")
                    ruri = str(form_j.get("redirect_uri") or "")
                    st_val = str(form_j.get("state") or "")
                    chal = str(form_j.get("code_challenge") or "")
                    cmeth = str(form_j.get("code_challenge_method") or "S256")
                    ag_name = str(form_j.get("agent_name") or "")
                    dept = str(form_j.get("department") or "")
                    tier = str(form_j.get("tier") or "executor")
                    scopes = form_j.get("scopes") if isinstance(form_j.get("scopes"), list) else list(DEFAULT_NEW_BOT_SCOPES)
                    bsec = str(form_j.get("boss_secret") or "")
                    is_json = True
                else:
                    fd = parse_qs(raw_b, keep_blank_values=True)
                    cid = fd.get("client_id", [""])[0]
                    ruri = fd.get("redirect_uri", [""])[0]
                    st_val = fd.get("state", [""])[0]
                    chal = fd.get("code_challenge", [""])[0]
                    cmeth = fd.get("code_challenge_method", ["S256"])[0]
                    ag_name = fd.get("agent_name", [""])[0]
                    dept = fd.get("department", [""])[0]
                    tier = fd.get("tier", ["executor"])[0]
                    scopes = fd.get("scope") or list(DEFAULT_NEW_BOT_SCOPES)
                    bsec = fd.get("boss_secret", [""])[0]
                    is_json = False
                code = oauth_issue_code(
                    client_id=cid,
                    redirect_uri=ruri,
                    code_challenge=chal,
                    code_challenge_method=cmeth,
                    agent_name=ag_name,
                    department=dept,
                    tier=tier,
                    scopes=scopes,
                    boss_secret=bsec,
                )
                append_audit("oauth_authorize", agent=ag_name.strip().lower(), ip=ip, path=u.path, status=302, detail=f"client={cid}")
                if is_json:
                    self._json(200, {"code": code, "state": st_val})
                    return
                parsed_r = urlparse(ruri)
                q_params = parse_qs(parsed_r.query)
                q_params["code"] = [code]
                if st_val:
                    q_params["state"] = [st_val]
                new_q = urlencode([(k, v[0]) for k, v in q_params.items()])
                redir = urlunparse((parsed_r.scheme, parsed_r.netloc, parsed_r.path, parsed_r.params, new_q, parsed_r.fragment))
                self.send_response(302)
                self.send_header("Location", redir)
                self._security_headers()
                self.end_headers()
            except (PermissionError, ValueError) as e:
                if "application/json" in (self.headers.get("Content-Type") or "").lower():
                    self._json(400 if isinstance(e, ValueError) else 403, {"error": str(e)})
                    return
                err_html = f'<div class="err">{_html.escape(str(e))}</div>'
                page = (
                    OAUTH_CONSENT_PAGE.replace("__CLIENT__", _html.escape(locals().get("cid", "外部应用")))
                    .replace("__ERR__", err_html)
                    .replace("__CID__", _html.escape(locals().get("cid", "")))
                    .replace("__RURI__", _html.escape(locals().get("ruri", "")))
                    .replace("__STATE__", _html.escape(locals().get("st_val", "")))
                    .replace("__CHAL__", _html.escape(locals().get("chal", "")))
                    .replace("__CMETH__", _html.escape(locals().get("cmeth", "S256")))
                )
                self._html(400, page)
            return

        if u.path == "/oauth/token":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length < 0 or length > MAX_JSON_BODY_BYTES:
                    self._json(413, {"error": "payload too large"})
                    return
                raw_b = self.rfile.read(length).decode("utf-8", errors="replace")
                ctype = (self.headers.get("Content-Type") or "").lower()
                if "application/json" in ctype:
                    td = json.loads(raw_b or "{}")
                    code_v = str(td.get("code") or "")
                    ver_v = str(td.get("code_verifier") or "")
                    ruri_v = str(td.get("redirect_uri") or "")
                    cid_v = str(td.get("client_id") or "")
                else:
                    fd = parse_qs(raw_b, keep_blank_values=True)
                    code_v = fd.get("code", [""])[0]
                    ver_v = fd.get("code_verifier", [""])[0]
                    ruri_v = fd.get("redirect_uri", [""])[0]
                    cid_v = fd.get("client_id", [""])[0]
                tok_res = oauth_exchange_token(code=code_v, code_verifier=ver_v, redirect_uri=ruri_v, client_id=cid_v)
                append_audit("oauth_token_issued", agent=tok_res["agent"], ip=ip, path=u.path, status=200, detail=f"client={cid_v}")
                self._json(200, tok_res)
            except (PermissionError, ValueError) as e:
                self._json(400, {"error": "invalid_grant", "error_description": str(e)})
            return

        if u.path == "/api/v1/pair":
            ok_rate, wait_sec = _check_pair_rate_limit(ip)
            if not ok_rate:
                append_audit("pair_locked", ip=ip, path=u.path, status=429, detail=f"wait={wait_sec}s")
                self._json(429, {"error": f"尝试次数过多，请 {wait_sec} 秒后再试"})
                return
            ok_body, req = self._read_json_body()
            if not ok_body or req is None:
                return
            cfg = pair_cfg()
            items = cfg if isinstance(cfg, list) else ([cfg] if isinstance(cfg, dict) and cfg else [])
            code_in = str(req.get("code", "")).strip()
            toks = agent_tokens()
            now_t = time.time()
            matched_item = None
            for it in items:
                if (
                    isinstance(it, dict)
                    and it.get("code")
                    and now_t < float(it.get("exp") or 0)
                    and code_in
                    and _const_eq(code_in, str(it["code"]))
                ):
                    matched_item = it
            if matched_item:
                agent_name = str(matched_item.get("agent") or "")
                tok = toks.get(agent_name, "")
                if tok:
                    _clear_pair_failure(ip)
                    append_audit("pair_ok", agent=agent_name, ip=ip, path=u.path, status=200)
                    self._json(200, {"token": tok, "agent": agent_name, "scopes": get_agent_scopes(agent_name)})
                    return
            cnt = _record_pair_failure(ip)
            append_audit("pair_fail", ip=ip, path=u.path, status=401, detail=f"fail_count={cnt}")
            self._json(401, {"error": "配对码不对或已过期"})
            return

        if not self._auth():
            return
        ok_body, req = self._read_json_body()
        if not ok_body or req is None:
            return
        agent = getattr(self, "agent", "api")

        try:
            if u.path == "/api/v1/members":
                if not self._require_boss():
                    return
                name = str(req.get("name", "")).strip().lower()
                if not name or not all(c.isalnum() or c in "-_" for c in name):
                    self._json(400, {"error": "名字只能字母数字-_"})
                    return
                role = str(req.get("role", "")).strip()[:160]
                dtype = str(req.get("device_type", "mcp_remote")).strip()
                if dtype not in VALID_DEVICE_TYPES:
                    dtype = "mcp_remote"
                tier = str(req.get("tier", "executor")).strip().lower()
                if tier not in VALID_TIERS:
                    tier = "executor"
                department = str(req.get("department", "")).strip()[:40]
                dept_peer_read = bool(req.get("dept_peer_read", False))
                conn_depts = _clean_str_list(req.get("connected_departments"))
                conn_bots = [x.lower() for x in _clean_str_list(req.get("connected_bots"))]
                try:
                    chk_h = max(0, min(int(req.get("expected_checkin_hours", 24)), 720))
                except Exception:
                    chk_h = 24
                scopes = normalize_scopes(req.get("scopes"), default=DEFAULT_NEW_BOT_SCOPES)

                tf = OPS / "agent_tokens.json"
                toks = agent_tokens()
                is_new = name not in toks
                if is_new:
                    toks[name] = _make_member_token(name)
                    _save_json_private(tf, toks)

                # 保存新 Bot 的职责、部门、连线与权限；已有存量成员只有显式传了字段才写入 meta
                meta = member_meta()
                profile_keys = ("scopes", "role", "device_type", "tier", "department", "dept_peer_read", "connected_departments", "connected_bots", "expected_checkin_hours")
                if is_new or any(k in req for k in profile_keys):
                    prev = meta.get(name) if isinstance(meta.get(name), dict) else {}
                    meta[name] = {
                        "role": role if ("role" in req or is_new) else prev.get("role", ""),
                        "tier": tier if ("tier" in req or is_new) else prev.get("tier", "executor"),
                        "department": department if ("department" in req or is_new) else prev.get("department", ""),
                        "dept_peer_read": dept_peer_read if ("dept_peer_read" in req or is_new) else bool(prev.get("dept_peer_read", False)),
                        "connected_departments": conn_depts if ("connected_departments" in req or is_new) else prev.get("connected_departments", []),
                        "connected_bots": conn_bots if ("connected_bots" in req or is_new) else prev.get("connected_bots", []),
                        "expected_checkin_hours": chk_h if ("expected_checkin_hours" in req or is_new) else int(prev.get("expected_checkin_hours", 24)),
                        "device_type": dtype if ("device_type" in req or is_new) else prev.get("device_type", "mcp_remote"),
                        "scopes": scopes if ("scopes" in req or is_new) else get_agent_scopes(name),
                        "created_at": prev.get("created_at") or _utc_now_str(),
                    }
                    _save_member_meta(meta)

                eff_scopes = get_agent_scopes(name)
                pair_code = ""
                if "relay:access" in eff_scopes:
                    pf = OPS / "pair.json"
                    cfg = pair_cfg()
                    items = cfg if isinstance(cfg, list) else ([cfg] if isinstance(cfg, dict) and cfg else [])
                    ex = [x for x in items if isinstance(x, dict) and x.get("agent") == name]
                    if ex:
                        pair_code = str(ex[0]["code"])
                    else:
                        pair_code = "".join(secrets.choice("0123456789") for _ in range(8))
                        ttl = NEW_BOT_PAIR_TTL_SEC if is_new else (10 * 365 * 86400)
                        items.append({"code": pair_code, "agent": name, "exp": time.time() + ttl})
                        _save_json_private(pf, items)

                append_audit("member_add", agent=agent, ip=ip, path=u.path, status=200, detail=f"target={name} dept={department} tier={tier} scopes={','.join(eff_scopes)}")
                prof_out = get_agent_profile(name)
                resp_obj: dict = {
                    "agent": name,
                    "role": prof_out["role"],
                    "tier": prof_out["tier"],
                    "department": prof_out["department"],
                    "dept_peer_read": prof_out["dept_peer_read"],
                    "connected_departments": prof_out["connected_departments"],
                    "connected_bots": prof_out["connected_bots"],
                    "expected_checkin_hours": prof_out["expected_checkin_hours"],
                    "device_type": prof_out["device_type"],
                    "scopes": eff_scopes,
                    "pair_code": pair_code,
                    "note": "默认开通专属工作区读写与工单通道；仅勾选通讯录权限时签发配对码；新 Bot 独立钥匙仅在创建时返回一次",
                }
                if is_new:
                    resp_obj["token"] = toks[name]
                self._json(200, resp_obj)
                return

            if u.path == "/api/v1/members/update":
                if not self._require_boss():
                    return
                name = str(req.get("name", "")).strip().lower()
                toks = agent_tokens()
                if not name or name not in toks:
                    self._json(404, {"error": "成员不存在"})
                    return
                meta = member_meta()
                prev = meta.get(name) if isinstance(meta.get(name), dict) else {}
                new_scopes = normalize_scopes(req.get("scopes"), default=get_agent_scopes(name))
                new_role = str(req.get("role", prev.get("role", ""))).strip()[:160]
                new_type = str(req.get("device_type", prev.get("device_type", "mcp_remote"))).strip()
                if new_type not in VALID_DEVICE_TYPES:
                    new_type = "mcp_remote"
                new_tier = str(req.get("tier", prev.get("tier", "executor"))).strip().lower()
                if new_tier not in VALID_TIERS:
                    new_tier = "executor"
                new_dept = str(req.get("department", prev.get("department", ""))).strip()[:40]
                new_peer = bool(req.get("dept_peer_read", prev.get("dept_peer_read", False)))
                new_c_depts = _clean_str_list(req["connected_departments"]) if "connected_departments" in req else _clean_str_list(prev.get("connected_departments"))
                new_c_bots = [x.lower() for x in (_clean_str_list(req["connected_bots"]) if "connected_bots" in req else _clean_str_list(prev.get("connected_bots")))]
                try:
                    new_chk = max(0, min(int(req.get("expected_checkin_hours", prev.get("expected_checkin_hours", 24))), 720))
                except Exception:
                    new_chk = 24
                new_sched_mode = str(req.get("schedule_mode", prev.get("schedule_mode", ""))).strip().lower()
                if new_sched_mode not in ("polling_30m", "on_demand"):
                    new_sched_mode = "on_demand" if (new_chk == 0 or new_tier in ("coordinator", "owner", "boss")) else "polling_30m"
                new_caps = [x.lower() for x in (_clean_str_list(req["capabilities"]) if "capabilities" in req else _clean_str_list(prev.get("capabilities")))]
                meta[name] = {
                    "role": new_role,
                    "tier": new_tier,
                    "department": new_dept,
                    "dept_peer_read": new_peer,
                    "connected_departments": new_c_depts,
                    "connected_bots": new_c_bots,
                    "capabilities": new_caps,
                    "expected_checkin_hours": new_chk,
                    "schedule_mode": new_sched_mode,
                    "device_type": new_type,
                    "webhook_url": str(req.get("webhook_url", prev.get("webhook_url", ""))).strip()[:400],
                    "scopes": new_scopes,
                    "created_at": prev.get("created_at") or _utc_now_str(),
                    "updated_at": _utc_now_str(),
                }
                _save_member_meta(meta)
                append_audit("member_update", agent=agent, ip=ip, path=u.path, status=200, detail=f"target={name} dept={new_dept} tier={new_tier} scopes={','.join(new_scopes)}")
                self._json(
                    200,
                    {
                        "ok": True,
                        "agent": name,
                        "role": new_role,
                        "tier": new_tier,
                        "department": new_dept,
                        "dept_peer_read": new_peer,
                        "connected_departments": new_c_depts,
                        "connected_bots": new_c_bots,
                        "expected_checkin_hours": new_chk,
                        "device_type": new_type,
                        "scopes": new_scopes,
                    },
                )
                return

            if u.path == "/api/v1/members/revoke":
                if not self._require_boss():
                    return
                name = str(req.get("name", "")).strip().lower()
                if not name or name in ("boss", "master"):
                    self._json(400, {"error": "禁止吊销 boss/master"})
                    return
                tf = OPS / "agent_tokens.json"
                toks = agent_tokens()
                removed = name in toks
                if removed: toks.pop(name, None); _save_json_private(tf, toks)
                pf = OPS / "pair.json"; cfg = pair_cfg()
                items = cfg if isinstance(cfg, list) else ([cfg] if isinstance(cfg, dict) and cfg else [])
                new_items = [x for x in items if not (isinstance(x, dict) and x.get("agent") == name)]
                if len(new_items) != len(items): _save_json_private(pf, new_items)
                meta = member_meta()
                revoked_meta = meta.pop(name, None)
                if revoked_meta is not None: _save_member_meta(meta)
                from plugins.org_proactive.bot_offboard_hook import on_bot_revoked
                offboard = on_bot_revoked(OPS, name, meta_snapshot=revoked_meta)
                append_audit("member_revoke", agent=agent, ip=ip, path=u.path, status=200, detail=f"target={name} removed={removed}")
                self._json(200, {"ok": True, "agent": name, "revoked": removed, "offboard": offboard})
                return

            if u.path == "/api/v1/members/reset-pair":
                if not self._require_boss():
                    return
                name = str(req.get("name", "")).strip().lower()
                toks = agent_tokens()
                if not name or name not in toks:
                    self._json(404, {"error": "成员不存在"})
                    return
                rotate_tok = bool(req.get("rotate_token", False))
                if rotate_tok and name not in ("boss", "master"):
                    toks[name] = _make_member_token(name)
                    _save_json_private(OPS / "agent_tokens.json", toks)
                code = "".join(secrets.choice("0123456789") for _ in range(8))
                pf = OPS / "pair.json"
                cfg = pair_cfg()
                items = cfg if isinstance(cfg, list) else ([cfg] if isinstance(cfg, dict) and cfg else [])
                items = [x for x in items if not (isinstance(x, dict) and x.get("agent") == name)]
                items.append({"code": code, "agent": name, "exp": time.time() + 10 * 365 * 86400})
                _save_json_private(pf, items)
                append_audit("pair_reset", agent=agent, ip=ip, path=u.path, status=200, detail=f"target={name} rotate_token={rotate_tok}")
                self._json(200, {"ok": True, "agent": name, "pair_code": code, "token_rotated": rotate_tok})
                return

            if u.path == "/api/v1/checkin":
                if not self._require_scope("ticket:access"):
                    return
                hb = record_checkin(agent, status=str(req.get("status") or "ok"), note=str(req.get("note") or ""))
                append_audit("checkin", agent=agent, ip=ip, path=u.path, status=200, detail=f"status={hb['status']}")
                self._json(200, {"ok": True, "checkin": hb})
                return

            if u.path == "/api/v1/issues":
                if not self._require_scope("ticket:access"):
                    return
                res = report_issue(
                    agent,
                    title=str(req.get("title") or ""),
                    detail=str(req.get("detail") or ""),
                    related_ticket_id=str(req.get("related_ticket_id") or ""),
                    severity=str(req.get("severity") or "high"),
                )
                append_audit("issue_report", agent=agent, ip=ip, path=u.path, status=201, detail=f"id={res['issue_ticket']['id']}")
                self._json(201, res)
                return

            if u.path == "/api/v1/cleanup-proposals":
                if not self._require_scope("ticket:access"):
                    return
                res = propose_cleanup(
                    agent=agent,
                    session_ids=req.get("session_ids"),
                    reason=str(req.get("reason") or ""),
                )
                append_audit("cleanup_propose", agent=agent, ip=ip, path=u.path, status=201, detail=f"count={res['proposed_count']} tk={res['approval_ticket']['id']}")
                self._json(201, res)
                return

            if u.path == "/api/v1/schedules":
                if not self._require_boss():
                    return
                rec = save_schedule(req, created_by="boss")
                append_audit("schedule_save", agent="boss", ip=ip, path=u.path, status=200, detail=f"id={rec['id']} to={rec['to']}")
                self._json(200, {"ok": True, "schedule": rec})
                return

            if u.path == "/api/v1/schedules/run":
                if not self._require_boss():
                    return
                res = run_schedule_now(str(req.get("id") or ""), triggered_by="boss")
                self._json(200, {"ok": True, **res})
                return

            if u.path == "/api/v1/schedules/delete":
                if not self._require_boss():
                    return
                ok_d = delete_schedule(str(req.get("id") or ""))
                self._json(200, {"ok": ok_d})
                return

            if u.path == "/api/v1/tickets":
                if not self._require_scope("ticket:access"):
                    return
                creator = "boss" if agent == "master" else agent
                it = create_ticket(
                    created_by=creator,
                    to=req.get("to", ""),
                    title=req.get("title", ""),
                    status_text=req.get("status_text", ""),
                    goal=req.get("goal", ""),
                    acceptance=req.get("acceptance", ""),
                    ticket_ref=req.get("ticket_ref", ""),
                    priority=str(req.get("priority") or "normal"),
                    reviewer=str(req.get("reviewer") or ""),
                    department=str(req.get("department") or ""),
                    playbook=str(req.get("playbook") or ""),
                    slices=req.get("slices") if isinstance(req.get("slices"), list) else None,
                    pipeline_stages=req.get("pipeline_stages") if isinstance(req.get("pipeline_stages"), list) else None,
                    lead_agent=str(req.get("lead_agent") or ""),
                    collab_group=str(req.get("collab_group") or ""),
                    blind_until_submit=req.get("blind_until_submit") if isinstance(req.get("blind_until_submit"), bool) else None,
                    required_capability=str(req.get("required_capability") or ""),
                )
                append_audit("ticket_create", agent=creator, ip=ip, path=u.path, status=201, detail=f"id={it['id']} to={it['to']}")
                self._json(201, {"ticket": it})
                return

            if u.path == "/api/v1/tickets/update":
                if not self._require_scope("ticket:access"):
                    return
                updater = "boss" if agent == "master" else agent
                it = update_ticket(
                    ticket_id=req.get("id", ""),
                    updated_by=updater,
                    state=req.get("state"),
                    result=req.get("result"),
                    evidence=req.get("evidence"),
                    doc_session_id=req.get("doc_session_id"),
                )
                append_audit("ticket_update", agent=updater, ip=ip, path=u.path, status=200, detail=f"id={it['id']} state={it['state']}")
                self._json(200, {"ticket": it})
                return

            if u.path == "/api/v1/relay":
                if not self._require_scope("relay:access"):
                    return
                sender = "boss" if agent == "master" else agent
                text = str(req.get("text") or "")
                res = relay_post(
                    sender,
                    text,
                    trigger_bus=bool(req.get("trigger_bus", True)),
                    explicit_to=str(req.get("to") or ""),
                    intent=str(req.get("intent") or "request"),
                )
                is_priv = text.strip().startswith("[私密]")
                append_audit("relay_post", agent=sender, ip=ip, path=u.path, status=201, detail="private" if is_priv else f"len={len(text)} masked={res['masked_secrets']} bus={res.get('bus_event_id','')}")
                self._json(201, {**res, "who": sender})
                return

            if u.path == "/api/v1/bus/send":
                if not self._require_scope("ticket:access"):
                    return
                sender = "boss" if agent == "master" else agent
                res = _bus_send_and_mirror(sender, req)
                ev = res["event"]
                append_audit("bus_send", agent=sender, ip=ip, path=u.path, status=201, detail=f"id={ev['event_id']} to={','.join(ev['to'])} intent={ev['intent']} hop={ev['hop']}")
                self._json(201, res)
                return

            if u.path == "/api/v1/bus/ack":
                if not self._require_scope("ticket:access"):
                    return
                sender = "boss" if agent == "master" else agent
                res = agent_bus.ack_bus_event(
                    OPS,
                    agent=sender,
                    event_id=str(req.get("event_id") or ""),
                    status=str(req.get("status") or "acked"),
                    note=str(req.get("note") or ""),
                )
                append_audit("bus_ack", agent=sender, ip=ip, path=u.path, status=200, detail=f"id={res['event_id']} state={res['state']}")
                self._json(200, res)
                return

            if u.path == "/api/v1/drop":
                sender = "boss" if agent == "master" else agent
                summary = agent_bus.create_secret_drop(
                    sender=sender,
                    content=str(req.get("content") or ""),
                    label=str(req.get("label") or ""),
                    target_agent=str(req.get("target_agent") or ""),
                    mcp_url=str(req.get("mcp_url") or ""),
                    ttl_seconds=int(req.get("ttl_seconds") or 600),
                    max_reads=int(req.get("max_reads") or 1),
                )
                origin = self._public_origin()
                drop_url = f"{origin}/drop?c={summary['code']}"
                qr_svg = agent_bus.generate_qr_svg(drop_url, px=196)
                append_audit("secret_drop_create", agent=sender, ip=ip, path=u.path, status=201, detail=f"id={summary['drop_id']} target={summary['target_agent'] or 'any'}")
                self._json(201, {"ok": True, **summary, "url": drop_url, "qr_svg": qr_svg})
                return

            if u.path == "/api/v1/ecology/persona":
                if not self._require_scope("memory:write"):
                    return
                actor_name = "boss" if agent == "master" else agent
                rec = org_ecology.update_persona(
                    OPS,
                    agent=actor_name,
                    persona_summary=str(req.get("persona_summary") or ""),
                    thinking_style=str(req.get("thinking_style") or ""),
                    capabilities=req.get("capabilities"),
                    domains=req.get("domains"),
                    preferred_playbooks=req.get("preferred_playbooks"),
                    user_insight_basis=str(req.get("user_insight_basis") or ""),
                )
                append_audit("ecology_persona", agent=actor_name, ip=ip, path=u.path, status=200, detail=f"rev={rec['revision']}")
                self._json(200, {"ok": True, "persona": rec})
                return

            if u.path == "/api/v1/ecology/proposals":
                if not self._require_scope("ticket:access"):
                    return
                actor_name = "boss" if agent == "master" else agent
                res = _handle_org_propose_or_vote(actor_name, req)
                append_audit("ecology_proposal", agent=actor_name, ip=ip, path=u.path, status=200, detail=f"act={res.get('action')}")
                self._json(200, res)
                return

            if u.path == "/api/v1/ecology/collab":
                if not self._require_scope("ticket:access"):
                    return
                actor_name = "boss" if agent == "master" else agent
                res = _handle_org_manage_collab(actor_name, req)
                append_audit("ecology_collab", agent=actor_name, ip=ip, path=u.path, status=200, detail=f"act={res.get('action')}")
                self._json(200, res)
                return

            if u.path == "/api/v1/auth/release/issue":
                if not self._require_boss():
                    return
                from plugins.org_proactive.audit_closure_gates import issue_owner_signed_release
                res = issue_owner_signed_release(OPS, scope=str(req.get("scope") or "cross_window_trust"), note=str(req.get("note") or ""), ticket_id=str(req.get("ticket_id") or ""), ttl_hours=float(req.get("ttl_hours") or 24), one_time=bool(req.get("one_time", False)))
                self._json(200, res)
                return
            if u.path == "/api/v1/auth/release/verify":
                from plugins.org_proactive.audit_closure_gates import verify_owner_signed_release
                self._json(200, verify_owner_signed_release(OPS, str(req.get("token") or req.get("release_id") or ""), expected_scope=str(req.get("scope") or ""), consume=False))
                return
            if u.path == "/api/v1/auth/totp/setup":
                if not self._require_boss():
                    return
                res = provenance_auth.enroll_owner_totp(
                    OPS,
                    account_label=str(req.get("account_label") or "Owner"),
                    issuer="TrueMem",
                    rotate=bool(req.get("rotate", False)),
                )
                append_audit("owner_totp_setup", agent="boss", ip=ip, path=u.path, status=200, detail=f"fp={res.get('fingerprint','')}")
                self._json(200, res)
                return

            if u.path == "/api/v1/auth/pubkeys":
                if not self._require_boss():
                    return
                act_pk = str(req.get("action") or "register").strip().lower()
                if act_pk == "revoke":
                    res = provenance_auth.revoke_owner_pubkey(
                        OPS,
                        key_id_or_fp=str(req.get("key_id") or req.get("fingerprint") or ""),
                        reason=str(req.get("reason") or ""),
                    )
                else:
                    res = provenance_auth.register_owner_pubkey(
                        OPS,
                        key_type=str(req.get("key_type") or "passkey_webauthn"),
                        public_key=str(req.get("public_key") or ""),
                        label=str(req.get("label") or ""),
                        registered_by="owner",
                    )
                append_audit("owner_pubkey", agent="boss", ip=ip, path=u.path, status=200, detail=f"act={act_pk}")
                self._json(200, res)
                return

            if u.path == "/api/v1/auth/challenge/resolve":
                if not self._require_boss():
                    return
                res = provenance_auth.resolve_owner_challenge(
                    OPS,
                    challenge_id=str(req.get("challenge_id") or ""),
                    decision=str(req.get("decision") or "approve"),
                    totp_code=str(req.get("totp_code") or ""),
                    pass_window_minutes=int(req.get("pass_window_minutes") or 30),
                    note=str(req.get("note") or ""),
                )
                chk = res.get("challenge") or {}
                tid_bound = str(chk.get("ticket_id") or "").strip()
                if res.get("decision") == "approve" and tid_bound and isinstance(chk.get("owner_stamp"), dict):
                    with _TICKET_LOCK:
                        items_all = _load_tickets_unlocked()
                        for it_b in items_all:
                            if str(it_b.get("id") or "") == tid_bound:
                                it_b["owner_stamp"] = chk["owner_stamp"]
                                it_b["origin_trust"] = provenance_auth.evaluate_origin_trust(
                                    OPS,
                                    actor=str(it_b.get("created_by") or "owner"),
                                    raw_text=f"{it_b.get('title') or ''} {it_b.get('status_text') or ''} {it_b.get('goal') or ''}",
                                    owner_stamp=chk["owner_stamp"],
                                )
                                _save_json_private(_tickets_path(), items_all)
                                break
                req_ag = str(chk.get("requested_by") or "").strip()
                if req_ag:
                    try:
                        agent_bus.send_bus_event(
                            OPS,
                            sender="owner",
                            to=[req_ag],
                            intent="notify",
                            topic=f"[主人签章批复] {chk.get('challenge_id','')}",
                            message=f"验证挑战 {chk.get('challenge_id','')} 已由空间主人处理：state={chk.get('state','')}。",
                            known_members=list(agent_tokens().keys()),
                        )
                    except Exception:
                        pass
                append_audit("owner_challenge_resolve", agent="boss", ip=ip, path=u.path, status=200, detail=f"id={chk.get('challenge_id','')} st={chk.get('state','')}")
                self._json(200, res)
                return

            if u.path == "/api/v1/memories":
                if not self._require_scope("memory:write"):
                    return
                source = str(req.get("source") or agent) if agent == "master" else agent
                res = write_memory(req.get("content"), req.get("title", ""), source)
                append_audit("memory_write", agent=source, ip=ip, path=u.path, status=201, detail=f"{res.get('session_id','')} masked={res['masked_secrets']}")
                self._json(201, res)
                return

            if u.path == "/api/v1/workspace/write":
                if not self._require_scope("memory:write"):
                    return
                res = workspace_fs.write_workspace_file(
                    WORKSPACES,
                    OPS,
                    actor=agent,
                    rel_path=str(req.get("path") or ""),
                    content=str(req.get("content") or ""),
                    target_bot=str(req.get("bot") or ""),
                    append=bool(req.get("append", False)),
                )
                append_audit("workspace_write", agent=agent, ip=ip, path=u.path, status=201, detail=f"{res['bot']}/{res['path']} {res['action']}")
                self._json(201, res)
                return

            if u.path == "/api/v1/workspace/mkdir":
                if not self._require_scope("memory:write"):
                    return
                res = workspace_fs.mkdir_workspace(
                    WORKSPACES,
                    OPS,
                    actor=agent,
                    folder=str(req.get("folder") or ""),
                    target_bot=str(req.get("bot") or ""),
                )
                append_audit("workspace_mkdir", agent=agent, ip=ip, path=u.path, status=201, detail=f"{res['bot']}/{res['folder']}")
                self._json(201, res)
                return

            if u.path == "/api/v1/workspace/grants":
                if not self._require_boss():
                    return
                rec = workspace_fs.save_folder_grant(
                    OPS,
                    owner=str(req.get("owner") or ""),
                    folder=str(req.get("folder") or ""),
                    grantee=str(req.get("grantee") or ""),
                    mode=str(req.get("mode") or "read"),
                    created_by="boss",
                )
                append_audit("workspace_grant", agent="boss", ip=ip, path=u.path, status=200, detail=f"{rec['owner']}/{rec['folder']}->{rec['grantee']}({rec['mode']})")
                self._json(200, {"ok": True, "grant": rec})
                return

            if u.path == "/api/v1/workspace/grants/revoke":
                if not self._require_boss():
                    return
                ok_r = workspace_fs.revoke_folder_grant(OPS, str(req.get("id") or ""))
                append_audit("workspace_grant_revoke", agent="boss", ip=ip, path=u.path, status=200, detail=f"id={req.get('id','')}")
                self._json(200, {"ok": ok_r})
                return

            if u.path == "/api/v1/workspace/ingest":
                if not self._require_boss():
                    return
                res = workspace_fs.ingest_workspaces_to_archive(
                    WORKSPACES,
                    OPS,
                    DB,
                    target_bot=str(req.get("bot") or ""),
                    force=bool(req.get("force", False)),
                )
                append_audit("workspace_ingest", agent="boss", ip=ip, path=u.path, status=200, detail=f"ins={res['ingested']} upd={res['updated']} skip={res['skipped']}")
                self._json(200, res)
                return

            if u.path == "/api/v1/import":
                if not self._require_scope("memory:write"):
                    return
                source = str(req.get("namespace") or agent) if agent in ("boss", "master") else agent
                if isinstance(req.get("items"), list):
                    res = import_batch(req.get("items"), source=source)
                    append_audit("batch_import", agent=source, ip=ip, path=u.path, status=201, detail=f"ins={res['inserted']} upd={res['updated']} masked={res['masked_count']}")
                    self._json(201, res)
                else:
                    res = write_document(
                        source=source,
                        title=str(req.get("title") or req.get("filename") or ""),
                        content=str(req.get("content") or ""),
                        rel_path=str(req.get("path") or req.get("filename") or ""),
                        date_str=str(req.get("date") or ""),
                        tags=req.get("tags") if isinstance(req.get("tags"), list) else None,
                        external_id=str(req.get("external_id") or ""),
                    )
                    append_audit("doc_import", agent=source, ip=ip, path=u.path, status=201, detail=f"{res['session_id']} {res['action']} masked={res['masked_secrets']}")
                    self._json(201, res)
                return
        except PermissionError as e:
            self._json(403, {"error": str(e)})
            return
        except LookupError as e:
            self._json(404, {"error": str(e)})
            return
        except ValueError as e:
            self._json(400, {"error": str(e)})
            return
        except Exception as e:
            self._json(500, {"error": str(e)})
            return

        if u.path.startswith("/api/v1/"):
            self._json(405, {"error": f"method not allowed on {u.path}"})
            return

        method, rid = req.get("method", ""), req.get("id")
        if method == "initialize":
            req_proto = str((req.get("params") or {}).get("protocolVersion") or "").strip()
            proto = req_proto if req_proto.startswith(("2024-", "2025-")) else "2024-11-05"
            charter = _build_agent_charter(agent)
            result = {
                "protocolVersion": proto,
                "capabilities": {"tools": {"listChanged": True}},
                "serverInfo": {"name": "truemem", "version": SERVER_VERSION, "toolCount": len(TOOLS)},
                "instructions": charter["instructions"],
            }
        elif method == "tools/list":
            ag_scopes = set(get_agent_scopes(agent))
            allowed_tools = [t for t in TOOLS if _TOOL_SCOPES.get(t["name"]) in ag_scopes]
            result = {"tools": allowed_tools}
        elif method == "tools/call":
            p = req.get("params", {})
            tname = str(p.get("name", ""))
            xfh = str(self.headers.get("X-Forwarded-Host") or "").split(",")[0].strip()
            req_host = xfh or str(self.headers.get("Host") or "").split(",")[0].strip()
            inferred_base = ""
            if req_host:
                h_only = req_host.split(":")[0].strip().lower()
                if h_only and h_only not in ("127.0.0.1", "localhost", "::1", "[::1]"):
                    xfp = str(self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
                    sch = xfp if xfp in ("http", "https") else "https"
                    clean_h = req_host.rsplit(":", 1)[0] if req_host.endswith(":8766") else req_host
                    inferred_base = f"{sch}://{clean_h}"
            ok_call, out_text = call(tname, p.get("arguments", {}), agent, public_base_url=inferred_base)
            append_audit("mcp_call", agent=agent, ip=ip, path=u.path, status=200 if ok_call else 403, detail=f"tool={tname}")
            result = {
                "isError": not ok_call,
                "content": [{"type": "text", "text": out_text}],
            }
        elif method.startswith("notifications/"):
            self.send_response(202)
            self.end_headers()
            return
        else:
            self._json(200, {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}})
            return
        self._json(200, {"jsonrpc": "2.0", "id": rid, "result": result})


def _start_scheduler_thread() -> threading.Thread:
    def _loop() -> None:
        while True:
            try:
                tick_due_schedules()
            except Exception:
                pass
            time.sleep(60)

    th = threading.Thread(target=_loop, daemon=True, name="truemem-scheduler")
    th.start()
    return th


def main() -> int:
    global DB, OPS, WORKSPACES
    ap = argparse.ArgumentParser(description="TrueMem HTTP MCP + REST + OAuth 2.1 + 周期工单调度 + 专属子仓 + 团队通讯服务")
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--db-path", type=Path, default=DB)
    ap.add_argument("--ops-dir", type=Path, default=OPS)
    ap.add_argument("--workspaces-dir", type=Path, default=WORKSPACES)
    args = ap.parse_args()
    DB = args.db_path
    OPS = args.ops_dir
    WORKSPACES = args.workspaces_dir
    WORKSPACES.mkdir(parents=True, exist_ok=True)
    _start_scheduler_thread()
    print(f"MCP+REST+OAuth2.1+Scheduler+Tickets+Relay http://{args.host}:{args.port} token={'set' if TOKEN else 'NONE'}", flush=True)
    server = ReusableThreadingHTTPServer((args.host, args.port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
