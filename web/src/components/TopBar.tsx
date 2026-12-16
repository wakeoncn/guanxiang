import { LanguageSwitcher } from '../i18n'
import { tr } from '../i18n';

type Props = {
  name: string
  view: 'home' | 'quick' | 'memory'
  onNavigate: (view: 'home' | 'quick' | 'memory') => void
  onLogout: () => void
}

export function TopBar({ name, view, onNavigate, onLogout }: Props) {
  return (
    <header className="topbar">
      <div className="brand">
        <span className="brand-mark" aria-hidden="true" />
        <span className="brand-name">{tr("观象问数")}</span>
      </div>
      <nav className="topnav" aria-label={tr("主导航")}>
        <button
          type="button"
          className={view === 'home' ? 'nav-link active' : 'nav-link'}
          aria-current={view === 'home' ? 'page' : undefined}
          onClick={() => onNavigate('home')}
        >
          {tr("问数")}
        </button>
        <button
          type="button"
          className={view === 'quick' ? 'nav-link active' : 'nav-link'}
          aria-current={view === 'quick' ? 'page' : undefined}
          onClick={() => onNavigate('quick')}
        >
          {tr("快速查询")}
        </button>
        <button
          type="button"
          className={view === 'memory' ? 'nav-link active' : 'nav-link'}
          aria-current={view === 'memory' ? 'page' : undefined}
          onClick={() => onNavigate('memory')}
        >
          {tr("我的业务记忆")}
        </button>
      </nav>
      <div className="topbar-right">
        <LanguageSwitcher />
        <span className="user-name">{name}</span>
        <button type="button" className="btn ghost" onClick={onLogout}>
          {tr("退出")}
        </button>
      </div>
    </header>
  )
}
