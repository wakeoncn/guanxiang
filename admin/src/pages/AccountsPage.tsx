/**
 * 管理员账号页（G2-8c，仅系统管理员）。
 *
 * 这一页改的是「谁能进后台、以什么角色进」——管理员账号独立于业务用户，
 * 登录方式是**用户名 + 口令**。
 *
 * 四条规矩：
 *  1. **口令只进不出**：界面只提供「设置/重置口令」，没有任何地方读回它；
 *     编辑时留空即不改。
 *  2. **手机号只显示打码值**：原号不出接口。要换号码就重新录入，界面不提供
 *     「查看原号」的出口（详情页最容易顺手把 PII 带出去）。
 *  3. **角色与范围的中文名由服务端给**（`roles` 随列表下发）：前端不另抄一份
 *     角色表，否则加一个角色时总有一处漏掉。
 *  4. **「最后一个系统管理员」的拦截在服务端**：前端不自己算这条规则——两边
 *     各算一次必然漂移。服务端拒绝时把原因原样透出来。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  createAccount,
  fetchAccounts,
  setAccountStatus,
  updateAccount,
  type AccountRoleSpec,
  type AdminAccount,
} from '../api/admin'
import { tr } from '../i18n';

interface FormState {
  /** null = 新建 */
  id: number | null
  name: string
  username: string
  /** 编辑时留空 = 不改口令 */
  password: string
  /** 编辑时留空 = 不改号码 */
  phone: string
  roleType: string
  scope: string
}

function msg(e: unknown, fallback: string): string {
  return e instanceof Error && e.message ? e.message : fallback
}

export default function AccountsPage({ currentAdminId }: { currentAdminId: number }) {
  // null = 尚未加载（含加载失败）：与「加载到了但没有账号」严格区分
  const [items, setItems] = useState<AdminAccount[] | null>(null)
  const [roles, setRoles] = useState<AccountRoleSpec[]>([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [form, setForm] = useState<FormState | null>(null)
  const [pendingStatus, setPendingStatus] = useState<AdminAccount | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    setError('')
    try {
      const page = await fetchAccounts()
      setItems(page.items)
      setRoles(page.roles)
    } catch (e) {
      setItems(null)
      setError(msg(e, tr("加载管理员账号失败，请稍后重试")))
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const submit = async () => {
    if (!form) return
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const name = form.name.trim()
      if (!name) throw new Error(tr("姓名必填"))
      const phone = form.phone.trim()
      const scope = form.scope.trim()
      const username = form.username.trim()
      const password = form.password
      // 新建时只给一个 = 建了个「人在列表里、就是登不进来」的账号，当场拦下。
      // 编辑时不套这条：登录名是回填的，改口令本来就只填口令这一格。
      if (form.id === null && Boolean(username) !== Boolean(password)) {
        throw new Error(tr("登录名与口令请同时填写（或都留空，表示先占位不开放登录）"))
      }
      if (form.id === null) {
        const created = await createAccount({
          name,
          role_type: form.roleType,
          scope: scope || null,
          ...(phone ? { phone } : {}),
          ...(username ? { username, password } : {}),
        })
        setNotice(
          created.can_login
            ? `已新建管理员账号：${created.name}（登录名 ${created.username}）`
            : `已新建管理员账号：${created.name}，但还没有登录名与口令，暂时无法登录`,
        )
      } else {
        // 只提交改动过的字段：留空即「不改」，而不是清空
        const body: {
          name?: string
          role_type?: string
          scope?: string
          phone?: string
          username?: string
          password?: string
        } = { name, role_type: form.roleType, scope }
        if (phone) body.phone = phone
        if (username) body.username = username
        if (password) body.password = password
        await updateAccount(form.id, body)
        setNotice(`已保存管理员账号：${name}`)
      }
      setForm(null)
      await load()
    } catch (e) {
      setError(msg(e, tr("保存失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const toggle = async (account: AdminAccount) => {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const target: 0 | 1 = account.status === 1 ? 0 : 1
      await setAccountStatus(account.id, target)
      setNotice(
        target === 0 ? `已停用管理员账号：${account.name}` : `已启用管理员账号：${account.name}`,
      )
      setPendingStatus(null)
      await load()
    } catch (e) {
      // 服务端可能以「最后一个系统管理员」为由拒绝：原样透出，不自己编原因
      setError(msg(e, tr("操作失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const currentHint = roles.find((r) => r.role === form?.roleType)?.scope_hint ?? ''

  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="admin-panel-header">
          <span>{tr("管理员账号")}</span>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || roles.length === 0}
            onClick={() =>
              setForm({
                id: null,
                name: '',
                username: '',
                password: '',
                phone: '',
                roleType: roles[0]?.role ?? '',
                scope: '',
              })
            }
          >
            {tr("新建管理员")}
          </button>
        </div>

        {form ? (
          <div className="panel-form" aria-label={tr("管理员表单")}>
            <div className="field-row">
              <label className="field field-inline">
                <span>{tr("姓名")}</span>
                <input
                  className="input"
                  aria-label={tr("管理员姓名")}
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                />
              </label>
              <label className="field field-inline">
                <span>{tr("登录名")}</span>
                <input
                  className="input"
                  aria-label={tr("管理员登录名")}
                  autoComplete="off"
                  placeholder={form.id === null ? tr("字母数字开头，3–64 位") : tr("留空表示不改")}
                  value={form.username}
                  onChange={(e) => setForm({ ...form, username: e.target.value })}
                />
              </label>
              <label className="field field-inline">
                <span>{tr("口令")}</span>
                <input
                  className="input"
                  aria-label={tr("管理员口令")}
                  type="password"
                  autoComplete="new-password"
                  placeholder={form.id === null ? tr("请设置初始口令") : tr("留空表示不改")}
                  value={form.password}
                  onChange={(e) => setForm({ ...form, password: e.target.value })}
                />
              </label>
              <label className="field field-inline">
                <span>{tr("手机号")}</span>
                <input
                  className="input"
                  aria-label={tr("管理员手机号")}
                  placeholder={form.id === null ? tr("选填，用于关联业务用户") : tr("留空表示不改")}
                  value={form.phone}
                  onChange={(e) => setForm({ ...form, phone: e.target.value })}
                />
              </label>
              <label className="field field-inline">
                <span>{tr("角色")}</span>
                <select
                  className="input"
                  aria-label={tr("管理员角色")}
                  value={form.roleType}
                  onChange={(e) => setForm({ ...form, roleType: e.target.value })}
                >
                  {roles.map((role) => (
                    <option key={role.role} value={role.role}>
                      {role.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field field-inline">
                <span>{tr("权限范围")}</span>
                <input
                  className="input"
                  aria-label={tr("权限范围")}
                  placeholder={currentHint}
                  value={form.scope}
                  onChange={(e) => setForm({ ...form, scope: e.target.value })}
                />
              </label>
            </div>
            <div className="form-actions">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void submit()}
              >
                {form.id === null ? tr("创建") : tr("保存修改")}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={busy}
                onClick={() => setForm(null)}
              >
                {tr("取消")}
              </button>
            </div>
            <div className="panel-note">
              {currentHint ? `「${roles.find((r) => r.role === form.roleType)?.label}」的范围：${currentHint}。` : ''}
              {form.id === currentAdminId
                ? tr("这是你自己的账号：改角色或停用会立即影响你当前的会话权限。")
                : ''}
            </div>
          </div>
        ) : null}

        {error ? (
          <div className="alert alert-error alert-action" role="alert">
            <span>{error}</span>
            <button type="button" className="btn btn-ghost" onClick={() => void load()}>
              {tr("重试")}
            </button>
          </div>
        ) : null}
        {notice ? <div className="alert">{notice}</div> : null}

        {pendingStatus ? (
          <div className="panel-form" aria-label={tr("管理员启停确认")}>
            <div className="alert alert-error">
              {pendingStatus.status === 1
                ? `停用后 ${pendingStatus.name} 立即无法登录管理控制台，其管理员身份与导航一并失效。权限数据不改动，重新启用后原样恢复。`
                : `启用后 ${pendingStatus.name} 恢复以「${pendingStatus.role_name}」身份登录管理控制台。`}
            </div>
            <div className="form-actions">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void toggle(pendingStatus)}
              >
                {tr("确认")}{pendingStatus.status === 1 ? tr("停用") : tr("启用")}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={busy}
                onClick={() => setPendingStatus(null)}
              >
                {tr("取消")}
              </button>
            </div>
          </div>
        ) : null}

        <table className="admin-table" aria-label={tr("管理员账号列表")}>
          <thead>
            <tr>
              <th>{tr("姓名 / 登录名")}</th>
              <th>{tr("手机号")}</th>
              <th>{tr("角色")}</th>
              <th>{tr("权限范围")}</th>
              <th>{tr("状态")}</th>
              <th>{tr("操作")}</th>
            </tr>
          </thead>
          <tbody>
            {items === null ? (
              <tr>
                <td colSpan={6}>
                  <div className="empty-state">
                    {error ? tr("管理员账号未加载，请查看上方提示后重试") : tr("正在加载…")}
                  </div>
                </td>
              </tr>
            ) : items.length === 0 ? (
              <tr>
                <td colSpan={6}>
                  <div className="empty-state">{tr("还没有管理员账号")}</div>
                </td>
              </tr>
            ) : (
              items.map((account) => (
                <tr key={account.id}>
                  <td>
                    {account.name}
                    <div className="cell-sub">
                      {account.can_login
                        ? account.username
                        : tr("未开通登录（无登录名/口令）")}
                    </div>
                    {account.id === currentAdminId ? (
                      <div className="cell-sub">{tr("这是你")}</div>
                    ) : null}
                  </td>
                  <td>{account.phone_masked ?? '—'}</td>
                  <td>{account.role_name}</td>
                  <td className="trunc-cell">{account.scope ?? '—'}</td>
                  <td>
                    <span className={`status-tag ${account.status === 1 ? 'ok' : 'err'}`}>
                      {account.status === 1 ? tr("启用中") : tr("已停用")}
                    </span>
                  </td>
                  <td>
                    <div className="row-actions">
                      <button
                        type="button"
                        className="btn btn-ghost"
                        aria-label={`编辑管理员${account.name}`}
                        disabled={busy}
                        onClick={() =>
                          setForm({
                            id: account.id,
                            name: account.name,
                            username: account.username ?? '',
                            // 口令读不回来：留空即「不改」
                            password: '',
                            // 原号不出接口：编辑时手机号留空即「不改号」
                            phone: '',
                            roleType: account.role_type,
                            scope: account.scope ?? '',
                          })
                        }
                      >
                        {tr("编辑")}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        aria-label={`${account.status === 1 ? tr("停用") : tr("启用")}管理员${account.name}`}
                        disabled={busy}
                        onClick={() => setPendingStatus(account)}
                      >
                        {account.status === 1 ? tr("停用") : tr("启用")}
                      </button>
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
        <div className="panel-note">
          {tr("登录用「登录名 + 口令」，口令只保存哈希、永不可读回；忘记口令就在编辑里重设。\n          手机号一律以打码形式展示，要换号码就在编辑里重新录入。")}
        </div>
      </section>
    </div>
  )
}
