import { useCallback, useEffect, useState } from 'react'
import { fetchAdminMe, type AdminMe } from './api/admin'
import { UNAUTHORIZED_EVENT, clearToken, getToken, type ApiError } from './api/client'
import AppShell from './components/AppShell'
import AccountsPage from './pages/AccountsPage'
import ApiKeysPage from './pages/ApiKeysPage'
import AuditPage from './pages/AuditPage'
import ApprovalsPage from './pages/ApprovalsPage'
import DashboardPage from './pages/DashboardPage'
import DataOnboardingPage from './pages/DataOnboardingPage'
import DomainsPage from './pages/DomainsPage'
import LlmConfigPage from './pages/LlmConfigPage'
import LoginPage from './pages/LoginPage'
import SiteFooter from './components/SiteFooter'
import MemoryPage from './pages/MemoryPage'
import PermRulesPage from './pages/PermRulesPage'
import SelfQueryPage from './pages/SelfQueryPage'
import UploadsPage from './pages/UploadsPage'
import UsersPage from './pages/UsersPage'
import { tr } from './i18n';

const NO_PERMISSION = tr("当前账号无管理权限，请联系系统管理员")

/** 尚未交付的页面：明说建设中，不摆假数字。 */
function PlaceholderPage({ label }: { label: string }) {
  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="admin-panel-header">{label}</div>
        <div className="empty-state">{tr("该页面将在后续阶段交付")}</div>
      </section>
    </div>
  )
}

export default function App() {
  const [loggedIn, setLoggedIn] = useState(() => getToken() !== null)
  const [me, setMe] = useState<AdminMe | null>(null)
  const [page, setPage] = useState('dashboard')
  const [loading, setLoading] = useState(() => getToken() !== null)
  const [error, setError] = useState('')

  // 没有外部回调再往地址栏塞 token 了（登录页直接换 token），
  // 因此只监听「已登录请求被后端判失效」这一件事。
  useEffect(() => {
    const onUnauthorized = () => setLoggedIn(false)
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized)
  }, [])

  // 身份与导航以服务端为准：前端不缓存角色，刷新即重新拉取
  const loadMe = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const info = await fetchAdminMe()
      setMe(info)
      setPage((current) =>
        info.nav.some((item) => item.key === current)
          ? current
          : (info.nav[0]?.key ?? 'dashboard'),
      )
    } catch (e) {
      setMe(null)
      const status = (e as ApiError).status
      setError(status === 403 ? NO_PERMISSION : e instanceof Error && e.message ? e.message : NO_PERMISSION)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    if (loggedIn) void loadMe()
    else setMe(null)
  }, [loggedIn, loadMe])

  const handleLogout = useCallback(() => {
    clearToken()
    setMe(null)
    setError('')
    setLoggedIn(false)
  }, [])

  if (!loggedIn) {
    return (
      <>
        <LoginPage onLoggedIn={() => setLoggedIn(true)} />
        <SiteFooter />
      </>
    )
  }

  if (loading) {
    return (
      <div className="app-boot">
        <div className="empty-state">{tr("正在加载…")}</div>
      </div>
    )
  }

  if (!me) {
    return (
      <div className="app-boot">
        <div className="boot-panel">
          <div className="alert alert-error" role="alert">
            {error || NO_PERMISSION}
          </div>
          <div className="boot-actions">
            <button type="button" className="btn btn-primary" onClick={() => void loadMe()}>
              {tr("重试")}
            </button>
            <button type="button" className="btn btn-ghost" onClick={handleLogout}>
              {tr("退出")}
            </button>
          </div>
        </div>
      </div>
    )
  }

  const pageCapabilities = me.nav.find((item) => item.key === page)?.capabilities ?? []

  return (
    <AppShell
      nav={me.nav}
      page={page}
      roleName={me.role_name}
      onNavigate={setPage}
      onLogout={handleLogout}
    >
      {/* 当前页可用的动作（服务端按角色下发）。只是体验：藏起来的按钮
          服务端一样会 403，权限边界始终在接口侧。 */}
      {page === 'dashboard' ? (
        <DashboardPage />
      ) : page === 'domains' ? (
        <DomainsPage />
      ) : page === 'onboarding' ? (
        <DataOnboardingPage capabilities={pageCapabilities} />
      ) : page === 'uploads' ? (
        <UploadsPage />
      ) : page === 'memory' ? (
        <MemoryPage />
      ) : page === 'perm' ? (
        <PermRulesPage />
      ) : page === 'apikeys' ? (
        <ApiKeysPage />
      ) : page === 'approvals' ? (
        <ApprovalsPage />
      ) : page === 'users' ? (
        <UsersPage />
      ) : page === 'audit' ? (
        <AuditPage capabilities={pageCapabilities} />
      ) : page === 'llm' ? (
        <LlmConfigPage />
      ) : page === 'accounts' ? (
        <AccountsPage currentAdminId={me.admin_id} />
      ) : page === 'selfquery' ? (
        <SelfQueryPage hasBusinessIdentity={me.has_business_identity} />
      ) : (
        <PlaceholderPage label={me.nav.find((item) => item.key === page)?.label ?? page} />
      )}
    </AppShell>
  )
}
