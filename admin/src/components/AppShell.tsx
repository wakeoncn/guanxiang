import { useState, type ReactNode } from 'react'
import type { NavItem } from '../api/admin'
import { LanguageSwitcher } from '../i18n'
import SiteFooter from './SiteFooter'
import { tr } from '../i18n';

/**
 * 控制台外壳：238px 分组侧栏 + 品牌顶栏 + 工作区。
 *
 * 导航项由后端 `/api/admin/me/role` 下发（唯一事实源）——前端不做任何
 * 「哪个角色能看哪页」的判断，避免与后端 require_roles 边界漂移；
 * 页面切换为 state 驱动，不引入路由库；≤760px 走抽屉。
 */
interface AppShellProps {
  nav: NavItem[]
  page: string
  roleName: string
  onNavigate: (page: string) => void
  onLogout: () => void
  children: ReactNode
}

/** 按后端给的 group 顺序分组（不重排、不补默认页面）。 */
function groupNav(nav: NavItem[]): Array<{ label: string; items: NavItem[] }> {
  const groups: Array<{ label: string; items: NavItem[] }> = []
  for (const item of nav) {
    const found = groups.find((g) => g.label === item.group)
    if (found) found.items.push(item)
    else groups.push({ label: item.group, items: [item] })
  }
  return groups
}

export default function AppShell({
  nav,
  page,
  roleName,
  onNavigate,
  onLogout,
  children,
}: AppShellProps) {
  const [drawerOpen, setDrawerOpen] = useState(false)

  const navigate = (key: string) => {
    onNavigate(key)
    setDrawerOpen(false)
  }

  const title = tr(nav.find((item) => item.key === page)?.label ?? "观象问数")

  return (
    <div className="app-shell">
      <aside className={`sidebar${drawerOpen ? ' drawer-open' : ''}`} aria-label={tr("主导航")}>
        <div className="sidebar-brand">
          <span className="brand-mark" aria-hidden="true" />
          <span className="brand-name">{tr("观象问数")}</span>
        </div>
        <nav className="sidebar-nav">
          {groupNav(nav).map((group) => (
            <div className="nav-group" key={group.label}>
              <div className="nav-group-label">{tr(group.label)}</div>
              {group.items.map((item) => (
                <button
                  type="button"
                  key={item.key}
                  className={`nav-item${page === item.key ? ' active' : ''}`}
                  aria-current={page === item.key ? 'page' : undefined}
                  onClick={() => navigate(item.key)}
                >
                  {tr(item.label)}
                </button>
              ))}
            </div>
          ))}
        </nav>
      </aside>
      <div className={`drawer-mask${drawerOpen ? ' visible' : ''}`} onClick={() => setDrawerOpen(false)} />
      <div className="shell-main">
        <header className="topbar">
          <button
            type="button"
            className="menu-toggle"
            aria-label={tr("打开导航")}
            onClick={() => setDrawerOpen((v) => !v)}
          >
            ☰
          </button>
          <h1 className="topbar-title">{title}</h1>
          <div className="topbar-actions">
            <LanguageSwitcher />
            <span className="topbar-role">{tr(roleName)}</span>
            <button type="button" className="btn btn-ghost" onClick={onLogout}>
              {tr("退出")}
            </button>
          </div>
        </header>
        <main className="workspace">{children}</main>
        <SiteFooter />
      </div>
    </div>
  )
}
