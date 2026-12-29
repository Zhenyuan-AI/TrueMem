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
import { AutomationsStage, BotStage, MemoryStage } from './AdeViews'
import { BotDirectoryView } from './BotDirectoryView'
import { CommsView } from './CommsView'
import { PersonasLedgerView, type PersonaLedgerRow } from './PersonasLedgerView'
import { routePath } from './routesManifest'
import { TasksPaginatedView, type TicketsPagePayload } from './TasksPaginatedView'
import { TeamSquadView } from './TeamSquadView'

type MainView = 'tasks' | 'comms' | 'personas' | 'automations' | 'directory' | 'teams' | 'bot' | 'memory' | 'search'
type RightTab = 'home' | 'files' | 'connect'

interface BootstrapPayload {
  server_version?: string
  sentinel_health?: { status?: string; alert?: boolean; minutes_since_poll?: number | null }
  departments?: { id: string; name: string; function_tags?: string[]; members?: string[] }[]
  tickets_page?: TicketsPagePayload
  personas_page?: { items?: PersonaLedgerRow[]; total?: number }
  personal_transfer_count?: number
}

export default function AdeShell() {
  const isNarrowInit = typeof window !== 'undefined' && window.innerWidth <= 768
  const [view, setView] = useState<MainView>('tasks')
  const [bootstrap, setBootstrap] = useState<BootstrapPayload | null>(null)
  const [bots, setBots] = useState<AdeBotItem[]>([])
  const [teams, setTeams] = useState<AdeTeamItem[]>([])
  const [botsError, setBotsError] = useState('')
  const [refreshSeq, setRefreshSeq] = useState(0)
  const [activeBotName, setActiveBotName] = useState('')
  const [leftOpen, setLeftOpen] = useState(!isNarrowInit)
  const [rightOpen, setRightOpen] = useState(!isNarrowInit)
  const [rightTab, setRightTab] = useState<RightTab>('home')
  const [searchText, setSearchText] = useState('')
  const [searchResults, setSearchResults] = useState<unknown[]>([])
  const [searchError, setSearchError] = useState('')
  const [wsFiles, setWsFiles] = useState<AdeWorkspaceEntry[]>([])
  const [wsFolder, setWsFolder] = useState('')
  const [wsError, setWsError] = useState('')
  const [filePreview, setFilePreview] = useState<{ name: string; body: string } | null>(null)
  const searchInputRef = useRef<HTMLInputElement | null>(null)
  const [grants, setGrants] = useState<unknown[]>([])
  const [grantsError, setGrantsError] = useState('')
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [settingsTab, setSettingsTab] = useState<'auth' | 'sync'>('auth')
  const [settingsSummary, setSettingsSummary] = useState<string>('')

  useEffect(() => {
    let alive = true
    setBotsError('')
    apiGet<BootstrapPayload>(routePath('bootstrap', { ticket_limit: '50', persona_limit: '20' }), 5_000)
      .then((b) => alive && setBootstrap(b))
      .catch(() => {})
    Promise.all([
      apiGet(routePath('bots_all'), 5_000),
      apiGet(routePath('teams_list'), 5_000).catch(() => ({ teams: [], display_names: {} })),
    ])
      .then(([botsPayload, teamsPayload]) => {
        if (!alive) return
        const { teams: tList, displayNames } = normalizeTeams(teamsPayload)
        setTeams(tList)
        const list = normalizeBots(botsPayload, displayNames)
        setBots(list)
        if (list.length > 0 && !activeBotName) setActiveBotName(list[0].name)
      })
      .catch((e) => alive && setBotsError(`加载伙伴失败：${e instanceof Error ? e.message : e}`))
    return () => { alive = false }
  }, [refreshSeq])

  function selectView(next: MainView) {
    setView(next)
    if (typeof window !== 'undefined' && window.innerWidth <= 768) setLeftOpen(false)
  }

  const activeBot = useMemo(
    () => bots.find((b) => b.name === activeBotName) || bots[0] || null,
    [bots, activeBotName],
  )

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setLeftOpen(true)
        setTimeout(() => searchInputRef.current?.focus(), 0)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    setWsFolder('')
    setFilePreview(null)
  }, [activeBotName])

  useEffect(() => {
    if (!activeBot || !rightOpen) return
    let alive = true
    setFilePreview(null)
    if (rightTab === 'files') {
      setWsError('')
      apiGet(routePath('workspace_list', { bot: activeBot.name, folder: wsFolder }))
        .then((d) => alive && setWsFiles(normalizeWorkspaceEntries(d)))
        .catch((e) => {
          if (!alive) return
          setWsFiles([])
          setWsError(`读取子仓失败：${e instanceof Error ? e.message : e}`)
        })
    } else if (rightTab === 'connect') {
      setGrantsError('')
      apiGet(routePath('workspace_grants', { bot: activeBot.name }))
        .then((d: unknown) => {
          if (!alive) return
          const rec = d && typeof d === 'object' ? (d as Record<string, unknown>) : {}
          setGrants(Array.isArray(rec.grants) ? rec.grants : [])
        })
        .catch((e) => {
          if (!alive) return
          setGrants([])
          setGrantsError(`读取授权失败：${e instanceof Error ? e.message : e}`)
        })
    }
    return () => { alive = false }
  }, [activeBot, rightTab, rightOpen, wsFolder])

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

  function goParentFolder() {
    const parts = wsFolder.split('/').filter(Boolean)
    parts.pop()
    setWsFolder(parts.join('/'))
  }

  const onlineCount = bots.filter((b) => b.online).length

  return (
    <div className="ade-shell">
      <header className="ade-topbar">
        <div className="ade-topbar-left">
          <button className="ade-icon-btn" onClick={() => setLeftOpen((v) => !v)} title="切换左栏">☰</button>
          <span className="ade-tab-pill">
            {view === 'tasks' ? '任务大厅' : view === 'comms' ? '通讯中心' : view === 'personas' ? '画像与信用账本' : view === 'automations' ? '自动化' : view === 'directory' ? '伙伴名录' : view === 'teams' ? '团队群组' : view === 'memory' ? '记忆与数据源' : view === 'search' ? '搜索' : activeBot?.displayName || 'Bots'}
          </span>
          {bootstrap?.sentinel_health?.alert && (
            <span className="ade-sentinel-alert" title="本地哨兵心跳超时或未轮询">哨兵待检查</span>
          )}
        </div>
        <div className="ade-topbar-right">
          <a href="/" className="ade-icon-btn" style={{ textDecoration: 'none' }}>旧版入口</a>
          <button className="ade-icon-btn" onClick={() => setRightOpen((v) => !v)} title="切换右栏">◫</button>
          <button className="ade-icon-btn" onClick={() => setSettingsOpen(true)} title="设置">⚙</button>
        </div>
      </header>

      <div className="ade-body">
        {leftOpen && (
          <aside className="ade-left">
            <div className="ade-search-wrap">
              <input
                ref={searchInputRef}
                className="ade-search-input"
                placeholder="搜索 (Ctrl+K)"
                value={searchText}
                onChange={(e) => setSearchText(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && runSearch()}
              />
            </div>

            <div className="ade-nav-section">
              <button className={`ade-nav-btn ${view === 'tasks' ? 'active' : ''}`} onClick={() => selectView('tasks')}>
                <span>任务大厅</span>
              </button>
              <button className={`ade-nav-btn ${view === 'comms' ? 'active' : ''}`} onClick={() => selectView('comms')}>
                <span>通讯中心</span>
              </button>
              <button className={`ade-nav-btn ${view === 'directory' ? 'active' : ''}`} onClick={() => selectView('directory')}>
                <span>员工工位 ({bots.length})</span>
              </button>
              <button className={`ade-nav-btn ${view === 'personas' ? 'active' : ''}`} onClick={() => selectView('personas')}>
                <span>画像与信用账本</span>
              </button>
              <button className={`ade-nav-btn ${view === 'teams' ? 'active' : ''}`} onClick={() => selectView('teams')}>
                <span>团队群组 ({teams.length})</span>
              </button>
              <button className={`ade-nav-btn ${view === 'automations' ? 'active' : ''}`} onClick={() => selectView('automations')}>
                <span>自动化</span>
              </button>
            </div>

            <div className="ade-divider" />

            <div className="ade-scroll">
              <div className="ade-sec-label">
                <span>Bots ({bots.length})</span>
                <button className="ade-icon-btn" style={{ padding: '0 6px' }} onClick={() => setView('directory')} title="极速加人与批量改名">+</button>
              </div>
              {botsError && <div style={{ padding: '4px 8px', color: '#b91c1c', fontSize: 11.5 }}>{botsError}</div>}
              {bots.map((b) => (
                <button
                  key={b.name}
                  className={`ade-bot-row ${view === 'bot' && activeBot?.name === b.name ? 'active' : ''}`}
                  onClick={() => { setActiveBotName(b.name); setView('bot') }}
                >
                  <span className="ade-avatar">{b.displayName.slice(0, 1).toUpperCase()}</span>
                  <div style={{ minWidth: 0, flex: 1 }}>
                    <div style={{ fontSize: 12.5, fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{b.displayName}</div>
                    <div style={{ fontSize: 11.5, color: '#71717a', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{b.department || b.role}</div>
                  </div>
                  <span className={`ade-dot ${b.online ? 'on' : 'off'}`} />
                </button>
              ))}

              <div className="ade-divider" />
              <div className="ade-sec-label"><span>记忆</span></div>
              <button className={`ade-nav-btn ${view === 'memory' ? 'active' : ''}`} onClick={() => setView('memory')}>
                <span>记忆与数据源</span>
              </button>
            </div>

            <div className="ade-left-footer">
              <button className="ade-nav-btn" onClick={() => setSettingsOpen(true)}>
                <span>设置</span>
              </button>
            </div>
          </aside>
        )}

        <main className="ade-center">
          {view === 'tasks' && <TasksPaginatedView initialPage={bootstrap?.tickets_page || null} />}
          {view === 'comms' && <CommsView bots={bots} />}
          {view === 'personas' && (
            <PersonasLedgerView
              initialPersonas={bootstrap?.personas_page?.items}
              initialTotal={bootstrap?.personas_page?.total}
              initialDepartments={bootstrap?.departments}
            />
          )}
          {view === 'automations' && <AutomationsStage />}
          {view === 'directory' && (
            <BotDirectoryView
              bots={bots}
              teams={teams}
              onSelectBot={(nm) => { setActiveBotName(nm); setView('bot') }}
              onRefresh={() => setRefreshSeq((n) => n + 1)}
            />
          )}
          {view === 'teams' && (
            <TeamSquadView
              bots={bots}
              teams={teams}
              onRefresh={() => setRefreshSeq((n) => n + 1)}
            />
          )}
          {view === 'bot' && <BotStage bot={activeBot} />}
          {view === 'memory' && <MemoryStage />}
          {view === 'search' && (
            <>
              <div className="ade-stage-head">
                <h1 className="ade-stage-title">搜索：{searchText || '全部'}</h1>
              </div>
              <div className="ade-scroll" style={{ padding: 20, display: 'flex', flexDirection: 'column', gap: 10 }}>
                {searchError && <div className="ade-card" style={{ color: '#b91c1c' }}>{searchError}</div>}
                {!searchError && searchResults.length === 0 ? (
                  <div className="ade-card" style={{ color: '#71717a' }}>输入关键词按回车搜索全仓记忆与工单。</div>
                ) : searchResults.map((r, i) => {
                  const o = (r && typeof r === 'object' ? r : {}) as Record<string, unknown>
                  return (
                    <div key={i} className="ade-card">
                      <div style={{ fontWeight: 600 }}>{String(o.title || o.session_id || `结果 ${i + 1}`)}</div>
                      <div style={{ color: '#52525b', marginTop: 4, fontSize: 12 }}>{String(o.snippet || o.content || '').slice(0, 220)}</div>
                    </div>
                  )
                })}
              </div>
            </>
          )}
        </main>

        {rightOpen && (
          <aside className="ade-right">
            <div className="ade-rtabs">
              <button className={`ade-rtab ${rightTab === 'home' ? 'active' : ''}`} onClick={() => setRightTab('home')}>主页</button>
              <button className={`ade-rtab ${rightTab === 'files' ? 'active' : ''}`} onClick={() => setRightTab('files')}>文件</button>
              <button className={`ade-rtab ${rightTab === 'connect' ? 'active' : ''}`} onClick={() => setRightTab('connect')}>连接</button>
            </div>
            <div className="ade-scroll" style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 10 }}>
              {rightTab === 'home' && activeBot && (
                <>
                  <div className="ade-card" style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                    <span className="ade-avatar">{activeBot.displayName.slice(0, 1).toUpperCase()}</span>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{activeBot.displayName}</div>
                      <div style={{ fontSize: 11.5, color: '#71717a' }}>{activeBot.online ? '在线' : '离线'} · {activeBot.scheduleMode}</div>
                    </div>
                  </div>
                  <div className="ade-card" style={{ fontSize: 12, color: '#52525b' }}>
                    <div style={{ fontWeight: 600, color: '#18181b', marginBottom: 4 }}>岗位</div>
                    {activeBot.role}{activeBot.department ? `（${activeBot.department}）` : ''}
                  </div>
                </>
              )}

              {rightTab === 'files' && (
                <>
                  {wsFolder && !filePreview && (
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 11.5, color: '#71717a' }}>
                      <span style={{ fontFamily: 'monospace', overflow: 'hidden', textOverflow: 'ellipsis' }}>/{wsFolder}</span>
                      <button className="ade-btn" style={{ padding: '2px 8px' }} onClick={goParentFolder}>← 上级</button>
                    </div>
                  )}
                  {wsError && <div className="ade-card" style={{ color: '#b91c1c', fontSize: 12 }}>{wsError}</div>}
                  {!wsError && filePreview ? (
                    <div className="ade-card" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <strong style={{ fontSize: 12 }}>{filePreview.name}</strong>
                        <button className="ade-btn" style={{ padding: '2px 8px' }} onClick={() => setFilePreview(null)}>返回</button>
                      </div>
                      <pre style={{ margin: 0, whiteSpace: 'pre-wrap', wordBreak: 'break-word', fontSize: 11.5, color: '#3f3f46' }}>{filePreview.body}</pre>
                    </div>
                  ) : !wsError && wsFiles.length === 0 ? (
                    <div className="ade-card" style={{ color: '#71717a', fontSize: 12 }}>当前目录为空。</div>
                  ) : wsFiles.map((f) => (
                    <button key={f.path} className="ade-card" style={{ textAlign: 'left', cursor: 'pointer' }} onClick={() => openFile(f)}>
                      <div style={{ fontFamily: 'monospace', fontSize: 12 }}>{f.isDir ? `📁 ${f.name}` : f.name}</div>
                    </button>
                  ))}
                </>
              )}

              {rightTab === 'connect' && (
                <div className="ade-card" style={{ fontSize: 12, color: grantsError ? '#b91c1c' : '#52525b' }}>
                  <div style={{ fontWeight: 600, color: '#18181b', marginBottom: 6 }}>授权与连接</div>
                  {grantsError ? grantsError : grants.length === 0 ? '默认标准最小权限连接。' : `${grants.length} 项定向授权已生效。`}
                </div>
              )}
            </div>
          </aside>
        )}
      </div>

      <nav className="ade-mob-nav" aria-label="移动端主导航">
        <button className={`ade-mob-tab ${view === 'tasks' ? 'active' : ''}`} onClick={() => selectView('tasks')}>任务</button>
        <button className={`ade-mob-tab ${view === 'comms' ? 'active' : ''}`} onClick={() => selectView('comms')}>通讯</button>
        <button className={`ade-mob-tab ${view === 'directory' || view === 'bot' ? 'active' : ''}`} onClick={() => selectView('directory')}>工位</button>
        <button className={`ade-mob-tab ${view === 'personas' ? 'active' : ''}`} onClick={() => selectView('personas')}>画像</button>
      </nav>

      <footer className="ade-statusbar">
        <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
            <span className="ade-dot on" /> TrueMem ADE {bootstrap?.server_version ? `v${bootstrap.server_version}` : ''}
          </span>
          <span>在线：{onlineCount} / {bots.length}</span>
        </div>
        <div>{bootstrap?.sentinel_health?.status === 'online' ? '哨兵在线' : 'SQLite 热读就绪'}</div>
      </footer>

      {settingsOpen && (
        <div className="ade-modal-overlay">
          <div className="ade-topbar">
            <button className="ade-icon-btn" onClick={() => setSettingsOpen(false)}>← 返回工作台</button>
            <span style={{ fontSize: 12, color: '#71717a' }}>设置</span>
            <button className="ade-icon-btn" onClick={() => setSettingsOpen(false)}>✕</button>
          </div>
          <div className="ade-body">
            <aside className="ade-left" style={{ width: 200 }}>
              <div className="ade-nav-section" style={{ paddingTop: 10 }}>
                <button className={`ade-nav-btn ${settingsTab === 'auth' ? 'active' : ''}`} onClick={() => setSettingsTab('auth')}>认证与安全</button>
                <button className={`ade-nav-btn ${settingsTab === 'sync' ? 'active' : ''}`} onClick={() => setSettingsTab('sync')}>云同步与备份</button>
              </div>
            </aside>
            <main className="ade-center" style={{ padding: 20, overflowY: 'auto' }}>
              <div className="ade-card" style={{ maxWidth: 560, fontSize: 13 }}>{settingsSummary}</div>
            </main>
          </div>
        </div>
      )}
    </div>
  )
}
