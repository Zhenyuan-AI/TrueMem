#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Extracted UI Text Cleaners, Specimen Classifiers, and Login HTML Page (apps/gateway/ui_templates.py)."""

from __future__ import annotations

import re
from typing import Any

TOPIC_FRONTMATTER_RE = re.compile(r'^topic_cluster:\s*"([^"]+)"', re.MULTILINE)
BRACKET_PREFIX_RE = re.compile(r"^(?:\[[^\]]+\]\s*)+")
XML_WRAP_RE = re.compile(
    r"</?(?:user_query|teammate-message|system-reminder|context|cb_summary|analysis|summary|command-message|command-name|local-command-stdout|attached_files|thinking)[^>]*>",
    re.IGNORECASE,
)
BOILERPLATE_NOISE_RE = re.compile(
    r"(?:^[^。！？\n]{0,48}summary\s+only\s+for\s+context\s+understanding\.?\s*)|(?:(?:this\s+)?is\s+summary\s+only\s+for\s+context\s+understanding\.?)|(?:here\s+is\s+a\s+summary\s+of\s+the\s+conversation\s+so\s+far[:：]?)",
    re.IGNORECASE,
)
SCENE_PREFIX_RE = re.compile(r'^(?:@[A-Za-z0-9_\-#]+[:：]?\s*(?:["“][^"”]{1,28}["”]\s*)?)+')
MD_INLINE_RE = re.compile(r"\*\*|__|~~|`+")
UUID_TITLE_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?:\b|…|\.\.\.)?$", re.IGNORECASE)
SAFE_NOTE_NAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def clean_prose_text(raw: str) -> str:
    s = XML_WRAP_RE.sub(" ", str(raw or "")).replace("\r", "\n").strip()
    s = BOILERPLATE_NOISE_RE.sub(" ", s)
    s = SCENE_PREFIX_RE.sub("", s).strip()
    s = re.sub(r"(?m)^\s*#{1,6}\s*", "", s)
    s = MD_INLINE_RE.sub("", s)
    s = re.sub(r"\[([^\]]{1,40})\]\([^)]+\)", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip(" ·-—:：\"'….")
    return s


def is_uuid_like(text: str) -> bool:
    t = BRACKET_PREFIX_RE.sub("", str(text or "")).strip()
    return bool(UUID_TITLE_RE.match(t))


def clean_display_title(raw_title: str, max_len: int = 24, fallback_text: str = "") -> str:
    t = BRACKET_PREFIX_RE.sub("", str(raw_title or "")).strip()
    t = re.sub(r"[【\[]?\s*frontmatter\s*[】\]]?", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"(?:[A-Za-z]:[/\\]|~/|/home/|/Users/|/opt/)[^\s，,。；;]+", "", t).strip()
    t = clean_prose_text(t)
    if (not t or UUID_TITLE_RE.match(t)) and fallback_text:
        for seg in re.split(r"\n+|\s*\|\s*|\|\|", str(fallback_text)):
            seg = re.sub(r"^(?:问|答|首问|最新|当日提问|进展)[:：]\s*", "", seg.strip())
            seg = re.sub(r"[【\[]?\s*frontmatter\s*[】\]]?", "", seg, flags=re.IGNORECASE).strip()
            cand = clean_prose_text(seg)
            if len(cand) >= 4 and not UUID_TITLE_RE.match(cand):
                t = cand
                break
    if not t or UUID_TITLE_RE.match(t):
        t = "AI 记忆记录"
    if len(t) > max_len:
        t = t[: max_len - 1].rstrip(" ，,。；;、") + "…"
    return t


def format_dot_date(date_str: str) -> str:
    s = str(date_str or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s.replace("-", ".")
    return s or "----.--.--"


def build_three_bullets(summary: str, *, turns: int, tool_calls: int, errors: int, is_external: bool, platform: str) -> list[str]:
    clean_s = XML_WRAP_RE.sub("", str(summary or "")).replace("\r", "\n").strip()
    clean_s = re.sub(r"[【\[]?\s*frontmatter\s*[】\]]?", "", clean_s, flags=re.IGNORECASE).strip()
    raw_parts: list[str] = []
    for seg in re.split(r"\n+|\s*\|\s*|\|\|", clean_s):
        seg = re.sub(r"^(?:问|答|首问|最新|当日提问|进展)[:：]\s*", "", seg.strip())
        seg = clean_prose_text(seg)
        if len(seg) >= 6 and not UUID_TITLE_RE.match(seg):
            raw_parts.append(seg if len(seg) <= 58 else seg[:57].rstrip() + "…")

    bullets: list[str] = []
    for p in raw_parts:
        if p not in bullets:
            bullets.append(p)
        if len(bullets) >= 2:
            break

    if not bullets:
        bullets.append(f"收录于 {platform} 的客观本地记忆标本，支持一键展开完整原文。")

    if is_external:
        bullets.append(f"物理隔离标记：外部上传/收藏资料（共 {turns} 段），与本人原生思考分轨存放。")
    elif errors > 0:
        bullets.append(f"共封存 {turns} 轮无损对话与 {tool_calls} 次工具调用，含 {errors} 处真实执行报错可供自省复盘。")
    elif tool_calls > 0:
        bullets.append(f"共封存 {turns} 轮无损对话与 {tool_calls} 次结构化工具轨迹，本地脱敏落盘。")
    else:
        bullets.append(f"共封存 {turns} 轮原始对话真迹，驻留本地 SQLite 母仓，断网亦可毫秒检索。")
    return bullets[:3]


def classify_specimen(row: Any) -> tuple[str, str]:
    if bool(row["is_external_upload"]):
        return "external", "violet"
    turns = int(row["turn_count"] or 0)
    errs = int(row["error_count"] or 0)
    intr = int(row["interrupted_count"] or 0)
    weight = float(row["weight"] or 1.5)
    if turns >= 15 or weight >= 2.8:
        return ("reflection" if errs >= 5 else "inspiration"), "amber"
    if errs >= 3 or intr >= 2:
        return "reflection", "cinnabar"
    if turns >= 8 or weight >= 2.2:
        return "inspiration", "amber"
    return "native", "indigo"


LOGIN_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>TrueMem · 真忆母仓 — 登录</title>
<style>
  *{box-sizing:border-box}
  body{margin:0;min-height:100dvh;display:flex;align-items:center;justify-content:center;padding:16px;background:#FAFAFA;color:#18181B;font-family:"Inter","Noto Sans SC","PingFang SC","Microsoft YaHei",-apple-system,sans-serif}
  .card{width:100%;max-width:min(400px,calc(100vw - 24px));background:#FFFFFF;border:1px solid #E4E4E7;border-radius:14px;padding:24px 20px;box-shadow:0 8px 30px rgba(24,24,27,.06);display:flex;flex-direction:column;gap:12px}
  .brand{display:flex;align-items:center;gap:8px;font-weight:600;font-size:14.5px;color:#18181B}
  .dot{width:8px;height:8px;border-radius:50%;background:#16A34A}
  h1{margin:4px 0 0;font-size:20px;font-weight:600;letter-spacing:-0.01em}
  .sub{font-size:12.5px;color:#71717A;line-height:1.55;margin:0}
  label{display:block;font-size:12px;color:#52525B;font-weight:500;margin-bottom:4px}
  input{width:100%;min-height:44px;padding:9px 12px;border-radius:8px;border:1px solid #E4E4E7;background:#FFFFFF;font-size:16px;color:#18181B}
  input:focus{outline:none;border-color:#18181B}
  button{width:100%;min-height:44px;padding:10px;border:0;border-radius:8px;background:#18181B;color:#FFFFFF;font-size:14px;font-weight:500;cursor:pointer}
  button:hover{background:#27272A}
  button.alt{background:#FFFFFF;color:#18181B;border:1px solid #E4E4E7}
  .tabs{display:flex;gap:4px;background:#F4F4F5;padding:3px;border-radius:9px}
  .tab{flex:1;padding:6px;font-size:12.5px;border-radius:7px;background:transparent;color:#71717A;font-weight:500}
  .tab.active{background:#FFFFFF;color:#18181B;box-shadow:0 1px 2px rgba(24,24,27,.06)}
  .err{background:#FEF2F2;border:1px solid #FECACA;color:#DC2626;padding:8px 11px;border-radius:8px;font-size:12.5px;display:none}
  .foot{font-size:12px;color:#71717A;text-align:center;margin-top:4px}
</style>
</head>
<body>
<div class="card">
  <div class="brand"><span class="dot"></span>TrueMem · 真忆母仓</div>
  <h1 id="lgTitle">登录私人记忆母仓</h1>
  <p id="lgSub" class="sub">端到端加密传输 · HttpOnly 安全会话 · 数据归本人主权管理</p>
  <div id="lgTabs" class="tabs">
    <button type="button" class="tab active" id="tabPw" onclick="setMode('pw')">账号密码登录</button>
    <button type="button" class="tab" id="tabTok" onclick="setMode('tok')">boss 钥匙登录</button>
  </div>
  <div id="lgErr" class="err"></div>
  <div id="panePw" style="display:flex;flex-direction:column;gap:10px">
    <div><label>用户名</label><input id="lgUser" autocomplete="username" placeholder="请输入管理员账号"></div>
    <div><label>密码</label><input id="lgPass" type="password" autocomplete="current-password" placeholder="请输入密码"></div>
    <button type="button" id="lgSubmitBtn" onclick="doLogin()">登录母仓</button>
  </div>
  <div id="paneTok" style="display:none;flex-direction:column;gap:10px">
    <div><label>boss 独立钥匙</label><input id="lgToken" type="password" placeholder="粘贴 boss 钥匙（tm_...）"></div>
    <button type="button" onclick="doLogin()">用钥匙登录</button>
  </div>
  <div class="foot">团队成员与外部 AI 助手？前往 <a href="/relay" style="color:#18181B;text-decoration:none;border-bottom:1px solid #D4D4D8;padding-bottom:1px;">团队协作页</a></div>
</div>
<script>
let mode = 'pw';
let needsSetup = false;
function setMode(m) {
  mode = m;
  showErr('');
  document.getElementById('panePw').style.display = m === 'pw' ? 'flex' : 'none';
  document.getElementById('paneTok').style.display = m === 'tok' ? 'flex' : 'none';
  document.getElementById('tabPw').classList.toggle('active', m === 'pw');
  document.getElementById('tabTok').classList.toggle('active', m === 'tok');
}
function showErr(msg) {
  const el = document.getElementById('lgErr');
  el.textContent = msg || '';
  el.style.display = msg ? 'block' : 'none';
}
async function init() {
  try {
    const r = await fetch('/api/auth/status');
    const d = await r.json();
    if (d.needs_setup) {
      needsSetup = true;
      document.getElementById('lgTitle').textContent = '首次启封 · 设置管理员密码';
      document.getElementById('lgSub').textContent = '这是全新的 TrueMem 母仓实例，请设置您的专属管理员账号与密码（至少 8 位，PBKDF2 加盐本地封存）。';
      document.getElementById('lgTabs').style.display = 'none';
      document.getElementById('lgSubmitBtn').textContent = '完成初始化并进入母仓';
    }
  } catch (_) {}
}
async function doLogin() {
  showErr('');
  try {
    const url = needsSetup ? '/api/auth/setup' : '/api/auth/login';
    const body = mode === 'tok'
      ? { token: document.getElementById('lgToken').value.trim() }
      : { username: document.getElementById('lgUser').value.trim(), password: document.getElementById('lgPass').value };
    const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    const d = await r.json();
    if (!r.ok || !d.ok) { showErr(d.error || '登录失败'); return; }
    window.location.href = '/';
  } catch (e) { showErr('网络异常：' + e.message); }
}
document.addEventListener('keydown', (e) => { if (e.key === 'Enter') doLogin(); });
init();
</script>
</body>
</html>
"""
