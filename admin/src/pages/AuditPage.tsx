/**
 * 审计日志页（G2-8）：管理操作 / 问数审计双 tab + 筛选 + CSV 导出。
 *
 * 四条与其它页一致的规矩：
 *  1. **不自己翻译**：动作名、角色名、变更摘要都由服务端给（两处各翻译一次必然漂移）。
 *  2. **加载失败 ≠ 没有记录**：失败给原因 + 重试，不摆「暂无记录」——审计页说
 *     「没有记录」和「没查到」是两件完全不同的事。
 *  3. **两个 tab 各自独立的状态**：切 tab 不能拿另一个 tab 的旧数据显示。
 *  4. **导出到顶要自报**：响应头说截断了就必须写出来，否则这份文件会被当成全量证据。
 */
import { useCallback, useEffect, useState, type ChangeEvent } from 'react'
import {
  EMPTY_AUDIT_FILTERS,
  exportAudit,
  fetchAuditActions,
  fetchAuditOps,
  fetchAuditQueries,
  type AdminOpRow,
  type AuditAction,
  type AuditFilters,
  type AuditPage as AuditPageData,
  type QueryLogRow,
} from '../api/admin'
import { tr } from '../i18n';

type Tab = 'ops' | 'queries'

const TABS: Array<{ key: Tab; label: string }> = [
  { key: 'ops', label: tr("管理操作") },
  { key: 'queries', label: tr("问数审计") },
]

function time(value: string | null | undefined): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

function cell(value: string | number | null | undefined): string {
  return value === null || value === undefined || value === '' ? '—' : String(value)
}

function detailText(detail: Record<string, unknown> | null): string {
  if (!detail) return '—'
  const keys = Object.keys(detail)
  if (keys.length === 0) return '—'
  return keys.map((key) => `${key}=${JSON.stringify(detail[key])}`).join('，')
}

/** 下载：需要带 Bearer 头并读响应头，所以不能靠 `<a href>` */
function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  anchor.remove()
  URL.revokeObjectURL(url)
}

export default function AuditPage({ capabilities = [] }: { capabilities?: string[] }) {
  const [tab, setTab] = useState<Tab>('ops')
  // draft = 表单里正在填的；applied = 上一次真正查过的。分开才不会边打字边查库
  const [draft, setDraft] = useState<AuditFilters>(EMPTY_AUDIT_FILTERS)
  const [applied, setApplied] = useState<AuditFilters>(EMPTY_AUDIT_FILTERS)
  const [actions, setActions] = useState<AuditAction[]>([])
  // null = 尚未加载（含失败）：与「查到了 0 条」严格区分
  const [ops, setOps] = useState<AuditPageData<AdminOpRow> | null>(null)
  const [queries, setQueries] = useState<AuditPageData<QueryLogRow> | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [exporting, setExporting] = useState(false)

  const canExport = capabilities.includes('audit.export')

  const load = useCallback(async (which: Tab, filters: AuditFilters) => {
    setLoading(true)
    setError('')
    try {
      if (which === 'ops') setOps(await fetchAuditOps(filters))
      else setQueries(await fetchAuditQueries(filters))
    } catch (e) {
      if (which === 'ops') setOps(null)
      else setQueries(null)
      setError(e instanceof Error && e.message ? e.message : tr("查询审计日志失败，请稍后重试"))
    } finally {
      setLoading(false)
    }
  }, [])

  // 动作下拉的选项来自服务端（新增动作时界面自动跟上）；失败不阻断查询
  useEffect(() => {
    let alive = true
    fetchAuditActions()
      .then((data) => {
        if (alive) setActions(data.items)
      })
      .catch(() => {
        if (alive) setActions([])
      })
    return () => {
      alive = false
    }
  }, [])

  useEffect(() => {
    void load(tab, applied)
  }, [applied, load, tab])

  const search = () => {
    setNotice('')
    setApplied({ ...draft })
  }

  const reset = () => {
    setDraft(EMPTY_AUDIT_FILTERS)
    setApplied(EMPTY_AUDIT_FILTERS)
    setNotice('')
  }

  const doExport = async () => {
    setExporting(true)
    setError('')
    setNotice('')
    try {
      const result = await exportAudit(tab, applied)
      saveBlob(result.blob, `guanxiang-audit-${tab}.csv`)
      setNotice(
        result.truncated
          ? `已导出 ${result.rows} 条（达到上限 ${result.limit} 条，文件不完整——请缩小时间范围后分段导出）`
          : `已导出 ${result.rows} 条`,
      )
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("导出失败，请稍后重试"))
    } finally {
      setExporting(false)
    }
  }

  const current = tab === 'ops' ? ops : queries
  const field = (key: keyof AuditFilters) => ({
    value: draft[key],
    onChange: (e: ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
      setDraft((prev) => ({ ...prev, [key]: e.target.value })),
  })

  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="admin-panel-header">
          <span>{tr("审计日志")}</span>
          {canExport ? (
            <button
              type="button"
              className="btn btn-ghost"
              disabled={exporting || loading}
              onClick={() => void doExport()}
            >
              {exporting ? tr("正在导出…") : tr("导出 CSV")}
            </button>
          ) : (
            <span className="cell-sub">{tr("导出需要系统管理员权限")}</span>
          )}
        </div>

        <div className="tab-bar" role="tablist" aria-label={tr("审计类型")}>
          {TABS.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              className="tab-btn"
              aria-selected={tab === item.key}
              onClick={() => {
                setTab(item.key)
                setNotice('')
              }}
            >
              {item.label}
            </button>
          ))}
        </div>

        <div className="panel-form">
          <div className="field-row">
            <label className="field field-inline">
              <span>{tr("开始日期")}</span>
              <input className="input" type="date" aria-label={tr("开始日期")} {...field('start')} />
            </label>
            <label className="field field-inline">
              <span>{tr("结束日期")}</span>
              <input className="input" type="date" aria-label={tr("结束日期")} {...field('end')} />
            </label>
            {tab === 'ops' ? (
              <>
                <label className="field field-inline">
                  <span>{tr("动作")}</span>
                  <select className="input" aria-label={tr("动作筛选")} {...field('action')}>
                    <option value="">{tr("全部动作")}</option>
                    {actions.map((item) => (
                      <option key={item.action} value={item.action}>
                        {item.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="field field-inline">
                  <span>{tr("管理员 ID")}</span>
                  <input
                    className="input"
                    aria-label={tr("管理员ID")}
                    inputMode="numeric"
                    placeholder={tr("全部")}
                    {...field('adminId')}
                  />
                </label>
              </>
            ) : (
              <>
                <label className="field field-inline">
                  <span>{tr("用户 ID")}</span>
                  <input
                    className="input"
                    aria-label={tr("用户ID")}
                    inputMode="numeric"
                    placeholder={tr("全部")}
                    {...field('userId')}
                  />
                </label>
                <label className="field field-inline">
                  <span>{tr("关键字")}</span>
                  <input
                    className="input"
                    aria-label={tr("关键字")}
                    placeholder={tr("提问或 SQL 片段")}
                    {...field('keyword')}
                  />
                </label>
              </>
            )}
            <button type="button" className="btn btn-primary" disabled={loading} onClick={search}>
              {tr("查询")}
            </button>
            <button type="button" className="btn btn-ghost" disabled={loading} onClick={reset}>
              {tr("重置")}
            </button>
          </div>
          <div className="panel-note">
            {tr("日期为闭区间（含结束当天）。审计记录不可修改与删除，仅可检索与导出。")}
          </div>
        </div>

        {error ? (
          <div className="alert alert-error alert-action" role="alert">
            <span>{error}</span>
            <button type="button" className="btn btn-ghost" onClick={() => void load(tab, applied)}>
              {tr("重试")}
            </button>
          </div>
        ) : null}
        {notice ? <div className="alert">{notice}</div> : null}

        {loading ? (
          <div className="empty-state">{tr("正在查询审计日志…")}</div>
        ) : current === null ? (
          <div className="empty-state">{tr("审计记录未加载，请查看上方提示后重试")}</div>
        ) : current.items.length === 0 ? (
          <div className="empty-state">
            {tr("当前筛选条件下没有")}{tab === 'ops' ? tr("管理操作") : tr("问数")}{tr("记录")}
          </div>
        ) : tab === 'ops' && ops ? (
          <OpsTable page={ops} />
        ) : tab === 'queries' && queries ? (
          <QueriesTable page={queries} />
        ) : null}

        {current && current.items.length > 0 ? (
          <div className="panel-note">
            {tr("共")} {current.total} {tr("条，本次显示")} {current.items.length} {tr("条（最多")} {current.limit} {tr("条/页）。")}
          </div>
        ) : null}
      </section>
    </div>
  )
}

function OpsTable({ page }: { page: AuditPageData<AdminOpRow> }) {
  return (
    <table className="admin-table" aria-label={tr("管理操作审计")}>
      <thead>
        <tr>
          <th>{tr("时间")}</th>
          <th>{tr("管理员")}</th>
          <th>{tr("角色")}</th>
          <th>{tr("动作")}</th>
          <th>{tr("对象")}</th>
          <th>{tr("结果")}</th>
          <th>{tr("来源 IP")}</th>
          <th>{tr("变更摘要")}</th>
        </tr>
      </thead>
      <tbody>
        {page.items.map((item) => (
          <tr key={item.id}>
            <td>{time(item.created_at)}</td>
            <td>{item.admin_name ?? `管理员 ${item.admin_id}`}</td>
            <td>{cell(item.admin_role_name)}</td>
            <td>
              {item.action_name}
              <div className="cell-sub">{item.action}</div>
            </td>
            <td>{cell(item.target)}</td>
            <td>
              <span className={`status-tag ${item.status === 1 ? 'ok' : 'err'}`}>
                {item.status === 1 ? tr("成功") : tr("失败")}
              </span>
            </td>
            <td>{cell(item.ip)}</td>
            <td className="detail-cell">{detailText(item.detail)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function QueriesTable({ page }: { page: AuditPageData<QueryLogRow> }) {
  return (
    <table className="admin-table" aria-label={tr("问数审计")}>
      <thead>
        <tr>
          <th>{tr("时间")}</th>
          <th>{tr("用户")}</th>
          <th>API Key</th>
          <th>{tr("提问")}</th>
          <th>SQL</th>
          <th>{tr("返回行数")}</th>
          <th>{tr("耗时(ms)")}</th>
        </tr>
      </thead>
      <tbody>
        {page.items.map((item) => (
          <tr key={item.id}>
            <td>{time(item.created_at)}</td>
            <td>{tr("用户")} {item.user_id}</td>
            <td>{item.api_key_id === null ? tr("控制台") : `#${item.api_key_id}`}</td>
            <td>{cell(item.question)}</td>
            <td className="sql-cell">{cell(item.sql_text)}</td>
            <td>{cell(item.result_rows)}</td>
            <td>{cell(item.cost_ms)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}
