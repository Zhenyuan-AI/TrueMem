import { useEffect, useState } from 'react'
import { apiGet, apiPost, normalizeCards, type AdeCardItem } from './adeApi'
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

  useEffect(() => {
    let alive = true
    setLoading(true)
    setErr('')
    if (sub === 'dream') {
      Promise.all([
        apiGet(routePath('proactive_dashboard'), 5_000).catch(() => ({ cards: [] })),
        apiGet<Record<string, unknown>>(routePath('dream_status'), 5_000).catch(() => null),
      ])
        .then(([pRes, dRes]) => {
          if (!alive) return
          setCards(normalizeCards(pRes))
          setDreamStatus(dRes)
        })
        .catch((e) => alive && setErr(`加载晨间交付失败：${e instanceof Error ? e.message : e}`))
        .finally(() => alive && setLoading(false))
    } else {
      Promise.all([
        apiGet<Record<string, unknown>>(routePath('connectors_detect'), 10_000).catch(() => ({} as Record<string, unknown>)),
        apiGet<Record<string, unknown>>(routePath('overview'), 10_000).catch(() => null),
      ])
        .then(([cRes, oRes]) => {
          if (!alive) return
          const rawList = Array.isArray(cRes?.connectors) ? cRes.connectors : Array.isArray(cRes?.items) ? cRes.items : []
          setConnectors(rawList as Record<string, unknown>[])
          setOverview(oRes)
        })
        .catch((e) => alive && setErr(`加载数据源失败：${e instanceof Error ? e.message : e}`))
        .finally(() => alive && setLoading(false))
    }
    return () => { alive = false }
  }, [sub])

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
        {err && <div className="ade-error" style={{ marginBottom: 10 }}>{err}</div>}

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
                <button className="ade-btn" onClick={runProactiveNow}>主动巡检</button>
                <button className="ade-btn primary" onClick={runDreamNow}>立即做一次梦</button>
              </div>
            </div>

            {cards.length === 0 && !loading ? (
              <div className="ade-card ade-muted">当前暂无待拍板的晨间交付卡。</div>
            ) : cards.map((c) => (
              <div key={c.id} className="ade-card ade-stack-sm">
                <div style={{ fontWeight: 600 }}>{c.title}</div>
                {c.summary && <div className="ade-muted" style={{ lineHeight: 1.5 }}>{c.summary}</div>}
                <div className="ade-action-bar" style={{ justifyContent: 'flex-end' }}>
                  <button className="ade-btn" onClick={() => actCard(c.id, 'dismiss')}>先放着</button>
                  <button className="ade-btn primary" onClick={() => actCard(c.id, 'approve')}>批准落盘</button>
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
    </>
  )
}
