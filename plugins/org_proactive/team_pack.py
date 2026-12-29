"""Team Ecology Pack: export/import a mature bot-team ecology, sanitized.

Pure-stdlib, pluggable strategy piece. A pack carries only structural
ecology data (organ/department division, collaboration playbooks, bot
innate/acquired ecology parameters, charter snapshot). Private data,
credentials and filesystem paths are stripped by allowlist + redaction,
the payload is sealed with SHA-256 over canonical JSON, and import
supports a dry-run preview and is idempotent.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

PACK_FORMAT = "team-ecology-pack"
PACK_VERSION = 1

_SENSITIVE_KEY = re.compile(
    r"(token|secret|password|passwd|api[_-]?key|credential|cookie|"
    r"private|session|auth|email|phone|path|filepath|directory|home)",
    re.IGNORECASE,
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_ABS_PATH = re.compile(r"(?:/[\w.\-]+){2,}|[A-Za-z]:\\[\w\\.\-]+|~/[\w/.\-]+")
_LONG_TOKEN = re.compile(r"\b[A-Za-z0-9_\-]{32,}\b")

_BOT_FIELDS = ("name", "role", "department", "thinking_style",
               "capabilities", "domains", "preferred_playbooks",
               "innate", "acquired")
_DEPT_FIELDS = ("name", "role", "responsibilities")
_PLAYBOOK_FIELDS = ("name", "title", "description", "dispatch",
                    "visibility", "handoff", "resolution", "trigger")
_NORM_FIELDS = ("title", "rule")


def _clean_str(value: str) -> str:
    value = _EMAIL.sub("[redacted-email]", value)
    value = _ABS_PATH.sub("[redacted-path]", value)
    value = _LONG_TOKEN.sub("[redacted-token]", value)
    return value.strip()


def _clean(value):
    """Recursively sanitize an allowlisted value."""
    if isinstance(value, str):
        return _clean_str(value)
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in sorted(value.items())
                if not _SENSITIVE_KEY.search(str(k))}
    return _clean_str(str(value))


def _pick(item: dict, fields) -> dict:
    return {f: _clean(item[f]) for f in fields
            if f in item and item[f] not in (None, "", [], {})}


def _named(items, fields, key="name"):
    out = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        picked = _pick(item, fields)
        if picked.get(key):
            out.append(picked)
    out.sort(key=lambda d: str(d[key]))
    # Dedupe by key, last wins deterministically after sort stability.
    deduped = {}
    for entry in out:
        deduped[str(entry[key])] = entry
    return [deduped[k] for k in sorted(deduped)]


def _normalize_payload(team: dict) -> dict:
    team = team or {}
    charter = team.get("charter") or {}
    return {
        "departments": _named(team.get("departments"), _DEPT_FIELDS),
        "playbooks": _named(team.get("playbooks"), _PLAYBOOK_FIELDS),
        "bots": _named(team.get("bots"), _BOT_FIELDS),
        "charter": {
            "version": charter.get("version", 0),
            "norms": _named(charter.get("norms"), _NORM_FIELDS, key="title"),
            "circles": _clean(charter.get("circles") or []),
        },
    }


def _canonical(payload: dict) -> bytes:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _checksum(payload: dict) -> str:
    return hashlib.sha256(_canonical(payload)).hexdigest()


def export_team_pack(team: dict, pack_name: str = "team-ecology-pack",
                     created_at: str | None = None) -> dict:
    """Export a sanitized, checksummed pack from a team ecology dict."""
    payload = _normalize_payload(team)
    return {
        "format": PACK_FORMAT,
        "version": PACK_VERSION,
        "pack_name": _clean_str(str(pack_name)),
        "created_at": created_at or "",
        "manifest": {
            "departments": len(payload["departments"]),
            "playbooks": len(payload["playbooks"]),
            "bots": len(payload["bots"]),
            "charter_version": payload["charter"]["version"],
            "charter_norms": len(payload["charter"]["norms"]),
        },
        "payload": payload,
        "checksum_sha256": _checksum(payload),
    }


def verify_team_pack(pack: dict) -> bool:
    """True iff format/version match and the SHA-256 seal verifies."""
    if not isinstance(pack, dict):
        return False
    if pack.get("format") != PACK_FORMAT or pack.get("version") != PACK_VERSION:
        return False
    payload = pack.get("payload")
    if not isinstance(payload, dict):
        return False
    # Re-normalize: a hand-edited payload smuggling sensitive keys fails,
    # because normalization would change it and break the seal check below.
    if _normalize_payload(_payload_as_team(payload)) != payload:
        return False
    return pack.get("checksum_sha256") == _checksum(payload)


def _payload_as_team(payload: dict) -> dict:
    return {
        "departments": payload.get("departments"),
        "playbooks": payload.get("playbooks"),
        "bots": payload.get("bots"),
        "charter": payload.get("charter"),
    }


def _merge_named(existing, incoming, key="name"):
    merged = {str(e[key]): copy.deepcopy(e) for e in existing or []
              if isinstance(e, dict) and e.get(key)}
    added, updated, unchanged = [], [], []
    for entry in incoming or []:
        name = str(entry[key])
        if name not in merged:
            added.append(name)
        elif merged[name] != entry:
            updated.append(name)
        else:
            unchanged.append(name)
        merged[name] = copy.deepcopy(entry)
    return [merged[k] for k in sorted(merged)], added, updated, unchanged


def import_team_pack(pack: dict, existing: dict | None = None,
                     dry_run: bool = False) -> dict:
    """Merge a verified pack into an existing team ecology.

    Idempotent: importing the same pack twice yields the same ecology.
    With dry_run=True nothing is applied; only the preview is returned.
    Raises ValueError on a pack that fails verification.
    """
    if not verify_team_pack(pack):
        raise ValueError("team pack verification failed (format/checksum)")
    current = _normalize_payload(existing or {})
    incoming = pack["payload"]
    preview, merged = {}, {}
    for section in ("departments", "playbooks", "bots"):
        merged[section], a, u, n = _merge_named(current[section],
                                                incoming[section])
        preview[section] = {"added": a, "updated": u, "unchanged": n}
    norms, a, u, n = _merge_named(current["charter"]["norms"],
                                  incoming["charter"]["norms"], key="title")
    preview["charter_norms"] = {"added": a, "updated": u, "unchanged": n}
    merged["charter"] = {
        "version": max(current["charter"]["version"],
                       incoming["charter"]["version"]),
        "norms": norms,
        "circles": incoming["charter"]["circles"]
        or current["charter"]["circles"],
    }
    return {
        "dry_run": bool(dry_run),
        "applied": not dry_run,
        "pack_name": pack.get("pack_name", ""),
        "checksum_sha256": pack["checksum_sha256"],
        "preview": preview,
        "ecology": current if dry_run else merged,
    }
