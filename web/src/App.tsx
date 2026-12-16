import { useCallback, useEffect, useState } from 'react'

import { getMe, logout, type Me } from './api/auth'
import { UNAUTHORIZED_EVENT } from './api/client'
import { SiteFooter } from './components/SiteFooter'
import { TopBar } from './components/TopBar'
import { HomePage } from './pages/HomePage'
import { LoginPage } from './pages/LoginPage'
import { MemoryPage } from './pages/MemoryPage'
import { QuickQueryPage } from './pages/QuickQueryPage'
import { ThreadPage } from './pages/ThreadPage'
import { tr } from './i18n';

type View =
  | { kind: 'home' }
  | { kind: 'quick' }
  | { kind: 'memory' }
  | { kind: 'thread'; threadId: number }

type NavKind = 'home' | 'quick' | 'memory'

export default function App() {
  const [me, setMe] = useState<Me | null>(null)
  const [checking, setChecking] = useState(true)
  const [view, setView] = useState<View>({ kind: 'home' })

  const refreshMe = useCallback(async () => {
    try {
      setMe(await getMe())
    } catch {
      setMe(null)
    } finally {
      setChecking(false)
    }
  }, [])

  useEffect(() => {
    void refreshMe()
  }, [refreshMe])

  useEffect(() => {
    const onUnauthorized = () => {
      setMe(null)
      setView({ kind: 'home' })
    }
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
  }, [])

  const signOut = async () => {
    try {
      await logout()
    } finally {
      setMe(null)
      setView({ kind: 'home' })
    }
  }

  if (checking) {
    return <div className="boot">{tr("正在进入观象问数…")}</div>
  }

  if (!me) {
    return (
      <>
        <LoginPage onLogin={() => { void refreshMe() }} />
        <SiteFooter />
      </>
    )
  }

  return (
    <div className="app-shell">
      <TopBar
        name={me.name || tr("业务用户")}
        view={view.kind === 'thread' ? 'home' : view.kind}
        onNavigate={(next: NavKind) => setView({ kind: next })}
        onLogout={() => { void signOut() }}
      />
      <main className="app-main">
        {view.kind === 'home' && (
          <HomePage
            onOpenThread={(threadId) => setView({ kind: 'thread', threadId })}
          />
        )}
        {view.kind === 'quick' && <QuickQueryPage />}
        {view.kind === 'memory' && <MemoryPage />}
        {view.kind === 'thread' && (
          <ThreadPage
            threadId={view.threadId}
            onBack={() => setView({ kind: 'home' })}
          />
        )}
      </main>
      <SiteFooter />
    </div>
  )
}
