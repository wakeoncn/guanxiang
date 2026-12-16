import { useEffect, useState } from 'react'

import {
  createMemory,
  deleteMemory,
  listDomains,
  listMemories,
  updateMemory,
  type Domain,
  type MemoryList,
  type UserMemory,
} from '../api/web'
import { reconcileDomainSelection, useDomainSelection } from '../domainSelection'
import { tr } from '../i18n';

type Editing = {
  id: number | null
  title: string
  content: string
  category: string
}

const EMPTY_FORM: Editing = { id: null, title: '', content: '', category: 'definition' }

export function MemoryPage() {
  const [domains, setDomains] = useState<Domain[]>([])
  const [selectedDomainIds, setSelectedDomainIds] = useDomainSelection()
  // 业务记忆按域查看：沿用全局选择的首个域
  const domainId = selectedDomainIds[0] ?? null
  const [data, setData] = useState<MemoryList | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [form, setForm] = useState<Editing | null>(null)
  const [saving, setSaving] = useState(false)
  const [confirmId, setConfirmId] = useState<number | null>(null)

  useEffect(() => {
    listDomains()
      .then((payload) => {
        setDomains(payload.items)
        reconcileDomainSelection(payload.items.map((domain) => domain.id))
      })
      .catch((exc: unknown) =>
        setError(exc instanceof Error ? exc.message : tr("数据域加载失败")),
      )
  }, [])

  const reload = async (nextDomainId: number) => {
    setLoading(true)
    try {
      setData(await listMemories(nextDomainId))
      setError(null)
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("业务记忆加载失败"))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    if (domainId === null) return
    setData(null)
    setForm(null)
    setConfirmId(null)
    setNotice(null)
    void reload(domainId)
  }, [domainId])

  const edit = (item: UserMemory) => {
    setConfirmId(null)
    setNotice(null)
    setForm({
      id: item.id,
      title: item.title,
      content: item.content,
      category: item.category,
    })
  }

  const save = async () => {
    if (!form || domainId === null) return
    const title = form.title.trim()
    const content = form.content.trim()
    if (!title || !content) {
      setError(tr("请填写标题与内容"))
      return
    }
    setSaving(true)
    setError(null)
    try {
      if (form.id === null) {
        await createMemory({ domain_id: domainId, title, content, category: form.category })
        setNotice(tr("已新增业务记忆，后续分析会参考它"))
      } else {
        await updateMemory(form.id, { title, content, category: form.category })
        setNotice(tr("已更新业务记忆，后续分析会参考它"))
      }
      setForm(null)
      await reload(domainId)
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("保存失败，请稍后重试"))
    } finally {
      setSaving(false)
    }
  }

  const remove = async (memoryId: number) => {
    if (domainId === null) return
    setSaving(true)
    setError(null)
    try {
      await deleteMemory(memoryId)
      setConfirmId(null)
      setNotice(tr("已删除该条业务记忆"))
      await reload(domainId)
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("删除失败，请稍后重试"))
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="page memory-page">
      <h1>{tr("我的业务记忆")}</h1>
      <p className="hero-sub">
        {tr("记录你的业务口径与报告偏好；系统整理后会让后续分析更贴近你的习惯。\n        个人记忆优先于全局记忆，且只影响提示词，不改变权限与数据范围。")}
      </p>

      <div className="domain-row">
        <label htmlFor="memory-domain">{tr("数据域")}</label>
        <select
          id="memory-domain"
          value={domainId ?? ''}
          onChange={(event) => setSelectedDomainIds([Number(event.target.value)])}
        >
          {domains.map((domain) => (
            <option key={domain.id} value={domain.id}>{domain.domain_name}</option>
          ))}
        </select>
        <button
          type="button"
          className="btn primary"
          disabled={!data || saving}
          onClick={() => {
            setError(null)
            setNotice(null)
            setConfirmId(null)
            setForm(EMPTY_FORM)
          }}
        >
          {tr("新增记忆")}
        </button>
      </div>

      {error && <p className="alert-text" role="alert">{error}</p>}
      {notice && <p className="hint memory-notice">{notice}</p>}
      {loading && <p className="hint">{tr("加载中…")}</p>}

      {form && (
        <section className="panel memory-form" aria-label={tr("编辑业务记忆")}>
          <label htmlFor="memory-title">{tr("标题")}</label>
          <input
            id="memory-title"
            value={form.title}
            maxLength={100}
            onChange={(event) => setForm({ ...form, title: event.target.value })}
          />
          <label htmlFor="memory-content">{tr("内容")}</label>
          <textarea
            id="memory-content"
            rows={4}
            maxLength={2000}
            value={form.content}
            placeholder={tr("例如：销售额要扣除退款，不含运费")}
            onChange={(event) => setForm({ ...form, content: event.target.value })}
          />
          <label htmlFor="memory-category">{tr("类别")}</label>
          <select
            id="memory-category"
            value={form.category}
            onChange={(event) => setForm({ ...form, category: event.target.value })}
          >
            {(data?.categories ?? []).map((category) => (
              <option key={category.value} value={category.value}>
                {category.label}
              </option>
            ))}
          </select>
          <div className="memory-actions">
            <button type="button" className="btn primary" disabled={saving} onClick={() => void save()}>
              {saving ? tr("保存中…") : tr("保存")}
            </button>
            <button type="button" className="btn ghost" disabled={saving} onClick={() => setForm(null)}>
              {tr("取消")}
            </button>
          </div>
        </section>
      )}

      <section className="memory-section">
        <div className="section-head">
          <h2>{tr("个人记忆")}</h2>
          <span className="hint">
            {data ? `最多 ${data.limits.max_entries} 条，单条 ${data.limits.max_content_chars} 字` : ''}
          </span>
        </div>
        {data && data.items.length === 0 && !loading && (
          <div className="empty-state">
            <b>{tr("还没有个人业务记忆")}</b>
            <p>{tr("提问后系统会自动整理，也可以点「新增记忆」手动补充。")}</p>
          </div>
        )}
        <ul className="memory-list">
          {(data?.items ?? []).map((item) => (
            <li className="memory-card" key={item.id}>
              <div className="memory-card-head">
                <b>{item.title}</b>
                <span className="tag">{item.category_label}</span>
                <span className="tag">{item.source_label}</span>
                <span className="tag">{item.relation_label}</span>
              </div>
              <p className="memory-content">{item.content}</p>
              <div className="memory-actions">
                <button type="button" className="btn ghost" onClick={() => edit(item)}>
                  {tr("编辑")}
                </button>
                {confirmId === item.id ? (
                  <>
                    <button
                      type="button"
                      className="btn danger"
                      disabled={saving}
                      onClick={() => void remove(item.id)}
                    >
                      {tr("确认删除")}
                    </button>
                    <button type="button" className="btn ghost" onClick={() => setConfirmId(null)}>
                      {tr("取消")}
                    </button>
                  </>
                ) : (
                  <button type="button" className="btn ghost" onClick={() => setConfirmId(item.id)}>
                    {tr("删除")}
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </section>

      <section className="memory-section">
        <div className="section-head">
          <h2>{tr("全局记忆")}</h2>
          <span className="hint">{tr("由多数用户共同认可，管理员维护；对所有人只读")}</span>
        </div>
        {data && data.globals.length === 0 && (
          <p className="hint">{tr("该数据域暂无全局业务记忆。")}</p>
        )}
        <ul className="memory-list">
          {(data?.globals ?? []).map((item) => (
            <li className="memory-card readonly" key={item.id}>
              <div className="memory-card-head">
                <b>{item.title}</b>
                <span className="tag">{item.category_label}</span>
                <span className="tag">{item.supporting_user_count} {tr("人共同")}</span>
              </div>
              <p className="memory-content">{item.content}</p>
            </li>
          ))}
        </ul>
      </section>
    </div>
  )
}
