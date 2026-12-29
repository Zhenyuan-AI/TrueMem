#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
通用全机数字家底与安全排雷只读普查脚本 (full_pc_audit.py)
纯 Python 3.12 标准库实现，零第三方依赖，源码零个人姓名/用户名/业务词/固定盘符硬编码，全程 100% 外部只读。

采集 4 大客观板块并落盘至输出目录（默认 knowledge/pc_audit/）：
1. 硬件算力、磁盘余量与底层运行环境；
2. 本机 5 大类软件资产 + 全平台 AI Skills / Plugins / MCP 去重总账；
3. 全盘目录、大压缩包与微信本地明文文件资产只读盘点（绝不触碰任何加密 .db / 密钥）；
4. 本机工作目录暴露凭证与明文配置安全排雷审计（强制不可逆打码脱敏输出）。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
try:
    import winreg  # type: ignore[import-not-found]
except ImportError:
    winreg = None  # type: ignore[assignment]
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_AUDIT_DIR = REPO_ROOT / "knowledge" / "pc_audit"

WRONG_HOMOPHONE = "\u5e08\u5085"
CANONICAL_TERM = "\u5e08\u7236"


def _build_identity_patterns() -> list[tuple[re.Pattern[str], str]]:
    home_path = Path.home()
    home_win = str(home_path)
    home_win_escaped = home_win.replace("\\", "\\\\")
    home_posix = home_path.as_posix()
    home_name = home_path.name

    patterns: list[tuple[re.Pattern[str], str]] = []
    for raw_path in dict.fromkeys([home_win_escaped, home_win, home_posix]):
        if raw_path:
            patterns.append((re.compile(re.escape(raw_path), re.IGNORECASE), "%USERPROFILE%"))

    variants: list[str] = []
    if home_name and len(home_name) >= 2 and any(ord(ch) > 127 for ch in home_name):
        variants.append(home_name)
        if len(home_name) >= 3:
            variants.append(home_name[-2:])
            variants.append(home_name[:2])
    for v in dict.fromkeys(variants):
        patterns.append((re.compile(re.escape(v)), "[USER]"))
    return patterns


IDENTITY_PATTERNS = _build_identity_patterns()


def mask_secret(val: str) -> str:
    """对疑似凭证做不可逆打码，绝不暴露可被正则或人工还原的完整明文。"""
    s = (val or "").strip().strip("\"'`")
    if len(s) <= 8:
        return "****"
    return f"{s[:3]}****{s[-2:]}"


RAW_SECRET_REDACT = [
    (re.compile(r"sk-[A-Za-z0-9_-]{8,}"), lambda m: mask_secret(m.group(0))),
    (re.compile(r"ghp_[A-Za-z0-9]{10,}"), lambda m: mask_secret(m.group(0))),
    (re.compile(r"AIza[A-Za-z0-9_-]{10,}"), lambda m: mask_secret(m.group(0))),
    (re.compile(r"xox[baprs]-[A-Za-z0-9-]{8,}"), lambda m: mask_secret(m.group(0))),
]


def sanitize_text(text: str, *, fix_homophone: bool = False) -> str:
    if not text:
        return ""
    out = text
    for pat, repl in RAW_SECRET_REDACT:
        out = pat.sub(repl, out)
    for pat, repl in IDENTITY_PATTERNS:
        out = pat.sub(repl, out)
    if fix_homophone:
        out = out.replace(WRONG_HOMOPHONE, CANONICAL_TERM)
    return out


def run_cmd_capture(args: list[str], timeout: int = 5) -> tuple[int, str]:
    try:
        cp = subprocess.run(
            args,
            capture_output=True,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        raw_bytes = cp.stdout or cp.stderr or b""
        # WSL 等 Windows 工具偶发输出 UTF-16LE，优先自动识别去空字节
        if b"\x00" in raw_bytes[:200]:
            try:
                out = raw_bytes.decode("utf-16-le", errors="replace").replace("\x00", "").strip()
            except Exception:
                out = raw_bytes.decode("utf-8", errors="replace").replace("\x00", "").strip()
        else:
            try:
                out = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                out = raw_bytes.decode("gbk", errors="replace")
            out = out.replace("\x00", "").strip()
        return cp.returncode, sanitize_text(out)
    except Exception as exc:
        return -1, sanitize_text(str(exc))


# ---------------- 板块一：硬件算力与运行环境 ----------------
def collect_hardware_and_runtime() -> dict[str, Any]:
    ps_cmd = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$os = Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, OSArchitecture
$cpu = Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors, MaxClockSpeed
$cs = Get-CimInstance Win32_ComputerSystem | Select-Object TotalPhysicalMemory, Manufacturer, Model
$gpus = Get-CimInstance Win32_VideoController | Select-Object Name, AdapterRAM, DriverVersion
$disks = Get-CimInstance Win32_LogicalDisk -Filter "DriveType=3" | Select-Object DeviceID, VolumeName, Size, FreeSpace
@{
  os = $os;
  cpu = @($cpu);
  cs = $cs;
  gpus = @($gpus);
  disks = @($disks);
} | ConvertTo-Json -Depth 4 -Compress
"""
    rc, raw = run_cmd_capture(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_cmd],
        timeout=15,
    )
    hw: dict[str, Any] = {"raw_ok": rc == 0}
    if rc == 0 and raw:
        try:
            data = json.loads(raw)
            os_info = data.get("os") or {}
            cs_info = data.get("cs") or {}
            cpus = data.get("cpu") or []
            if isinstance(cpus, dict):
                cpus = [cpus]
            gpus = data.get("gpus") or []
            if isinstance(gpus, dict):
                gpus = [gpus]
            disks = data.get("disks") or []
            if isinstance(disks, dict):
                disks = [disks]

            ram_bytes = int(cs_info.get("TotalPhysicalMemory") or 0)
            hw["os"] = f"{os_info.get('Caption', '')} ({os_info.get('Version', '')}, {os_info.get('OSArchitecture', '')})".strip()
            hw["machine"] = f"{cs_info.get('Manufacturer', '')} {cs_info.get('Model', '')}".strip()
            hw["ram_gb"] = round(ram_bytes / (1024**3), 1) if ram_bytes else 0
            hw["cpus"] = [
                {
                    "name": (c.get("Name") or "").strip(),
                    "cores": c.get("NumberOfCores"),
                    "threads": c.get("NumberOfLogicalProcessors"),
                    "mhz": c.get("MaxClockSpeed"),
                }
                for c in cpus
            ]
            hw["gpus"] = [
                {
                    "name": (g.get("Name") or "").strip(),
                    "vram_gb": round(int(g.get("AdapterRAM") or 0) / (1024**3), 2),
                    "driver": g.get("DriverVersion") or "",
                }
                for g in gpus
            ]
            hw["disks"] = []
            for d in disks:
                size_b = int(d.get("Size") or 0)
                free_b = int(d.get("FreeSpace") or 0)
                used_pct = round((1 - free_b / size_b) * 100, 1) if size_b else 0.0
                hw["disks"].append(
                    {
                        "drive": d.get("DeviceID", ""),
                        "label": sanitize_text(d.get("VolumeName") or ""),
                        "total_gb": round(size_b / (1024**3), 1),
                        "free_gb": round(free_b / (1024**3), 1),
                        "used_pct": used_pct,
                    }
                )
        except Exception as exc:
            hw["parse_error"] = sanitize_text(str(exc))

    # 常用运行环境与 CLI 探针（动态使用当前解释器，零路径硬编码）
    probes: list[tuple[str, list[str]]] = [
        ("Python", [sys.executable, "--version"]),
        ("Node.js", ["node", "-v"]),
        ("npm", ["cmd", "/c", "npm", "-v"]),
        ("pnpm", ["cmd", "/c", "pnpm", "-v"]),
        ("uv", ["uv", "--version"]),
        ("Git", ["git", "--version"]),
        ("FFmpeg", ["ffmpeg", "-version"]),
        ("FFprobe", ["ffprobe", "-version"]),
        ("Docker", ["docker", "--version"]),
        ("WSL", ["wsl", "--status"]),
        ("VS Code CLI", ["cmd", "/c", "code", "--version"]),
        ("Codex CLI", ["cmd", "/c", "codex", "--version"]),
        ("Claude CLI", ["cmd", "/c", "claude", "--version"]),
        ("Orca CLI", ["cmd", "/c", "orca", "--version"]),
        ("Ollama", ["ollama", "--version"]),
    ]
    runtimes: list[dict[str, str]] = []
    for name, cmd in probes:
        r_code, r_out = run_cmd_capture(cmd, timeout=3)
        first_line = r_out.splitlines()[0][:110] if r_out else ""
        if r_code == 0 and first_line and "Windows Store" not in first_line:
            runtimes.append({"tool": name, "status": "可用", "version": first_line})
        else:
            runtimes.append({"tool": name, "status": "未就绪/未在PATH", "version": "-"})
    hw["runtimes"] = runtimes
    return hw


# ---------------- 板块二：本机软件武器库与 Skills / MCP ----------------
SOFTWARE_CATEGORIES = [
    ("AI 与 Agent 生产力工具组", [
        "antigravity", "workbuddy", "deepseek", "codex", "openclaw", "memorysql", "qoder", "codebuddy",
        "trae", "cursor", "claude", "chatgpt", "gemini", "ollama", "lm studio", "comfyui", "cherry",
        "voice-studio", "dsh", "silero", "whisper", "tts", "anythingllm", "coze", "扣子", "元宝", "豆包",
    ]),
    ("音视频、设计与视觉创作组", [
        "jianying", "capcut", "剪映", "premiere", "after effects", "davinci", "ffmpeg", "obs",
        "audacity", "photoshop", "illustrator", "figma", "canva", "screen", "loom", "bandicam",
        "potplayer", "vlc", "kugou", "netease", "remotion", "blender", "gimp", "snipaste", "pixpin",
    ]),
    ("浏览器、账号与网络工具组", [
        "chrome", "edge", "firefox", "brave", "adspower", "browser", "bitbrowser", "ziniao",
        "紫鸟", "比特", "clash", "v2ray", "nekoray", "mihomo", "proxifier", "shadowsocks", "tailscale",
        "cloudflare", "postman", "wireshark", "fiddler",
    ]),
    ("办公、笔记与即时通信组", [
        "wechat", "weixin", "微信", "feishu", "lark", "飞书", "dingtalk", "钉钉", "qq", "telegram",
        "wps", "office", "microsoft 365", "word", "excel", "notion", "obsidian", "typora", "xmind",
        "youdao", "有道", "evernote", "tencent docs", "腾讯文档", "baidu", "百度网盘", "quark", "夸克",
    ]),
    ("开发、数据库与系统底层工具组", [
        "visual studio", "vs code", "pycharm", "intellij", "python", "node", "git", "uv", "docker",
        "vmware", "virtualbox", "leidian", "ldplayer", "雷电", "adb", "android", "sqlite", "dbeaver",
        "navicat", "redis", "7-zip", "winrar", "everything", "bandizip", "listary", "powertoys",
    ]),
]


def categorize_software(name: str) -> str:
    low = name.lower()
    for cat, kws in SOFTWARE_CATEGORIES:
        if any(k in low for k in kws):
            return cat
    return "其他系统与通用软件"


def collect_software_and_skills(disks: list[dict[str, Any]]) -> dict[str, Any]:
    installed_map: dict[str, dict[str, str]] = {}

    reg_targets = (
        [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        if winreg is not None
        else []
    )
    for hive, subkey in reg_targets:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        sk_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, sk_name) as item:
                            dname, _ = winreg.QueryValueEx(item, "DisplayName")
                            dname = sanitize_text(str(dname).strip())
                            if not dname or dname.startswith("KB") or "Update for" in dname:
                                continue
                            try:
                                ver, _ = winreg.QueryValueEx(item, "DisplayVersion")
                                ver = sanitize_text(str(ver).strip())
                            except OSError:
                                ver = ""
                            try:
                                pub, _ = winreg.QueryValueEx(item, "Publisher")
                                pub = sanitize_text(str(pub).strip())
                            except OSError:
                                pub = ""
                            try:
                                loc, _ = winreg.QueryValueEx(item, "InstallLocation")
                                loc = sanitize_text(str(loc).strip())
                            except OSError:
                                loc = ""
                            key_id = dname.lower()
                            if key_id not in installed_map:
                                installed_map[key_id] = {
                                    "name": dname,
                                    "version": ver,
                                    "publisher": pub,
                                    "location": loc,
                                    "source": "Registry",
                                    "category": categorize_software(dname),
                                }
                    except OSError:
                        continue
        except OSError:
            continue

    # 补充扫描桌面、开始菜单快捷方式及各数据盘绿色软件目录（动态盘符发现，零硬编码）
    sys_drive = Path(os.environ.get("SystemDrive", "C:") + "\\")
    extra_dirs: list[tuple[Path, str, bool]] = [
        (Path.home() / "Desktop", "Desktop Shortcut", False),
        (sys_drive / "Users" / "Public" / "Desktop", "Public Desktop", False),
        (Path.home() / "AppData" / "Roaming" / "Microsoft" / "Windows" / "Start Menu" / "Programs", "StartMenu", False),
        (Path(os.environ.get("ProgramData", str(sys_drive / "ProgramData"))) / "Microsoft" / "Windows" / "Start Menu" / "Programs", "StartMenu", False),
    ]
    for d in disks:
        drv = str(d.get("drive") or "")
        if not drv or drv.upper() == sys_drive.drive.upper():
            continue
        for sub in ("Tools", "Program File", "Portable", "Apps"):
            cand = Path(drv + "\\") / sub
            if cand.exists() and cand.is_dir():
                extra_dirs.append((cand, str(cand), True))

    for base, src, is_portable_dir in extra_dirs:
        if not base.exists():
            continue
        try:
            if is_portable_dir:
                items = list(base.iterdir())
                for it in items:
                    nm = sanitize_text(it.name)
                    if it.is_file() and it.suffix.lower() not in (".exe", ".bat", ".msi", ".zip"):
                        continue
                    key_id = nm.lower()
                    if key_id not in installed_map:
                        installed_map[key_id] = {
                            "name": nm,
                            "version": "",
                            "publisher": "",
                            "location": sanitize_text(str(it)),
                            "source": src,
                            "category": categorize_software(nm),
                        }
            else:
                # 仅扫 1~2 层常见目录（避免深遍历大量文件卡住）
                if src == "StartMenu":
                    for it in base.rglob("*.lnk"):
                        nm = sanitize_text(it.stem)
                        if not nm or "uninstall" in nm.lower() or "卸载" in nm:
                            continue
                        key_id = nm.lower()
                        if key_id not in installed_map:
                            installed_map[key_id] = {
                                "name": nm,
                                "version": "",
                                "publisher": "",
                                "location": sanitize_text(str(it)),
                                "source": src,
                                "category": categorize_software(nm),
                            }
                else:
                    for it in base.glob("*.lnk"):
                        nm = sanitize_text(it.stem)
                        if not nm or "uninstall" in nm.lower() or "卸载" in nm:
                            continue
                        key_id = nm.lower()
                        if key_id not in installed_map:
                            installed_map[key_id] = {
                                "name": nm,
                                "version": "",
                                "publisher": "",
                                "location": sanitize_text(str(it)),
                                "source": src,
                                "category": categorize_software(nm),
                            }
        except OSError:
            continue

    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for info in sorted(installed_map.values(), key=lambda x: x["name"].lower()):
        grouped[info["category"]].append(info)

    # 全平台 AI Skills & Plugins & MCP 盘点
    home = Path.home()
    skill_roots = [
        ("WorkBuddy (.workbuddy/skills)", home / ".workbuddy" / "skills"),
        ("Shared Agents (.agents/skills)", home / ".agents" / "skills"),
        ("Antigravity Builtin Skills", home / ".gemini" / "antigravity" / "builtin" / "skills"),
        ("Codex (.codex/skills)", home / ".codex" / "skills"),
        ("OpenClaw (.openclaw/skills)", home / ".openclaw" / "skills"),
    ]
    skills_by_platform: dict[str, list[str]] = {}
    unique_skills: dict[str, list[str]] = defaultdict(list)

    for label, sdir in skill_roots:
        names: list[str] = []
        if sdir.exists():
            try:
                for sub in sorted(sdir.iterdir()):
                    if sub.is_dir() and not sub.name.startswith("."):
                        sn = sanitize_text(sub.name)
                        names.append(sn)
                        unique_skills[sn.lower()].append(label.split(" ")[0])
            except OSError:
                pass
        skills_by_platform[label] = names

    # Antigravity plugins
    plugins_dir = home / ".gemini" / "config" / "plugins"
    plugins_list: list[dict[str, Any]] = []
    if plugins_dir.exists():
        for psub in sorted(plugins_dir.iterdir()):
            if psub.is_dir():
                pskills = []
                if (psub / "skills").exists():
                    pskills = [d.name for d in (psub / "skills").iterdir() if d.is_dir()]
                plugins_list.append({"name": psub.name, "skills": pskills})

    # MCP servers (仅取名称与非敏感启用状态，绝不读 env 值)
    mcp_path = home / ".gemini" / "config" / "mcp_config.json"
    mcp_servers: list[dict[str, Any]] = []
    if mcp_path.exists():
        try:
            mdata = json.loads(mcp_path.read_text(encoding="utf-8", errors="replace"))
            servers = mdata.get("mcpServers") or {}
            for sname, cfg in servers.items():
                mcp_servers.append(
                    {
                        "name": sname,
                        "disabled": bool(cfg.get("disabled", False)),
                        "transport": "http/sse" if (cfg.get("serverUrl") or cfg.get("url")) else "stdio",
                        "command": sanitize_text(str(cfg.get("command") or cfg.get("serverUrl") or cfg.get("url") or "")),
                    }
                )
        except Exception:
            pass

    return {
        "software_total": len(installed_map),
        "software_by_category": dict(grouped),
        "skills_by_platform": skills_by_platform,
        "unique_skill_count": len(unique_skills),
        "unique_skills_map": {k: sorted(set(v)) for k, v in sorted(unique_skills.items())},
        "antigravity_plugins": plugins_list,
        "mcp_servers": mcp_servers,
    }


# ---------------- 板块三：全盘项目、遗漏资产与微信明文仓 ----------------
SKIP_TOP_DIRS = {
    "windows", "$recycle.bin", "system volume information", "programdata",
    "recovery", "msocache", "perflogs", "config.msi", "intel", "amd",
    "node_modules", ".git", "__pycache__", ".venv", "venv", "cache",
}


def shallow_dir_stat(path: Path, max_files: int = 1800) -> dict[str, Any]:
    files = 0
    total_b = 0
    latest_m = 0.0
    truncated = False
    for root, dirs, fnames in os.walk(path):
        dirs[:] = [
            d for d in dirs
            if d.lower() not in (
                "node_modules", ".git", "__pycache__", ".venv", "venv",
                "cache", "code cache", "gpucache", ".next", "dist", "build", "target",
            )
        ]
        for fn in fnames:
            fp = os.path.join(root, fn)
            try:
                st = os.stat(fp)
                files += 1
                total_b += st.st_size
                if st.st_mtime > latest_m:
                    latest_m = st.st_mtime
            except OSError:
                continue
            if files >= max_files:
                truncated = True
                break
        if truncated:
            break
    mtime_str = dt.datetime.fromtimestamp(latest_m).strftime("%Y-%m-%d") if latest_m else "-"
    return {
        "path": sanitize_text(str(path)),
        "name": sanitize_text(path.name or str(path)),
        "files": files,
        "truncated": truncated,
        "size_mb": round(total_b / (1024 * 1024), 1),
        "latest": mtime_str,
    }


def _discover_data_drive_workspaces(disks: list[dict[str, Any]], max_dirs: int = 10) -> list[Path]:
    """动态发现非系统盘顶层用户工作目录（零固定盘符、零个人文件夹名硬编码）。"""
    sys_drv = os.environ.get("SystemDrive", "C:").upper()
    skip_names = SKIP_TOP_DIRS | {
        "program files", "program files (x86)", "program file", "tools", "users",
        "wechat files", "xwechat_files", "downloads", "baidunetdiskdownload",
        "baidunetdisktmp", "360downloads", "sandbox", "models", "echotrace",
        "leidian", "mumu", "bluestacks", "npm-cache", ".pnpm-store",
        "playwright-browsers", "temp", "tmp", "backup", "backups",
    }
    found: list[tuple[float, Path]] = []
    for d in disks:
        drv = str(d.get("drive") or "")
        if not drv or drv.upper() == sys_drv:
            continue
        root = Path(drv + "\\")
        if not root.exists():
            continue
        try:
            for item in root.iterdir():
                if not item.is_dir():
                    continue
                low = item.name.lower()
                if low in skip_names or low.startswith(("$", ".", "_")):
                    continue
                if item.resolve() == REPO_ROOT.resolve():
                    continue
                try:
                    mtime = item.stat().st_mtime
                except OSError:
                    mtime = 0.0
                found.append((mtime, item))
        except OSError:
            continue
    found.sort(key=lambda x: -x[0])
    return [p for _, p in found[:max_dirs]]


def collect_drives_and_wechat_assets(disks: list[dict[str, Any]], extra_focus_dirs: list[Path] | None = None) -> dict[str, Any]:
    home = Path.home()
    sys_drv = os.environ.get("SystemDrive", "C:")
    drive_roots = [Path(d["drive"] + "\\") for d in disks if d.get("drive")]
    if not drive_roots:
        drive_roots = [Path(sys_drv + "\\")]

    root_inventory: dict[str, list[dict[str, Any]]] = {}
    for drv in drive_roots:
        entries: list[dict[str, Any]] = []
        if not drv.exists():
            continue
        try:
            for item in sorted(drv.iterdir(), key=lambda x: x.name.lower()):
                if item.name.lower() in SKIP_TOP_DIRS or item.name.startswith("$"):
                    continue
                if item.is_dir():
                    if item.name.lower() in ("program files", "program files (x86)", "users"):
                        entries.append({"path": sanitize_text(str(item)), "name": item.name, "files": -1, "size_mb": -1, "latest": "-", "note": "系统/用户根目录(另行细扫)"})
                    else:
                        entries.append(shallow_dir_stat(item, max_files=1800))
                else:
                    try:
                        st = item.stat()
                        entries.append({
                            "path": sanitize_text(str(item)),
                            "name": sanitize_text(item.name),
                            "files": 1,
                            "truncated": False,
                            "size_mb": round(st.st_size / (1024 * 1024), 2),
                            "latest": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d"),
                        })
                    except OSError:
                        pass
        except OSError:
            pass
        root_inventory[str(drv)] = entries

    # 重点关注目录（标准用户目录 + 动态发现的数据盘活跃目录 + 可选 CLI 参数）
    focus_roots: list[tuple[str, Path]] = [
        ("Desktop", home / "Desktop"),
        ("Downloads", home / "Downloads"),
        ("Documents", home / "Documents"),
        ("WorkBuddy Workspace", home / "WorkBuddy"),
    ]
    seen_focus: set[str] = {str(p.resolve()).lower() for _, p in focus_roots if p.exists()}
    for dyn_dir in _discover_data_drive_workspaces(disks, max_dirs=8) + list(extra_focus_dirs or []):
        if dyn_dir.exists():
            key = str(dyn_dir.resolve()).lower()
            if key not in seen_focus:
                seen_focus.add(key)
                focus_roots.append((sanitize_text(str(dyn_dir)), dyn_dir))
    focus_stats: dict[str, list[dict[str, Any]]] = {}
    big_archives_and_docs: list[dict[str, Any]] = []

    for label, fdir in focus_roots:
        if not fdir.exists():
            continue
        items_list: list[dict[str, Any]] = []
        try:
            for it in sorted(fdir.iterdir(), key=lambda x: x.name.lower()):
                if it.name.lower() in ("wechat files", "xwechat_files", "node_modules", ".git"):
                    continue
                if it.is_dir():
                    stat = shallow_dir_stat(it, max_files=1800)
                    items_list.append(stat)
                else:
                    try:
                        st = it.stat()
                        mb = round(st.st_size / (1024 * 1024), 2)
                        mdate = dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d")
                        entry = {
                            "path": sanitize_text(str(it)),
                            "name": sanitize_text(it.name),
                            "files": 1,
                            "truncated": False,
                            "size_mb": mb,
                            "latest": mdate,
                        }
                        items_list.append(entry)
                        if it.suffix.lower() in (".zip", ".7z", ".rar", ".tar", ".gz", ".pdf", ".docx", ".xlsx", ".pptx", ".md", ".html") and (mb >= 1.0 or label in ("Desktop", "Downloads")):
                            big_archives_and_docs.append({"area": label, **entry})
                    except OSError:
                        pass
        except OSError:
            pass
        focus_stats[label] = items_list

    # 在 Downloads / Desktop / Documents 深两层捞大压缩包 & 未归档导出包
    for label, bdir in [("Desktop", home / "Desktop"), ("Downloads", home / "Downloads"), ("Documents", home / "Documents")]:
        if not bdir.exists():
            continue
        for root, dirs, fnames in os.walk(bdir):
            rel_depth = len(Path(root).relative_to(bdir).parts)
            dirs[:] = [d for d in dirs if d.lower() not in ("wechat files", "xwechat_files", "node_modules", ".git")] if rel_depth < 2 else []
            if rel_depth == 0:
                continue  # 顶层上面已收
            for fn in fnames:
                fp = Path(root) / fn
                if fp.suffix.lower() in (".zip", ".7z", ".rar", ".db", ".sqlite", ".csv", ".xlsx", ".pdf", ".docx"):
                    try:
                        st = fp.stat()
                        mb = round(st.st_size / (1024 * 1024), 2)
                        if mb >= 1.5 or any(k in fn.lower() for k in ("takeout", "deepseek", "export", "backup", "archive", "导出", "备份", "归档")):
                            big_archives_and_docs.append({
                                "area": label,
                                "path": sanitize_text(str(fp)),
                                "name": sanitize_text(fn),
                                "size_mb": mb,
                                "latest": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d"),
                            })
                    except OSError:
                        pass

    # 微信本地明文文件仓盘点（严禁读取 .db 或任何密钥文件；按所有逻辑盘动态探测）
    wechat_candidates = [
        home / "Documents" / "WeChat Files",
        home / "xwechat_files",
    ]
    for drv in drive_roots:
        wechat_candidates.append(drv / "WeChat Files")
        wechat_candidates.append(drv / "xwechat_files")
    wechat_roots: list[Path] = []
    seen_wx_r: set[str] = set()
    for p in wechat_candidates:
        if p.exists():
            rk = str(p.resolve()).lower()
            if rk not in seen_wx_r:
                seen_wx_r.add(rk)
                wechat_roots.append(p)
    doc_exts = {".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".pdf", ".txt", ".md", ".csv", ".html", ".htm", ".zip", ".rar", ".7z"}
    video_exts = {".mp4", ".mov", ".avi", ".mkv", ".wmv", ".flv"}
    audio_exts = {".mp3", ".wav", ".m4a", ".aac", ".amr"}
    image_exts = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}

    wx_summary: dict[str, Any] = {
        "roots": [sanitize_text(str(p)) for p in wechat_roots],
        "counts_by_type": {"文档/表格/压缩包": 0, "视频": 0, "音频": 0, "图片": 0},
        "size_mb_by_type": {"文档/表格/压缩包": 0.0, "视频": 0.0, "音频": 0.0, "图片": 0.0},
        "by_ext": Counter(),
        "recent_valuable_files": [],
    }
    valuable_candidates: list[tuple[float, dict[str, Any]]] = []

    for wroot in wechat_roots:
        wx_visited = 0
        for root, dirs, fnames in os.walk(wroot):
            low_root = root.lower()
            # 显式跳过加密数据库/密钥/缓存/缩略图目录
            dirs[:] = [d for d in dirs if d.lower() not in ("db", "dbstorage", "cache", "temp", "log", "logs", "web", "applet", "backup", "thumb", "image", "avatar", "headimg")]
            if any(seg in low_root for seg in ("\\db\\", "\\dbstorage\\", "\\cache\\", "\\image\\", "\\thumb\\")):
                continue
            for fn in fnames:
                wx_visited += 1
                if wx_visited > 25000:
                    break
                ext = Path(fn).suffix.lower()
                if ext in (".db", ".db-wal", ".db-shm", ".sqlite", ".key", ".dat", ".ini", ".cfg", ".log"):
                    continue
                fp = Path(root) / fn
                try:
                    st = fp.stat()
                except OSError:
                    continue
                mb = st.st_size / (1024 * 1024)
                if ext in doc_exts:
                    bucket = "文档/表格/压缩包"
                elif ext in video_exts:
                    bucket = "视频"
                elif ext in audio_exts:
                    bucket = "音频"
                elif ext in image_exts:
                    bucket = "图片"
                else:
                    continue

                wx_summary["counts_by_type"][bucket] += 1
                wx_summary["size_mb_by_type"][bucket] += mb
                wx_summary["by_ext"][ext] += 1

                if len(wx_summary["recent_valuable_files"]) < 200 and bucket in ("文档/表格/压缩包", "视频", "音频") and st.st_size >= 4096:
                    # 忽略纯 md5/32位随机命名小文件优先保留有中文或语义名称的文件
                    has_readable = any(ord(c) > 127 for c in fn) or len(Path(fn).stem) < 28
                    score = st.st_mtime + (10_000_000 if has_readable else 0) + (2_000_000 if bucket == "文档/表格/压缩包" else 0)
                    valuable_candidates.append((
                        score,
                        {
                            "type": bucket,
                            "ext": ext,
                            "name": sanitize_text(fn),
                            "path": sanitize_text(str(fp)),
                            "size_mb": round(mb, 2),
                            "date": dt.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d"),
                        },
                    ))
            if wx_visited > 25000:
                break

    wx_summary["size_mb_by_type"] = {k: round(v, 1) for k, v in wx_summary["size_mb_by_type"].items()}
    wx_summary["by_ext"] = dict(wx_summary["by_ext"].most_common(18))
    valuable_candidates.sort(key=lambda x: -x[0])
    seen_wx_names: set[str] = set()
    for _, item in valuable_candidates:
        if item["name"] in seen_wx_names:
            continue
        seen_wx_names.add(item["name"])
        wx_summary["recent_valuable_files"].append(item)
        if len(wx_summary["recent_valuable_files"]) >= 45:
            break

    # 去重 big_archives_and_docs
    dedup_big: list[dict[str, Any]] = []
    seen_p: set[str] = set()
    for b in sorted(big_archives_and_docs, key=lambda x: (-float(x.get("size_mb", 0)), x.get("name", ""))):
        if b["path"] not in seen_p:
            seen_p.add(b["path"])
            dedup_big.append(b)

    return {
        "root_inventory": root_inventory,
        "focus_stats": focus_stats,
        "notable_archives_and_docs": dedup_big[:50],
        "wechat_plaintext_assets": wx_summary,
    }


# ---------------- 板块五：暴露凭证与明文密码安全排雷 ----------------
PLACEHOLDER_HINTS = (
    "redacted", "your_", "your-", "<your", "placeholder", "example", "changeme",
    "replace_me", "xxxx", "****", "none", "null", "true", "false", "process.env",
    "os.environ", "os.getenv", "getenv(", "environ.get", "${", "{{", "test_key", "demo",
)

AUDIT_TEXT_EXTS = {
    ".env", ".ini", ".cfg", ".conf", ".toml", ".yaml", ".yml", ".json",
    ".py", ".js", ".ts", ".mjs", ".cjs", ".ps1", ".bat", ".sh", ".md", ".txt",
}

HIGH_TOKEN_RES = [
    ("OpenAI/DeepSeek/通用 sk- API Key", re.compile(r"(?<![A-Za-z0-9])(sk-[A-Za-z0-9_-]{18,})")),
    ("GitHub PAT Token (ghp_)", re.compile(r"(?<![A-Za-z0-9])(ghp_[A-Za-z0-9]{20,})")),
    ("Google/Gemini API Key (AIza)", re.compile(r"(?<![A-Za-z0-9])(AIza[0-9A-Za-z_-]{20,})")),
    ("Slack Token (xox)", re.compile(r"(?<![A-Za-z0-9])(xox[baprs]-[A-Za-z0-9-]{12,})")),
    ("Webhook URL (含推送令牌)", re.compile(r"(https?://(?:open\.feishu\.cn|oapi\.dingtalk\.com|qyapi\.weixin\.qq\.com|sctapi\.ftqq\.com|api\.day\.app)/[^\s\"'<>]{16,})", re.I)),
]

KV_SECRET_RE = re.compile(
    r"""(?i)^\s*(?:export\s+)?(["']?(?:[A-Z0-9_]*?(?:API_KEY|APIKEY|APP_SECRET|APPSECRET|SECRET_KEY|ACCESS_KEY|PASSWORD|PASSWD|WEBHOOK_SECRET|AUTH_TOKEN|BOT_TOKEN|PRIVATE_KEY|SERVICE_ROLE_KEY|DEEPSEEK_API_KEY|GEMINI_API_KEY))[A-Z0-9_]*["']?)\s*[:=]\s*["']?([^"'\s#,;\n\r]{8,})["']?"""
)


def is_placeholder_secret(val: str) -> bool:
    low = val.lower()
    if any(h in low for h in PLACEHOLDER_HINTS):
        return True
    if val.startswith(("http://localhost", "http://127.0.0.1")):
        return True
    if len(set(val)) <= 2:
        return True
    return False


def is_code_expression_false_positive(raw_line: str, val: str) -> bool:
    # 排除函数调用、类型标注、正则、环境变量读取及中文 UI 文案
    if any(ord(c) > 127 for c in val):
        return True
    if "(" in val or ")" in val or "[" in val or "]" in val:
        return True
    if val.startswith(("re.", "os.", "sys.", "self.", "cls.", "Optional", "Union", "Callable", "str", "int", "bool")):
        return True
    if re.fullmatch(r"[a-z_]+\.[a-z_]+", val):
        return True
    # 若行内 RHS 未加引号且不像秘钥 token（例如 snake_case 变量名）
    if re.fullmatch(r"[a-z][a-z0-9_]{7,}", val):
        return True
    return False


def collect_security_exposures(disks: list[dict[str, Any]], extra_scan_roots: list[Path] | None = None) -> dict[str, Any]:
    home = Path.home()
    scan_roots: list[Path] = [
        REPO_ROOT,
        home / "WorkBuddy",
        home / "Desktop",
        home / "Documents",
    ]
    seen_sr = {str(p.resolve()).lower() for p in scan_roots if p.exists()}
    for dyn_dir in _discover_data_drive_workspaces(disks, max_dirs=8) + list(extra_scan_roots or []):
        if dyn_dir.exists():
            k = str(dyn_dir.resolve()).lower()
            if k not in seen_sr:
                seen_sr.add(k)
                scan_roots.append(dyn_dir)
    # 外加几个精确单文件/浅层 AI 配置，避免扫整棵运行时目录
    extra_config_files = [
        home / ".codex" / "auth.json",
        home / ".codex" / "config.toml",
        home / ".openclaw" / "openclaw.json",
        home / ".workbuddy" / "mcp.json",
        home / ".gemini" / "config" / "mcp_config.json",
    ]
    skip_dirs = {
        "node_modules", ".git", "__pycache__", ".venv", "venv", "dist", "build",
        ".next", "target", "cache", "code cache", "gpucache", "inbox", "pc_audit",
        "vault", "output", "wechat files", "xwechat_files", "blobs", "_work",
        "dependencies", "site-packages", "primary-runtime", "runtime", "echotrace",
        "playwright-browsers", "file-history", "traces", "plugins", "packages",
        ".tmp", "logs", "log", "resources", "binaries", "vendor",
    }

    findings: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, int, str]] = set()
    files_scanned = 0

    def _scan_one_file(fp: Path, is_env_file: bool) -> None:
        nonlocal files_scanned
        try:
            st = fp.stat()
        except OSError:
            return
        if st.st_size > 800_000 or st.st_size == 0:
            return
        files_scanned += 1
        try:
            text = fp.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return
        disp_path = sanitize_text(str(fp))
        for ln_no, line in enumerate(text.splitlines(), start=1):
            if len(line) > 800:
                continue
            for r_label, pat in HIGH_TOKEN_RES:
                for m in pat.finditer(line):
                    raw_val = m.group(1)
                    if is_placeholder_secret(raw_val):
                        continue
                    sig = (disp_path, ln_no, r_label)
                    if sig in seen_keys:
                        continue
                    seen_keys.add(sig)
                    findings.append({
                        "severity": "高危" if "sk-" in r_label or "ghp" in r_label or "AIza" in r_label else "中危",
                        "kind": r_label,
                        "file": disp_path,
                        "line": ln_no,
                        "masked": mask_secret(raw_val),
                        "in_env_file": is_env_file,
                    })
            m_kv = KV_SECRET_RE.match(line)
            if m_kv:
                k_name = m_kv.group(1).strip("\"'")
                v_raw = m_kv.group(2).strip("\"'")
                if is_placeholder_secret(v_raw) or is_code_expression_false_positive(line, v_raw):
                    continue
                if v_raw.startswith(("http://", "https://")) and "secret" not in k_name.lower() and "token" not in k_name.lower():
                    continue
                if re.fullmatch(r"[A-Za-z_]+", v_raw) and len(v_raw) < 16:
                    continue
                sig = (disp_path, ln_no, f"赋值({k_name})")
                if sig in seen_keys:
                    continue
                seen_keys.add(sig)
                sev = "高危" if any(x in k_name.lower() for x in ("api_key", "apikey", "secret", "token", "private")) else "中危"
                findings.append({
                    "severity": sev,
                    "kind": f"明文配置 ({k_name})",
                    "file": disp_path,
                    "line": ln_no,
                    "masked": mask_secret(v_raw),
                    "in_env_file": is_env_file,
                })

    for efp in extra_config_files:
        if efp.exists() and efp.is_file():
            _scan_one_file(efp, False)

    for sroot in scan_roots:
        if not sroot.exists():
            continue
        per_root_files = 0
        for root, dirs, fnames in os.walk(sroot):
            rel_depth = len(Path(root).relative_to(sroot).parts)
            dirs[:] = (
                [d for d in dirs if d.lower() not in skip_dirs and (not d.lower().startswith(".") or d.lower() == ".env")]
                if rel_depth < 5 else []
            )
            low_root = root.lower()
            if "knowledge\\graph" in low_root or "voice-studio\\app\\resources" in low_root:
                continue
            for fn in fnames:
                fp = Path(root) / fn
                low_fn = fn.lower()
                is_env_file = low_fn == ".env" or low_fn.startswith(".env.")
                if low_fn.endswith(".env.example") or low_fn.endswith(".min.js") or low_fn.endswith(".min.css"):
                    continue
                if not is_env_file and fp.suffix.lower() not in AUDIT_TEXT_EXTS:
                    continue
                if low_fn in ("full_pc_audit.py", "build_cognition_graph.py", "ingest_raw_sources.py", "export_to_contracts.py", "sync_to_obsidian_vault.py", "refresh_all.py", "notify.py"):
                    continue
                _scan_one_file(fp, is_env_file)
                per_root_files += 1
                if per_root_files > 2500:
                    break
            if per_root_files > 2500:
                break

    # 按文件聚合同文件多条命中，并区分「.env 规范内文件 vs 散落源码/文档高危暴露」
    high_non_env = [f for f in findings if f["severity"] == "高危" and not f["in_env_file"]]
    env_files = sorted({f["file"] for f in findings if f["in_env_file"]})
    other_findings = [f for f in findings if not (f["severity"] == "高危" and not f["in_env_file"]) and not f["in_env_file"]]

    return {
        "files_scanned": files_scanned,
        "total_hits": len(findings),
        "high_non_env_count": len(high_non_env),
        "env_file_count": len(env_files),
        "other_non_env_count": len(other_findings),
        "high_non_env": high_non_env[:120],
        "env_files": env_files[:60],
        "other_non_env": other_findings[:80],
    }


# ---------------- Markdown 报告生成 ----------------
def write_reports(payload: dict[str, Any], audit_dir: Path, json_only: bool = False) -> None:
    audit_dir.mkdir(parents=True, exist_ok=True)
    now_str = payload["generated_at"]

    # 1. Raw JSON (严格脱敏)
    (audit_dir / "pc_audit_raw.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    if json_only:
        return

    hw = payload["hardware"]
    sw = payload["software_and_skills"]
    dr = payload["drives_and_wechat"]
    sec = payload["security"]

    # 2. 01_PC_HARDWARE_AND_ARSENAL.md
    md1 = [
        "# 01 · 本机硬件算力与软件资产总账",
        "",
        f"> 普查时间：{now_str} ｜ 扫描原则：**100% 只读、零改原件、路径统一 `%USERPROFILE%`**",
        "",
        "## 一、硬件底牌与底层运行环境（摸清“发动机”）",
        f"- **操作系统**：{hw.get('os', '-')}",
        f"- **设备型号**：{hw.get('machine', '-')}",
        f"- **内存总量**：**{hw.get('ram_gb', 0)} GB**",
        "",
        "### CPU & GPU 算力",
    ]
    for c in hw.get("cpus", []):
        md1.append(f"- **CPU**：{c['name']}（{c['cores']} 核 / {c['threads']} 线程，最高 {c['mhz']} MHz）")
    for g in hw.get("gpus", []):
        md1.append(f"- **GPU**：{g['name']}（显存标注 {g['vram_gb']} GB，驱动 {g['driver']}）")

    md1.extend(["", "### 磁盘分区与余量", "| 盘符 | 卷标 | 总容量 (GB) | 可用空间 (GB) | 已用比例 |", "|---|---|---:|---:|---:|"])
    for d in hw.get("disks", []):
        md1.append(f"| `{d['drive']}` | {d['label'] or '-'} | {d['total_gb']} | **{d['free_gb']}** | {d['used_pct']}% |")

    md1.extend(["", "### 命令行与底层运行时探针", "| 工具 | 状态 | 版本 / 说明 |", "|---|---|---|"])
    for rt in hw.get("runtimes", []):
        md1.append(f"| {rt['tool']} | {rt['status']} | `{rt['version']}` |")

    md1.extend(["", f"## 二、本机已装软件武器库（共去重收录 **{sw['software_total']}** 项）"])
    for cat, items in sw["software_by_category"].items():
        if cat == "其他系统与通用软件":
            continue
        md1.append(f"\n### {cat}（{len(items)} 项）")
        md1.append("| 软件 / 工具名 | 版本 | 来源 / 位置 |")
        md1.append("|---|---|---|")
        for it in items[:60]:
            loc_disp = it["location"] or it["source"]
            md1.append(f"| {it['name']} | {it['version'] or '-'} | `{loc_disp}` |")

    other_sw = sw["software_by_category"].get("其他系统与通用软件", [])
    if other_sw:
        md1.append(f"\n### 其他系统与通用软件（共 {len(other_sw)} 项，节选代表清单）")
        md1.append("`" + "` · `".join(x["name"] for x in other_sw[:45]) + "`")

    md1.extend([
        "",
        f"## 三、全平台 AI Skills、插件与 MCP 总账（去重后共 **{sw['unique_skill_count']}** 个独立技能）",
        "### 各工具技能分布",
    ])
    for plat, slist in sw["skills_by_platform"].items():
        md1.append(f"- **{plat}**：{len(slist)} 个")
        if slist:
            md1.append("  `" + "` · `".join(slist[:50]) + ("`" if len(slist) <= 50 else "` ..."))

    if sw["antigravity_plugins"]:
        md1.append("\n### Antigravity 已装 Plugins")
        for pl in sw["antigravity_plugins"]:
            md1.append(f"- **{pl['name']}**：技能 {', '.join(pl['skills']) or '无'}")

    if sw["mcp_servers"]:
        md1.extend(["\n### Antigravity 已配置 MCP Servers（仅展示名称与通信方式）", "| MCP 名称 | 状态 | 传输方式 |", "|---|---|---|"])
        for m in sw["mcp_servers"]:
            st_lbl = "已禁用" if m["disabled"] else "已启用"
            md1.append(f"| `{m['name']}` | {st_lbl} | `{m['transport']}` |")

    (audit_dir / "01_PC_HARDWARE_AND_ARSENAL.md").write_text("\n".join(md1), encoding="utf-8")

    # 3. 02_CROSS_DRIVE_PROJECTS_AND_WECHAT_ASSETS.md
    md2 = [
        "# 02 · 全盘项目、遗漏宝藏与微信本地明文文件仓盘点",
        "",
        f"> 普查时间：{now_str} ｜ 严守边界：**外部全盘只读；微信仅统计本地明文文件资产，绝不触碰或解密任何 `.db` 数据库/密钥**。",
        "",
        "## 一、全盘根目录扫描总览",
    ]
    for drv, entries in dr["root_inventory"].items():
        md2.append(f"\n### 磁盘 `{drv}`")
        md2.append("| 目录 / 文件 | 文件数 | 体积 (MB) | 最近修改 | 备注 |")
        md2.append("|---|---:|---:|---|---|")
        for e in entries[:45]:
            fc = f"{e['files']}{'+' if e.get('truncated') else ''}" if e["files"] >= 0 else "-"
            sb = str(e["size_mb"]) if e["size_mb"] >= 0 else "-"
            md2.append(f"| `{e['name']}` | {fc} | {sb} | {e['latest']} | {e.get('note', '')} |")

    md2.extend(["", "## 二、重点业务与个人目录深度盘点"])
    for area, items in dr["focus_stats"].items():
        md2.append(f"\n### {area}（{len(items)} 项）")
        md2.append("| 名称 | 文件数 | 体积 (MB) | 最近修改 |")
        md2.append("|---|---:|---:|---|")
        for it in sorted(items, key=lambda x: -x["size_mb"])[:35]:
            fc = f"{it['files']}{'+' if it.get('truncated') else ''}"
            md2.append(f"| `{it['name']}` | {fc} | {it['size_mb']} | {it['latest']} |")

    md2.extend(["", "## 三、桌面 / 下载 / 文档区揪出的大压缩包与重要文档样本（防遗漏宝藏）", "| 来源区 | 文件名 | 体积 (MB) | 日期 | 路径 |", "|---|---|---:|---|---|"])
    for b in dr["notable_archives_and_docs"][:40]:
        md2.append(f"| {b['area']} | {b['name']} | {b['size_mb']} | {b['latest']} | `{b['path']}` |")

    wx = dr["wechat_plaintext_assets"]
    md2.extend([
        "",
        "## 四、微信本地明文文件仓盘点（合规只读 · 零触碰加密库）",
        f"- **已探测微信存储根目录**：{', '.join(f'`{r}`' for r in wx['roots']) or '未在标准路径发现'}",
        "",
        "| 文件类别 | 文件数量 | 占用体积 (MB) |",
        "|---|---:|---:|",
    ])
    for k, cnt in wx["counts_by_type"].items():
        md2.append(f"| {k} | {cnt} | {wx['size_mb_by_type'].get(k, 0.0)} |")
    if wx["by_ext"]:
        md2.append("\n- **扩展名分布 TOP**：" + " · ".join(f"`{e}` ({c})" for e, c in wx["by_ext"].items()))

    if wx["recent_valuable_files"]:
        md2.extend(["", "### 微信本地高价值明文文档 / 视频资产样本（前 40 项，已路径脱敏）", "| 类型 | 文件名 | 体积 (MB) | 日期 | 路径 |", "|---|---|---:|---|---|"])
        for wf in wx["recent_valuable_files"][:40]:
            md2.append(f"| {wf['type']} | {wf['name']} | {wf['size_mb']} | {wf['date']} | `{wf['path']}` |")

    (audit_dir / "02_CROSS_DRIVE_PROJECTS_AND_WECHAT_ASSETS.md").write_text("\n".join(md2), encoding="utf-8")

    # 4. 03_SECURITY_EXPOSURE_AUDIT.md
    md3 = [
        "# 03 · 本机暴露凭证与密码安全排雷清单（严格脱敏版）",
        "",
        f"> 普查时间：{now_str} ｜ 本次共只读扫描核心目录文本/配置脚本 **{sec['files_scanned']}** 份。",
        "> ⚠️ **安全铁律**：本报告仅记录风险文件定位与打码指纹（仅前 3 后 2 位），**绝不输出完整明文密钥**，亦未读取任何浏览器加密密码库或微信加密库。",
        "",
        "## 一、体检总览",
        f"- **高危非 `.env` 源码/文档硬编码暴露**：**{sec['high_non_env_count']}** 处（需优先清理与轮换 Key）",
        f"- **规范内 `.env` 本地密钥文件**：**{sec['env_file_count']}** 个（需逐一核查所在项目 `.gitignore` 是否已屏蔽提交）",
        f"- **中危配置/Webhook 赋值提示**：**{sec['other_non_env_count']}** 处",
        "",
        "## 二、高危：散落在源码 / 文档 / 配置中的疑似明文密钥（优先排雷）",
        "| 级别 | 风险类型 | 文件路径 | 行号 | 脱敏指纹 |",
        "|---|---|---|---:|---|",
    ]
    if sec["high_non_env"]:
        for f in sec["high_non_env"]:
            md3.append(f"| {f['severity']} | {f['kind']} | `{f['file']}` | {f['line']} | `{f['masked']}` |")
    else:
        md3.append("| 安全 | 无命中 | - | - | - |")

    md3.extend(["", "## 三、本机 `.env` 文件清单（核查 `.gitignore` 防推云端泄漏）"])
    if sec["env_files"]:
        for ef in sec["env_files"]:
            md3.append(f"- `{ef}`")
    else:
        md3.append("- 未扫描到包含敏感字段的 `.env` 文件。")

    md3.extend(["", "## 四、中危赋值与 Webhook 提示", "| 级别 | 类型 | 文件路径 | 行号 | 脱敏指纹 |", "|---|---|---|---:|---|"])
    if sec["other_non_env"]:
        for f in sec["other_non_env"]:
            md3.append(f"| {f['severity']} | {f['kind']} | `{f['file']}` | {f['line']} | `{f['masked']}` |")
    else:
        md3.append("| 正常 | 无命中 | - | - | - |")

    md3.extend([
        "",
        "## 五、安全加固 3 步动作建议",
        "1. **立刻轮换高危暴露 Key**：对于在旧对话、Markdown 或非 `.env` 脚本中裸露过的 API Key / AppSecret，直接去对应平台后台作废旧 Key 并重签发新 Key。",
        "2. **收拢至受 `.gitignore` 保护的 `.env` 或本地密码管理器**：任何新脚本统一通过环境变量或 `.env` 读取，严禁写死进源码或截图文档。",
        "3. **微信与核心账号防线**：所有重要登录密码与虚拟卡信息统一由正规密码管理器保管，不记录在明文笔记中。",
    ])
    (audit_dir / "03_SECURITY_EXPOSURE_AUDIT.md").write_text("\n".join(md3), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="通用全机数字家底与安全排雷只读普查脚本")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_AUDIT_DIR, help="输出目录（默认 knowledge/pc_audit）")
    parser.add_argument("--extra-focus-dir", type=Path, action="append", default=[], help="可选：额外指定要重点盘点的目录")
    parser.add_argument("--extra-scan-root", type=Path, action="append", default=[], help="可选：额外指定要进行安全排雷扫描的目录")
    parser.add_argument("--json-only", action="store_true", help="仅写出 pc_audit_raw.json，不重写 Markdown 报告")
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()

    import time
    t0 = time.time()
    print("[1/4] 采集硬件与底层运行环境...", flush=True)
    hw = collect_hardware_and_runtime()
    print(f"  done ({time.time()-t0:.1f}s)", flush=True)
    print("[2/4] 采集软件资产与 Skills/MCP...", flush=True)
    sw = collect_software_and_skills(hw.get("disks", []))
    print(f"  done ({time.time()-t0:.1f}s)", flush=True)
    print("[3/4] 采集全盘项目与微信明文仓...", flush=True)
    dr = collect_drives_and_wechat_assets(hw.get("disks", []), args.extra_focus_dir)
    print(f"  done ({time.time()-t0:.1f}s)", flush=True)
    print("[4/4] 执行安全排雷审计...", flush=True)
    sec = collect_security_exposures(hw.get("disks", []), args.extra_scan_root)
    print(f"  done ({time.time()-t0:.1f}s)", flush=True)

    payload = {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "hardware": hw,
        "software_and_skills": sw,
        "drives_and_wechat": dr,
        "security": sec,
    }
    write_reports(payload, args.output_dir, json_only=args.json_only)

    summary = {
        "status": "PC_AUDIT_OK",
        "ram_gb": hw.get("ram_gb"),
        "disks": len(hw.get("disks", [])),
        "software_total": sw["software_total"],
        "unique_skills": sw["unique_skill_count"],
        "mcp_servers": len(sw["mcp_servers"]),
        "wechat_docs": dr["wechat_plaintext_assets"]["counts_by_type"].get("文档/表格/压缩包", 0),
        "wechat_videos": dr["wechat_plaintext_assets"]["counts_by_type"].get("视频", 0),
        "security_files_scanned": sec["files_scanned"],
        "security_high_non_env": sec["high_non_env_count"],
        "security_env_files": sec["env_file_count"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
