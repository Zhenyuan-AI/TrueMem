// O6-Orca 控制台主壳：极简协同工作台（在线 Worker 路由台 + Bot 实时生态面板）。
// 只读：不发起派单、不修改出厂时间；派单走 /v1/relay/dispatch（需 relay:order 权限，另行接入）。
import { useCallback, useEffect, useRef, useState } from 'react'
import { ConsoleApiError, getBotProfiles, getRelayWorkers } from './api'
import BotEcologyPanel from './BotEcologyPanel'
import WorkerRouteConsole from './WorkerRouteConsole'
import type { BotLiveProfile, RelayWorker } from './types'
import './console.css'

const POLL_MS = 20000

type TabKey = 'workers' | 'ecology'

interface LoadState {
  loading: boolean
  error: string
}

function errText(err: unknown): string {
  if (err instanceof ConsoleApiError) return `${err.code}（HTTP ${err.status}）${err.message}`
  return err instanceof Error ? err.message : '未知错误'
}

function nowLabel(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

export default function OrcaConsole() {
  const [tab, setTab] = useState<TabKey>('workers')
  const [workers, setWorkers] = useState<RelayWorker[]>([])
  const [profiles, setProfiles] = useState<BotLiveProfile[]>([])
  const [workerState, setWorkerState] = useState<LoadState>({ loading: true, error: '' })
  const [botState, setBotState] = useState<LoadState>({ loading: true, error: '' })
  const [workerQuery, setWorkerQuery] = useState('')
  const [botQuery, setBotQuery] = useState('')
  const [workerUpdated, setWorkerUpdated] = useState('')
  const [botUpdated, setBotUpdated] = useState('')
  const alive = useRef(true)

  const loadWorkers = useCallback(async () => {
    setWorkerState((s) => ({ loading: true, error: s.error }))
    try {
      const list = await getRelayWorkers({ timeoutMs: 10000 })
      if (!alive.current) return
      setWorkers(list)
      setWorkerUpdated(nowLabel())
      setWorkerState({ loading: false, error: '' })
    } catch (err) {
      if (!alive.current) return
      setWorkerState({ loading: false, error: errText(err) })
    }
  }, [])

  const loadBots = useCallback(async () => {
    setBotState((s) => ({ loading: true, error: s.error }))
    try {
      const list = await getBotProfiles({ timeoutMs: 10000 })
      if (!alive.current) return
      setProfiles(list)
      setBotUpdated(nowLabel())
      setBotState({ loading: false, error: '' })
    } catch (err) {
      if (!alive.current) return
      setBotState({ loading: false, error: errText(err) })
    }
  }, [])

  useEffect(() => {
    alive.current = true
    void loadWorkers()
    void loadBots()
    const timer = setInterval(() => {
      void loadWorkers()
      void loadBots()
    }, POLL_MS)
    return () => {
      alive.current = false
      clearInterval(timer)
    }
  }, [loadWorkers, loadBots])

  return (
    <div className="orca-root">
      <header className="orca-top">
        <div className="orca-brand">
          <span className="orca-logo" aria-hidden="true" />
          <div>
            <h1>TrueMem · Orca 控制台</h1>
            <p className="orca-sub">在线 Worker 路由台与 Bot 生态一览（只读）</p>
          </div>
        </div>
        <nav className="orca-tabs" aria-label="控制台分区">
          <button
            type="button"
            className={tab === 'workers' ? 'orca-tab is-active' : 'orca-tab'}
            onClick={() => setTab('workers')}
          >
            路由台 <span className="orca-tab-count">{workers.length}</span>
          </button>
          <button
            type="button"
            className={tab === 'ecology' ? 'orca-tab is-active' : 'orca-tab'}
            onClick={() => setTab('ecology')}
          >
            Bot 生态 <span className="orca-tab-count">{profiles.length}</span>
          </button>
        </nav>
      </header>

      <main className="orca-main">
        {tab === 'workers' ? (
          <WorkerRouteConsole
            workers={workers}
            query={workerQuery}
            onQueryChange={setWorkerQuery}
            onRefresh={() => void loadWorkers()}
            loading={workerState.loading}
            error={workerState.error}
            lastUpdated={workerUpdated}
          />
        ) : (
          <BotEcologyPanel
            profiles={profiles}
            query={botQuery}
            onQueryChange={setBotQuery}
            onRefresh={() => void loadBots()}
            loading={botState.loading}
            error={botState.error}
            lastUpdated={botUpdated}
          />
        )}
      </main>

      <footer className="orca-foot">
        <span>五行属性为隐性生态建议（advisory_only），仅供协作参考。</span>
      </footer>
    </div>
  )
}
