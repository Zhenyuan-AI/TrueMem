// O6-Orca 控制台：Bot 实时生态列表（只读展示 GET /api/bot/profile 结果）。
// 五行在此仅作为 Bot 的隐性生态属性展示（advisory_only），不提供手动填表的独立算命入口。
import type { BotLiveProfile } from './types'
import { ELEMENT_ORDER, ELEMENT_ZH } from './types'

export interface BotEcologyPanelProps {
  profiles: BotLiveProfile[]
  query: string
  onQueryChange: (q: string) => void
  onRefresh: () => void
  loading: boolean
  error: string
  lastUpdated: string
}

function matches(p: BotLiveProfile, q: string): boolean {
  const needle = q.trim().toLowerCase()
  if (!needle) return true
  return (
    p.bot.toLowerCase().includes(needle) ||
    p.dominantElementZh.toLowerCase().includes(needle) ||
    p.stance.archetype.toLowerCase().includes(needle)
  )
}

function pct(v: number | undefined): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '0%'
  return `${Math.round(v * 1000) / 10}%`
}

function BirthSource({ source }: { source: string }) {
  const label = source === 'boss_set' ? '老板设定' : source === 'auto_join' ? '入驻自动' : source === 'auto_first_checkin' ? '首次打卡' : source === 'auto_now' ? '自动定盘' : source || '未知'
  return <span className="orca-tag">{label}</span>
}

export default function BotEcologyPanel(props: BotEcologyPanelProps) {
  const { profiles, query, onQueryChange, onRefresh, loading, error, lastUpdated } = props
  const shown = profiles.filter((p) => matches(p, query))

  return (
    <section className="orca-panel" aria-label="Bot 实时生态面板">
      <header className="orca-panel-head">
        <div>
          <h2>Bot 实时生态面板</h2>
          <p className="orca-sub">
            数据源：<code>GET /api/bot/profile</code> · 先天 70% × 当日流日 30% · 仅作协作倾向建议（advisory_only）
          </p>
        </div>
        <div className="orca-chips">
          <span className="orca-chip orca-chip-ok">Bot {profiles.length}</span>
          {profiles[0]?.todayDayPillar ? <span className="orca-chip">今日 {profiles[0].todayDayPillar} 日</span> : null}
        </div>
      </header>

      <div className="orca-toolbar">
        <input
          className="orca-input"
          type="search"
          placeholder="筛选：Bot / 主导五行 / 今日倾向"
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          aria-label="筛选 Bot"
        />
        <button className="orca-btn" type="button" onClick={onRefresh} disabled={loading}>
          {loading ? '刷新中…' : '立即刷新'}
        </button>
        {lastUpdated ? <span className="orca-meta">更新于 {lastUpdated}</span> : null}
      </div>

      {error ? <p className="orca-error" role="alert">读取 Bot 生态失败：{error}</p> : null}

      {shown.length === 0 ? (
        <p className="orca-empty">
          {profiles.length === 0
            ? '暂无 Bot 实时属性（可能 WUXING_ENABLED=0 已关闭生态驱动，或尚无 Bot 入驻）。'
            : '没有匹配筛选条件的 Bot。'}
        </p>
      ) : (
        <ul className="orca-cards">
          {shown.map((p) => (
            <li className="orca-card" key={p.bot}>
              <div className="orca-card-head">
                <strong className="orca-bot">{p.bot}</strong>
                <span className="orca-badge">{p.dominantElementZh || '—'} 主导</span>
                {p.stance.archetype ? <span className="orca-tag">{p.stance.archetype}</span> : null}
              </div>

              <div className="orca-bars" aria-label="实时五行能量">
                {ELEMENT_ORDER.map((k) => {
                  const v = p.liveScores[k] ?? 0
                  const isDom = k === p.dominantElement
                  return (
                    <div className="orca-bar-row" key={k}>
                      <span className="orca-bar-label">{ELEMENT_ZH[k]}</span>
                      <span className="orca-bar-track">
                        <span className={isDom ? 'orca-bar-fill is-dom' : 'orca-bar-fill'} style={{ width: pct(v) }} />
                      </span>
                      <span className="orca-bar-val">{pct(v)}</span>
                    </div>
                  )
                })}
              </div>

              {p.stance.decisionBias ? (
                <p className="orca-stance">
                  <strong>今日倾向：</strong>{p.stance.decisionBias}
                </p>
              ) : null}
              {p.stance.preferredTasks ? <p className="orca-meta">适配任务：{p.stance.preferredTasks}</p> : null}
              {p.stance.watchout ? <p className="orca-meta">留意：{p.stance.watchout}</p> : null}

              <div className="orca-card-foot">
                {p.birthLocalIso ? <span className="orca-meta">出厂 {p.birthLocalIso.replace('T', ' ').slice(0, 16)}</span> : null}
                <BirthSource source={p.birthSource} />
                {p.dayMasterZh ? <span className="orca-meta">日主 {p.dayMasterZh}</span> : null}
                {p.weakElementZh ? <span className="orca-meta">偏弱 {p.weakElementZh}</span> : null}
              </div>

              {p.handoffPeers.length > 0 ? (
                <p className="orca-peers">
                  <span className="orca-peers-title">相生接力：</span>
                  {p.handoffPeers.slice(0, 3).map((h) => (
                    <span className="orca-tag" key={`h-${h.bot}`}>{h.bot}{h.score !== null ? ` ${h.score.toFixed(2)}` : ''}</span>
                  ))}
                </p>
              ) : null}
              {p.reviewPeers.length > 0 ? (
                <p className="orca-peers">
                  <span className="orca-peers-title">相克审校：</span>
                  {p.reviewPeers.slice(0, 3).map((r) => (
                    <span className="orca-tag" key={`r-${r.bot}`}>{r.bot}{r.score !== null ? ` ${r.score.toFixed(2)}` : ''}</span>
                  ))}
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
