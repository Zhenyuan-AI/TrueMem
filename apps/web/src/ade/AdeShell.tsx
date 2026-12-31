import { useEffect, useMemo, useRef, useState } from 'react'
import './ade.css'
import {
  apiGet,
  normalizeBots,
  normalizeTeams,
  normalizeWorkspaceEntries,
  type AdeBotItem,
  type AdeTeamItem,
  type AdeWorkspaceEntry,
} from './adeApi'
import { BotStage } from './AdeViews'
import { AdeDialog } from './AdeDialog'
import { AdeNavIcon, type AdeIconName } from './AdeIcons'
import { SettingsDialog } from './SettingsDialog'
import { BotsHubView } from './BotsHubView'
import { CommsView } from './CommsView'
import { DreamArchiveView } from './DreamArchiveView'
import { MotherVaultHome, type RingsSummaryPayload } from './MotherVaultHome'
import { type PersonaLedgerRow } from './PersonasLedgerView'
import { routePath } from './routesManifest'
import { TasksPaginatedView, type TicketsPagePayload } from './TasksPaginatedView'

type MainView = 'rings' | 'bots' | 'comms' | 'tasks' | 'dream' | 'bot' | 'search'
type AdeTheme = 'paper' | 'warm' | 'dark'

const THEME_CYCLE: { id: AdeTheme; label: string }[] = [
  { id: 'paper', label: '浅纸' },
  { id: 'warm', label: '暖卷' },
  { id: 'dark', label: '暗墨' },
]

interface BootstrapPayload {
  server_version?: string
  latency_ms?: number
  sentinel_health?: { status?: string; alert?: boolean; minutes_since_poll?: number | null }
  departments?: { id: string; name: string; function_tags?: string[]; members?: string[] }[]
  tickets_page?: TicketsPagePayload
  personas_page?: { items?: PersonaLedgerRow[]; total?: number }
  alumni_summary?: { total?: number }
  rings_summary?: RingsSummaryPayload
}

interface ReleaseProjectSummary {
  project_id: string
  display_name?: string
  latest_version?: string
}

const RAIL_TABS: { id: Exclude<MainView, 'bot' | 'search'>; icon: AdeIconName; label: string; title: string }[] = [
  { id: 'rings', icon: 'rings', label: '母仓', title: '光阴年轮 · 母仓主页' },
  { id: 'bots', icon: 'bots', label: '工位', title: '全舰工位 · 所有 Bot 与画像' },
  { id: 'comms', icon: 'phone', label: '私传', title: '跨设备私传 · 仅本人零脱敏' },
  { id: 'tasks', icon: 'tasks', label: '任务', title: '任务大厅 · SQLite 游标分页' },
  { id: 'dream', icon: 'dream', label: '晨间', title: '晨间交付与数据封存' },
]

export default function AdeShell() {
  const [view, setView] = useState<MainView>('rings')
  const [theme, setTheme] = useState<AdeTheme>(() => {
    try {
      const saved = window.localStorage.getItem('tm_ade_theme')
      if (saved === 'warm' || saved === 'dark' || saved === 'paper') return saved
    } catch {}
    return 'paper'
  })
  const [bootstrap, setBootstrap] = useState<BootstrapPayload | null>(null)
  const [loadError, setLoadError] = useState('')
  const [bots, setBots] = useState<AdeBotItem[]>([])
  const [teams, setTeams] = useState<AdeTeamItem[]>([])
  const [projects, setProjects] = useState<ReleaseProjectSummary[]>([])
  const [activeProject, setActiveProject] = useState('')
  const [refreshSeq, setRefreshSeq] = useState(0)
  const [activeBotName, setActiveBotName] = useState('')
  const [searchText, setSearchText] = useState('')
  const [searchResults, setSearchResults] = useState<unknown[]>([])
  const [searchError, setSearchError] = useState('')
  const [wsOpen, setWsOpen] = useState(false)
  const [wsFiles, setWsFiles] = useState<AdeWorkspaceEntry[]>([])
  const [wsGrantsCount, setWsGrantsCount] = useState(0)
  const [wsFolder, setWsFolder] = useState('')
  const [wsError, setWsError] = useState('')
  const [filePreview, setFilePreview] = useState<{ name: string; body: string } | null>(null)
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState<'auth' | 'sync'>('auth')
  const [settingsSummary, setSettingsSummary] = useState('')
  const searchInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    let alive = true
    setLoadError('')
    apiGet<BootstrapPayload>(routePath('bootstrap', { ticket_limit: '50', persona_limit: '20' }), 5_000)
      .then((b) => { if (alive) setBootstrap(b) })
      .catch((e) => {
        if (alive) setLoadError(`母仓首屏数据加载失败：${e instanceof Error ? e.message : String(e)}`)
      })
    Promise.all([
      apiGet(routePath('bots_all'), 5_000),
      apiGet(routePath('teams_list'), 5_000).catch((e) => ({ __err: e instanceof Error ? e.message : String(e), teams: [], display_names: {} })),
    ])
      .then(([botsPayload, teamsPayload]) => {
        if (!alive) return
        const { teams: tList, displayNames } = normalizeTeams(teamsPayload)
        setTeams(tList)
        const list = normalizeBots(botsPayload, displayNames)
        setBots(list)
        if (list.length > 0 && !activeBotName) setActiveBotName(list[0].name)
      })
      .catch((e) => {
        if (alive) setLoadError((prev) => prev || `工位列表加载失败：${e instanceof Error ? e.message : String(e)}`)
      })
    apiGet<{ projects?: ReleaseProjectSummary[] }>(routePath('releases_list'), 5_000)
      .then((r) => {
        if (!alive) return
        const arr = Array.isArray(r?.projects) ? r.projects : []
        setProjects(arr)
        if (arr.length > 0 && !activeProject) setActiveProject(arr[0].project_id)
      })
      .catch((e) => {
        if (alive) setLoadError((prev) => prev || `项目列表加载失败：${e instanceof Error ? e.message : String(e)}`)
      })
    return () => { alive = false }
  }, [refreshSeq])

  const activeBot = useMemo(
    () => bots.find((b) => b.name === activeBotName) || bots[0] || null,
    [bots, activeBotName],
  )

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        searchInputRef.current?.focus()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    if (!wsOpen || !activeBot) return
    let alive = true
    setWsError('')
    setFilePreview(null)
    Promise.all([
      apiGet(routePath('workspace_list', { bot: activeBot.name, folder: wsFolder })),
      apiGet<Record<string, unknown>>(routePath('workspace_grants', { bot: activeBot.name })).catch((e) => ({ __err: e instanceof Error ? e.message : String(e) })),
    ])
      .then(([d, g]) => {
        if (!alive) return
        setWsFiles(normalizeWorkspaceEntries(d))
        const gObj = g as Record<string, unknown>
        if (gObj && typeof gObj.__err === 'string' && gObj.__err) {
          setWsGrantsCount(0)
          setWsError(`授权信息加载失败：${gObj.__err}`)
        } else {
          setWsGrantsCount(Array.isArray(gObj?.grants) ? (gObj.grants as unknown[]).length : 0)
        }
      })
      .catch((e) => {
        if (!alive) return
        setWsFiles([])
        setWsError(`读取子仓失败：${e instanceof Error ? e.message : e}`)
      })
    return () => { alive = false }
  }, [wsOpen, activeBot, wsFolder])

  useEffect(() => {
    if (!settingsOpen) return
    let alive = true
    setSettingsSummary('加载中…')
    const url = settingsTab === 'auth' ? routePath('auth_status') : routePath('cloud_sync_status')
    apiGet<Record<string, unknown>>(url)
      .then((d) => {
        if (!alive) return
        if (settingsTab === 'auth') {
          setSettingsSummary(`登录状态：${d?.authenticated ? '已认证' : '未认证'} · 角色：${String(d?.role || '-')}`)
        } else {
          setSettingsSummary(`云同步状态：${String(d?.status || (d?.enabled ? '已启用' : '未启用'))}`)
        }
      })
      .catch((e) => alive && setSettingsSummary(`加载失败：${e instanceof Error ? e.message : e}`))
    return () => { alive = false }
  }, [settingsOpen, settingsTab])

  async function runSearch() {
    const q = searchText.trim()
    setView('search')
    setSearchError('')
    if (!q) { setSearchResults([]); return }
    try {
      const d = await apiGet<Record<string, unknown>>(routePath('search', { q }))
      const arr = Array.isArray(d?.results) ? d.results : Array.isArray(d?.items) ? d.items : []
      setSearchResults(arr.slice(0, 30))
    } catch (e) {
      setSearchResults([])
      setSearchError(`搜索失败：${e instanceof Error ? e.message : e}`)
    }
  }

  async function openFile(entry: AdeWorkspaceEntry) {
    if (!activeBot) return
    if (entry.isDir) {
      setWsFolder(entry.path.replace(/^\/+|\/+$/g, ''))
      return
    }
    try {
      const d = await apiGet<Record<string, unknown>>(
        routePath('workspace_read', { bot: activeBot.name, path: entry.path }),
        5_000,
      )
      setFilePreview({ name: entry.name, body: String(d?.content ?? d?.text ?? '').slice(0, 4000) })
    } catch (e) {
      setFilePreview({ name: entry.name, body: `读取失败：${e instanceof Error ? e.message : e}` })
    }
  }

  function openBotDetail(name: string) {
    setActiveBotName(name)
    setWsFolder('')
    setView('bot')
  }

  function cycleTheme() {
    const idx = THEME_CYCLE.findIndex((t) => t.id === theme)
    const next = THEME_CYCLE[(idx + 1) % THEME_CYCLE.length].id
    setTheme(next)
    try { window.localStorage.setItem('tm_ade_theme', next) } catch {}
  }

  const curMeta = RAIL_TABS.find((t) => t.id === view)
  const curThemeLabel = THEME_CYCLE.find((t) => t.id === theme)?.label || '浅纸'
  const headerSubtitle =
    view === 'bot' ? `${activeBot?.displayName || 'Bot'} 独立舱室` : view === 'search' ? `检索：${searchText}` : curMeta?.title || '光阴年轮 · 母仓主页'

  return (
    <div className="ade-shell" data-theme={theme}>
      {/* Original 64px Slim Icon Side Rail (Desktop) */}
      <aside className="ade-side-rail" aria-label="母仓导航栏">
        <div className="ade-rail-group">
          {RAIL_TABS.map((t) => (
            <button
              key={t.id}
              className={`ade-rail-btn ${view === t.id || (t.id === 'bots' && view === 'bot') ? 'active' : ''}`}
              onClick={() => setView(t.id)}
              title={t.title}
            >
              <span className="ade-rail-ico"><AdeNavIcon name={t.icon} size={17} /></span>
              <span className="ade-rail-txt">{t.label}</span>
            </button>
          ))}
        </div>
        <div className="ade-rail-group">
          <button className="ade-rail-btn" onClick={() => setSettingsOpen(true)} title="设置与认证">
            <span className="ade-rail-ico"><AdeNavIcon name="settings" size={17} /></span>
            <span className="ade-rail-txt">设置</span>
          </button>
          <div className="ade-rail-ver" data-testid="ade-version-badge">
            {bootstrap?.server_version ? `v${bootstrap.server_version}` : '—'}
          </div>
        </div>
      </aside>

      {/* Main Airy Paper Column */}
      <div className="ade-main-col">
        <header className="ade-topbar">
          <div className="ade-topbar-left">
            <span className="ade-dot on" />
            <strong className="ade-brand">TrueMem · 真忆母仓</strong>
            {projects.length > 1 && (
              <select
                className="ade-select"
                data-testid="ade-project-select"
                aria-label="切换托管项目"
                value={activeProject}
                onChange={(e) => setActiveProject(e.target.value)}
              >
                {projects.map((p) => (
                  <option key={p.project_id} value={p.project_id}>
                    {p.display_name || p.project_id}{p.latest_version ? ` v${p.latest_version}` : ''}
                  </option>
                ))}
              </select>
            )}
            <span className="ade-tab-pill">{headerSubtitle}</span>
            {bootstrap?.sentinel_health?.alert && (
              <span className="ade-sentinel-alert" title="本地哨兵心跳待检">哨兵待检</span>
            )}
          </div>
          <div className="ade-topbar-right">
            <input
              ref={searchInputRef}
              className="ade-top-search"
              placeholder="全仓检索 (Ctrl+K)"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && runSearch()}
            />
            <button
              className="ade-icon-btn ade-mob-only"
              data-testid="ade-mob-search-btn"
              aria-label="全仓检索"
              title="全仓检索"
              onClick={() => setView('search')}
            >
              <AdeNavIcon name="search" size={17} />
            </button>
            <button
              className="ade-icon-btn ade-mob-only"
              data-testid="ade-mob-settings-btn"
              aria-label="母仓设置"
              title="母仓设置"
              onClick={() => setSettingsOpen(true)}
            >
              <AdeNavIcon name="settings" size={17} />
            </button>
            {view === 'bot' && activeBot && (
              <button className="ade-btn" onClick={() => setWsOpen(true)}>子仓文件</button>
            )}
            <button
              className="ade-icon-btn"
              data-testid="ade-theme-toggle"
              onClick={cycleTheme}
              title={`切换主题（当前：${curThemeLabel}）`}
            >
              主题·{curThemeLabel}
            </button>
            <a href="/legacy" className="ade-icon-btn" data-testid="ade-legacy-link" title="临时回看旧版首页">旧版</a>
          </div>
        </header>

        <main className="ade-center">
          {loadError && (
            <div className="ade-error ade-stage-row" data-testid="ade-load-error" style={{ margin: '10px 16px 0' }}>
              <span>{loadError}</span>
              <button className="ade-btn" data-testid="ade-retry-btn" onClick={() => setRefreshSeq((n) => n + 1)}>
                重试加载
              </button>
            </div>
          )}
          {view === 'rings' && (
            <MotherVaultHome
              rings={bootstrap?.rings_summary || null}
              bots={bots}
              alumniTotal={bootstrap?.alumni_summary?.total || 0}
              sentinelStatus={bootstrap?.sentinel_health?.status || ''}
              bootstrapMs={bootstrap?.latency_ms}
              onOpenBots={() => setView('bots')}
              onSelectBot={openBotDetail}
              onOpenComms={() => setView('comms')}
              onOpenDream={() => setView('dream')}
            />
          )}
          {view === 'bots' && (
            <BotsHubView
              bots={bots}
              teams={teams}
              initialPersonas={bootstrap?.personas_page?.items}
              initialPersonasTotal={bootstrap?.personas_page?.total}
              initialDepartments={bootstrap?.departments}
              onSelectBot={openBotDetail}
              onRefresh={() => setRefreshSeq((n) => n + 1)}
            />
          )}
          {view === 'comms' && <CommsView bots={bots} />}
          {view === 'tasks' && <TasksPaginatedView initialPage={bootstrap?.tickets_page || null} />}
          {view === 'dream' && <DreamArchiveView />}
          {view === 'bot' && <BotStage bot={activeBot} />}
          {view === 'search' && (
            <>
              <div className="ade-stage-head">
                <h1 className="ade-stage-title">全仓检索：{searchText || '全部'}</h1>
                <div className="ade-action-bar" style={{ paddingBottom: 10 }}>
                  <input
                    className="ade-search-input"
                    style={{ flex: 1 }}
                    placeholder="输入关键词按回车搜索全仓记忆与工单…"
                    value={searchText}
                    onChange={(e) => setSearchText(e.target.value)}
                    onKeyDown={(e) => e.key === 'Enter' && runSearch()}
                  />
                  <button className="ade-btn primary" onClick={runSearch}>检索</button>
                </div>
              </div>
              <div className="ade-scroll ade-pad-stage">
                <div className="ade-stack">
                  {searchError && <div className="ade-error">{searchError}</div>}
                  {!searchError && searchResults.length === 0 ? (
                    <div className="ade-card ade-muted">输入关键词按回车搜索全仓记忆与工单。</div>
                  ) : searchResults.map((r, i) => {
                    const o = (r && typeof r === 'object' ? r : {}) as Record<string, unknown>
                    return (
                      <div key={i} className="ade-card ade-stack-sm">
                        <div style={{ fontWeight: 600 }}>{String(o.title || o.session_id || `结果 ${i + 1}`)}</div>
                        <div className="ade-muted">{String(o.snippet || o.content || '').slice(0, 220)}</div>
                      </div>
                    )
                  })}
                </div>
              </div>
            </>
          )}
        </main>

        {/* Mobile 5-Tab Native App Bottom Bar (<=768px) */}
        <nav className="ade-mob-nav" aria-label="移动端主导航">
          {RAIL_TABS.map((t) => (
            <button
              key={t.id}
              className={`ade-mob-tab ${view === t.id || (t.id === 'bots' && view === 'bot') ? 'active' : ''}`}
              onClick={() => setView(t.id)}
            >
              <span className="ade-mob-ico"><AdeNavIcon name={t.icon} size={17} /></span>
              <span>{t.label}</span>
            </button>
          ))}
        </nav>
      </div>

      {/* On-demand Workspace Files Modal (accessible Escape + focus restore + scroll lock) */}
      <AdeDialog
        open={Boolean(wsOpen && activeBot)}
        title={`${activeBot?.displayName || ''} · 专属子仓（授权 ${wsGrantsCount}）`}
        onClose={() => setWsOpen(false)}
      >
        {wsFolder && !filePreview && (
          <div className="ade-stage-row ade-muted">
            <span>/{wsFolder}</span>
            <button className="ade-btn" style={{ gap: 4 }} onClick={() => setWsFolder(wsFolder.split('/').slice(0, -1).join('/'))}><AdeNavIcon name="arrowLeft" size={13} /> 上级</button>
          </div>
        )}
        {wsError && <div className="ade-error">{wsError}</div>}
        {filePreview ? (
          <div className="ade-stack-sm">
            <div className="ade-stage-row">
              <strong>{filePreview.name}</strong>
              <button className="ade-btn" onClick={() => setFilePreview(null)}>返回列表</button>
            </div>
            <pre className="ade-pre-text" style={{ maxHeight: '55dvh', overflow: 'auto' }}>{filePreview.body}</pre>
          </div>
        ) : wsFiles.length === 0 ? (
          <div className="ade-muted">当前目录为空。</div>
        ) : wsFiles.map((f) => (
          <button key={f.path} className="ade-row-card" onClick={() => openFile(f)}>
            <span style={{ fontFamily: 'monospace', fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 5 }}>
              {f.isDir && <AdeNavIcon name="folder" size={14} />}
              {f.name}
            </span>
          </button>
        ))}
      </AdeDialog>

      {/* Commercial Settings Dialog (with real Logout + Export Backup actions) */}
      <SettingsDialog
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        settingsTab={settingsTab}
        onTabChange={setSettingsTab}
        settingsSummary={settingsSummary}
        serverVersion={bootstrap?.server_version}
      />
    </div>
  )
}
