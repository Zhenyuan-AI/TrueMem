#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
MyLifeOS M2 通用强 PII 与凭据脱敏零件 (pii_sanitizer.py)
纯 Python 3.12+ 标准库实现，零第三方依赖，源码零个人姓名/用户名/业务词/固定盘符硬编码。

设计目标（高召回凭据拦截 + 零误伤工程数字）：
1. 高危凭据不可逆打码：
   - 多行 PEM 私钥块 (-----BEGIN ... PRIVATE KEY-----)
   - JWT 令牌 (eyJ...eyJ...)
   - 常见云厂商与平台 API Key / Token 前缀 (sk-/ghp_/github_pat_/AIza/xox/AKIA/LTAI/AKID/sbp_/re_/vcp_/npm_/pypi-)
   - 数据库/代理 URI 内联密码 (postgres://user:PASS@host, redis://:PASS@host 等)
   - HTTP Authorization / Cookie 头与通用 .env 敏感键值赋值
2. 个人敏感信息 (PII) 精准校验脱敏（防误伤时间戳、订单号、Snowflake ID）：
   - 18 位中国大陆居民身份证号：省码(11~65) + 合法出生日期(1900~2030) + GB 11643-1999 Mod-11-2 校验码
   - 银行卡号：ISO 7812 BIN 前缀(62/4/51-55/2221-2720/34/37) + 长度 + Luhn 校验 + 负上下文过滤
   - 中国大陆手机号：严格边界(非标识符子串) + 剔除占位测试号
   - 个人邮箱：保留技术白名单(git@github.com / example.com / noreply / npm scope)
3. 运行时动态本机路径与用户名脱敏：自动替换为 %USERPROFILE% / [USER]，零源码硬编码。
4. 内置审计探针 audit_text_for_leaks()，供 Vault、契约文件与 SQLite 无损库自检复用。
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

WRONG_HOMOPHONE = "\u5e08\u5085"
CANONICAL_TERM = "\u5e08\u7236"

# ---- 1. 多行 PEM 私钥与 JWT ----
PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.MULTILINE,
)

JWT_RE = re.compile(
    r"(?<![A-Za-z0-9_-])(eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})(?![A-Za-z0-9_-])"
)

# ---- 2. 高危平台与云厂商凭据前缀 ----
VENDOR_SECRET_RES: list[tuple[str, re.Pattern[str]]] = [
    ("truemem_key", re.compile(r"(?<![A-Za-z0-9_-])(tm_[A-Za-z0-9_-]{8,})(?![A-Za-z0-9_-])")),
    ("truegrid_key", re.compile(r"(?<![A-Za-z0-9_-])(tg_(?:admin|pool)_[A-Za-z0-9_-]{8,})(?![A-Za-z0-9_-])")),
    ("sk_key", re.compile(r"(?<![A-Za-z0-9_-])(sk-(?:proj-|ant-|live-|test-)?[A-Za-z0-9_-]{16,})(?![A-Za-z0-9_-])")),
    ("gh_token", re.compile(r"(?<![A-Za-z0-9_-])((?:gh[pousr]_[A-Za-z0-9]{18,}|github_pat_[A-Za-z0-9_]{22,}))(?![A-Za-z0-9_-])")),
    ("google_key", re.compile(r"(?<![A-Za-z0-9_-])(AIza[0-9A-Za-z_-]{20,})(?![A-Za-z0-9_-])")),
    ("slack_token", re.compile(r"(?<![A-Za-z0-9_-])(xox[baprs]-[A-Za-z0-9-]{12,})(?![A-Za-z0-9_-])")),
    ("aws_key", re.compile(r"(?<![A-Za-z0-9_-])(AKIA[0-9A-Z]{16})(?![A-Za-z0-9_-])")),
    ("aliyun_key", re.compile(r"(?<![A-Za-z0-9_-])(LTAI[A-Za-z0-9]{16,24})(?![A-Za-z0-9_-])")),
    ("tencent_key", re.compile(r"(?<![A-Za-z0-9_-])(AKID[A-Za-z0-9]{20,40})(?![A-Za-z0-9_-])")),
    ("supabase_key", re.compile(r"(?<![A-Za-z0-9_-])(sbp_[A-Za-z0-9]{24,})(?![A-Za-z0-9_-])")),
    ("resend_key", re.compile(r"(?<![A-Za-z0-9_-])(re_[A-Za-z0-9]{20,})(?![A-Za-z0-9_-])")),
    ("vercel_token", re.compile(r"(?<![A-Za-z0-9_-])(vcp_[A-Za-z0-9]{20,})(?![A-Za-z0-9_-])")),
    ("npm_token", re.compile(r"(?<![A-Za-z0-9_-])(npm_[A-Za-z0-9]{20,})(?![A-Za-z0-9_-])")),
    ("pypi_token", re.compile(r"(?<![A-Za-z0-9_-])(pypi-[A-Za-z0-9_-]{30,})(?![A-Za-z0-9_-])")),
]

# ---- 3. URI 内联密码与 HTTP 敏感头 ----
URI_CRED_RE = re.compile(
    r"((?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis|rediss|amqp|amqps|socks5h?|https?)://[^/\s:@\"']{1,64}:)([^@\s\"']{4,})(@)",
    re.IGNORECASE,
)

AUTH_HEADER_RE = re.compile(
    r"(?i)((?:Authorization|Proxy-Authorization)\s*[:=]\s*[\"']?(?:Bearer|Basic|Token)\s+)([A-Za-z0-9._~+/=-]{12,})"
)

COOKIE_HEADER_RE = re.compile(
    r"(?i)((?:Set-)?Cookie\s*[:=]\s*[\"']?)([^\"'\r\n]{16,})"
)

# ---- 4. 通用 .env / 配置文件敏感赋值 ----
PLACEHOLDER_SUBSTRINGS = (
    "redacted", "your_", "your-", "<your", "placeholder", "example",
    "changeme", "replace_me", "xxxx", "****", "process.env",
    "os.environ", "os.getenv", "getenv(", "environ.get", "${", "{{",
    "test_key", "dummy", "sample", "not_set", "undefined", "null", "none",
)

KV_ASSIGN_RE = re.compile(
    r"""(?im)((?:^[\s]*?(?:export\s+)?|(?<![A-Za-z0-9_]))["']?[A-Z0-9_]*?(?:API[_-]?KEY|APIKEY|APP[_-]?SECRET|SECRET[_-]?KEY|ACCESS[_-]?KEY|PRIVATE[_-]?KEY|AUTH[_-]?TOKEN|BOT[_-]?TOKEN|SERVICE[_-]?ROLE[_-]?KEY|WEBHOOK[_-]?SECRET|DB[_-]?PASSWORD|DATABASE[_-]?PASSWORD|PASSWD|PASSWORD|DSN)["']?\s*[:=]\s*["']?)([^"'\s#,;\r\n]{8,})"""
)

# ---- 5. 精准 PII 规则（身份证 / 银行卡 / 手机 / 邮箱） ----
VALID_PROVINCE_CODES = {
    "11", "12", "13", "14", "15",
    "21", "22", "23",
    "31", "32", "33", "34", "35", "36", "37",
    "41", "42", "43", "44", "45", "46",
    "50", "51", "52", "53", "54",
    "61", "62", "63", "64", "65",
    "71", "81", "82",
}
ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
ID_CHECK_MAP = "10X98765432"

CN_ID_RE = re.compile(r"(?<![0-9A-Za-z_-])([1-8]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx])(?![0-9A-Za-z_-])")

CARD_CANDIDATE_RE = re.compile(r"(?<![0-9A-Za-z_.-])(\d{15,19})(?![0-9A-Za-z_.-])")
CARD_NEG_CONTEXT_RE = re.compile(
    r"(?i)(?:timestamp|created_at|updated_at|modified|mtime|epoch|order[_-]?id|trade[_-]?no|out_trade_no|trace[_-]?id|span[_-]?id|request[_-]?id|session[_-]?id|message[_-]?id|msg[_-]?id|snowflake|chat_id|user_id|uid|pid|run_id|job_id|build_id|commit|hash|sha|uuid|订单|单号|流水号|时间戳)[\s\"':=_-]{0,12}$"
)

CN_MOBILE_RE = re.compile(r"(?<![0-9A-Za-z_.-])((?:\+?86[-\s]?)?(1[3-9]\d{9}))(?![0-9A-Za-z_.-])")
DUMMY_MOBILES = {"13800138000", "13900139000", "13000000000", "18888888888", "13333333333", "15000000000"}

EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-/])([A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{2,120}\.[A-Za-z]{2,16})(?![A-Za-z0-9._%+-])")
EMAIL_ALLOW_DOMAINS = (
    "example.com", "example.org", "example.net", "localhost", "test.com", "invalid",
    "users.noreply.github.com", "noreply.github.com", "github.com",
)
EMAIL_ALLOW_PREFIXES = ("git@", "noreply@", "no-reply@", "support@", "info@", "admin@", "bot@", "dependabot@")

# 敏感文件名黑名单（用于 agent_traces 策略拦截）
SENSITIVE_FILE_HINTS = (
    ".env", "secret", "credential", "id_rsa", "id_ed25519", ".pem", ".key", ".p12", ".pfx", "auth.json", "winscp.ini",
)


def mask_secret(val: str) -> str:
    """不可逆打码：保留最多前 3 后 2 位，阻断正则误报与人工还原。"""
    s = (val or "").strip().strip("\"'`")
    if len(s) <= 8:
        return "****"
    return f"{s[:3]}****{s[-2:]}"


def is_placeholder_value(val: str) -> bool:
    low = (val or "").strip().lower()
    if not low or len(set(low)) <= 2:
        return True
    if any(h in low for h in PLACEHOLDER_SUBSTRINGS):
        return True
    if low.startswith(("http://localhost", "http://127.0.0.1")):
        return True
    return False


def is_valid_cn_id(code: str) -> bool:
    """GB 11643-1999 18位身份证校验：省码 + 真实日期 + Mod-11-2 校验位。"""
    if len(code) != 18:
        return False
    if code[:2] not in VALID_PROVINCE_CODES:
        return False
    try:
        year = int(code[6:10])
        month = int(code[10:12])
        day = int(code[12:14])
        if not (1900 <= year <= 2030):
            return False
        dt.date(year, month, day)
    except ValueError:
        return False
    total = sum(int(code[i]) * ID_WEIGHTS[i] for i in range(17))
    expected = ID_CHECK_MAP[total % 11]
    return code[17].upper() == expected


def luhn_check(digits: str) -> bool:
    total = 0
    rev = digits[::-1]
    for i, ch in enumerate(rev):
        n = ord(ch) - 48
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return (total % 10) == 0


def is_valid_bank_card_bin(digits: str) -> bool:
    """ISO 7812 常见卡组织 BIN + 长度校验（拒绝任意随机长数字）。"""
    n = len(digits)
    # 银联 UnionPay: 62 开头，16~19 位
    if digits.startswith("62") and 16 <= n <= 19:
        return True
    # Visa: 4 开头，16 或 19 位
    if digits.startswith("4") and n in (16, 19):
        return True
    # MasterCard: 51-55 或 2221-2720 开头，16 位
    if n == 16:
        p2 = int(digits[:2])
        p4 = int(digits[:4])
        if (51 <= p2 <= 55) or (2221 <= p4 <= 2720):
            return True
    # Amex: 34 / 37 开头，15 位
    if n == 15 and digits[:2] in ("34", "37"):
        return True
    return False


def is_sensitive_path(path_str: str) -> bool:
    low = (path_str or "").lower()
    return any(h in low for h in SENSITIVE_FILE_HINTS)


def build_runtime_scrubbers(extra_names: list[str] | None = None) -> list[tuple[re.Pattern[str], str]]:
    """运行时动态构造本机路径与用户名脱敏器（零源码硬编码）。"""
    home_path = Path.home()
    home_win = str(home_path)
    home_posix = home_path.as_posix()
    home_name = home_path.name

    rules: list[tuple[re.Pattern[str], str]] = []
    for raw_p in dict.fromkeys([home_win.replace("\\", "\\\\"), home_win, home_posix]):
        if raw_p:
            rules.append((re.compile(re.escape(raw_p), re.IGNORECASE), "%USERPROFILE%"))

    candidates = [home_name] + list(extra_names or [])
    variants: list[str] = []
    for cand in candidates:
        c = (cand or "").strip()
        if c and len(c) >= 2 and any(ord(ch) > 127 for ch in c):
            variants.append(c)
            if len(c) >= 3:
                variants.append(c[-2:])
                variants.append(c[:2])
    for v in dict.fromkeys(variants):
        rules.append((re.compile(re.escape(v)), "[USER]"))
    return rules


DEFAULT_RUNTIME_SCRUBBERS = build_runtime_scrubbers()


def _redact_kv_match(m: re.Match[str]) -> str:
    prefix, val = m.group(1), m.group(2)
    if is_placeholder_value(val):
        return m.group(0)
    # 排除函数调用、点号属性链 (如 self.config.secret_key) 与纯小写无数字变量名
    if any(ch in val for ch in ("(", ")", "[", "]", "{", "}")) or any(ord(c) > 127 for c in val):
        return m.group(0)
    if re.fullmatch(r"[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)+", val):
        return m.group(0)
    if re.fullmatch(r"[a-z_]{4,24}", val):
        return m.group(0)
    return f"{prefix}{mask_secret(val)}"


def _redact_cn_id_match(m: re.Match[str]) -> str:
    code = m.group(1)
    if not is_valid_cn_id(code):
        return code
    return f"{code[:4]}**********{code[-4:]}"


def _redact_card_match(text: str, m: re.Match[str]) -> str:
    digits = m.group(1)
    if not is_valid_bank_card_bin(digits) or not luhn_check(digits):
        return digits
    ctx_before = text[max(0, m.start() - 40) : m.start()]
    if CARD_NEG_CONTEXT_RE.search(ctx_before):
        return digits
    return f"{digits[:4]}****{digits[-4:]}"


def _redact_mobile_match(m: re.Match[str]) -> str:
    full = m.group(1)
    digits = m.group(2)
    if digits in DUMMY_MOBILES or len(set(digits)) <= 2:
        return full
    prefix = full[: len(full) - len(digits)]
    return f"{prefix}{digits[:3]}****{digits[-4:]}"


def _redact_email_match(text: str, m: re.Match[str]) -> str:
    addr = m.group(1)
    low = addr.lower()
    # 跳过类似 git@github.com:org/repo 的 SSH Git 远程地址
    if m.end() < len(text) and text[m.end()] == ":":
        return addr
    if low.startswith(EMAIL_ALLOW_PREFIXES):
        return addr
    domain = low.split("@", 1)[1]
    if domain in EMAIL_ALLOW_DOMAINS or domain.endswith(".noreply.github.com") or domain.endswith(".example.com"):
        return addr
    local_part, raw_domain = addr.split("@", 1)
    masked_local = (local_part[0] + "***") if len(local_part) > 1 else "***"
    return f"{masked_local}@{raw_domain}"


# 银行卡安全码（直接相邻 / 同句非相邻 / 倒装表述）
CARD_CVV_DIRECT_RE = re.compile(
    r"""((?:cvv2?|cvc2?|安全码)(?:码|号|\s*code)?[\s"'`“”‘’:=：=\-（(]*?(?:为|是|is|=|:|：)?[\s"'`“”‘’:=：=\-（(]*)(\d{3,5})(?![\d\-./年])""",
    re.I,
)
CARD_CVV_REV_RE = re.compile(
    r"""(?<![A-Za-z0-9\-./])(\d{3,4})(\s*[（(]?\s*(?:cvv2?|cvc2?|安全码)\b|\s*(?:是|为)\s*(?:cvv2?|cvc2?|安全码))""",
    re.I,
)
_CVV_LINE_CUE_RE = re.compile(r"(?:cvv2?|cvc2?|安全码)", re.I)
_CVV_INDIRECT_NUM_RE = re.compile(
    r"""((?:记忆里是|记得是|好像是|填的|填写|输入|输了|改成|改为|背面是|尾号|是|为|was|is|entered)[\s"'`“”‘’:=：=\-（(]*)(\d{3,4})(?![\d年\-./:%次条行个页单秒分]|px|ms|mb|kb|gb)""",
    re.I,
)
_CVV_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")


def _redact_cvv_text(text: str) -> str:
    if not _CVV_LINE_CUE_RE.search(text):
        return text
    lines = text.splitlines(keepends=True)
    changed = False
    for idx, line in enumerate(lines):
        if not _CVV_LINE_CUE_RE.search(line):
            continue
        new_line = CARD_CVV_DIRECT_RE.sub(r"\1***", line)
        new_line = CARD_CVV_REV_RE.sub(r"***\2", new_line)

        def _indirect_repl(m: re.Match[str]) -> str:
            digits = m.group(2)
            if _CVV_YEAR_RE.match(digits):
                return m.group(0)
            prefix_ctx = new_line[max(0, m.start() - 12) : m.start()].lower()
            if any(k in prefix_ctx for k in ("端口", "port", "行号", "line", "版本", "version", "status", "http")):
                return m.group(0)
            return f"{m.group(1)}***"

        new_line = _CVV_INDIRECT_NUM_RE.sub(_indirect_repl, new_line)
        if new_line != line:
            lines[idx] = new_line
            changed = True
    return "".join(lines) if changed else text


def _has_cvv_leak(text: str) -> bool:
    return _redact_cvv_text(text) != text


def sanitize_text(
    text: str,
    *,
    scrubbers: list[tuple[re.Pattern[str], str]] | None = None,
    redact_pii: bool = True,
    fix_homophone: bool = False,
) -> str:
    """对任意文本执行全套凭据 + 精准 PII + 运行时本机路径脱敏。"""
    if not text:
        return ""
    out = str(text)

    # 1. 多行 PEM 私钥
    if "PRIVATE KEY-----" in out:
        out = PEM_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", out)

    # 2. JWT
    if "eyJ" in out:
        out = JWT_RE.sub(lambda m: f"eyJ****{m.group(1)[-4:]}", out)

    # 3. 平台/云厂商前缀密钥
    for _, pat in VENDOR_SECRET_RES:
        out = pat.sub(lambda m: mask_secret(m.group(1)), out)

    # 4. URI 内联密码、HTTP Authorization & Cookie
    if "://" in out:
        out = URI_CRED_RE.sub(lambda m: f"{m.group(1)}****{m.group(3)}", out)
    if "Authorization" in out or "authorization" in out:
        out = AUTH_HEADER_RE.sub(lambda m: f"{m.group(1)}{mask_secret(m.group(2))}", out)
    if "Cookie" in out or "cookie" in out:
        out = COOKIE_HEADER_RE.sub(lambda m: f"{m.group(1)}[REDACTED_COOKIE]", out)

    # 5. 通用 .env / 配置赋值与银行卡安全码（始终拦截，含直接/非相邻/倒装变体）
    out = KV_ASSIGN_RE.sub(_redact_kv_match, out)
    out = _redact_cvv_text(out)

    # 6. 精准 PII（身份证 / 银行卡 / 手机号 / 邮箱）
    if redact_pii:
        out = CN_ID_RE.sub(_redact_cn_id_match, out)
        out = CARD_CANDIDATE_RE.sub(lambda m: _redact_card_match(out, m), out)
        out = CN_MOBILE_RE.sub(_redact_mobile_match, out)
        if "@" in out:
            out = EMAIL_RE.sub(lambda m: _redact_email_match(out, m), out)

    # 7. 运行时本机路径与用户名动态替换
    active_scrubbers = DEFAULT_RUNTIME_SCRUBBERS if scrubbers is None else scrubbers
    for pat, repl in active_scrubbers:
        out = pat.sub(repl, out)

    # 8. 用字规范
    if fix_homophone and WRONG_HOMOPHONE in out:
        out = out.replace(WRONG_HOMOPHONE, CANONICAL_TERM)

    return out


def audit_text_for_leaks(text: str, check_username: bool = True) -> list[dict[str, str]]:
    """自检探针：扫描文本是否残留未脱敏的高危凭据、PEM、JWT 或本机用户名。"""
    if not text:
        return []
    hits: list[dict[str, str]] = []
    if PEM_BLOCK_RE.search(text):
        hits.append({"kind": "pem_private_key", "sample": "-----BEGIN ... PRIVATE KEY-----"})
    if JWT_RE.search(text):
        m = JWT_RE.search(text)
        hits.append({"kind": "jwt_token", "sample": mask_secret(m.group(1)) if m else "eyJ****"})
    for label, pat in VENDOR_SECRET_RES:
        m = pat.search(text)
        if m:
            hits.append({"kind": label, "sample": mask_secret(m.group(1))})
    for m in URI_CRED_RE.finditer(text):
        if not is_placeholder_value(m.group(2)):
            hits.append({"kind": "uri_inline_password", "sample": "scheme://user:****@"})
            break
    if _has_cvv_leak(text):
        hits.append({"kind": "card_cvv", "sample": "CVV:***"})
    if check_username:
        home_name = Path.home().name
        if home_name and len(home_name) >= 2 and any(ord(c) > 127 for c in home_name):
            if home_name in text:
                hits.append({"kind": "local_username", "sample": "[LOCAL_USERNAME]"})
    return hits


if __name__ == "__main__":
    import json
    import sys

    sample = sys.stdin.read() if not sys.stdin.isatty() else ""
    if sample:
        cleaned = sanitize_text(sample)
        print(cleaned)
    else:
        print(json.dumps({"status": "PII_SANITIZER_READY", "rules": len(VENDOR_SECRET_RES)}, ensure_ascii=False))
