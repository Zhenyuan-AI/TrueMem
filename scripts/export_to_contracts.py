#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
通用 M2 标准契约导出器 (export_to_contracts.py)
纯 Python 3.12+ 标准库实现，零第三方依赖，源码零个人姓名/用户名/业务词/固定盘符硬编码。

功能：
1. 读取本地已清洗的客观对话数据与本机只读普查数据（自动剔除先验总结/诊断文档，并动态剥离 owner 姓名）；
2. 导出完全符合 packages/contracts 契约规范的三份标准文件至 output/：
   - raw_events.jsonl   (LifeRawEvent)
   - tool_registry.json (ToolEntry)
   - bloat_manifest.json (BloatItem)
3. 支持 --publish-to <instance_dir> 安全投递至总装中枢实例目录，并调用目标库 DataBus(mode="real") 做全量校验。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import pii_sanitizer as pii  # noqa: E402

DEFAULT_CORPUS_JSON = REPO_ROOT / "knowledge" / "raw_corpus.json"
DEFAULT_GRAPH_JSON = REPO_ROOT / "knowledge" / "graph" / "mind_graph.json"
DEFAULT_PC_AUDIT_JSON = REPO_ROOT / "knowledge" / "pc_audit" / "pc_audit_raw.json"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "output"

# 契约枚举常量（与 packages/contracts/events.py 严格一致）
CONTENT_TYPES = (
    "dialogue_turn", "decision_moment", "tool_inventory", "disk_bloat",
    "order_record", "health_metric", "knowledge_note", "natal_record",
)
TOOL_CATEGORIES = (
    "ai_agent_ide", "media_audio_video", "dev_runtime",
    "browser_net", "office_knowledge", "emulator_highrisk", "other",
)
BLOAT_CATEGORIES = ("installer_leftover", "orphan_env", "docker_cache", "model_duplicate", "ide_cache", "other")
RISK_LEVELS = ("low", "medium", "high")
USER_CHOICES = ("keep_active", "sleep_archive", "cleanup_release")

EXCLUDED_META_PLATFORMS = {"Local Docs", "Local PC Audit", "Local Skills"}
EXCLUDED_META_PATH_HINTS = (
    "00_ceo_rules",
    "01_profile",
    "04_open_loops",
    "05_decision_log",
    "06_ecosystem_blueprint",
    "00_full_understanding",
    "_graph_overview",
    "pc_audit",
)

EXTERNAL_BUCKETS = {"NotebookLM", "Drive & Keep & YouTube"}
EXTERNAL_PLATFORMS = {"Google Keep", "Google Drive", "Google AI Studio", "YouTube"}

SECRET_REDACT_RES = [
    (re.compile(r"sk-[A-Za-z0-9_-]{12,}"), lambda m: f"{m.group(0)[:3]}****{m.group(0)[-2:]}"),
    (re.compile(r"ghp_[A-Za-z0-9]{16,}"), lambda m: f"{m.group(0)[:3]}****{m.group(0)[-2:]}"),
    (re.compile(r"AIza[A-Za-z0-9_-]{16,}"), lambda m: f"{m.group(0)[:3]}****{m.group(0)[-2:]}"),
    (re.compile(r"xox[baprs]-[A-Za-z0-9-]{10,}"), lambda m: f"{m.group(0)[:3]}****{m.group(0)[-2:]}"),
]

# 系统底层/驱动/补丁/内置组件噪音过滤器（通用 OS 组件名，零个人硬编码）
SYSTEM_NOISE_PATTERNS = (
    "microsoft visual c++", "windows sdk", "universal crt", "vcpp_", "vs_",
    "application verifier", "diagnostics", "clickonce", "dotnet", ".net",
    "documentation for", "debuggable package", "intellitrace", "kestrel",
    "entity framework", "directx", "vulkan", "realtek", "dolby", "bonjour",
    "on-screen keyboard", "command prompt", "control panel", "event viewer",
    "task manager", "task scheduler", "registry editor", "odbc data sources",
    "recovery drive", "recoverydrive", "narrator", "magnify", "sticky notes",
    "steps recorder", "file explorer", "administrative tools", "character map",
    "component services", "computer management", "console", "dfrgui",
    "disk cleanup", "iscsi initiator", "performance monitor", "resource monitor",
    "system configuration", "system information", "remote desktop connection",
    "livecaptions", "voiceaccess", "office 16 click-to-run", "office 语言首选项",
    "microsoft visual studio installer", "microsoft visual studio setup",
    "windows software development kit", "kits configuration installer",
    "msi development tools", "tools for desktop apps", "tools for uwp apps",
    "sample desktop apps", "sample uwp apps", "universal general midi",
    "vs script debugging", "install additional tools", "git release notes",
    "pydoc (", "python 3.14 manuals", "python 3.14 online documentation",
    "developer command prompt", "developer powershell", "blackmagic raw",
    "tightvnc service", "register tightvnc", "unregister tightvnc",
    "start tightvnc", "stop tightvnc", "visit tightvnc", "run tightvnc",
    "usbdk runtime", "readme", "faq", "homepage", "website",
    "dokumentation", "new folder", "_build", "_dl", "run", "search", "services",
    "winrt intellisense", "extension sdk", "app certification kit", "app cert kit",
    "sdk arm64", "targeting pack", "winappdeploy", "windows driver package",
    "windows powershell", "windows defender firewall", "windows media player",
    "application compatibility fix database", "ramdisk 设置", "一般设置",
    "挂载镜像文件", "必应图像", "听歌识曲", "抖音安全组件", "adobe助手", "隔空传送", "npcap",
)

SYSTEM_NOISE_EXACT = {"照片", "photos", "camera", "相机", "设置", "settings", "clock", "时钟", "天气"}


def build_runtime_scrubbers(owner_hint: str = "") -> list[tuple[re.Pattern[str], str]]:
    """运行时动态构造脱敏器：绝不在源码中硬编码任何自然人姓名或本机用户名。"""
    home_path = Path.home()
    home_win = str(home_path)
    home_posix = home_path.as_posix()
    home_name = home_path.name

    rules: list[tuple[re.Pattern[str], str]] = []
    for raw_p in dict.fromkeys([home_win.replace("\\", "\\\\"), home_win, home_posix]):
        if raw_p:
            rules.append((re.compile(re.escape(raw_p), re.IGNORECASE), "%USERPROFILE%"))

    name_tokens: list[str] = []
    for candidate in (owner_hint.strip(), home_name.strip()):
        if candidate and len(candidate) >= 2 and any(ord(c) > 127 for c in candidate):
            name_tokens.append(candidate)
            if len(candidate) >= 3:
                name_tokens.append(candidate[-2:])
                name_tokens.append(candidate[:2])
    for tok in dict.fromkeys(name_tokens):
        rules.append((re.compile(re.escape(tok)), "[USER]"))
    return rules


def sanitize_text(text: str, scrubbers: list[tuple[re.Pattern[str], str]]) -> str:
    if not text:
        return ""
    out = pii.sanitize_text(str(text))
    for pat, repl in scrubbers:
        out = pat.sub(repl, out)
    return out


def normalize_iso_utc(date_str: str) -> str:
    s = str(date_str or "").strip()
    m_full = re.match(r"^(\d{4})-(\d{2})-(\d{2})", s)
    if m_full:
        return f"{m_full.group(1)}-{m_full.group(2)}-{m_full.group(3)}T00:00:00Z"
    m_ym = re.match(r"^(\d{4})-(\d{2})", s)
    if m_ym:
        return f"{m_ym.group(1)}-{m_ym.group(2)}-01T00:00:00Z"
    return "1970-01-01T00:00:00Z"


def is_excluded_meta(node: dict[str, Any]) -> bool:
    if str(node.get("source_platform") or "") in EXCLUDED_META_PLATFORMS:
        return True
    for p in node.get("paths") or []:
        low = str(p).lower()
        if any(h in low for h in EXCLUDED_META_PATH_HINTS):
            return True
    return False


def is_external_upload(node: dict[str, Any]) -> bool:
    if isinstance(node.get("is_external_upload"), bool):
        return node["is_external_upload"]
    sp = str(node.get("source_platform") or "")
    sb = str(node.get("source_bucket") or "")
    at = str(node.get("attr_tag") or "")
    if sb in EXTERNAL_BUCKETS or sp in EXTERNAL_PLATFORMS or sp.startswith("NotebookLM"):
        return True
    if "外部" in at or "NotebookLM" in at:
        return True
    return False


def map_source_connector(source_platform: str) -> str:
    low = (source_platform or "").lower()
    if "deepseek" in low:
        return "connector-archive-deepseek"
    if "notebooklm" in low:
        return "connector-archive-notebooklm"
    if "gemini" in low or "ai mode" in low or "google" in low or "youtube" in low:
        return "connector-archive-google-takeout"
    if "workbuddy" in low:
        return "connector-local-workbuddy"
    if "dsh" in low:
        return "connector-local-dsh"
    if "codex" in low:
        return "connector-local-codex"
    if "openclaw" in low:
        return "connector-local-openclaw"
    if "antigravity" in low:
        return "connector-local-antigravity"
    if "memorysql" in low:
        return "connector-local-memorysql"
    return "connector-ai-chats-generic"


# ---------------- 1. 导出 raw_events.jsonl (LifeRawEvent) ----------------
def build_raw_events(graph_data: dict[str, Any], scrubbers: list[tuple[re.Pattern[str], str]]) -> tuple[list[dict[str, Any]], int]:
    events: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    excluded_count = 0

    for node in graph_data.get("nodes", []):
        if node.get("level") != 4:
            continue
        if is_excluded_meta(node):
            excluded_count += 1
            continue

        ext_flag = is_external_upload(node)
        src_plat = str(node.get("source_platform") or "unknown")
        connector = map_source_connector(src_plat)
        raw_item_id = str(node.get("id") or node.get("title") or "")
        event_id = hashlib.sha256(f"{connector}:{raw_item_id}".encode("utf-8")).hexdigest()
        if event_id in seen_ids:
            continue
        seen_ids.add(event_id)

        title = sanitize_text(str(node.get("title") or ""), scrubbers).strip()
        summary = sanitize_text(str(node.get("summary") or ""), scrubbers).strip()
        detail = sanitize_text(str(node.get("detail") or ""), scrubbers).strip()

        parts = [f"[{title}]" if title else "", summary]
        if detail and detail != summary:
            parts.append(detail)
        digest = "\n".join(p for p in parts if p).strip()
        if len(digest) > 1980:
            digest = digest[:1977].rstrip() + "..."

        paths = [sanitize_text(str(p), scrubbers) for p in (node.get("paths") or [])]
        uri_seed = "|".join(paths) if paths else f"{connector}:{raw_item_id}"
        source_uri_hash = hashlib.sha256(uri_seed.encode("utf-8")).hexdigest()[:32]

        archive_sid = str(node.get("archive_session_id") or raw_item_id)
        metrics: dict[str, Any] = {
            "turns": int(node.get("turns", 1) or 1),
            "source_platform": sanitize_text(src_plat, scrubbers),
            "weight": float(node.get("weight", 1.0) or 1.0),
            "archive_session_id": archive_sid,
            "archive_uri": f"archive://session/{archive_sid}",
        }
        for k in ("tool_call_count", "error_count", "skill_read_count"):
            if node.get(k) is not None:
                metrics[k] = int(node.get(k) or 0)

        row = {
            "event_id": event_id,
            "source_connector": connector,
            "timestamp": normalize_iso_utc(str(node.get("date_str") or "")),
            "content_type": "knowledge_note" if ext_flag else "dialogue_turn",
            "is_external_upload": ext_flag,
            "pii_sanitized": True,
            "raw_text_digest": digest,
            "source_trust_level": 0.75 if ext_flag else 0.95,
            "metrics": metrics,
            "source_uri_hash": source_uri_hash,
        }
        validate_raw_event(row)
        events.append(row)

    return events, excluded_count


def validate_raw_event(row: dict[str, Any]) -> None:
    assert row["content_type"] in CONTENT_TYPES, f"invalid content_type: {row['content_type']}"
    assert row["pii_sanitized"] is True, "pii_sanitized must be True"
    assert isinstance(row["is_external_upload"], bool), "is_external_upload must be bool"
    assert len(row["raw_text_digest"]) <= 2000, f"raw_text_digest too long: {len(row['raw_text_digest'])}"
    assert 0.0 <= float(row["source_trust_level"]) <= 1.0, "source_trust_level out of range"


# ---------------- 2. 导出 tool_registry.json (ToolEntry) ----------------
def classify_tool_entry(name: str, orig_cat: str) -> tuple[str, str | None, str]:
    low = name.lower()

    # 模拟器 / 高风险虚拟环境
    if any(k in low for k in ("雷电", "leidian", "ldplayer", "mumu", "bluestacks", "nox", "scrcpy")):
        return "emulator_highrisk", "android_emulator_cluster", ""

    # AI IDE / Agent 工具集群
    if any(k in low for k in (
        "antigravity", "workbuddy", "cursor", "trae", "qoder", "codebuddy",
        "deepseek harness", "dsh-go", "opencode", "codex", "claude", "coze",
        "orca", "codearts", "grok bot", "memorysql", "gemini", "copilot", "cc-switch",
        "元宝", "豆包", "扣子", "识流", "ai助手", "ai 助手",
    )):
        if any(x in low for x in ("memorysql", "cc-switch")):
            rg = None
        elif any(x in low for x in ("元宝", "豆包", "扣子", "识流", "ai助手", "ai 助手", "coze")):
            rg = "ai_assistant_app_cluster"
        else:
            rg = "ai_coding_ide_cluster"
        hint = ""
        if "codex" in low:
            hint = "codex --version"
        elif "claude" in low:
            hint = "claude --version"
        return "ai_agent_ide", rg, hint

    # 音视频与视觉创作
    if any(k in low for k in (
        "premiere", "剪映", "capcut", "chatcut", "shotcut", "kdenlive", "davinci",
        "audition", "animate", "blender", "obs", "ffmpeg", "ffprobe", "voicestudio",
        "voice-studio", "33taici", "录音笔", "minimax design", "pencil", "photoshop",
        "直播伴侣", "youtube", "视频与图片下载", "视频下载",
    )):
        rg = "video_editor_cluster" if any(v in low for v in ("premiere", "剪映", "capcut", "chatcut", "shotcut", "kdenlive", "davinci")) else None
        hint = "ffmpeg -version" if "ffmpeg" in low else ("ffprobe -version" if "ffprobe" in low else "")
        return "media_audio_video", rg, hint

    # 浏览器与网络
    if any(k in low for k in (
        "chrome", "edge", "firefox", "brave", "adspower", "browser",
        "v2ray", "clash", "sandboxie", "tightvnc",
        "向日葵", "todesk", "teamviewer", "rustdesk", "anydesk", "sunlogin",
    )):
        rg = "browser_cluster" if any(b in low for b in ("chrome", "edge", "firefox", "brave", "adspower", "browser")) else None
        return "browser_net", rg, ""

    # 开发与底层运行时
    if any(k in low for k in (
        "python", "node", "npm", "pnpm", "uv", "git", "docker", "wsl",
        "windows subsystem for linux", "visual studio", "rustup", "ripgrep",
        "tesseract", "微信开发者工具", "rar", "7-zip", "disktree", "imdisk", "recuva", "zadig",
    )):
        hint = ""
        for cmd_k, cmd_h in (
            ("node", "node -v"), ("pnpm", "pnpm -v"), ("npm", "npm -v"),
            ("uv", "uv --version"), ("git", "git --version"), ("docker", "docker --version"),
            ("wsl", "wsl --status"), ("ripgrep", "rg --version"),
        ):
            if cmd_k in low and "github" not in low and "desktop" not in low:
                hint = cmd_h
                break
        return "dev_runtime", None, hint

    # 办公、知识库与即时通信
    if any(k in low for k in (
        "obsidian", "onenote", "notion", "ima", "腾讯文档", "office", "word", "excel",
        "powerpoint", "wps", "微信", "wechat", "企业微信", "飞书", "lark", "钉钉", "qq",
        "telegram", "百度网盘", "localsend", "onedrive",
    )):
        rg = "note_knowledge_cluster" if any(n in low for n in ("obsidian", "onenote", "notion", "ima", "腾讯文档")) else None
        return "office_knowledge", rg, ""

    return "other", None, ""


def is_tool_noise(name: str, loc: str) -> bool:
    low = name.lower().strip()
    if not low or len(low) <= 1 or low in SYSTEM_NOISE_EXACT:
        return True
    # 排除散落的安装包/压缩包/破解插件（应归入 bloat_manifest，而非已装工具）
    if low.endswith((".zip", ".exe", ".msi", ".rar", ".7z", ".dmg")) or "破解" in low or "crack" in low:
        return True
    if any(p in low for p in SYSTEM_NOISE_PATTERNS):
        return True
    # 排除带日期戳的临时解包快照目录（如 xxx-20261204）
    if re.search(r"[-_]20\d{6}\b", low):
        return True
    # 排除纯快捷方式重复后缀如 "(2)"
    if re.search(r"\(\d+\)$", low):
        return True
    return False


def build_tool_registry(pc_data: dict[str, Any], scrubbers: list[tuple[re.Pattern[str], str]]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    seen_norm: set[str] = set()

    def _add_tool(name: str, version: str, orig_cat: str, hint_override: str = "") -> None:
        clean_name = sanitize_text(name, scrubbers).strip()
        if not clean_name or is_tool_noise(clean_name, ""):
            return
        # 归一化去重（例如 "Antigravity 2.38.0" 与 "Antigravity"、"Telegram Desktop" 与 "Telegram" 合并）
        base_key = re.sub(r"\s*\((?:user|64位|32位|x64|x86)\)\s*$", "", clean_name, flags=re.I).strip()
        base_key = re.sub(r"\s+v?\d[\d.\-_a-z]*$", "", base_key, flags=re.I).strip()
        base_key = re.sub(r"\s*(?:正式版|desktop)$", "", base_key, flags=re.I).strip().lower()
        if base_key == "windows subsystem for linux":
            base_key = "wsl"
        if base_key in seen_norm:
            return
        seen_norm.add(base_key)

        cat, rg, hint = classify_tool_entry(clean_name, orig_cat)
        if hint_override:
            hint = hint_override
        tid = "tool_" + hashlib.sha256(base_key.encode("utf-8")).hexdigest()[:12]
        row = {
            "tool_id": tid,
            "name": clean_name,
            "category": cat,
            "version": sanitize_text(version, scrubbers).strip(),
            "redundancy_group": rg,
            "reuse_command_hint": hint,
            "last_used": None,
            "size_bytes": 0,
        }
        validate_tool_entry(row)
        entries.append(row)

    # 先收录命令行探针确认可用的核心运行时（优先级最高，带精确版本与调用提示）
    for rt in pc_data.get("hardware", {}).get("runtimes", []):
        if rt.get("status") == "可用":
            tname = str(rt.get("tool") or "")
            ver = str(rt.get("version") or "")
            hint_map = {
                "Node.js": "node -v",
                "npm": "npm -v",
                "pnpm": "pnpm -v",
                "uv": "uv --version",
                "Git": "git --version",
                "FFmpeg": "ffmpeg -version",
                "FFprobe": "ffprobe -version",
                "Docker": "docker --version",
                "WSL": "wsl --status",
                "Codex CLI": "codex --version",
                "Claude CLI": "claude --version",
            }
            _add_tool(tname, ver[:60], "dev_runtime", hint_map.get(tname, ""))

    # 再按带版本号优先的顺序收录桌面软件
    sw_by_cat = pc_data.get("software_and_skills", {}).get("software_by_category", {})
    all_sw: list[tuple[str, dict[str, Any]]] = []
    for orig_cat, lst in sw_by_cat.items():
        for it in lst:
            all_sw.append((orig_cat, it))
    all_sw.sort(key=lambda x: (0 if x[1].get("version") else 1, str(x[1].get("name", "")).lower()))

    for orig_cat, it in all_sw:
        _add_tool(str(it.get("name") or ""), str(it.get("version") or ""), orig_cat)

    return entries


def validate_tool_entry(row: dict[str, Any]) -> None:
    assert row["category"] in TOOL_CATEGORIES, f"invalid ToolEntry.category: {row['category']}"
    assert isinstance(row["tool_id"], str) and row["tool_id"]
    assert isinstance(row["name"], str) and row["name"]


# ---------------- 3. 导出 bloat_manifest.json (BloatItem) ----------------
def classify_bloat_candidate(name: str, path_str: str, size_mb: float) -> tuple[str, str, str, str] | None:
    """纯通用磁盘肿胀探测规则（零个人业务硬编码）：返回 (category, risk_level, suggested_choice, reason) 或 None。"""
    low_n = name.lower()
    low_p = path_str.lower()

    # 1. 残留安装包 / 解压缩废包 / 破解插件
    if low_n.endswith((".exe", ".msi", ".dmg")) and size_mb >= 1.0:
        return ("installer_leftover", "low", "cleanup_release", "Standalone installer or build binary leftover on disk.")
    if any(k in low_n for k in ("安装包", "360downloads", "rar解压缩", "破解", "crack")) and size_mb >= 5.0:
        r_lvl = "high" if ("破解" in low_n or "crack" in low_n) else "low"
        return ("installer_leftover", r_lvl, "cleanup_release", "Installer archive or unpacked package directory.")

    # 2. 重复包管理缓存 / 临时沙盒 / 浏览器驱动缓存
    if any(k in low_n for k in ("npm-cache", ".pnpm-store", "playwright-browsers", "temp_estest", "sandbox", "baidunetdisktmp")) and size_mb >= 10.0:
        return ("orphan_env", "low", "cleanup_release", "Reproducible package manager cache or temporary sandbox directory.")

    # 3. 本地大模型权重目录
    if low_n == "models" and size_mb >= 500.0:
        return ("model_duplicate", "medium", "sleep_archive", "Large local model weights directory (>500MB); verify active usage.")

    # 4. IDE / Agent 临时工作区与旧备份缓存
    if any(k in low_n for k in ("_work", "antigravity-backup", "backup")) and size_mb >= 100.0:
        return ("ide_cache", "medium", "sleep_archive", "Large temporary workspace or legacy IDE backup (>100MB).")

    # 5. 大体积模拟器镜像目录
    if any(k in low_n for k in ("leidian", "mumu", "bluestacks")) and size_mb >= 50.0:
        return ("other", "medium", "cleanup_release", "Android emulator disk image / data directory.")

    # 6. 超大沉睡下载/未知归档目录 (> 400MB)
    if any(k in low_n for k in ("download", "downloads", "echotrace")) and size_mb >= 400.0:
        return ("other", "medium", "sleep_archive", "Large accumulated download or export directory (>400MB).")

    return None


def build_bloat_manifest(pc_data: dict[str, Any], scrubbers: list[tuple[re.Pattern[str], str]]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    dr = pc_data.get("drives_and_wechat", {})

    def _inspect_entry(entry: dict[str, Any]) -> None:
        raw_path = sanitize_text(str(entry.get("path") or ""), scrubbers)
        if not raw_path or raw_path.lower() in seen_paths:
            return
        size_mb = float(entry.get("size_mb", 0.0) or 0.0)
        if size_mb <= 0:
            return
        name = sanitize_text(str(entry.get("name") or Path(raw_path).name), scrubbers)
        hit = classify_bloat_candidate(name, raw_path, size_mb)
        if not hit:
            return
        seen_paths.add(raw_path.lower())
        cat, risk, choice, reason = hit
        reclaim_bytes = max(0, int(round(size_mb * 1024 * 1024)))
        iid = "bloat_" + hashlib.sha256(raw_path.lower().encode("utf-8")).hexdigest()[:12]
        row = {
            "item_id": iid,
            "category": cat,
            "path": raw_path,
            "reclaimable_bytes": reclaim_bytes,
            "risk_level": risk,
            "suggested_choice": choice,
            "reason": reason,
        }
        validate_bloat_item(row)
        items.append(row)

    for entries in (dr.get("root_inventory") or {}).values():
        for e in entries:
            _inspect_entry(e)
    for entries in (dr.get("focus_stats") or {}).values():
        for e in entries:
            _inspect_entry(e)

    # 也检查软件清单中误落在便携软件目录里的残留压缩包或破解插件
    for lst in pc_data.get("software_and_skills", {}).get("software_by_category", {}).values():
        for sw in lst:
            nm = str(sw.get("name") or "")
            loc = str(sw.get("location") or "")
            if loc and (nm.lower().endswith((".exe", ".zip", ".msi")) or "破解" in nm):
                _inspect_entry({"name": nm, "path": loc, "size_mb": 10.0})

    items.sort(key=lambda x: -x["reclaimable_bytes"])
    return items


def validate_bloat_item(row: dict[str, Any]) -> None:
    assert row["category"] in BLOAT_CATEGORIES, f"invalid BloatItem.category: {row['category']}"
    assert row["risk_level"] in RISK_LEVELS, f"invalid BloatItem.risk_level: {row['risk_level']}"
    assert row["suggested_choice"] in USER_CHOICES, f"invalid BloatItem.suggested_choice: {row['suggested_choice']}"
    assert isinstance(row["reclaimable_bytes"], int) and row["reclaimable_bytes"] >= 0


# ---------------- 写入与可选投递 + DataBus 校验 ----------------
def write_outputs(out_dir: Path, raw_events: list[dict[str, Any]], tools: list[dict[str, Any]], bloats: list[dict[str, Any]]) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    p_raw = out_dir / "raw_events.jsonl"
    p_tool = out_dir / "tool_registry.json"
    p_bloat = out_dir / "bloat_manifest.json"

    p_raw.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in raw_events) + ("\n" if raw_events else ""),
        encoding="utf-8",
    )
    p_tool.write_text(json.dumps(tools, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    p_bloat.write_text(json.dumps(bloats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"raw_events": str(p_raw), "tool_registry": str(p_tool), "bloat_manifest": str(p_bloat)}


def publish_and_verify(
    instance_dir: Path,
    core_repo: Path,
    raw_events: list[dict[str, Any]],
    tools: list[dict[str, Any]],
    bloats: list[dict[str, Any]],
) -> dict[str, Any]:
    ledger_dir = instance_dir / "ledger"
    reg_dir = instance_dir / "registry"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    reg_dir.mkdir(parents=True, exist_ok=True)

    (ledger_dir / "raw_events.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in raw_events) + ("\n" if raw_events else ""),
        encoding="utf-8",
    )
    (reg_dir / "tool_registry.json").write_text(json.dumps(tools, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (reg_dir / "bloat_manifest.json").write_text(json.dumps(bloats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # 使用总装中枢 DataBus(mode="real") 逐槽回读与契约校验
    sys.path.insert(0, str(core_repo.resolve()))
    from packages.contracts import DataBus  # type: ignore

    bus = DataBus(mode="real", owner="D01", instance_dir=instance_dir.resolve())
    r_ev = bus.get_raw_events()
    r_tl = bus.get_tool_registry()
    r_bl = bus.get_bloat_manifest()
    return {
        "databus_mode": "real",
        "instance_dir": str(instance_dir.resolve()),
        "verified_raw_events": len(r_ev),
        "verified_tool_registry": len(r_tl),
        "verified_bloat_manifest": len(r_bl),
    }


def parse_args() -> argparse.Namespace:
    default_input = DEFAULT_CORPUS_JSON if DEFAULT_CORPUS_JSON.exists() else DEFAULT_GRAPH_JSON
    parser = argparse.ArgumentParser(description="通用 M2 标准契约导出器 (LifeRawEvent / ToolEntry / BloatItem)")
    parser.add_argument("--corpus-json", "--graph-json", dest="graph_json", type=Path, default=default_input, help="已清洗客观语料 JSON 路径（默认优先 knowledge/raw_corpus.json）")
    parser.add_argument("--pc-audit-json", type=Path, default=DEFAULT_PC_AUDIT_JSON, help="本机只读普查 JSON 路径")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="本地契约导出目录")
    parser.add_argument("--publish-to", type=Path, default=None, help="可选：投递至总装中枢 instance 目录路径")
    parser.add_argument("--core-repo", type=Path, default=None, help="可选：总装中枢仓库根目录（默认取 publish-to 父目录）")
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()

    graph_data = json.loads(args.graph_json.read_text(encoding="utf-8")) if args.graph_json.exists() else {"nodes": []}
    pc_data = json.loads(args.pc_audit_json.read_text(encoding="utf-8")) if args.pc_audit_json.exists() else {}

    # 动态获取并剥离 owner 姓名（不在源码硬编码任何姓名）
    owner_hint = str(graph_data.get("meta", {}).get("owner") or pc_data.get("owner") or "")
    scrubbers = build_runtime_scrubbers(owner_hint)

    raw_events, excluded_meta = build_raw_events(graph_data, scrubbers)
    tools = build_tool_registry(pc_data, scrubbers)
    bloats = build_bloat_manifest(pc_data, scrubbers)

    out_paths = write_outputs(args.output_dir, raw_events, tools, bloats)

    report: dict[str, Any] = {
        "status": "EXPORT_CONTRACTS_OK",
        "counts": {
            "raw_events": len(raw_events),
            "raw_events_external": sum(1 for e in raw_events if e["is_external_upload"]),
            "raw_events_native": sum(1 for e in raw_events if not e["is_external_upload"]),
            "excluded_meta_nodes": excluded_meta,
            "tool_registry": len(tools),
            "tools_with_redundancy_group": sum(1 for t in tools if t["redundancy_group"]),
            "bloat_manifest": len(bloats),
            "bloat_reclaimable_gb": round(sum(b["reclaimable_bytes"] for b in bloats) / (1024**3), 2),
        },
        "outputs": out_paths,
    }

    if args.publish_to is not None:
        core_repo = args.core_repo if args.core_repo else args.publish_to.resolve().parent
        report["publish_verification"] = publish_and_verify(args.publish_to, core_repo, raw_events, tools, bloats)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
