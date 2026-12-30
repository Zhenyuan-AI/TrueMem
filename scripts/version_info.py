#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 统一版本与部署形态标识（单仓库多形态治理 · v6.7.0）。
本地版（local）、云端版（cloud）、记忆盒子版（box）使用同一套代码仓与统一版本号（根目录下 VERSION），
通过环境变量 TRUEMEM_EDITION 在运行时区分形态，避免多仓代码漂移。
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERSION_FILE = ROOT / "VERSION"
SYNC_PROTOCOL_VERSION = 2

VALID_EDITIONS = ("local", "cloud", "box")
EDITION_LABELS = {
    "local": "本地保险柜版",
    "cloud": "云端中转版",
    "box": "记忆盒子版",
}


def get_version() -> str:
    try:
        if VERSION_FILE.exists():
            val = VERSION_FILE.read_text(encoding="utf-8").strip()
            if val:
                return val
    except OSError:
        pass
    return "6.13.2"


def get_edition() -> str:
    raw = str(os.environ.get("TRUEMEM_EDITION") or "").strip().lower()
    if raw in VALID_EDITIONS:
        return raw
    # 未显式指定时，若存在云端网页登录锁或由 systemd 云端运行则保持默认 local，推荐在云端 systemd 显式设 TRUEMEM_EDITION=cloud
    return "local"


def get_runtime_meta() -> dict[str, object]:
    ed = get_edition()
    return {
        "version": get_version(),
        "edition": ed,
        "edition_label": EDITION_LABELS.get(ed, "本地保险柜版"),
        "sync_protocol": SYNC_PROTOCOL_VERSION,
    }


APP_VERSION = get_version()
