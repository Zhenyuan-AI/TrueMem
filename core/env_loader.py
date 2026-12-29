#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency .env loader (core/env_loader.py).

Loads `KEY=VALUE` entries from `<root>/.env` into `os.environ` using `setdefault`,
so explicit process / systemd / container environment variables always take precedence.
"""

from __future__ import annotations

import os
from pathlib import Path


def load_dotenv_if_present(root_dir: Path | str, *, filename: str = ".env", override: bool = False) -> int:
    """Parse `<root_dir>/.env` if present and populate `os.environ`. Returns number of keys loaded."""
    env_path = Path(root_dir) / filename
    if not env_path.is_file():
        return 0
    loaded = 0
    try:
        lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return 0
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if not key or any(ch.isspace() for ch in key):
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        elif " #" in val:
            val = val.split(" #", 1)[0].rstrip()
        if override:
            os.environ[key] = val
            loaded += 1
        elif key not in os.environ:
            os.environ[key] = val
            loaded += 1
    return loaded
