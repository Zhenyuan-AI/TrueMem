import { useEffect, useState } from 'react'
import { apiGet, apiPost, normalizeCards, type AdeCardItem } from './adeApi'
import { ConfirmActionDialog, type PendingConfirmAction } from './ConfirmActionDialog'
import { routePath } from './routesManifest'

export function DreamArchiveView() {
  const [sub, setSub] = useState<'dream' | 'connectors'>('dream')
  const [cards, setCards] = useState<AdeCardItem[]>([])
  const [dreamStatus, setDreamStatus] = useState<Record<string, unknown> | null>(null)
  const [connectors, setConnectors] = useState<Record<string, unknown>[]>([])
  const [overview, setOverview] = useState<Record<string, unknown> | null>(null)
  const [notice, setNotice] = useState('')
  const [err, setErr] = useState('')
  const [loading, setLoading] = useState(false)
  const [reloadSeq, setReloadSeq] = useState(0)
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirmAction | null>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)

  useEffect(() => {
    let alive = true
    setLoading(true)
    setErr('')
    const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e))
    if (sub === 'dream') {
      Promise.allSettled([
        apiGet(routePath('proactive_dashboard'), 5_000),
        apiGet<Record<string, unknown>>(routePath('dream_status'), 5_000),
      ])
        .then(([pRes, dRes]) => {
          if (!alive) return
          const errs: string[] = []
          if (pRes.status === 'fulfilled') setCards(normalizeCards(pRes.value))
          else { setCards([]); errs.push(`加载晨间交付失败：${errMsg(pRes.reason)}`) }
          if (dRes.status === 'fulfilled') setDreamStatus(dRes.value)
          else { setDreamStatus(null); errs.push(`加载夜间整理状态失败：${errMsg(dRes.reason)}`) }
          if (errs.length > 0) setErr(errs.join('；'))
        })
        .finally(() => alive && setLoading(false))
    } else {
      Promise.allSettled([
        apiGet<Record<string, unknown>>(routePath('connectors_detect'), 10_000),
        apiGet<Record<string, unknown>>(routePath('overview'), 10_000),
      ])
        .then(([cRes, oRes]) => {
          if (!alive) return
          const errs: string[] = []
          if (cRes.status === 'fulfilled') {
            const v = cRes.value
            const rawList = Array.isArray(v?.connectors) ? v.connectors : Array.isArray(v?.items) ? v.items : []
            setConnectors(rawList as Record<string, unknown>[])
          } else { setConnectors([]); errs.push(`加载数据源失败：${errMsg(cRes.reason)}`) }
          if (oRes.status === 'fulfilled') setOverview(oRes.value)
          else { setOverview(null); errs.push(`加载封存总览失败：${errMsg(oRes.reason)}`) }
          if (errs.length > 0) setErr(errs.join('；'))
        })
        .finally(() => alive && setLoading(false))
    }
    return () => { alive = false }
  }, [sub, reloadSeq])

  async function runDreamNow() {
    setNotice('正在唤醒后台做梦提炼…')
    try {
      await apiPost(routePath('dream_run'), {})
      setNotice('已触发后台夜间记忆整理与晨间提炼。')
    } catch (e) {
      setErr(`触发失败：${e instanceof Error ? e.message : e}`)
    }
  }

  async function runProactiveNow() {
    setNotice('正在触发主动巡检…')
    try {
      await apiPost(routePath('proactive_run'), {})
      setNotice('已触发后台主动驱动器巡检。')
    } catch (e) {
      setErr(`触发失败：${e instanceof Error ? e.message : e}`)
    }
  }

  async function actCard(id: string, action: string) {
    try {
      await apiPost(routePath('proactive_card_action'), { card_id: id, action })
      setCards((prev) => prev.filter((c) => c.id !== id))
      setNotice(`已处理交付卡 ${id}`)
    } catch (e) {
      setErr(`操作失败：${e instanceof Error ? e.message : e}`)
    }
  }

  return (
    <>
      <div className="ade-stage-head">
        <div className="ade-stage-row">
          <h1 className="ade-stage-title" style={{ margin: 0 }}>晨间交付与数据封存</h1>
          {loading && <span className="ade-muted">同步中…</span>}
        </div>
        <div className="ade-subtabs">
          <button className={`ade-subtab ${sub === 'dream' ? 'active' : ''}`} onClick={() => setSub('dream')}>晨间做梦 ({cards.length})</button>
          <button className={`ade-subtab ${sub === 'connectors' ? 'active' : ''}`} onClick={() => setSub('connectors')}>数据源与封存</button>
        </div>
      </div>

      <div className="ade-scroll ade-pad-stage">
        {notice && <div className="ade-notice" style={{ marginBottom: 10 }}>{notice}</div>}
        {err && (
          <div className="ade-error ade-stage-row" role="alert" style={{ marginBottom: 10 }}>
            <span>{err}</span>
            <button className="ade-btn" onClick={() => setReloadSeq((n) => n + 1)}>重试</button>
          </div>
        )}

        {sub === 'dream' ? (
          <div className="ade-stack">
            <div className="ade-card ade-stage-row">
              <div>
                <strong>夜间记忆整理与晨间交付</strong>
                <div className="ade-muted" style={{ marginTop: 3 }}>
                  当前状态：{String(dreamStatus?.status || dreamStatus?.state || '就绪')}
                </div>
              </div>
              <div className="ade-action-bar">
                <button
                  className="ade-btn"
                  onClick={() =>
                    setPendingConfirm({
                      title: '确认触发主动巡检',
                      message: '立即运行一次后台主动驱动器巡检脉冲，是否继续？',
                      confirmLabel: '确认触发',
                      run: runProactiveNow,
                    })
                  }
                >
                  主动巡检
                </button>
                <button
                  className="ade-btn primary"
                  onClick={() =>
                    setPendingConfirm({
                      title: '确认立即执行做梦提炼',
                      message: '立即触发夜间记忆整理与晨间提炼将消耗一次模型整理配额，是否继续？',
                      confirmLabel: '确认执行',
                      run: runDreamNow,
                    })
                  }
                >
                  立即做一次梦
                </button>
              </div>
            </div>

            {cards.length === 0 && !loading ? (
              <div className="ade-card ade-muted">当前暂无待拍板的晨间交付卡。</div>
            ) : cards.map((c) => (
              <div key={c.id} className="ade-card ade-stack-sm">
                <div style={{ fontWeight: 600 }}>{c.title}</div>
                {c.summary && <div className="ade-muted" style={{ lineHeight: 1.5 }}>{c.summary}</div>}
                <div className="ade-action-bar" style={{ justifyContent: 'flex-end' }}>
                  <button
                    className="ade-btn"
                    onClick={() =>
                      setPendingConfirm({
                        title: '确认暂缓交付卡',
                        message: `确定先暂缓处理晨间交付卡「${c.title}」吗？`,
                        confirmLabel: '确认暂缓',
                        run: () => actCard(c.id, 'dismiss'),
                      })
                    }
                  >
                    先放着
                  </button>
                  <button
                    className="ade-btn primary"
                    onClick={() =>
                      setPendingConfirm({
                        title: '确认批准落盘',
                        message: `确定批准落盘晨间交付卡「${c.title}」吗？`,
                        confirmLabel: '确认批准落盘',
                        run: () => actCard(c.id, 'approve'),
                      })
                    }
                  >
                    批准落盘
                  </button>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="ade-stack">
            <div className="ade-card ade-stage-row">
              <div>
                <strong>母仓主权数据导出</strong>
                <div className="ade-muted" style={{ marginTop: 3 }}>
                  会话：{String((overview?.stats as Record<string, unknown> | undefined)?.sessions ?? '-')} · 原文消息：{String((overview?.stats as Record<string, unknown> | undefined)?.messages ?? '-')}
                </div>
              </div>
              <a className="ade-btn primary" href={routePath('export_zip')} target="_blank" rel="noreferrer">全部打包 ZIP</a>
            </div>

            <div className="ade-fleet-grid">
              {connectors.length === 0 && !loading ? (
                <div className="ade-card ade-muted">暂无探测到的本地连接器。</div>
              ) : connectors.slice(0, 24).map((c, idx) => (
                <div key={idx} className="ade-card ade-stack-sm">
                  <div className="ade-stage-row">
                    <strong>{String(c.label || c.name || c.id || `连接器 ${idx + 1}`)}</strong>
                    <span className="ade-badge">{c.detected || c.available ? '已发现' : '未安装'}</span>
                  </div>
                  <div className="ade-muted">{String(c.path || c.kind || '只读探测')}</div>
                </div>
              ))}
            </div>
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
