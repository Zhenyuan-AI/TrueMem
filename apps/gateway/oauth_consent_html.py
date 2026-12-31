#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OAuth 2.1 Consent Page HTML Template (apps/gateway/oauth_consent_html.py).

Explicitly requires short-lived one-time approval codes (pairing code, signed release,
or RFC-6238 TOTP) and prohibits entering long-lived master keys.
"""

from __future__ import annotations

OAUTH_CONSENT_PAGE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>TrueMem · OAuth 2.1 授权接入</title><style>
*{box-sizing:border-box}body{margin:0;min-height:100dvh;display:flex;align-items:center;justify-content:center;padding:20px;background:#F7F5F0;color:#2B2520;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
.card{width:100%;max-width:460px;background:#FDFCF9;border:1px solid #DCD7CC;border-radius:18px;padding:24px;box-shadow:0 16px 40px rgba(43,37,32,.08)}
h1{margin:0 0 6px;font-size:20px}p{margin:0 0 14px;font-size:13px;color:#5F5E5B;line-height:1.55}
label{display:block;font-size:12px;color:#5F5E5B;margin:10px 0 4px;font-weight:600}
input,select{width:100%;padding:9px 11px;border-radius:10px;border:1px solid #D5CBB8;background:#fff;font-size:13.5px}
.checks{display:flex;flex-wrap:wrap;gap:10px;margin:8px 0;font-size:13px}.checks label{display:inline-flex;align-items:center;gap:5px;margin:0;font-weight:400}.checks input{width:auto}
button{width:100%;margin-top:14px;padding:11px;border:0;border-radius:10px;background:#C83E2B;color:#fff;font-size:14px;font-weight:600;cursor:pointer}
.err{background:#FDECEC;color:#C83E2B;padding:8px 10px;border-radius:8px;font-size:12.5px;margin-bottom:10px}
</style></head><body><form class="card" method="POST" action="/oauth/authorize">
<h1>授权外部 AI 接入 TrueMem 母仓</h1>
<p>客户端 <strong>__CLIENT__</strong> 请求通过 OAuth 2.1 (PKCE) 接入。请为其分配独立员工代号与最小权限：</p>
__ERR__
<input type="hidden" name="client_id" value="__CID__">
<input type="hidden" name="redirect_uri" value="__RURI__">
<input type="hidden" name="state" value="__STATE__">
<input type="hidden" name="code_challenge" value="__CHAL__">
<input type="hidden" name="code_challenge_method" value="__CMETH__">
<label>员工代号（专属工作区名称）*</label><input name="agent_name" required placeholder="如 claude-mobile / agent-alpha">
<label>所属部门（可选）</label><input name="department" placeholder="如 产品研发 / 内容运营">
<label>岗位职级</label><select name="tier"><option value="executor">执行员工（仅领单/提异常）</option><option value="reviewer">验收协调岗（可验收/派子单）</option><option value="coordinator">总管协调席（全局视野/统筹协调）</option></select>
<label>开通通道（默认本人工作区读写 + 工单）</label>
<div class="checks">
  <label><input type="checkbox" name="scope" value="memory:read" checked> 读本人工作区</label>
  <label><input type="checkbox" name="scope" value="memory:write" checked> 同步写入</label>
  <label><input type="checkbox" name="scope" value="ticket:access" checked> 专属工单</label>
  <label><input type="checkbox" name="scope" value="relay:access"> 团队通讯</label>
</div>
<label>老板一次性授权码（短期配对码 / 签名放行码 / TOTP 动态码，严禁填主钥匙）*</label><input type="password" name="boss_secret" required placeholder="输入一次性授权码以批准接入">
<button type="submit">批准接入并返回应用</button>
</form></body></html>"""
