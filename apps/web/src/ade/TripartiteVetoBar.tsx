import { useEffect, useState } from 'react'
import { apiGet, apiPost } from './adeApi'
import { ConfirmActionDialog, type PendingConfirmAction } from './ConfirmActionDialog'
import { routePath } from './routesManifest'

interface HardL2Item {
  id: string
  title: string
  boundary: string
  state: string
  to: string
  updated_at: string
}

interface AutonomousDecision {
  id: string
  title: string
  category: string
  proposed_by: string
  state: string
  updated_at: string
  owner_veto_reason?: string
}

interface GovernanceSummary {
  org_mode?: {
    mode?: string
    review_backlog?: number
    bug_open?: number
    directive?: string
  }
  owner_attention?: {
    hard_l2_tickets?: HardL2Item[]
    hard_l2_count?: number
    standing_active_count?: number
    sprint_active_count?: number
  }
  recent_decisions?: AutonomousDecision[]
}

const BOUNDARY_ZH: Record<string, string> = {
  money_payment: '资金支付',
  external_legal_terms: '法律条款',
  external_account_or_key: '外站账号/密钥',
  irreversible_data_delete: '不可逆删库',
}

const STATE_ZH: Record<string, string> = {
  pending_judicial: '待独立验收',
  ratified: '已自治生效',
  vetoed: '验收驳回',
  owner_vetoed: '已事后否决',
}

export function TripartiteVetoBar() {
  const [data, setData] = useState<GovernanceSummary | null>(null)
  const [expanded, setExpanded] = useState(false)
  const [notice, setNotice] = useState('')
  const [errMsg, setErrMsg] = useState('')
  const [pendingConfirm, setPendingConfirm] = useState<PendingConfirmAction | null>(null)
  const [busy, setBusy] = useState(false)

  async function loadGov() {
    try {
      const res = await apiGet<GovernanceSummary>(routePath('org_governance'), 4_000)
      setData(res)
    } catch {
      // Quietly keep bar collapsed when endpoint is unavailable in restricted mode
    }
  }

  useEffect(() => {
    void loadGov()
  }, [])

  async function vetoDecision(decisionId: string) {
    setErrMsg('')
    try {
      await apiPost(routePath('org_governance_veto'), {
        decision_id: decisionId,
        reason: '主人前端一键事后否决',
      })
      setNotice(`已事后否决自治决策 ${decisionId}，并记入永久护栏。`)
      await loadGov()
    } catch (e) {
      setErrMsg(`否决失败：${e instanceof Error ? e.message : e}`)
    }
  }

  if (!data?.org_mode) return null

  const isDrain = data.org_mode.mode === 'backlog_drain'
  const l2List = data.owner_attention?.hard_l2_tickets || []
  const decisions = data.recent_decisions || []
  const standingCnt = data.owner_attention?.standing_active_count ?? 0
  const sprintCnt = data.owner_attention?.sprint_active_count ?? 0

  return (
    <section className="ade-card ade-stack-sm" data-testid="ade-tripartite-bar" aria-label="三权自治与主人否决台">
      <div className="ade-stage-row" style={{ gap: 8, flexWrap: 'wrap' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <span className="ade-badge">{isDrain ? '封版清障中' : '自治运行中'}</span>
          <span style={{ fontSize: 12.5, fontWeight: 500 }}>
            {l2List.length > 0
              ? `仅 ${l2List.length} 项外部硬红线待您拍板`
              : '无外部红线待拍板 · 内部事务由团队三权自治'}
          </span>
          <span className="ade-muted">
            冲刺 {sprintCnt} · 常驻 {standingCnt}
          </span>
        </div>
        {(l2List.length > 0 || decisions.length > 0) && (
          <button
            className="ade-btn"
            data-testid="ade-tripartite-toggle"
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? '收起回执' : `自治回执 (${decisions.length})`}
          </button>
        )}
      </div>

      {notice && <div className="ade-notice">{notice}</div>}
      {errMsg && <div className="ade-error">{errMsg}</div>}

      {l2List.length > 0 && (
        <div className="ade-stack-sm">
          {l2List.map((item) => (
            <div key={item.id} className="ade-stage-row" style={{ gap: 8 }}>
              <span className="ade-badge">{BOUNDARY_ZH[item.boundary] || item.boundary}</span>
              <span style={{ flex: 1, fontSize: 12.5 }}>{item.title}</span>
              <span className="ade-muted">{item.id}</span>
            </div>
          ))}
        </div>
      )}

      {expanded && decisions.length > 0 && (
        <div className="ade-stack-sm" style={{ paddingTop: 6 }}>
          {decisions.slice(0, 6).map((d) => (
            <div key={d.id} className="ade-stage-row" style={{ gap: 8, flexWrap: 'wrap' }}>
              <div style={{ flex: 1, minWidth: 180 }}>
                <div style={{ fontSize: 12.5, fontWeight: 500 }}>{d.title}</div>
                <div className="ade-muted">
                  {STATE_ZH[d.state] || d.state} · 提案：{d.proposed_by} · {d.updated_at.slice(0, 16)}
                </div>
              </div>
              {d.state !== 'owner_vetoed' && d.state !== 'vetoed' && (
                <button
                  className="ade-btn"
                  data-testid={`ade-veto-btn-${d.id}`}
                  onClick={() =>
                    setPendingConfirm({
                      title: '确认事后一票否决',
                      message: `确定否决团队自治决策「${d.title}」并记入热规则护栏吗？`,
                      confirmLabel: '确认否决',
                      run: () => vetoDecision(d.id),
                    })
                  }
                >
                  一键否决
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      <ConfirmActionDialog
        pending={pendingConfirm}
        busy={busy}
        onCancel={() => setPendingConfirm(null)}
        onConfirm={async () => {
          if (!pendingConfirm) return
          setBusy(true)
          try { await pendingConfirm.run() } finally { setBusy(false); setPendingConfirm(null) }
        }}
      />
    </section>
  )
}
