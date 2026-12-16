/**
 * 大模型页（「安全与审计」组）：登记多个端点，**全局只启用一个**。
 *
 * 五条规矩：
 *  1. **这一页没有密钥输入框**。API Key 只存在于服务端环境变量，表里存的是变量名
 *     （默认 `LLM_<编码>_API_KEY`）。放一个密钥框会让人以为密钥进了库——而「填完
 *     就能用」的错觉会让排查方向整个跑偏（约束 2）。
 *  2. **只能启用一个**：启用别的会自动让旧的失效，确认条里写清这一点。
 *  3. **调不通是结果，不是报错**：`ok:false` + 中文原因显示在那一行上，
 *     不弹全局错误，更不能改写成「连接正常」。
 *  4. **启用中的不能删**：按钮直接不出现——要换模型就启用另一个，而不是先删掉
 *     当前在用的那条（那会让 AI 能力在两次点击之间悄悄停摆）。
 *  5. **从未检测 ≠ 检测失败**：三态由服务端判定（`check_state`）。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  activateLlmConfig,
  createLlmConfig,
  deleteLlmConfig,
  fetchLlmConfigs,
  testLlmConfig,
  updateLlmConfig,
  type LlmConfigItem,
  type LlmProvider,
} from '../api/admin'
import { tr } from '../i18n';

const CHECK_LABELS: Record<string, { text: string; cls: string }> = {
  never: { text: tr("未检测"), cls: '' },
  ok: { text: tr("调用正常"), cls: 'ok' },
  failed: { text: tr("调用失败"), cls: 'err' },
}

const PROVIDERS: Array<{ value: LlmProvider; label: string }> = [
  { value: 'openai', label: tr("OpenAI 兼容") },
  { value: 'anthropic', label: 'Anthropic Messages' },
]

function checkOf(item: LlmConfigItem) {
  return CHECK_LABELS[item.check_state] ?? { text: item.check_state, cls: '' }
}

function time(value: string | null): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

const EMPTY_FORM = {
  code: '',
  name: '',
  provider: 'openai' as LlmProvider,
  base_url: '',
  model: '',
  remark: '',
}

/** 密钥环境变量名与后端同一规则（`app.llm_config.default_secret_ref`） */
export function secretRefOf(code: string): string {
  return `LLM_${code.trim().toUpperCase()}_API_KEY`
}

function msg(e: unknown, fallback: string): string {
  return e instanceof Error && e.message ? e.message : fallback
}

export default function LlmConfigPage() {
  // null = 尚未取到（含加载失败）：与「取到了但没有配置」严格区分
  const [items, setItems] = useState<LlmConfigItem[] | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  /** 正在编辑的行 id；'new' = 新建。null = 表单关闭 */
  const [editing, setEditing] = useState<number | 'new' | null>(null)
  const [form, setForm] = useState(EMPTY_FORM)
  /** 正在测试的那一行（只锁那一行，不锁整页） */
  const [testing, setTesting] = useState<number | null>(null)
  /** 每行最近一次测试结论：结论要落在被测的那一行上 */
  const [checks, setChecks] = useState<Record<number, string>>({})
  /** 待确认的「设为启用」 */
  const [activating, setActivating] = useState<LlmConfigItem | null>(null)
  /** 待确认的删除 */
  const [removing, setRemoving] = useState<LlmConfigItem | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const list = await fetchLlmConfigs()
      setItems(list.items)
      setError('')
    } catch (e) {
      setItems(null)
      setError(msg(e, tr("加载大模型配置失败，请稍后重试")))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const openCreate = () => {
    setForm(EMPTY_FORM)
    setEditing('new')
  }

  const openEdit = (item: LlmConfigItem) => {
    setForm({
      code: item.code,
      name: item.name,
      provider: item.provider,
      base_url: item.base_url,
      model: item.model,
      remark: item.remark ?? '',
    })
    setEditing(item.id)
  }

  const submit = async () => {
    if (editing === null) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const payload = {
        name: form.name.trim(),
        provider: form.provider,
        base_url: form.base_url.trim(),
        model: form.model.trim(),
        remark: form.remark.trim() || null,
      }
      if (editing === 'new') {
        const created = await createLlmConfig({ ...payload, code: form.code.trim() })
        setMessage(`已登记大模型：${created.name}（编码 ${created.code}）`)
      } else {
        const updated = await updateLlmConfig(editing, payload)
        setMessage(`已保存大模型：${updated.name}`)
      }
      setEditing(null)
      await load()
    } catch (e) {
      setError(msg(e, tr("保存失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const doActivate = async () => {
    if (!activating) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const item = await activateLlmConfig(activating.id)
      setMessage(`已启用：${item.name}（${item.code}）`)
      setActivating(null)
      await load()
    } catch (e) {
      setError(msg(e, tr("启用失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const doTest = async (item: LlmConfigItem) => {
    setTesting(item.id)
    setError('')
    setMessage('')
    try {
      const result = await testLlmConfig(item.id)
      setChecks((prev) => ({
        ...prev,
        [item.id]: `${result.ok ? tr("调用正常") : tr("调用失败")}：${result.message}`,
      }))
      await load()
    } catch (e) {
      setError(msg(e, tr("测试失败，请稍后重试")))
    } finally {
      setTesting(null)
    }
  }

  const doRemove = async () => {
    if (!removing) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      await deleteLlmConfig(removing.id)
      setMessage(`已删除大模型配置：${removing.name}`)
      setRemoving(null)
      await load()
    } catch (e) {
      // 服务端也可能拒绝（如并发下它刚被启用）：原样透出，不自己编原因
      setError(msg(e, tr("删除失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const rows = items ?? []
  const active = rows.find((item) => item.is_default === 1)
  const secretHint = form.code.trim()
    ? secretRefOf(form.code)
    : 'LLM_<编码>_API_KEY'

  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="admin-panel-header">
          <span>{tr("大模型")}</span>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || editing !== null}
            onClick={openCreate}
          >
            {tr("登记大模型")}
          </button>
        </div>
        <div className="panel-note">
          {tr("可以登记多个端点，但全平台只有一个在生效：上传识别、元数据提取与\n          建表提案都用启用中的那一个。切换后下一次调用立即生效。\n          API Key 只经服务端环境变量传递，这一页只显示变量名，不显示也不接收密钥。")}
        </div>

        {active ? (
          <div className="panel-note">
            {tr("当前启用：")}{active.name}（{active.code}，{active.provider_name}{tr("，模型")}{' '}
            {active.model}）
          </div>
        ) : (
          <div className="panel-note">
            {tr("平台还没有启用任何大模型：AI 识别与元数据提取会不可用（问数与上传不受影响）。")}
          </div>
        )}

        {error ? (
          <div className="alert alert-error" role="alert">
            {error}
          </div>
        ) : null}
        {message ? <div className="alert alert-success">{message}</div> : null}

        {editing !== null ? (
          <div className="panel-form" aria-label={tr("大模型表单")}>
            <div className="field-row">
              <label className="field field-inline">
                <span>{tr("编码")}</span>
                <input
                  className="input"
                  aria-label={tr("大模型编码")}
                  placeholder={tr("如 MAIN")}
                  disabled={editing !== 'new'}
                  value={form.code}
                  onChange={(e) => setForm({ ...form, code: e.target.value })}
                />
              </label>
              <label className="field field-inline">
                <span>{tr("名称")}</span>
                <input
                  className="input"
                  aria-label={tr("大模型名称")}
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                />
              </label>
              <label className="field field-inline">
                <span>{tr("提供方")}</span>
                <select
                  className="input"
                  aria-label={tr("提供方")}
                  value={form.provider}
                  onChange={(e) =>
                    setForm({ ...form, provider: e.target.value as LlmProvider })
                  }
                >
                  {PROVIDERS.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="field-row">
              <label className="field field-inline">
                <span>{tr("接口地址")}</span>
                <input
                  className="input"
                  aria-label={tr("接口地址")}
                  placeholder="https://api.deepseek.com"
                  value={form.base_url}
                  onChange={(e) => setForm({ ...form, base_url: e.target.value })}
                />
              </label>
              <label className="field field-inline">
                <span>{tr("模型")}</span>
                <input
                  className="input"
                  aria-label={tr("模型名")}
                  placeholder="deepseek-chat"
                  value={form.model}
                  onChange={(e) => setForm({ ...form, model: e.target.value })}
                />
              </label>
            </div>
            <div className="field-row">
              <label className="field">
                <span>{tr("备注")}</span>
                <input
                  className="input"
                  aria-label={tr("备注")}
                  value={form.remark}
                  onChange={(e) => setForm({ ...form, remark: e.target.value })}
                />
              </label>
            </div>
            <div className="panel-note">
              {tr("密钥变量：")}{secretHint}
              {tr("——在服务端环境变量里配置它，值不会进库、也不会显示在这里。")}
            </div>
            <div className="form-actions">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void submit()}
              >
                {editing === 'new' ? tr("登记") : tr("保存")}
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

        {activating ? (
          <div className="panel-note" role="status">
            <span>
              {tr("启用后")} {activating.name}（{activating.code}{tr("）将用于所有 AI 能力；")}
              {active && active.id !== activating.id
                ? `当前启用的 ${active.name} 将不再使用（配置保留，可随时切回）。`
                : tr("这是当前唯一启用的配置。")}
            </span>
            <span className="row-actions">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void doActivate()}
              >
                {tr("确认启用")}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={busy}
                onClick={() => setActivating(null)}
              >
                {tr("取消")}
              </button>
            </span>
          </div>
        ) : null}

        {removing ? (
          <div className="panel-note" role="status">
            <span>{tr("删除")} {removing.name}（{removing.code}{tr("）后不可恢复；环境变量中的密钥不受影响。")}</span>
            <span className="row-actions">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void doRemove()}
              >
                {tr("确认删除")}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={busy}
                onClick={() => setRemoving(null)}
              >
                {tr("取消")}
              </button>
            </span>
          </div>
        ) : null}

        <table className="admin-table" aria-label={tr("大模型配置清单")}>
          <thead>
            <tr>
              <th>{tr("编码 / 名称")}</th>
              <th>{tr("提供方 / 模型")}</th>
              <th>{tr("接口地址")}</th>
              <th>{tr("密钥变量")}</th>
              <th>{tr("连通状态")}</th>
              <th>{tr("操作")}</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={6}>
                  <div className="empty-state">{tr("正在加载…")}</div>
                </td>
              </tr>
            ) : items === null ? (
              <tr>
                <td colSpan={6}>
                  <div className="empty-state">{tr("大模型配置未加载，请查看上方提示后重试")}</div>
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={6}>
                  <div className="empty-state">
                    {tr("尚未登记大模型")}
                    <div className="cell-sub">
                      {tr("平台没有「隐藏的」默认模型：登记一个并启用后，AI 识别与元数据\n                      提取才会工作；已有数据域的问数与上传不受影响。")}
                    </div>
                  </div>
                </td>
              </tr>
            ) : (
              rows.map((item) => {
                const check = checkOf(item)
                const note = checks[item.id] ?? item.last_check_message
                return (
                  <tr key={item.id}>
                    <td>
                      {item.code}
                      <div className="cell-sub">{item.name}</div>
                      {item.is_default === 1 ? (
                        <span className="status-tag ok">{tr("启用中")}</span>
                      ) : null}
                    </td>
                    <td>
                      {item.provider_name}
                      <div className="cell-sub">{item.model}</div>
                    </td>
                    <td>{item.base_url}</td>
                    <td>
                      <span
                        className={`status-tag ${
                          item.secret_configured === 'configured' ? 'ok' : 'warn'
                        }`}
                      >
                        {item.secret_configured === 'configured' ? tr("已配置") : tr("未配置")}
                      </span>
                      <div className="cell-sub">{item.secret_ref}</div>
                    </td>
                    <td>
                      <span className={`status-tag ${check.cls}`.trim()}>{check.text}</span>
                      <div className="cell-sub">{time(item.last_check_at)}</div>
                      {note ? <div className="cell-sub">{note}</div> : null}
                    </td>
                    <td className="row-actions">
                      {item.is_default === 1 ? null : (
                        <button
                          type="button"
                          className="btn"
                          aria-label={`设为启用${item.code}`}
                          disabled={busy}
                          onClick={() => setActivating(item)}
                        >
                          {tr("设为启用")}
                        </button>
                      )}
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
                        aria-label={`编辑${item.code}`}
                        disabled={busy}
                        onClick={() => openEdit(item)}
                      >
                        {tr("编辑")}
                      </button>
                      {item.is_default === 1 ? null : (
                        <button
                          type="button"
                          className="btn btn-ghost"
                          aria-label={`删除${item.code}`}
                          disabled={busy}
                          onClick={() => setRemoving(item)}
                        >
                          {tr("删除")}
                        </button>
                      )}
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
