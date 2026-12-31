import { AdeDialog } from './AdeDialog'

export interface PendingConfirmAction {
  title: string
  message: string
  confirmLabel?: string
  danger?: boolean
  run: () => Promise<void> | void
}

export function ConfirmActionDialog({
  pending,
  busy = false,
  onCancel,
  onConfirm,
}: {
  pending: PendingConfirmAction | null
  busy?: boolean
  onCancel: () => void
  onConfirm: () => void
}) {
  return (
    <AdeDialog open={Boolean(pending)} title={pending?.title || '确认操作'} onClose={onCancel}>
      {pending && (
        <>
          <div style={{ fontSize: 13, lineHeight: 1.6 }}>{pending.message}</div>
          <div className="ade-action-bar" style={{ justifyContent: 'flex-end', marginTop: 8 }}>
            <button className="ade-btn" disabled={busy} onClick={onCancel}>取消</button>
            <button
              className={`ade-btn ${pending.danger ? 'danger' : 'primary'}`}
              disabled={busy}
              onClick={onConfirm}
            >
              {busy ? '执行中…' : pending.confirmLabel || '确认执行'}
            </button>
          </div>
        </>
      )}
    </AdeDialog>
  )
}
