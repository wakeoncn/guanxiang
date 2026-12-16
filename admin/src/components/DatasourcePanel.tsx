/**
 * 数据源面板（G3-2d）：注册/编辑 → 连通测试 → 设为查询源 → 启停。
 *
 * 规矩：
 *  1. **密码只写**：页面可以填写，服务端 AES-GCM 加密后落库；回显只有
 *     「已加密保存 / 环境变量已配置 / 未配置」三态，绝不回显值。
 *  2. **平台只有一个查询源**（`is_default = 1`）：问数、上传、权限预览都连它。
 *  3. **连不上是结果，不是报错**：`ok:false` + 中文原因显示在那一行上。
 *  4. **从未检测 ≠ 检测失败**：三态由服务端判定（`check_state`）。
 *  5. **停用 / 换源要确认**：两者都会改变别人正在用的数据入口。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  createDatasource,
  fetchDatasources,
  fetchDomains,
  setDatasourceStatus,
  setDefaultDatasource,
  testDatasource,
  updateDatasource,
  type DatasourceDriver,
  type DatasourceInput,
  type DatasourceItem,
  type DomainItem,
} from '../api/admin'
import { tr } from '../i18n';

const CHECK_LABELS: Record<string, { text: string; cls: string }> = {
  never: { text: tr("未检测"), cls: '' },
  ok: { text: tr("连接正常"), cls: 'ok' },
  failed: { text: tr("连接失败"), cls: 'err' },
}

const DRIVER_META: Record<
  DatasourceDriver,
  { label: string; defaultPort: number | null; dbLabel: string; needsHost: boolean }
> = {
  mysql: { label: 'MySQL / MariaDB', defaultPort: 3306, dbLabel: tr("库名"), needsHost: true },
  postgresql: { label: 'PostgreSQL', defaultPort: 5432, dbLabel: tr("库名"), needsHost: true },
  oracle: { label: 'Oracle', defaultPort: 1521, dbLabel: tr("服务名 / SID"), needsHost: true },
  sqlserver: { label: 'SQL Server', defaultPort: 1433, dbLabel: tr("库名"), needsHost: true },
  sqlite: { label: tr("SQLite（本地只读文件）"), defaultPort: null, dbLabel: tr("数据库文件"), needsHost: false },
}

const DRIVERS: DatasourceDriver[] = ['mysql', 'postgresql', 'oracle', 'sqlserver', 'sqlite']

function checkOf(item: DatasourceItem) {
  return CHECK_LABELS[item.check_state] ?? { text: item.check_state, cls: '' }
}

function time(value: string | null): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

type FormState = {
  code: string
  name: string
  driver: DatasourceDriver
  host: string
  port: string
  db_user: string
  db_name: string
  charset: string
  schema: string
  sslmode: string
  oracle_mode: string
  instance: string
  password: string
  clear_password: boolean
  domain_id: string
  remark: string
  read_only: boolean
}

const EMPTY_FORM: FormState = {
  code: '',
  name: '',
  driver: 'mysql',
  host: '',
  port: '3306',
  db_user: '',
  db_name: '',
  charset: '',
  schema: 'public',
  sslmode: 'prefer',
  oracle_mode: 'service_name',
  instance: '',
  password: '',
  clear_password: false,
  domain_id: '',
  remark: '',
  read_only: true,
}

function formFrom(item: DatasourceItem): FormState {
  return {
    code: item.code,
    name: item.name,
    driver: item.driver,
    host: item.host,
    port: String(item.port || DRIVER_META[item.driver]?.defaultPort || 3306),
    db_user: item.db_user,
    db_name: item.db_name,
    charset: item.charset || '',
    schema: item.params?.schema || 'public',
    sslmode: item.params?.sslmode || 'prefer',
    oracle_mode: item.params?.mode || 'service_name',
    instance: item.params?.instance || '',
    password: '',
    clear_password: false,
    domain_id: item.domain_id ? String(item.domain_id) : '',
    remark: item.remark || '',
    read_only: item.read_only === 1,
  }
}

function paramsOf(form: FormState): Record<string, string> {
  if (form.driver === 'postgresql') {
    return { schema: form.schema.trim() || 'public', sslmode: form.sslmode || 'prefer' }
  }
  if (form.driver === 'oracle') {
    return { mode: form.oracle_mode || 'service_name' }
  }
  if (form.driver === 'sqlserver') {
    return form.instance.trim() ? { instance: form.instance.trim() } : {}
  }
  return {}
}

/** 表单里的文本字段（`read_only` / `clear_password` 是勾选框，单独处理） */
type TextField = Exclude<keyof FormState, 'read_only' | 'clear_password'>

export default function DatasourcePanel() {
  // null = 尚未取到（含加载失败）：与「取到了但没有数据源」严格区分
  const [items, setItems] = useState<DatasourceItem[] | null>(null)
  const [domains, setDomains] = useState<DomainItem[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [open, setOpen] = useState(false)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [form, setForm] = useState<FormState>(EMPTY_FORM)
  /** 正在测试的那一行（只锁那一行的按钮，不锁整页） */
  const [testing, setTesting] = useState<number | null>(null)
  /** 每行最近一次测试结论：结论要落在被测的那一行上 */
  const [checks, setChecks] = useState<Record<number, string>>({})
  const [confirming, setConfirming] = useState<DatasourceItem | null>(null)
  /** 待确认的「设为查询源」（换源影响全平台，不点两下不生效） */
  const [promoting, setPromoting] = useState<DatasourceItem | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const list = await fetchDatasources()
      setItems(list.items)
      setError('')
      try {
        setDomains((await fetchDomains()).items)
      } catch {
        setDomains([])
      }
    } catch (e) {
      setItems(null)
      setError(e instanceof Error && e.message ? e.message : tr("加载数据源失败，请稍后重试"))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const field = (key: TextField) => ({
    value: form[key],
    onChange: (e: { target: { value: string } }) =>
      setForm((prev) => ({ ...prev, [key]: e.target.value })),
  })

  const changeDriver = (driver: DatasourceDriver) => {
    setForm((prev) => ({
      ...prev,
      driver,
      port: DRIVER_META[driver].defaultPort ? String(DRIVER_META[driver].defaultPort) : prev.port,
    }))
  }

  const startCreate = () => {
    setEditingId(null)
    setForm(EMPTY_FORM)
    setOpen(true)
    setMessage('')
    setError('')
  }

  const startEdit = (item: DatasourceItem) => {
    setEditingId(item.id)
    setForm(formFrom(item))
    setOpen(true)
    setMessage('')
    setError('')
  }

  const closeForm = () => {
    setOpen(false)
    setEditingId(null)
    setForm(EMPTY_FORM)
  }

  const submit = async () => {
    setBusy(true)
    setError('')
    setMessage('')
    const sqlite = form.driver === 'sqlite'
    const params = paramsOf(form)
    const payload = {
      code: form.code.trim(),
      name: form.name.trim(),
      driver: form.driver,
      host: sqlite ? null : form.host.trim(),
      port: sqlite ? 3306 : form.port.trim() ? Number(form.port) : null,
      db_user: sqlite ? null : form.db_user.trim(),
      db_name: form.db_name.trim(),
      charset: sqlite || form.driver !== 'mysql' ? null : form.charset.trim() || null,
      params: Object.keys(params).length ? params : null,
      domain_id: form.domain_id ? Number(form.domain_id) : null,
      read_only: form.read_only ? 1 : 0,
      remark: form.remark.trim() || null,
    }
    try {
      if (editingId === null) {
        const item = await createDatasource({
          ...payload,
          ...(form.password ? { password: form.password } : {}),
        })
        setMessage(
          sqlite
            ? `已注册本地 SQLite 数据源 ${item.code}（文件 ${item.db_name}）。` +
                tr("该源只读、无需密码；建议做一次连通测试确认文件可打开。")
            : form.password
              ? `已注册数据源 ${item.code}，密码已加密保存。建议做一次连通测试。`
              : `已注册数据源 ${item.code}。密码未在页面填写：可在服务端环境变量` +
                ` ${item.secret_ref} 中配置，或稍后编辑该数据源填写密码。`,
        )
      } else {
        const update: Partial<DatasourceInput> = {
          name: payload.name,
          host: payload.host,
          port: payload.port,
          db_user: payload.db_user,
          db_name: payload.db_name,
          charset: payload.charset,
          params: payload.params,
          domain_id: payload.domain_id,
          read_only: payload.read_only,
          remark: payload.remark,
        }
        if (form.clear_password) update.password = ''
        else if (form.password) update.password = form.password
        const item = await updateDatasource(editingId, update)
        setMessage(
          form.clear_password
            ? `已清除 ${item.code} 的界面密码；后续将使用环境变量 ${item.secret_ref}。`
            : form.password
              ? `已更新数据源 ${item.code}，密码已重新加密保存。`
              : `已更新数据源 ${item.code}。`,
        )
      }
      closeForm()
      await load()
    } catch (e) {
      setError(
        e instanceof Error && e.message
          ? e.message
          : editingId === null
            ? tr("注册数据源失败，请稍后重试")
            : tr("更新数据源失败，请稍后重试"),
      )
    } finally {
      setBusy(false)
    }
  }

  const doTest = async (item: DatasourceItem) => {
    setTesting(item.id)
    setError('')
    setMessage('')
    try {
      const result = await testDatasource(item.id)
      setChecks((prev) => ({ ...prev, [item.id]: result.message }))
      await load()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("连通测试失败，请稍后重试"))
    } finally {
      setTesting(null)
    }
  }

  const submitDefault = async () => {
    if (!promoting) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const item = await setDefaultDatasource(promoting.id)
      setMessage(
        `已将 ${item.code}（库 ${item.db_name}）设为平台查询源：` +
          tr("问数、上传、权限预览此后都连它。"),
      )
      setPromoting(null)
      await load()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("设为查询源失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const submitStatus = async () => {
    if (!confirming) return
    const target: 0 | 1 = confirming.status === 1 ? 0 : 1
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const item = await setDatasourceStatus(confirming.id, target)
      setMessage(
        target === 0
          ? `已停用数据源 ${item.code}：提取任务与上传不再使用它，已登记的语义层不受影响。`
          : `已启用数据源 ${item.code}。`,
      )
      setConfirming(null)
      await load()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("修改数据源状态失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const rows = items ?? []
  const querySource = rows.find((item) => item.is_default === 1) ?? null
  const needsQuerySource = items !== null && querySource === null
  const isSqlite = form.driver === 'sqlite'
  const meta = DRIVER_META[form.driver]
  const editingItem = editingId === null ? null : rows.find((row) => row.id === editingId) ?? null

  const passwordText = (item: DatasourceItem) => {
    if (item.driver === 'sqlite') return tr("无需密码")
    if (item.password_configured === 'encrypted') return tr("已加密保存")
    if (item.password_configured === 'env') return tr("环境变量已配置")
    if (item.password_configured === 'none') return tr("未配置")
    // 兼容旧服务端：只回 configured / not_configured
    return item.secret_configured === 'configured' ? tr("已配置") : tr("未配置")
  }

  return (
    <section className="admin-panel">
      <div className="admin-panel-header">
        <span>{tr("数据源（")}{items === null ? '—' : rows.length}）</span>
        <button type="button" className="btn btn-primary" onClick={startCreate}>
          {tr("注册数据源")}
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

      {needsQuerySource ? (
        <div className="alert" role="status">
          <span>
            {tr("还没有设置查询源：问数、上传、权限预览都会提示「请先设置查询数据源」。\n            在下面任一数据源上点「设为查询源」即可。")}
          </span>
        </div>
      ) : null}

      {promoting ? (
        <div className="panel-form" aria-label={tr("设为查询源确认")}>
          <div className="alert">
            {tr("换查询源会把整平台的取数入口切到")} {promoting.name}（{promoting.code}，
            {promoting.driver === 'sqlite' ? tr("文件") : tr("库")} {promoting.db_name}）
            {querySource ? `，原查询源 ${querySource.code} 将不再被查询使用` : ''}{tr("。\n            已登记的表与列元数据不会跟着变——若新库的表结构与语义层不一致，\n            问数会查不到数据。")}
          </div>
          <div className="form-actions">
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void submitDefault()}>
              {tr("确认切换")}
            </button>
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => setPromoting(null)}>
              {tr("取消")}
            </button>
          </div>
        </div>
      ) : null}

      {confirming ? (
        <div className="panel-form" aria-label={tr("数据源启停确认")}>
          <div className="alert alert-error">
            {confirming.status === 1
              ? `停用后 ${confirming.name}（${confirming.code}）不再可用于提取任务与上传；` +
                tr("已登记的语义层与历史提案不受影响，重新启用后原样可用。")
              : `启用后 ${confirming.name}（${confirming.code}）恢复可用。`}
          </div>
          <div className="form-actions">
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void submitStatus()}>
              {tr("确认")}{confirming.status === 1 ? tr("停用") : tr("启用")}
            </button>
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={() => setConfirming(null)}>
              {tr("取消")}
            </button>
          </div>
        </div>
      ) : null}

      {open ? (
        <div className="panel-form">
          <div className="panel-note">
            {isSqlite
              ? tr("SQLite 只需要一个数据库文件路径：文件以只读方式打开，无需密码，也不能用于上传落库。")
              : '密码可在此填写，服务端用主密钥加密后落库；留空则继续使用环境变量 DS_<编码>_PASSWORD。'}
          </div>
          <div className="field-row">
            <label className="field field-inline">
              <span>{tr("类型")}</span>
              <select
                className="input"
                aria-label={tr("数据源类型")}
                value={form.driver}
                disabled={editingId !== null}
                onChange={(e) => changeDriver(e.target.value as DatasourceDriver)}
              >
                {DRIVERS.map((driver) => (
                  <option key={driver} value={driver}>
                    {DRIVER_META[driver].label}
                  </option>
                ))}
              </select>
            </label>
            <label className="field field-inline">
              <span>{tr("编码")}</span>
              <input
                className="input"
                aria-label={tr("数据源编码")}
                placeholder={tr("如 SALES")}
                disabled={editingId !== null}
                {...field('code')}
              />
            </label>
            <label className="field field-inline">
              <span>{tr("名称")}</span>
              <input className="input" aria-label={tr("数据源名称")} {...field('name')} />
            </label>
            {isSqlite ? (
              <label className="field field-inline">
                <span>{tr("数据库文件")}</span>
                <input
                  className="input"
                  aria-label={tr("数据库文件路径")}
                  placeholder="/path/to/data.sqlite"
                  {...field('db_name')}
                />
              </label>
            ) : (
              <>
                <label className="field field-inline">
                  <span>{tr("主机")}</span>
                  <input className="input" aria-label={tr("主机")} {...field('host')} />
                </label>
                <label className="field field-inline">
                  <span>{tr("端口")}</span>
                  <input
                    className="input"
                    aria-label={tr("端口")}
                    inputMode="numeric"
                    {...field('port')}
                  />
                </label>
              </>
            )}
          </div>
          <div className="field-row">
            {isSqlite ? null : (
              <>
                <label className="field field-inline">
                  <span>{tr("账号")}</span>
                  <input className="input" aria-label={tr("数据库账号")} {...field('db_user')} />
                </label>
                <label className="field field-inline">
                  <span>{meta.dbLabel}</span>
                  <input className="input" aria-label={meta.dbLabel} {...field('db_name')} />
                </label>
                {form.driver === 'mysql' ? (
                  <label className="field field-inline">
                    <span>{tr("字符集")}</span>
                    <input
                      className="input"
                      aria-label={tr("字符集")}
                      placeholder={tr("默认 utf8mb4")}
                      {...field('charset')}
                    />
                  </label>
                ) : null}
                <label className="field field-inline">
                  <span>{tr("数据源密码")}</span>
                  <input
                    className="input"
                    type="password"
                    autoComplete="new-password"
                    aria-label={tr("数据源密码")}
                    placeholder={editingId === null ? tr("可留空，改用环境变量密码") : tr("留空表示不修改")}
                    {...field('password')}
                  />
                </label>
                {form.driver === 'postgresql' ? (
                  <>
                    <label className="field field-inline">
                      <span>{tr("模式（schema）")}</span>
                      <input className="input" aria-label={tr("模式（schema）")} {...field('schema')} />
                    </label>
                    <label className="field field-inline">
                      <span>{tr("SSL 模式")}</span>
                      <select className="input" aria-label={tr("SSL 模式")} {...field('sslmode')}>
                        {['disable', 'allow', 'prefer', 'require', 'verify-ca', 'verify-full'].map(
                          (mode) => (
                            <option key={mode} value={mode}>
                              {mode}
                            </option>
                          ),
                        )}
                      </select>
                    </label>
                  </>
                ) : null}
                {form.driver === 'oracle' ? (
                  <label className="field field-inline">
                    <span>{tr("连接方式")}</span>
                    <select className="input" aria-label={tr("连接方式")} {...field('oracle_mode')}>
                      <option value="service_name">{tr("服务名（service_name）")}</option>
                      <option value="sid">SID</option>
                    </select>
                  </label>
                ) : null}
                {form.driver === 'sqlserver' ? (
                  <label className="field field-inline">
                    <span>{tr("实例名")}</span>
                    <input
                      className="input"
                      aria-label={tr("实例名")}
                      placeholder={tr("可选，如 MSSQLSERVER")}
                      {...field('instance')}
                    />
                  </label>
                ) : null}
              </>
            )}
            <label className="field field-inline">
              <span>{tr("归属数据域")}</span>
              <select className="input" aria-label={tr("归属数据域")} {...field('domain_id')}>
                <option value="">{tr("不指定")}</option>
                {domains.map((d) => (
                  <option key={d.id} value={String(d.id)}>
                    {d.domain_name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="field-row">
            <label className="field field-inline">
              <input
                type="checkbox"
                aria-label={tr("只读数据源")}
                checked={form.read_only}
                onChange={(e) => setForm((prev) => ({ ...prev, read_only: e.target.checked }))}
              />
              <span>{tr("只读（禁止在该源上执行建表/上传）")}</span>
            </label>
            {editingItem?.password_configured === 'encrypted' ? (
              <label className="field field-inline">
                <input
                  type="checkbox"
                  aria-label={tr("清除已保存密码")}
                  checked={form.clear_password}
                  onChange={(e) =>
                    setForm((prev) => ({ ...prev, clear_password: e.target.checked }))
                  }
                />
                <span>{tr("清除已保存密码（回落环境变量）")}</span>
              </label>
            ) : null}
            <label className="field">
              <span>{tr("备注")}</span>
              <input className="input" aria-label={tr("备注")} {...field('remark')} />
            </label>
          </div>
          <div className="form-actions">
            <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void submit()}>
              {editingId === null ? tr("注册") : tr("保存")}
            </button>
            <button type="button" className="btn btn-ghost" disabled={busy} onClick={closeForm}>
              {tr("取消")}
            </button>
          </div>
        </div>
      ) : null}

      <table className="admin-table" aria-label={tr("数据源清单")}>
        <thead>
          <tr>
            <th>{tr("编码 / 名称")}</th>
            <th>{tr("连接")}</th>
            <th>{tr("库 / 账号")}</th>
            <th>{tr("密码")}</th>
            <th>{tr("连通状态")}</th>
            <th>{tr("归属域")}</th>
            <th>{tr("操作")}</th>
          </tr>
        </thead>
        <tbody>
          {loading ? (
            <tr>
              <td colSpan={7}>
                <div className="empty-state">{tr("正在加载…")}</div>
              </td>
            </tr>
          ) : items === null ? (
            <tr>
              <td colSpan={7}>
                <div className="empty-state">{tr("数据源未加载，请查看上方提示后重试")}</div>
              </td>
            </tr>
          ) : rows.length === 0 ? (
            <tr>
              <td colSpan={7}>
                <div className="empty-state">
                  {tr("尚未注册数据源")}
                  <div className="cell-sub">
                    {tr("平台没有「隐藏的」内置库：问数连的就是这里的某一个数据源。\n                    注册一个业务库并设为查询源后，问数和上传才会有数据可查。")}
                  </div>
                </div>
              </td>
            </tr>
          ) : (
            rows.map((item) => {
              const check = checkOf(item)
              const note = checks[item.id] ?? item.last_check_message
              const sqlite = item.driver === 'sqlite'
              return (
                <tr key={item.id}>
                  <td>
                    {item.code}
                    <div className="cell-sub">{item.name}</div>
                    <div className="cell-sub">{item.driver_label || DRIVER_META[item.driver]?.label}</div>
                    {item.is_default === 1 ? <span className="status-tag ok">{tr("平台查询源")}</span> : null}
                  </td>
                  <td>
                    {sqlite ? tr("本地文件") : `${item.host}:${item.port}`}
                    <div className="cell-sub">{item.read_only ? tr("只读") : tr("可写（可建表/上传）")}</div>
                  </td>
                  <td>
                    {item.db_name}
                    <div className="cell-sub">
                      {sqlite ? tr("SQLite · 无需账号") : item.db_user}
                    </div>
                  </td>
                  <td>
                    {sqlite ? (
                      <>
                        <span className="status-tag ok">{tr("无需密码")}</span>
                        <div className="cell-sub">{tr("只读文件")}</div>
                      </>
                    ) : (
                      <>
                        <span
                          className={`status-tag ${
                            item.password_configured === 'encrypted' ||
                            item.password_configured === 'env' ||
                            (item.password_configured === undefined &&
                              item.secret_configured === 'configured')
                              ? 'ok'
                              : 'warn'
                          }`}
                        >
                          {passwordText(item)}
                        </span>
                        <div className="cell-sub">{item.secret_ref}</div>
                      </>
                    )}
                  </td>
                  <td>
                    <span className={`status-tag ${check.cls}`.trim()}>{check.text}</span>
                    <div className="cell-sub">{time(item.last_check_at)}</div>
                    {note ? <div className="cell-sub">{note}</div> : null}
                  </td>
                  <td>{item.domain_id ?? '—'}</td>
                  <td className="row-actions">
                    {item.is_default === 1 ? null : (
                      <button
                        type="button"
                        className="btn"
                        aria-label={`设为查询源${item.code}`}
                        disabled={busy || item.status !== 1}
                        title={item.status !== 1 ? tr("停用的数据源不能设为查询源，请先启用") : undefined}
                        onClick={() => setPromoting(item)}
                      >
                        {tr("设为查询源")}
                      </button>
                    )}
                    <button
                      type="button"
                      className="btn btn-ghost"
                      aria-label={`编辑${item.code}`}
                      disabled={busy}
                      onClick={() => startEdit(item)}
                    >
                      {tr("编辑")}
                    </button>
                    <button
                      type="button"
                      className="btn"
                      aria-label={`测试连接${item.code}`}
                      disabled={testing !== null}
                      onClick={() => void doTest(item)}
                    >
                      {testing === item.id ? tr("测试中…") : tr("测试连接")}
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost"
                      aria-label={`${item.status === 1 ? tr("停用") : tr("启用")}${item.code}`}
                      disabled={busy}
                      onClick={() => setConfirming(item)}
                    >
                      {item.status === 1 ? tr("停用") : tr("启用")}
                    </button>
                  </td>
                </tr>
              )
            })
          )}
        </tbody>
      </table>
      <div className="panel-note">
        {tr("平台查询源全局唯一：问数、上传、权限预览都连它，换源等于换整个平台的取数入口。\n        停用的数据源仍在列表中（提案与审计都引用着它），只是不再可用。")}
      </div>
    </section>
  )
}
