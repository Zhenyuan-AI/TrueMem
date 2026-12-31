// Accessible modal dialog with Escape close, full Tab/Shift+Tab focus trap loop, trigger focus restore, and background scroll lock.
import { useEffect, useRef, type ReactNode } from 'react'
import { AdeNavIcon } from './AdeIcons'

const FOCUSABLE_SEL =
  'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'

function getFocusables(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE_SEL)).filter(
    (el) => el.offsetParent !== null || el === document.activeElement,
  )
}

let _openDialogCount = 0

export function AdeDialog({
  open,
  title,
  onClose,
  children,
}: {
  open: boolean
  title: string
  onClose: () => void
  children: ReactNode
}) {
  const panelRef = useRef<HTMLDivElement | null>(null)
  const triggerRef = useRef<HTMLElement | null>(null)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  useEffect(() => {
    if (!open) return
    triggerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    _openDialogCount += 1
    document.body.style.overflow = 'hidden'

    const focusTimer = window.setTimeout(() => {
      const panel = panelRef.current
      if (!panel) return
      const list = getFocusables(panel)
      ;(list[0] || panel).focus()
    }, 0)

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault()
        onCloseRef.current()
        return
      }
      if (e.key === 'Tab') {
        const panel = panelRef.current
        if (!panel) return
        const list = getFocusables(panel)
        if (list.length === 0) {
          e.preventDefault()
          panel.focus()
          return
        }
        const first = list[0]
        const last = list[list.length - 1]
        const active = document.activeElement as HTMLElement | null
        if (e.shiftKey) {
          if (!active || !panel.contains(active) || active === first || active === panel) {
            e.preventDefault()
            last.focus()
          }
        } else if (!active || !panel.contains(active) || active === last) {
          e.preventDefault()
          first.focus()
        }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => {
      window.clearTimeout(focusTimer)
      window.removeEventListener('keydown', onKeyDown)
      _openDialogCount = Math.max(0, _openDialogCount - 1)
      if (_openDialogCount === 0) {
        document.body.style.overflow = ''
      }
      if (triggerRef.current && typeof triggerRef.current.focus === 'function') {
        triggerRef.current.focus()
      }
    }
  }, [open])

  if (!open) return null

  return (
    <div className="ade-dialog-backdrop" onClick={onClose}>
      <div
        ref={panelRef}
        className="ade-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        tabIndex={-1}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="ade-stage-row">
          <strong>{title}</strong>
          <button className="ade-icon-btn" aria-label="关闭弹窗" onClick={onClose}>
            <AdeNavIcon name="close" size={15} />
          </button>
        </div>
        {children}
      </div>
    </div>
  )
}
