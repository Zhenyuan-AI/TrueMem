#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TrueMem 个人主权加密保险箱（.tmvault · 零第三方依赖 · Encrypt-then-MAC）。
纯 Python 标准库实现：
- 密钥派生：PBKDF2-HMAC-SHA256（210,000 轮，随机 16B salt，派生独立 32B 加密密钥 + 32B MAC 认证密钥）
- 对称加密：HMAC-SHA256 PRF-CTR 流加密（随机 16B nonce + 64-bit 块计数器）
- 完整性校验：Encrypt-then-MAC（对文件头 + 全量密文计算 HMAC-SHA256，解密前常量时间校验，1 bit 篡改或错口令立刻拒解）
- 零明文泄露：绝不把口令或密钥写入磁盘或日志；恢复时自动备份旧库，且绝不覆写 agent_tokens.json / owner_auth.json。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import io
import json
import os
import secrets
import shutil
import sqlite3
import struct
import tempfile
import zipfile
from pathlib import Path
from typing import Any

import version_info as vinfo

MAGIC = b"TMVAULT1"
DEFAULT_ITERATIONS = 210_000
HEADER_FMT = ">8s16s16sI"  # magic(8) + salt(16) + nonce(16) + iterations(4) = 44 bytes
HEADER_SIZE = struct.calcsize(HEADER_FMT)
MAC_SIZE = 32
_CST_TZ = dt.timezone(dt.timedelta(hours=8))

SAFE_OPS_FILES = ("HOT_RULES.md", "tickets.json", "workspace_grants.json", "schedules.json", "org_ecology.json")
MAX_RESTORE_SINGLE_FILE_BYTES = 256 * 1024 * 1024
MAX_RESTORE_TOTAL_BYTES = 512 * 1024 * 1024


def _derive_keys(passphrase: str, salt: bytes, iterations: int) -> tuple[bytes, bytes]:
    pw = str(passphrase or "")
    if len(pw) < 8:
        raise ValueError("加密主口令至少需要 8 位字符")
    master = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt, iterations, dklen=64)
    return master[:32], master[32:]


def _prf_ctr_xor(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    """使用 HMAC-SHA256(enc_key, nonce || counter) 作为 PRF 生成密钥流并分块异或。"""
    n = len(data)
    if n == 0:
        return b""
    blocks = (n + 31) // 32
    ks_chunks = [
        hmac.new(enc_key, nonce + struct.pack(">Q", i), hashlib.sha256).digest()
        for i in range(blocks)
    ]
    keystream = b"".join(ks_chunks)[:n]
    x = int.from_bytes(data, "big") ^ int.from_bytes(keystream, "big")
    return x.to_bytes(n, "big")


def encrypt_bytes(plaintext: bytes, passphrase: str, *, iterations: int = DEFAULT_ITERATIONS) -> bytes:
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    iters = max(100_000, int(iterations))
    enc_key, mac_key = _derive_keys(passphrase, salt, iters)
    header = struct.pack(HEADER_FMT, MAGIC, salt, nonce, iters)
    ciphertext = _prf_ctr_xor(enc_key, nonce, plaintext)
    tag = hmac.new(mac_key, header + ciphertext, hashlib.sha256).digest()
    return header + ciphertext + tag


def decrypt_bytes(blob: bytes, passphrase: str) -> bytes:
    if not isinstance(blob, (bytes, bytearray)) or len(blob) < HEADER_SIZE + MAC_SIZE:
        raise ValueError("无效的 .tmvault 加密保险箱文件（文件过短）")
    raw = bytes(blob)
    magic, salt, nonce, iters = struct.unpack(HEADER_FMT, raw[:HEADER_SIZE])
    if magic != MAGIC:
        raise ValueError("文件格式不匹配（不是 TrueMem .tmvault 加密保险箱）")
    if iters < 10_000 or iters > 5_000_000:
        raise ValueError("加密参数异常")
    ciphertext = raw[HEADER_SIZE:-MAC_SIZE]
    tag = raw[-MAC_SIZE:]
    enc_key, mac_key = _derive_keys(passphrase, salt, iters)
    expected_tag = hmac.new(mac_key, raw[:-MAC_SIZE], hashlib.sha256).digest()
    if not hmac.compare_digest(expected_tag, tag):
        raise ValueError("主口令错误或保险箱文件已被篡改/损坏")
    return _prf_ctr_xor(enc_key, nonce, ciphertext)


def export_encrypted_vault(
    *,
    db_path: Path,
    ops_dir: Path,
    workspaces_dir: Path | None = None,
    passphrase: str,
    include_workspaces: bool = True,
    iterations: int = DEFAULT_ITERATIONS,
) -> tuple[bytes, dict[str, Any]]:
    """将数据库（SQLite 在线一致快照）+ 子仓工作区 + 非敏感规则打包并认证加密为 .tmvault。"""
    if len(str(passphrase or "")) < 8:
        raise ValueError("请设置至少 8 位主口令用于加密保险箱")

    buf = io.BytesIO()
    manifest_files: list[dict[str, Any]] = []
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. 安全在线备份 SQLite 数据库（避免 WAL 脏读）
        if db_path.exists():
            with tempfile.TemporaryDirectory() as td:
                snap = Path(td) / "lossless_archive.db"
                src_con = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
                dst_con = sqlite3.connect(str(snap))
                try:
                    src_con.backup(dst_con)
                finally:
                    dst_con.close()
                    src_con.close()
                db_bytes = snap.read_bytes()
                zf.writestr("knowledge/lossless_archive.db", db_bytes)
                manifest_files.append({"path": "knowledge/lossless_archive.db", "bytes": len(db_bytes), "sha256": hashlib.sha256(db_bytes).hexdigest()})

        # 2. 非凭证运营状态（绝不打包 agent_tokens.json / owner_auth.json / pair.json，避免钥匙泄露或恢复时冲掉本机钥匙）
        if ops_dir.exists():
            for fname in SAFE_OPS_FILES:
                fp = ops_dir / fname
                if fp.exists() and fp.is_file():
                    b = fp.read_bytes()
                    arc = f"ops_memory/{fname}"
                    zf.writestr(arc, b)
                    manifest_files.append({"path": arc, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()})

        # 3. 全部 Bot 专属子仓文件区
        ws_count = 0
        if include_workspaces and workspaces_dir and workspaces_dir.exists():
            for fp in sorted(workspaces_dir.rglob("*")):
                if not fp.is_file() or fp.name.startswith("."):
                    continue
                rel = fp.relative_to(workspaces_dir).as_posix()
                b = fp.read_bytes()
                arc = f"workspaces/{rel}"
                zf.writestr(arc, b)
                manifest_files.append({"path": arc, "bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()})
                ws_count += 1

        manifest = {
            "format": "TMVAULT1",
            "version": vinfo.get_version(),
            "edition": vinfo.get_edition(),
            "created_at": dt.datetime.now(_CST_TZ).strftime("%Y-%m-%d %H:%M:%S +08:00"),
            "file_count": len(manifest_files),
            "workspace_file_count": ws_count,
            "files": manifest_files,
        }
        zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))

    encrypted = encrypt_bytes(buf.getvalue(), passphrase, iterations=iterations)
    manifest["encrypted_bytes"] = len(encrypted)
    return encrypted, manifest


def restore_encrypted_vault(
    vault_bytes: bytes,
    *,
    passphrase: str,
    db_path: Path,
    ops_dir: Path,
    workspaces_dir: Path,
    dry_run: bool = False,
) -> dict[str, Any]:
    """校验主口令与 MAC，解密并安全还原 .tmvault（自动先留存当前数据库副本，绝不动钥匙文件）。"""
    plain_zip = decrypt_bytes(vault_bytes, passphrase)
    restored_files = 0
    restored_ws = 0
    restored_db = False
    backup_db_path = ""

    with zipfile.ZipFile(io.BytesIO(plain_zip), mode="r") as zf:
        if "manifest.json" not in zf.namelist():
            raise ValueError("保险箱缺少 manifest.json 清单")
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "manifest": manifest,
                "verified_files": len(manifest.get("files") or []),
            }

        # 路径安全校验 + 解压大小上限防炸弹 + 还原
        total_uncompressed = 0
        for info in zf.infolist():
            if info.file_size < 0 or info.file_size > MAX_RESTORE_SINGLE_FILE_BYTES:
                raise ValueError(f"保险箱内单文件体积超出安全上限 ({MAX_RESTORE_SINGLE_FILE_BYTES // (1024 * 1024)}MB)：{info.filename}")
            total_uncompressed += info.file_size
            if total_uncompressed > MAX_RESTORE_TOTAL_BYTES:
                raise ValueError(f"保险箱解压总大小超出安全上限 ({MAX_RESTORE_TOTAL_BYTES // (1024 * 1024)}MB)")
        ts_tag = dt.datetime.now(_CST_TZ).strftime("%Y%m%d_%H%M%S")
        for info in zf.infolist():
            name = info.filename.replace("\\", "/").lstrip("/")
            if not name or name.endswith("/") or ".." in name.split("/"):
                continue
            if name == "manifest.json":
                continue
            data = zf.read(info.filename)
            if name == "knowledge/lossless_archive.db":
                db_path.parent.mkdir(parents=True, exist_ok=True)
                if db_path.exists():
                    bak = db_path.with_name(f"{db_path.stem}.pre_restore_{ts_tag}.db")
                    shutil.copy2(db_path, bak)
                    backup_db_path = str(bak)
                db_path.write_bytes(data)
                restored_db = True
                restored_files += 1
            elif name.startswith("ops_memory/"):
                sub = name[len("ops_memory/") :]
                if sub in SAFE_OPS_FILES:
                    ops_dir.mkdir(parents=True, exist_ok=True)
                    dest = (ops_dir / sub).resolve()
                    dest.relative_to(ops_dir.resolve())
                    dest.write_bytes(data)
                    try:
                        os.chmod(dest, 0o600)
                    except OSError:
                        pass
                    restored_files += 1
            elif name.startswith("workspaces/"):
                sub = name[len("workspaces/") :]
                workspaces_dir.mkdir(parents=True, exist_ok=True)
                dest = (workspaces_dir / sub).resolve()
                dest.relative_to(workspaces_dir.resolve())
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                restored_ws += 1
                restored_files += 1

    return {
        "ok": True,
        "dry_run": False,
        "version": manifest.get("version", ""),
        "restored_db": restored_db,
        "restored_workspace_files": restored_ws,
        "restored_files": restored_files,
        "previous_db_backup": backup_db_path,
    }
