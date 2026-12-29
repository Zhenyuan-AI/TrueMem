#!/usr/bin/env python3
# -*- coding: utf-8 -*-
r"""
通用原生 Obsidian 记忆库与本机资产图谱 Upsert 增量同步引擎 (sync_to_obsidian_vault.py — V2.2)
纯 Python 3.12+ 标准库实现，零第三方依赖，源码零个人/业务/路径硬编码。

核心升级（V2.2 商业级增量扩张，不拆旧屋）：
1. 默认 Upsert 增量模式（保留 --clean 显式重建）：
   - 借助 ArchiveStore.vault_nodes 记录 (node_key -> 不可变 rel_path, content_sha256)；
   - 内容哈希一致且磁盘文件存在时 0 次磁盘写入（彻底杜绝 Obsidian 重建索引风暴）；
   - 已创建节点的 rel_path 永久锁定，防止跨日增量更新导致双链断裂。
2. 专题聚簇注册表冻结 (knowledge/topic_cluster_registry.json)：
   - 过滤通用提示词/派工噪音碎片（零业务词硬编码）；
   - 已有合法专题永久固定，新涌现的高频专题平滑追加，不重排旧专题名。
3. Tier-0 无损原文桥接：
   - 所有对话与外引卡 Frontmatter 新增 archive_session_id，文末附按需下钻提示；
   - 严格保持原有 7 大客观目录 (00~06) + 99_用户手写笔记/，绝不混入 Dream/运维记忆，确保 M4 盲测零剧透。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import shutil
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import archive_store as astore  # noqa: E402
import pii_sanitizer as pii  # noqa: E402

DEFAULT_CORPUS_JSON = REPO_ROOT / "knowledge" / "raw_corpus.json"
DEFAULT_GRAPH_JSON = REPO_ROOT / "knowledge" / "graph" / "mind_graph.json"
DEFAULT_PC_AUDIT_JSON = REPO_ROOT / "knowledge" / "pc_audit" / "pc_audit_raw.json"
DEFAULT_DB_PATH = astore.DEFAULT_DB_PATH
DEFAULT_REGISTRY_JSON = REPO_ROOT / "knowledge" / "topic_cluster_registry.json"
DEFAULT_VAULT_DIR = REPO_ROOT / "vault"

EXCLUDED_META_PLATFORMS = {"Local Docs", "Local PC Audit", "Local Skills"}
EXCLUDED_META_PATH_HINTS = (
    "00_ceo_rules",
    "01_profile",
    "04_open_loops",
    "05_decision_log",
    "06_ecosystem_blueprint",
    "00_full_understanding",
    "_graph_overview",
    "pc_audit",
)

EXTERNAL_BUCKETS = {"NotebookLM", "Drive & Keep & YouTube"}
EXTERNAL_PLATFORMS = {"Google Keep", "Google Drive", "Google AI Studio", "YouTube"}

# 通用中英文功能词与技术/派工模板噪音词（零个人/业务硬编码）
GENERIC_STOPWORDS = {
    "如何", "怎么", "什么", "为什么", "可以", "能否", "是否", "一下", "一个", "这个", "那个", "这些", "那些",
    "我们", "你们", "他们", "自己", "现在", "目前", "今天", "刚才", "之前", "以后", "需要", "应该", "进行",
    "实现", "使用", "通过", "关于", "对于", "如果", "因为", "所以", "但是", "然后", "或者", "以及", "已经",
    "问题", "方法", "方式", "方案", "建议", "分析", "总结", "整理", "排查", "检查", "测试", "生成", "提取",
    "处理", "修改", "更新", "创建", "构建", "设计", "开发", "运行", "配置", "安装", "下载", "导入", "导出",
    "记录", "汇总", "对话", "会话", "摘要", "延伸", "探讨", "合集", "片段", "议题", "拆卡", "增量", "定时",
    "执行", "任务", "流程", "步骤", "规范", "标准", "规则", "系统", "工具", "文件", "目录", "路径", "数据",
    "内容", "信息", "文档", "报告", "清单", "列表", "平台", "账号", "项目", "产品", "功能", "模块", "接口",
    "脚本", "代码", "页面", "界面", "版本", "环境", "本地", "电脑", "手机", "帮我", "请问", "你好", "谢谢",
    "工程", "运维", "自动", "自动化", "工作", "工作区", "笔记", "知识", "资料", "根据", "以下", "后续",
    "直接", "全部", "核心", "主要", "相关", "具体", "当前", "包括", "折叠", "合并", "保留", "原始", "派工",
    "子代理", "代理", "助手", "规划", "管理", "优化", "修复", "升级", "重构", "部署", "启动", "连接", "同步",
    "检索", "查询", "扫描", "清理", "备份", "迁移", "恢复", "验证", "审核", "对比", "评估", "梳理", "盘点",
    "开始今日", "今日", "每天", "每日", "每周", "作为", "理派工", "理派工记", "派工记", "派工记录",
    "严禁", "严禁动工", "动工", "子代理派", "认领", "认领待命", "待命", "询问", "询问编号", "编号",
    "作为现实", "现实", "用思想链", "思想链", "晚间工具", "晚间", "默认", "继续", "确认", "完成", "开始",
    "the", "and", "for", "with", "that", "this", "from", "have", "your", "into", "using", "about", "what",
    "how", "can", "will", "not", "are", "was", "were", "all", "new", "use", "get", "set", "run", "add",
    "file", "files", "data", "code", "json", "html", "text", "list", "user", "chat", "session", "prompt",
    "plan", "task", "work", "local", "tool", "tools", "system", "agent", "agents", "model", "models",
    "deepseek", "gemini", "apps", "mode", "memorysql", "workbuddy", "codex", "openclaw", "antigravity",
    "dsh", "zstd", "subagents", "memories", "takeout", "notebooklm", "prompted", "unknown", "none",
    "userprofile", "content", "workspace", "main", "follow", "time", "read", "write", "you", "http", "https",
    "true", "false", "null", "src", "app", "api", "cli", "git", "dir", "path", "name", "type", "date",
    "title", "summary", "detail", "step", "part", "item", "node", "card", "note", "line", "yaml", "bash",
    "windows", "python", "script", "error", "fix", "check", "test", "build", "init", "docs", "readme",
    "cron", "previous", "summa", "worker", "automation", "scheduled", "qoder",
    "analyze", "cleared", "teammate", "teammate-message", "user_query", "query", "feed", "status",
    "output", "input", "default", "project", "projects", "update", "report", "review", "audit", "debug",
}

ZH_GLUE_CHARS = set("的了是我你他她它在有不没也都就很太吗呢啊吧这那把被给让从到和与或但而并要会能想看说做来去上下里中后前已将对为以之其只再又还更最每各某")

GENERIC_DIR_SEGMENTS = {
    "users", "user", "desktop", "documents", "downloads", "appdata", "roaming", "local", "programs",
    "program files", "program files (x86)", "program file", "temp", "tmp", "cache", "logs", "log",
    "projects", "sessions", "inbox", "output", "backups", "backup", "archive", "data", "brain",
    "takeout", "my activity", "sources", "artifacts", "notes", "chat history", "default-workspace",
    "workbuddy", "memorysql", "deepseek", "openclaw", "codex", "antigravity", "dsh", "claude",
}

INVALID_FILENAME_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')
CHINESE_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]{2,6}")
ASCII_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+-]{2,18}")
DATE_PREFIX_RE = re.compile(r"^(?:automation-)?20\d{2}[-_]\d{2}", re.IGNORECASE)


def sanitize_output(text: str) -> str:
    return pii.sanitize_text(text)


def safe_filename(name: str, max_len: int = 48, suffix_hash: str = "") -> str:
    clean = INVALID_FILENAME_RE.sub("_", sanitize_output(name)).strip(" ._")
    clean = re.sub(r"\s+", " ", clean)
    clean = re.sub(r"_+", "_", clean)
    if not clean:
        clean = "item"
    if len(clean) > max_len:
        clean = clean[:max_len].rstrip(" ._")
    if suffix_hash:
        return f"{clean}_{suffix_hash}"
    return clean


def yaml_escape(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    s = sanitize_output(str(val or "")).replace("\r", " ").replace("\n", " ").strip()
    s = s.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{s}"'


def render_frontmatter(fields: dict[str, Any]) -> str:
    lines = ["---"]
    for k, v in fields.items():
        if isinstance(v, list):
            if not v:
                lines.append(f"{k}: []")
            else:
                lines.append(f"{k}:")
                for item in v:
                    lines.append(f"  - {yaml_escape(item)}")
        else:
            lines.append(f"{k}: {yaml_escape(v)}")
    lines.append("---")
    return "\n".join(lines)


def is_external_node(node: dict[str, Any]) -> bool:
    if isinstance(node.get("is_external_upload"), bool):
        return node["is_external_upload"]
    sp = str(node.get("source_platform") or "")
    sb = str(node.get("source_bucket") or "")
    at = str(node.get("attr_tag") or "")
    if sb in EXTERNAL_BUCKETS or sp in EXTERNAL_PLATFORMS or sp.startswith("NotebookLM"):
        return True
    if "外部" in at or "NotebookLM" in at:
        return True
    return False


def is_excluded_meta_node(node: dict[str, Any]) -> bool:
    sp = str(node.get("source_platform") or "")
    if sp in EXCLUDED_META_PLATFORMS:
        return True
    for p in node.get("paths") or []:
        low_p = str(p).lower()
        if any(h in low_p for h in EXCLUDED_META_PATH_HINTS):
            return True
    return False


def normalize_month(date_str: str) -> str:
    m = re.match(r"(\d{4}-\d{2})", str(date_str or ""))
    return m.group(1) if m else "unknown"


def _is_valid_zh_topic(tok: str) -> bool:
    if len(tok) < 2 or len(tok) > 5:
        return False
    if tok in GENERIC_STOPWORDS:
        return False
    if tok[0] in ZH_GLUE_CHARS or tok[-1] in ZH_GLUE_CHARS:
        return False
    if sum(1 for c in tok if c in ZH_GLUE_CHARS) >= 2:
        return False
    return True


def extract_objective_terms(record: dict[str, Any], title_only: bool = False) -> list[str]:
    title = re.sub(r"^\[[^\]]+\]\s*", "", str(record.get("title") or ""))
    title = re.sub(r"\(\d+[场次条项]\)", "", title)
    summary = "" if title_only else str(record.get("summary") or "")[:240]
    text = f"{title} {summary}"
    terms: list[str] = []

    for p in record.get("paths") or []:
        parts = [seg.strip() for seg in re.split(r"[\\/]+", str(p)) if seg.strip()]
        for seg in reversed(parts):
            low = seg.lower()
            if low.endswith((".md", ".json", ".jsonl", ".zstd", ".html", ".py", ".js", ".zip", ".txt")):
                continue
            if low.startswith(("%", ".", "session-", "--")) or DATE_PREFIX_RE.match(low) or len(seg) <= 2 or ":" in seg:
                continue
            if low in GENERIC_DIR_SEGMENTS or low in GENERIC_STOPWORDS or low in ("ai mode", "gemini apps") or re.fullmatch(r"[0-9a-f-]{8,}", low) or len(seg) > 28:
                continue
            if any(ch in seg for ch in ("~", "{", "}")):
                continue
            terms.append(seg)
            break

    for m in ASCII_TOKEN_RE.findall(text):
        low = m.lower()
        if low in GENERIC_STOPWORDS or low.isdigit() or len(low) < 3 or len(low) > 20:
            continue
        if DATE_PREFIX_RE.match(low) or low.startswith("session-") or re.fullmatch(r"[0-9a-f-]{6,}", low):
            continue
        terms.append(m)

    for run in CHINESE_TOKEN_RE.findall(text):
        if len(run) <= 4:
            if _is_valid_zh_topic(run):
                terms.append(run)
        else:
            for n in (4, 3, 2):
                for i in range(0, len(run) - n + 1):
                    sub = run[i : i + n]
                    if _is_valid_zh_topic(sub):
                        terms.append(sub)
    return terms


def build_objective_topic_clusters(
    records: list[dict[str, Any]],
    registry_path: Path | None = None,
    *,
    reset_registry: bool = False,
    max_clusters: int = 36,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, str]]:
    """纯数据驱动客观聚簇 + 冻结注册表（已有合法专题永久锁定，防止双链漂移）。"""
    pinned: dict[str, str] = {}
    if registry_path and registry_path.exists() and not reset_registry:
        try:
            reg_data = json.loads(registry_path.read_text(encoding="utf-8"))
            for k, lbl in (reg_data.get("clusters") or {}).items():
                lk = str(k).lower().strip()
                if lk and lk not in GENERIC_STOPWORDS and not DATE_PREFIX_RE.match(lk):
                    pinned[lk] = str(lbl)
        except Exception:
            pinned = {}

    cand_df: Counter[str] = Counter()
    rec_terms: dict[str, set[str]] = {}
    display_form: dict[str, Counter[str]] = defaultdict(Counter)

    for r in records:
        rid = r["id"]
        t_terms = extract_objective_terms(r, title_only=True)
        for k in {t.lower() for t in t_terms}:
            cand_df[k] += 1
        for t in t_terms:
            display_form[t.lower()][t] += 1

        all_terms = extract_objective_terms(r, title_only=False)
        rec_terms[rid] = {t.lower() for t in all_terms}
        for t in all_terms:
            display_form[t.lower()][t] += 1

    total = max(len(records), 1)
    full_keys = {k: freq for k, freq in cand_df.items() if freq >= 3}
    candidates: list[tuple[float, str]] = []
    for k, freq in full_keys.items():
        if freq > total * 0.28 or len(k) < 2 or k in GENERIC_STOPWORDS or DATE_PREFIX_RE.match(k):
            continue
        if any(k != lk and k in lk and lfreq >= freq * 0.65 for lk, lfreq in full_keys.items()):
            continue
        len_bonus = 1.4 if len(k) >= 3 else 0.85
        score = freq * math.log(1.0 + total / (freq + 1.0)) * len_bonus
        candidates.append((score, k))
    candidates.sort(key=lambda x: -x[0])

    # 先保留已冻结的合法专题，再按统计得分追加新涌现专题
    chosen_keys: list[str] = list(pinned.keys())
    chosen_labels: dict[str, str] = dict(pinned)
    for _, k in candidates:
        if k in chosen_labels:
            continue
        if any((k in ck or ck in k) for ck in chosen_keys):
            continue
        chosen_keys.append(k)
        chosen_labels[k] = display_form[k].most_common(1)[0][0]
        if len(chosen_keys) >= max_clusters:
            break

    clusters: dict[str, list[dict[str, Any]]] = defaultdict(list)
    rec_to_cluster: dict[str, str] = {}

    for r in records:
        rid = r["id"]
        tset = rec_terms.get(rid, set())
        title_low = str(r.get("title") or "").lower()
        best_k = None
        best_sc = 0.0
        for k in chosen_keys:
            if k in tset:
                sc = (3.5 if k in title_low else 1.0) + math.log(1.0 + total / (cand_df.get(k, 1) + 1.0))
                if sc > best_sc:
                    best_sc = sc
                    best_k = k
        cname = chosen_labels[best_k] if best_k else "其他独立记录"
        clusters[cname].append(r)
        rec_to_cluster[rid] = cname

    final_clusters: dict[str, list[dict[str, Any]]] = defaultdict(list)
    active_pinned: dict[str, str] = {}
    label_to_key = {v: k for k, v in chosen_labels.items()}
    for cname, rlist in clusters.items():
        if cname != "其他独立记录" and len(rlist) < 3 and label_to_key.get(cname, "") not in pinned:
            for r in rlist:
                final_clusters["其他独立记录"].append(r)
                rec_to_cluster[r["id"]] = "其他独立记录"
        else:
            final_clusters[cname].extend(rlist)
            if cname in label_to_key:
                active_pinned[label_to_key[cname]] = cname

    if registry_path:
        registry_path.parent.mkdir(parents=True, exist_ok=True)
        registry_path.write_text(
            json.dumps(
                {
                    "updated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "clusters": dict(sorted(active_pinned.items())),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    return dict(final_clusters), rec_to_cluster


def platform_folder_name(source_platform: str) -> str:
    sp = (source_platform or "Other").strip()
    low = sp.lower()
    if "deepseek" in low:
        return "DeepSeek"
    if "gemini" in low or "ai mode" in low:
        return "Google_Gemini"
    if "workbuddy" in low:
        return "WorkBuddy"
    if "dsh" in low:
        return "DSH"
    if "codex" in low:
        return "Codex"
    if "openclaw" in low:
        return "OpenClaw"
    if "antigravity" in low:
        return "Antigravity"
    if "memorysql" in low:
        return "MemorySQL_MultiAgent"
    return safe_filename(sp, max_len=24)


def clean_generated_dirs(vault_dir: Path) -> None:
    generated_dirs = [
        "00_索引与多维表",
        "01_专题记忆图谱",
        "02_外部上传资料隔离区",
        "03_时间线记忆链",
        "04_AI对话原生节点",
        "05_电脑资产图谱_C盘D盘",
        "06_敏感配置客观定位",
    ]
    for d in generated_dirs:
        p = vault_dir / d
        if p.exists():
            shutil.rmtree(p)
    for rf in ("00_Vault_Guide_For_Agents.md", "00_MCP_多模型接入配置示例.md"):
        rp = vault_dir / rf
        if rp.exists():
            rp.unlink()


class VaultUpsertWriter:
    """不可变路径 + 内容哈希门控写入器：未变更笔记 0 次磁盘写，杜绝 Obsidian 索引风暴。"""

    def __init__(self, vault_dir: Path, store: astore.ArchiveStore | None, *, clean: bool = False) -> None:
        self.vault_dir = vault_dir
        self.store = store
        self.manifest: dict[str, dict[str, Any]] = {}
        if store is not None:
            if clean:
                store.conn.execute("DELETE FROM vault_nodes")
                store.commit()
            else:
                self.manifest = store.get_all_vault_nodes()
        self.written = 0
        self.skipped = 0

    def resolve_rel_path(self, node_key: str, proposed_rel_path: str) -> str:
        """若 node_key 已登记在不可变清单中，永远沿用旧路径（防双链断裂）。"""
        existing = self.manifest.get(node_key)
        if existing and existing.get("rel_path"):
            return str(existing["rel_path"])
        return proposed_rel_path

    def upsert(self, node_key: str, proposed_rel_path: str, content: str, node_type: str = "record") -> str:
        rel_path = self.resolve_rel_path(node_key, proposed_rel_path)
        sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
        target = self.vault_dir / rel_path
        existing = self.manifest.get(node_key)

        if existing and existing.get("content_sha256") == sha and target.exists():
            self.skipped += 1
            return rel_path

        # 兜底：即使无 manifest（如首次从 V1 迁移），若磁盘上已有完全一致的文件也跳过写盘
        if target.exists():
            try:
                disk_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                if disk_sha == sha:
                    self.skipped += 1
                    self._record(node_key, rel_path, sha, node_type)
                    return rel_path
            except OSError:
                pass

        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        self.written += 1
        self._record(node_key, rel_path, sha, node_type)
        return rel_path

    def _record(self, node_key: str, rel_path: str, sha: str, node_type: str) -> None:
        self.manifest[node_key] = {"node_key": node_key, "rel_path": rel_path, "content_sha256": sha, "node_type": node_type}
        if self.store is not None:
            self.store.set_vault_node(node_key, rel_path, sha, node_type=node_type)


def sync_vault(
    graph_json: Path,
    pc_audit_json: Path,
    vault_dir: Path,
    *,
    db_path: Path | None = DEFAULT_DB_PATH,
    registry_path: Path | None = DEFAULT_REGISTRY_JSON,
    clean: bool = False,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    vault_dir.mkdir(parents=True, exist_ok=True)
    if clean:
        clean_generated_dirs(vault_dir)

    # 始终保护用户手写笔记目录
    user_notes_dir = vault_dir / "99_用户手写笔记"
    user_notes_dir.mkdir(parents=True, exist_ok=True)
    readme_user = user_notes_dir / "README.md"
    if not readme_user.exists():
        readme_user.write_text(
            "# 用户手写笔记区\n\n本目录受同步脚本保护，运行 `--clean` 重建客观数据层时绝不会覆盖或删除此目录内的任何内容。\n",
            encoding="utf-8",
        )

    store = astore.ArchiveStore(db_path) if db_path is not None else None
    try:
        writer = VaultUpsertWriter(vault_dir, store, clean=clean)

        # 1. 读取并过滤原生对话/外引数据（零先验诊断剧透）
        graph_data = json.loads(graph_json.read_text(encoding="utf-8")) if graph_json.exists() else {"nodes": []}
        raw_l4 = [n for n in graph_data.get("nodes", []) if n.get("level") == 4]

        native_dialogues: list[dict[str, Any]] = []
        external_uploads: list[dict[str, Any]] = []
        excluded_meta_count = 0

        for n in raw_l4:
            if is_excluded_meta_node(n):
                excluded_meta_count += 1
                continue
            if is_external_node(n):
                external_uploads.append(n)
            else:
                native_dialogues.append(n)

        # 2. 客观专题聚簇（带冻结注册表，防双链漂移）
        topic_clusters, rec_to_cluster = build_objective_topic_clusters(
            native_dialogues,
            registry_path=registry_path,
            reset_registry=clean,
        )

        # 3. 电脑资产图谱磁盘目录卡
        pc_data = json.loads(pc_audit_json.read_text(encoding="utf-8")) if pc_audit_json.exists() else {}
        disk_asset_links: dict[str, str] = {}
        disk_cards_count = 0
        drive_children: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)

        dr = pc_data.get("drives_and_wechat", {})
        seen_disk_paths: set[str] = set()

        def _register_disk_card(drive_lbl: str, area: str, item: dict[str, Any]) -> None:
            nonlocal disk_cards_count
            raw_path = sanitize_output(str(item.get("path") or ""))
            if not raw_path or raw_path.lower() in seen_disk_paths:
                return
            if int(item.get("files", 0)) < 0:
                return
            seen_disk_paths.add(raw_path.lower())

            dname = sanitize_output(str(item.get("name") or Path(raw_path).name))
            h = hashlib.md5(raw_path.lower().encode("utf-8")).hexdigest()[:6]
            node_key = f"disk::{raw_path.lower()}"
            proposed_stem = safe_filename(f"磁盘_{drive_lbl.rstrip(':')}_{dname}", max_len=48, suffix_hash=h)
            proposed_rel = f"05_电脑资产图谱_C盘D盘/磁盘目录节点/{proposed_stem}.md"
            resolved_rel = writer.resolve_rel_path(node_key, proposed_rel)
            stem = Path(resolved_rel).stem

            disk_asset_links[dname.lower()] = stem
            drive_children[drive_lbl].append((stem, item))

            fm = render_frontmatter({
                "type": "disk_asset",
                "drive": drive_lbl,
                "area": area,
                "name": dname,
                "path": raw_path,
                "file_count": int(item.get("files", 0)),
                "file_count_truncated": bool(item.get("truncated", False)),
                "size_mb": float(item.get("size_mb", 0.0)),
                "last_modified": str(item.get("latest") or "-"),
                "is_external_upload": False,
                "pii_sanitized": True,
            })
            drive_hub = "C盘总览" if drive_lbl.upper().startswith("C") else ("D盘总览" if drive_lbl.upper().startswith("D") else f"{drive_lbl.rstrip(':')}盘总览")
            body = [
                fm,
                "",
                f"# {dname}",
                "",
                f"- **所属盘符**：[[{drive_hub}]] (`{drive_lbl}`)",
                f"- **所在区域**：`{area}`",
                f"- **客观路径**：`{raw_path}`",
                f"- **文件数量**：{item.get('files', 0)}{'+' if item.get('truncated') else ''}",
                f"- **占用体积**：{item.get('size_mb', 0.0)} MB",
                f"- **最近修改日期**：{item.get('latest', '-')}",
                "",
            ]
            writer.upsert(node_key, proposed_rel, "\n".join(body), node_type="disk_asset")
            disk_cards_count += 1

        for drv, entries in (dr.get("root_inventory") or {}).items():
            drv_lbl = drv.rstrip("\\")
            for e in entries:
                if float(e.get("size_mb", 0)) >= 0.5 or int(e.get("files", 0)) >= 5:
                    _register_disk_card(drv_lbl, f"{drv_lbl} 根目录", e)

        for area, entries in (dr.get("focus_stats") or {}).items():
            drv_lbl = "D:" if area.upper().startswith("D:") else "C:"
            for e in entries:
                if float(e.get("size_mb", 0)) >= 1.0 or int(e.get("files", 0)) >= 10:
                    _register_disk_card(drv_lbl, area, e)

        # 4. 写入 04_AI对话原生节点/（不可变路径 + archive_session_id 桥接）
        month_dialogues: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
        month_externals: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
        cluster_links: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
        cluster_disk_refs: dict[str, set[str]] = defaultdict(set)

        dialogue_notes_count = 0
        for r in native_dialogues:
            plat_folder = platform_folder_name(r.get("source_platform", ""))
            rid = str(r.get("id") or hashlib.md5(str(r.get("title")).encode()).hexdigest()[:10])
            archive_sid = str(r.get("archive_session_id") or rid)
            h = hashlib.md5(rid.encode("utf-8")).hexdigest()[:6]
            dstr = str(r.get("date_str") or "unknown")
            mstr = normalize_month(dstr)
            cname = rec_to_cluster.get(rid, "其他独立记录")
            cluster_stem = safe_filename(f"专题_{cname}", max_len=46)

            node_key = f"dialogue::{rid}"
            proposed_stem = safe_filename(f"{dstr}_{r.get('title', 'record')}", max_len=46, suffix_hash=h)
            proposed_rel = f"04_AI对话原生节点/{plat_folder}/{proposed_stem}.md"
            resolved_rel = writer.resolve_rel_path(node_key, proposed_rel)
            stem = Path(resolved_rel).stem

            matched_disks: list[str] = []
            for p in r.get("paths") or []:
                for seg in re.split(r"[\\/]+", str(p)):
                    lk = disk_asset_links.get(seg.lower())
                    if lk and lk not in matched_disks:
                        matched_disks.append(lk)
                        cluster_disk_refs[cname].add(lk)

            fm = render_frontmatter({
                "type": "dialogue_record",
                "record_id": rid,
                "archive_session_id": archive_sid,
                "source": str(r.get("source_platform") or ""),
                "source_bucket": str(r.get("source_bucket") or ""),
                "date": dstr,
                "month": mstr,
                "turns": int(r.get("turns", 1) or 1),
                "topic_cluster": cname,
                "is_external_upload": False,
                "pii_sanitized": True,
                "paths": [sanitize_output(str(p)) for p in (r.get("paths") or [])[:8]],
            })
            links_line = [f"[[{mstr}]]", f"[[{cluster_stem}]]"] + [f"[[{dk}]]" for dk in matched_disks[:4]]
            body = [
                fm,
                "",
                f"# {sanitize_output(str(r.get('title') or ''))}",
                "",
                f"- **时间节点**：{dstr} ｜ **来源平台**：`{sanitize_output(str(r.get('source_platform') or ''))}` ｜ **专题归属**：[[{cluster_stem}]]",
                f"- **关联节点**：{' · '.join(links_line)}",
                f"- **无损原文锚点**：`{archive_sid}`",
                "",
                "## 客观摘要",
                sanitize_output(str(r.get("summary") or "")),
                "",
                "## 原始记录摘录",
                sanitize_output(str(r.get("detail") or "")),
                "",
            ]
            if r.get("raw_refs"):
                body.append("## 聚合原始子记录")
                for ref in r["raw_refs"][:30]:
                    body.append(f"- [{ref.get('date', '')} · {ref.get('source', '')}] {sanitize_output(str(ref.get('title', '')))}：{sanitize_output(str(ref.get('summary', '')))}")
                body.append("")
            body.append(
                f"> 无损原文下钻：MCP 调用 `archive_get_turns(session_id=\"{archive_sid}\")` 或终端运行 `python scripts/m2_archive_mcp.py --cli show {archive_sid}`"
            )
            body.append("")

            writer.upsert(node_key, proposed_rel, "\n".join(body), node_type="dialogue_record")
            dialogue_notes_count += 1
            month_dialogues[mstr].append((stem, r))
            cluster_links[cname].append((stem, r))

        # 5. 写入 02_外部上传资料隔离区/ (is_external_upload: true)
        ext_written: list[tuple[str, dict[str, Any]]] = []
        for r in external_uploads:
            rid = str(r.get("id") or hashlib.md5(str(r.get("title")).encode()).hexdigest()[:10])
            archive_sid = str(r.get("archive_session_id") or rid)
            h = hashlib.md5(rid.encode("utf-8")).hexdigest()[:6]
            dstr = str(r.get("date_str") or "unknown")
            mstr = normalize_month(dstr)

            node_key = f"external::{rid}"
            proposed_stem = safe_filename(f"外引_{r.get('title', 'ext')}", max_len=46, suffix_hash=h)
            proposed_rel = f"02_外部上传资料隔离区/{proposed_stem}.md"
            resolved_rel = writer.resolve_rel_path(node_key, proposed_rel)
            stem = Path(resolved_rel).stem

            fm = render_frontmatter({
                "type": "external_upload",
                "record_id": rid,
                "archive_session_id": archive_sid,
                "source": str(r.get("source_platform") or ""),
                "date": dstr,
                "month": mstr,
                "is_external_upload": True,
                "pii_sanitized": True,
                "paths": [sanitize_output(str(p)) for p in (r.get("paths") or [])[:6]],
            })
            body = [
                fm,
                "",
                f"# {sanitize_output(str(r.get('title') or ''))}",
                "",
                "> 客观来源标记：`is_external_upload: true`（外部上传、收藏或蒸馏资料，与用户本人对话物理隔离）",
                f"- **时间节点**：[[{mstr}]] ｜ **来源**：`{sanitize_output(str(r.get('source_platform') or ''))}` ｜ **无损锚点**：`{archive_sid}`",
                "",
                "## 资料内容摘要",
                sanitize_output(str(r.get("summary") or "")),
                "",
                "## 原始摘录",
                sanitize_output(str(r.get("detail") or "")),
                "",
            ]
            writer.upsert(node_key, proposed_rel, "\n".join(body), node_type="external_upload")
            ext_written.append((stem, r))
            month_externals[mstr].append((stem, r))

        ext_ov = [
            render_frontmatter({"type": "moc", "section": "external_uploads", "count": len(ext_written), "is_external_upload": True, "pii_sanitized": True}),
            "",
            "# 02 · 外部上传资料隔离区总览",
            "",
            f"> 共收录 **{len(ext_written)}** 条外部上传/收藏/蒸馏资料（全部显式标记 `is_external_upload: true`）。",
            "",
            "| 日期 | 来源 | 资料节点 |",
            "|---|---|---|",
        ]
        for stem, r in sorted(ext_written, key=lambda x: (str(x[1].get("date_str") or ""), x[0]), reverse=True):
            ext_ov.append(f"| {r.get('date_str', '')} | `{sanitize_output(str(r.get('source_platform', '')))}` | [[{stem}]] |")
        writer.upsert("moc::external_overview", "02_外部上传资料隔离区/02_外部上传资料总览.md", "\n".join(ext_ov), node_type="moc")

        # 6. 写入 01_专题记忆图谱/
        topic_ov_lines = [
            render_frontmatter({"type": "moc", "section": "topic_clusters", "cluster_count": len(cluster_links), "is_external_upload": False, "pii_sanitized": True}),
            "",
            "# 01 · 专题记忆图谱总览（纯数据驱动客观聚簇）",
            "",
            f"> 本目录仅收纳用户本人原生对话（`is_external_upload: false`），按跨平台客观词频与目录锚点聚为 **{len(cluster_links)}** 个稳定专题。",
            "",
            "| 专题节点 | 记录数 | 涉及平台 | 时间跨度 |",
            "|---|---:|---|---|",
        ]
        for cname, items in sorted(cluster_links.items(), key=lambda x: (-len(x[1]), x[0])):
            cstem = safe_filename(f"专题_{cname}", max_len=46)
            items_sorted = sorted(items, key=lambda x: (str(x[1].get("date_str") or ""), x[0]))
            dates = [str(r.get("date_str") or "") for _, r in items_sorted if str(r.get("date_str") or "") not in ("", "unknown")]
            span = f"{dates[0]} ~ {dates[-1]}" if dates else "-"
            plats = sorted({str(r.get("source_platform") or "") for _, r in items_sorted})
            months = sorted({normalize_month(str(r.get("date_str") or "")) for _, r in items_sorted if normalize_month(str(r.get("date_str") or "")) != "unknown"})
            topic_ov_lines.append(f"| [[{cstem}]] | {len(items_sorted)} | {', '.join(plats[:4])} | {span} |")

            fm = render_frontmatter({
                "type": "topic_hub",
                "topic": cname,
                "record_count": len(items_sorted),
                "date_span": span,
                "platforms": plats,
                "is_external_upload": False,
                "pii_sanitized": True,
            })
            tlines = [
                fm,
                "",
                f"# 专题：{cname}",
                "",
                f"- **客观统计**：共 **{len(items_sorted)}** 条跨平台记录 ｜ 时间跨度：`{span}`",
                f"- **活跃月份**：{' · '.join(f'[[{m}]]' for m in months)}",
            ]
            drefs = sorted(cluster_disk_refs.get(cname, set()))
            if drefs:
                tlines.append(f"- **关联本机磁盘目录**：{' · '.join(f'[[{d}]]' for d in drefs[:12])}")
            tlines.extend(["", "## 按时间顺序归档记录", "| 日期 | 平台 | 记录节点 | 摘要 |", "|---|---|---|---|"])
            for stem, r in items_sorted:
                summ = sanitize_output(str(r.get("summary") or "")).replace("|", " ").replace("\n", " ")[:90]
                tlines.append(f"| {r.get('date_str', '')} | `{sanitize_output(str(r.get('source_platform', '')))}` | [[{stem}]] | {summ} |")
            writer.upsert(f"topic::{cname}", f"01_专题记忆图谱/{cstem}.md", "\n".join(tlines), node_type="topic_hub")

        writer.upsert("moc::topic_overview", "01_专题记忆图谱/01_专题记忆图谱总览.md", "\n".join(topic_ov_lines), node_type="moc")

        # 7. 写入 03_时间线记忆链/
        all_months = sorted(set(month_dialogues.keys()) | set(month_externals.keys()))
        tl_ov = [
            render_frontmatter({"type": "moc", "section": "timeline", "months": len(all_months), "pii_sanitized": True}),
            "",
            "# 03 · 时间线记忆链总览",
            "",
            "| 月份节点 | 本人原生对话数 | 外部上传资料数 | 平台分布 |",
            "|---|---:|---:|---|",
        ]
        for idx, m in enumerate(all_months):
            dlist = sorted(month_dialogues.get(m, []), key=lambda x: (str(x[1].get("date_str") or ""), x[0]))
            elist = sorted(month_externals.get(m, []), key=lambda x: (str(x[1].get("date_str") or ""), x[0]))
            pcnt = Counter(str(r.get("source_platform") or "") for _, r in dlist)
            pstr = ", ".join(f"{k}({v})" for k, v in pcnt.most_common(5)) or "-"
            tl_ov.append(f"| [[{m}]] | {len(dlist)} | {len(elist)} | {pstr} |")

            prev_m = f"[[{all_months[idx - 1]}]]" if idx > 0 else "无"
            next_m = f"[[{all_months[idx + 1]}]]" if idx + 1 < len(all_months) else "无"
            fm = render_frontmatter({
                "type": "timeline_month",
                "month": m,
                "dialogue_count": len(dlist),
                "external_count": len(elist),
                "pii_sanitized": True,
            })
            mlines = [
                fm,
                "",
                f"# 时间节点：{m}",
                "",
                f"- **时间链导航**：上一月 {prev_m} ｜ 下一月 {next_m} ｜ 返回 [[03_时间线总览]]",
                f"- **本月客观统计**：本人原生对话 **{len(dlist)}** 条 ｜ 外部上传资料 **{len(elist)}** 条",
                f"- **平台分布**：{pstr}",
                "",
                "## 本月原生对话节点",
            ]
            for stem, r in dlist:
                mlines.append(f"- `{r.get('date_str', '')}` · `{sanitize_output(str(r.get('source_platform', '')))}` · [[{stem}]]")
            if elist:
                mlines.extend(["", "## 本月外部上传资料 (`is_external_upload: true`)"])
                for stem, r in elist:
                    mlines.append(f"- `{r.get('date_str', '')}` · `{sanitize_output(str(r.get('source_platform', '')))}` · [[{stem}]]")
            writer.upsert(f"timeline::{m}", f"03_时间线记忆链/{m}.md", "\n".join(mlines), node_type="timeline_month")

        writer.upsert("moc::timeline_overview", "03_时间线记忆链/03_时间线总览.md", "\n".join(tl_ov), node_type="moc")

        # 8. 写入 05_电脑资产图谱_C盘D盘/
        hw = pc_data.get("hardware", {})
        sw = pc_data.get("software_and_skills", {})
        sec = pc_data.get("security", {})

        hw_lines = [
            render_frontmatter({"type": "host_hardware", "ram_gb": hw.get("ram_gb", 0), "disks": len(hw.get("disks", [])), "pii_sanitized": True}),
            "",
            "# 本机硬件与运行环境（客观参数）",
            "",
            f"- **操作系统**：{hw.get('os', '-')}",
            f"- **设备型号**：{hw.get('machine', '-')}",
            f"- **内存容量**：{hw.get('ram_gb', 0)} GB",
        ]
        for c in hw.get("cpus", []):
            hw_lines.append(f"- **CPU**：{c.get('name', '')} ({c.get('cores')}核 / {c.get('threads')}线程, {c.get('mhz')} MHz)")
        for g in hw.get("gpus", []):
            hw_lines.append(f"- **GPU**：{g.get('name', '')} (显存标注 {g.get('vram_gb')} GB)")
        hw_lines.extend(["", "## 逻辑磁盘容量", "| 盘符 | 卷标 | 总容量 (GB) | 可用 (GB) | 已用比例 |", "|---|---|---:|---:|---:|"])
        for d in hw.get("disks", []):
            hw_lines.append(f"| `{d.get('drive')}` | {d.get('label') or '-'} | {d.get('total_gb')} | {d.get('free_gb')} | {d.get('used_pct')}% |")
        hw_lines.extend(["", "## 命令行运行时状态", "| 工具 | 状态 | 版本 |", "|---|---|---|"])
        for rt in hw.get("runtimes", []):
            hw_lines.append(f"| {rt.get('tool')} | {rt.get('status')} | `{rt.get('version')}` |")
        writer.upsert("pc::hardware", "05_电脑资产图谱_C盘D盘/硬件与运行环境.md", "\n".join(hw_lines), node_type="host_hardware")

        drive_hub_names: list[str] = []
        for drv_lbl, child_list in sorted(drive_children.items()):
            hub_name = "C盘总览" if drv_lbl.upper().startswith("C") else ("D盘总览" if drv_lbl.upper().startswith("D") else f"{drv_lbl.rstrip(':')}盘总览")
            drive_hub_names.append(hub_name)
            child_sorted = sorted(child_list, key=lambda x: (-float(x[1].get("size_mb", 0)), x[0]))
            dlines = [
                render_frontmatter({"type": "drive_hub", "drive": drv_lbl, "directory_cards": len(child_sorted), "pii_sanitized": True}),
                "",
                f"# {hub_name}（客观目录拓扑）",
                "",
                f"> 本盘共登记 **{len(child_sorted)}** 个目录/大文件资产节点（按占用体积降序，零主观评判）。",
                "",
                "| 节点 | 所在区域 | 文件数 | 体积 (MB) | 最近修改 | 路径 |",
                "|---|---|---:|---:|---|---|",
            ]
            for stem, it in child_sorted:
                fc = f"{it.get('files', 0)}{'+' if it.get('truncated') else ''}"
                dlines.append(f"| [[{stem}]] | {it.get('area', '') or '-'} | {fc} | {it.get('size_mb', 0)} | {it.get('latest', '-')} | `{sanitize_output(str(it.get('path', '')))}` |")
            writer.upsert(f"pc::drive::{drv_lbl}", f"05_电脑资产图谱_C盘D盘/{hub_name}.md", "\n".join(dlines), node_type="drive_hub")

        sys_noise = ("microsoft visual c++", "windows sdk", "universal crt", "vcpp_", "vs_", "application verifier", "diagnostics", "clickonce", "dotnet", "documentation for", "debuggable package")
        sw_ov = [
            render_frontmatter({"type": "software_overview", "total_raw": sw.get("software_total", 0), "pii_sanitized": True}),
            "",
            "# 本机软件与运行时总览（纯客观清单）",
            "",
            f"> 注册表与常见工具目录共探测 **{sw.get('software_total', 0)}** 项，以下按客观技术类型分组登记：",
            "",
        ]
        for cat, lst in (sw.get("software_by_category") or {}).items():
            filtered = [x for x in lst if not any(n in str(x.get("name", "")).lower() for n in sys_noise)]
            cstem = safe_filename(f"软件_{cat}", max_len=36)
            sw_ov.append(f"- [[{cstem}]]（{len(filtered)} 项）")
            clines = [
                render_frontmatter({"type": "software_group", "category": cat, "count": len(filtered), "pii_sanitized": True}),
                "",
                f"# 软件分组：{cat}",
                "",
                "| 名称 | 版本 | 位置 / 来源 |",
                "|---|---|---|",
            ]
            for x in filtered:
                clines.append(f"| {sanitize_output(str(x.get('name', '')))} | {x.get('version') or '-'} | `{sanitize_output(str(x.get('location') or x.get('source') or '-'))}` |")
            writer.upsert(f"pc::sw::{cat}", f"05_电脑资产图谱_C盘D盘/软件分类清单/{cstem}.md", "\n".join(clines), node_type="software_group")
        writer.upsert("pc::sw_overview", "05_电脑资产图谱_C盘D盘/本机软件与运行时总览.md", "\n".join(sw_ov), node_type="moc")

        sk_lines = [
            render_frontmatter({"type": "skills_mcp_index", "unique_skills": sw.get("unique_skill_count", 0), "mcp_count": len(sw.get("mcp_servers", [])), "pii_sanitized": True}),
            "",
            "# 本机 AI Skills、Plugins 与 MCP 客观索引",
            "",
            f"- **去重后独立 Skills 总数**：{sw.get('unique_skill_count', 0)}",
            "",
            "## 各目录技能分布",
        ]
        for plat, slist in (sw.get("skills_by_platform") or {}).items():
            sk_lines.append(f"- **{plat}** ({len(slist)}): " + (", ".join(f"`{s}`" for s in slist) if slist else "无"))
        if sw.get("antigravity_plugins"):
            sk_lines.append("\n## 已安装 Plugins")
            for pl in sw["antigravity_plugins"]:
                sk_lines.append(f"- `{pl.get('name')}`: {', '.join(pl.get('skills') or [])}")
        if sw.get("mcp_servers"):
            sk_lines.extend(["\n## 已配置 MCP Servers（仅名称与传输方式）", "| 名称 | 状态 | 传输 |", "|---|---|---|"])
            for m in sw["mcp_servers"]:
                sk_lines.append(f"| `{m.get('name')}` | {'已禁用' if m.get('disabled') else '已启用'} | `{m.get('transport')}` |")
        writer.upsert("pc::skills_mcp", "05_电脑资产图谱_C盘D盘/AI技能与MCP索引.md", "\n".join(sk_lines), node_type="skills_mcp_index")

        wx = dr.get("wechat_plaintext_assets", {})
        wx_lines = [
            render_frontmatter({"type": "local_im_plaintext_assets", "roots": wx.get("roots", []), "pii_sanitized": True}),
            "",
            "# 即时通信软件本地明文文件仓（客观统计）",
            "",
            "> 严格边界：仅统计本地可读明文文件（文档、音视频、图片），未读取或解密任何加密数据库。",
            f"- **探测根目录**：{', '.join(f'`{r}`' for r in wx.get('roots', [])) or '无'}",
            "",
            "| 文件类别 | 数量 | 体积 (MB) |",
            "|---|---:|---:|",
        ]
        for k, cnt in (wx.get("counts_by_type") or {}).items():
            wx_lines.append(f"| {k} | {cnt} | {(wx.get('size_mb_by_type') or {}).get(k, 0.0)} |")
        if wx.get("recent_valuable_files"):
            wx_lines.extend(["", "## 明文文档与音视频样本清单", "| 类型 | 文件名 | 体积 (MB) | 日期 | 路径 |", "|---|---|---:|---|---|"])
            for wf in wx["recent_valuable_files"]:
                wx_lines.append(f"| {wf.get('type')} | {sanitize_output(str(wf.get('name')))} | {wf.get('size_mb')} | {wf.get('date')} | `{sanitize_output(str(wf.get('path')))}` |")
        writer.upsert("pc::wechat_plain", "05_电脑资产图谱_C盘D盘/微信本地明文文件仓.md", "\n".join(wx_lines), node_type="local_im_plaintext_assets")

        pc_ov = [
            render_frontmatter({"type": "moc", "section": "host_assets", "disk_cards": disk_cards_count, "pii_sanitized": True}),
            "",
            "# 05 · 电脑资产图谱总览（C 盘 / D 盘 / 软件 / 技能 / 明文仓）",
            "",
            "- [[硬件与运行环境]]",
            "- " + " · ".join(f"[[{h}]]" for h in drive_hub_names),
            "- [[本机软件与运行时总览]]",
            "- [[AI技能与MCP索引]]",
            "- [[微信本地明文文件仓]]",
            "- [[敏感配置客观清单]]",
            "",
        ]
        writer.upsert("moc::pc_overview", "05_电脑资产图谱_C盘D盘/05_电脑资产图谱总览.md", "\n".join(pc_ov), node_type="moc")

        # 9. 写入 06_敏感配置客观定位/
        sec_lines = [
            render_frontmatter({
                "type": "security_fact_inventory",
                "files_scanned": sec.get("files_scanned", 0),
                "non_env_hits": sec.get("high_non_env_count", 0),
                "env_files": sec.get("env_file_count", 0),
                "pii_sanitized": True,
            }),
            "",
            "# 敏感配置客观定位清单（脱敏事实）",
            "",
            f"> 扫描文本/配置 **{sec.get('files_scanned', 0)}** 份。仅记录路径、行号、字段类型与不可逆打码指纹，零完整明文。",
            "",
            "## 非 `.env` 文件中的疑似凭证字段定位",
            "| 类型 | 文件路径 | 行号 | 脱敏指纹 |",
            "|---|---|---:|---|",
        ]
        for f in (sec.get("high_non_env") or []) + (sec.get("other_non_env") or []):
            sec_lines.append(f"| {f.get('kind')} | `{sanitize_output(str(f.get('file')))}` | {f.get('line')} | `{f.get('masked')}` |")
        sec_lines.extend(["", "## 本机 `.env` 配置文件路径"])
        for ef in sec.get("env_files") or []:
            sec_lines.append(f"- `{sanitize_output(str(ef))}`")
        writer.upsert("sec::inventory", "06_敏感配置客观定位/敏感配置客观清单.md", "\n".join(sec_lines), node_type="security_fact_inventory")

        # 10. 写入 00_索引与多维表/ + Bases + Guide + MCP 示例 + .obsidian/graph.json
        # 注意：MOC 内容不包含每秒变动的 generated_at，避免零新增数据时触发无意义的写盘
        moc_lines = [
            render_frontmatter({
                "type": "root_moc",
                "dialogue_notes": dialogue_notes_count,
                "external_notes": len(ext_written),
                "topic_clusters": len(cluster_links),
                "pii_sanitized": True,
            }),
            "",
            "# 原生个人记忆与电脑资产知识库 · 总入口 (MOC)",
            "",
            "> 原则：**100% 客观原生数据 · 外引物理隔离 · 零先验诊断剧透 · 零主观裁决 · Upsert 增量防断链**",
            "",
            "## 核心导航",
            "1. [[00_Vault_Guide_For_Agents]] — 下游诊断/分析 Agent 零剧透检索与无损下钻指南",
            f"2. [[01_专题记忆图谱总览]] — **{len(cluster_links)}** 个跨平台客观专题节点（本人原生对话）",
            f"3. [[02_外部上传资料总览]] — **{len(ext_written)}** 条外部上传/蒸馏资料（`is_external_upload: true`）",
            f"4. [[03_时间线总览]] — **{len(all_months)}** 个连续月份时间节点链",
            f"5. [[05_电脑资产图谱总览]] — **{disk_cards_count}** 张磁盘目录资产卡 + 硬件/软件/技能/明文仓",
            "6. [[敏感配置客观清单]] — 本机敏感配置脱敏定位",
            "7. [[00_MCP_多模型接入配置示例]] — 多 Agent 协同连接本库与无损原文库的 MCP 配置",
            "",
            "## Obsidian 原生多维数据表 (.base)",
            "- [[AI对话原生记录.base]]",
            "- [[外部上传资料.base]]",
            "- [[电脑磁盘资产.base]]",
            "",
        ]
        writer.upsert("moc::root", "00_索引与多维表/总入口_MOC.md", "\n".join(moc_lines), node_type="moc")

        writer.upsert(
            "base::dialogues",
            "00_索引与多维表/AI对话原生记录.base",
            """filters:
  and:
    - 'type == "dialogue_record"'
    - 'is_external_upload == false'
views:
  - type: table
    name: 全部原生对话
    order:
      - date
      - source
      - topic_cluster
      - turns
      - archive_session_id
      - file.name
""",
            node_type="base",
        )
        writer.upsert(
            "base::externals",
            "00_索引与多维表/外部上传资料.base",
            """filters:
  and:
    - 'is_external_upload == true'
views:
  - type: table
    name: 外部上传资料隔离表
    order:
      - date
      - source
      - archive_session_id
      - file.name
""",
            node_type="base",
        )
        writer.upsert(
            "base::disks",
            "00_索引与多维表/电脑磁盘资产.base",
            """filters:
  and:
    - 'type == "disk_asset"'
views:
  - type: table
    name: 电脑磁盘目录资产表
    order:
      - drive
      - area
      - size_mb
      - file_count
      - last_modified
      - path
""",
            node_type="base",
        )

        guide_text = """---
type: agent_guide
pii_sanitized: true
---

# Vault 客观检索指南（供下游诊断 / 分析 Agent 使用）

本知识库由确定性数据连接器增量同步生成，仅包含**客观原生事实**，不含任何先验主观诊断结论或运维反思规则（M4 盲测物理零剧透）。

## 1. 双层检索策略（省 Token 且 100% 无损）
1. **第一层（快速浏览）**：通过 `mcpvault` 浏览本 Vault 的 `01_专题记忆图谱/`、`03_时间线记忆链/` 与 `04_AI对话原生节点/` 摘要卡；
2. **第二层（按需逐字下钻）**：每张对话卡 Frontmatter 均带有 `archive_session_id`。需要查看完整逐字原话或执行轨迹时，调用 `mylifeos-m2-archive` MCP 工具：
   - `archive_search_verbatim(query=...)`（CJK 2 字中文与中英混排毫秒级全文检索）
   - `archive_get_outline(session_id=...)`（先看轮次目录，不爆上下文）
   - `archive_get_turns(session_id=..., start_turn=1, limit=20, max_chars=8000)`（分页无损原文）
   - `archive_get_trace(session_id=...)`（结构化工具/技能/报错轨迹）
   *(注：M4 盲测场景启动 `mylifeos-m2-archive` 时应附加 `--blind-mode` 参数。)*

## 2. 目录结构
- `00_索引与多维表/`：总入口 MOC 与 Obsidian 原生 `.base` 多维表。
- `01_专题记忆图谱/`：仅基于用户本人原生对话（`is_external_upload: false`）通过客观词频与路径锚点聚簇生成的稳定专题。
- `02_外部上传资料隔离区/`：外部书籍、笔记、网页收藏等资料（`is_external_upload: true`）。分析用户本人思维或行为特征时，**务必与本人对话分开评估**。
- `03_时间线记忆链/`：按 `YYYY-MM` 串联的月度客观统计与节点索引。
- `04_AI对话原生节点/`：按原始 AI 工具平台分目录存放的逐条原生记录。
- `05_电脑资产图谱_C盘D盘/`：宿主机硬件、命令行运行时、软件清单、分盘目录体积与修改时间、本地明文文件仓。
- `06_敏感配置客观定位/`：脱敏后的敏感配置定位记录（无完整明文）。
- `99_用户手写笔记/`：用户本人手动维护区，同步脚本永不覆盖。
"""
        writer.upsert("doc::agent_guide", "00_Vault_Guide_For_Agents.md", guide_text, node_type="doc")

        vault_str_escaped = sanitize_output(str(vault_dir.resolve())).replace("\\", "\\\\")
        py_exe_escaped = sanitize_output(str(Path(sys.executable).resolve())).replace("\\", "\\\\")
        mcp_script_escaped = sanitize_output(str((SCRIPTS_DIR / "m2_archive_mcp.py").resolve())).replace("\\", "\\\\")
        mcp_doc = f"""---
type: mcp_guide
pii_sanitized: true
---

# 多 Agent / 多模型接入本知识库与无损原文库 MCP 配置示例

推荐组合：**`mcpvault`**（第一层 Obsidian 宏观图谱）+ **`mylifeos-m2-archive`**（第二层 Tier-0 无损原文按需下钻）。
也可直接运行 `python scripts/bootstrap_portable.py` 一键生成并核验 4 大 IDE（Antigravity / WorkBuddy / Codex / DSH）的零硬编码配置。

```json
{{
  "mcpServers": {{
    "mcpvault": {{
      "command": "npx.cmd",
      "args": [
        "-y",
        "@bitbonsai/mcpvault",
        "{vault_str_escaped}"
      ]
    }},
    "mylifeos-m2-archive": {{
      "command": "{py_exe_escaped}",
      "args": [
        "-u",
        "-X",
        "utf8",
        "{mcp_script_escaped}"
      ]
    }}
  }}
}}
```

> 盲测说明：若为下游 M4 诊断 Agent 接入 `mylifeos-m2-archive`，请在 `args` 末尾追加 `"--blind-mode"`，物理隐藏运维规则读取工具。
"""
        writer.upsert("doc::mcp_guide", "00_MCP_多模型接入配置示例.md", mcp_doc, node_type="doc")

        obs_cfg_dir = vault_dir / ".obsidian"
        obs_cfg_dir.mkdir(parents=True, exist_ok=True)
        graph_cfg = obs_cfg_dir / "graph.json"
        if not graph_cfg.exists():
            graph_json_cfg = {
                "collapse-filter": False,
                "search": "",
                "showTags": True,
                "showAttachments": False,
                "hideUnresolved": False,
                "showOrphans": True,
                "colorGroups": [
                    {"query": "path:01_专题记忆图谱", "color": {"a": 1, "rgb": 13935449}},
                    {"query": "path:02_外部上传资料隔离区", "color": {"a": 1, "rgb": 10976480}},
                    {"query": "path:03_时间线记忆链", "color": {"a": 1, "rgb": 5220502}},
                    {"query": "path:04_AI对话原生节点", "color": {"a": 1, "rgb": 7117538}},
                    {"query": "path:05_电脑资产图谱_C盘D盘", "color": {"a": 1, "rgb": 14708051}},
                    {"query": "path:06_敏感配置客观定位", "color": {"a": 1, "rgb": 15044427}},
                ],
                "showArrow": False,
                "textFadeMultiplier": 0,
                "nodeSizeMultiplier": 1.1,
                "lineSizeMultiplier": 1,
            }
            graph_cfg.write_text(json.dumps(graph_json_cfg, ensure_ascii=False, indent=2), encoding="utf-8")

        if store is not None:
            store.commit()

        elapsed = round(time.perf_counter() - t0, 2)
        return {
            "status": "VAULT_SYNC_OK",
            "mode": "clean_rebuild" if clean else "incremental_upsert",
            "elapsed_sec": elapsed,
            "vault_dir": str(vault_dir.resolve()),
            "written_files": writer.written,
            "skipped_unchanged_files": writer.skipped,
            "dialogue_notes": dialogue_notes_count,
            "external_upload_notes": len(ext_written),
            "excluded_meta_nodes": excluded_meta_count,
            "topic_clusters": len(cluster_links),
            "timeline_months": len(all_months),
            "disk_asset_cards": disk_cards_count,
        }
    finally:
        if store is not None:
            store.close()


def parse_args() -> argparse.Namespace:
    default_input = DEFAULT_CORPUS_JSON if DEFAULT_CORPUS_JSON.exists() else DEFAULT_GRAPH_JSON
    parser = argparse.ArgumentParser(description="通用原生 Obsidian 记忆库 Upsert 增量同步引擎 (V2.2)")
    parser.add_argument("--corpus-json", "--graph-json", dest="graph_json", type=Path, default=default_input, help="客观语料 JSON 路径")
    parser.add_argument("--pc-audit-json", type=Path, default=DEFAULT_PC_AUDIT_JSON, help="本机只读普查 JSON 路径")
    parser.add_argument("--db-path", type=Path, default=DEFAULT_DB_PATH, help="Tier-0 无损库路径（用于 vault_nodes 不可变清单）")
    parser.add_argument("--registry-json", type=Path, default=DEFAULT_REGISTRY_JSON, help="专题聚簇冻结注册表路径")
    parser.add_argument("--vault-dir", type=Path, default=DEFAULT_VAULT_DIR, help="目标 Obsidian Vault 目录")
    parser.add_argument("--clean", action="store_true", help="显式清零重建自动生成目录（保留 99_用户手写笔记/）")
    return parser.parse_args()


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args()
    result = sync_vault(
        args.graph_json,
        args.pc_audit_json,
        args.vault_dir,
        db_path=args.db_path,
        registry_path=args.registry_json,
        clean=args.clean,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
