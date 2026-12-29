// Lightweight same-origin API client with in-memory SWR cache for <50ms tab switching.

import { invalidationPrefixesForMutation } from './routesManifest'

type Rec = Record<string, unknown>

export interface AdeBotItem {
  name: string
  displayName: string
  role: string
  department: string
  online: boolean
  checkinStatus: 'online' | 'never' | 'offline_long' | 'idle'
  lastSeen: string
  scheduleMode: string
  openTickets: number
}

export interface AdeTeamItem {
  teamId: string
  name: string
  lead: string
  members: string[]
  projectGoal: string
}

export interface AdePrItem {
  id: string
  title: string
  author: string
  status: string
  updated: string
}

export interface AdeTicketItem {
  id: string
  title: string
  assignee: string
  state: string
  priority: string
  updated: string
}

export interface AdeCardItem {
  id: string
  title: string
  summary: string
  status: string
}

export interface AdeWorkspaceEntry {
  name: string
  path: string
  isDir: boolean
  size: number
}

const _cache = new Map<string, { ts: number; data: unknown }>()
const DEFAULT_TTL_MS = 15_000

function rec(v: unknown): Rec {
  return v !== null && typeof v === 'object' && !Array.isArray(v) ? (v as Rec) : {}
}

function arr(v: unknown): unknown[] {
  return Array.isArray(v) ? v : []
}

function str(v: unknown, fb = ''): string {
  if (typeof v === 'string') return v.trim()
  if (typeof v === 'number' && Number.isFinite(v)) return String(v)
  return fb
}

export function invalidateCachePrefix(prefixes: string[]): void {
  for (const k of Array.from(_cache.keys())) {
    if (prefixes.some((p) => k.startsWith(p))) {
      _cache.delete(k)
    }
  }
}

function invalidateForMutation(postPath: string): void {
  const prefixes = invalidationPrefixesForMutation(postPath)
  if (prefixes.length > 0) {
    invalidateCachePrefix(prefixes)
    return
  }
  _cache.clear()
}

export async function apiGet<T = unknown>(path: string, ttlMs = DEFAULT_TTL_MS): Promise<T> {
  const now = Date.now()
  const hit = _cache.get(path)
  if (hit && now - hit.ts < ttlMs) {
    return hit.data as T
  }
  const resp = await fetch(path, {
    method: 'GET',
    headers: { accept: 'application/json' },
    credentials: 'same-origin',
  })
  const text = await resp.text()
  let parsed: unknown = null
  try {
    parsed = text ? JSON.parse(text) : null
  } catch {
    parsed = { raw: text }
  }
  if (!resp.ok) {
    throw new Error(`HTTP ${resp.status}`)
  }
  _cache.set(path, { ts: Date.now(), data: parsed })
  return parsed as T
}

export async function apiPost<T = unknown>(path: string, body: Rec): Promise<T> {
  const resp = await fetch(path, {
    method: 'POST',
    headers: { 'content-type': 'application/json', accept: 'application/json' },
    credentials: 'same-origin',
    body: JSON.stringify(body),
  })
  const text = await resp.text()
  let parsed: unknown = null
  try {
    parsed = text ? JSON.parse(text) : null
  } catch {
    parsed = { raw: text }
  }
  if (!resp.ok) {
    const errObj = rec(rec(parsed).error)
    throw new Error(str(errObj.message) || str(rec(parsed).error) || `HTTP ${resp.status}`)
  }
  // Scoped cache invalidation preserves <50ms switching on unrelated tabs
  invalidateForMutation(path)
  return parsed as T
}

export function normalizeBots(payload: unknown, displayNames: Record<string, string> = {}): AdeBotItem[] {
  const root = rec(payload)
  const list = arr(root.paired).length
    ? arr(root.paired)
    : arr(root.bots).length
      ? arr(root.bots)
      : arr(root.items).length
        ? arr(root.items)
        : arr(payload)
  const out: AdeBotItem[] = []
  const seen = new Set<string>()
  for (const item of list) {
    const o = rec(item)
    const name = str(o.agent) || str(o.name) || str(o.bot)
    if (!name || name === 'boss' || name === '_public' || seen.has(name)) continue
    seen.add(name)
    const rawChk = str(o.checkin_status).toLowerCase()
    const hrs = typeof o.hours_since_checkin === 'number' ? o.hours_since_checkin : null
    const online = o.online === true || rawChk === 'online' || str(o.status).toLowerCase() === 'online'
    let checkinStatus: AdeBotItem['checkinStatus'] = 'idle'
    if (online) checkinStatus = 'online'
    else if (rawChk === 'never' || (!o.last_seen && !o.last_checkin && hrs === null)) checkinStatus = 'never'
    else if ((hrs !== null && hrs >= 24) || rawChk === 'stale' || rawChk === 'offline') checkinStatus = 'offline_long'
    const dn = displayNames[name] || str(o.display_name) || name
    out.push({
      name,
      displayName: dn,
      role: str(o.role) || str(o.title) || '协作伙伴',
      department: str(o.department) || str(o.dept) || '',
      online,
      checkinStatus,
      lastSeen: hrs !== null ? `${hrs}h前` : str(o.last_seen) || str(o.last_checkin) || '',
      scheduleMode: str(o.schedule_mode) || 'scheduled',
      openTickets: typeof o.ticket_count === 'number' ? o.ticket_count : typeof o.open_count === 'number' ? o.open_count : 0,
    })
  }
  out.sort((a, b) => Number(b.online) - Number(a.online) || a.displayName.localeCompare(b.displayName))
  return out
}

export function normalizeTeams(payload: unknown): { teams: AdeTeamItem[]; displayNames: Record<string, string> } {
  const root = rec(payload)
  const dnRaw = rec(root.display_names)
  const displayNames: Record<string, string> = {}
  for (const k of Object.keys(dnRaw)) {
    const v = str(dnRaw[k])
    if (v) displayNames[k] = v
  }
  const teams = arr(root.teams).map((item) => {
    const o = rec(item)
    return {
      teamId: str(o.team_id),
      name: str(o.name) || '未命名团队',
      lead: str(o.lead),
      members: arr(o.members).map((m) => str(m)).filter(Boolean),
      projectGoal: str(o.project_goal),
    }
  }).filter((t) => t.teamId)
  return { teams, displayNames }
}

export function normalizePrs(payload: unknown): AdePrItem[] {
  const root = rec(payload)
  const list = arr(root.prs).length ? arr(root.prs) : arr(root.items).length ? arr(root.items) : arr(payload)
  return list.slice(0, 80).map((item, idx) => {
    const o = rec(item)
    return {
      id: str(o.id) || str(o.pr_id) || `PR-${idx + 1}`,
      title: str(o.title) || str(o.path) || str(o.name) || '未命名 PR',
      author: str(o.author) || str(o.bot) || str(o.agent) || '-',
      status: str(o.status) || str(o.state) || 'open',
      updated: str(o.updated_at) || str(o.created_at) || '-',
    }
  })
}

export function normalizeTickets(payload: unknown): AdeTicketItem[] {
  const root = rec(payload)
  const list = arr(root.tickets).length ? arr(root.tickets) : arr(root.items).length ? arr(root.items) : arr(payload)
  return list.map((item) => {
    const o = rec(item)
    return {
      id: str(o.id),
      title: str(o.title) || '未命名工单',
      assignee: str(o.assignee) || str(o.owner) || '公共池',
      state: str(o.state) || str(o.status) || 'open',
      priority: str(o.priority) || 'P2',
      updated: str(o.updated_at) || str(o.created_at) || '-',
    }
  })
}

export function normalizeCards(payload: unknown): AdeCardItem[] {
  const root = rec(payload)
  const list = arr(root.cards).length ? arr(root.cards) : arr(root.items)
  return list.slice(0, 40).map((item, idx) => {
    const o = rec(item)
    return {
      id: str(o.id) || `CARD-${idx + 1}`,
      title: str(o.title) || str(o.headline) || '待处理事项',
      summary: str(o.summary) || str(o.description) || str(o.body) || '',
      status: str(o.status) || str(o.state) || 'pending',
    }
  })
}

export function normalizeWorkspaceEntries(payload: unknown): AdeWorkspaceEntry[] {
  const root = rec(payload)
  const list = arr(root.entries).length ? arr(root.entries) : arr(root.items)
  return list.map((item) => {
    const o = rec(item)
    return {
      name: str(o.name),
      path: str(o.path) || str(o.rel_path) || str(o.name),
      isDir: o.is_dir === true || str(o.type) === 'dir',
      size: typeof o.size === 'number' ? o.size : 0,
    }
  })
}
