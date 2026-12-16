/**
 * 数据域与语义层（G2-8b）。
 *
 * 数据域是权限的第一级容器：先选域，再在域内收敛语义层。本页管两件事——
 * 域本身的增/改/停用，以及域内 7 类业务层资源（表/指标/模板/路由/字段/同义词/设置）。
 *
 * 三条规矩：
 *  1. **字段清单由服务端下发**（`/api/admin/domain-resources`）：界面照着目录渲染
 *     表单，不另抄一份白名单——两处定义迟早漂移，届时界面上会出现服务端根本
 *     不接受的字段，人填完提交才报错。
 *  2. **全局资源必须说清楚**：字段元数据与同义词是全平台共用的，不按数据域隔离。
 *     界面若不明说，管理员会以为「在这个域里改只影响这个域」。
 *  3. **加载失败 ≠ 没有数据**：域列表拉不到时给原因 + 重试，不摆「暂无数据域」。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  createBusinessItem,
  createDomain,
  deleteBusinessItem,
  disableDomain,
  fetchDomainResources,
  fetchDomains,
  listBusinessItems,
  updateBusinessItem,
  updateDomain,
  type BusinessItem,
  type DomainItem,
  type ResourceMeta,
} from '../api/admin'
import { tr } from '../i18n';

/** 全局资源（字段元数据 / 同义词）没有归属域，用 0 占位：服务端对它们不校验 domain_id */
const GLOBAL_SCOPE = 0

interface DomainForm {
  /** null = 新建 */
  id: number | null
  code: string
  name: string
  description: string
}

interface ItemForm {
  /** null = 新建 */
  itemId: number | null
  values: Record<string, string>
}

function msg(e: unknown, fallback: string): string {
  return e instanceof Error && e.message ? e.message : fallback
}

/** 单元格文本：服务端 SELECT * 回来的列类型不定，统一转字符串再交给 CSS 截断 */
function cell(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'boolean') return value ? tr("是") : tr("否")
  if (typeof value === 'object') return JSON.stringify(value)
  return String(value)
}

function blankValues(resource: ResourceMeta): Record<string, string> {
  const values: Record<string, string> = {}
  for (const field of resource.fields) {
    // 状态类字段必须有个值：空串会让下拉落到第一项，看着像「已启用」其实没选
    if (field.kind === 'status') values[field.name] = '1'
  }
  return values
}

function valuesOf(resource: ResourceMeta, item: BusinessItem): Record<string, string> {
  const values = blankValues(resource)
  for (const field of resource.fields) {
    const raw = item[field.name]
    values[field.name] = raw === null || raw === undefined ? '' : String(raw)
  }
  return values
}

/**
 * 表单值 → 提交字段。
 *
 * 新建与编辑的语义刻意不同：
 *  - 新建：空字段不提交，让库里的默认值生效；
 *  - 编辑：整表提交，清空即置空（否则一旦填错就再也改不回空）。
 */
function buildFields(
  resource: ResourceMeta,
  values: Record<string, string>,
  creating: boolean,
): Record<string, unknown> {
  const fields: Record<string, unknown> = {}
  for (const field of resource.fields) {
    const raw = (values[field.name] ?? '').trim()
    if (creating && field.required && raw === '') {
      throw new Error(`「${field.label}」必填`)
    }
    if (field.kind === 'status') {
      fields[field.name] = raw === '0' ? 0 : 1
      continue
    }
    if (raw === '') {
      if (creating) continue
      fields[field.name] = field.kind === 'number' ? null : ''
      continue
    }
    if (field.kind === 'number') {
      const parsed = Number(raw)
      if (!Number.isFinite(parsed)) throw new Error(`「${field.label}」需要填数字`)
      fields[field.name] = parsed
      continue
    }
    fields[field.name] = raw
  }
  return fields
}

export default function DomainsPage() {
  const [catalog, setCatalog] = useState<ResourceMeta[] | null>(null)
  const [domains, setDomains] = useState<DomainItem[] | null>(null)
  const [pageError, setPageError] = useState('')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [resource, setResource] = useState('')
  const [items, setItems] = useState<BusinessItem[] | null>(null)
  const [itemError, setItemError] = useState('')
  const [domainForm, setDomainForm] = useState<DomainForm | null>(null)
  const [itemForm, setItemForm] = useState<ItemForm | null>(null)
  const [pendingDelete, setPendingDelete] = useState<BusinessItem | null>(null)
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')

  const active = catalog?.find((item) => item.key === resource) ?? null
  const isGlobal = active?.global === true
  // 全局资源不按域隔离：没选域也能维护，否则一个域都没建时整页不可用
  const scopeId = selectedId ?? (isGlobal ? GLOBAL_SCOPE : null)

  const loadDomains = useCallback(async () => {
    setPageError('')
    try {
      const result = await fetchDomains()
      setDomains(result.items)
    } catch (e) {
      setDomains(null)
      setPageError(msg(e, tr("加载数据域失败，请稍后重试")))
    }
  }, [])

  const loadCatalog = useCallback(async () => {
    try {
      const result = await fetchDomainResources()
      setCatalog(result.items)
      setResource((current) =>
        current && result.items.some((item) => item.key === current)
          ? current
          : (result.items[0]?.key ?? ''),
      )
    } catch (e) {
      setCatalog(null)
      setPageError(msg(e, tr("加载业务层资源目录失败，请稍后重试")))
    }
  }, [])

  const loadItems = useCallback(async (domainId: number, key: string) => {
    setItems(null)
    setItemError('')
    try {
      const result = await listBusinessItems(domainId, key)
      setItems(result.items)
    } catch (e) {
      setItems(null)
      setItemError(msg(e, tr("加载资源条目失败，请稍后重试")))
    }
  }, [])

  useEffect(() => {
    void loadCatalog()
    void loadDomains()
  }, [loadCatalog, loadDomains])

  // 切域 / 切资源都重新取数：绝不能把上一个资源的旧列表留在屏幕上
  useEffect(() => {
    setItemForm(null)
    setPendingDelete(null)
    if (scopeId === null) {
      setItems(null)
      setItemError('')
      return
    }
    void loadItems(scopeId, resource)
  }, [loadItems, resource, scopeId])

  const submitDomain = async () => {
    if (!domainForm) return
    setBusy(true)
    setPageError('')
    setNotice('')
    try {
      const name = domainForm.name.trim()
      if (!name) throw new Error(tr("数据域名称必填"))
      const description = domainForm.description.trim() || null
      if (domainForm.id === null) {
        const code = domainForm.code.trim()
        if (!code) throw new Error(tr("数据域编码必填"))
        const created = await createDomain({
          domain_code: code,
          domain_name: name,
          description,
        })
        setNotice(`已新建数据域：${created.domain_name}`)
        setSelectedId(created.id)
      } else {
        await updateDomain(domainForm.id, { domain_name: name, description })
        setNotice(`已保存数据域：${name}`)
      }
      setDomainForm(null)
      await loadDomains()
    } catch (e) {
      setPageError(msg(e, tr("保存数据域失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const toggleDomain = async (domain: DomainItem) => {
    setBusy(true)
    setPageError('')
    setNotice('')
    try {
      if (domain.status === 1) {
        await disableDomain(domain.id)
        setNotice(`已停用数据域：${domain.domain_name}`)
      } else {
        await updateDomain(domain.id, { status: 1 })
        setNotice(`已启用数据域：${domain.domain_name}`)
      }
      await loadDomains()
    } catch (e) {
      setPageError(msg(e, tr("操作失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const submitItem = async () => {
    if (!itemForm || !active || scopeId === null) return
    setBusy(true)
    setItemError('')
    setNotice('')
    try {
      const creating = itemForm.itemId === null
      const fields = buildFields(active, itemForm.values, creating)
      if (creating) {
        await createBusinessItem(scopeId, active.key, fields)
        setNotice(`已新增${active.label}条目`)
      } else {
        await updateBusinessItem(scopeId, active.key, itemForm.itemId as number, fields)
        setNotice(`已保存${active.label}条目`)
      }
      setItemForm(null)
      await loadItems(scopeId, active.key)
    } catch (e) {
      setItemError(msg(e, tr("保存失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const removeItem = async (item: BusinessItem) => {
    if (!active || scopeId === null) return
    setBusy(true)
    setItemError('')
    setNotice('')
    try {
      await deleteBusinessItem(scopeId, active.key, item.id)
      setNotice(`已删除${active.label}条目 #${item.id}`)
      setPendingDelete(null)
      await loadItems(scopeId, active.key)
    } catch (e) {
      setItemError(msg(e, tr("删除失败，请稍后重试")))
    } finally {
      setBusy(false)
    }
  }

  const columns = active ? active.fields.length + 2 : 2

  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="admin-panel-header">
          <span>{tr("数据域")}</span>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() =>
              setDomainForm({ id: null, code: '', name: '', description: '' })
            }
          >
            {tr("新建数据域")}
          </button>
        </div>

        {domainForm ? (
          <div className="panel-form" aria-label={tr("数据域表单")}>
            <div className="field-row">
              <label className="field field-inline">
                <span>{tr("编码")}</span>
                <input
                  className="input"
                  aria-label={tr("数据域编码")}
                  placeholder={tr("如 sale")}
                  disabled={domainForm.id !== null}
                  value={domainForm.code}
                  onChange={(e) => setDomainForm({ ...domainForm, code: e.target.value })}
                />
              </label>
              <label className="field field-inline">
                <span>{tr("名称")}</span>
                <input
                  className="input"
                  aria-label={tr("数据域名称")}
                  value={domainForm.name}
                  onChange={(e) => setDomainForm({ ...domainForm, name: e.target.value })}
                />
              </label>
              <label className="field field-inline">
                <span>{tr("说明")}</span>
                <input
                  className="input"
                  aria-label={tr("数据域说明")}
                  value={domainForm.description}
                  onChange={(e) =>
                    setDomainForm({ ...domainForm, description: e.target.value })
                  }
                />
              </label>
            </div>
            <div className="form-actions">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void submitDomain()}
              >
                {domainForm.id === null ? tr("创建") : tr("保存修改")}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={busy}
                onClick={() => setDomainForm(null)}
              >
                {tr("取消")}
              </button>
            </div>
            {domainForm.id !== null ? (
              <div className="panel-note">{tr("编码是权限与配置的引用键，建好后不可改。")}</div>
            ) : null}
          </div>
        ) : null}

        {pageError ? (
          <div className="alert alert-error alert-action" role="alert">
            <span>{pageError}</span>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => {
                void loadCatalog()
                void loadDomains()
              }}
            >
              {tr("重试")}
            </button>
          </div>
        ) : null}
        {notice ? <div className="alert">{notice}</div> : null}

        <table className="admin-table" aria-label={tr("数据域列表")}>
          <thead>
            <tr>
              <th>{tr("编码")}</th>
              <th>{tr("名称")}</th>
              <th>{tr("说明")}</th>
              <th>{tr("状态")}</th>
              <th>{tr("操作")}</th>
            </tr>
          </thead>
          <tbody>
            {domains === null ? (
              <tr>
                <td colSpan={5}>
                  <div className="empty-state">
                    {pageError ? tr("数据域未加载，请查看上方提示后重试") : tr("正在加载…")}
                  </div>
                </td>
              </tr>
            ) : domains.length === 0 ? (
              <tr>
                <td colSpan={5}>
                  <div className="empty-state">
                    {tr("还没有数据域。数据域是权限的第一级容器，先建一个再往里录元数据。")}
                  </div>
                </td>
              </tr>
            ) : (
              domains.map((domain) => (
                <tr key={domain.id}>
                  <td>{domain.domain_code}</td>
                  <td>{domain.domain_name}</td>
                  <td className="detail-cell">{domain.description ?? '—'}</td>
                  <td>
                    <span className={`status-tag ${domain.status === 1 ? 'ok' : 'err'}`}>
                      {domain.status === 1 ? tr("启用中") : tr("已停用")}
                    </span>
                  </td>
                  <td>
                    <div className="row-actions">
                      <button
                        type="button"
                        className="btn btn-ghost"
                        aria-label={`选择数据域${domain.domain_name}`}
                        disabled={selectedId === domain.id}
                        onClick={() => setSelectedId(domain.id)}
                      >
                        {selectedId === domain.id ? tr("当前选中") : tr("选择")}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        aria-label={`编辑数据域${domain.domain_name}`}
                        disabled={busy}
                        onClick={() =>
                          setDomainForm({
                            id: domain.id,
                            code: domain.domain_code,
                            name: domain.domain_name,
                            description: domain.description ?? '',
                          })
                        }
                      >
                        {tr("编辑")}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        aria-label={`${domain.status === 1 ? tr("停用") : tr("启用")}数据域${domain.domain_name}`}
                        disabled={busy}
                        onClick={() => void toggleDomain(domain)}
                      >
                        {domain.status === 1 ? tr("停用") : tr("启用")}
                      </button>
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
        <div className="panel-note">
          {tr("停用数据域只是关掉入口（status=0），域内元数据与权限规则原样保留，随时可再启用。")}
        </div>
      </section>

      <section className="admin-panel">
        <div className="admin-panel-header">
          <span>{tr("语义层资源")}</span>
          {active && scopeId !== null ? (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => setItemForm({ itemId: null, values: blankValues(active) })}
            >
              {tr("新增")}{active.label}
            </button>
          ) : null}
        </div>

        <div className="tab-bar" role="tablist" aria-label={tr("业务层资源")}>
          {(catalog ?? []).map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              className="tab-btn"
              aria-selected={item.key === resource}
              onClick={() => {
                setResource(item.key)
                setNotice('')
              }}
            >
              {item.global ? `${item.label}（全局）` : item.label}
            </button>
          ))}
        </div>

        {catalog === null ? (
          <div className="empty-state">
            {pageError ? tr("资源目录未加载，请查看上方提示后重试") : tr("正在加载…")}
          </div>
        ) : (
          <>
            {active ? (
              <div className="panel-note">
                {tr("资源表")} <code>{active.table}</code>
                {isGlobal
                  ? tr("——全平台共用，不按数据域隔离：在这里的改动会影响所有数据域。")
                  : tr("——按数据域隔离，domain_id 由系统写入。")}
              </div>
            ) : null}

            {scopeId === null ? (
              <div className="empty-state">{tr("请先在上方选择一个数据域")}</div>
            ) : (
              <>
                {itemForm && active ? (
                  <div className="panel-form" aria-label={`${active.label}表单`}>
                    <div className="field-row">
                      {active.fields.map((field) => (
                        <label className="field" key={field.name}>
                          <span>
                            {field.label}
                            {field.required ? ' *' : ''}
                          </span>
                          {field.kind === 'textarea' ? (
                            <textarea
                              className="input"
                              aria-label={field.label}
                              value={itemForm.values[field.name] ?? ''}
                              onChange={(e) =>
                                setItemForm({
                                  ...itemForm,
                                  values: {
                                    ...itemForm.values,
                                    [field.name]: e.target.value,
                                  },
                                })
                              }
                            />
                          ) : field.kind === 'status' ? (
                            <select
                              className="input"
                              aria-label={field.label}
                              value={itemForm.values[field.name] ?? '1'}
                              onChange={(e) =>
                                setItemForm({
                                  ...itemForm,
                                  values: {
                                    ...itemForm.values,
                                    [field.name]: e.target.value,
                                  },
                                })
                              }
                            >
                              <option value="1">{tr("启用")}</option>
                              <option value="0">{tr("停用")}</option>
                            </select>
                          ) : (
                            <input
                              className="input"
                              aria-label={field.label}
                              type={field.kind === 'number' ? 'number' : 'text'}
                              value={itemForm.values[field.name] ?? ''}
                              onChange={(e) =>
                                setItemForm({
                                  ...itemForm,
                                  values: {
                                    ...itemForm.values,
                                    [field.name]: e.target.value,
                                  },
                                })
                              }
                            />
                          )}
                        </label>
                      ))}
                    </div>
                    <div className="form-actions">
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={busy}
                        onClick={() => void submitItem()}
                      >
                        {itemForm.itemId === null ? tr("新增") : tr("保存修改")}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        disabled={busy}
                        onClick={() => setItemForm(null)}
                      >
                        {tr("取消")}
                      </button>
                    </div>
                    <div className="panel-note">
                      {itemForm.itemId === null
                        ? tr("空白字段不会提交，交给库里的默认值。")
                        : tr("整条记录一起提交：清空某个字段即把它置空。")}
                    </div>
                  </div>
                ) : null}

                {itemError ? (
                  <div className="alert alert-error alert-action" role="alert">
                    <span>{itemError}</span>
                    <button
                      type="button"
                      className="btn btn-ghost"
                      onClick={() => void loadItems(scopeId, resource)}
                    >
                      {tr("重试")}
                    </button>
                  </div>
                ) : null}

                {pendingDelete && active ? (
                  <div className="panel-form" aria-label={tr("删除确认")}>
                    <div className="alert alert-error">
                      {tr("删除后该条目立即从语义层消失（问数与技能接口都取不到），且不可恢复。\n                      若要临时下线，请改用状态字段而不是删除。")}
                    </div>
                    <div className="form-actions">
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={busy}
                        onClick={() => void removeItem(pendingDelete)}
                      >
                        {tr("确认删除 #")}{pendingDelete.id}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        disabled={busy}
                        onClick={() => setPendingDelete(null)}
                      >
                        {tr("取消")}
                      </button>
                    </div>
                  </div>
                ) : null}

                {active ? (
                  <table className="admin-table" aria-label={`${active.label}列表`}>
                    <thead>
                      <tr>
                        <th>ID</th>
                        {active.fields.map((field) => (
                          <th key={field.name}>{field.label}</th>
                        ))}
                        <th>{tr("操作")}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {items === null ? (
                        <tr>
                          <td colSpan={columns}>
                            <div className="empty-state">
                              {itemError ? tr("资源条目未加载，请查看上方提示后重试") : tr("正在加载…")}
                            </div>
                          </td>
                        </tr>
                      ) : items.length === 0 ? (
                        <tr>
                          <td colSpan={columns}>
                            <div className="empty-state">
                              {tr("该数据域下暂无")}{active.label}{tr("条目")}
                            </div>
                          </td>
                        </tr>
                      ) : (
                        items.map((item) => (
                          <tr key={item.id}>
                            <td>{item.id}</td>
                            {active.fields.map((field) => (
                              <td className="trunc-cell" key={field.name}>
                                {cell(item[field.name])}
                              </td>
                            ))}
                            <td>
                              <div className="row-actions">
                                <button
                                  type="button"
                                  className="btn btn-ghost"
                                  aria-label={`编辑${active.label}${item.id}`}
                                  disabled={busy}
                                  onClick={() =>
                                    setItemForm({
                                      itemId: item.id,
                                      values: valuesOf(active, item),
                                    })
                                  }
                                >
                                  {tr("编辑")}
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-ghost"
                                  aria-label={`删除${active.label}${item.id}`}
                                  disabled={busy}
                                  onClick={() => setPendingDelete(item)}
                                >
                                  {tr("删除")}
                                </button>
                              </div>
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                ) : null}
              </>
            )}
          </>
        )}
      </section>
    </div>
  )
}
