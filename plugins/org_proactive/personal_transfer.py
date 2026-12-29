#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Owner-Only Private Cross-Device Transfer Vault (plugins/org_proactive/personal_transfer.py).

Channel A of the Three-Channel Communication Architecture:
- Strictly private to the authenticated workspace owner across their own devices.
- Zero PII/email/code redaction: verbatim delivery so emails, links, codes, notes,
  screenshots, and files arrive intact on the owner's other phone/computer.
- Physically isolated from SQLite /relay and agent_bus_events (zero Bot access).
- Atomic 0600 storage with optional TTL auto-expiry (permanent / 24h / 7d) and instant burn.
"""

from __future__ import annotations

import base64
import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

_CST = timezone(timedelta(hours=8))
MAX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB per attachment
MAX_ITEMS = 500


def _now() -> datetime:
    return datetime.now(_CST)


def _now_str(dt: datetime | None = None) -> str:
    return (dt or _now()).strftime("%Y-%m-%d %H:%M:%S +08:00")


def _vault_path(ops_dir: Path) -> Path:
    return Path(ops_dir) / "personal_transfer_vault.json"


def _files_dir(ops_dir: Path) -> Path:
    d = Path(ops_dir) / "personal_transfer_files"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, path)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _load_store(ops_dir: Path) -> dict[str, Any]:
    vp = _vault_path(ops_dir)
    if not vp.is_file():
        return {"version": 1, "updated_at": "", "items": []}
    try:
        raw = json.loads(vp.read_text(encoding="utf-8"))
        if isinstance(raw, dict) and isinstance(raw.get("items"), list):
            return raw
    except Exception:
        pass
    return {"version": 1, "updated_at": "", "items": []}


def _prune_expired(ops_dir: Path, store: dict[str, Any]) -> bool:
    now_epoch = _now().timestamp()
    kept: list[dict[str, Any]] = []
    changed = False
    fdir = Path(ops_dir) / "personal_transfer_files"
    for it in store.get("items") or []:
        if not isinstance(it, dict):
            continue
        exp = float(it.get("expires_epoch") or 0.0)
        if exp > 0.0 and now_epoch >= exp:
            changed = True
            stored = str(it.get("stored_file") or "").strip()
            if stored and fdir.is_dir():
                try:
                    (fdir / Path(stored).name).unlink(missing_ok=True)
                except OSError:
                    pass
            continue
        kept.append(it)
    if changed:
        store["items"] = kept
        store["updated_at"] = _now_str()
        _atomic_write_json(_vault_path(ops_dir), store)
    return changed


def list_transfers(ops_dir: Path, *, limit: int = 80) -> dict[str, Any]:
    ops = Path(ops_dir)
    store = _load_store(ops)
    _prune_expired(ops, store)
    items = list(store.get("items") or [])
    cap = max(1, min(int(limit or 80), MAX_ITEMS))
    view_items = items[-cap:]
    return {"ok": True, "count": len(items), "items": view_items, "updated_at": store.get("updated_at", "")}


def add_transfer(
    ops_dir: Path,
    *,
    text: str = "",
    filename: str = "",
    content_b64: str = "",
    mime: str = "",
    ttl_hours: int = 0,
    device_label: str = "",
) -> dict[str, Any]:
    ops = Path(ops_dir)
    raw_text = str(text or "")
    raw_b64 = str(content_b64 or "").strip()
    if not raw_text.strip() and not raw_b64:
        raise ValueError("text or file content is required")

    item_id = f"tr_{uuid.uuid4().hex[:12]}"
    now_dt = _now()
    ttl = max(0, int(ttl_hours or 0))
    exp_epoch = (now_dt + timedelta(hours=ttl)).timestamp() if ttl > 0 else 0.0

    stored_file = ""
    safe_name = ""
    file_size = 0
    clean_mime = str(mime or "application/octet-stream").strip()[:120]

    if raw_b64:
        if "," in raw_b64 and raw_b64.startswith("data:"):
            raw_b64 = raw_b64.split(",", 1)[1]
        try:
            blob = base64.b64decode(raw_b64, validate=True)
        except Exception as exc:
            raise ValueError(f"invalid base64 file content: {exc}") from exc
        if len(blob) > MAX_FILE_BYTES:
            raise ValueError(f"file exceeds {MAX_FILE_BYTES // (1024 * 1024)}MB limit")
        base_name = Path(str(filename or "file.bin")).name
        safe_name = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", base_name).strip("_")[:120] or "file.bin"
        stored_file = f"{item_id}_{safe_name}"
        dst = _files_dir(ops) / stored_file
        dst.write_bytes(blob)
        try:
            os.chmod(dst, 0o600)
        except OSError:
            pass
        file_size = len(blob)

    entry = {
        "id": item_id,
        "text": raw_text,
        "filename": safe_name,
        "stored_file": stored_file,
        "mime": clean_mime if stored_file else "",
        "size": file_size,
        "ttl_hours": ttl,
        "expires_epoch": exp_epoch,
        "device_label": str(device_label or "").strip()[:48],
        "created_at": _now_str(now_dt),
    }

    store = _load_store(ops)
    _prune_expired(ops, store)
    items = list(store.get("items") or [])
    items.append(entry)
    if len(items) > MAX_ITEMS:
        overflow = items[:-MAX_ITEMS]
        items = items[-MAX_ITEMS:]
        fdir = Path(ops) / "personal_transfer_files"
        for old in overflow:
            sf = str(old.get("stored_file") or "").strip()
            if sf and fdir.is_dir():
                try:
                    (fdir / Path(sf).name).unlink(missing_ok=True)
                except OSError:
                    pass
    store["items"] = items
    store["updated_at"] = _now_str(now_dt)
    _atomic_write_json(_vault_path(ops), store)
    return {"ok": True, "item": entry}


def delete_transfer(ops_dir: Path, item_id: str) -> dict[str, Any]:
    ops = Path(ops_dir)
    tid = str(item_id or "").strip()
    if not tid:
        raise ValueError("id is required")
    store = _load_store(ops)
    fdir = Path(ops) / "personal_transfer_files"
    kept: list[dict[str, Any]] = []
    removed = False
    for it in store.get("items") or []:
        if isinstance(it, dict) and str(it.get("id") or "") == tid:
            removed = True
            sf = str(it.get("stored_file") or "").strip()
            if sf and fdir.is_dir():
                try:
                    (fdir / Path(sf).name).unlink(missing_ok=True)
                except OSError:
                    pass
            continue
        kept.append(it)
    if not removed:
        raise KeyError(f"transfer item not found: {tid}")
    store["items"] = kept
    store["updated_at"] = _now_str()
    _atomic_write_json(_vault_path(ops), store)
    return {"ok": True, "deleted": tid}


def clear_transfers(ops_dir: Path) -> dict[str, Any]:
    ops = Path(ops_dir)
    store = _load_store(ops)
    fdir = Path(ops) / "personal_transfer_files"
    cleared = 0
    for it in store.get("items") or []:
        if isinstance(it, dict):
            cleared += 1
            sf = str(it.get("stored_file") or "").strip()
            if sf and fdir.is_dir():
                try:
                    (fdir / Path(sf).name).unlink(missing_ok=True)
                except OSError:
                    pass
    store["items"] = []
    store["updated_at"] = _now_str()
    _atomic_write_json(_vault_path(ops), store)
    return {"ok": True, "cleared": cleared}


def get_transfer_file(ops_dir: Path, item_id: str) -> tuple[Path, str, str]:
    ops = Path(ops_dir)
    tid = str(item_id or "").strip()
    store = _load_store(ops)
    _prune_expired(ops, store)
    for it in store.get("items") or []:
        if isinstance(it, dict) and str(it.get("id") or "") == tid:
            sf = str(it.get("stored_file") or "").strip()
            if not sf:
                raise KeyError("item has no attachment")
            fdir = _files_dir(ops).resolve()
            fp = (fdir / Path(sf).name).resolve()
            fp.relative_to(fdir)
            if not fp.is_file():
                raise FileNotFoundError("attachment file missing")
            return fp, str(it.get("filename") or fp.name), str(it.get("mime") or "application/octet-stream")
    raise KeyError(f"transfer item not found: {tid}")
