/**
 * 业务记忆页（「数据管理」组）：三个页签。
 *
 *  - 全局记忆：多数用户共同认可后自动生效；管理员可新建/修订/启用/归档。
 *    管理员任何写操作都会锁定该行（admin_locked=1），汇总任务不再自动改写。
 *  - 用户记忆：只读查看，可清理（必须填原因）。
 *  - 整理记录：运行状态与统计，「立即整理」与定时任务共用租约，忙时 409。
 *
 * 所有正文按纯文本渲染；这一页不提供任何 SQL、密钥或权限入口。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  activateMemoryGlobal,
  archiveMemoryGlobal,
  archiveMemoryUser,
  createMemoryGlobal,
  fetchDomains,
  fetchMemoryGlobals,
  fetchMemoryRuns,
  fetchMemoryUsers,
  triggerMemoryConsolidate,
  updateMemoryGlobal,
  type DomainItem,
  type MemoryGlobalItem,
  type MemoryGlobalPage,
  type MemoryRunItem,
  type MemoryUserItem,
  type MemoryUserPage,
} from '../api/admin'
import { tr } from '../i18n';

type Tab = 'globals' | 'users' | 'runs'

const TABS: Array<{ key: Tab; label: string }> = [
  { key: 'globals', label: tr("全局记忆") },
  { key: 'users', label: tr("用户记忆") },
  { key: 'runs', label: tr("整理记录") },
]

const FALLBACK_STATUSES = [
  { value: 'active', label: tr("已生效") },
  { value: 'candidate', label: tr("候选") },
  { value: 'archived', label: tr("已归档") },
]

const FALLBACK_CATEGORIES = [
  { value: 'definition', label: tr("口径定义"), consolidatable: true },
  { value: 'metric', label: tr("指标含义"), consolidatable: true },
  { value: 'filter', label: tr("筛选规则"), consolidatable: true },
  { value: 'terminology', label: tr("业务术语"), consolidatable: true },
  { value: 'dimension', label: tr("维度理解"), consolidatable: true },
  { value: 'layout', label: tr("报告版式"), consolidatable: false },
  { value: 'style', label: tr("表达风格"), consolidatable: false },
]

type GlobalForm = {
  domain_id: number
  title: string
  content: string
  category: string
  status: string
}

function msg(e: unknown, fallback: string): string {
  return e instanceof Error && e.message ? e.message : fallback
}

function time(value: string | null | undefined): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

/** 运行统计只显示计数，不显示任何记忆正文。 */
export function statsText(stats: Record<string, unknown>): string {
  const distill = (stats.distill ?? {}) as Record<string, unknown>
  const consolidate = (stats.consolidate ?? {}) as Record<string, unknown>
  const parts: string[] = []
  if (Number(distill.users ?? 0) > 0) parts.push(`提炼 ${distill.users} 个用户`)
  if (Number(distill.created ?? 0) > 0) parts.push(`新增 ${distill.created} 条`)
  if (Number(distill.updated ?? 0) > 0) parts.push(`更新 ${distill.updated} 条`)
  if (Number(consolidate.domains ?? 0) > 0) parts.push(`汇总 ${consolidate.domains} 个数据域`)
  if (Number(consolidate.global_created ?? 0) > 0) {
    parts.push(`新增全局 ${consolidate.global_created} 条`)
  }
  if (stats.partial_reason === 'budget') parts.push(tr("预算用尽，未全部完成"))
  return parts.length ? parts.join('，') : tr("无待整理内容")
}

const EMPTY_FORM: GlobalForm = {
  domain_id: 0,
  title: '',
  content: '',
  category: 'definition',
  status: 'active',
}

export default function MemoryPage() {
  const [tab, setTab] = useState<Tab>('globals')
  const [domains, setDomains] = useState<DomainItem[]>([])
  const [domainId, setDomainId] = useState<number | null>(null)
  const [status, setStatus] = useState('')
  const [keyword, setKeyword] = useState('')
  const [userId, setUserId] = useState('')

  const [globals, setGlobals] = useState<MemoryGlobalPage | null>(null)
  const [users, setUsers] = useState<MemoryUserPage | null>(null)
  const [runs, setRuns] = useState<MemoryRunItem[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const [editing, setEditing] = useState<MemoryGlobalItem | 'new' | null>(null)
  const [form, setForm] = useState<GlobalForm>(EMPTY_FORM)
  const [archiving, setArchiving] = useState<MemoryGlobalItem | null>(null)
  const [archiveReason, setArchiveReason] = useState('')
  const [archivingUser, setArchivingUser] = useState<MemoryUserItem | null>(null)
  const [userReason, setUserReason] = useState('')

  useEffect(() => {
    fetchDomains()
      .then((data) => setDomains(data.items))
      .catch(() => setDomains([]))
  }, [])

  const load = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      if (tab === 'globals') {
        setGlobals(
          await fetchMemoryGlobals({
            domain_id: domainId,
            status: status || null,
            keyword: keyword || null,
          }),
        )
      } else if (tab === 'users') {
        setUsers(
          await fetchMemoryUsers({
            domain_id: domainId,
            user_id: userId ? Number(userId) : null,
            status: status || null,
            keyword: keyword || null,
          }),
        )
      } else {
        const data = await fetchMemoryRuns()
        setRuns(data.items)
      }
    } catch (e) {
      setError(msg(e, tr("业务记忆加载失败，请稍后重试")))
    } finally {
      setLoading(false)
    }
  }, [tab, domainId, status, keyword, userId])

  useEffect(() => {
    void load()
  }, [load])

  const categories = globals?.categories ?? users?.categories ?? FALLBACK_CATEGORIES
  const statuses = statusOptionsFor(tab, globals, users)

  const openCreate = () => {
    setMessage('')
    setEditing('new')
    setForm({ ...EMPTY_FORM, domain_id: domainId ?? domains[0]?.id ?? 0 })
  }

  const openEdit = (item: MemoryGlobalItem) => {
    setMessage('')
    setEditing(item)
    setForm({
      domain_id: item.domain_id,
      title: item.title,
      content: item.content,
      category: item.category,
      status: item.status,
    })
  }

  const submitGlobal = async () => {
    if (editing === null) return
    const title = form.title.trim()
    const content = form.content.trim()
    if (!title || !content) {
      setError(tr("请填写标题与内容"))
      return
    }
    if (editing === 'new' && form.domain_id <= 0) {
      setError(tr("请选择数据域"))
      return
    }
    setBusy(true)
    setError('')
    try {
      if (editing === 'new') {
        await createMemoryGlobal({
          domain_id: form.domain_id,
          title,
          content,
          category: form.category,
          status: form.status,
        })
        setMessage(tr("已新建全局业务记忆"))
      } else {
        await updateMemoryGlobal(editing.id, { title, content, category: form.category })
        setMessage(tr("已修订全局业务记忆；该条已锁定，系统不再自动覆盖"))
      }
      setEditing(null)
      await load()
    } catch (e) {
      setError(msg(e, tr("保存失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const activate = async (item: MemoryGlobalItem) => {
    setBusy(true)
    setError('')
    try {
      await activateMemoryGlobal(item.id)
      setMessage(tr("已启用该全局业务记忆"))
      await load()
    } catch (e) {
      setError(msg(e, tr("启用失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const confirmArchive = async () => {
    if (!archiving) return
    setBusy(true)
    setError('')
    try {
      await archiveMemoryGlobal(archiving.id, archiveReason.trim())
      setArchiving(null)
      setArchiveReason('')
      setMessage(tr("已归档该全局业务记忆"))
      await load()
    } catch (e) {
      setError(msg(e, tr("归档失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const confirmArchiveUser = async () => {
    if (!archivingUser) return
    const reason = userReason.trim()
    if (!reason) {
      setError(tr("请填写清理原因"))
      return
    }
    setBusy(true)
    setError('')
    try {
      await archiveMemoryUser(archivingUser.id, reason)
      setArchivingUser(null)
      setUserReason('')
      setMessage(tr("已清理该用户业务记忆"))
      await load()
    } catch (e) {
      setError(msg(e, tr("清理失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const runNow = async () => {
    setBusy(true)
    setError('')
    try {
      await triggerMemoryConsolidate()
      setMessage(tr("已开始整理；完成后刷新记录即可看到结果"))
    } catch (e) {
      setError(msg(e, tr("触发整理失败")))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="tab-bar" role="tablist" aria-label={tr("业务记忆视图")}>
          {TABS.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              className="tab-btn"
              aria-selected={tab === item.key}
              onClick={() => {
                setTab(item.key)
                setStatus('')
                setKeyword('')
                setError('')
                setMessage('')
              }}
            >
              {item.label}
            </button>
          ))}
        </div>

        {error ? (
          <div className="alert alert-error" role="alert">{error}</div>
        ) : null}
        {message ? <div className="alert alert-success">{message}</div> : null}

        {tab === 'globals' ? (
          <>
            <div className="table-toolbar">
              <select
                className="input"
                aria-label={tr("数据域")}
                value={domainId ?? ''}
                onChange={(e) => setDomainId(e.target.value ? Number(e.target.value) : null)}
              >
                <option value="">{tr("全部数据域")}</option>
                {domains.map((domain) => (
                  <option key={domain.id} value={domain.id}>{domain.domain_name}</option>
                ))}
              </select>
              <select
                className="input"
                aria-label={tr("状态")}
                value={status}
                onChange={(e) => setStatus(e.target.value)}
              >
                <option value="">{tr("全部状态")}</option>
                {statuses.map((item) => (
                  <option key={item.value} value={item.value}>{item.label}</option>
                ))}
              </select>
              <input
                className="input"
                aria-label={tr("关键词")}
                placeholder={tr("标题 / 正文 / 标识")}
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
              />
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy || editing !== null}
                onClick={openCreate}
              >
                {tr("新建全局记忆")}
              </button>
              <span className="cell-sub">
                {globals ? `共 ${globals.total} 条` : ''}
              </span>
            </div>

            {editing !== null ? (
              <div className="panel-form" aria-label={tr("全局记忆表单")}>
                <div className="field-row">
                  <label className="field field-inline">
                    <span>{tr("数据域")}</span>
                    <select
                      className="input"
                      aria-label={tr("记忆数据域")}
                      disabled={editing !== 'new'}
                      value={form.domain_id}
                      onChange={(e) => setForm({ ...form, domain_id: Number(e.target.value) })}
                    >
                      {domains.map((domain) => (
                        <option key={domain.id} value={domain.id}>{domain.domain_name}</option>
                      ))}
                    </select>
                  </label>
                  <label className="field field-inline">
                    <span>{tr("类别")}</span>
                    <select
                      className="input"
                      aria-label={tr("记忆类别")}
                      value={form.category}
                      onChange={(e) => setForm({ ...form, category: e.target.value })}
                    >
                      {categories.map((category) => (
                        <option key={category.value} value={category.value}>
                          {category.label}
                        </option>
                      ))}
                    </select>
                  </label>
                  {editing === 'new' ? (
                    <label className="field field-inline">
                      <span>{tr("初始状态")}</span>
                      <select
                        className="input"
                        aria-label={tr("初始状态")}
                        value={form.status}
                        onChange={(e) => setForm({ ...form, status: e.target.value })}
                      >
                        <option value="active">{tr("已生效")}</option>
                        <option value="candidate">{tr("候选")}</option>
                      </select>
                    </label>
                  ) : null}
                </div>
                <label className="field">
                  <span>{tr("标题")}</span>
                  <input
                    className="input"
                    aria-label={tr("记忆标题")}
                    value={form.title}
                    maxLength={100}
                    onChange={(e) => setForm({ ...form, title: e.target.value })}
                  />
                </label>
                <label className="field">
                  <span>{tr("内容")}</span>
                  <textarea
                    className="input"
                    aria-label={tr("记忆内容")}
                    rows={4}
                    maxLength={2000}
                    value={form.content}
                    onChange={(e) => setForm({ ...form, content: e.target.value })}
                  />
                </label>
                <div className="panel-note">
                  {editing === 'new'
                    ? tr("管理员新建的全局记忆立即锁定，系统汇总不会自动改写。")
                    : tr("管理员修订后系统不再自动覆盖；关联用户会在下一轮重新比对。")}
                </div>
                <div className="form-actions">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={busy}
                    onClick={() => void submitGlobal()}
                  >
                    {editing === 'new' ? tr("新建") : tr("保存")}
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    disabled={busy}
                    onClick={() => setEditing(null)}
                  >
                    {tr("取消")}
                  </button>
                </div>
              </div>
            ) : null}

            {archiving ? (
              <div className="panel-form" aria-label={tr("归档全局记忆")}>
                <div className="panel-note">
                  {tr("归档「")}{archiving.title}{tr("」后该条不再注入；关联用户的关系会回到个人记忆。")}
                </div>
                <label className="field">
                  <span>{tr("归档说明（可选）")}</span>
                  <input
                    className="input"
                    aria-label={tr("归档说明")}
                    value={archiveReason}
                    maxLength={200}
                    onChange={(e) => setArchiveReason(e.target.value)}
                  />
                </label>
                <div className="form-actions">
                  <button
                    type="button"
                    className="btn btn-danger"
                    disabled={busy}
                    onClick={() => void confirmArchive()}
                  >
                    {tr("确认归档")}
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    disabled={busy}
                    onClick={() => setArchiving(null)}
                  >
                    {tr("取消")}
                  </button>
                </div>
              </div>
            ) : null}

            {loading ? (
              <div className="empty-state">{tr("加载中…")}</div>
            ) : (
              <table className="admin-table" aria-label={tr("全局业务记忆")}>
                <thead>
                  <tr>
                    <th>{tr("标题")}</th>
                    <th>{tr("数据域")}</th>
                    <th>{tr("类别")}</th>
                    <th>{tr("状态")}</th>
                    <th>{tr("支持人数")}</th>
                    <th>{tr("来源")}</th>
                    <th>{tr("更新时间")}</th>
                    <th>{tr("操作")}</th>
                  </tr>
                </thead>
                <tbody>
                  {(globals?.items ?? []).map((item) => (
                    <tr key={item.id}>
                      <td>
                        <div>{item.title}</div>
                        <div className="cell-sub">{item.memory_key}</div>
                      </td>
                      <td>{item.domain_name ?? item.domain_id}</td>
                      <td>{item.category_label}</td>
                      <td>
                        <span className={item.status === 'active' ? 'status-tag ok' : 'status-tag'}>
                          {item.status_label}
                        </span>
                        {item.admin_locked ? (
                          <div className="cell-sub">{tr("管理员锁定")}</div>
                        ) : null}
                      </td>
                      <td>{item.supporting_user_count}</td>
                      <td>{item.source_label}</td>
                      <td>{time(item.updated_at)}</td>
                      <td>
                        <div className="row-actions">
                          <button
                            type="button"
                            className="btn btn-ghost"
                            disabled={busy}
                            onClick={() => openEdit(item)}
                          >
                            {tr("编辑")}
                          </button>
                          {item.status !== 'active' ? (
                            <button
                              type="button"
                              className="btn btn-primary"
                              disabled={busy}
                              onClick={() => void activate(item)}
                            >
                              {tr("启用")}
                            </button>
                          ) : null}
                          {item.status !== 'archived' ? (
                            <button
                              type="button"
                              className="btn btn-ghost"
                              disabled={busy}
                              onClick={() => {
                                setArchiving(item)
                                setArchiveReason('')
                              }}
                            >
                              {tr("归档")}
                            </button>
                          ) : null}
                        </div>
                      </td>
                    </tr>
                  ))}
                  {(globals?.items ?? []).length === 0 ? (
                    <tr><td colSpan={8}>{tr("没有符合条件的数据。")}</td></tr>
                  ) : null}
                </tbody>
              </table>
            )}
          </>
        ) : null}

        {tab === 'users' ? (
          <>
            <div className="table-toolbar">
              <select
                className="input"
                aria-label={tr("数据域")}
                value={domainId ?? ''}
                onChange={(e) => setDomainId(e.target.value ? Number(e.target.value) : null)}
              >
                <option value="">{tr("全部数据域")}</option>
                {domains.map((domain) => (
                  <option key={domain.id} value={domain.id}>{domain.domain_name}</option>
                ))}
              </select>
              <input
                className="input"
                aria-label={tr("用户编号")}
                placeholder={tr("用户编号")}
                value={userId}
                onChange={(e) => setUserId(e.target.value.replace(/\D/g, ''))}
              />
              <select
                className="input"
                aria-label={tr("状态")}
                value={status}
                onChange={(e) => setStatus(e.target.value)}
              >
                <option value="">{tr("全部状态")}</option>
                {statuses.map((item) => (
                  <option key={item.value} value={item.value}>{item.label}</option>
                ))}
              </select>
              <input
                className="input"
                aria-label={tr("关键词")}
                placeholder={tr("标题 / 正文 / 标识")}
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
              />
              <span className="cell-sub">{users ? `共 ${users.total} 条` : ''}</span>
            </div>

            {archivingUser ? (
              <div className="panel-form" aria-label={tr("清理用户记忆")}>
                <div className="panel-note">
                  {tr("清理「")}{archivingUser.title}{tr("」后该用户不会再看到它，提炼任务也不会重建。")}
                </div>
                <label className="field">
                  <span>{tr("清理原因")}</span>
                  <input
                    className="input"
                    aria-label={tr("清理原因")}
                    value={userReason}
                    maxLength={200}
                    onChange={(e) => setUserReason(e.target.value)}
                  />
                </label>
                <div className="form-actions">
                  <button
                    type="button"
                    className="btn btn-danger"
                    disabled={busy}
                    onClick={() => void confirmArchiveUser()}
                  >
                    {tr("确认清理")}
                  </button>
                  <button
                    type="button"
                    className="btn btn-ghost"
                    disabled={busy}
                    onClick={() => setArchivingUser(null)}
                  >
                    {tr("取消")}
                  </button>
                </div>
              </div>
            ) : null}

            {loading ? (
              <div className="empty-state">{tr("加载中…")}</div>
            ) : (
              <table className="admin-table" aria-label={tr("用户业务记忆")}>
                <thead>
                  <tr>
                    <th>{tr("用户")}</th>
                    <th>{tr("数据域")}</th>
                    <th>{tr("类别")}</th>
                    <th>{tr("标题 / 内容")}</th>
                    <th>{tr("状态")}</th>
                    <th>{tr("更新时间")}</th>
                    <th>{tr("操作")}</th>
                  </tr>
                </thead>
                <tbody>
                  {(users?.items ?? []).map((item) => (
                    <tr key={item.id}>
                      <td>{item.user_name ?? item.user_id}</td>
                      <td>{item.domain_name ?? item.domain_id}</td>
                      <td>{item.category_label}</td>
                      <td>
                        <div>{item.title}</div>
                        <div className="cell-sub">{item.content}</div>
                      </td>
                      <td>{item.status_label}</td>
                      <td>{time(item.updated_at)}</td>
                      <td>
                        {item.status === 'active' ? (
                          <button
                            type="button"
                            className="btn btn-ghost"
                            disabled={busy}
                            onClick={() => {
                              setArchivingUser(item)
                              setUserReason('')
                            }}
                          >
                            {tr("清理")}
                          </button>
                        ) : null}
                      </td>
                    </tr>
                  ))}
                  {(users?.items ?? []).length === 0 ? (
                    <tr><td colSpan={7}>{tr("没有符合条件的数据。")}</td></tr>
                  ) : null}
                </tbody>
              </table>
            )}
          </>
        ) : null}

        {tab === 'runs' ? (
          <>
            <div className="table-toolbar">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void runNow()}
              >
                {tr("立即整理")}
              </button>
              <span className="cell-sub">{tr("与定时任务共用执行锁；已有任务在运行时会提示稍后再试。")}</span>
            </div>
            {loading ? (
              <div className="empty-state">{tr("加载中…")}</div>
            ) : (
              <table className="admin-table" aria-label={tr("整理记录")}>
                <thead>
                  <tr>
                    <th>{tr("编号")}</th>
                    <th>{tr("触发")}</th>
                    <th>{tr("状态")}</th>
                    <th>{tr("统计")}</th>
                    <th>{tr("开始")}</th>
                    <th>{tr("结束")}</th>
                    <th>{tr("错误")}</th>
                  </tr>
                </thead>
                <tbody>
                  {runs.map((item) => (
                    <tr key={item.id}>
                      <td>{item.id}</td>
                      <td>{item.run_type_label}</td>
                      <td>{item.status_label}</td>
                      <td className="detail-cell">{statsText(item.stats)}</td>
                      <td>{time(item.started_at)}</td>
                      <td>{time(item.finished_at)}</td>
                      <td className="detail-cell">{item.error_message ?? '—'}</td>
                    </tr>
                  ))}
                  {runs.length === 0 ? (
                    <tr><td colSpan={7}>{tr("还没有整理记录。")}</td></tr>
                  ) : null}
                </tbody>
              </table>
            )}
          </>
        ) : null}
      </section>
    </div>
  )
}

function statusOptionsFor(
  tab: Tab,
  globals: MemoryGlobalPage | null,
  users: MemoryUserPage | null,
): Array<{ value: string; label: string }> {
  if (tab === 'globals') {
    return globals?.statuses.length ? globals.statuses : FALLBACK_STATUSES
  }
  if (users?.statuses.length) return users.statuses
  return [
    { value: 'active', label: tr("生效中") },
    { value: 'archived', label: tr("已归档") },
  ]
}
