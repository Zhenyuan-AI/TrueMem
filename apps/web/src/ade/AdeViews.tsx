import { useEffect, useState } from 'react'
import { AdeNavIcon } from './AdeIcons'
import {
  apiGet,
  apiPost,
  normalizeCards,
  normalizePrs,
  normalizeTickets,
  type AdeBotItem,
  type AdeCardItem,
  type AdePrItem,
  type AdeTicketItem,
} from './adeApi'
import { ConfirmActionDialog, type PendingConfirmAction } from './ConfirmActionDialog'
import { routePath } from './routesManifest'

const PAGE_SIZE = 30

export function TasksStage() {
  const [tab, setTab] = useState<'pr' | 'tickets' | 'cards'>('pr')
  const [prs, setPrs] = useState<AdePrItem[]>([])
  const [tickets, setTickets] = useState<AdeTicketItem[]>([])
  const [cards, setCards] = useState<AdeCardItem[]>([])
  const [pageLimit, setPageLimit] = useState(PAGE_SIZE)
  const [loading, setLoading] = useState(false)
  const [errMsg, setErrMsg] = useState('')
  const [selectedTicket, setSelectedTicket] = useState<AdeTicketItem | null>(null)
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirmAction | null>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)
  const [actionNotice, setActionNotice] = useState('')

  useEffect(() => {
    let alive = true
    setLoading(true)
    setErrMsg('')
    if (tab === 'pr') {
      apiGet(routePath('pr_list'))
        .then((d) => alive && setPrs(normalizePrs(d)))
        .catch((e) => alive && setErrMsg(`加载 PR 失败：${e instanceof Error ? e.message : e}`))
        .finally(() => alive && setLoading(false))
    } else if (tab === 'tickets') {
      apiGet(routePath('tasks_dashboard'))
        .then((d) => alive && setTickets(normalizeTickets(d)))
        .catch((e) => alive && setErrMsg(`加载工单失败：${e instanceof Error ? e.message : e}`))
        .finally(() => alive && setLoading(false))
    } else {
      apiGet(routePath('proactive_dashboard'))
        .then((d) => alive && setCards(normalizeCards(d)))
        .catch((e) => alive && setErrMsg(`加载待确认事项失败：${e instanceof Error ? e.message : e}`))
        .finally(() => alive && setLoading(false))
    }
    return () => { alive = false }
  }, [tab])

  async function handleTicketAction(id: string, action: string) {
    try {
      await apiPost(routePath('tasks_action'), { id, action })
      setActionNotice(`工单 ${id} 已执行 ${action}`)
      setTickets((prev) => prev.map((t) => (t.id === id ? { ...t, state: action === 'close' || action === 'approve' ? 'done' : 'in_progress' } : t)))
      setSelectedTicket(null)
    } catch (e) {
      setErrMsg(`工单操作失败：${e instanceof Error ? e.message : e}`)
    }
  }

  async function handleCardAction(id: string, action: string) {
    try {
      await apiPost(routePath('proactive_card_action'), { card_id: id, action })
      setCards((prev) => prev.map((c) => (c.id === id ? { ...c, status: action } : c)))
    } catch (e) {
      setErrMsg(`操作失败：${e instanceof Error ? e.message : e}`)
    }
  }

  return (
    <>
      <div className="ade-stage-head">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
          <h1 className="ade-stage-title" style={{ margin: 0 }}>任务</h1>
          {loading && <span style={{ fontSize: 12, color: '#71717a' }}>同步中…</span>}
        </div>
        <div className="ade-subtabs">
          <button className={`ade-subtab ${tab === 'pr' ? 'active' : ''}`} onClick={() => setTab('pr')}>PR</button>
          <button className={`ade-subtab ${tab === 'tickets' ? 'active' : ''}`} onClick={() => { setTab('tickets'); setPageLimit(PAGE_SIZE) }}>工单与议题</button>
          <button className={`ade-subtab ${tab === 'cards' ? 'active' : ''}`} onClick={() => setTab('cards')}>待确认事项</button>
        </div>
      </div>

      <div className="ade-scroll" style={{ padding: 0 }}>
        {actionNotice && (
          <div style={{ padding: '8px 20px', background: '#fafafa', borderBottom: '1px solid #e5e7eb', fontSize: 12 }}>
            {actionNotice}
          </div>
        )}
        {errMsg && (
          <div style={{ padding: '10px 20px', color: '#b91c1c', fontSize: 12, display: 'flex', alignItems: 'center', gap: 10 }}>
            <span>{errMsg}</span>
          </div>
        )}

        {tab === 'pr' && !errMsg && (
          <table className="ade-table">
            <thead>
              <tr><th>ID</th><th>标题 / 上下文</th><th>提交方</th><th>状态</th><th>已更新</th></tr>
            </thead>
            <tbody>
              {prs.length === 0 ? (
                <tr><td colSpan={5} style={{ textAlign: 'center', color: '#71717a', padding: 32 }}>暂无待处理 PR</td></tr>
              ) : prs.map((p) => (
                <tr key={p.id}>
                  <td style={{ fontFamily: 'monospace', color: '#71717a' }}>{p.id}</td>
                  <td style={{ fontWeight: 500 }}>{p.title}</td>
                  <td style={{ color: '#52525b' }}>{p.author}</td>
                  <td><span className="ade-badge">{p.status}</span></td>
                  <td style={{ color: '#71717a' }}>{p.updated}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        {tab === 'tickets' && !errMsg && (
          <>
            <table className="ade-table">
              <thead>
                <tr><th>ID</th><th>标题 / 议题</th><th>负责方</th><th>状态</th><th>已更新</th></tr>
              </thead>
              <tbody>
                {tickets.slice(0, pageLimit).map((t) => (
                  <tr key={t.id} style={{ cursor: 'pointer' }} onClick={() => setSelectedTicket(t)}>
                    <td style={{ fontFamily: 'monospace', color: '#71717a' }}>{t.id}</td>
                    <td style={{ fontWeight: 500 }}>{t.title}</td>
                    <td style={{ color: '#52525b' }}>{t.assignee}</td>
                    <td><span className="ade-badge">{t.state}</span></td>
                    <td style={{ color: '#71717a' }}>{t.updated.slice(0, 16)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {selectedTicket && (
              <div className="ade-card" style={{ margin: '12px 20px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                <div>
                  <strong>{selectedTicket.id}</strong> · {selectedTicket.title}
                  <div style={{ fontSize: 12, color: '#71717a', marginTop: 2 }}>当前状态：{selectedTicket.state} · 负责方：{selectedTicket.assignee}</div>
                </div>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button className="ade-btn" onClick={() => handleTicketAction(selectedTicket.id, 'claim')}>认领</button>
                  <button
                    className="ade-btn primary"
                    onClick={() =>
                      setPendingConfirm({
                        title: '确认批准完结工单',
                        message: `确定将工单 ${selectedTicket.id}（${selectedTicket.title}）标记为批准完结吗？`,
                        confirmLabel: '确认批准完结',
                        run: () => handleTicketAction(selectedTicket.id, 'approve'),
                      })
                    }
                  >
                    批准完结
                  </button>
                  <button className="ade-btn" onClick={() => setSelectedTicket(null)}>收起</button>
                </div>
              </div>
            )}
            {tickets.length > pageLimit && (
              <div style={{ padding: 14, textAlign: 'center' }}>
                <button className="ade-btn" onClick={() => setPageLimit((n) => n + PAGE_SIZE)}>
                  加载更多（已显示 {pageLimit} / {tickets.length}）
                </button>
              </div>
            )}
          </>
        )}

        {tab === 'cards' && !errMsg && (
          <div style={{ padding: 18, maxWidth: 720, display: 'flex', flexDirection: 'column', gap: 10 }}>
            {cards.length === 0 ? (
              <div className="ade-card" style={{ color: '#71717a' }}>当前没有待确认事项。</div>
            ) : cards.map((c) => (
              <div key={c.id} className="ade-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
                <div>
                  <div style={{ fontWeight: 600 }}>{c.title}</div>
                  {c.summary && <div style={{ color: '#71717a', marginTop: 4, fontSize: 12 }}>{c.summary}</div>}
                </div>
                <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
                  <button
                    className="ade-btn"
                    onClick={() =>
                      setPendingConfirm({
                        title: '确认暂缓事项',
                        message: `确定暂缓待确认事项「${c.title}」吗？`,
                        confirmLabel: '确认暂缓',
                        run: () => handleCardAction(c.id, 'dismiss'),
                      })
                    }
                  >
                    暂缓
                  </button>
                  <button
                    className="ade-btn primary"
                    onClick={() =>
                      setPendingConfirm({
                        title: '确认批准事项',
                        message: `确定批准执行事项「${c.title}」吗？`,
                        confirmLabel: '确认批准',
                        run: () => handleCardAction(c.id, 'approve'),
                      })
                    }
                  >
                    批准
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
      <ConfirmActionDialog
        pending={pendingConfirm}
        busy={confirmBusy}
        onCancel={() => setPendingConfirm(null)}
        onConfirm={async () => {
          if (!pendingConfirm) return
          setConfirmBusy(true)
          try { await pendingConfirm.run() } finally { setConfirmBusy(false); setPendingConfirm(null) }
        }}
      />
    </>
  )
}

export function AutomationsStage() {
  const [tab, setTab] = useState<'dream' | 'proactive'>('dream')
  const [dreamInfo, setDreamInfo] = useState<Record<string, unknown> | null>(null)
  const [proStatus, setProStatus] = useState<Record<string, unknown> | null>(null)
  const [errMsg, setErrMsg] = useState('')
  const [notice, setNotice] = useState('')
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirmAction | null>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)

  useEffect(() => {
    let alive = true
    setErrMsg('')
    if (tab === 'dream') {
      apiGet<Record<string, unknown>>(routePath('dream_status'))
        .then((d) => alive && setDreamInfo(d))
        .catch((e) => alive && setErrMsg(`获取记忆整理状态失败：${e instanceof Error ? e.message : e}`))
    } else {
      apiGet<Record<string, unknown>>(routePath('proactive_status'))
        .then((d) => alive && setProStatus(d))
        .catch((e) => alive && setErrMsg(`获取巡检状态失败：${e instanceof Error ? e.message : e}`))
    }
    return () => { alive = false }
  }, [tab])

  async function triggerDream() {
    setNotice('正在触发整理记忆…')
    try {
      await apiPost(routePath('dream_run'), {})
      setNotice('已触发后台记忆整理任务。')
    } catch (e) {
      setNotice(`触发失败：${e instanceof Error ? e.message : e}`)
    }
  }

  async function triggerProactive() {
    setNotice('正在触发巡检脉冲…')
    try {
      await apiPost(routePath('proactive_run'), {})
      setNotice('已触发后台主动巡检。')
    } catch (e) {
      setNotice(`触发失败：${e instanceof Error ? e.message : e}`)
    }
  }

  return (
    <>
      <div className="ade-stage-head">
        <h1 className="ade-stage-title">自动化</h1>
        <div className="ade-subtabs">
          <button className={`ade-subtab ${tab === 'dream' ? 'active' : ''}`} onClick={() => setTab('dream')}>整理记忆</button>
          <button className={`ade-subtab ${tab === 'proactive' ? 'active' : ''}`} onClick={() => setTab('proactive')}>定时推进</button>
        </div>
      </div>
      <div className="ade-scroll" style={{ padding: 20, maxWidth: 720, display: 'flex', flexDirection: 'column', gap: 12 }}>
        {errMsg && <div className="ade-card" style={{ color: '#b91c1c' }}>{errMsg}</div>}
        {notice && <div className="ade-card" style={{ background: '#fafafa' }}>{notice}</div>}
        {tab === 'dream' ? (
          <div className="ade-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
            <div>
              <div style={{ fontWeight: 600 }}>夜间记忆整理</div>
              <div style={{ color: '#71717a', marginTop: 4, fontSize: 12 }}>
                状态：{errMsg ? '获取异常' : String(dreamInfo?.status || dreamInfo?.state || '加载中…')}
              </div>
            </div>
            <button
              className="ade-btn primary"
              onClick={() =>
                setPendingConfirm({
                  title: '确认触发夜间记忆整理',
                  message: '立即运行后台夜间记忆整理将消耗一次整理配额，是否继续？',
                  confirmLabel: '确认立即运行',
                  run: triggerDream,
                })
              }
            >
              立即运行
            </button>
          </div>
        ) : (
          <div className="ade-card" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
            <div>
              <div style={{ fontWeight: 600 }}>后台主动巡检与推进</div>
              <div style={{ color: '#71717a', marginTop: 4, fontSize: 12 }}>
                状态：{errMsg ? '获取异常' : String(proStatus?.status || (proStatus?.running ? '运行中' : proStatus ? '就绪' : '加载中…'))}
              </div>
            </div>
            <button
              className="ade-btn primary"
              onClick={() =>
                setPendingConfirm({
                  title: '确认手动触发主动巡检',
                  message: '立即触发一次后台主动巡检脉冲，是否继续？',
                  confirmLabel: '确认触发',
                  run: triggerProactive,
                })
              }
            >
              手动触发
            </button>
          </div>
        )}
      </div>
      <ConfirmActionDialog
        pending={pendingConfirm}
        busy={confirmBusy}
        onCancel={() => setPendingConfirm(null)}
        onConfirm={async () => {
          if (!pendingConfirm) return
          setConfirmBusy(true)
          try { await pendingConfirm.run() } finally { setConfirmBusy(false); setPendingConfirm(null) }
        }}
      />
    </>
  )
}

export function BotStage({ bot }: { bot: AdeBotItem | null }) {
  const [text, setText] = useState('')
  const [mode, setMode] = useState<'task' | 'note'>('task')
  const [logs, setLogs] = useState<{ ts: string; text: string }[]>([])
  const [sending, setSending] = useState(false)

  async function submit() {
    const val = text.trim()
    if (!val || !bot) return
    setSending(true)
    try {
      if (mode === 'task') {
        await apiPost(routePath('tasks_create'), {
          to: bot.name,
          title: val,
          goal: val,
          acceptance: '按要求完成后更新工单回执。',
        })
        setLogs((prev) => [{ ts: new Date().toLocaleTimeString(), text: `已派发给 ${bot.displayName}：${val}` }, ...prev])
      } else {
        await apiPost(routePath('ingest_note'), { title: `${bot.displayName} 笔记`, content: val })
        setLogs((prev) => [{ ts: new Date().toLocaleTimeString(), text: `已记入母仓：${val}` }, ...prev])
      }
      setText('')
    } catch (e) {
      setLogs((prev) => [{ ts: new Date().toLocaleTimeString(), text: `发送失败：${e instanceof Error ? e.message : e}` }, ...prev])
    } finally {
      setSending(false)
    }
  }

  if (!bot) {
    return <div style={{ padding: 40, textAlign: 'center', color: '#71717a' }}>请从左侧选择一个 Bot</div>
  }

  return (
    <>
      <div className="ade-scroll" style={{ padding: '28px 20px' }}>
        <div style={{ maxWidth: 680, margin: '0 auto', display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div style={{ textAlign: 'center', paddingTop: 12 }}>
            <div className="ade-avatar" style={{ width: 48, height: 48, margin: '0 auto 10px', fontSize: 18 }}>
              {bot.displayName.slice(0, 1).toUpperCase()}
            </div>
            <div style={{ fontSize: 16, fontWeight: 600 }}>{bot.displayName}</div>
            <div style={{ fontSize: 12, color: '#71717a', marginTop: 4 }}>
              {bot.role} {bot.department ? `· ${bot.department}` : ''}
            </div>
          </div>

          {logs.length > 0 && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {logs.map((l, i) => (
                <div key={i} className="ade-card" style={{ display: 'flex', justifyContent: 'space-between', gap: 10 }}>
                  <span>{l.text}</span>
                  <span style={{ color: '#71717a', fontSize: 11.5, flexShrink: 0 }}>{l.ts}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="ade-composer">
        <textarea
          rows={2}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault()
              submit()
            }
          }}
          placeholder={`给 ${bot.name} 交代任务，或随手记一条笔记…`}
        />
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', paddingTop: 8, borderTop: '1px solid #f4f4f5' }}>
          <select value={mode} onChange={(e) => setMode(e.target.value as 'task' | 'note')} className="ade-btn" style={{ padding: '3px 8px' }}>
            <option value="task">派发任务</option>
            <option value="note">写入笔记</option>
          </select>
          <button className="ade-btn primary" style={{ gap: 4 }} disabled={sending} onClick={submit}>
            {sending ? '发送中…' : <>发送 <AdeNavIcon name="arrowUp" size={13} /></>}
          </button>
        </div>
      </div>
    </>
  )
}

export function MemoryStage() {
  const [overview, setOverview] = useState<Record<string, unknown> | null>(null)
  const [connectors, setConnectors] = useState<unknown[] | null>(null)
  const [errMsg, setErrMsg] = useState('')

  useEffect(() => {
    let alive = true
    setErrMsg('')
    apiGet<Record<string, unknown>>(routePath('overview'))
      .then((d) => alive && setOverview(d))
      .catch((e) => alive && setErrMsg(`加载总览失败：${e instanceof Error ? e.message : e}`))
    apiGet<Record<string, unknown>>(routePath('connectors_detect'))
      .then((d) => alive && setConnectors(Array.isArray(d?.sources) ? d.sources : []))
      .catch((e) => alive && setErrMsg((prev) => prev || `检测数据源失败：${e instanceof Error ? e.message : e}`))
    return () => { alive = false }
  }, [])

  return (
    <>
      <div className="ade-stage-head">
        <h1 className="ade-stage-title">记忆与数据源</h1>
      </div>
      <div className="ade-scroll" style={{ padding: 20, maxWidth: 760, display: 'flex', flexDirection: 'column', gap: 14 }}>
        {errMsg && <div className="ade-card" style={{ color: '#b91c1c' }}>{errMsg}</div>}
        <div className="ade-card">
          <div style={{ fontWeight: 600, marginBottom: 6 }}>母仓总览</div>
          <div style={{ color: '#52525b', fontSize: 12.5 }}>
            已归档会话：{String(overview?.total_sessions ?? overview?.sessions ?? '-')} ·
            消息总数：{String(overview?.total_messages ?? overview?.messages ?? '-')}
          </div>
        </div>
        <div className="ade-card">
          <div style={{ fontWeight: 600, marginBottom: 6 }}>
            已检测数据源（{connectors === null ? '加载中…' : connectors.length}）
          </div>
          <div style={{ color: '#71717a', fontSize: 12 }}>
            {connectors === null ? '正在检测本地与云端采集源…' : connectors.length === 0 ? '可在设置中配置本地目录或云同步来源。' : '本地只读采集源就绪。'}
          </div>
        </div>
      </div>
    </>
  )
}
