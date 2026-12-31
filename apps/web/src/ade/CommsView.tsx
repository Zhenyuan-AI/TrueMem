import { useEffect, useRef, useState } from 'react'
import { apiGet, apiPost, type AdeBotItem } from './adeApi'
import { AdeNavIcon } from './AdeIcons'
import { ConfirmActionDialog, type PendingConfirmAction } from './ConfirmActionDialog'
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

/**
 * Owner-only verbatim cross-device transfer channel (old duplicate team chat UI retired per Boss 4B;
 * cloud partner coordination continues via backend MCP bus & Task Hall).
 */
export function CommsView({ bots: _bots }: { bots: AdeBotItem[] }) {
  const [transfers, setTransfers] = useState<TransferItem[]>([])
  const [trLoading, setTrLoading] = useState(false)
  const [trErr, setTrErr] = useState('')
  const [trForbidden, setTrForbidden] = useState(false)
  const [trText, setTrText] = useState('')
  const [ttlHours, setTtlHours] = useState<number>(0)
  const [trNotice, setTrNotice] = useState('')
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirmAction | null>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)
  const fileRef = useRef<HTMLInputElement | null>(null)

  async function loadTransfers() {
    setTrLoading(true)
    setTrErr('')
    try {
      const d = await apiGet<{ items?: TransferItem[] }>(routePath('transfer_list'), 2_000)
      setTrForbidden(false)
      setTransfers(Array.isArray(d?.items) ? d.items : [])
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e)
      const isDenied = /\b40[13]\b|forbidden|unauthorized|owner|qa_sandbox|仅主账号/i.test(msg)
      setTrForbidden(isDenied)
      setTransfers([])
      setTrErr(
        isDenied
          ? `无权访问跨设备私传通道（仅主账号可用，输入与发送入口已锁定）：${msg}`
          : `加载跨设备传输失败：${msg}`,
      )
    } finally {
      setTrLoading(false)
    }
  }

  useEffect(() => {
    void loadTransfers()
  }, [])

  async function sendTransferText() {
    const content = trText.trim()
    if (!content) return
    setTrNotice('')
    try {
      await apiPost(routePath('transfer_add'), { text: content, ttl_hours: ttlHours })
      setTrText('')
      setTrNotice('已原样存入跨设备私传通道（零脱敏）')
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

  return (
    <>
      <div className="ade-stage-head">
        <div className="ade-stage-row">
          <h1 className="ade-stage-title" style={{ margin: 0 }}>跨设备私传通道</h1>
          <span className="ade-muted">{transfers.length} 条私有传输 · 仅本人可见</span>
        </div>
      </div>

      <div className="ade-scroll ade-pad-stage">
        <div className="ade-stack">
          {trForbidden ? (
            <div className="ade-error ade-stage-row" role="alert" data-testid="transfer-forbidden-banner">
              <span>{trErr || '无权访问跨设备私传通道（仅主账号可用，写入与文件上传入口已禁用）。'}</span>
              <button className="ade-btn" onClick={() => void loadTransfers()}>重试检查</button>
            </div>
          ) : (
            <div className="ade-card" data-testid="transfer-composer">
              <div className="ade-muted" style={{ marginBottom: 6 }}>
                仅本人多设备原样互传（邮箱、链接、验证码、截图与文件均零脱敏，Bot 不可见；团队协作请走后台 MCP 总线与任务大厅）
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
                <button className="ade-btn" style={{ gap: 4 }} onClick={() => fileRef.current?.click()}><AdeNavIcon name="clip" size={14} /> 传文件/图</button>
                {transfers.length > 0 && (
                  <button
                    className="ade-btn"
                    onClick={() =>
                      setPendingConfirm({
                        title: '确认清空私有传输',
                        message: `确定清空全部 ${transfers.length} 条跨设备私有传输记录吗？此操作不可恢复。`,
                        confirmLabel: '确认清空',
                        danger: true,
                        run: clearAllTransfers,
                      })
                    }
                  >
                    清空
                  </button>
                )}
                <button className="ade-btn primary" onClick={sendTransferText}>原样发送</button>
              </div>
            </div>
          )}

          {trNotice && <div className="ade-notice">{trNotice}</div>}
          {!trForbidden && trErr && (
            <div className="ade-error ade-stage-row" role="alert">
              <span>{trErr}</span>
              <button className="ade-btn" onClick={() => void loadTransfers()}>重试</button>
            </div>
          )}
          {!trForbidden && trLoading && transfers.length === 0 && <div className="ade-muted">加载中…</div>}

          {!trForbidden && transfers.length === 0 && !trLoading ? (
            <div className="ade-card ade-muted">暂无跨设备传输记录。</div>
          ) : !trForbidden && transfers.map((it) => (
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
                <div style={{ fontWeight: 500, display: 'inline-flex', alignItems: 'center', gap: 5 }}><AdeNavIcon name="file" size={14} /> {it.filename} {it.size ? `(${Math.round(it.size / 1024)} KB)` : ''}</div>
              ) : (
                <pre className="ade-pre-text">{it.text}</pre>
              )}
            </div>
          ))}
        </div>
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
