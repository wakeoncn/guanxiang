import { useEffect, useState } from 'react'

import { getAuthConfig, webLogin, type AuthConfig } from '../api/auth'
import { LanguageSwitcher } from '../i18n'
import { tr } from '../i18n';

type Props = { onLogin: () => void }

export function LoginPage({ onLogin }: Props) {
  const [config, setConfig] = useState<AuthConfig | null>(null)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    getAuthConfig()
      .then(setConfig)
      .catch(() =>
        setConfig({ login_enabled: true, mode: 'account' }),
      )
  }, [])

  const submit = async () => {
    const account = username.trim()
    if (!account || !password || busy) return
    setBusy(true)
    setError(null)
    try {
      await webLogin(account, password)
      onLogin()
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("登录失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login-wrap">
      <div className="login-shell">
        <aside className="login-brand-panel" aria-hidden="true">
          <span className="brand large login-brand-mark">
            <span className="brand-mark" />
          </span>
          <p className="login-brand-lead">{tr("让数据回答业务问题")}</p>
          <p className="login-brand-copy">
            {tr("读取数据目录、执行只读查询，自动生成图表与可转发的分析报告；数据范围按你的权限过滤。")}
          </p>
        </aside>

        <div className="login-card">
          <div className="brand large">
            <span className="brand-mark" aria-hidden="true" />
            <span className="brand-name">{tr("观象问数")}</span>
          </div>
          <p className="login-sub">{tr("用一句话问数据，拿到可以直接转发的分析报告。")}</p>

          {error && <p className="alert-text" role="alert">{error}</p>}
          {config === null && <p className="hint">{tr("正在检查登录方式…")}</p>}

          {config?.login_enabled && (
            <form
              className="web-login"
              onSubmit={(event) => {
                event.preventDefault()
                void submit()
              }}
            >
              <label htmlFor="web-account">{tr("用户名")}</label>
              <input
                id="web-account"
                value={username}
                autoComplete="username"
                onChange={(event) => setUsername(event.target.value)}
              />
              <label htmlFor="web-password">{tr("口令")}</label>
              <input
                id="web-password"
                type="password"
                value={password}
                autoComplete="current-password"
                onChange={(event) => setPassword(event.target.value)}
              />
              <button
                type="submit"
                className="btn primary block"
                disabled={busy || !username.trim() || !password}
              >
                {busy ? tr("登录中…") : tr("登录")}
              </button>
            </form>
          )}

          {config && !config.login_enabled && (
            <p className="hint">{tr("当前环境未开放登录入口，请联系管理员。")}</p>
          )}

          <p className="login-foot">{tr("账号由管理员开通 · 报告含数据，请勿外传")}</p>
          <div className="login-lang"><LanguageSwitcher /></div>
        </div>
      </div>
    </div>
  )
}
