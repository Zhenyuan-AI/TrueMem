import { useEffect, useRef, useState } from 'react'
import { apiGet, apiPost, type AdeBotItem } from './adeApi'
import { routePath } from './routesManifest'

interface TransferItem {
  id: string
  kind: 'text' | 'file'
  text: string
  filename?: string
  size?: number
  created_at: string
  expires_at?: string
}

interface BusItem {
  seq: string | number
  ts: string
  from: string
  to: string[]
  body: string
}

export function CommsView({ bots }: { bots: AdeBotItem[] }) {
  const [tab, setTab] = useState<'transfer' | 'team'>('transfer')
  // Channel A: Owner-only verbatim transfer vault
  const [transfers, setTransfers] = useState<TransferItem[]>([])
  const [trLoading, setTrLoading] = useState(false)
  const [trErr, setTrErr] = useState('')
  const [trText, setTrText] = useState('')
  const [ttlHours, setTtlHours] = useState<number>(0)
  const [trNotice, setTrNotice] = useState('')
  const fileRef = useRef<HTMLInputElement | null>(null)

  // Channel B: Paginated team bus chat
  const [busItems, setBusItems] = useState<BusItem[]>([])
  const [busTotal, setBusTotal] = useState(0)
  const [busCursor, setBusCursor] = useState('')
  const [busHasMore, setBusHasMore] = useState(false)
  const [busLoading, setBusLoading] = useState(false)
  const [busErr, setBusErr] = useState('')
  const [hideAck, setHideAck] = useState(true)
  const [filterBot, setFilterBot] = useState('all')
  const [chatText, setChatText] = useState('')
  const [chatTo, setChatTo] = useState('all')
  const [chatNotice, setChatNotice] = useState('')

  async function loadTransfers() {
    setTrLoading(true)
    setTrErr('')
    try {
      const d = await apiGet<{ items?: TransferItem[] }>(routePath('transfer_list'), 2_000)
      setTransfers(Array.isArray(d?.items) ? d.items : [])
    } catch (e) {
      setTrErr(`加载跨设备传输失败（仅主账号可用）：${e instanceof Error ? e.message : e}`)
    } finally {
      setTrLoading(false)
    }
  }

  async function loadBus(reset = true, nextCur = '') {
    setBusLoading(true)
    setBusErr('')
    try {
      const d = await apiGet<{ items?: BusItem[]; total?: number; next_cursor?: string; has_more?: boolean }>(
        routePath('bus_page', {
          limit: '40',
          hide_ack: hideAck ? '1' : '0',
          recipient: filterBot === 'all' ? '' : filterBot,
          cursor: reset ? '' : nextCur,
        }),
        3_000,
      )
      const list = Array.isArray(d?.items) ? d.items : []
      setBusItems((prev) => (reset ? list : [...prev, ...list]))
      setBusTotal(Number(d?.total || 0))
      setBusCursor(String(d?.next_cursor || ''))
      setBusHasMore(Boolean(d?.has_more))
    } catch (e) {
      setBusErr(`加载团队通讯失败：${e instanceof Error ? e.message : e}`)
    } finally {
      setBusLoading(false)
    }
  }

  useEffect(() => {
    if (tab === 'transfer') void loadTransfers()
    else void loadBus(true, '')
  }, [tab, hideAck, filterBot])

  async function sendTransferText() {
    const content = trText.trim()
    if (!content) return
    setTrNotice('')
    try {
      await apiPost(routePath('transfer_add'), { text: content, ttl_hours: ttlHours })
      setTrText('')
      setTrNotice('已原样存入跨设备传输助手（零脱敏）')
      await loadTransfers()
    } catch (e) {
      setTrErr(`发送失败：${e instanceof Error ? e.message : e}`)
    }
  }

  async function uploadTransferFile(file: File) {
    if (file.size > 10 * 1024 * 1024) {
      setTrErr('单个文件上限 10MB')
      return
    }
    const b64 = await new Promise<string>((resolve, reject) => {
      const r = new FileReader()
      r.onload = () => resolve(String(r.result || '').split(',')[1] || '')
      r.onerror = () => reject(new Error('文件读取失败'))
      r.readAsDataURL(file)
    })
    try {
      await apiPost(routePath('transfer_add'), {
        filename: file.name,
        mime: file.type || 'application/octet-stream',
        file_b64: b64,
        ttl_hours: ttlHours,
      })
      setTrNotice(`已上传文件：${file.name}`)
      await loadTransfers()
    } catch (e) {
      setTrErr(`上传失败：${e instanceof Error ? e.message : e}`)
    }
  }

  async function burnTransfer(id: string) {
    try {
      await apiPost(routePath('transfer_delete'), { id })
      setTransfers((prev) => prev.filter((x) => x.id !== id))
    } catch (e) {
      setTrErr(`删除失败：${e instanceof Error ? e.message : e}`)
    }
  }

  async function clearAllTransfers() {
    try {
      await apiPost(routePath('transfer_clear'), {})
      setTransfers([])
      setTrNotice('已清空私有传输列表')
    } catch (e) {
      setTrErr(`清空失败：${e instanceof Error ? e.message : e}`)
    }
  }

  async function sendTeamMessage() {
    const body = chatText.trim()
    if (!body) return
    setChatNotice('')
    try {
      await apiPost(routePath('relay_send'), {
        to: chatTo === 'all' ? '' : chatTo,
        message: chatTo === 'all' ? body : `@${chatTo} ${body}`,
      })
      setChatText('')
      setChatNotice('消息已投递到团队总线')
      await loadBus(true, '')
    } catch (e) {
      setBusErr(`投递失败：${e instanceof Error ? e.message : e}`)
    }
  }

  return (
    <>
      <div className="ade-stage-head">
        <div className="ade-stage-row">
          <h1 className="ade-stage-title" style={{ margin: 0 }}>通讯中心</h1>
          <span className="ade-muted">{tab === 'transfer' ? `${transfers.length} 条私有传输` : `${busTotal} 条团队记录`}</span>
        </div>
        <div className="ade-subtabs">
          <button className={`ade-subtab ${tab === 'transfer' ? 'active' : ''}`} onClick={() => setTab('transfer')}>📱 我的传输助手</button>
          <button className={`ade-subtab ${tab === 'team' ? 'active' : ''}`} onClick={() => setTab('team')}>🤖 团队群聊</button>
        </div>
      </div>

      <div className="ade-scroll ade-pad-stage">
        {tab === 'transfer' ? (
          <div className="ade-stack">
            <div className="ade-card">
              <div className="ade-muted" style={{ marginBottom: 6 }}>
                仅本人多设备原样互传（邮箱、链接、验证码、截图与文件均零脱敏，Bot 不可见）
              </div>
              <textarea
                className="ade-textarea"
                rows={3}
                placeholder="输入要传到另一台手机/电脑的内容（原样保留）…"
                value={trText}
                onChange={(e) => setTrText(e.target.value)}
              />
              <div className="ade-action-bar">
                <select className="ade-select" value={ttlHours} onChange={(e) => setTtlHours(Number(e.target.value))}>
                  <option value={0}>永久保留</option>
                  <option value={24}>24小时焚毁</option>
                  <option value={168}>7天焚毁</option>
                </select>
                <input
                  ref={fileRef}
                  type="file"
                  style={{ display: 'none' }}
                  onChange={(e) => {
                    const f = e.target.files?.[0]
                    if (f) void uploadTransferFile(f)
                    e.currentTarget.value = ''
                  }}
                />
                <button className="ade-btn" onClick={() => fileRef.current?.click()}>📎 传文件/图</button>
                {transfers.length > 0 && <button className="ade-btn" onClick={clearAllTransfers}>清空</button>}
                <button className="ade-btn primary" onClick={sendTransferText}>发送</button>
              </div>
            </div>

            {trNotice && <div className="ade-notice">{trNotice}</div>}
            {trErr && <div className="ade-error">{trErr}</div>}
            {trLoading && transfers.length === 0 && <div className="ade-muted">加载中…</div>}

            {transfers.length === 0 && !trLoading ? (
              <div className="ade-card ade-muted">暂无跨设备传输记录。</div>
            ) : transfers.map((it) => (
              <div key={it.id} className="ade-card ade-stack-sm">
                <div className="ade-stage-row">
                  <span className="ade-muted">{it.created_at}</span>
                  <div style={{ display: 'flex', gap: 6 }}>
                    {it.kind === 'file' ? (
                      <a className="ade-btn" href={`${routePath('transfer_file')}/${encodeURIComponent(it.id)}`} target="_blank" rel="noreferrer">下载</a>
                    ) : (
                      <button className="ade-btn" onClick={() => { navigator.clipboard?.writeText(it.text); setTrNotice('已复制原文') }}>复制</button>
                    )}
                    <button className="ade-btn" onClick={() => burnTransfer(it.id)}>焚毁</button>
                  </div>
                </div>
                {it.kind === 'file' ? (
                  <div style={{ fontWeight: 500 }}>📄 {it.filename} {it.size ? `(${Math.round(it.size / 1024)} KB)` : ''}</div>
                ) : (
                  <pre className="ade-pre-text">{it.text}</pre>
                )}
              </div>
            ))}
          </div>
        ) : (
          <div className="ade-stack">
            <div className="ade-pill-strip">
              <button className={`ade-pill ${filterBot === 'all' ? 'active' : ''}`} onClick={() => setFilterBot('all')}>全部</button>
              {bots.map((b) => (
                <button key={b.name} className={`ade-pill ${filterBot === b.name ? 'active' : ''}`} onClick={() => setFilterBot(b.name)}>
                  {b.displayName}
                </button>
              ))}
            </div>

            <div className="ade-card ade-stack-sm">
              <div className="ade-action-bar">
                <select className="ade-select" value={chatTo} onChange={(e) => setChatTo(e.target.value)}>
                  <option value="all">群发总线</option>
                  {bots.map((b) => <option key={b.name} value={b.name}>@{b.displayName}</option>)}
                </select>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12 }}>
                  <input type="checkbox" checked={hideAck} onChange={(e) => setHideAck(e.target.checked)} />
                  隐藏回执噪音
                </label>
              </div>
              <div className="ade-action-bar">
                <input
                  className="ade-search-input"
                  style={{ flex: 1 }}
                  placeholder="发送协作消息给团队…"
                  value={chatText}
                  onChange={(e) => setChatText(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && sendTeamMessage()}
                />
                <button className="ade-btn primary" onClick={sendTeamMessage}>发送</button>
              </div>
            </div>

            {chatNotice && <div className="ade-notice">{chatNotice}</div>}
            {busErr && <div className="ade-error">{busErr}</div>}

            {busItems.map((m, idx) => (
              <div key={`${m.seq}-${idx}`} className="ade-card ade-stack-sm">
                <div className="ade-stage-row">
                  <strong>{m.from} → {m.to.length ? m.to.join(', ') : '全体'}</strong>
                  <span className="ade-muted">{m.ts.slice(0, 16)}</span>
                </div>
                <div style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', lineHeight: 1.5 }}>{m.body}</div>
              </div>
            ))}

            {busHasMore && (
              <div style={{ textAlign: 'center', padding: 8 }}>
                <button className="ade-btn" disabled={busLoading} onClick={() => loadBus(false, busCursor)}>
                  {busLoading ? '加载中…' : '加载更早消息'}
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </>
  )
}
