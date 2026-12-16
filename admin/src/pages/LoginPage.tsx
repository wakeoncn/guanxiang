import { useState, type FormEvent } from 'react'
import { login } from '../api/auth'
import { setToken } from '../api/client'
import { LanguageSwitcher } from '../i18n'
import { tr } from '../i18n';

interface LoginPageProps {
  onLoggedIn: () => void
}

export default function LoginPage({ onLoggedIn }: LoginPageProps) {
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault()
    if (busy) return
    const name = username.trim()
    if (!name || !password) {
      setError(tr("请输入用户名和口令"))
      return
    }
    setError('')
    setBusy(true)
    try {
      const result = await login(name, password)
      setToken(result.token)
      onLoggedIn()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("登录失败，请稍后重试"))
      setBusy(false)
    }
  }

  return (
    <div className="login-page">
      <div className="login-shell">
        <aside className="login-brand-panel" aria-hidden="true">
          <span className="brand-mark large" />
          <p className="login-brand-lead">{tr("让数据回答业务问题")}</p>
          <p className="login-brand-copy">
            {tr("统一管理数据域、权限规则与审批流，每一次取数都可追溯。")}
          </p>
        </aside>
        <form className="login-card" onSubmit={handleSubmit}>
          <div className="login-brand">
            <span className="brand-mark" aria-hidden="true" />
            <span className="brand-name">{tr("观象问数")}</span>
          </div>
          <p className="login-subtitle">{tr("数据管理控制台")}</p>
          {error ? (
            <div className="alert alert-error" role="alert">
              {error}
            </div>
          ) : null}
          <div className="login-fields">
            <label className="field" htmlFor="login-username">
              {tr("用户名")}
              <input
                id="login-username"
                className="input"
                type="text"
                name="username"
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                disabled={busy}
              />
            </label>
            <label className="field" htmlFor="login-password">
              {tr("口令")}
              <input
                id="login-password"
                className="input"
                type="password"
                name="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={busy}
              />
            </label>
          </div>
          <button type="submit" className="btn btn-primary btn-block" disabled={busy}>
            {busy ? tr("正在登录…") : tr("登录")}
          </button>
          <p className="login-hint">{tr("账号由系统管理员开通；忘记口令请联系管理员重置")}</p>
          <div className="login-lang"><LanguageSwitcher /></div>
        </form>
      </div>
    </div>
  )
}
