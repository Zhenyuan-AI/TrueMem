import { useEffect, useRef, useState } from 'react'
import { apiGet, apiPost, normalizeCards, normalizePrs, type AdeCardItem, type AdePrItem } from './adeApi'
import { AdeDialog } from './AdeDialog'
import { ConfirmActionDialog, type PendingConfirmAction } from './ConfirmActionDialog'
import { routePath } from './routesManifest'
import { TripartiteVetoBar } from './TripartiteVetoBar'

export interface PaginatedTicketRow {
  id: string
  title: string
  state: string
  priority: string
  ticket_kind?: string
  parent_id?: string
  depends_on?: string[]
  to: string
  created_by: string
  reviewer: string
  ticket_ref: string
  needs_boss: boolean
  updated_at: string
  status_text?: string
  result?: string
}

export interface TicketsPagePayload {
  items: PaginatedTicketRow[]
  total_matched: number
  has_more: boolean
  next_cursor: string
  state_counts: Record<string, number>
  source?: string
  latency_ms?: number
}

const STATE_TABS = [
  { id: 'active', label: '活跃' },
  { id: 'needs_boss', label: '待拍板' },
  { id: 'open', label: '待领' },
  { id: 'in_progress', label: '进行中' },
  { id: 'review', label: '待验收' },
  { id: 'done', label: '已完成' },
  { id: 'all', label: '全部' },
]

const KIND_TABS = [
  { id: 'all', label: '全部类型' },
  { id: 'sprint', label: '冲刺交付' },
  { id: 'standing', label: '常驻职责' },
  { id: 'bug', label: '缺陷' },
  { id: 'release_test', label: '版本实测' },
]

const KIND_BADGE: Record<string, string> = {
  standing: '常驻',
  bug: '缺陷',
  release_test: '实测',
}

export function TasksPaginatedView({ initialPage }: { initialPage?: TicketsPagePayload | null }) {
  const [tab, setTab] = useState<'tickets' | 'pr' | 'cards'>('tickets')
  const [stateFilter, setStateFilter] = useState('active')
  const [kindFilter, setKindFilter] = useState('all')
  const [q, setQ] = useState('')
  const [tickets, setTickets] = useState<PaginatedTicketRow[]>(initialPage?.items || [])
  const [totalMatched, setTotalMatched] = useState(initialPage?.total_matched || 0)
  const [stateCounts, setStateCounts] = useState<Record<string, number>>(initialPage?.state_counts || {})
  const [cursor, setCursor] = useState(initialPage?.next_cursor || '')
  const [hasMore, setHasMore] = useState(Boolean(initialPage?.has_more))
  const [metaText, setMetaText] = useState(
    initialPage?.source ? `${initialPage.source} · ${initialPage.latency_ms ?? 0}ms` : '',
  )
  const [selected, setSelected] = useState<PaginatedTicketRow | null>(null)
  const [prs, setPrs] = useState<AdePrItem[]>([])
  const [cards, setCards] = useState<AdeCardItem[]>([])
  const [loading, setLoading] = useState(false)
  const [errMsg, setErrMsg] = useState('')
  const [notice, setNotice] = useState('')
  const [hydrated, setHydrated] = useState(Boolean(initialPage))
  const skipFirstActiveFetchRef = useRef(Boolean(initialPage))
  const reqSeqRef = useRef(0)
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirmAction | null>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)

  useEffect(() => {
    if (initialPage && !hydrated) {
      setTickets(initialPage.items || [])
      setTotalMatched(initialPage.total_matched || 0)
      setStateCounts(initialPage.state_counts || {})
      setCursor(initialPage.next_cursor || '')
      setHasMore(Boolean(initialPage.has_more))
      setMetaText(initialPage.source ? `${initialPage.source} · ${initialPage.latency_ms ?? 0}ms` : '')
      setHydrated(true)
      skipFirstActiveFetchRef.current = true
    }
  }, [initialPage, hydrated])

  async function fetchTickets(reset = true, nextCur = '', stVal = stateFilter, qVal = q, kindVal = kindFilter) {
    const seq = ++reqSeqRef.current
    setLoading(true)
    setErrMsg('')
    if (reset) {
      setTickets([])
      setHasMore(false)
      setCursor('')
    }
    try {
      const d = await apiGet<TicketsPagePayload>(
        routePath('tickets_page', {
          state: stVal,
          kind: kindVal === 'all' ? '' : kindVal,
          q: qVal.trim(),
          limit: '50',
          cursor: reset ? '' : nextCur,
        }),
        3_000,
      )
      if (seq !== reqSeqRef.current) return
      const list = Array.isArray(d?.items) ? d.items : []
      setTickets((prev) => (reset ? list : [...prev, ...list]))
      setTotalMatched(Number(d?.total_matched || 0))
      setStateCounts(d?.state_counts || {})
      setCursor(String(d?.next_cursor || ''))
      setHasMore(Boolean(d?.has_more))
      setMetaText(d?.source ? `${d.source} · ${d.latency_ms ?? 0}ms` : '')
    } catch (e) {
      if (seq !== reqSeqRef.current) return
      setErrMsg(`加载工单失败：${e instanceof Error ? e.message : e}`)
    } finally {
      if (seq === reqSeqRef.current) setLoading(false)
    }
  }

  useEffect(() => {
    if (tab === 'tickets') {
      if (skipFirstActiveFetchRef.current && stateFilter === 'active' && kindFilter === 'all' && !q.trim()) {
        skipFirstActiveFetchRef.current = false
        return
      }
      skipFirstActiveFetchRef.current = false
      void fetchTickets(true, '', stateFilter, q, kindFilter)
    } else if (tab === 'pr') {
      setLoading(true)
      apiGet(routePath('pr_list'))
        .then((d) => setPrs(normalizePrs(d)))
        .catch((e) => setErrMsg(`加载 PR 失败：${e instanceof Error ? e.message : e}`))
        .finally(() => setLoading(false))
    } else {
      setLoading(true)
      apiGet(routePath('proactive_dashboard'))
        .then((d) => setCards(normalizeCards(d)))
        .catch((e) => setErrMsg(`加载待确认事项失败：${e instanceof Error ? e.message : e}`))
        .finally(() => setLoading(false))
    }
  }, [tab, stateFilter, kindFilter])

  async function handleTicketAction(id: string, action: string) {
    try {
      await apiPost(routePath('tasks_action'), { id, action })
      setNotice(`工单 ${id} 已执行 ${action}`)
      setSelected(null)
      await fetchTickets(true, '')
    } catch (e) {
      setErrMsg(`操作失败：${e instanceof Error ? e.message : e}`)
    }
  }

  async function handleCardAction(id: string, action: string) {
    try {
      await apiPost(routePath('proactive_card_action'), { card_id: id, action })
      setCards((prev) => prev.filter((c) => c.id !== id))
    } catch (e) {
      setErrMsg(`操作失败：${e instanceof Error ? e.message : e}`)
    }
  }

  return (
    <>
      <div className="ade-stage-head">
        <div className="ade-stage-row">
          <h1 className="ade-stage-title" style={{ margin: 0 }}>任务大厅</h1>
          <span className="ade-muted">{loading ? '同步中…' : metaText || `匹配 ${totalMatched} 单`}</span>
        </div>
        <div className="ade-subtabs">
          <button className={`ade-subtab ${tab === 'tickets' ? 'active' : ''}`} onClick={() => setTab('tickets')}>工单 ({totalMatched})</button>
          <button className={`ade-subtab ${tab === 'pr' ? 'active' : ''}`} onClick={() => setTab('pr')}>PR 审阅</button>
          <button className={`ade-subtab ${tab === 'cards' ? 'active' : ''}`} onClick={() => setTab('cards')}>待确认</button>
        </div>
      </div>

      <div className="ade-scroll ade-pad-stage">
        {notice && <div className="ade-notice">{notice}</div>}
        {errMsg && <div className="ade-error">{errMsg}</div>}

        {tab === 'tickets' && (
          <div className="ade-stack">
            <TripartiteVetoBar />

            <div className="ade-pill-strip">
              {STATE_TABS.map((s) => (
                <button
                  key={s.id}
                  className={`ade-pill ${stateFilter === s.id ? 'active' : ''}`}
                  onClick={() => setStateFilter(s.id)}
                >
                  {s.label}{s.id !== 'all' && s.id !== 'active' && stateCounts[s.id] ? ` (${stateCounts[s.id]})` : ''}
                </button>
              ))}
            </div>

            <div className="ade-pill-strip" data-testid="ade-kind-strip">
              {KIND_TABS.map((k) => (
                <button
                  key={k.id}
                  className={`ade-pill ${kindFilter === k.id ? 'active' : ''}`}
                  onClick={() => setKindFilter(k.id)}
                >
                  {k.label}
                </button>
              ))}
            </div>

            <div className="ade-action-bar">
              <input
                className="ade-search-input"
                style={{ flex: 1 }}
                placeholder="搜单号 / 标题 / 负责人…"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && fetchTickets(true, '')}
              />
              <button className="ade-btn" onClick={() => fetchTickets(true, '')}>搜索</button>
              {(q || stateFilter !== 'active' || kindFilter !== 'all') && (
                <button className="ade-btn" onClick={() => { setQ(''); setStateFilter('active'); setKindFilter('all'); void fetchTickets(true, '', 'active', '', 'all') }}>
                  重置
                </button>
              )}
            </div>

            {tickets.length === 0 && !loading ? (
              <div className="ade-card ade-muted" style={{ textAlign: 'center', padding: 24 }}>
                当前筛选下没有匹配的工单。
                <div style={{ marginTop: 8 }}>
                  <button className="ade-btn" onClick={() => { setQ(''); setStateFilter('all'); void fetchTickets(true, '', 'all', '') }}>查看全部工单</button>
                </div>
              </div>
            ) : tickets.map((t) => (
              <button key={t.id} className="ade-row-card" onClick={() => setSelected(t)}>
                <div className="ade-stage-row">
                  <span style={{ fontFamily: 'monospace', fontSize: 11.5, color: 'var(--ade-muted)' }}>{t.id}</span>
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                    {t.ticket_kind && KIND_BADGE[t.ticket_kind] && <span className="ade-badge">{KIND_BADGE[t.ticket_kind]}</span>}
                    {t.parent_id && <span className="ade-badge">子单</span>}
                    {t.needs_boss && <span className="ade-badge" style={{ borderColor: 'var(--ade-danger)', color: 'var(--ade-danger)' }}>待拍板</span>}
                    <span className="ade-badge">{t.state}</span>
                  </div>
                </div>
                <div style={{ fontWeight: 500, textAlign: 'left', lineHeight: 1.4 }}>{t.title}</div>
                <div className="ade-muted" style={{ textAlign: 'left' }}>
                  负责：{t.to || '公共池'} · 提交：{t.created_by || '-'} · {t.updated_at.slice(0, 16)}
                </div>
              </button>
            ))}

            {hasMore && (
              <div style={{ textAlign: 'center', padding: 8 }}>
                <button className="ade-btn" disabled={loading} onClick={() => fetchTickets(false, cursor)}>
                  {loading ? '加载中…' : `加载下一页（已显示 ${tickets.length} / ${totalMatched}）`}
                </button>
              </div>
            )}
          </div>
        )}

        {tab === 'pr' && (
          <div className="ade-stack">
            {prs.length === 0 ? (
              <div className="ade-card ade-muted">暂无待审阅 PR。</div>
            ) : prs.map((p) => (
              <div key={p.id} className="ade-card ade-stack-sm">
                <div className="ade-stage-row">
                  <span style={{ fontFamily: 'monospace', color: '#71717a' }}>{p.id}</span>
                  <span className="ade-badge">{p.status}</span>
                </div>
                <div style={{ fontWeight: 500 }}>{p.title}</div>
                <div className="ade-muted">提交：{p.author} · {p.updated}</div>
              </div>
            ))}
          </div>
        )}

        {tab === 'cards' && (
          <div className="ade-stack">
            {cards.length === 0 ? (
              <div className="ade-card ade-muted">当前没有待确认事项。</div>
            ) : cards.map((c) => (
              <div key={c.id} className="ade-card ade-stack-sm">
                <div style={{ fontWeight: 600 }}>{c.title}</div>
                {c.summary && <div className="ade-muted">{c.summary}</div>}
                <div className="ade-action-bar" style={{ justifyContent: 'flex-end' }}>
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

      <AdeDialog open={Boolean(selected)} title={selected?.id || ''} onClose={() => setSelected(null)}>
        {selected && (
          <>
            <div style={{ fontWeight: 600, fontSize: 14 }}>{selected.title}</div>
            <div className="ade-muted">
              状态：{selected.state} · 负责：{selected.to || '公共池'} · 验收：{selected.reviewer || '-'}
            </div>
            {selected.status_text && <div style={{ fontSize: 12.5, lineHeight: 1.5 }}>{selected.status_text}</div>}
            {selected.result && <div className="ade-notice">回执：{selected.result}</div>}
            <div className="ade-action-bar" style={{ justifyContent: 'flex-end' }}>
              <button className="ade-btn" onClick={() => handleTicketAction(selected.id, 'claim')}>认领</button>
              <button
                className="ade-btn primary"
                onClick={() =>
                  setPendingConfirm({
                    title: '确认批准完结工单',
                    message: `确定将工单 ${selected.id}（${selected.title}）置为已完成（done）状态吗？确认后工单将进入已完结终态。`,
                    confirmLabel: '确认置为 done',
                    run: () => handleTicketAction(selected.id, 'approve'),
                  })
                }
              >
                批准完结
              </button>
            </div>
          </>
        )}
      </AdeDialog>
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
