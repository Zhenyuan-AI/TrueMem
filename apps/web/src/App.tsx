import { lazy, Suspense } from 'react'

const OrcaConsole = lazy(() => import('./console/OrcaConsole'))
const AdeShell = lazy(() => import('./ade/AdeShell'))

function normalize(pathname: string): string {
  const p = pathname.replace(/\/+$/, '')
  return p === '' ? '/' : p
}

export default function App() {
  const route = normalize(window.location.pathname)
  if (route === '/ade') {
    return (
      <Suspense fallback={<p className="tm-muted">加载 TrueMem ADE…</p>}>
        <AdeShell />
      </Suspense>
    )
  }
  if (route === '/' || route === '/console') {
    return (
      <Suspense fallback={<p className="tm-muted">加载 Orca 控制台…</p>}>
        <OrcaConsole />
      </Suspense>
    )
  }
  if (route === '/workbench/wuxing') {
    return (
      <main className="tm-shell">
        <h1>该页面已下线</h1>
        <p>五行已回归底层隐性生态驱动，请在 Orca 控制台的 Bot 生态面板查看每个 Bot 的实时属性。</p>
        <a href="/">返回 Orca 控制台</a>
      </main>
    )
  }
  return (
    <main className="tm-shell">
      <h1>未找到页面</h1>
      <a href="/">返回 Orca 控制台</a>
    </main>
  )
}
