/**
 * 权限规则页（G2）：维度注册 → 规则编辑 → 可见范围预览。
 *
 * 三条设计约束：
 *  1. **通用化**：页面按「已注册维度」渲染，没有任何业务角色/专属维度写死；
 *  2. **编辑的是本域专属规则**：全域规则只在「有效权限」列展示（后端给
 *     has_local_rule 标记），避免管理员把全域规则无意复制成本域副本；
 *  3. **保存前可核对**：预览走与分析查询同一条注入路径，配置错配的代价是
 *     「看不到数据」或「看到不该看的」，两种都必须能在保存前发现。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  fetchDimValues,
  fetchDomains,
  fetchPermDimensions,
  fetchPermPreview,
  fetchPermView,
  savePermRules,
  searchUsers,
  type AdminUser,
  type DimValue,
  type DomainItem,
  type PermDimension,
  type PermPreview,
  type PermRuleInput,
  type PermView,
} from '../api/admin'
import PermDimensionsPanel from '../components/PermDimensionsPanel'
import PermPreviewPanel from '../components/PermPreviewPanel'
import { tr } from '../i18n';

/** 规则草稿：全量 或 值集合（空 = 本域不设规则）。 */
interface Draft {
  allowAll: boolean
  values: string[]
}

const STATE_LABELS: Record<string, string> = {
  denied: tr("拒绝（无规则）"),
  unrestricted: tr("全量"),
  filtered: tr("受约束"),
}

const MAX_DICT_OPTIONS = 50

/** 草稿只取本域专属规则；没有本域规则 = 空草稿（保存时不产生行）。 */
function draftsFrom(view: PermView): Record<string, Draft> {
  const drafts: Record<string, Draft> = {}
  for (const row of view.rules) {
    drafts[row.dimension_key] = {
      allowAll: row.rule_values.includes('*'),
      values: row.rule_values.filter((v) => v !== '*'),
    }
  }
  return drafts
}

export default function PermRulesPage() {
  const [domains, setDomains] = useState<DomainItem[]>([])
  const [dimensions, setDimensions] = useState<PermDimension[]>([])
  const [keyword, setKeyword] = useState('')
  const [candidates, setCandidates] = useState<AdminUser[]>([])
  const [user, setUser] = useState<AdminUser | null>(null)
  const [domainId, setDomainId] = useState<number | null>(null)
  const [view, setView] = useState<PermView | null>(null)
  const [drafts, setDrafts] = useState<Record<string, Draft>>({})
  const [dicts, setDicts] = useState<Record<string, DimValue[]>>({})
  const [preview, setPreview] = useState<PermPreview | null>(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const reloadDimensions = useCallback(async () => {
    try {
      const [dims, doms] = await Promise.all([fetchPermDimensions(), fetchDomains()])
      setDimensions(dims.dimensions)
      setDomains(doms.items)
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("加载权限维度失败，请稍后重试"))
    }
  }, [])

  useEffect(() => {
    void reloadDimensions()
  }, [reloadDimensions])

  const loadView = useCallback(async (userId: number, domain: number | null) => {
    setLoading(true)
    setError('')
    setMessage('')
    setPreview(null)
    try {
      const data = await fetchPermView(userId, domain)
      setView(data)
      setDrafts(draftsFrom(data))
      // 值字典只用于给下拉选项；取不到就退化成手工输入，不阻断配置
      const pairs = await Promise.all(
        data.effective.map(async (dim) => {
          try {
            const page = await fetchDimValues(dim.dimension_key, MAX_DICT_OPTIONS)
            return [dim.dimension_key, page.values] as const
          } catch {
            return [dim.dimension_key, [] as DimValue[]] as const
          }
        }),
      )
      setDicts(Object.fromEntries(pairs))
    } catch (e) {
      setView(null)
      setError(e instanceof Error && e.message ? e.message : tr("加载权限规则失败，请稍后重试"))
    } finally {
      setLoading(false)
    }
  }, [])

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
    void loadView(item.id, domainId)
  }

  const changeDomain = (value: string) => {
    const next = value === '' ? null : Number(value)
    setDomainId(next)
    if (user) void loadView(user.id, next)
  }

  const setDraft = (key: string, draft: Draft) =>
    setDrafts((prev) => ({ ...prev, [key]: draft }))

  const toggleValue = (key: string, value: string) => {
    const draft = drafts[key] ?? { allowAll: false, values: [] }
    const values = draft.values.includes(value)
      ? draft.values.filter((v) => v !== value)
      : [...draft.values, value]
    setDraft(key, { allowAll: false, values })
  }

  const payloadRules = (): PermRuleInput[] =>
    (view?.effective ?? []).map((dim) => {
      const draft = drafts[dim.dimension_key] ?? { allowAll: false, values: [] }
      return {
        dimension_key: dim.dimension_key,
        values: draft.allowAll ? [] : draft.values,
        allow_all: draft.allowAll,
      }
    })

  const save = async () => {
    if (!user || !view) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const saved = await savePermRules({
        user_id: user.id,
        domain_id: domainId,
        rules: payloadRules(),
      })
      setView(saved)
      setDrafts(draftsFrom(saved))
      const cleared = saved.cleared?.length ? `，清除 ${saved.cleared.length} 条` : ''
      setMessage(`已保存 ${saved.saved ?? 0} 条规则${cleared}`)
      if (saved.denies_all) {
        setError(
          `注意：${saved.denied_dimensions.join('、')} 处于强管控且无规则，该用户在此域将看不到任何数据`,
        )
      }
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("保存失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const runPreview = async () => {
    if (!user || domainId === null) return
    setBusy(true)
    setError('')
    try {
      setPreview(await fetchPermPreview(user.id, domainId))
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("预览失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="admin-panel-header">{tr("选择用户与数据域")}</div>
        <div className="table-toolbar">
          <label className="field field-inline">
            <span>{tr("用户")}</span>
            <input
              className="input"
              aria-label={tr("用户检索")}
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
          <label className="field field-inline">
            <span>{tr("数据域")}</span>
            <select
              className="input"
              aria-label={tr("数据域")}
              value={domainId === null ? '' : String(domainId)}
              onChange={(e) => changeDomain(e.target.value)}
            >
              <option value="">{tr("全域通用规则")}</option>
              {domains.map((d) => (
                <option key={d.id} value={String(d.id)}>
                  {d.domain_name}
                </option>
              ))}
            </select>
          </label>
          {user ? (
            <span className="chip">
              {tr("当前用户：")}{user.name}（{user.id}）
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
                  <button type="button" className="btn btn-ghost" onClick={() => pickUser(item)}>
                    {tr("选择")}
                  </button>
                </div>
                <div className="todo-meta">
                  <span>ID {item.id}</span>
                  {item.username ? <span>{tr("账号")} {item.username}</span> : null}
                  {item.position ? <span>{item.position}</span> : null}
                  {item.phone_masked ? <span>{item.phone_masked}</span> : null}
                </div>
              </li>
            ))}
          </ul>
        ) : null}
      </section>

      {error ? (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      ) : null}
      {message ? <div className="alert">{message}</div> : null}

      {loading ? (
        <section className="admin-panel">
          <div className="empty-state">{tr("正在加载…")}</div>
        </section>
      ) : null}

      {view ? (
        <section className="admin-panel">
          <div className="admin-panel-header">
            <span>
              {tr("维度值规则（")}{domainId === null ? tr("全域通用") : `域 ${domainId}`}）
            </span>
            <div className="row-actions">
              <button
                type="button"
                className="btn btn-ghost"
                disabled={busy || domainId === null}
                onClick={() => void runPreview()}
              >
                {tr("预览可见范围")}
              </button>
              <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void save()}>
                {tr("保存规则")}
              </button>
            </div>
          </div>
          {view.denies_all ? (
            <div className="alert alert-error">
              {tr("该用户在此域存在强管控维度且无规则：查询将返回空结果")}
            </div>
          ) : null}
          {view.effective.length === 0 ? (
            <div className="empty-state">{tr("该域暂无可配置的权限维度")}</div>
          ) : (
            <div className="dim-editor">
              {view.effective.map((dim) => {
                const draft = drafts[dim.dimension_key] ?? { allowAll: false, values: [] }
                const options = dicts[dim.dimension_key] ?? []
                const shown = options.slice(0, MAX_DICT_OPTIONS)
                return (
                  <div className="dim-row" key={dim.dimension_key}>
                    <div className="dim-head">
                      <span className="dim-name">{dim.dimension_name}</span>
                      {dim.governed ? <span className="status-tag warn">{tr("强管控")}</span> : null}
                      <span className="status-tag">
                        {dim.has_local_rule ? tr("本域规则") : tr("仅全域规则")}
                      </span>
                      <span className="dim-state">
                        {tr("有效：")}{STATE_LABELS[dim.state] ?? dim.state}
                        {dim.state === 'filtered'
                          ? `（${dim.allow_all ? tr("全量") : dim.values.join('、')}）`
                          : ''}
                      </span>
                    </div>
                    <div className="dim-body">
                      <label className="field field-inline">
                        <input
                          type="checkbox"
                          aria-label={`${dim.dimension_name}全量`}
                          checked={draft.allowAll}
                          onChange={(e) =>
                            setDraft(dim.dimension_key, {
                              allowAll: e.target.checked,
                              values: e.target.checked ? [] : draft.values,
                            })
                          }
                        />
                        <span>{tr("全量")}</span>
                      </label>
                      {!draft.allowAll && shown.length > 0 ? (
                        <div className="value-picker">
                          {shown.map((v) => (
                            <label className="field field-inline" key={v.dim_value}>
                              <input
                                type="checkbox"
                                aria-label={`${dim.dimension_name}值${v.dim_value}`}
                                checked={draft.values.includes(v.dim_value)}
                                onChange={() => toggleValue(dim.dimension_key, v.dim_value)}
                              />
                              <span>{v.dim_value}</span>
                            </label>
                          ))}
                        </div>
                      ) : null}
                      {!draft.allowAll ? (
                        <label className="field field-inline">
                          <span>{tr("手工加值")}</span>
                          <input
                            className="input"
                            aria-label={`${dim.dimension_name}手工加值`}
                            placeholder={tr("回车添加（不在字典中的值）")}
                            onKeyDown={(e) => {
                              if (e.key !== 'Enter') return
                              e.preventDefault()
                              const value = (e.target as HTMLInputElement).value.trim()
                              if (!value) return
                              toggleValue(dim.dimension_key, value)
                              ;(e.target as HTMLInputElement).value = ''
                            }}
                          />
                        </label>
                      ) : null}
                      {draft.values.length > 0 ? (
                        <ul className="chip-list">
                          {draft.values.map((value) => (
                            <li className="chip" key={value}>
                              {value}
                              <button
                                type="button"
                                className="chip-remove"
                                aria-label={`移除${dim.dimension_name}值${value}`}
                                onClick={() => toggleValue(dim.dimension_key, value)}
                              >
                                ×
                              </button>
                            </li>
                          ))}
                        </ul>
                      ) : (
                        <span className="dim-state">
                          {draft.allowAll ? tr("本域规则：全量") : tr("本域未设规则（保存即清除）")}
                        </span>
                      )}
                    </div>
                  </div>
                )
              })}
            </div>
          )}
        </section>
      ) : null}

      <PermPreviewPanel preview={preview} />

      <PermDimensionsPanel
        dimensions={dimensions}
        domains={domains}
        onChanged={() => {
          void reloadDimensions()
          if (user) void loadView(user.id, domainId)
        }}
      />
    </div>
  )
}
