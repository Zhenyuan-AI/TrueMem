import { useState } from 'react'
import { apiPost } from './adeApi'
import { AdeDialog } from './AdeDialog'
import { ConfirmActionDialog, type PendingConfirmAction } from './ConfirmActionDialog'
import { routePath } from './routesManifest'

export function SettingsDialog({
  open,
  onClose,
  settingsTab,
  onTabChange,
  settingsSummary,
  serverVersion,
}: {
  open: boolean
  onClose: () => void
  settingsTab: 'auth' | 'sync'
  onTabChange: (tab: 'auth' | 'sync') => void
  settingsSummary: string
  serverVersion?: string
}) {
  const [confirmLogout, setConfirmLogout] = useState<PendingConfirmAction | null>(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')

  async function doLogout() {
    setBusy(true)
    try {
      await apiPost(routePath('auth_logout'), {})
      window.location.href = '/login'
    } catch (e) {
      setNotice(`退出登录失败：${e instanceof Error ? e.message : e}`)
      setConfirmLogout(null)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <AdeDialog open={open} title="母仓设置" onClose={onClose}>
        <div className="ade-action-bar">
          <button className={`ade-pill ${settingsTab === 'auth' ? 'active' : ''}`} onClick={() => onTabChange('auth')}>
            认证与安全
          </button>
          <button className={`ade-pill ${settingsTab === 'sync' ? 'active' : ''}`} onClick={() => onTabChange('sync')}>
            云同步与备份
          </button>
        </div>
        <div className="ade-card">{settingsSummary}</div>
        {notice && <div className="ade-error" role="alert">{notice}</div>}
        {settingsTab === 'auth' ? (
          <div className="ade-card ade-stage-row">
            <div>
              <strong>当前会话管理</strong>
              <div className="ade-muted">退出后需重新验证登录凭据方可进入母仓。</div>
            </div>
            <button
              className="ade-btn"
              onClick={() =>
                setConfirmLogout({
                  title: '确认退出登录',
                  message: '退出当前母仓登录会话并返回登录页，是否继续？',
                  confirmLabel: '确认退出',
                  run: doLogout,
                })
              }
            >
              退出登录
            </button>
          </div>
        ) : (
          <div className="ade-card ade-stage-row">
            <div>
              <strong>主权数据整库备份</strong>
              <div className="ade-muted">一键打包下载完整母仓档案 ZIP（含操作审计留痕）。</div>
            </div>
            <a className="ade-btn primary" href={routePath('export_zip')} target="_blank" rel="noreferrer">
              导出整库 ZIP
            </a>
          </div>
        )}
        <div className="ade-muted">
          当前版本：{serverVersion ? `v${serverVersion}` : '—'}
        </div>
      </AdeDialog>
      <ConfirmActionDialog
        pending={confirmLogout}
        busy={busy}
        onCancel={() => setConfirmLogout(null)}
        onConfirm={() => { void confirmLogout?.run() }}
      />
    </>
  )
}
