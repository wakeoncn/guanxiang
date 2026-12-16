/**
 * API 密钥页（G2）：签发 → 明文一次性 → 列表 → 吊销。
 *
 * 三条不可让步的规则：
 *  1. **明文只出现一次**：签发响应里的 api_key 只放进一次性面板，不进 localStorage、
 *     不进列表、不进 URL；关闭面板后页面无法再取回（库里只有 SHA-256）。
 *  2. **域只能收窄**：限定域勾选项来自绑定用户已有域，服务端仍会二次校验
 *     （「只减不增」不是前端能保证的事）。
 *  3. **可用性看服务端**：state（生效/已过期/已吊销）由后端判定，页面不自己比时间。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  fetchApiKeys,
  fetchDomains,
  issueApiKey,
  revokeApiKey,
  searchUsers,
  type AdminUser,
  type ApiKeyItem,
  type DomainItem,
  type IssuedApiKey,
} from '../api/admin'
import { tr } from '../i18n';

const STATE_LABELS: Record<string, { text: string; cls: string }> = {
  active: { text: tr("生效"), cls: 'ok' },
  expired: { text: tr("已过期"), cls: 'warn' },
  revoked: { text: tr("已吊销"), cls: 'err' },
}

function stateOf(item: ApiKeyItem) {
  return STATE_LABELS[item.state] ?? { text: item.state, cls: '' }
}

function time(value: string | null): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

/** datetime-local 的值（本地时间）→ 后端可解析的 ISO 串；空值 = 长期有效 */
function toIso(local: string): string | null {
  if (!local) return null
  const at = new Date(local)
  return Number.isNaN(at.getTime()) ? null : at.toISOString()
}

export default function ApiKeysPage() {
  // null = 尚未取到（含加载失败）：不能与「取到了但为空」混为一谈，
  // 否则加载失败时页面会显示「暂无签发记录」——那是在替服务端撒谎。
  const [items, setItems] = useState<ApiKeyItem[] | null>(null)
  const [domains, setDomains] = useState<DomainItem[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [issued, setIssued] = useState<IssuedApiKey | null>(null)
  const [open, setOpen] = useState(false)
  const [keyword, setKeyword] = useState('')
  const [candidates, setCandidates] = useState<AdminUser[]>([])
  const [user, setUser] = useState<AdminUser | null>(null)
  const [name, setName] = useState('')
  const [expiresAt, setExpiresAt] = useState('')
  const [scoped, setScoped] = useState<number[]>([])
  const [limitDomains, setLimitDomains] = useState(false)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [keys, doms] = await Promise.all([fetchApiKeys(), fetchDomains()])
      setItems(keys.items)
      setDomains(doms.items)
      setError('')
    } catch (e) {
      setItems(null)
      setError(e instanceof Error && e.message ? e.message : tr("加载密钥列表失败，请稍后重试"))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const doSearch = async () => {
    setError('')
    try {
      const result = await searchUsers(keyword.trim())
      setCandidates(result.items)
      if (result.items.length === 0) setMessage(tr("未找到匹配的用户"))
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("检索用户失败，请稍后重试"))
    }
  }

  const pickUser = (item: AdminUser) => {
    setUser(item)
    setCandidates([])
    setScoped([])
  }

  const resetForm = () => {
    setUser(null)
    setName('')
    setExpiresAt('')
    setScoped([])
    setLimitDomains(false)
    setKeyword('')
    setCandidates([])
  }

  const submit = async () => {
    if (!user) {
      setError(tr("请先选择密钥绑定的业务用户"))
      return
    }
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const result = await issueApiKey({
        user_id: user.id,
        name: name.trim(),
        expires_at: toIso(expiresAt),
        domain_ids: limitDomains ? scoped : null,
      })
      setIssued(result)
      setOpen(false)
      resetForm()
      await load()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("签发失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const revoke = async (item: ApiKeyItem) => {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      await revokeApiKey(item.id)
      setMessage(`已吊销密钥：${item.key_prefix}…（${item.user_name ?? item.user_id}）`)
      await load()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("吊销失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="admin-page">
      {issued ? (
        <section className="admin-panel" role="dialog" aria-label={tr("密钥签发结果")}>
          <div className="admin-panel-header">{tr("密钥已签发——明文仅显示这一次")}</div>
          <div className="panel-form">
            <div className="alert alert-error">
              {tr("请立即复制并交付给使用者。关闭后无法再次查看：服务端只保存摘要，不保存明文。")}
            </div>
            <div className="secret-box" data-testid="api-key-plaintext">
              {issued.api_key}
            </div>
            <div className="panel-note">
              {tr("绑定用户")} {issued.user_id}
              {issued.expires_at ? ` · 过期时间 ${time(issued.expires_at)}` : tr(" · 长期有效")}
              {issued.domain_ids ? ` · 限定数据域 ${issued.domain_ids.join('、')}` : tr(" · 随用户全部数据域")}
            </div>
            <div className="form-actions">
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => setIssued(null)}
              >
                {tr("我已保存，关闭")}
              </button>
            </div>
          </div>
        </section>
      ) : null}

      <section className="admin-panel">
        <div className="admin-panel-header">
          <span>{tr("密钥列表")}</span>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => setOpen((v) => !v)}
          >
            {open ? tr("收起签发") : tr("签发密钥")}
          </button>
        </div>

        {error ? (
          <div className="alert alert-error alert-action" role="alert">
            <span>{error}</span>
            {items === null && !loading ? (
              <button type="button" className="btn btn-ghost" onClick={() => void load()}>
                {tr("重试")}
              </button>
            ) : null}
          </div>
        ) : null}
        {message ? <div className="alert">{message}</div> : null}

        {open ? (
          <div className="panel-form">
            <div className="field-row">
              <label className="field field-inline">
                <span>{tr("绑定用户")}</span>
                <input
                  className="input"
                  aria-label={tr("绑定用户检索")}
                  placeholder={tr("姓名 / 账号 / 手机号")}
                  value={keyword}
                  onChange={(e) => setKeyword(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void doSearch()
                  }}
                />
              </label>
              <button type="button" className="btn" onClick={() => void doSearch()}>
                {tr("搜索")}
              </button>
              {user ? (
                <span className="chip">
                  {tr("已选：")}{user.name}（{user.id}）
                  {user.position ? ` · ${user.position}` : ''}
                </span>
              ) : null}
            </div>
            {candidates.length > 0 ? (
              <ul className="todo-list">
                {candidates.map((item) => (
                  <li className="todo-item" key={item.id}>
                    <div className="todo-main">
                      <span className="todo-title">{item.name}</span>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        aria-label={`选择用户${item.name}`}
                        onClick={() => pickUser(item)}
                      >
                        {tr("选择")}
                      </button>
                    </div>
                    <div className="todo-meta">
                      <span>ID {item.id}</span>
                      {item.username ? <span>{tr("账号")} {item.username}</span> : null}
                      {item.phone_masked ? <span>{item.phone_masked}</span> : null}
                    </div>
                  </li>
                ))}
              </ul>
            ) : null}
            <div className="field-row">
              <label className="field">
                <span>{tr("用途说明")}</span>
                <input
                  className="input"
                  aria-label={tr("用途说明")}
                  placeholder={tr("如 AI助手-数据库分析")}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
              </label>
              <label className="field">
                <span>{tr("过期时间（留空 = 长期有效）")}</span>
                <input
                  className="input"
                  type="datetime-local"
                  aria-label={tr("过期时间")}
                  value={expiresAt}
                  onChange={(e) => setExpiresAt(e.target.value)}
                />
              </label>
            </div>
            <label className="field field-inline">
              <input
                type="checkbox"
                checked={limitDomains}
                onChange={(e) => setLimitDomains(e.target.checked)}
              />
              <span>{tr("限定数据域（只能收窄，不能超出该用户已有域）")}</span>
            </label>
            {limitDomains ? (
              <div className="value-picker">
                {domains.length === 0 ? (
                  <span className="dim-state">{tr("暂无可用数据域")}</span>
                ) : (
                  domains.map((d) => (
                    <label className="field field-inline" key={d.id}>
                      <input
                        type="checkbox"
                        aria-label={`限定域${d.domain_name}`}
                        checked={scoped.includes(d.id)}
                        onChange={() =>
                          setScoped((prev) =>
                            prev.includes(d.id)
                              ? prev.filter((x) => x !== d.id)
                              : [...prev, d.id],
                          )
                        }
                      />
                      <span>{d.domain_name}</span>
                    </label>
                  ))
                )}
              </div>
            ) : null}
            <div className="form-actions">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void submit()}
              >
                {tr("签发")}
              </button>
            </div>
          </div>
        ) : null}

        <table className="admin-table">
          <thead>
            <tr>
              <th>{tr("前缀")}</th>
              <th>{tr("绑定用户")}</th>
              <th>{tr("用途")}</th>
              <th>{tr("状态")}</th>
              <th>{tr("过期时间")}</th>
              <th>{tr("限定域")}</th>
              <th>{tr("调用次数")}</th>
              <th>{tr("最近使用")}</th>
              <th>{tr("操作")}</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={9}>
                  <div className="empty-state">{tr("正在加载…")}</div>
                </td>
              </tr>
            ) : items === null ? (
              <tr>
                <td colSpan={9}>
                  <div className="empty-state">{tr("密钥列表未加载，请查看上方提示后重试")}</div>
                </td>
              </tr>
            ) : items.length === 0 ? (
              <tr>
                <td colSpan={9}>
                  <div className="empty-state">{tr("暂无签发记录")}</div>
                </td>
              </tr>
            ) : (
              items.map((item) => {
                const state = stateOf(item)
                return (
                  <tr key={item.id}>
                    <td>{item.key_prefix}…</td>
                    <td>
                      {item.user_name ?? `用户 ${item.user_id}`}
                      <div className="cell-sub">
                        {item.username ? `账号 ${item.username} · ` : ''}ID {item.user_id}
                      </div>
                    </td>
                    <td>{item.name}</td>
                    <td>
                      <span className={`status-tag ${state.cls}`.trim()}>{state.text}</span>
                    </td>
                    <td>{item.expires_at ? time(item.expires_at) : tr("长期有效")}</td>
                    <td>{item.domain_ids ? item.domain_ids.join('、') : tr("全部域")}</td>
                    <td>{item.total_calls}</td>
                    <td>{time(item.last_used_at)}</td>
                    <td>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        aria-label={`吊销${item.key_prefix}`}
                        disabled={busy || item.state === 'revoked'}
                        onClick={() => void revoke(item)}
                      >
                        {tr("吊销")}
                      </button>
                    </td>
                  </tr>
                )
              })
            )}
          </tbody>
        </table>
      </section>
    </div>
  )
}
