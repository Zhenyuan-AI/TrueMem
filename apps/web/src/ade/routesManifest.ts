// Single source of truth for real backend HTTP routes consumed by /ade.
// Every tab or panel in /ade must resolve its URL through routePath() (zero hardcoded paths, zero empty shells).

export const ADE_ROUTES = {
  search: { method: 'GET', path: '/api/search', section: 'search' },
  pr_list: { method: 'GET', path: '/api/pr/list', section: 'tasks' },
  tasks_dashboard: { method: 'GET', path: '/api/tasks/dashboard', section: 'tasks' },
  tasks_create: { method: 'POST', path: '/api/tasks/create', section: 'tasks' },
  tasks_action: { method: 'POST', path: '/api/tasks/action', section: 'tasks' },
  proactive_dashboard: { method: 'GET', path: '/api/proactive/dashboard', section: 'tasks' },
  proactive_card_action: { method: 'POST', path: '/api/proactive/card_action', section: 'tasks' },
  dream_status: { method: 'GET', path: '/api/dream/status', section: 'automations' },
  dream_run: { method: 'POST', path: '/api/dream/run', section: 'automations' },
  proactive_status: { method: 'GET', path: '/api/proactive/status', section: 'automations' },
  proactive_run: { method: 'POST', path: '/api/proactive/run', section: 'automations' },
  bots_all: { method: 'GET', path: '/api/bots/all', section: 'bots' },
  bots_create: { method: 'POST', path: '/api/bots/create', section: 'bots' },
  bots_rename: { method: 'POST', path: '/v1/bots/rename', section: 'bots' },
  teams_list: { method: 'GET', path: '/v1/teams', section: 'bots' },
  teams_save: { method: 'POST', path: '/v1/teams', section: 'bots' },
  teams_delete: { method: 'POST', path: '/v1/teams/delete', section: 'bots' },
  teams_dispatch: { method: 'POST', path: '/v1/teams/dispatch', section: 'bots' },
  teams_export_pack: { method: 'POST', path: '/v1/teams/export-pack', section: 'bots' },
  workspace_list: { method: 'GET', path: '/api/workspace/list', section: 'bots' },
  workspace_read: { method: 'GET', path: '/api/workspace/read', section: 'bots' },
  workspace_grants: { method: 'GET', path: '/api/workspace/grants', section: 'bots' },
  ingest_note: { method: 'POST', path: '/api/ingest_note', section: 'bots' },
  overview: { method: 'GET', path: '/api/overview', section: 'memory' },
  connectors_detect: { method: 'GET', path: '/api/connectors/detect', section: 'memory' },
  auth_status: { method: 'GET', path: '/api/auth/status', section: 'settings' },
  cloud_sync_status: { method: 'GET', path: '/api/cloud_sync/status', section: 'settings' },
} as const

export type AdeRouteId = keyof typeof ADE_ROUTES

export function routePath(id: AdeRouteId, query?: Record<string, string>): string {
  const base = ADE_ROUTES[id].path
  if (!query) return base
  const qs = Object.entries(query)
    .filter(([, v]) => v !== '')
    .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`)
    .join('&')
  return qs ? `${base}?${qs}` : base
}

export function invalidationPrefixesForMutation(postPath: string): string[] {
  const clean = postPath.split('?')[0]
  const entry = (Object.values(ADE_ROUTES) as readonly { path: string; section: string }[]).find(
    (r) => clean === r.path || clean.startsWith(`${r.path}/`),
  )
  if (!entry) return []
  return (Object.values(ADE_ROUTES) as readonly { path: string; section: string }[])
    .filter((r) => r.section === entry.section || (entry.section === 'bots' && r.section === 'tasks'))
    .map((r) => r.path)
}
