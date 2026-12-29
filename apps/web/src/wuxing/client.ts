// O6-S7b：apps/gateway 五行 HTTP 客户端（零依赖 fetch 封装，对齐契约 v0.2 响应头与错误信封）。
// 约定：前端不内嵌任何令牌；同源部署由网关侧会话/代理注入 Authorization，必要时由调用方传入 token。

import type {
  AdviseRequest,
  BirthInputRequest,
  CapabilitiesResponse,
  ConformanceResponse,
  DiagnoseRequest,
  EffectiveChart,
  ErrorEnvelope,
  NatalChart,
  ProposeEffectiveRequest,
  SoftAdvice,
  TransitRequest,
  TransitState,
  WuxingDiagnosis,
} from './types'

/** 线上契约版本头值 = core/contracts/wuxing.py 的 CONTRACT_VERSION（v1.0.0）；HTTP 契约 v0.2 为文档修订号。 */
export const WIRE_CONTRACT_VERSION = '1.0.0'
export const DEFAULT_BASE = '/v1/wuxing'

export interface Timing {
  totalMs: number | null
  wuxingMs: number | null
  raw: string
}

export function parseServerTiming(raw: string | null): Timing {
  const text = (raw || '').trim()
  const out: Timing = { totalMs: null, wuxingMs: null, raw: text }
  if (!text) return out
  for (const part of text.split(',')) {
    const seg = part.trim()
    const i = seg.indexOf(';dur=')
    if (i < 0) continue
    const name = seg.slice(0, i).trim()
    const dur = Number(seg.slice(i + 5))
    if (!Number.isFinite(dur)) continue
    if (name === 'total') out.totalMs = dur
    if (name === 'wuxing') out.wuxingMs = dur
  }
  return out
}

export class GatewayHttpError extends Error {
  readonly status: number
  readonly code: string
  readonly field?: string
  readonly requestId?: string
  readonly retryAfterSec?: number
  readonly timing: Timing

  constructor(status: number, code: string, message: string, opts: {
    field?: string; requestId?: string; retryAfterSec?: number; timing: Timing
  }) {
    super(message)
    this.name = 'GatewayHttpError'
    this.status = status
    this.code = code
    this.field = opts.field
    this.requestId = opts.requestId
    this.retryAfterSec = opts.retryAfterSec
    this.timing = opts.timing
  }
}

export interface ClientOptions {
  baseUrl?: string
  token?: string
  contractVersion?: string
  timeoutMs?: number
  fetchImpl?: typeof fetch
  credentials?: RequestCredentials
}

export interface CallResult<T> {
  data: T
  status: number
  timing: Timing
  contractVersion: string
  requestId: string
  atUtc?: string
}

function isEnvelope(v: unknown): v is ErrorEnvelope {
  return !!v && typeof v === 'object' && 'error' in (v as Record<string, unknown>)
}

async function call<T>(method: 'GET' | 'POST', path: string, body: unknown, opts: ClientOptions): Promise<CallResult<T>> {
  const base = (opts.baseUrl ?? DEFAULT_BASE).replace(/\/+$/, '')
  const doFetch = opts.fetchImpl ?? fetch
  const headers: Record<string, string> = {
    accept: 'application/json',
    'x-contract-version': opts.contractVersion ?? WIRE_CONTRACT_VERSION,
  }
  if (body !== undefined) headers['content-type'] = 'application/json'
  if (opts.token) headers.authorization = `Bearer ${opts.token}`

  const ctrl = typeof AbortController !== 'undefined' ? new AbortController() : undefined
  const timer = ctrl && opts.timeoutMs ? setTimeout(() => ctrl.abort(), opts.timeoutMs) : undefined
  let resp: Response
  try {
    resp = await doFetch(`${base}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: opts.credentials ?? 'same-origin',
      signal: ctrl?.signal,
    })
  } catch (err) {
    if (timer) clearTimeout(timer)
    throw new GatewayHttpError(0, 'NETWORK_ERROR', err instanceof Error ? err.message : 'network error', {
      timing: { totalMs: null, wuxingMs: null, raw: '' },
    })
  }
  if (timer) clearTimeout(timer)

  const timing = parseServerTiming(resp.headers.get('server-timing'))
  const contractVersion = resp.headers.get('x-contract-version') ?? ''
  const requestId = resp.headers.get('x-request-id') ?? ''
  const atUtc = resp.headers.get('x-at-utc') ?? undefined
  const text = await resp.text()
  let parsed: unknown = null
  try {
    parsed = text ? JSON.parse(text) : null
  } catch {
    parsed = null
  }

  if (!resp.ok) {
    const env = isEnvelope(parsed) ? parsed.error : undefined
    const retryHeader = resp.headers.get('retry-after')
    const retryAfterSec = retryHeader && /^\d+$/.test(retryHeader) ? Number(retryHeader) : undefined
    throw new GatewayHttpError(resp.status, env?.code ?? 'HTTP_ERROR', env?.message ?? resp.statusText, {
      field: env?.field, requestId: env?.request_id ?? requestId, retryAfterSec, timing,
    })
  }
  return { data: parsed as T, status: resp.status, timing, contractVersion, requestId, atUtc }
}

export function capabilities(opts: ClientOptions = {}): Promise<CallResult<CapabilitiesResponse>> {
  return call<CapabilitiesResponse>('GET', '/capabilities', undefined, opts)
}

export function conformance(opts: ClientOptions = {}): Promise<CallResult<ConformanceResponse>> {
  return call<ConformanceResponse>('GET', '/conformance', undefined, opts)
}

export function natal(body: BirthInputRequest, opts: ClientOptions = {}): Promise<CallResult<NatalChart>> {
  return call<NatalChart>('POST', '/natal', body, opts)
}

export function transit(body: TransitRequest, opts: ClientOptions = {}): Promise<CallResult<TransitState>> {
  return call<TransitState>('POST', '/transit', body, opts)
}

export function proposeEffective(body: ProposeEffectiveRequest, opts: ClientOptions = {}): Promise<CallResult<EffectiveChart>> {
  return call<EffectiveChart>('POST', '/propose-effective', body, opts)
}

export function diagnose(body: DiagnoseRequest, opts: ClientOptions = {}): Promise<CallResult<WuxingDiagnosis>> {
  return call<WuxingDiagnosis>('POST', '/diagnose', body, opts)
}

export function advise(body: AdviseRequest, opts: ClientOptions = {}): Promise<CallResult<SoftAdvice[]>> {
  return call<SoftAdvice[]>('POST', '/advise', body, opts)
}
