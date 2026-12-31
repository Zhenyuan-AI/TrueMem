import { useEffect, useState } from 'react'
import { apiGet, type AdeBotItem } from './adeApi'
import { AdeDialog } from './AdeDialog'
import { AdeNavIcon } from './AdeIcons'
import { routePath } from './routesManifest'

export interface RingMonthItem {
  ym: string
  count: number
  highlight: string
}

export interface RingSessionItem {
  session_id: string
  platform: string
  date: string
  title: string
  turns: number
  summary: string
}

export interface RingsSummaryPayload {
  total_sessions: number
  total_messages: number
  native_sessions: number
  months: RingMonthItem[]
  recent_sessions: RingSessionItem[]
}

interface TurnRow {
  turn_no?: number
  role?: string
  content?: string
  ts?: string
}

export function MotherVaultHome({
  rings,
  bots,
  alumniTotal,
  sentinelStatus,
  bootstrapMs,
  onOpenBots,
  onSelectBot,
  onOpenComms,
  onOpenDream,
}: {
  rings: RingsSummaryPayload | null
  bots: AdeBotItem[]
  alumniTotal: number
  sentinelStatus: string
  bootstrapMs?: number
  onOpenBots: () => void
  onSelectBot: (name: string) => void
  onOpenComms: () => void
  onOpenDream: () => void
}) {
  const months = rings?.months || []
  const [selectedYm, setSelectedYm] = useState('')
  const [monthSessions, setMonthSessions] = useState<RingSessionItem[]>([])
  const [loadingMonth, setLoadingMonth] = useState(false)
  const [verbatim, setVerbatim] = useState<{ title: string; sid: string; turns: TurnRow[]; loading: boolean; err: string } | null>(null)

  const activeYm = selectedYm || (months.length > 0 ? months[months.length - 1].ym : '')
  const activeMonth = months.find((m) => m.ym === activeYm) || months[months.length - 1] || null
  const onlineCount = bots.filter((b) => b.online).length

  useEffect(() => {
    if (!selectedYm) {
      setMonthSessions(rings?.recent_sessions || [])
      return
    }
    let alive = true
    setLoadingMonth(true)
    apiGet<{ items?: Record<string, unknown>[] }>(routePath('snapshots', { month: selectedYm, page_size: '10' }), 10_000)
      .then((d) => {
        if (!alive) return
        const arr = Array.isArray(d?.items) ? d.items : []
        setMonthSessions(
          arr.map((x) => ({
            session_id: String(x.session_id || ''),
            platform: String(x.source_platform || x.platform || ''),
            date: String(x.date_str || x.date || ''),
            title: String(x.title || '未命名记忆'),
            turns: Number(x.turn_count || x.turns || 0),
            summary: String(x.summary || '').slice(0, 180),
          })),
        )
      })
      .catch(() => alive && setMonthSessions(rings?.recent_sessions || []))
      .finally(() => alive && setLoadingMonth(false))
    return () => { alive = false }
  }, [selectedYm, rings])

  async function openVerbatim(s: RingSessionItem) {
    setVerbatim({ title: s.title, sid: s.session_id, turns: [], loading: true, err: '' })
    try {
      const d = await apiGet<{ turns?: TurnRow[] }>(`${routePath('session_turns')}/${encodeURIComponent(s.session_id)}/turns?start=1&limit=30`, 15_000)
      setVerbatim({ title: s.title, sid: s.session_id, turns: Array.isArray(d?.turns) ? d.turns : [], loading: false, err: '' })
    } catch (e) {
      setVerbatim({ title: s.title, sid: s.session_id, turns: [], loading: false, err: `读取原文失败：${e instanceof Error ? e.message : e}` })
    }
  }

  const displayMonths = months.slice(-6)
  const sessionsToRender = selectedYm ? monthSessions : (rings?.recent_sessions || [])

  return (
    <div className="ade-scroll ade-vault-canvas">
      <div className="ade-vault-container">
        {/* Hero Mothership Card: Interactive Time-Rings + Vitality */}
        <section className="ade-vault-hero">
          <div className="ade-ring-col">
            <svg width="224" height="224" viewBox="0 0 260 260" aria-label="光阴年轮表盘" className="ade-ring-svg">
              <circle cx="130" cy="130" r="106" fill="none" stroke="#F0F0F2" strokeWidth="10" />
              <circle cx="130" cy="130" r="84" fill="none" stroke="#E4E4E7" strokeWidth="1.5" strokeDasharray="3 5" />
              <circle cx="130" cy="130" r="62" fill="none" stroke="#F0F0F2" strokeWidth="1" />
              {displayMonths.map((m, idx) => {
                const seg = 360 / Math.max(1, displayMonths.length)
                const startDeg = -90 + idx * seg + 4
                const endDeg = startDeg + Math.max(12, seg - 10)
                const r = 106
                const rad = (d: number) => (d * Math.PI) / 180
                const x1 = 130 + r * Math.cos(rad(startDeg))
                const y1 = 130 + r * Math.sin(rad(startDeg))
                const x2 = 130 + r * Math.cos(rad(endDeg))
                const y2 = 130 + r * Math.sin(rad(endDeg))
                const largeArc = endDeg - startDeg > 180 ? 1 : 0
                const sel = m.ym === activeYm
                return (
                  <path
                    key={m.ym}
                    d={`M ${x1.toFixed(1)} ${y1.toFixed(1)} A ${r} ${r} 0 ${largeArc} 1 ${x2.toFixed(1)} ${y2.toFixed(1)}`}
                    fill="none"
                    stroke={sel ? '#18181B' : idx >= displayMonths.length - 2 ? '#52525B' : '#A1A1AA'}
                    strokeWidth={sel ? 13 : 9}
                    strokeLinecap="round"
                    style={{ cursor: 'pointer' }}
                    onClick={() => setSelectedYm(m.ym)}
                  />
                )
              })}
              <text x="130" y="112" textAnchor="middle" fontSize="12" fill="#71717A">光阴年轮 · 母仓总脉</text>
              <text x="130" y="142" textAnchor="middle" fontSize="26" fontWeight="700" fill="#18181B">
                {(rings?.native_sessions ?? rings?.total_sessions ?? 0).toLocaleString()}
              </text>
              <text x="130" y="162" textAnchor="middle" fontSize="12" fill="#52525B">
                {activeMonth ? `${activeMonth.ym} · ${activeMonth.count} 条` : '记忆汇流就绪'}
              </text>
            </svg>
            {displayMonths.length > 0 && (
              <div className="ade-pill-strip" style={{ justifyContent: 'center', maxWidth: '100%' }}>
                <button className={`ade-pill ${!selectedYm ? 'active' : ''}`} onClick={() => setSelectedYm('')}>近期</button>
                {displayMonths.map((m) => (
                  <button key={m.ym} className={`ade-pill ${selectedYm === m.ym ? 'active' : ''}`} onClick={() => setSelectedYm(m.ym)}>
                    {m.ym.slice(5)}月
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="ade-hero-info">
            <div className="ade-stage-row">
              <div>
                <div className="ade-muted">母仓中枢 · 所有 Bot 记忆汇流地</div>
                <h1 className="ade-stage-title" style={{ margin: '4px 0 0' }}>
                  {activeMonth?.highlight || 'TrueMem · 真忆母仓'}
                </h1>
              </div>
              <span className="ade-pulse-chip">
                <span className="ade-dot on" style={{ marginRight: 6 }} />
                {sentinelStatus === 'online' ? '哨兵在线' : 'SQLite 热读'} {bootstrapMs ? `· ${bootstrapMs}ms` : ''}
              </span>
            </div>

            <div className="ade-kpi-grid">
              <div className="ade-kpi-box">
                <div className="ade-kpi-val">{bots.length}</div>
                <div className="ade-muted">在役 Bot 舱室 ({onlineCount}在线)</div>
              </div>
              <div className="ade-kpi-box">
                <div className="ade-kpi-val">{((rings?.total_messages || 0) / 1000).toFixed(1)}k</div>
                <div className="ade-muted">无损原文消息</div>
              </div>
              <div className="ade-kpi-box">
                <div className="ade-kpi-val">{alumniTotal}</div>
                <div className="ade-muted">退场无损档案</div>
              </div>
            </div>

            <div className="ade-action-bar">
              <button className="ade-btn primary" style={{ gap: 5 }} onClick={onOpenBots}>进入全舰 Bot 舱室 <AdeNavIcon name="arrowRight" size={14} /></button>
              <button className="ade-btn" onClick={onOpenComms}>跨设备传输助手</button>
              <button className="ade-btn" onClick={onOpenDream} style={{ gap: 5 }}>
                <AdeNavIcon name="dream" size={14} /> 晨间交付
              </button>
            </div>
          </div>
        </section>

        {/* All-Bots Mothership Fleet Pulse Strip */}
        <section className="ade-stack-sm">
          <div className="ade-stage-row">
            <strong style={{ fontSize: 13 }}>全舰 Bot 生命舱（所有 Bot 归属并汇流于此母仓）</strong>
            <button className="ade-icon-btn" style={{ gap: 4 }} onClick={onOpenBots}>查看全部 {bots.length} 席与画像账本 <AdeNavIcon name="arrowRight" size={13} /></button>
          </div>
          <div className="ade-fleet-grid">
            {bots.slice(0, 6).map((b) => (
              <button key={b.name} className="ade-row-card" onClick={() => onSelectBot(b.name)}>
                <div className="ade-stage-row">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                    <span className="ade-avatar">{b.displayName.slice(0, 1).toUpperCase()}</span>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 600, fontSize: 12.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{b.displayName}</div>
                      <div className="ade-muted" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{b.department || b.role}</div>
                    </div>
                  </div>
                  <span className={`ade-dot ${b.online ? 'on' : 'off'}`} />
                </div>
                <div className="ade-stage-row ade-muted" style={{ paddingTop: 4, borderTop: '1px solid #f4f4f5' }}>
                  <span>{b.online ? '在线' : b.lastSeen || '待唤醒'}</span>
                  <span>待办 {b.openTickets}</span>
                </div>
              </button>
            ))}
          </div>
        </section>

        {/* Live Time-Rings Memory Stream */}
        <section className="ade-stack-sm">
          <div className="ade-stage-row">
            <strong style={{ fontSize: 13 }}>
              {selectedYm ? `${selectedYm} 记忆刻度` : '最新汇入母仓的原生记忆'}
            </strong>
            {loadingMonth && <span className="ade-muted">读取中…</span>}
          </div>
          {sessionsToRender.length === 0 ? (
            <div className="ade-card ade-muted">当前刻度暂无原生会话记录。</div>
          ) : (
            <div className="ade-stack-sm">
              {sessionsToRender.map((s) => (
                <button key={s.session_id} className="ade-row-card" onClick={() => openVerbatim(s)}>
                  <div className="ade-stage-row">
                    <strong style={{ fontSize: 12.5, textAlign: 'left' }}>{s.title}</strong>
                    <span className="ade-badge">{s.platform || 'native'} · {s.date}</span>
                  </div>
                  {s.summary && <div className="ade-muted" style={{ textAlign: 'left' }}>{s.summary}</div>}
                </button>
              ))}
            </div>
          )}
        </section>
      </div>

      <AdeDialog open={Boolean(verbatim)} title={verbatim?.title || ''} onClose={() => setVerbatim(null)}>
        {verbatim && (
          <>
            <div className="ade-muted">session: {verbatim.sid}</div>
            {verbatim.loading && <div className="ade-muted">加载 100% 原始对话中…</div>}
            {verbatim.err && <div className="ade-error">{verbatim.err}</div>}
            {!verbatim.loading && !verbatim.err && verbatim.turns.map((t, idx) => (
              <div key={idx} className="ade-card ade-stack-sm">
                <div className="ade-muted">{t.role || 'turn'} · #{t.turn_no ?? idx + 1}</div>
                <pre className="ade-pre-text">{String(t.content || '').slice(0, 1200)}</pre>
              </div>
            ))}
          </>
        )}
      </AdeDialog>
    </div>
  )
}
