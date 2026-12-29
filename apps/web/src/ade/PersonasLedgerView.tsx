import { useEffect, useState } from 'react'
import { apiGet, apiPost } from './adeApi'
import { routePath } from './routesManifest'

export interface PersonaLedgerRow {
  handle: string
  display_name: string
  department: string
  role: string
  bio: string
  tags: string[]
  done_count: number
  review_count: number
  credit_score: number
  grade: string
  updated_at: string
}

interface DepartmentItem {
  id: string
  name: string
  function_tags?: string[]
  members?: string[]
  archived?: boolean
}

interface AlumniRow {
  handle: string
  department: string
  archived_at: string
  done_count: number
  review_count: number
  credit_score: number
  bio: string
  workspace_path: string
}

export function PersonasLedgerView({
  initialPersonas,
  initialTotal,
  initialDepartments,
}: {
  initialPersonas?: PersonaLedgerRow[]
  initialTotal?: number
  initialDepartments?: DepartmentItem[]
}) {
  const [subTab, setSubTab] = useState<'personas' | 'departments' | 'alumni'>('personas')
  const [items, setItems] = useState<PersonaLedgerRow[]>(initialPersonas || [])
  const [total, setTotal] = useState(initialTotal || 0)
  const [cursor, setCursor] = useState('')
  const [hasMore, setHasMore] = useState(false)
  const [q, setQ] = useState('')
  const [grade, setGrade] = useState('')
  const [loading, setLoading] = useState(false)
  const [err, setErr] = useState('')
  const [selected, setSelected] = useState<PersonaLedgerRow | null>(null)

  const [depts, setDepts] = useState<DepartmentItem[]>(initialDepartments || [])
  const [deptName, setDeptName] = useState('')
  const [deptNotice, setDeptNotice] = useState('')

  const [alumni, setAlumni] = useState<AlumniRow[]>([])
  const [alumniTotal, setAlumniTotal] = useState(0)
  const [alumniCursor, setAlumniCursor] = useState('')
  const [alumniMore, setAlumniMore] = useState(false)
  const [alumniQ, setAlumniQ] = useState('')
  const [selectedAlumni, setSelectedAlumni] = useState<AlumniRow | null>(null)

  async function fetchPersonas(reset = true, nextCur = '') {
    setLoading(true)
    setErr('')
    try {
      const d = await apiGet<{ items?: PersonaLedgerRow[]; total?: number; next_cursor?: string; has_more?: boolean }>(
        routePath('personas_page', { q: q.trim(), grade, limit: '20', cursor: reset ? '' : nextCur }),
        5_000,
      )
      const list = Array.isArray(d?.items) ? d.items : []
      setItems((prev) => (reset ? list : [...prev, ...list]))
      setTotal(Number(d?.total || 0))
      setCursor(String(d?.next_cursor || ''))
      setHasMore(Boolean(d?.has_more))
    } catch (e) {
      setErr(`加载成员画像失败：${e instanceof Error ? e.message : e}`)
    } finally {
      setLoading(false)
    }
  }

  async function fetchDepartments() {
    setLoading(true)
    setErr('')
    try {
      const d = await apiGet<{ departments?: DepartmentItem[] }>(routePath('departments_list'), 5_000)
      setDepts(Array.isArray(d?.departments) ? d.departments : [])
    } catch (e) {
      setErr(`加载部门编组失败：${e instanceof Error ? e.message : e}`)
    } finally {
      setLoading(false)
    }
  }

  async function fetchAlumni(reset = true, nextCur = '') {
    setLoading(true)
    setErr('')
    try {
      const d = await apiGet<{ items?: AlumniRow[]; total?: number; next_cursor?: string; has_more?: boolean }>(
        routePath('alumni_page', { q: alumniQ.trim(), limit: '20', cursor: reset ? '' : nextCur }),
        5_000,
      )
      const list = Array.isArray(d?.items) ? d.items : []
      setAlumni((prev) => (reset ? list : [...prev, ...list]))
      setAlumniTotal(Number(d?.total || 0))
      setAlumniCursor(String(d?.next_cursor || ''))
      setAlumniMore(Boolean(d?.has_more))
    } catch (e) {
      setErr(`加载历史档案失败：${e instanceof Error ? e.message : e}`)
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (subTab === 'personas') void fetchPersonas(true, '')
    else if (subTab === 'departments') void fetchDepartments()
    else void fetchAlumni(true, '')
  }, [subTab, grade])

  async function createDept() {
    const nm = deptName.trim()
    if (!nm) return
    setDeptNotice('')
    try {
      await apiPost(routePath('departments_save'), { name: nm, function_tags: ['general'] })
      setDeptName('')
      setDeptNotice(`已新建部门：${nm}`)
      await fetchDepartments()
    } catch (e) {
      setErr(`保存部门失败：${e instanceof Error ? e.message : e}`)
    }
  }

  return (
    <>
      <div className="ade-stage-head">
        <div className="ade-stage-row">
          <h1 className="ade-stage-title" style={{ margin: 0 }}>成员画像与信用账本</h1>
          <span className="ade-muted">在役 {total} · 历史 {alumniTotal}</span>
        </div>
        <div className="ade-subtabs">
          <button className={`ade-subtab ${subTab === 'personas' ? 'active' : ''}`} onClick={() => setSubTab('personas')}>画像与信用 ({total})</button>
          <button className={`ade-subtab ${subTab === 'departments' ? 'active' : ''}`} onClick={() => setSubTab('departments')}>部门编组 ({depts.length})</button>
          <button className={`ade-subtab ${subTab === 'alumni' ? 'active' : ''}`} onClick={() => setSubTab('alumni')}>历史档案 ({alumniTotal})</button>
        </div>
      </div>

      <div className="ade-scroll ade-pad-stage">
        {err && <div className="ade-error">{err}</div>}

        {subTab === 'personas' && (
          <div className="ade-stack">
            <div className="ade-action-bar">
              <input
                className="ade-search-input"
                style={{ flex: 1 }}
                placeholder="搜成员名 / 部门 / 专长标签…"
                value={q}
                onChange={(e) => setQ(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && fetchPersonas(true, '')}
              />
              <select className="ade-select" value={grade} onChange={(e) => setGrade(e.target.value)}>
                <option value="">全部等级</option>
                <option value="S">S 级</option>
                <option value="A">A 级</option>
                <option value="B">B 级</option>
                <option value="C">C 级</option>
              </select>
              <button className="ade-btn" onClick={() => fetchPersonas(true, '')}>查询</button>
            </div>

            {items.length === 0 && !loading ? (
              <div className="ade-card ade-muted">
                无匹配成员。
                {(q || grade) && <button className="ade-btn" style={{ marginLeft: 8 }} onClick={() => { setQ(''); setGrade('') }}>清空筛选</button>}
              </div>
            ) : items.map((p) => (
              <button key={p.handle} className="ade-row-card" onClick={() => setSelected(p)}>
                <div className="ade-stage-row">
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                    <span className={`ade-grade g-${p.grade}`}>{p.grade}</span>
                    <strong style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{p.display_name}</strong>
                    <span className="ade-badge">{p.department}</span>
                  </div>
                  <span className="ade-muted">结单 {p.done_count} · 互审 {p.review_count} · 信用 {p.credit_score}</span>
                </div>
                {p.tags.length > 0 && (
                  <div className="ade-tag-row">
                    {p.tags.slice(0, 5).map((t) => <span key={t} className="ade-badge">{t}</span>)}
                  </div>
                )}
              </button>
            ))}

            {hasMore && (
              <div style={{ textAlign: 'center', padding: 8 }}>
                <button className="ade-btn" disabled={loading} onClick={() => fetchPersonas(false, cursor)}>
                  {loading ? '加载中…' : '加载下一页'}
                </button>
              </div>
            )}
          </div>
        )}

        {subTab === 'departments' && (
          <div className="ade-stack">
            <div className="ade-action-bar">
              <input
                className="ade-search-input"
                style={{ flex: 1 }}
                placeholder="新建部门名称（如：数据与记忆部）…"
                value={deptName}
                onChange={(e) => setDeptName(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && createDept()}
              />
              <button className="ade-btn primary" onClick={createDept}>新建部门</button>
            </div>
            {deptNotice && <div className="ade-notice">{deptNotice}</div>}
            {depts.length === 0 ? (
              <div className="ade-card ade-muted">暂未配置正式部门，可在上方一键创建。</div>
            ) : depts.map((d) => (
              <div key={d.id} className="ade-card ade-stack-sm">
                <div className="ade-stage-row">
                  <strong>🏢 {d.name}</strong>
                  <span className="ade-badge">{(d.members || []).length} 人</span>
                </div>
                <div className="ade-muted">职能：{(d.function_tags || []).join(' / ') || '通用'}</div>
              </div>
            ))}
          </div>
        )}

        {subTab === 'alumni' && (
          <div className="ade-stack">
            <div className="ade-action-bar">
              <input
                className="ade-search-input"
                style={{ flex: 1 }}
                placeholder="搜历史伙伴名或归档简介…"
                value={alumniQ}
                onChange={(e) => setAlumniQ(e.target.value)}
                onKeyDown={(e) => e.key === 'Enter' && fetchAlumni(true, '')}
              />
              <button className="ade-btn" onClick={() => fetchAlumni(true, '')}>查询</button>
            </div>
            {alumni.length === 0 && !loading ? (
              <div className="ade-card ade-muted">暂无历史伙伴退场档案。</div>
            ) : alumni.map((a) => (
              <button key={a.handle} className="ade-row-card" onClick={() => setSelectedAlumni(a)}>
                <div className="ade-stage-row">
                  <strong>{a.handle}</strong>
                  <span className="ade-muted">结单 {a.done_count} · 信用 {a.credit_score}</span>
                </div>
                <div className="ade-muted">{a.department} · 归档于 {a.archived_at.slice(0, 16)}</div>
              </button>
            ))}
            {alumniMore && (
              <div style={{ textAlign: 'center', padding: 8 }}>
                <button className="ade-btn" disabled={loading} onClick={() => fetchAlumni(false, alumniCursor)}>加载更多</button>
              </div>
            )}
          </div>
        )}
      </div>

      {selected && (
        <div className="ade-dialog-backdrop" onClick={() => setSelected(null)}>
          <div className="ade-dialog" onClick={(e) => e.stopPropagation()}>
            <div className="ade-stage-row">
              <strong>{selected.display_name}（{selected.grade} 级 · 信用 {selected.credit_score}）</strong>
              <button className="ade-icon-btn" onClick={() => setSelected(null)}>✕</button>
            </div>
            <div className="ade-muted">部门：{selected.department} · 结单 {selected.done_count} · 互审 {selected.review_count}</div>
            <div className="ade-tag-row">{selected.tags.map((t) => <span key={t} className="ade-badge">{t}</span>)}</div>
            <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.6 }}>{selected.bio || '尚未申报自主性格画像'}</div>
          </div>
        </div>
      )}

      {selectedAlumni && (
        <div className="ade-dialog-backdrop" onClick={() => setSelectedAlumni(null)}>
          <div className="ade-dialog" onClick={(e) => e.stopPropagation()}>
            <div className="ade-stage-row">
              <strong>历史档案：{selectedAlumni.handle}</strong>
              <button className="ade-icon-btn" onClick={() => setSelectedAlumni(null)}>✕</button>
            </div>
            <div className="ade-muted">原部门：{selectedAlumni.department} · 信用 {selectedAlumni.credit_score} · 子仓：{selectedAlumni.workspace_path}</div>
            <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.6 }}>{selectedAlumni.bio || '无文字简介'}</div>
            <div className="ade-action-bar" style={{ justifyContent: 'flex-end' }}>
              <a className="ade-btn primary" href={routePath('alumni_export', { handle: selectedAlumni.handle })} target="_blank" rel="noreferrer">
                导出档案 JSON
              </a>
            </div>
          </div>
        </div>
      )}
    </>
  )
}
