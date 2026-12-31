#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
TrueMem · 真忆母仓 个人主动引擎 — 第一/二层运行时、声明式驱动器与交接/追踪总线 (proactive_engine.py — V5.0)
纯 Python 3.12+ 标准库实现（sqlite3 + json + re + pathlib），零第三方依赖，
零自然人姓名/本机用户名/业务词/固定盘符硬编码，物理隔离于 ops_memory/engine/（绝不触碰 vault/）。

核心定位：个人主动引擎（Personal Proactive Engine）
1. 向内驱动个人完成「人生决策」（Decision Drive）：收拢跨工具碎片化纠结与未拍板事项，产出带 2~3 枚可执行按钮的极简决策卡；
2. 向内驱动个人完成「人生角色」（Role Drive）：依据用户自定义角色与口味边界，监测失衡与未闭环承诺，产出角色推进卡与追踪闭环；
3. 向外驱动所有 AI 完成「持续进化」（AI Evolution Drive）：蒸馏用户纠偏、拍板与工具报错，经用户审批后写入热规则（SHA-256 快照可回滚），经 MCP 反向赋能全部外部 AI。

三层分治：
- 第三层 (proactive_hooks.py)：纯代码零 Token 机械钩子，无变化绝不唤醒大模型；
- 第二层 (ops_memory/engine/drivers/*.md)：自然语言声明式驱动器（支持用户随时编辑/开关/新建）；
- 第一层 (本模块运行时)：统一调度、副本核查、交接审批卡总线、按钮触发长线追踪闭环、口味学习与 NOTES.md 演进日志。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import dream_agent as dagent  # noqa: E402
import dream_validate as dval  # noqa: E402
import pii_sanitizer as pii  # noqa: E402
import proactive_hooks as phooks  # noqa: E402
import ticket_safety_linter as tlint  # noqa: E402
import workspace_fs as wfs  # noqa: E402

DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DEFAULT_OPS_MEMORY_DIR = REPO_ROOT / "ops_memory"
DEFAULT_VAULT_DIR = REPO_ROOT / "vault"
_TZ_CST = dt.timezone(dt.timedelta(hours=8))
MAX_NOTES_LINES = 240


def _now_cst_dt(ts: float | None = None) -> dt.datetime:
    if ts is not None:
        return dt.datetime.fromtimestamp(ts, _TZ_CST).replace(tzinfo=None)
    return dt.datetime.now(_TZ_CST).replace(tzinfo=None)


def _now_cst_str(ts: float | None = None) -> str:
    return _now_cst_dt(ts).strftime("%Y-%m-%d %H:%M:%S")


def _today_cst_str(ts: float | None = None) -> str:
    return _now_cst_dt(ts).strftime("%Y-%m-%d")

DOMAIN_META: dict[str, dict[str, str]] = {
    "team_ops": {"label": "团队运转", "badge": "TEAM OPS", "desc": "复盘全队每日产出与卡点，自动生成可执行改进与方向工单"},
    "decision": {"label": "人生决策", "badge": "DECISION", "desc": "收拢悬而未决的取舍，逼近清晰拍板"},
    "role": {"label": "角色推进", "badge": "ROLE", "desc": "校准多元人生角色平衡与未闭环承诺"},
    "idea": {"label": "专属点子", "badge": "IDEA", "desc": "从真实跨工具历史思考衍生的高价值切入点"},
    "ai_evolve": {"label": "AI 进化", "badge": "AI EVOLVE", "desc": "把你的纠偏与报错蒸馏为外部 AI 通用铁律"},
}

SAFE_ID_RE = re.compile(r"[^a-zA-Z0-9_\-]+")
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)


def engine_dir_of(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> Path:
    return Path(ops_memory_dir) / "engine"


def drivers_dir_of(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> Path:
    return engine_dir_of(ops_memory_dir) / "drivers"


# ==================== BUILT-IN NEUTRAL DECLARATIVE DRIVERS (LAYER 2) ====================
BUILTIN_DRIVERS: list[dict[str, Any]] = [
    {
        "id": "01_decision_driver",
        "name": "人生决策推进器",
        "domain": "decision",
        "hook": "quiet_after_chat",
        "enabled": True,
        "cooldown_minutes": 120,
        "builtin": True,
        "description": "对话安静后自动回看近期跨工具记录，收拢反复纠结、前提变化或悬而未决的关键取舍，输出带可执行按钮的极简决策卡。",
        "instructions": (
            "你是用户的「人生决策推进器」（仅面向老板本人产出晨间决策卡，绝不向团队 Bot 派发工单）。请只读检视下方近期真实对话摘要、用户角色与口味边界：\n"
            "1. 寻找 1~2 个用户近期真正面临、反复提及但尚未彻底拍板的关键决策点（方向取舍、优先级排序、投入止损、二选一）；\n"
            "2. 严禁虚构事实，每张卡片必须给出真实存在的 evidence_sessions（从上下文 session_id 中挑选）；\n"
            "3. 每张决策卡提供 2 个清晰选项按钮（action_type='decide'）及 1 个「先挂起追踪」（action_type='track'），不要填 ticket_proposal；\n"
            "4. 若近期记录里没有真正值得打扰用户的决策卡点，宁可返回空数组 cards=[]，绝不凑数。"
        ),
    },
    {
        "id": "02_role_driver",
        "name": "人生角色推进器",
        "domain": "role",
        "hook": "schedule_pulse",
        "enabled": True,
        "cooldown_minutes": 240,
        "builtin": True,
        "description": "按早/中/晚节奏对照用户的自定义人生角色清单，发现角色失衡或未闭环承诺，推送轻量推进卡。",
        "instructions": (
            "你是用户的「人生角色推进器」（仅面向老板本人产出晨间推进卡，绝不向团队 Bot 派发工单）。请对照用户的「人生角色清单」与近期跨 AI 记忆：\n"
            "1. 观察哪些角色近期高频出现但存在明确未收尾承诺，或哪些重要角色长期缺位、精力失衡；\n"
            "2. 生成 1~2 张精准的「角色推进卡」，在 role_tag 中标出所属角色名称，用不超过 2 句话说明现状与最小可行动作；\n"
            "3. 每张卡附带「开始长线追踪」(action_type='track') 与「标记已推进」(action_type='decide') 按钮，不要填 ticket_proposal；\n"
            "4. 必须严格引用上下文中真实存在的 session_id，绝不编造；无真实线索则返回 cards=[]。"
        ),
    },
    {
        "id": "03_ideas_driver",
        "name": "记忆衍生点子器",
        "domain": "idea",
        "hook": "new_sessions",
        "enabled": True,
        "cooldown_minutes": 360,
        "builtin": True,
        "description": "在新记忆入库达到阈值时，跨工具串联用户真实思考碎片与未实现灵感，产出带原话依据的专属点子卡（14 天无人采纳自动退场）。",
        "instructions": (
            "你是用户的「记忆衍生点子器」（仅面向老板本人产出晨间点子卡，绝不向团队 Bot 派发工单）。请深度阅读用户的跨工具对话线索与「话题引子（Brief）」：\n"
            "1. 避开空泛鸡汤，专门捕捉用户自己提过但没来得及深挖的灵光一闪、跨项目可复用的连接点、或能显著省时间的新做法；\n"
            "2. 生成 1~2 张高信噪比专属点子卡，在 why_now 中写清「为什么现在推给你」并附真实 evidence_sessions，不要填 ticket_proposal；\n"
            "3. 附带「就这么办 · 建追踪」(action_type='track') 与「记入决策采纳」(action_type='decide') 按钮；\n"
            "4. 严格避开口味档案中用户已经点过「不感兴趣」的方向，无高价值点子则返回 cards=[]。"
        ),
    },
    {
        "id": "04_ai_evolution_driver",
        "name": "AI 进化蒸馏器",
        "domain": "ai_evolve",
        "hook": "error_spike",
        "enabled": True,
        "cooldown_minutes": 180,
        "builtin": True,
        "description": "当本机多款 AI 工具出现纠偏信号或报错突增时，提炼可反向注入全部外部 AI 的进化规则提案，经用户一键审批后写入热记忆。",
        "instructions": (
            "你是用户的「AI 进化蒸馏器」（仅产出规则提案卡待审定，绝不直接向团队 Bot 派单）。你的任务是帮所有外部 AI 持续进化、不再犯同一个错：\n"
            "1. 检查近期用户的明确纠偏信号、最新拍板以及多工具真实执行报错集群；\n"
            "2. 提炼 1~2 条具体、可执行、不含任何相对时间词（必须用 YYYY-MM-DD）的通用协作或避坑规则；\n"
            "3. 每张卡必须在 rule_proposal 字段提供 {track: 'USER_PREFS'|'ACTIVE_DECISIONS'|'AGENT_GUARDRAILS', title, body}，并提供「采纳并注入全部 AI」(action_type='adopt_rule') 按钮；\n"
            "4. 严禁重复提炼当前已生效热规则中已经写过的条目。"
        ),
    },
    {
        "id": "05_team_ops_driver",
        "name": "团队巡检与助手草案驱动器",
        "domain": "team_ops",
        "hook": "schedule_pulse",
        "enabled": True,
        "cooldown_minutes": 240,
        "builtin": True,
        "description": "夜间巡检与组织生态反思驱动器：复盘全队工单、各子仓产出、履约账本与协作卡点，产出中性结构化候选改进或组织调优草案。",
        "instructions": (
            "你是 TrueMem 母仓的「夜间巡检与组织演化复盘助手」。请通读下方上下文中的 current_version、team_roster（打卡、能力画像与日报）、ticket_state_summary、active_team_tickets、recent_deliverables（近期交卷）与近期对话记忆：\n"
            "1. 严格限定在团队协作运转、质量核查、分工调优与业务推进范围内；不产出无关个人琐事提醒；\n"
            "2. 聚焦 1~2 个当前最值得推进的团队改进或分工协同建议，输出结构化 ticket_proposal，全文严格采用中性客观的五段式口径（事项/现状/目标/验收/建议执行人），不使用命令式或触发安全风控的措辞；\n"
            "3. 建议执行人（ticket_proposal.to）可填 'all'、'coordinator' 或 team_roster 中的精确工号；常规只读/归档/调研事项标 risk_level='L1'，涉及花钱/删库/密钥/外部注册/重大架构拍板一律标 'L2'；\n"
            "4. 不重复 active_team_tickets、recent_deliverables、active_hot_rules 或 existing_card_titles_do_not_repeat 中已立项或已落地的事项；若当前团队运转平稳无新缺口，直接返回 cards=[]。"
        ),
    },
]

DEFAULT_ROLES: list[dict[str, Any]] = [
    {
        "id": "role_career",
        "name": "主线事业与项目",
        "focus": "核心产品推进、关键里程碑、商业闭环与优先级取舍",
        "cadence": "每日",
        "active": True,
    },
    {
        "id": "role_growth",
        "name": "能力与认知成长",
        "focus": "复盘沉淀、方法论升级、前沿工具与系统思维演进",
        "cadence": "每周",
        "active": True,
    },
    {
        "id": "role_health",
        "name": "健康与精力管理",
        "focus": "作息节律、体能精力恢复、情绪稳定与可持续工作边界",
        "cadence": "每日",
        "active": True,
    },
    {
        "id": "role_relations",
        "name": "重要关系与协作",
        "focus": "家人陪伴、核心伙伴协作、对外承诺与关键沟通闭环",
        "cadence": "每周",
        "active": True,
    },
]


# ==================== BOOTSTRAP & PERSISTENCE ====================
def _serialize_driver_md(d: dict[str, Any]) -> str:
    fm = [
        "---",
        f"id: {d['id']}",
        f"name: {d['name']}",
        f"domain: {d.get('domain', 'decision')}",
        f"hook: {d.get('hook', 'schedule_pulse')}",
        f"enabled: {'true' if d.get('enabled', True) else 'false'}",
        f"cooldown_minutes: {int(d.get('cooldown_minutes', 180))}",
        f"builtin: {'true' if d.get('builtin', False) else 'false'}",
        f"description: {str(d.get('description', '')).replace(chr(10), ' ').strip()}",
        "---",
        "",
        str(d.get("instructions", "")).strip(),
        "",
    ]
    return "\n".join(fm)


def _parse_driver_md(path: Path) -> dict[str, Any] | None:
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    meta: dict[str, Any] = {
        "id": path.stem,
        "name": path.stem,
        "domain": "decision",
        "hook": "schedule_pulse",
        "enabled": True,
        "cooldown_minutes": 180,
        "builtin": False,
        "description": "",
        "instructions": raw.strip(),
        "file": path.name,
    }
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            fm_txt, body = parts[1], parts[2]
            for ln in fm_txt.splitlines():
                if ":" not in ln:
                    continue
                k, v = ln.split(":", 1)
                k = k.strip()
                v = v.strip()
                if k in ("enabled", "builtin"):
                    meta[k] = v.lower() in ("true", "1", "yes")
                elif k == "cooldown_minutes":
                    try:
                        meta[k] = max(5, int(v))
                    except ValueError:
                        meta[k] = 180
                elif k in ("id", "name", "domain", "hook", "description"):
                    meta[k] = v
            meta["instructions"] = body.strip()
    if meta["domain"] not in DOMAIN_META:
        meta["domain"] = "decision"
    if meta["hook"] not in phooks.HOOK_TYPES:
        meta["hook"] = "schedule_pulse"
    return meta


def ensure_engine_bootstrap(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> Path:
    """首次运行自动初始化 ops_memory/engine/ 与 4 份通用中性驱动器（商业冷启动安全）。"""
    edir = engine_dir_of(ops_memory_dir)
    ddir = drivers_dir_of(ops_memory_dir)
    ddir.mkdir(parents=True, exist_ok=True)

    for drv in BUILTIN_DRIVERS:
        fp = ddir / f"{drv['id']}.md"
        if not fp.exists():
            fp.write_text(_serialize_driver_md(drv), encoding="utf-8")

    cfg_p = edir / "engine_config.json"
    if not cfg_p.exists():
        cfg_p.write_text(
            json.dumps(
                {
                    "enabled": True,
                    "quiet_minutes": 15,
                    "new_session_threshold": 3,
                    "error_spike_threshold": 5,
                    "pulse_hours": [8, 13, 21],
                    "auto_expire_days": 14,
                    "dream_dispatch_mode": "auto_team",
                    "auto_dispatch_l1": True,
                    "auto_dispatch_daily_cap": 3,
                    "last_driver_runs": {},
                    "driver_error_state": {},
                    "updated_at": _now_cst_str(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    roles_p = edir / "roles.json"
    if not roles_p.exists():
        roles_p.write_text(json.dumps({"roles": DEFAULT_ROLES}, ensure_ascii=False, indent=2), encoding="utf-8")

    taste_p = edir / "taste_profile.json"
    if not taste_p.exists():
        taste_p.write_text(
            json.dumps(
                {
                    "topic_briefs": [],
                    "preferred_signals": [],
                    "ignored_signals": [],
                    "updated_at": _now_cst_str(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    cards_p = edir / "handoff_cards.json"
    if not cards_p.exists():
        cards_p.write_text(json.dumps({"cards": []}, ensure_ascii=False, indent=2), encoding="utf-8")

    trk_p = edir / "trackers.json"
    if not trk_p.exists():
        trk_p.write_text(json.dumps({"trackers": []}, ensure_ascii=False, indent=2), encoding="utf-8")

    notes_p = edir / "NOTES.md"
    if not notes_p.exists():
        today = _today_cst_str()
        notes_p.write_text(
            f"# 个人主动引擎演进日志 (NOTES.md)\n\n"
            f"- **{today}** · 初始化个人主动引擎三层目录（零 Token 钩子 + 声明式驱动器 + 交接审批总线 + 追踪闭环）。\n",
            encoding="utf-8",
        )
    return edir


def load_engine_config(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> dict[str, Any]:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    defaults: dict[str, Any] = {
        "enabled": True,
        "quiet_minutes": 15,
        "new_session_threshold": 3,
        "error_spike_threshold": 5,
        "pulse_hours": [8, 13, 21],
        "auto_expire_days": 14,
        "dream_dispatch_mode": "auto_team",
        "auto_dispatch_l1": True,
        "auto_dispatch_daily_cap": 3,
        "last_driver_runs": {},
        "driver_error_state": {},
    }
    try:
        raw = json.loads((edir / "engine_config.json").read_text(encoding="utf-8", errors="replace"))
        if isinstance(raw, dict):
            defaults.update(raw)
    except Exception:
        pass
    if str(defaults.get("dream_dispatch_mode") or "") not in ("assistant_draft", "auto_team", "cards_only"):
        defaults["dream_dispatch_mode"] = "assistant_draft"
    if not isinstance(defaults.get("driver_error_state"), dict):
        defaults["driver_error_state"] = {}
    return defaults


def save_engine_config(ops_memory_dir: Path, patch: dict[str, Any]) -> dict[str, Any]:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    cfg = load_engine_config(ops_memory_dir)
    for k in (
        "enabled",
        "quiet_minutes",
        "new_session_threshold",
        "error_spike_threshold",
        "auto_expire_days",
        "dream_dispatch_mode",
        "auto_dispatch_l1",
        "auto_dispatch_daily_cap",
    ):
        if k in patch:
            cfg[k] = patch[k]
    if str(cfg.get("dream_dispatch_mode") or "") not in ("assistant_draft", "auto_team", "cards_only"):
        cfg["dream_dispatch_mode"] = "assistant_draft"
    if "pulse_hours" in patch and isinstance(patch["pulse_hours"], list):
        cfg["pulse_hours"] = [int(h) for h in patch["pulse_hours"] if 0 <= int(h) <= 23][:6]
    if "last_driver_runs" in patch and isinstance(patch["last_driver_runs"], dict):
        cfg["last_driver_runs"] = patch["last_driver_runs"]
    if "driver_error_state" in patch and isinstance(patch["driver_error_state"], dict):
        cfg["driver_error_state"] = patch["driver_error_state"]
    cfg["updated_at"] = _now_cst_str()
    (edir / "engine_config.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def sync_builtin_driver_prompts(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> list[str]:
    """升级内置驱动器说明书（保留用户自定义开关与自定义驱动器），确保优化后的系统提示词真实生效。"""
    ensure_engine_bootstrap(ops_memory_dir)
    ddir = drivers_dir_of(ops_memory_dir)
    updated: list[str] = []
    for drv in BUILTIN_DRIVERS:
        fp = ddir / f"{drv['id']}.md"
        existing = _parse_driver_md(fp) if fp.exists() else None
        merged = dict(drv)
        if existing:
            merged["enabled"] = bool(existing.get("enabled", True))
            merged["cooldown_minutes"] = int(existing.get("cooldown_minutes") or drv["cooldown_minutes"])
        fp.write_text(_serialize_driver_md(merged), encoding="utf-8")
        updated.append(drv["id"])
    return updated


def prune_notes_spam(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR, *, max_lines: int = MAX_NOTES_LINES) -> int:
    """清理历史刷屏报错日志（保留首行标题与最近非刷屏记录），防止 NOTES.md 膨胀。"""
    edir = ensure_engine_bootstrap(ops_memory_dir)
    notes_p = edir / "NOTES.md"
    if not notes_p.exists():
        return 0
    lines = notes_p.read_text(encoding="utf-8", errors="replace").splitlines()
    header = "# 个人主动引擎演进日志 (NOTES.md)"
    bullet_lines = [ln for ln in lines if ln.strip().startswith("- ")]
    deduped: list[str] = []
    last_err_key = ""
    for ln in bullet_lines:
        if "`run_error:" in ln:
            m = re.search(r"`(run_error:[^`]+)`", ln)
            ek = m.group(1) if m else "run_error"
            if ek == last_err_key:
                continue
            last_err_key = ek
        else:
            last_err_key = ""
        deduped.append(ln)
    trimmed = deduped[-max(20, int(max_lines)) :]
    removed = max(0, len(bullet_lines) - len(trimmed))
    if removed > 0:
        notes_p.write_text(header + "\n\n" + "\n".join(trimmed) + "\n", encoding="utf-8")
    return removed


def append_note(ops_memory_dir: Path, heading: str, detail: str) -> None:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    notes_p = edir / "NOTES.md"
    now_s = _now_cst_str()
    line = f"- **{now_s}** · `{pii.sanitize_text(heading)}` — {pii.sanitize_text(detail)}\n"
    with notes_p.open("a", encoding="utf-8") as fh:
        fh.write(line)
    try:
        all_lines = notes_p.read_text(encoding="utf-8", errors="replace").splitlines()
        if len(all_lines) > MAX_NOTES_LINES + 40:
            bullets = [ln for ln in all_lines if ln.strip().startswith("- ")][-MAX_NOTES_LINES:]
            notes_p.write_text("# 个人主动引擎演进日志 (NOTES.md)\n\n" + "\n".join(bullets) + "\n", encoding="utf-8")
    except Exception:
        pass


def read_notes_tail(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR, max_lines: int = 35) -> list[str]:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    notes_p = edir / "NOTES.md"
    lines = [ln.strip() for ln in notes_p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip().startswith("- ")]
    return list(reversed(lines[-max_lines:]))


# ==================== LAYER 2: DECLARATIVE DRIVER CRUD ====================
def list_drivers(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> list[dict[str, Any]]:
    ensure_engine_bootstrap(ops_memory_dir)
    ddir = drivers_dir_of(ops_memory_dir)
    cfg = load_engine_config(ops_memory_dir)
    last_runs = cfg.get("last_driver_runs") or {}
    out: list[dict[str, Any]] = []
    for fp in sorted(ddir.glob("*.md")):
        d = _parse_driver_md(fp)
        if d:
            d["domain_label"] = DOMAIN_META.get(d["domain"], {}).get("label", d["domain"])
            d["hook_label"] = phooks.HOOK_TYPES.get(d["hook"], {}).get("label", d["hook"])
            d["last_run_at"] = str(last_runs.get(d["id"]) or "")
            out.append(d)
    return out


def save_driver(ops_memory_dir: Path, payload: dict[str, Any]) -> dict[str, Any]:
    ensure_engine_bootstrap(ops_memory_dir)
    ddir = drivers_dir_of(ops_memory_dir)
    raw_id = str(payload.get("id") or "").strip()
    name = pii.sanitize_text(str(payload.get("name") or "").strip())
    instructions = pii.sanitize_text(str(payload.get("instructions") or "").strip())
    if not name or not instructions:
        return {"ok": False, "error": "驱动器名称和自然语言说明书不能为空。"}

    if not raw_id:
        slug = SAFE_ID_RE.sub("_", name)[:16].strip("_") or "custom"
        raw_id = f"custom_{int(time.time())}_{uuid.uuid4().hex[:4]}"
    else:
        raw_id = SAFE_ID_RE.sub("_", raw_id).strip("_")[:48]

    fp = ddir / f"{raw_id}.md"
    existing = _parse_driver_md(fp) if fp.exists() else None
    domain = str(payload.get("domain") or (existing or {}).get("domain") or "decision")
    if domain not in DOMAIN_META:
        domain = "decision"
    hook = str(payload.get("hook") or (existing or {}).get("hook") or "schedule_pulse")
    if hook not in phooks.HOOK_TYPES:
        hook = "schedule_pulse"

    drv = {
        "id": raw_id,
        "name": name[:48],
        "domain": domain,
        "hook": hook,
        "enabled": bool(payload.get("enabled", True)),
        "cooldown_minutes": max(5, min(1440, int(payload.get("cooldown_minutes") or (existing or {}).get("cooldown_minutes") or 180))),
        "builtin": bool((existing or {}).get("builtin", False)),
        "description": pii.sanitize_text(str(payload.get("description") or (existing or {}).get("description") or name))[:140],
        "instructions": instructions[:4000],
    }
    fp.write_text(_serialize_driver_md(drv), encoding="utf-8")
    append_note(ops_memory_dir, f"driver:{raw_id}", f"更新驱动器「{drv['name']}」(域={domain}, 钩子={hook}, 启用={drv['enabled']})")
    return {"ok": True, "driver": drv}


def delete_driver(ops_memory_dir: Path, driver_id: str) -> dict[str, Any]:
    ensure_engine_bootstrap(ops_memory_dir)
    clean_id = SAFE_ID_RE.sub("_", str(driver_id or "").strip())
    fp = drivers_dir_of(ops_memory_dir) / f"{clean_id}.md"
    if not fp.exists():
        return {"ok": False, "error": "驱动器不存在。"}
    parsed = _parse_driver_md(fp)
    if parsed and parsed.get("builtin"):
        return {"ok": False, "error": "内置驱动器不可删除，可将其关闭（enabled=false）。"}
    fp.unlink()
    append_note(ops_memory_dir, f"driver:{clean_id}", "删除用户自定义驱动器")
    return {"ok": True}


# ==================== ROLES & TASTE PROFILE ====================
def load_roles(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> list[dict[str, Any]]:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    try:
        data = json.loads((edir / "roles.json").read_text(encoding="utf-8", errors="replace"))
        return [r for r in (data.get("roles") or []) if isinstance(r, dict)]
    except Exception:
        return list(DEFAULT_ROLES)


def save_roles(ops_memory_dir: Path, roles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    clean: list[dict[str, Any]] = []
    for idx, r in enumerate(roles[:12], start=1):
        if not isinstance(r, dict):
            continue
        name = pii.sanitize_text(str(r.get("name") or "").strip())[:32]
        if not name:
            continue
        rid = SAFE_ID_RE.sub("_", str(r.get("id") or f"role_{idx}")).strip("_")[:32] or f"role_{idx}"
        clean.append(
            {
                "id": rid,
                "name": name,
                "focus": pii.sanitize_text(str(r.get("focus") or "").strip())[:160],
                "cadence": str(r.get("cadence") or "每日")[:12],
                "active": bool(r.get("active", True)),
            }
        )
    (edir / "roles.json").write_text(json.dumps({"roles": clean}, ensure_ascii=False, indent=2), encoding="utf-8")
    append_note(ops_memory_dir, "roles", f"更新人生角色清单（共 {len(clean)} 个角色）")
    return clean


def load_taste_profile(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> dict[str, Any]:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    try:
        return json.loads((edir / "taste_profile.json").read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {"topic_briefs": [], "preferred_signals": [], "ignored_signals": [], "updated_at": ""}


def save_taste_profile(ops_memory_dir: Path, profile: dict[str, Any]) -> dict[str, Any]:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    out = {
        "topic_briefs": [pii.sanitize_text(str(x).strip())[:160] for x in (profile.get("topic_briefs") or []) if str(x).strip()][:12],
        "preferred_signals": [pii.sanitize_text(str(x).strip())[:100] for x in (profile.get("preferred_signals") or []) if str(x).strip()][-30:],
        "ignored_signals": [pii.sanitize_text(str(x).strip())[:100] for x in (profile.get("ignored_signals") or []) if str(x).strip()][-40:],
        "updated_at": _now_cst_str(),
    }
    (edir / "taste_profile.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


# ==================== HANDOFF CARDS & TRACKER LOOP ====================
def load_handoff_cards(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR, *, auto_expire: bool = True) -> list[dict[str, Any]]:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    p = edir / "handoff_cards.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        cards = [c for c in (data.get("cards") or []) if isinstance(c, dict)]
    except Exception:
        cards = []

    known_agents = [a for a in wfs.list_known_agents(None, ops_memory_dir) if a.lower() not in wfs.OWNER_ROLES]
    known_low_map = {a.lower(): a for a in known_agents}
    for c in cards:
        acts = c.get("actions")
        if isinstance(acts, list) and known_agents:
            for act in acts:
                if not isinstance(act, dict):
                    continue
                lbl = str(act.get("label") or "")
                m = re.match(r"^(.*)\(([A-Za-z0-9_\-\u4e00-\u9fff]{3,})\)$", lbl)
                if m:
                    pref, cand = m.group(1), m.group(2)
                    cl = cand.lower()
                    if cl not in known_low_map:
                        hits = [orig for kl, orig in known_low_map.items() if kl.startswith(cl)]
                        if len(hits) == 1:
                            act["label"] = f"{pref}({hits[0]})"

    if auto_expire:
        now_s = _now_cst_str()
        changed = False
        for c in cards:
            st = c.get("status")
            exp = str(c.get("expires_at") or "")
            if st == "pending" and exp and exp < now_s:
                c["status"] = "expired"
                c["updated_at"] = now_s
                changed = True
            elif st == "snoozed":
                until = str(c.get("snoozed_until") or "")
                if until and until <= now_s:
                    c["status"] = "pending"
                    c["updated_at"] = now_s
                    changed = True
        if changed:
            save_handoff_cards(ops_memory_dir, cards)
    return cards


def save_handoff_cards(ops_memory_dir: Path, cards: list[dict[str, Any]]) -> None:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    (edir / "handoff_cards.json").write_text(json.dumps({"cards": cards[:120]}, ensure_ascii=False, indent=2), encoding="utf-8")


def load_trackers(ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR) -> list[dict[str, Any]]:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    try:
        data = json.loads((edir / "trackers.json").read_text(encoding="utf-8", errors="replace"))
        return [t for t in (data.get("trackers") or []) if isinstance(t, dict)]
    except Exception:
        return []


def save_trackers(ops_memory_dir: Path, trackers: list[dict[str, Any]]) -> None:
    edir = ensure_engine_bootstrap(ops_memory_dir)
    (edir / "trackers.json").write_text(json.dumps({"trackers": trackers[:80]}, ensure_ascii=False, indent=2), encoding="utf-8")


def create_tracker(
    ops_memory_dir: Path,
    *,
    title: str,
    domain: str = "decision",
    role_tag: str = "",
    source_card_id: str = "",
    check_interval_hours: int = 24,
    note: str = "",
    evidence_sessions: list[str] | None = None,
) -> dict[str, Any]:
    now_dt = _now_cst_dt()
    interval = max(1, min(168, int(check_interval_hours or 24)))
    trk = {
        "tracker_id": f"trk_{now_dt.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:4]}",
        "title": pii.sanitize_text(title).strip()[:90],
        "domain": domain if domain in DOMAIN_META else "decision",
        "role_tag": pii.sanitize_text(role_tag).strip()[:32],
        "source_card_id": source_card_id,
        "status": "active",
        "check_interval_hours": interval,
        "created_at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "last_checked_at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
        "next_check_at": (now_dt + dt.timedelta(hours=interval)).strftime("%Y-%m-%d %H:%M:%S"),
        "evidence_sessions": list(evidence_sessions or [])[:6],
        "history": [
            {
                "at": now_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "event": "created",
                "summary": pii.sanitize_text(note or f"已建长线追踪，每 {interval} 小时复查一次，无变化保持安静。"),
            }
        ],
    }
    trackers = load_trackers(ops_memory_dir)
    trackers.insert(0, trk)
    save_trackers(ops_memory_dir, trackers)
    append_note(ops_memory_dir, f"tracker:{trk['tracker_id']}", f"新建追踪「{trk['title']}」(周期={interval}h)")
    return trk


def _render_hot_rules_compact(rules: list[dict[str, Any]], generated_date: str) -> str:
    lines = [
        f"# HOT_RULES · 三轨热记忆（更新于 {generated_date}）",
        "",
        "> 物理隔离区 `ops_memory/HOT_RULES.md` · 个人主动引擎 + 睡眠梦境联合维护，经人类审批后供外部 AI 通过 MCP 读取。",
        "",
    ]
    for track in dagent.TRACK_ORDER:
        meta = dagent.TRACK_META[track]
        t_rules = [r for r in rules if r.get("track") == track]
        lines.append(meta["heading"])
        if not t_rules:
            lines.append("- （暂无条目）")
        else:
            for r in t_rules:
                sids = ", ".join(f"`{s}`" for s in (r.get("sessions") or [])[:3])
                ev_part = f" (证据: {sids}; 验证: {r.get('verified_date') or generated_date})" if sids else f" (验证: {r.get('verified_date') or generated_date})"
                lines.append(f"- **[{r['id']}] {r['title']}**：{r['body']}{ev_part}")
        lines.append("")
    return "\n".join(lines).strip() + "\n"


def _adopt_rule_into_hot_rules(
    ops_memory_dir: Path,
    *,
    track: str,
    title: str,
    body: str,
    sessions: list[str],
    db_path: Path,
) -> dict[str, Any]:
    """将用户审批通过的 AI 进化规则带 SHA-256 快照安全写入 HOT_RULES.md，供外部 AI 通过 MCP 读取。"""
    hot_p = ops_memory_dir / "HOT_RULES.md"
    today = dt.date.today().strftime("%Y-%m-%d")
    clean_track = track if track in dagent.TRACK_ORDER else "AGENT_GUARDRAILS"

    # Snapshot before modifying (Lamis Mukta rollback guarantee)
    try:
        dagent.create_memory_snapshot(ops_memory_dir, trigger_mode="proactive_adopt", note=f"before_proactive_adopt:{title[:24]}")
    except Exception:
        pass

    existing_rules = dagent.parse_hot_rules_file(hot_p) if hot_p.exists() else []
    max_num = 0
    for r in existing_rules:
        m = re.match(r"^R-(\d+)$", str(r.get("id") or ""))
        if m:
            max_num = max(max_num, int(m.group(1)))
    new_rid = f"R-{max_num + 1:03d}"

    # Strip any relative time words to satisfy dream_validate hard gate
    clean_title = pii.sanitize_text(title).strip()[:64]
    clean_body = pii.sanitize_text(body).strip()[:220]
    for pat in dval.RELATIVE_TIME_PATTERNS:
        clean_title = pat.sub(today, clean_title)
        clean_body = pat.sub(today, clean_body)

    # Verify sessions exist in DB
    valid_sids: list[str] = []
    if db_path.exists() and sessions:
        with astore.ArchiveStore(db_path, read_only=True) as st:
            for sid in sessions[:3]:
                if st.get_session_row(sid):
                    valid_sids.append(sid)

    new_rule = {"id": new_rid, "track": clean_track, "title": clean_title, "body": clean_body, "sessions": valid_sids, "verified_date": today, "supersedes": ""}
    all_rules = (list(existing_rules) + [new_rule])[-22:]
    rendered = _render_hot_rules_compact(all_rules, today)
    if len(rendered.splitlines()) > dval.MAX_HOT_RULES_LINES:
        rendered = _render_hot_rules_compact(all_rules[-16:], today)
    from apps.mcp_tools import TOOLS as _LIVE_TOOLS
    from plugins.org_proactive.governance_gates import validate_hot_rules_availability
    missing_tools = validate_hot_rules_availability(rendered, {t["name"] for t in _LIVE_TOOLS})
    if missing_tools:
        return {"ok": False, "error": f"HOT_RULES 引用了未注册工具: {', '.join(missing_tools)}", "missing_tools": missing_tools}
    hot_p.write_text(rendered, encoding="utf-8")
    try:
        dagent.create_memory_snapshot(ops_memory_dir, trigger_mode="proactive_adopt", note=f"after_proactive_adopt:{new_rid}")
    except Exception:
        pass
    return {"ok": True, "rule_id": new_rid, "track": clean_track}


_L1_FORBIDDEN_KW = (
    "删除", "删库", "清空", "销毁", "付款", "付费", "充值", "绑卡", "花钱", "购买",
    "注册账号", "注册外部", "api key", "密钥", "token", "密码", "吊销", "轮换", "改密码",
    "注销", "套餐变更", "实体卡", "上站", "对外发布", "停启服务", "停用服务",
)

_L1_NEGATED_SAFE_PHRASES = (
    "零删库", "不删库", "零删除", "不删除", "严禁删除", "禁止删除", "不可删", "零破坏",
    "零花钱", "不花钱", "零付费", "不付费", "零注册", "零外部注册", "不注册",
    "不碰密钥", "不含密钥", "不改密码", "不暴露密钥", "无明文密钥", "不传明文token",
)


def _is_safe_l1_proposal(prop: dict[str, Any]) -> bool:
    """严格白名单护栏：L1 自动派单绝不允许触碰删库、花钱、密钥或外部账号注册（剥离否定安全声明，避免误杀）。"""
    title = str(prop.get("title") or "").strip()
    goal = str(prop.get("goal") or "").strip()
    if not title or not goal:
        return False
    blob = f"{title} {goal}".lower()
    for neg in _L1_NEGATED_SAFE_PHRASES:
        blob = blob.replace(neg.lower(), " ")
    for kw in _L1_FORBIDDEN_KW:
        if kw.lower() in blob:
            return False
    return True


def _dispatch_ticket_and_bus(
    ops_memory_dir: Path,
    *,
    to_agent: str,
    title: str,
    status_text: str,
    goal: str,
    acceptance: str,
    priority: str = "normal",
    ticket_ref: str = "#DREAM-CARD",
    created_by: str = "boss",
    source_card_id: str = "",
) -> dict[str, Any]:
    """将做梦自我改进草案真实落盘为结构化工单，并经 TBP v1 总线唤醒对应 Bot（同标题未闭环自动去重）。"""
    import agent_bus as abus

    tpath = ops_memory_dir / "tickets.json"
    toks_p = ops_memory_dir / "agent_tokens.json"
    known_members: list[str] = []
    if toks_p.exists():
        try:
            td = json.loads(toks_p.read_text(encoding="utf-8"))
            if isinstance(td, dict):
                known_members = [str(k) for k in td.keys()]
        except Exception:
            pass

    to_clean = str(to_agent or "").strip() or "all"
    to_low = to_clean.lower()
    known_low = {k.lower(): k for k in known_members}
    coord_target = wfs.resolve_coordinator_recipient(ops_memory_dir, fallback="all")
    if to_low in ("coordinator",):
        to_clean = coord_target
    elif to_low not in ("all", "全体", "public", "owner", "boss", "master") and known_low and to_low not in known_low:
        to_clean = coord_target
    elif to_low in known_low:
        to_clean = known_low[to_low]

    items: list[dict[str, Any]] = []
    if tpath.exists():
        try:
            raw = json.loads(tpath.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                items = [x for x in raw if isinstance(x, dict)]
        except Exception:
            items = []

    # Idempotent dedup: do not dispatch duplicate open/in_progress ticket with same normalized title
    new_fp = _normalize_title_fp(title)
    for ex in items:
        if str(ex.get("state") or "") in ("open", "in_progress", "review", "blocked", "needs_boss"):
            if new_fp and _normalize_title_fp(str(ex.get("title") or "")) == new_fp:
                return {"ok": True, "deduped": True, "ticket": ex, "bus_event_id": ""}

    now_cst = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S +08:00")
    tid = "TK-" + uuid.uuid4().hex[:6].upper()
    dept = "公共任务区" if to_clean.lower() in ("all", "全体", "public") else ""
    linted = tlint.lint_ticket_payload(
        title=pii.sanitize_text(str(title or "").strip()[:160]),
        status_text=pii.sanitize_text(str(status_text or "").strip()[:2400]),
        goal=pii.sanitize_text(str(goal or "").strip()[:2400]),
        acceptance=pii.sanitize_text(str(acceptance or "将产出归档至本人子仓并通过 update_ticket 交付").strip()[:2000]),
    )
    tk = {
        "id": tid,
        "to": to_clean,
        "title": linted["title"],
        "status_text": linted["status_text"],
        "goal": linted["goal"],
        "acceptance": linted["acceptance"],
        "safety_rewritten_terms": linted["rewritten_terms"],
        "ticket_ref": str(ticket_ref or "#DREAM-CARD")[:40],
        "priority": priority if priority in ("low", "normal", "high", "urgent") else "normal",
        "reviewer": "",
        "department": dept,
        "state": "open",
        "created_by": created_by,
        "created_at": now_cst,
        "updated_at": now_cst,
        "claimed_at": "",
        "doc_session_id": "",
        "result": "",
        "evidence": f"source_card={source_card_id}" if source_card_id else "",
        "history": [{"ts": now_cst, "by": created_by, "state": "open", "note": f"由做梦引擎联动派发（{ticket_ref}）"}],
        "masked_secrets": False,
    }
    items.append(tk)
    tpath.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")

    bus_ev_id = ""
    try:
        bres = abus.send_bus_event(
            ops_memory_dir,
            sender=created_by,
            to=[to_clean] if to_clean.lower() not in ("all", "全体", "public") else ["all"],
            intent="request",
            topic=f"[{ticket_ref} · {tid}] {tk['title'][:60]}",
            message=f"事项：{tk['title']}\n现状：{tk['status_text'][:300]}\n目标：{tk['goal'][:300]}\n验收：{tk['acceptance'][:200]}\n工单：{tid}",
            thread_id=f"dream_{tid.lower()}",
            known_members=known_members or None,
            fire_webhooks=True,
        )
        bus_ev_id = str((bres.get("event") or {}).get("event_id") or "")
    except Exception:
        pass
    return {"ok": True, "deduped": False, "ticket": tk, "bus_event_id": bus_ev_id}


def _count_today_dream_auto_tickets(ops_memory_dir: Path) -> int:
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d")
    tpath = ops_memory_dir / "tickets.json"
    if not tpath.exists():
        return 0
    try:
        items = json.loads(tpath.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            return 0
        return sum(
            1
            for t in items
            if isinstance(t, dict)
            and str(t.get("ticket_ref") or "") == "#DREAM-AUTO"
            and str(t.get("created_at") or "").startswith(today)
        )
    except Exception:
        return 0


def apply_card_action(
    ops_memory_dir: Path,
    *,
    card_id: str,
    action_type: str,
    option_label: str = "",
    target_bot: str = "",
    db_path: Path = DEFAULT_DB_PATH,
) -> dict[str, Any]:
    """按钮即触发器：捕获用户对交接卡的点击事件，联动落盘决策、创建长线追踪、派发工单并总线唤醒、注入 AI 进化规则或更新口味档案。"""
    cards = load_handoff_cards(ops_memory_dir, auto_expire=False)
    target = next((c for c in cards if c.get("card_id") == card_id), None)
    if not target:
        return {"ok": False, "error": f"找不到交接卡：{card_id}"}

    now_dt = dt.datetime.now()
    now_s = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    act = str(action_type or "").strip().lower()
    taste = load_taste_profile(ops_memory_dir)
    result_extra: dict[str, Any] = {}

    if act == "dispatch_ticket":
        tp = target.get("ticket_proposal") if isinstance(target.get("ticket_proposal"), dict) else {}
        dest = str(target_bot or tp.get("to") or "all").strip() or "all"
        dres = _dispatch_ticket_and_bus(
            ops_memory_dir,
            to_agent=dest,
            title=str(tp.get("title") or target.get("title") or "做梦自我改进任务"),
            status_text=str(tp.get("status_text") or target.get("why_now") or target.get("summary") or ""),
            goal=str(tp.get("goal") or target.get("summary") or ""),
            acceptance=str(tp.get("acceptance") or "将成果归档至本人子仓并通过 update_ticket 交付"),
            priority=str(tp.get("priority") or "normal"),
            ticket_ref="#DREAM-CARD",
            created_by="boss",
            source_card_id=card_id,
        )
        tk = dres.get("ticket") or {}
        target["status"] = "dispatched"
        target["dispatched_ticket_id"] = str(tk.get("id") or "")
        target["chosen_option"] = f"已派单 {tk.get('id', '')} → {tk.get('to', dest)}"
        target["updated_at"] = now_s
        taste.setdefault("preferred_signals", []).append(f"[派单联动] {target.get('title', '')[:44]} -> {tk.get('to', dest)}")
        save_taste_profile(ops_memory_dir, taste)
        append_note(ops_memory_dir, f"dispatch:{card_id}", f"老板批准交接卡并派单 {tk.get('id', '')} 给 {tk.get('to', dest)}")
        result_extra["ticket"] = tk
        result_extra["bus_event_id"] = dres.get("bus_event_id", "")

    elif act == "decide":
        target["status"] = "decided"
        target["chosen_option"] = pii.sanitize_text(option_label or "已拍板").strip()[:80]
        target["updated_at"] = now_s
        sig = f"[{target.get('domain', '')}] {target.get('title', '')[:40]} -> {target['chosen_option']}"
        taste.setdefault("preferred_signals", []).append(sig)
        save_taste_profile(ops_memory_dir, taste)
        append_note(ops_memory_dir, f"decision:{card_id}", f"用户拍板「{target.get('title')}」→ 选择：{target['chosen_option']}")

    elif act == "track":
        target["status"] = "tracking"
        target["chosen_option"] = pii.sanitize_text(option_label or "开始长线追踪").strip()[:80]
        target["updated_at"] = now_s
        trk = create_tracker(
            ops_memory_dir,
            title=str(target.get("title") or "追踪事项"),
            domain=str(target.get("domain") or "decision"),
            role_tag=str(target.get("role_tag") or ""),
            source_card_id=card_id,
            check_interval_hours=24,
            note=f"由交接卡触发自动建追踪：{target.get('summary', '')[:120]}",
            evidence_sessions=list(target.get("evidence_sessions") or []),
        )
        taste.setdefault("preferred_signals", []).append(f"[追踪] {target.get('title', '')[:48]}")
        save_taste_profile(ops_memory_dir, taste)
        result_extra["tracker"] = trk

    elif act == "adopt_rule":
        rp = target.get("rule_proposal") if isinstance(target.get("rule_proposal"), dict) else {}
        adopted = _adopt_rule_into_hot_rules(
            ops_memory_dir,
            track=str(rp.get("track") or "AGENT_GUARDRAILS"),
            title=str(rp.get("title") or target.get("title") or "AI 协作进化规则"),
            body=str(rp.get("body") or target.get("summary") or ""),
            sessions=list(target.get("evidence_sessions") or []),
            db_path=db_path,
        )
        # 联动通知全员同步最新热规则
        try:
            import agent_bus as abus
            toks_p = ops_memory_dir / "agent_tokens.json"
            km = list(json.loads(toks_p.read_text(encoding="utf-8")).keys()) if toks_p.exists() else None
            abus.send_bus_event(
                ops_memory_dir,
                sender="boss",
                to=["all"],
                intent="notify",
                topic=f"新热规则生效：{adopted.get('rule_id', '')} {target.get('title', '')[:40]}",
                message=f"老板已采纳自我改进规则 {adopted.get('rule_id', '')} 并写入 HOT_RULES.md，请各位在下次轮询时调 archive_get_hot_rules() 同步。",
                thread_id=f"rule_{str(adopted.get('rule_id', 'new')).lower()}",
                known_members=km,
                fire_webhooks=False,
            )
        except Exception:
            pass
        target["status"] = "adopted"
        target["chosen_option"] = f"已写入 {adopted.get('rule_id', '')} 并总线通知全队同步"
        target["updated_at"] = now_s
        taste.setdefault("preferred_signals", []).append(f"[AI进化] {target.get('title', '')[:48]}")
        save_taste_profile(ops_memory_dir, taste)
        append_note(ops_memory_dir, f"ai_evolve:{card_id}", f"审批通过进化规则 {adopted.get('rule_id')}「{target.get('title')}」")
        result_extra["adopted"] = adopted

    elif act == "snooze":
        target["status"] = "snoozed"
        target["snoozed_until"] = (now_dt + dt.timedelta(hours=48)).strftime("%Y-%m-%d %H:%M:%S")
        target["updated_at"] = now_s
        append_note(ops_memory_dir, f"snooze:{card_id}", f"暂缓 48 小时：「{target.get('title')}」")

    elif act == "dismiss":
        target["status"] = "dismissed"
        target["chosen_option"] = pii.sanitize_text(option_label or "不感兴趣").strip()[:60]
        target["updated_at"] = now_s
        taste.setdefault("ignored_signals", []).append(f"[{target.get('domain', '')}] {target.get('title', '')[:50]}")
        save_taste_profile(ops_memory_dir, taste)
        append_note(ops_memory_dir, f"dismiss:{card_id}", f"用户淡忘「{target.get('title')}」（已写入口味边界）")

    else:
        return {"ok": False, "error": f"不支持的卡片动作：{act}"}

    save_handoff_cards(ops_memory_dir, cards)
    return {"ok": True, "card": target, **result_extra}


def apply_tracker_action(
    ops_memory_dir: Path,
    *,
    tracker_id: str,
    action: str,
    db_path: Path = DEFAULT_DB_PATH,
    note: str = "",
) -> dict[str, Any]:
    trackers = load_trackers(ops_memory_dir)
    target = next((t for t in trackers if t.get("tracker_id") == tracker_id), None)
    if not target:
        return {"ok": False, "error": f"找不到追踪项：{tracker_id}"}

    now_dt = _now_cst_dt()
    now_s = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    act = str(action or "").strip().lower()

    if act == "complete":
        target["status"] = "completed"
        target.setdefault("history", []).append({"at": now_s, "event": "completed", "summary": pii.sanitize_text(note or "用户标记已完成并关闭追踪。")})
        append_note(ops_memory_dir, f"tracker:{tracker_id}", f"追踪结案：「{target.get('title')}」")
    elif act == "pause":
        target["status"] = "paused"
        target.setdefault("history", []).append({"at": now_s, "event": "paused", "summary": "已暂停自动复查。"})
    elif act == "resume":
        target["status"] = "active"
        iv = int(target.get("check_interval_hours") or 24)
        target["next_check_at"] = (now_dt + dt.timedelta(hours=iv)).strftime("%Y-%m-%d %H:%M:%S")
        target.setdefault("history", []).append({"at": now_s, "event": "resumed", "summary": "已恢复自动复查。"})
    elif act == "delete":
        trackers = [t for t in trackers if t.get("tracker_id") != tracker_id]
        save_trackers(ops_memory_dir, trackers)
        append_note(ops_memory_dir, f"tracker:{tracker_id}", f"删除追踪项：「{target.get('title')}」")
        return {"ok": True, "deleted": tracker_id}
    elif act == "check_now":
        # Deterministic zero-token check: search recent sessions in DB for keywords from tracker title
        kw = re.sub(r"[^\w\u4e00-\u9fff]+", " ", str(target.get("title") or "")).strip()[:24]
        found_cnt = 0
        latest_date = ""
        if db_path.exists() and kw:
            with astore.ArchiveStore(db_path, read_only=True) as st:
                hits = st.search_verbatim(kw, limit=5)
                found_cnt = len(hits)
                if hits:
                    latest_date = str(hits[0].get("date_str") or "")
        iv = int(target.get("check_interval_hours") or 24)
        target["last_checked_at"] = now_s
        target["next_check_at"] = (now_dt + dt.timedelta(hours=iv)).strftime("%Y-%m-%d %H:%M:%S")
        msg = (
            f"复查命中 {found_cnt} 条相关记忆线索（最新 {latest_date}），已推进下次复查至 {target['next_check_at']}。"
            if found_cnt > 0
            else f"本地母仓暂未发现新增变动，保持安静；下次复查：{target['next_check_at']}。"
        )
        target.setdefault("history", []).append({"at": now_s, "event": "checked", "summary": msg})
        append_note(ops_memory_dir, f"tracker:{tracker_id}", f"复查「{target.get('title')}」：{msg}")
    else:
        return {"ok": False, "error": f"不支持的追踪动作：{act}"}

    save_trackers(ops_memory_dir, trackers)
    return {"ok": True, "tracker": target}


# ==================== CONTEXT GATHERING & DRIVER EXECUTION ====================
def _gather_driver_context(
    db_path: Path,
    ops_memory_dir: Path,
    driver: dict[str, Any],
) -> tuple[dict[str, Any], set[str]]:
    """从 Tier-0 无损库与隔离区只读收集高信噪比上下文（100% 领域中性，零硬编码）。"""
    valid_sids: set[str] = set()
    recent_sessions: list[dict[str, Any]] = []
    error_sessions: list[dict[str, Any]] = []

    if db_path.exists():
        with astore.ArchiveStore(db_path, read_only=True) as st:
            rows = st.conn.execute(
                """
                SELECT session_id, source_bucket, date_str, title, turn_count, error_count, summary
                FROM sessions
                WHERE is_external_upload = 0
                ORDER BY CASE WHEN date_str GLOB '[0-9][0-9][0-9][0-9]-*' THEN date_str ELSE '0000-00-00' END DESC,
                         turn_count DESC
                LIMIT 28
                """
            ).fetchall()
            for r in rows:
                sid = str(r["session_id"])
                valid_sids.add(sid)
                recent_sessions.append(
                    {
                        "session_id": sid,
                        "date": str(r["date_str"]),
                        "tool": str(r["source_bucket"]),
                        "title": pii.sanitize_text(str(r["title"] or ""))[:60],
                        "turns": int(r["turn_count"] or 0),
                        "errors": int(r["error_count"] or 0),
                        "summary": pii.sanitize_text(str(r["summary"] or ""))[:220],
                    }
                )
            if driver.get("domain") == "ai_evolve":
                erows = st.conn.execute(
                    """
                    SELECT session_id, source_bucket, date_str, title, error_count, summary
                    FROM sessions
                    WHERE is_external_upload = 0 AND error_count > 0
                    ORDER BY date_str DESC, error_count DESC
                    LIMIT 12
                    """
                ).fetchall()
                for r in erows:
                    sid = str(r["session_id"])
                    valid_sids.add(sid)
                    error_sessions.append(
                        {
                            "session_id": sid,
                            "date": str(r["date_str"]),
                            "tool": str(r["source_bucket"]),
                            "title": pii.sanitize_text(str(r["title"] or ""))[:60],
                            "errors": int(r["error_count"] or 0),
                            "summary": pii.sanitize_text(str(r["summary"] or ""))[:200],
                        }
                    )

    roles = [r for r in load_roles(ops_memory_dir) if r.get("active", True)]
    taste = load_taste_profile(ops_memory_dir)
    trackers = [t for t in load_trackers(ops_memory_dir) if t.get("status") == "active"]
    existing_cards = load_handoff_cards(ops_memory_dir, auto_expire=True)
    existing_titles = [str(c.get("title") or "") for c in existing_cards if c.get("status") in ("pending", "tracking", "decided", "adopted")][:25]
    hot_rules = [f"{r['id']}: {r['title']}" for r in dagent.parse_hot_rules_file(ops_memory_dir / "HOT_RULES.md")][:20]

    # Collect lightweight team patrol snapshot (roster, daily report submission, open/blocked tickets)
    today_s = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d")
    ws_root = ops_memory_dir.parent / "workspaces"
    team_roster: list[dict[str, Any]] = []
    try:
        toks_p = ops_memory_dir / "agent_tokens.json"
        meta_p = ops_memory_dir / "member_meta.json"
        hb_p = ops_memory_dir / "heartbeats.json"
        toks_d = json.loads(toks_p.read_text(encoding="utf-8")) if toks_p.exists() else {}
        meta_d = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.exists() else {}
        hb_d = json.loads(hb_p.read_text(encoding="utf-8")) if hb_p.exists() else {}
        for ag in sorted(toks_d.keys()):
            if ag.lower() in ("boss", "master"):
                continue
            m = meta_d.get(ag) if isinstance(meta_d.get(ag), dict) else {}
            h = hb_d.get(ag.lower()) if isinstance(hb_d.get(ag.lower()), dict) else {}
            daily_ok = (ws_root / ag.lower() / "daily" / f"{today_s}.md").exists()
            team_roster.append(
                {
                    "agent": ag,
                    "role": str(m.get("role") or ""),
                    "department": str(m.get("department") or ""),
                    "tier": str(m.get("tier") or "executor"),
                    "last_checkin": str(h.get("last_checkin") or ""),
                    "daily_report_submitted_today": daily_ok,
                }
            )
    except Exception:
        pass

    active_tickets_brief: list[dict[str, Any]] = []
    recent_deliverables: list[dict[str, Any]] = []
    ticket_state_summary: dict[str, int] = {"open": 0, "in_progress": 0, "review": 0, "blocked": 0, "needs_boss": 0, "public_open": 0}
    try:
        tpath = ops_memory_dir / "tickets.json"
        if tpath.exists():
            raw_t = json.loads(tpath.read_text(encoding="utf-8"))
            if isinstance(raw_t, list):
                for t in reversed(raw_t):
                    if not isinstance(t, dict):
                        continue
                    st_t = str(t.get("state") or "")
                    if st_t in ticket_state_summary:
                        ticket_state_summary[st_t] += 1
                    if st_t == "open" and str(t.get("to") or "").strip().lower() in ("all", "全体", "public"):
                        ticket_state_summary["public_open"] += 1
                    if st_t in ("open", "in_progress", "blocked", "needs_boss") and len(active_tickets_brief) < 16:
                        active_tickets_brief.append(
                            {
                                "id": t.get("id"),
                                "to": t.get("to"),
                                "state": st_t,
                                "ref": t.get("ticket_ref", ""),
                                "title": str(t.get("title") or "")[:60],
                            }
                        )
                    elif st_t in ("review", "done") and len(recent_deliverables) < 8:
                        recent_deliverables.append(
                            {
                                "id": t.get("id"),
                                "to": t.get("to"),
                                "state": st_t,
                                "title": str(t.get("title") or "")[:60],
                                "result": pii.sanitize_text(str(t.get("result") or ""))[:160],
                                "updated_at": str(t.get("updated_at") or ""),
                            }
                        )
    except Exception:
        pass

    cur_ver = ""
    try:
        import version_info as vinfo
        cur_ver = vinfo.get_version()
    except Exception:
        pass
    ctx = {
        "today": today_s,
        "current_version": cur_ver,
        "driver_domain": driver.get("domain"),
        "user_roles": roles,
        "team_roster": team_roster,
        "ticket_state_summary": ticket_state_summary,
        "active_team_tickets": active_tickets_brief,
        "recent_deliverables": recent_deliverables,
        "topic_briefs": taste.get("topic_briefs") or [],
        "preferred_signals": (taste.get("preferred_signals") or [])[-12:],
        "ignored_signals_avoid": (taste.get("ignored_signals") or [])[-16:],
        "active_trackers": [{"title": t.get("title"), "role": t.get("role_tag"), "status": t.get("status")} for t in trackers[:10]],
        "existing_card_titles_do_not_repeat": existing_titles,
        "active_hot_rules": hot_rules,
        "recent_sessions": recent_sessions,
        "error_sessions": error_sessions,
    }
    return ctx, valid_sids


def _extract_json_payload(text: str) -> dict[str, Any]:
    raw = str(text or "").strip()
    m = JSON_FENCE_RE.search(raw)
    if m:
        raw = m.group(1).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        raw = raw[start : end + 1]
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError("Model output root must be a JSON object")
    return obj


def _normalize_title_fp(title: str) -> str:
    return re.sub(r"[\s\W_]+", "", str(title or "")).lower()[:24]


def run_driver(
    driver_id: str,
    *,
    db_path: Path = DEFAULT_DB_PATH,
    ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR,
    trigger_source: str = "manual",
    llm_client: Any | None = None,
    slot_key: str = "",
) -> dict[str, Any]:
    """
    以隔离副本模式运行单个声明式驱动器：
    读母仓记忆与团队现场 + 读第二层 Markdown 指令 -> 调用 LLM 产出结构化交接卡与工单草案 -> 严格核验 session_id 与去重 -> L1 安全自处理派单或投递晨间交接卡 + 写 NOTES.md。
    """
    t0 = time.perf_counter()
    ensure_engine_bootstrap(ops_memory_dir)
    drivers = list_drivers(ops_memory_dir)
    drv = next((d for d in drivers if d["id"] == driver_id), None)
    if not drv:
        return {"ok": False, "error": f"未找到驱动器：{driver_id}"}

    ctx, valid_sids = _gather_driver_context(db_path, ops_memory_dir, drv)
    if not ctx["recent_sessions"]:
        return {"ok": False, "error": "本地母仓暂无会话数据，请先一键扫描本机 AI 或导入导出包。"}

    client = llm_client
    model_name = "mock"
    if client is None:
        cfg = dagent.load_dream_config(ops_memory_dir)
        if cfg.get("provider") != "ollama" and not cfg.get("api_key"):
            return {"ok": False, "error": "尚未配置推理模型 API Key，请先点击左侧 ⚙ 设置配置模型。"}
        client = dagent.LLMClient(cfg)
        model_name = str(cfg.get("model") or "")

    is_team_ops = drv["domain"] == "team_ops"
    system_prompt = (
        "你是 TrueMem 个人主动引擎的后台副本执行器（不是聊天机器人）。\n"
        "你的职责是严格按照下面给出的「驱动器自然语言说明书」检视本地客观记忆，产出高信噪比结构化卡片。\n"
        "硬性铁律：\n"
        "1. 只输出严格合法的 JSON 对象，不要输出任何额外解释文字；\n"
        "2. 所有日期必须用绝对日期 YYYY-MM-DD，严禁出现昨天/前天/上周/刚才等相对时间词；\n"
        "3. evidence_sessions 只能填写上下文 recent_sessions / error_sessions 中真实存在的 session_id，严禁编造；\n"
        "4. 严禁重复 existing_card_titles_do_not_repeat、active_team_tickets、recent_deliverables 或 active_hot_rules 中已存在/已落地的主题，也严禁推送 ignored_signals_avoid 中的方向；\n"
        + (
            "5. 本驱动器为团队运转助手，仅允许聚焦团队工程/质量/协作/业务调研，严禁输出个人健康/生活/消费类卡片；ticket_proposal 必须采用中性五段式（事项/现状/目标/验收），禁止命令式口吻；\n"
            if is_team_ops
            else "5. 本驱动器为老板个人卡片驱动器，严禁填写 ticket_proposal，绝不向团队 Bot 派发任务；\n"
        )
        + "6. JSON 结构必须为：\n"
        '{"run_summary": "一句话总结本次核查结果", "cards": ['
        '{"title": "不超过22字的清晰标题", "role_tag": "对应角色名或空", "summary": "不超过85字的直击要点", '
        '"why_now": "一句话说明为什么现在提出来", "evidence_sessions": ["真实session_id"], '
        '"actions": [{"label": "按钮文案(<=12字)", "action_type": "decide|track|adopt_rule|dispatch_ticket"}], '
        '"risk_level": "L1|L2" (仅当任务完全不花钱/不删数据/不碰密钥/不注册外部账号时标L1；涉及改规则、花钱、架构大改或拍板一律标L2), '
        '"ticket_proposal": {"to": "team_roster中的工号或all", "title": "...", "status_text": "...", "goal": "...", "acceptance": "...", "priority": "normal|high"} (仅team_ops驱动器必填), '
        '"rule_proposal": {"track": "USER_PREFS|ACTIVE_DECISIONS|AGENT_GUARDRAILS", "title": "...", "body": "..."} (仅ai_evolve需要)'
        "}]}"
    )

    user_prompt = (
        f"## 当前驱动器：{drv['name']}（领域={drv['domain']}，触发源={trigger_source}）\n\n"
        f"### 驱动器自然语言说明书（Layer 2）\n{drv['instructions']}\n\n"
        f"### 本地客观上下文（已脱敏，今日日期 {ctx['today']}）\n"
        f"{json.dumps(ctx, ensure_ascii=False)}"
    )

    try:
        resp = client.chat_with_tools(
            system_prompt,
            [{"role": "user", "content": user_prompt}],
            [],
        )
        raw_text = resp.get("final_text") or resp.get("thought") or resp.get("content") or ""
        parsed = _extract_json_payload(raw_text)
    except Exception as exc:
        cfg_err = load_engine_config(ops_memory_dir)
        err_map = dict(cfg_err.get("driver_error_state") or {})
        prev_e = err_map.get(drv["id"]) if isinstance(err_map.get(drv["id"]), dict) else {}
        fail_cnt = int(prev_e.get("fail_count") or 0) + 1
        backoff_min = min(120, 30 * (2 ** min(fail_cnt - 1, 2)))
        until_s = (_now_cst_dt() + dt.timedelta(minutes=backoff_min)).strftime("%Y-%m-%d %H:%M:%S")
        err_map[drv["id"]] = {
            "fail_count": fail_cnt,
            "cooldown_until": until_s,
            "last_error": str(exc)[:180],
            "updated_at": _now_cst_str(),
        }
        save_engine_config(ops_memory_dir, {"driver_error_state": err_map})
        append_note(
            ops_memory_dir,
            f"run_error:{driver_id}",
            f"触发={trigger_source}，执行失败（第{fail_cnt}次，冷却至 {until_s} CST）：{str(exc)[:160]}",
        )
        return {"ok": False, "error": f"驱动器执行失败：{exc}", "driver_id": driver_id, "cooldown_until": until_s}

    existing_cards = load_handoff_cards(ops_memory_dir, auto_expire=True)
    existing_fps = {_normalize_title_fp(c.get("title", "")) for c in existing_cards if c.get("status") in ("pending", "tracking", "dispatched")}
    cfg_eng = load_engine_config(ops_memory_dir)
    dispatch_mode = str(cfg_eng.get("dream_dispatch_mode") or "assistant_draft").strip().lower()
    expire_days = max(3, int(cfg_eng.get("auto_expire_days") or 14))
    now_dt = _now_cst_dt()
    now_s = now_dt.strftime("%Y-%m-%d %H:%M:%S")
    exp_s = (now_dt + dt.timedelta(days=expire_days)).strftime("%Y-%m-%d %H:%M:%S")

    created_cards: list[dict[str, Any]] = []
    assistant_draft_items: list[dict[str, Any]] = []
    raw_cards = parsed.get("cards") if isinstance(parsed.get("cards"), list) else []
    for item in raw_cards[:3]:
        if not isinstance(item, dict):
            continue
        title = pii.sanitize_text(str(item.get("title") or "").strip())[:52]
        summary = pii.sanitize_text(str(item.get("summary") or "").strip())[:240]
        if not title or not summary:
            continue
        fp = _normalize_title_fp(title)
        if fp and fp in existing_fps:
            continue
        existing_fps.add(fp)

        ev_sids = [str(s) for s in (item.get("evidence_sessions") or []) if str(s) in valid_sids][:4]
        if not ev_sids and ctx["recent_sessions"]:
            ev_sids = [ctx["recent_sessions"][0]["session_id"]]

        # Normalize actions
        raw_acts = item.get("actions") if isinstance(item.get("actions"), list) else []
        clean_acts: list[dict[str, str]] = []
        for a in raw_acts[:3]:
            if not isinstance(a, dict):
                continue
            lbl = pii.sanitize_text(str(a.get("label") or "").strip())[:20]
            atype = str(a.get("action_type") or "decide").strip().lower()
            if atype not in ("decide", "track", "adopt_rule", "dispatch_ticket"):
                atype = "decide"
            if (not is_team_ops) and atype == "dispatch_ticket":
                continue
            if lbl:
                clean_acts.append({"label": lbl, "action_type": atype})
        risk_lv = str(item.get("risk_level") or "L2").strip().upper()
        if risk_lv not in ("L1", "L2"):
            risk_lv = "L2"

        clean_tp: dict[str, str] | None = None
        if is_team_ops:
            raw_tp = item.get("ticket_proposal") if isinstance(item.get("ticket_proposal"), dict) else None
            if raw_tp and str(raw_tp.get("title") or "").strip() and str(raw_tp.get("goal") or "").strip():
                ln = tlint.lint_ticket_payload(
                    title=pii.sanitize_text(str(raw_tp.get("title") or "").strip())[:140],
                    status_text=pii.sanitize_text(str(raw_tp.get("status_text") or "").strip())[:1000],
                    goal=pii.sanitize_text(str(raw_tp.get("goal") or "").strip())[:1000],
                    acceptance=pii.sanitize_text(str(raw_tp.get("acceptance") or "将成果归档至本人子仓并通过 update_ticket 提交验收").strip())[:600],
                )
                clean_tp = {
                    "to": str(raw_tp.get("to") or "all").strip()[:40] or "all",
                    "title": ln["title"],
                    "status_text": ln["status_text"],
                    "goal": ln["goal"],
                    "acceptance": ln["acceptance"],
                    "priority": str(raw_tp.get("priority") or "normal").strip().lower(),
                }
            else:
                ln = tlint.lint_ticket_payload(
                    title=pii.sanitize_text(f"【做梦改进】{title}")[:140],
                    status_text=pii.sanitize_text(str(item.get("why_now") or summary))[:1000],
                    goal=pii.sanitize_text(summary)[:1000],
                    acceptance="将核查结果或改进方案归档至本人子仓并通过 update_ticket(state='review', doc_session_id=...) 交付",
                )
                clean_tp = {
                    "to": "all",
                    "title": ln["title"],
                    "status_text": ln["status_text"],
                    "goal": ln["goal"],
                    "acceptance": ln["acceptance"],
                    "priority": "normal",
                }
            if not any(a["action_type"] == "dispatch_ticket" for a in clean_acts):
                clean_acts.insert(0, {"label": f"批准派单({clean_tp['to'][:16]})", "action_type": "dispatch_ticket"})
        if not clean_acts:
            if drv["domain"] == "ai_evolve":
                clean_acts = [{"label": "采纳并注入全部 AI", "action_type": "adopt_rule"}]
            else:
                clean_acts = [
                    {"label": "确认拍板", "action_type": "decide"},
                    {"label": "开始长线追踪", "action_type": "track"},
                ]

        safe_auto = _is_safe_l1_proposal(clean_tp) if clean_tp else False
        eff_risk = "L1" if safe_auto else "L2"

        card: dict[str, Any] = {
            "card_id": f"card_{now_dt.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:5]}",
            "domain": drv["domain"],
            "domain_label": DOMAIN_META[drv["domain"]]["label"],
            "driver_id": drv["id"],
            "driver_name": drv["name"],
            "role_tag": pii.sanitize_text(str(item.get("role_tag") or "").strip())[:28],
            "title": title,
            "summary": summary,
            "why_now": pii.sanitize_text(str(item.get("why_now") or "").strip())[:160],
            "evidence_sessions": ev_sids,
            "actions": clean_acts,
            "risk_level": eff_risk,
            "status": "pending",
            "chosen_option": "",
            "created_at": now_s,
            "updated_at": now_s,
            "expires_at": exp_s,
        }
        if clean_tp:
            card["ticket_proposal"] = clean_tp
            from plugins.org_proactive.tripartite_governance import is_backlog_drain_active
            if (
                dispatch_mode == "auto_team"
                and eff_risk == "L1"
                and not is_backlog_drain_active(ops_memory_dir)
                and bool(cfg_eng.get("auto_dispatch_l1", False))
                and _count_today_dream_auto_tickets(ops_memory_dir) < max(0, int(cfg_eng.get("auto_dispatch_daily_cap") or 10))
            ):
                dres = _dispatch_ticket_and_bus(
                    ops_memory_dir,
                    to_agent=clean_tp["to"],
                    title=clean_tp["title"],
                    status_text=clean_tp["status_text"] or card["why_now"],
                    goal=clean_tp["goal"],
                    acceptance=clean_tp["acceptance"],
                    priority=clean_tp["priority"],
                    ticket_ref="#DREAM-AUTO",
                    created_by="dream_engine",
                    source_card_id=card["card_id"],
                )
                tk = dres.get("ticket") or {}
                if tk.get("id"):
                    card["status"] = "dispatched"
                    card["auto_dispatched_ticket_id"] = tk["id"]
                    card["chosen_option"] = f"免确认自动派单 {tk['id']} → {tk.get('to', clean_tp['to'])}"
            elif dispatch_mode == "assistant_draft":
                coord_ag = wfs.resolve_coordinator_recipient(ops_memory_dir, fallback="all")
                card["assistant_draft"] = True
                card["chosen_option"] = f"做梦巡检草案（待协调席 {coord_ag} 审定 · 建议执行人 {clean_tp['to']}）"
                assistant_draft_items.append({"card_id": card["card_id"], "risk_level": eff_risk, "proposal": clean_tp})
        if drv["domain"] == "ai_evolve" and isinstance(item.get("rule_proposal"), dict):
            rp = item["rule_proposal"]
            card["rule_proposal"] = {
                "track": str(rp.get("track") or "AGENT_GUARDRAILS"),
                "title": pii.sanitize_text(str(rp.get("title") or title))[:64],
                "body": pii.sanitize_text(str(rp.get("body") or summary))[:220],
            }
        created_cards.append(card)

    if created_cards:
        save_handoff_cards(ops_memory_dir, created_cards + existing_cards)

    # In assistant_draft trial mode, consolidate team_ops drafts into 1 daily digest ticket to the active coordinator seat
    digest_ticket_id = ""
    if is_team_ops and dispatch_mode == "assistant_draft" and assistant_draft_items:
        coord_ag = wfs.resolve_coordinator_recipient(ops_memory_dir, fallback="all")
        lines_summary = []
        for idx, d_it in enumerate(assistant_draft_items, start=1):
            pr = d_it["proposal"]
            lines_summary.append(f"{idx}. [{d_it['risk_level']} · 建议 {pr['to']}] {pr['title']} — 目标：{pr['goal'][:100]}")
        dres = _dispatch_ticket_and_bus(
            ops_memory_dir,
            to_agent=coord_ag,
            title=f"【做梦巡检晨间草案 · {ctx['today']}】待协调席审定 {len(assistant_draft_items)} 项改进建议",
            status_text=f"事项：夜间做梦巡检草案汇总（试行模式，未直派全队）。现状：共产出 {len(assistant_draft_items)} 项候选建议。",
            goal="目标：由协调/审阅席筛选后决定是否正式派发给对应伙伴：\n" + "\n".join(lines_summary),
            acceptance="验收：审阅后确认采纳或忽略并归档关闭本汇总单。",
            priority="normal",
            ticket_ref="#DREAM-DIGEST",
            created_by="boss",
            source_card_id=assistant_draft_items[0]["card_id"],
        )
        digest_ticket_id = str((dres.get("ticket") or {}).get("id") or "")

    # Record last run timestamp, clear any prior error cooldown, & acknowledge hook
    last_runs = dict(cfg_eng.get("last_driver_runs") or {})
    last_runs[drv["id"]] = now_s
    err_map = dict(cfg_eng.get("driver_error_state") or {})
    err_map.pop(drv["id"], None)
    save_engine_config(ops_memory_dir, {"last_driver_runs": last_runs, "driver_error_state": err_map})
    phooks.acknowledge_hook(drv["hook"], db_path=db_path, engine_dir=engine_dir_of(ops_memory_dir), slot_key=slot_key)

    run_summary = pii.sanitize_text(str(parsed.get("run_summary") or f"产出 {len(created_cards)} 张交接卡"))[:180]
    elapsed = round(time.perf_counter() - t0, 2)
    append_note(
        ops_memory_dir,
        f"run:{drv['id']}",
        f"触发={trigger_source} · 模式={dispatch_mode} · 核查 {len(ctx['recent_sessions'])} 场会话 · 产出 {len(created_cards)} 张卡片 ({elapsed}s) — {run_summary}",
    )

    return {
        "ok": True,
        "driver_id": drv["id"],
        "driver_name": drv["name"],
        "domain": drv["domain"],
        "dispatch_mode": dispatch_mode,
        "digest_ticket_id": digest_ticket_id,
        "model": model_name,
        "elapsed_sec": elapsed,
        "run_summary": run_summary,
        "cards_created": len(created_cards),
        "cards": created_cards,
    }


def tick_proactive_runtime(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR,
    llm_client: Any | None = None,
    now_ts: float | None = None,
    idle_seconds: float | None = None,
) -> dict[str, Any]:
    """
    第一层统一调度心跳：
    先跑零 Token 机械钩子 -> 若无任何钩子命中，0 Token 毫秒返回；
    若某钩子命中，检查绑定该钩子且已过冷却期的启用驱动器并逐个静默执行。
    """
    cfg = load_engine_config(ops_memory_dir)
    if not cfg.get("enabled", True):
        return {"ran": False, "reason": "engine_paused"}

    edir = engine_dir_of(ops_memory_dir)
    probe = phooks.probe_all_hooks(
        db_path=db_path,
        engine_dir=edir,
        now_ts=now_ts,
        idle_seconds=idle_seconds,
        quiet_minutes=int(cfg.get("quiet_minutes") or 15),
        new_session_threshold=int(cfg.get("new_session_threshold") or 3),
        error_spike_threshold=int(cfg.get("error_spike_threshold") or 5),
        pulse_hours=tuple(int(h) for h in (cfg.get("pulse_hours") or [8, 13, 21])),
    )
    if not probe["any_triggered"]:
        return {"ran": False, "reason": "no_hook_triggered", "probe": probe}

    # Handle due trackers deterministically first (zero token!)
    if probe["hooks"]["tracker_due"]["triggered"]:
        for tid in probe["hooks"]["tracker_due"]["metric"].get("due_ids") or []:
            if tid:
                apply_tracker_action(ops_memory_dir, tracker_id=tid, action="check_now", db_path=db_path)

    # Execute at most 1 triggered LLM driver per heartbeat to protect quota & keep UI calm
    now_dt = _now_cst_dt(now_ts)
    last_runs = cfg.get("last_driver_runs") or {}
    err_state = cfg.get("driver_error_state") if isinstance(cfg.get("driver_error_state"), dict) else {}
    for drv in list_drivers(ops_memory_dir):
        if not drv.get("enabled"):
            continue
        hk = drv.get("hook")
        if hk not in probe["triggered_ids"] or hk == "tracker_due":
            continue
        es = err_state.get(drv["id"]) if isinstance(err_state.get(drv["id"]), dict) else None
        if es and str(es.get("cooldown_until") or ""):
            try:
                cd_dt = dt.datetime.strptime(str(es["cooldown_until"])[:19], "%Y-%m-%d %H:%M:%S")
                if now_dt < cd_dt:
                    continue
            except ValueError:
                pass
        last_s = str(last_runs.get(drv["id"]) or "")
        if last_s:
            try:
                last_dt = dt.datetime.strptime(last_s[:19], "%Y-%m-%d %H:%M:%S")
                if (now_dt - last_dt).total_seconds() < int(drv.get("cooldown_minutes") or 180) * 60:
                    continue
            except ValueError:
                pass
        slot_k = str((probe["hooks"].get("schedule_pulse") or {}).get("metric", {}).get("active_slot") or "") if hk == "schedule_pulse" else ""
        res = run_driver(
            drv["id"],
            db_path=db_path,
            ops_memory_dir=ops_memory_dir,
            trigger_source=f"hook:{hk}",
            llm_client=llm_client,
            slot_key=slot_k,
        )
        return {"ran": True, "driver_id": drv["id"], "hook": hk, "result": res}

    return {"ran": False, "reason": "all_triggered_drivers_in_cooldown", "probe": probe}


DISTILL_DRIVER_IDS = ("05_team_ops_driver", "01_decision_driver", "02_role_driver", "03_ideas_driver")


def run_dream_distillation(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR,
    llm_client: Any | None = None,
    trigger_source: str = "dream_pipeline",
    on_progress: Any | None = None,
) -> dict[str, Any]:
    """
    做梦后自动提炼流水线（单一后台主线）：
    1. 先零 Token 复查全部已到期的追踪项；
    2. 依次运行 01_decision_driver / 02_role_driver / 03_ideas_driver（仅启用的）；
    3. 跳过 04_ai_evolution_driver（做梦阶段已写入三轨热规则，避免重复）。
    每个驱动独立容错，不抛异常，绝不拖垮主梦境流程。
    """
    ensure_engine_bootstrap(ops_memory_dir)
    edir = engine_dir_of(ops_memory_dir)
    # Step 0: Quietly ingest any new/updated Bot sub-vault files so Dream sees today's team reports
    ws_dir = ops_memory_dir.parent / "workspaces"
    if ws_dir.exists() and db_path.exists():
        try:
            import workspace_fs as wfs
            wfs.ingest_workspaces_to_db(ws_dir, db_path, ops_memory_dir)
        except Exception:
            pass
    # Step 0b: Dream self-audit of today's tasks — autonomously review completed deliverables & archive stale history during sleep
    try:
        import cloud_ticket_reviewer as ctr
        ctr.run_autonomous_board_cycle(
            ops_dir=ops_memory_dir,
            db_path=db_path,
            llm_client=llm_client,
            run_llm=True,
            max_llm_reviews=5,
        )
    except Exception:
        pass
    try:
        import org_ecology as oeco
        oeco.record_dream_ecology_tuning(ops_memory_dir, trigger_source=trigger_source)
    except Exception:
        pass
    try:
        probe = phooks.probe_all_hooks(db_path=db_path, engine_dir=edir)
        if probe["hooks"]["tracker_due"]["triggered"]:
            for tid in probe["hooks"]["tracker_due"]["metric"].get("due_ids") or []:
                if tid:
                    apply_tracker_action(ops_memory_dir, tracker_id=tid, action="check_now", db_path=db_path)
    except Exception:
        pass

    drivers_by_id = {d["id"]: d for d in list_drivers(ops_memory_dir)}
    total_cards = 0
    results: list[dict[str, Any]] = []
    for did in DISTILL_DRIVER_IDS:
        drv = drivers_by_id.get(did)
        if not drv or not drv.get("enabled"):
            continue
        if callable(on_progress):
            try:
                on_progress(f"正在提炼：{drv['name']}")
            except Exception:
                pass
        try:
            r = run_driver(
                did,
                db_path=db_path,
                ops_memory_dir=ops_memory_dir,
                trigger_source=trigger_source,
                llm_client=llm_client,
            )
            results.append(r)
            if r.get("ok"):
                total_cards += int(r.get("cards_created") or 0)
        except Exception as exc:
            results.append({"ok": False, "driver_id": did, "error": str(exc)[:200]})

    append_note(
        ops_memory_dir,
        "dream_pipeline",
        f"触发={trigger_source} · 自动提炼完成（共跑 {len(results)} 个提炼器，新交付 {total_cards} 张卡片）",
    )
    return {"ok": True, "cards_created": total_cards, "results": results}


def get_proactive_dashboard(
    *,
    db_path: Path = DEFAULT_DB_PATH,
    ops_memory_dir: Path = DEFAULT_OPS_MEMORY_DIR,
) -> dict[str, Any]:
    ensure_engine_bootstrap(ops_memory_dir)
    cfg = load_engine_config(ops_memory_dir)
    edir = engine_dir_of(ops_memory_dir)
    probe = phooks.probe_all_hooks(
        db_path=db_path,
        engine_dir=edir,
        quiet_minutes=int(cfg.get("quiet_minutes") or 15),
        new_session_threshold=int(cfg.get("new_session_threshold") or 3),
        error_spike_threshold=int(cfg.get("error_spike_threshold") or 5),
        pulse_hours=tuple(int(h) for h in (cfg.get("pulse_hours") or [8, 13, 21])),
    )
    cards = load_handoff_cards(ops_memory_dir, auto_expire=True)
    trackers = load_trackers(ops_memory_dir)
    roles = load_roles(ops_memory_dir)
    taste = load_taste_profile(ops_memory_dir)
    drivers = list_drivers(ops_memory_dir)
    notes = read_notes_tail(ops_memory_dir, max_lines=30)

    pending_cards = [c for c in cards if c.get("status") == "pending"]
    domain_counts = {k: sum(1 for c in pending_cards if c.get("domain") == k) for k in DOMAIN_META}

    return {
        "engine_config": cfg,
        "pending_count": len(pending_cards),
        "active_trackers_count": sum(1 for t in trackers if t.get("status") == "active"),
        "domain_counts": domain_counts,
        "cards": cards,
        "trackers": trackers,
        "roles": roles,
        "taste_profile": taste,
        "drivers": drivers,
        "hooks_probe": probe,
        "hook_types": phooks.HOOK_TYPES,
        "domain_meta": DOMAIN_META,
        "notes_tail": notes,
    }


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(json.dumps(get_proactive_dashboard(), ensure_ascii=False, indent=2))
