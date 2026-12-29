#!/usr/bin/env node
/**
 * 通用 DSH 多帧 Zstd 只读解析零件 (extract_dsh_zstd.mjs)
 * 使用 Node 24 原生 zlib.zstdDecompressSync 按帧魔数解压 %USERPROFILE%\.dsh\sessions\**\*.zstd。
 *
 * V2.2 商业级升级：
 * 1. 修复旧版 41~60 轮丢失与 3200 字截断缺陷，支持无损全量原文输出；
 * 2. 支持 --files-stdin（Python 侧先按 mtime/size 过滤变化文件再喂给 Node，零变动时 0ms）；
 * 3. 支持 --ndjson 流式逐会话输出，杜绝大批量 JSON 串内存峰值；
 * 4. 提取结构化元数据轨 traces（tool/call、tool/result isError、llm/retry、system/message 技能注入），
 *    敏感文件路径自动剥离参数与输出内容。
 */
import fs from "node:fs";
import path from "node:path";
import zlib from "node:zlib";

const ZSTD_MAGIC = Buffer.from([0x28, 0xb5, 0x2f, 0xfd]);
const HOME_DIR = process.env.USERPROFILE || process.env.HOME || "";
const HOME_NAME = HOME_DIR ? path.basename(HOME_DIR) : "";
const WRONG_HOMOPHONE = "\u5e08\u5085";
const CANONICAL_TERM = "\u5e08\u7236";

const SENSITIVE_PATH_RE = /(?:^|[\\/])(?:\.env(?:\.[^\\/\s]+)?|credentials\.json|secrets?\.(?:json|ya?ml|toml|txt)|id_rsa(?:\.pub)?|id_ed25519(?:\.pub)?|[^\\/\s]+\.(?:pem|key|p12|pfx|keystore))$/i;
const SKILL_PATH_RE = /([A-Za-z0-9_.\-\/\\]*(?:skills?[\\/][^\\/\s"'`]+[\\/]SKILL\.md|SKILL\.md|AGENTS\.md|HOT_RULES\.md))/i;

function buildSanitizers() {
  const rules = [];
  if (HOME_DIR) {
    const winEsc = HOME_DIR.replace(/\\/g, "\\\\");
    const posix = HOME_DIR.replace(/\\/g, "/");
    for (const p of new Set([winEsc, HOME_DIR, posix])) {
      rules.push([new RegExp(p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi"), "%USERPROFILE%"]);
    }
  }
  if (HOME_NAME && /[^\x00-\x7F]/.test(HOME_NAME)) {
    const variants = [HOME_NAME];
    if (HOME_NAME.length >= 3) {
      variants.push(HOME_NAME.slice(0, 2));
      variants.push(HOME_NAME.slice(-2));
    }
    for (const v of new Set(variants)) {
      rules.push([new RegExp(v.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "g"), "[USER]"]);
    }
  }
  return rules;
}

const SANITIZERS = buildSanitizers();

function sanitize(text) {
  if (!text) return "";
  let out = String(text);
  out = out.replace(/sk-[A-Za-z0-9_-]{12,}/g, (m) => `${m.slice(0, 3)}****${m.slice(-2)}`);
  out = out.replace(/gh[pousr]_[A-Za-z0-9]{16,}/g, (m) => `${m.slice(0, 3)}****${m.slice(-2)}`);
  out = out.replace(/AIza[A-Za-z0-9_-]{16,}/g, (m) => `${m.slice(0, 3)}****${m.slice(-2)}`);
  for (const [re, repl] of SANITIZERS) {
    out = out.replace(re, repl);
  }
  out = out.split(WRONG_HOMOPHONE).join(CANONICAL_TERM);
  return out;
}

function walkZstd(dir) {
  const out = [];
  if (!dir || !fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) out.push(...walkZstd(full));
    else if (entry.name.endsWith(".zstd")) out.push(full);
  }
  return out;
}

function toDateStr(ms) {
  if (!ms || Number.isNaN(Number(ms))) return "unknown";
  const d = new Date(Number(ms) + 8 * 3600 * 1000);
  return d.toISOString().slice(0, 10);
}

function toTsStr(ms) {
  if (!ms || Number.isNaN(Number(ms))) return "";
  const d = new Date(Number(ms) + 8 * 3600 * 1000);
  return d.toISOString().slice(0, 19).replace("T", " ");
}

function extractTextParts(content) {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .filter((c) => c && c.type === "text" && typeof c.text === "string")
    .map((c) => c.text)
    .join("\n");
}

function extractTargetPath(argsObj) {
  if (!argsObj || typeof argsObj !== "object") return "";
  for (const k of ["path", "Path", "file_path", "filePath", "target_file", "TargetFile", "AbsolutePath", "file", "uri"]) {
    if (typeof argsObj[k] === "string" && argsObj[k].trim()) {
      return argsObj[k].trim();
    }
  }
  return "";
}

function extractSkillName(text) {
  if (!text) return "";
  const m = String(text).match(SKILL_PATH_RE);
  if (!m) return "";
  const matched = m[1].replace(/\\/g, "/");
  const parts = matched.split("/").filter(Boolean);
  if (parts.length >= 2 && parts[parts.length - 1].toLowerCase() === "skill.md") {
    return parts[parts.length - 2];
  }
  return parts[parts.length - 1] || matched;
}

function parseArgsObject(rawArgs) {
  if (!rawArgs) return { obj: null, preview: "" };
  if (typeof rawArgs === "object") {
    return { obj: rawArgs, preview: JSON.stringify(rawArgs) };
  }
  const s = String(rawArgs);
  try {
    return { obj: JSON.parse(s), preview: s };
  } catch {
    return { obj: null, preview: s };
  }
}

function parseSessionZstd(filePath, maxTurnChars = 0) {
  const raw = fs.readFileSync(filePath);
  const offsets = [];
  let pos = 0;
  while ((pos = raw.indexOf(ZSTD_MAGIC, pos)) !== -1) {
    offsets.push(pos);
    pos += 4;
  }
  if (offsets.length === 0) return null;

  let sessionId = path.basename(path.dirname(filePath));
  let createdAt = 0;
  let lastTime = 0;
  let cwd = "";
  let delegationDepth = 0;
  let title = "";
  const turns = [];
  const traces = [];
  const callIdToTool = new Map();
  let traceSeq = 0;
  const cleanFile = sanitize(filePath);

  for (let i = 0; i < offsets.length; i++) {
    const frameOffset = offsets[i];
    const slice = raw.subarray(frameOffset, offsets[i + 1] || raw.length);
    let chunk = "";
    try {
      chunk = zlib.zstdDecompressSync(slice, { maxOutputLength: 32 * 1024 * 1024 }).toString("utf8");
    } catch {
      continue;
    }
    for (const line of chunk.split("\n")) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      let obj;
      try {
        obj = JSON.parse(trimmed);
      } catch {
        continue;
      }
      if (obj.time) lastTime = Math.max(lastTime, Number(obj.time) || 0);
      const tsStr = toTsStr(obj.time || createdAt);

      if (obj.type === "session") {
        sessionId = obj.id || sessionId;
        createdAt = Number(obj.createdAt || 0);
        cwd = sanitize(obj.cwd || "");
        delegationDepth = Number(obj.delegationDepth || 0);
      } else if (obj.type === "session/title" && obj.data?.title) {
        const candidate = sanitize(obj.data.title).trim();
        if (candidate && candidate !== "111") title = candidate;
        else if (!title) title = candidate;
      } else if (obj.type === "user/message" && obj.data) {
        if (obj.data.source && obj.data.source.kind !== "user") continue;
        const txt = sanitize(extractTextParts(obj.data.content)).trim();
        if (
          txt &&
          !/^(Time sampled while preparing turn|Current runtime context|This is an automatically generated|<teammate-message)/i.test(txt)
        ) {
          turns.push({
            role: "user",
            ms: Number(obj.time || createdAt || 0),
            ts: tsStr,
            text: maxTurnChars > 0 ? txt.slice(0, maxTurnChars) : txt,
          });
        }
      } else if (obj.type === "assistant/message" && obj.data?.message) {
        const txt = sanitize(extractTextParts(obj.data.message.content)).trim();
        if (txt) {
          turns.push({
            role: "assistant",
            ms: Number(obj.time || createdAt || 0),
            ts: tsStr,
            text: maxTurnChars > 0 ? txt.slice(0, maxTurnChars) : txt,
          });
        }
      } else if (obj.type === "tool/call" && obj.data) {
        const toolName = String(obj.data.name || obj.data.toolName || "unknown");
        const callId = String(obj.data.callId || obj.data.id || "");
        if (callId) callIdToTool.set(callId, toolName);
        const { obj: argsObj, preview } = parseArgsObject(obj.data.arguments ?? obj.data.input);
        const targetPath = sanitize(extractTargetPath(argsObj));
        const skillName = extractSkillName(targetPath || preview);
        const isSensitive = SENSITIVE_PATH_RE.test(targetPath);
        traceSeq += 1;
        traces.push({
          seq: traceSeq,
          trace_kind: skillName ? "skill_read" : "tool_call",
          tool_name: sanitize(toolName),
          target_path: targetPath.slice(0, 300),
          skill_name: sanitize(skillName).slice(0, 160),
          is_error: false,
          exit_code: null,
          args_preview: isSensitive ? "[SENSITIVE_PATH_METADATA_ONLY]" : sanitize(preview).slice(0, 512),
          error_preview: "",
          source_file: cleanFile,
          byte_offset: frameOffset,
          ts: tsStr,
        });
      } else if (obj.type === "tool/result" && obj.data) {
        const isErr = Boolean(obj.data.message?.isError || obj.data.isError || obj.data.status === "error");
        if (isErr) {
          const callId = String(obj.data.callId || obj.data.id || obj.data.message?.toolCallId || "");
          const toolName = String(obj.data.name || obj.data.toolName || callIdToTool.get(callId) || "unknown");
          const errRaw = extractTextParts(obj.data.message?.content) || String(obj.data.error || obj.data.message?.error || "tool error");
          traceSeq += 1;
          traces.push({
            seq: traceSeq,
            trace_kind: "tool_error",
            tool_name: sanitize(toolName),
            target_path: "",
            skill_name: "",
            is_error: true,
            exit_code: null,
            args_preview: "",
            error_preview: sanitize(errRaw).slice(0, 1024),
            source_file: cleanFile,
            byte_offset: frameOffset,
            ts: tsStr,
          });
        }
      } else if (obj.type === "llm/retry") {
        traceSeq += 1;
        const errText = sanitize(JSON.stringify(obj.data || {})).slice(0, 512);
        traces.push({
          seq: traceSeq,
          trace_kind: "llm_retry",
          tool_name: "llm",
          target_path: "",
          skill_name: "",
          is_error: true,
          exit_code: null,
          args_preview: "",
          error_preview: errText,
          source_file: cleanFile,
          byte_offset: frameOffset,
          ts: tsStr,
        });
      } else if (obj.type === "system/message" && obj.data) {
        const sysTxt = extractTextParts(obj.data.content) || String(obj.data.text || "");
        const matches = sysTxt.matchAll(new RegExp(SKILL_PATH_RE.source, "gi"));
        const seenSkills = new Set();
        for (const m of matches) {
          const sk = extractSkillName(m[1]);
          if (sk && !seenSkills.has(sk)) {
            seenSkills.add(sk);
            traceSeq += 1;
            traces.push({
              seq: traceSeq,
              trace_kind: "skill_inject",
              tool_name: "system/message",
              target_path: sanitize(m[1]).slice(0, 300),
              skill_name: sanitize(sk).slice(0, 160),
              is_error: false,
              exit_code: null,
              args_preview: "",
              error_preview: "",
              source_file: cleanFile,
              byte_offset: frameOffset,
              ts: tsStr,
            });
          }
        }
      }
    }
  }

  if (turns.length === 0 && traces.length === 0) return null;
  const userTurns = turns.filter((t) => t.role === "user");
  if (!title) {
    title = userTurns[0] ? userTurns[0].text.slice(0, 56) : sessionId;
  }
  return {
    id: sessionId,
    file: cleanFile,
    raw_file: filePath,
    cwd,
    delegationDepth,
    date_str: toDateStr(lastTime || createdAt),
    title,
    turn_count: turns.length,
    turns,
    traces,
  };
}

function main() {
  const argv = process.argv.slice(2);
  const ndjson = argv.includes("--ndjson");
  const filesStdin = argv.includes("--files-stdin");
  const maxCharsIdx = argv.indexOf("--max-turn-chars");
  const maxTurnChars = maxCharsIdx >= 0 ? Math.max(0, Number(argv[maxCharsIdx + 1]) || 0) : 0;

  let files = [];
  if (filesStdin) {
    const rawIn = fs.readFileSync(0, "utf8");
    files = rawIn
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter((s) => s && fs.existsSync(s));
  } else {
    const customIdx = argv.indexOf("--dsh-dir");
    const root =
      customIdx >= 0 && argv[customIdx + 1]
        ? path.resolve(argv[customIdx + 1])
        : path.join(HOME_DIR, ".dsh", "sessions");
    files = walkZstd(root);
  }

  if (ndjson) {
    for (const f of files) {
      try {
        const s = parseSessionZstd(f, maxTurnChars);
        if (s) {
          process.stdout.write(JSON.stringify(s) + "\n");
        }
      } catch {
        // skip corrupted archive gracefully
      }
    }
    return;
  }

  const sessions = [];
  let failed = 0;
  for (const f of files) {
    try {
      const s = parseSessionZstd(f, maxTurnChars);
      if (s) sessions.push(s);
    } catch {
      failed += 1;
    }
  }
  process.stdout.write(
    JSON.stringify({ total_files: files.length, parsed_sessions: sessions.length, failed, sessions })
  );
}

main();
