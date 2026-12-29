// O6-Orca 控制台：在线可控 Worker 路由台（只读展示 GET /v1/relay/workers 结果）。
import type { RelayWorker } from './types'

export interface WorkerRouteConsoleProps {
  workers: RelayWorker[]
  query: string
  onQueryChange: (q: string) => void
  onRefresh: () => void
  loading: boolean
  error: string
  lastUpdated: string
}

function matches(w: RelayWorker, q: string): boolean {
  const needle = q.trim().toLowerCase()
  if (!needle) return true
  return (
    w.workerId.toLowerCase().includes(needle) ||
    w.organ.toLowerCase().includes(needle) ||
    w.status.toLowerCase().includes(needle) ||
    w.capabilities.some((c) => c.toLowerCase().includes(needle))
  )
}

function fmtAge(sec: number | null): string {
  if (sec === null) return '—'
  if (sec < 60) return `${Math.round(sec)} 秒前`
  if (sec < 3600) return `${Math.floor(sec / 60)} 分前`
  return `${(sec / 3600).toFixed(1)} 小时前`
}

export default function WorkerRouteConsole(props: WorkerRouteConsoleProps) {
  const { workers, query, onQueryChange, onRefresh, loading, error, lastUpdated } = props
  const shown = workers.filter((w) => matches(w, query))
  const online = workers.filter((w) => w.online).length
  const busy = workers.filter((w) => w.online && w.status === 'busy').length

  return (
    <section className="orca-panel" aria-label="在线 Worker 路由台">
      <header className="orca-panel-head">
        <div>
          <h2>在线 Worker 路由台</h2>
          <p className="orca-sub">数据源：<code>GET /v1/relay/workers</code> · 每 20 秒自动刷新</p>
        </div>
        <div className="orca-chips">
          <span className="orca-chip orca-chip-ok">在线 {online}</span>
          <span className="orca-chip">忙碌 {busy}</span>
          <span className="orca-chip">总数 {workers.length}</span>
        </div>
      </header>

      <div className="orca-toolbar">
        <input
          className="orca-input"
          type="search"
          placeholder="筛选：Worker ID / 器官 / 能力 / 状态"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          aria-label="筛选 Worker"
        />
        <button className="orca-btn" type="button" onClick={onRefresh} disabled={loading}>
          {loading ? '刷新中…' : '立即刷新'}
        </button>
        {lastUpdated ? <span className="orca-meta">更新于 {lastUpdated}</span> : null}
      </div>

      {error ? <p className="orca-error" role="alert">读取 Worker 池失败：{error}</p> : null}

      {shown.length === 0 ? (
        <p className="orca-empty">
          {workers.length === 0 ? '暂无在线 Worker（等待 Worker 通过 /v1/relay/workers/register 注册）。' : '没有匹配筛选条件的 Worker。'}
        </p>
      ) : (
        <div className="orca-table-wrap">
          <table className="orca-table">
            <thead>
              <tr>
                <th>状态</th>
                <th>Worker</th>
                <th>所属器官</th>
                <th>能力</th>
                <th>模式</th>
                <th>最近心跳</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((w) => (
                <tr key={w.workerId}>
                  <td>
                    <span className={w.online ? 'orca-dot orca-dot-ok' : 'orca-dot orca-dot-off'} aria-hidden="true" />
                    <span className="orca-status">{w.online ? w.status : '离线'}</span>
                  </td>
                  <td className="orca-mono">{w.workerId}</td>
                  <td>{w.organ || '—'}</td>
                  <td>
                    <div className="orca-tags">
                      {w.capabilities.length === 0 ? <span className="orca-meta">—</span> : null}
                      {w.capabilities.slice(0, 6).map((c) => (
                        <span className="orca-tag" key={c}>{c}</span>
                      ))}
                      {w.capabilities.length > 6 ? <span className="orca-meta">+{w.capabilities.length - 6}</span> : null}
                    </div>
                  </td>
                  <td className="orca-mono">{w.mode}</td>
                  <td>{fmtAge(w.heartbeatAgeSec)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}
