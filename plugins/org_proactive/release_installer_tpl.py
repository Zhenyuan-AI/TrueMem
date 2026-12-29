#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Universal Multi-Project Client Installer & One-Click Updater Script Generator
(plugins/org_proactive/release_installer_tpl.py).

Renders a self-contained POSIX bash script for `GET /v1/releases/<project_id>/install.sh`
(and `/update.sh`) so any cloud partner or external tester with a valid Bearer token can:
1. Install `<project_id>` cleanly into a target directory with SHA-256 verification;
2. Preserve `.env`, runtime databases, and local data folders across upgrades;
3. Generate `<install_dir>/update.sh` for single-command future upgrades;
4. Emit `<install_dir>/.release_receipt.json` as verifiable installation/test evidence.
"""

from __future__ import annotations

import re


def render_client_install_script(project_id: str, hub_base_url: str) -> str:
    """Return a clean POSIX bash script pre-bound to `project_id` and `hub_base_url`."""
    pid = str(project_id or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,39}", pid):
        raise ValueError(f"Invalid project_id: {pid!r}")
    hub = str(hub_base_url or "").strip().rstrip("/")
    return f"""#!/usr/bin/env bash
# Universal Multi-Project Release Installer & One-Click Updater
# Project: {pid}
set -euo pipefail

PROJECT_ID="${{PROJECT_ID:-{pid}}}"
HUB_URL="${{TRUEMEM_HUB_URL:-{hub}}}"
INSTALL_DIR="${{INSTALL_DIR:-$HOME/apps/$PROJECT_ID}}"
FORCE_UPGRADE=0
RUN_CHECK=1

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) INSTALL_DIR="$2"; shift 2 ;;
    --hub) HUB_URL="$2"; shift 2 ;;
    --project) PROJECT_ID="$2"; shift 2 ;;
    --force) FORCE_UPGRADE=1; shift ;;
    --skip-check) RUN_CHECK=0; shift ;;
    *) echo "Unknown flag: $1" >&2; exit 2 ;;
  esac
done

TOKEN="${{TRUEMEM_TOKEN:-}}"
if [ -z "$TOKEN" ] && [ -f "$INSTALL_DIR/.truemem_token" ]; then
  TOKEN="$(tr -d '\\r\\n ' < "$INSTALL_DIR/.truemem_token")"
fi
if [ -z "$TOKEN" ]; then
  echo "ERROR: TRUEMEM_TOKEN is required (export TRUEMEM_TOKEN=... or save in $INSTALL_DIR/.truemem_token)" >&2
  exit 1
fi

HUB_URL="${{HUB_URL%/}}"
TMP_WORK="$(mktemp -d)"
trap 'rm -rf "$TMP_WORK"' EXIT

META_JSON="$TMP_WORK/latest.json"
curl -fsSL -H "Authorization: Bearer $TOKEN" "$HUB_URL/v1/releases/$PROJECT_ID/latest" -o "$META_JSON"

PARSED="$(python3 - "$META_JSON" <<'PY'
import json, sys
doc = json.loads(open(sys.argv[1], encoding="utf-8").read())
rel = doc.get("release") or doc
print(rel["version"])
print(rel["sha256"])
print(rel.get("entry_health_cmd") or "")
PY
)"
TARGET_VER="$(printf '%s\\n' "$PARSED" | sed -n '1p')"
EXPECTED_SHA="$(printf '%s\\n' "$PARSED" | sed -n '2p')"
HEALTH_CMD="$(printf '%s\\n' "$PARSED" | sed -n '3p')"

mkdir -p "$INSTALL_DIR"
CUR_VER=""
if [ -f "$INSTALL_DIR/.release_version" ]; then
  CUR_VER="$(tr -d '\\r\\n ' < "$INSTALL_DIR/.release_version")"
fi

if [ "$FORCE_UPGRADE" -eq 0 ] && [ "$CUR_VER" = "$TARGET_VER" ]; then
  echo "[$PROJECT_ID] Already up-to-date at v$TARGET_VER ($INSTALL_DIR)"
  exit 0
fi

TARBALL="$TMP_WORK/$PROJECT_ID-v$TARGET_VER.tar.gz"
echo "[$PROJECT_ID] Downloading v$TARGET_VER from $HUB_URL ..."
curl -fsSL -H "Authorization: Bearer $TOKEN" \\
  "$HUB_URL/v1/releases/$PROJECT_ID/download/$TARGET_VER" -o "$TARBALL"

ACTUAL_SHA="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$TARBALL")"
if [ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]; then
  echo "ERROR: SHA-256 mismatch! expected=$EXPECTED_SHA actual=$ACTUAL_SHA" >&2
  exit 1
fi

STAGE_DIR="$TMP_WORK/stage"
mkdir -p "$STAGE_DIR"
tar -xzf "$TARBALL" -C "$STAGE_DIR"

# Overlay clean release files into INSTALL_DIR without deleting .env or local data folders
cp -a "$STAGE_DIR"/. "$INSTALL_DIR"/
if [ ! -f "$INSTALL_DIR/.env" ] && [ -f "$INSTALL_DIR/.env.example" ]; then
  cp "$INSTALL_DIR/.env.example" "$INSTALL_DIR/.env"
  chmod 600 "$INSTALL_DIR/.env" || true
fi

printf '%s\\n' "$TARGET_VER" > "$INSTALL_DIR/.release_version"

# Write local one-click update.sh wrapper so future upgrades take 1 command
cat > "$INSTALL_DIR/update.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
DIR="\\$(cd "\\$(dirname "\\${{BASH_SOURCE[0]}}")" && pwd)"
TOKEN_VAL="\\${{TRUEMEM_TOKEN:-}}"
if [ -z "\\$TOKEN_VAL" ] && [ -f "\\$DIR/.truemem_token" ]; then
  TOKEN_VAL="\\$(tr -d '\\\\r\\\\n ' < "\\$DIR/.truemem_token")"
fi
curl -fsSL -H "Authorization: Bearer \\$TOKEN_VAL" "$HUB_URL/v1/releases/$PROJECT_ID/install.sh" | \\
  TRUEMEM_TOKEN="\\$TOKEN_VAL" TRUEMEM_HUB_URL="$HUB_URL" bash -s -- --dir "\\$DIR" "\\$@"
EOF
chmod +x "$INSTALL_DIR/update.sh"

CHECK_STATUS="skipped"
if [ "$RUN_CHECK" -eq 1 ] && [ -n "$HEALTH_CMD" ]; then
  if (cd "$INSTALL_DIR" && bash -c "$HEALTH_CMD") >/dev/null 2>&1; then
    CHECK_STATUS="passed"
  else
    CHECK_STATUS="failed"
  fi
fi

python3 - "$INSTALL_DIR/.release_receipt.json" "$PROJECT_ID" "$CUR_VER" "$TARGET_VER" "$ACTUAL_SHA" "$CHECK_STATUS" <<'PY'
import datetime, json, pathlib, socket, sys
out, pid, prev_v, ver, sha, chk = sys.argv[1:7]
doc = {{
    "project_id": pid,
    "previous_version": prev_v or None,
    "installed_version": ver,
    "sha256_verified": sha,
    "health_check": chk,
    "host": socket.gethostname(),
    "installed_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
}}
pathlib.Path(out).write_text(json.dumps(doc, indent=2) + "\\n", encoding="utf-8")
PY

if [ "$CHECK_STATUS" = "failed" ]; then
  echo "ERROR: [$PROJECT_ID] v$TARGET_VER health check failed ($HEALTH_CMD); receipt written to $INSTALL_DIR/.release_receipt.json" >&2
  exit 1
fi

echo "[$PROJECT_ID] Installed v$TARGET_VER -> $INSTALL_DIR (sha256=${{ACTUAL_SHA:0:12}}..., check=$CHECK_STATUS)"
echo "[$PROJECT_ID] Future one-click upgrade: bash $INSTALL_DIR/update.sh"
"""
