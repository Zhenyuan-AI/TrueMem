import { useState } from 'react'
import { apiPost, type AdeBotItem, type AdeTeamItem } from './adeApi'
import { AdeNavIcon } from './AdeIcons'
import { routePath } from './routesManifest'

export function TeamSquadView({
  bots,
  teams,
  onRefresh,
}: {
  bots: AdeBotItem[]
  teams: AdeTeamItem[]
  onRefresh: () => void
}) {
  const [editingId, setEditingId] = useState('')
  const [name, setName] = useState('')
  const [goal, setGoal] = useState('')
  const [picked, setPicked] = useState<string[]>([])
  const [dispatchTeamId, setDispatchTeamId] = useState('')
  const [dispatchTitle, setDispatchTitle] = useState('')
  const [notice, setNotice] = useState('')
  const [packPreview, setPackPreview] = useState('')
  const [busy, setBusy] = useState(false)

  function startNew() {
    setEditingId('NEW')
    setName('')
    setGoal('')
    setPicked([])
  }

  function startEdit(t: AdeTeamItem) {
    setEditingId(t.teamId)
    setName(t.name)
    setGoal(t.projectGoal)
    setPicked([...t.members])
  }

  function toggleMember(ag: string) {
    setPicked((prev) => (prev.includes(ag) ? prev.filter((x) => x !== ag) : [...prev, ag]))
  }

  async function saveTeam() {
    if (!name.trim()) return
    setBusy(true)
    try {
      await apiPost(routePath('teams_save'), {
        team_id: editingId === 'NEW' ? '' : editingId,
        name: name.trim(),
        project_goal: goal.trim(),
        members: picked,
      })
      setNotice(`已保存团队「${name.trim()}」（组内只读互看已自动开通）`)
      setEditingId('')
      onRefresh()
    } catch (e) {
      setNotice(`保存失败：${e instanceof Error ? e.message : e}`)
    } finally {
      setBusy(false)
    }
  }

  async function removeTeam(teamId: string) {
    setBusy(true)
    try {
      await apiPost(routePath('teams_delete'), { team_id: teamId })
      setNotice('已移除该团队分组（成员工号与子仓不受影响）')
      onRefresh()
    } catch (e) {
      setNotice(`删除失败：${e instanceof Error ? e.message : e}`)
    } finally {
      setBusy(false)
    }
  }

  async function sendGroupTask() {
    if (!dispatchTeamId || !dispatchTitle.trim()) return
    setBusy(true)
    try {
      const res = await apiPost<Record<string, unknown>>(routePath('teams_dispatch'), {
        team_id: dispatchTeamId,
        title: dispatchTitle.trim(),
        goal: dispatchTitle.trim(),
      })
      setNotice(`已向该团队全员派发 ${String(res?.count || 0)} 张协同工单`)
      setDispatchTitle('')
      setDispatchTeamId('')
    } catch (e) {
      setNotice(`群发失败：${e instanceof Error ? e.message : e}`)
    } finally {
      setBusy(false)
    }
  }

  async function exportPack(teamId: string) {
    try {
      const res = await apiPost<Record<string, unknown>>(routePath('teams_export_pack'), { team_id: teamId })
      setPackPreview(JSON.stringify(res?.pack || res, null, 2))
    } catch (e) {
      setNotice(`导出失败：${e instanceof Error ? e.message : e}`)
    }
  }

  return (
    <>
      <div className="ade-stage-head" style={{ paddingBottom: 12 }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <h1 className="ade-stage-title" style={{ margin: 0 }}>团队与项目组（{teams.length}）</h1>
          <button className="ade-btn primary" onClick={startNew}>+ 组建新团队</button>
        </div>
      </div>

      <div className="ade-scroll" style={{ padding: 20, maxWidth: 820, display: 'flex', flexDirection: 'column', gap: 12 }}>
        {notice && <div className="ade-card" style={{ background: '#fafafa' }}>{notice}</div>}

        {editingId && (
          <div className="ade-card" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <div style={{ fontWeight: 600 }}>{editingId === 'NEW' ? '组建新团队（拉群命名）' : '编辑团队成员'}</div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <input
                className="ade-search-input"
                style={{ width: 220 }}
                placeholder="团队名称（如：ADE 攻坚组）"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
              <input
                className="ade-search-input"
                style={{ flex: 1, minWidth: 220 }}
                placeholder="项目目标一句话说明"
                value={goal}
                onChange={(e) => setGoal(e.target.value)}
              />
            </div>
            <div style={{ fontSize: 12, color: '#71717a' }}>勾选拉入本团队的伙伴（已选 {picked.length} 人）：</div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, maxHeight: 160, overflowY: 'auto' }}>
              {bots.map((b) => {
                const on = picked.includes(b.name)
                return (
                  <button
                    key={b.name}
                    type="button"
                    className={`ade-btn ${on ? 'primary' : ''}`}
                    style={{ padding: '3px 9px', gap: 4 }}
                    onClick={() => toggleMember(b.name)}
                  >
                    {on ? <AdeNavIcon name="check" size={13} /> : '+ '}{b.displayName}
                  </button>
                )
              })}
            </div>
            <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
              <button className="ade-btn" onClick={() => setEditingId('')}>取消</button>
              <button className="ade-btn primary" disabled={busy} onClick={saveTeam}>保存团队</button>
            </div>
          </div>
        )}

        {teams.length === 0 && !editingId ? (
          <div className="ade-card" style={{ color: '#71717a' }}>
            还没有建立项目团队。点击右上角「+ 组建新团队」即可把指定伙伴拉到一个团队里协同派单与一键打包。
          </div>
        ) : teams.map((t) => (
          <div key={t.teamId} className="ade-card" style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <div>
                <strong style={{ fontSize: 14 }}>{t.name}</strong>
                <span style={{ marginLeft: 8, fontSize: 12, color: '#71717a' }}>{t.members.length} 名成员</span>
                {t.projectGoal && <div style={{ fontSize: 12, color: '#52525b', marginTop: 2 }}>{t.projectGoal}</div>}
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <button className="ade-btn" onClick={() => setDispatchTeamId(dispatchTeamId === t.teamId ? '' : t.teamId)}>群发任务</button>
                <button className="ade-btn" onClick={() => startEdit(t)}>增减成员</button>
                <button className="ade-btn" onClick={() => exportPack(t.teamId)}>导出团队包</button>
                <button className="ade-btn" onClick={() => removeTeam(t.teamId)}>解散</button>
              </div>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 5 }}>
              {t.members.map((m) => {
                const found = bots.find((b) => b.name === m)
                return <span key={m} className="ade-badge">{found ? found.displayName : m}</span>
              })}
            </div>
            {dispatchTeamId === t.teamId && (
              <div style={{ display: 'flex', gap: 8, paddingTop: 6, borderTop: '1px solid #f4f4f5' }}>
                <input
                  className="ade-search-input"
                  placeholder={`向「${t.name}」全员派发协同事项…`}
                  value={dispatchTitle}
                  onChange={(e) => setDispatchTitle(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && sendGroupTask()}
                />
                <button className="ade-btn primary" disabled={busy} onClick={sendGroupTask}>派发</button>
              </div>
            )}
          </div>
        ))}

        {packPreview && (
          <div className="ade-card">
            <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
              <strong>已导出的脱敏团队生态包（JSON）</strong>
              <button className="ade-btn" style={{ padding: '2px 8px' }} onClick={() => setPackPreview('')}>关闭</button>
            </div>
            <pre style={{ margin: 0, maxHeight: 220, overflow: 'auto', fontSize: 11.5 }}>{packPreview}</pre>
          </div>
        )}
      </div>
    </>
  )
}
