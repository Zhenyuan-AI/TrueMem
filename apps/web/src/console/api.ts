// O6-Orca 控制台：同源只读 API 客户端（零第三方依赖，复用全局 fetch）。
// 约定（与 apps/web/src/wuxing/client.ts 一致）：前端不内嵌任何令牌；
// 同源部署由服务端会话/反向代理注入鉴权，调用方也可显式传 token。
// 读取接口：
//   GET /v1/relay/workers  → { workers: RelayWorker[] }（apps/gateway/relay.py · scope relay:read|relay:order）
//   GET /api/bot/profile   → Bot 实时属性列表（truemem_ui.py 提供，形状容错解析）

import type { BotLiveProfile, DailyStance, PeerPick, RelayWorker } from './types'
import { ELEMENT_ZH } from './types'

type Rec = Record<string, unknown>

export class ConsoleApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ConsoleApiError'
    this.status = status
    this.code = code
  }
}

export interface RequestOptions {
  baseUrl?: string
  token?: string
  timeoutMs?: number
  fetchImpl?: typeof fetch
  signal?: AbortSignal
}

function rec(v: unknown): Rec {
  return v !== null && typeof v === 'object' && !Array.isArray(v) ? (v as Rec) : {}
}

function arr(v: unknown): unknown[] {
  return Array.isArray(v) ? v : []
}

function str(v: unknown, fallback = ''): string {
  if (typeof v === 'string') return v.trim()
  if (typeof v === 'number' && Number.isFinite(v)) return String(v)
  return fallback
}

function num(v: unknown): number | null {
  const n = typeof v === 'number' ? v : typeof v === 'string' && v.trim() !== '' ? Number(v) : NaN
  return Number.isFinite(n) ? n : null
}

async function getJson(path: string, opts: RequestOptions = {}): Promise<unknown> {
  const base = (opts.baseUrl ?? '').replace(/\/+$/, '')
  const doFetch = opts.fetchImpl ?? fetch
  const headers: Record<string, string> = { accept: 'application/json' }
  if (opts.token) headers.authorization = `Bearer ${opts.token}`
  const ctrl = typeof AbortController !== 'undefined' && !opts.signal ? new AbortController() : undefined
  const timer = ctrl && opts.timeoutMs ? setTimeout(() => ctrl?.abort(), opts.timeoutMs) : undefined
  let resp: Response
  try {
    resp = await doFetch(`${base}${path}`, {
      method: 'GET',
      headers,
      credentials: 'same-origin',
      signal: opts.signal ?? ctrl?.signal,
    })
  } catch (err) {
    if (timer) clearTimeout(timer)
    throw new ConsoleApiError(0, 'NETWORK_ERROR', err instanceof Error ? err.message : 'network error')
  }
  if (timer) clearTimeout(timer)
  const text = await resp.text()
  let parsed: unknown = null
  try {
    parsed = text ? JSON.parse(text) : null
  } catch {
    parsed = null
  }
  if (!resp.ok) {
    const env = rec(rec(parsed).error)
    throw new ConsoleApiError(resp.status, str(env.code, `HTTP_${resp.status}`), str(env.message, resp.statusText))
  }
  return parsed
}

export function normalizeWorkers(payload: unknown): RelayWorker[] {
  const root = rec(payload)
  const list = Array.isArray(payload) ? payload : arr(root.workers)
  const out: RelayWorker[] = []
  for (const item of list) {
    const w = rec(item)
    const workerId = str(w.worker_id) || str(w.workerId) || str(w.id)
    if (!workerId) continue
    out.push({
      workerId,
      organ: str(w.organ),
      capabilities: arr(w.capabilities).map((c) => str(c)).filter(Boolean),
      mode: str(w.mode, 'sse'),
      status: str(w.status, 'unknown'),
      online: w.online === true,
      heartbeatAgeSec: num(w.heartbeat_age_sec),
    })
  }
  out.sort((a, b) => Number(b.online) - Number(a.online) || a.workerId.localeCompare(b.workerId))
  return out
}

function pickPeers(raw: Rec, keys: string[]): PeerPick[] {
  for (const k of keys) {
    const list = arr(raw[k])
    if (list.length === 0) continue
    return list
      .map((p) => {
        const o = rec(p)
        return {
          bot: str(o.bot) || str(o.worker_id),
          relation: str(o.relation),
          score: num(o.affinity) ?? num(o.balance_score),
        }
      })
      .filter((p) => p.bot)
  }
  return []
}

function normalizeStance(v: unknown): DailyStance {
  const s = rec(v)
  return {
    archetype: str(s.archetype),
    decisionBias: str(s.decision_bias),
    preferredTasks: str(s.preferred_tasks),
    watchout: str(s.watchout),
  }
}

function normalizeScores(v: unknown): Record<string, number> {
  const s = rec(v)
  const out: Record<string, number> = {}
  for (const k of Object.keys(s)) {
    const n = num(s[k])
    if (n !== null) out[k] = n
  }
  return out
}

export function normalizeProfile(input: unknown): BotLiveProfile | null {
  const raw = rec(input)
  const bot = str(raw.bot) || str(raw.bot_name) || str(raw.agent)
  if (!bot) return null
  const dom = str(raw.dominant_element) || str(raw.dominant)
  const dm = rec(raw.day_master)
  const pillar = raw.today_day_pillar
  const pillarText = typeof pillar === 'string' ? pillar : str(rec(pillar).gan_zhi)
  const ecology = rec(raw.ecology)
  return {
    bot,
    birthLocalIso: str(raw.birth_local_iso) || str(raw.birth),
    birthSource: str(raw.birth_source),
    todayDayPillar: pillarText,
    dayMasterZh: str(dm.element_zh) || str(raw.day_master_zh) || ELEMENT_ZH[str(dm.element)] || '',
    dominantElement: dom,
    dominantElementZh: str(raw.dominant_element_zh) || ELEMENT_ZH[dom] || dom,
    weakElementZh: str(raw.weak_element_zh) || ELEMENT_ZH[str(raw.weak_element)] || '',
    liveScores: normalizeScores(raw.live_scores),
    stance: normalizeStance(raw.daily_stance),
    advisoryOnly: raw.advisory_only !== false,
    handoffPeers: pickPeers(raw, ['handoff_peers', 'recommended_handoff_peers']).concat(pickPeers(ecology, ['handoff_peers'])).slice(0, 6),
    reviewPeers: pickPeers(raw, ['review_peers', 'recommended_review_peers']).concat(pickPeers(ecology, ['review_peers'])).slice(0, 6),
  }
}

export function normalizeProfiles(payload: unknown): BotLiveProfile[] {
  const root = rec(payload)
  const candidates: unknown[] = []
  if (Array.isArray(payload)) candidates.push(...payload)
  for (const k of ['profiles', 'bots', 'items', 'workers', 'data']) candidates.push(...arr(root[k]))
  if (candidates.length === 0) {
    for (const k of ['profile', 'bot_live_profile', 'item']) if (root[k]) candidates.push(root[k])
    const hint = rec(root.ecology_hint)
    if (hint.bot_live_profile) candidates.push(hint.bot_live_profile)
    if (root.bot) candidates.push(root)
  }
  const out: BotLiveProfile[] = []
  const seen = new Set<string>()
  for (const c of candidates) {
    const p = normalizeProfile(c)
    if (p && !seen.has(p.bot)) {
      seen.add(p.bot)
      out.push(p)
    }
  }
  out.sort((a, b) => a.bot.localeCompare(b.bot))
  return out
}

export async function getRelayWorkers(opts: RequestOptions = {}): Promise<RelayWorker[]> {
  return normalizeWorkers(await getJson('/v1/relay/workers', opts))
}

export async function getBotProfiles(opts: RequestOptions = {}): Promise<BotLiveProfile[]> {
  return normalizeProfiles(await getJson('/api/bot/profile', opts))
}
