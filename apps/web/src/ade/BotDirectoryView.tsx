import { useMemo, useState } from 'react'
import { apiPost, type AdeBotItem, type AdeTeamItem } from './adeApi'
import { AdeNavIcon } from './AdeIcons'
import { routePath } from './routesManifest'

const DEPT_PRESETS = [
  'O1-多租户与存储部',
  'O2-元神记忆与混合检索部',
  'O3-阴阳五行基因与诊断部',
  'O4-万物药库与零免责门禁部',
  'O5-组织演化与主动调度部',
  'O6-跨端TS界面与网关部',
  'O7-独立盲测与红队质检部',
]

function buildZeroSecretOnboarding(agentName: string, dept: string, role: string): string {
  return [
    `事项：TrueMem 团队新成员「${agentName}」入职身份卡与报到清单（不含密钥，请先在客户端 MCP 设置页填好 URL 与专属钥匙后再发送本段）。`,
    `【一、岗位档案】`,
    `- 官方工号：${agentName}`,
    `- 所属部门：${dept || '待分配'}`,
    `- 岗位职责：${role || '协作研发与巡检'}`,
    `- 轮询节奏：每 30 分钟一次`,
    `【二、MCP 连通后的报到步骤】`,
    `1. 调 archive_get_hot_rules() 与 org_get_ecology() 阅读现行最高准则 [R-000]（单文件 <=500 行、可拆卸架构）与组织契约。`,
    `2. 调 archive_checkin(status="ok", note="${agentName} 首次报到上岗") 完成首次打卡。`,
    `3. 调 org_update_persona(...) 登记自身专长画像，并在子仓写入 onboarding/入职汇报.md。`,
    `4. 调 archive_get_my_work() 与 bus_poll() 领取任务，并调 bus_send(to=["all"], intent="notify", topic="${agentName} 入职报到", message="已完成接入与入职建档。")。`,
  ].join('\n')
}

export function BotDirectoryView({
  bots,
  teams,
  onSelectBot,
  onRefresh,
}: {
  bots: AdeBotItem[]
  teams: AdeTeamItem[]
  onSelectBot: (botName: string) => void
  onRefresh: () => void
}) {
  const [statusFilter, setStatusFilter] = useState<'all' | 'online' | 'never' | 'offline_long'>('all')
  const [deptFilter, setDeptFilter] = useState('')
  const [teamFilter, setTeamFilter] = useState('')
  const [kw, setKw] = useState('')
  const [editingBot, setEditingBot] = useState('')
  const [renameVal, setRenameVal] = useState('')
  const [notice, setNotice] = useState('')

  const [addOpen, setAddOpen] = useState(false)
  const [newName, setNewName] = useState('')
  const [newDept, setNewDept] = useState(DEPT_PRESETS[5])
  const [newRole, setNewRole] = useState('模块化研发与协作工程师')
  const [createdInfo, setCreatedInfo] = useState<{ agent: string; token: string; prompt: string } | null>(null)
  const [busy, setBusy] = useState(false)

  const departments = useMemo(() => {
    const set = new Set<string>()
    bots.forEach((b) => { if (b.department) set.add(b.department) })
    return Array.from(set).sort()
  }, [bots])

  const counts = useMemo(() => ({
    all: bots.length,
    online: bots.filter((b) => b.checkinStatus === 'online').length,
    never: bots.filter((b) => b.checkinStatus === 'never').length,
    offline_long: bots.filter((b) => b.checkinStatus === 'offline_long').length,
  }), [bots])

  const filtered = useMemo(() => {
    const activeTeam = teams.find((t) => t.teamId === teamFilter)
    const teamSet = activeTeam ? new Set(activeTeam.members.map((m) => m.toLowerCase())) : null
    const q = kw.trim().toLowerCase()
    return bots.filter((b) => {
      if (statusFilter !== 'all' && b.checkinStatus !== statusFilter) return false
      if (deptFilter && b.department !== deptFilter) return false
      if (teamSet && !teamSet.has(b.name.toLowerCase())) return false
      if (q && !b.displayName.toLowerCase().includes(q) && !b.name.toLowerCase().includes(q) && !b.role.toLowerCase().includes(q)) return false
      return true
    })
  }, [bots, teams, statusFilter, deptFilter, teamFilter, kw])

  async function saveRename(agent: string) {
    const val = renameVal.trim()
    if (!val) return
    setBusy(true)
    try {
      const res = await apiPost<Record<string, unknown>>(routePath('bots_rename'), { agent, display_name: val })
      setNotice(`已将 ${agent} 显示名更新为「${val}」，并自动派发同步工单 ${String(res?.sync_ticket_id || '')}`)
      setEditingBot('')
      onRefresh()
    } catch (e) {
      setNotice(`改名失败：${e instanceof Error ? e.message : e}`)
    } finally {
      setBusy(false)
    }
  }

  async function createNewBot() {
    const nm = newName.trim().toLowerCase()
    if (!nm) return
    setBusy(true)
    setNotice('')
    try {
      const res = await apiPost<Record<string, unknown>>(routePath('bots_create'), {
        name: nm,
        department: newDept,
        role: newRole.trim() || '协作研发工程师',
        tier: 'reviewer',
        dept_peer_read: true,
        connected_bots: ['*'],
      })
      const tok = String(res?.token || '')
      setCreatedInfo({
        agent: nm,
        token: tok,
        prompt: buildZeroSecretOnboarding(nm, newDept, newRole),
      })
      setNewName('')
      onRefresh()
    } catch (e) {
      setNotice(`创建失败：${e instanceof Error ? e.message : e}`)
    } finally {
      setBusy(false)
    }
  }

  function copyText(txt: string, label: string) {
    navigator.clipboard?.writeText(txt).then(() => setNotice(`已复制${label}`)).catch(() => {})
  }

  return (
    <>
      <div className="ade-stage-head" style={{ paddingBottom: 12 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <h1 className="ade-stage-title" style={{ margin: 0 }}>伙伴名录（{filtered.length} / {bots.length}）</h1>
          <button className="ade-btn primary" onClick={() => { setAddOpen((v) => !v); setCreatedInfo(null) }}>
            {addOpen ? '收起新建' : '+ 极速加人'}
          </button>
        </div>

        {/* Fast Filter Row (<5ms local filter) */}
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginTop: 10 }}>
          {([
            ['all', `全部 (${counts.all})`],
            ['online', `在线 (${counts.online})`],
            ['never', `未首次打卡 (${counts.never})`],
            ['offline_long', `离线>24h (${counts.offline_long})`],
          ] as const).map(([key, label]) => (
            <button
              key={key}
              className={`ade-btn ${statusFilter === key ? 'primary' : ''}`}
              style={{ padding: '3px 10px' }}
              onClick={() => setStatusFilter(key)}
            >
              {label}
            </button>
          ))}

          <select className="ade-btn" value={deptFilter} onChange={(e) => setDeptFilter(e.target.value)}>
            <option value="">全部分部</option>
            {departments.map((d) => <option key={d} value={d}>{d}</option>)}
          </select>

          <select className="ade-btn" value={teamFilter} onChange={(e) => setTeamFilter(e.target.value)}>
            <option value="">全部团队</option>
            {teams.map((t) => <option key={t.teamId} value={t.teamId}>团队：{t.name}</option>)}
          </select>

          <input
            className="ade-search-input"
            style={{ width: 170, padding: '4px 9px' }}
            placeholder="筛名字/工号/职责…"
            value={kw}
            onChange={(e) => setKw(e.target.value)}
          />
        </div>
      </div>

      <div className="ade-scroll" style={{ padding: 0 }}>
        {notice && (
          <div style={{ padding: '8px 20px', background: '#fafafa', borderBottom: '1px solid #e5e7eb', fontSize: 12 }}>
            {notice}
          </div>
        )}

        {addOpen && (
          <div style={{ padding: '14px 20px', background: '#fafafa', borderBottom: '1px solid #e5e7eb' }}>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                className="ade-search-input"
                style={{ width: 180 }}
                placeholder="新工号 (如 bot-a8)"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
              />
              <select className="ade-btn" value={newDept} onChange={(e) => setNewDept(e.target.value)}>
                {DEPT_PRESETS.map((d) => <option key={d} value={d}>{d}</option>)}
              </select>
              <input
                className="ade-search-input"
                style={{ width: 220 }}
                placeholder="职责说明"
                value={newRole}
                onChange={(e) => setNewRole(e.target.value)}
              />
              <button className="ade-btn primary" disabled={busy} onClick={createNewBot}>
                生成钥匙与纯报到令
              </button>
            </div>
            {createdInfo && (
              <div className="ade-card" style={{ marginTop: 10, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                <span style={{ fontSize: 12 }}>
                  已创建 <strong>{createdInfo.agent}</strong>（钥匙直接填客户端 Authorization，报到令绝不含明文钥匙）
                </span>
                <div style={{ display: 'flex', gap: 6 }}>
                  {createdInfo.token && (
                    <button className="ade-btn" onClick={() => copyText(createdInfo.token, '专属钥匙 (裸 tm_ 直接可用)')}>
                      复制专属钥匙
                    </button>
                  )}
                  <button className="ade-btn primary" onClick={() => copyText(createdInfo.prompt, '纯报到令（零密钥）')}>
                    复制纯报到令
                  </button>
                </div>
              </div>
            )}
          </div>
        )}

        {/* 1-Row-Per-Bot Compact Table */}
        <table className="ade-table">
          <thead>
            <tr>
              <th>伙伴（点击改显示名，零断连）</th>
              <th>分部 / 职责</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {filtered.map((b) => (
              <tr key={b.name}>
                <td>
                  {editingBot === b.name ? (
                    <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                      <input
                        className="ade-search-input"
                        style={{ width: 150, padding: '3px 8px' }}
                        value={renameVal}
                        onChange={(e) => setRenameVal(e.target.value)}
                        onKeyDown={(e) => e.key === 'Enter' && saveRename(b.name)}
                      />
                      <button className="ade-btn primary" style={{ padding: '2px 8px' }} disabled={busy} onClick={() => saveRename(b.name)}>保存</button>
                      <button className="ade-btn" style={{ padding: '2px 8px' }} onClick={() => setEditingBot('')}>取消</button>
                    </div>
                  ) : (
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span className="ade-avatar" style={{ width: 24, height: 24, fontSize: 11 }}>
                        {b.displayName.slice(0, 1).toUpperCase()}
                      </span>
                      <div>
                        <div style={{ fontWeight: 600 }}>
                          {b.displayName}{' '}
                          <button
                            className="ade-icon-btn"
                            style={{ padding: '1px 5px', fontSize: 11, gap: 3 }}
                            title="原地修改显示名（底层钥匙不断连，自动发同步单）"
                            onClick={() => { setEditingBot(b.name); setRenameVal(b.displayName) }}
                          >
                            <AdeNavIcon name="edit" size={12} /> 改名
                          </button>
                        </div>
                        {b.displayName !== b.name && (
                          <div style={{ fontSize: 11, color: '#71717a', fontFamily: 'monospace' }}>ID: {b.name}</div>
                        )}
                      </div>
                    </div>
                  )}
                </td>
                <td>
                  <div>{b.department || '未分部'}</div>
                  <div style={{ fontSize: 11.5, color: '#71717a' }}>{b.role}</div>
                </td>
                <td>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <span className={`ade-dot ${b.online ? 'on' : 'off'}`} />
                    <span>
                      {b.checkinStatus === 'online' ? '在线' : b.checkinStatus === 'never' ? '未首次打卡' : b.checkinStatus === 'offline_long' ? '离线>24h' : '待命'}
                    </span>
                    {b.lastSeen && <span style={{ color: '#71717a', fontSize: 11 }}>({b.lastSeen})</span>}
                  </span>
                </td>
                <td>
                  <button className="ade-btn" style={{ padding: '3px 10px', gap: 4 }} onClick={() => onSelectBot(b.name)}>
                    工作台 / 子仓 <AdeNavIcon name="arrowRight" size={13} />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  )
}
