/**
 * 权限维度注册面板（G2 权限规则页上半部分）。
 *
 * 产品通用化：语义层里的**任意维度**都能在这里注册成可管控的权限维度——
 * 页面不预设任何业务角色或专属维度，管理员选来源表/列与解析方式即可。
 * 强管控（governed）默认关闭：新注册维度先不收紧，等规则补齐后再开启。
 */
import { useState } from 'react'
import {
  createPermDimension,
  deactivatePermDimension,
  syncDimValues,
  updatePermDimension,
  type DomainItem,
  type PermDimension,
} from '../api/admin'
import { tr } from '../i18n';

interface Props {
  dimensions: PermDimension[]
  domains: DomainItem[]
  onChanged: () => void
}

const EMPTY_FORM = {
  dimension_key: '',
  dimension_name: '',
  source_table: '',
  source_column: '',
  domain_id: '',
  resolve_kind: 'direct' as 'direct' | 'mapped',
  resolve_table: '',
  resolve_column: '',
  governed: false,
}

export default function PermDimensionsPanel({ dimensions, domains, onChanged }: Props) {
  const [form, setForm] = useState({ ...EMPTY_FORM })
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const set = <K extends keyof typeof EMPTY_FORM>(key: K, value: (typeof EMPTY_FORM)[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }))

  const submit = async () => {
    setError('')
    setMessage('')
    setBusy(true)
    try {
      const record = await createPermDimension({
        dimension_key: form.dimension_key.trim(),
        dimension_name: form.dimension_name.trim(),
        source_table: form.source_table.trim(),
        source_column: form.source_column.trim(),
        domain_id: form.domain_id ? Number(form.domain_id) : null,
        resolve_kind: form.resolve_kind,
        resolve_table: form.resolve_kind === 'mapped' ? form.resolve_table.trim() : null,
        resolve_column: form.resolve_kind === 'mapped' ? form.resolve_column.trim() : null,
        governed: form.governed,
      })
      setMessage(`已注册维度：${record.dimension_name}`)
      if (record.notice) setMessage(`已注册维度：${record.dimension_name}。${record.notice}`)
      setForm({ ...EMPTY_FORM })
      setOpen(false)
      onChanged()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("注册失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const run = async (label: string, action: () => Promise<string>) => {
    setError('')
    setMessage('')
    setBusy(true)
    try {
      setMessage(await action())
      onChanged()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : `${label}失败，请稍后重试`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="admin-panel">
      <div className="admin-panel-header">
        <span>{tr("权限维度注册")}</span>
        <button type="button" className="btn btn-ghost" onClick={() => setOpen((v) => !v)}>
          {open ? tr("收起注册表单") : tr("注册维度")}
        </button>
      </div>

      {error ? (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      ) : null}
      {message ? <div className="alert">{message}</div> : null}

      {open ? (
        <div className="panel-form">
          <div className="field-row">
            <label className="field">
              <span>{tr("维度键")}</span>
              <input
                className="input"
                aria-label={tr("维度键")}
                placeholder={tr("如 region")}
                value={form.dimension_key}
                onChange={(e) => set('dimension_key', e.target.value)}
              />
            </label>
            <label className="field">
              <span>{tr("维度名称")}</span>
              <input
                className="input"
                aria-label={tr("维度名称")}
                placeholder={tr("如 地区")}
                value={form.dimension_name}
                onChange={(e) => set('dimension_name', e.target.value)}
              />
            </label>
            <label className="field">
              <span>{tr("所属数据域")}</span>
              <select
                className="input"
                aria-label={tr("所属数据域")}
                value={form.domain_id}
                onChange={(e) => set('domain_id', e.target.value)}
              >
                <option value="">{tr("跨域通用")}</option>
                {domains.map((d) => (
                  <option key={d.id} value={String(d.id)}>
                    {d.domain_name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="field-row">
            <label className="field">
              <span>{tr("来源表（业务库）")}</span>
              <input
                className="input"
                aria-label={tr("来源表")}
                value={form.source_table}
                onChange={(e) => set('source_table', e.target.value)}
              />
            </label>
            <label className="field">
              <span>{tr("来源列")}</span>
              <input
                className="input"
                aria-label={tr("来源列")}
                value={form.source_column}
                onChange={(e) => set('source_column', e.target.value)}
              />
            </label>
            <label className="field">
              <span>{tr("解析方式")}</span>
              <select
                className="input"
                aria-label={tr("解析方式")}
                value={form.resolve_kind}
                onChange={(e) => set('resolve_kind', e.target.value as 'direct' | 'mapped')}
              >
                <option value="direct">{tr("direct（事实表含该列）")}</option>
                <option value="mapped">{tr("mapped（经解析表映射成员）")}</option>
              </select>
            </label>
          </div>
          {form.resolve_kind === 'mapped' ? (
            <div className="field-row">
              <label className="field">
                <span>{tr("解析表")}</span>
                <input
                  className="input"
                  aria-label={tr("解析表")}
                  value={form.resolve_table}
                  onChange={(e) => set('resolve_table', e.target.value)}
                />
              </label>
              <label className="field">
                <span>{tr("解析成员列")}</span>
                <input
                  className="input"
                  aria-label={tr("解析成员列")}
                  value={form.resolve_column}
                  onChange={(e) => set('resolve_column', e.target.value)}
                />
              </label>
            </div>
          ) : null}
          <label className="field field-inline">
            <input
              type="checkbox"
              checked={form.governed}
              onChange={(e) => set('governed', e.target.checked)}
            />
            <span>{tr("开启强管控（该维度无规则的用户将看不到任何数据）")}</span>
          </label>
          <div className="form-actions">
            <button type="button" className="btn btn-primary" onClick={submit} disabled={busy}>
              {tr("注册")}
            </button>
          </div>
        </div>
      ) : null}

      <table className="admin-table">
        <thead>
          <tr>
            <th>{tr("维度")}</th>
            <th>{tr("键")}</th>
            <th>{tr("归属")}</th>
            <th>{tr("来源")}</th>
            <th>{tr("解析")}</th>
            <th>{tr("强管控")}</th>
            <th>{tr("值字典")}</th>
            <th>{tr("生效规则")}</th>
            <th>{tr("操作")}</th>
          </tr>
        </thead>
        <tbody>
          {dimensions.length === 0 ? (
            <tr>
              <td colSpan={9}>
                <div className="empty-state">{tr("暂无注册维度")}</div>
              </td>
            </tr>
          ) : (
            dimensions.map((dim) => (
              <tr key={dim.dimension_key}>
                <td>
                  {dim.dimension_name}
                  {dim.active ? null : <span className="status-tag">{tr("已停用")}</span>}
                </td>
                <td>{dim.dimension_key}</td>
                <td>
                  {dim.domain_id === null
                    ? tr("跨域通用")
                    : (domains.find((d) => d.id === dim.domain_id)?.domain_name ??
                      `域 ${dim.domain_id}`)}
                </td>
                <td>
                  {dim.source_table}.{dim.source_column}
                </td>
                <td>
                  {dim.resolve_kind === 'mapped'
                    ? `mapped → ${dim.resolve_table}.${dim.resolve_column}`
                    : 'direct'}
                </td>
                <td>
                  <button
                    type="button"
                    className={`status-tag${dim.governed ? ' warn' : ''}`}
                    aria-label={`${dim.dimension_name}强管控`}
                    disabled={busy || !dim.active}
                    onClick={() =>
                      void run(tr("切换强管控"), async () => {
                        const record = await updatePermDimension(dim.dimension_key, {
                          governed: !dim.governed,
                        })
                        return `${record.dimension_name} 强管控已${record.governed ? tr("开启") : tr("关闭")}${record.notice ? `：${record.notice}` : ''}`
                      })
                    }
                  >
                    {dim.governed ? tr("强管控") : tr("不收紧")}
                  </button>
                </td>
                <td>{dim.value_count}</td>
                <td>{dim.rule_count}</td>
                <td>
                  <div className="row-actions">
                    <button
                      type="button"
                      className="btn btn-ghost"
                      aria-label={`${dim.dimension_name}同步值字典`}
                      disabled={busy}
                      onClick={() =>
                        void run(tr("同步值字典"), async () => {
                          const result = await syncDimValues(dim.dimension_key)
                          return `已同步 ${result.synced} 个值（新增 ${result.added}，失效 ${result.stale}）${result.truncated ? tr("；来源值超过上限，已截断（请改用人工维护）") : ''}`
                        })
                      }
                    >
                      {tr("同步值字典")}
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost"
                      aria-label={`${dim.dimension_name}停用`}
                      disabled={busy || !dim.active}
                      onClick={() =>
                        void run(tr("停用维度"), async () => {
                          await deactivatePermDimension(dim.dimension_key)
                          return `已停用维度：${dim.dimension_name}`
                        })
                      }
                    >
                      {tr("停用")}
                    </button>
                  </div>
                </td>
              </tr>
            ))
          )}
        </tbody>
      </table>
    </section>
  )
}
