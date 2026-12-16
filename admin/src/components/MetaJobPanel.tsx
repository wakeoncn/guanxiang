/**
 * 元数据提取任务面板（G3-2d）：发起任务 → 轮询状态 → 看结论。
 *
 * 四条规矩：
 *  1. **任务一定收敛**：状态与进度由服务端给（`finished` / `progress`），
 *     页面只负责在 `finished=false` 时轮询。停不下来的圈是页面自己造的。
 *  2. **部分完成要说全**：`partial` / `failed` 必须把服务端的说明原样显示出来，
 *     只说「完成」会把 3 张表的失败藏进一个绿色标签里。
 *  3. **轮询失败不抹掉已有结论**：网络抖一下就把列表清空，等于让管理员重看一遍。
 *  4. **只对启用的数据源发起任务**：下拉里不出现停用项，省掉一次必然的 409。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  createMetaJob,
  fetchDatasources,
  fetchDomains,
  fetchMetaJobs,
  type DatasourceItem,
  type DomainItem,
  type MetaJob,
} from '../api/admin'
import { tr } from '../i18n';

/** 轮询间隔：任务本身是分钟级的，3 秒足够「看起来是活的」，又不至于打爆后端 */
const POLL_MS = 3000

/** 状态中文名一律用服务端给的 `status_name`，这里只决定颜色 */
const JOB_TONES: Record<string, string> = {
  pending: '',
  running: 'warn',
  done: 'ok',
  partial: 'warn',
  failed: 'err',
}

function time(value: string | null): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

/** 表清单解析：换行、逗号、顿号、分号、空白都当分隔符（从 Excel 里粘一列也能用） */
export function parseTables(text: string): string[] {
  return text
    .split(/[\s,，、;；]+/)
    .map((item) => item.trim())
    .filter((item) => item.length > 0)
}

export default function MetaJobPanel() {
  // null = 尚未取到（含加载失败）：与「取到了但没有任务」严格区分
  const [items, setItems] = useState<MetaJob[] | null>(null)
  const [datasources, setDatasources] = useState<DatasourceItem[]>([])
  const [domains, setDomains] = useState<DomainItem[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  /** 自动刷新失败的提示：列表可能已经不是最新的，必须说出来 */
  const [stale, setStale] = useState('')
  const [open, setOpen] = useState(false)
  const [datasourceId, setDatasourceId] = useState('')
  const [domainId, setDomainId] = useState('')
  const [tables, setTables] = useState('')

  const load = useCallback(async (showSpinner = true) => {
    if (showSpinner) setLoading(true)
    try {
      const list = await fetchMetaJobs()
      setItems(list.items)
      setError('')
      setStale('')
    } catch (e) {
      const reason = e instanceof Error && e.message ? e.message : tr("加载提取任务失败")
      if (showSpinner) {
        setItems(null)
        setError(`${reason}，请稍后重试`)
      } else {
        // 轮询失败保留旧列表，但明确标注「可能不是最新的」
        setStale(`自动刷新失败（${reason}），以下状态可能已过期。`)
      }
    } finally {
      if (showSpinner) setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  // 下拉数据：失败不阻断列表，只是没法新建任务
  useEffect(() => {
    let alive = true
    void (async () => {
      try {
        const list = await fetchDatasources()
        if (alive) setDatasources(list.items)
      } catch {
        if (alive) setDatasources([])
      }
      try {
        const doms = await fetchDomains()
        if (alive) setDomains(doms.items)
      } catch {
        if (alive) setDomains([])
      }
    })()
    return () => {
      alive = false
    }
  }, [])

  const unfinished = (items ?? []).some((job) => !job.finished)

  useEffect(() => {
    if (!unfinished) return undefined
    const timer = setInterval(() => {
      void load(false)
    }, POLL_MS)
    return () => clearInterval(timer)
  }, [unfinished, load])

  const submit = async () => {
    if (!datasourceId) {
      setError(tr("请先选择数据源"))
      return
    }
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const job = await createMetaJob({
        datasource_id: Number(datasourceId),
        domain_id: domainId ? Number(domainId) : null,
        tables: parseTables(tables),
      })
      setMessage(
        `已发起提取任务 #${job.id}（${job.status_name}）。任务在后台逐表调用 AI，` +
          tr("页面会自动刷新状态；结果是一批待审批提案，采纳前不影响问数。"),
      )
      setTables('')
      setOpen(false)
      await load()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("发起提取任务失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const rows = items ?? []
  const enabled = datasources.filter((item) => item.status === 1)

  return (
    <section className="admin-panel">
      <div className="admin-panel-header">
        <span>{tr("元数据提取任务（")}{items === null ? '—' : rows.length}）</span>
        <button type="button" className="btn btn-primary" onClick={() => setOpen((v) => !v)}>
          {open ? tr("收起") : tr("发起提取任务")}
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
      {stale ? <div className="alert alert-error">{stale}</div> : null}
      {message ? <div className="alert">{message}</div> : null}

      {open ? (
        <div className="panel-form">
          <div className="panel-note">
            {tr("提取只读取表结构与少量样例行，产出的是一批待审批提案；\n            未审批的提案不会进入语义层，也不影响问数结果。")}
          </div>
          <div className="field-row">
            <label className="field field-inline">
              <span>{tr("数据源")}</span>
              <select
                className="input"
                aria-label={tr("数据源")}
                value={datasourceId}
                onChange={(e) => setDatasourceId(e.target.value)}
              >
                <option value="">{tr("请选择")}</option>
                {enabled.map((item) => (
                  <option key={item.id} value={String(item.id)}>
                    {item.name}（{item.code}）
                  </option>
                ))}
              </select>
            </label>
            <label className="field field-inline">
              <span>{tr("归属数据域")}</span>
              <select
                className="input"
                aria-label={tr("归属数据域")}
                value={domainId}
                onChange={(e) => setDomainId(e.target.value)}
              >
                <option value="">{tr("不指定")}</option>
                {domains.map((d) => (
                  <option key={d.id} value={String(d.id)}>
                    {d.domain_name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {enabled.length === 0 ? (
            <div className="panel-note">
              {tr("没有可用的数据源：请先在「数据源」页签注册并启用一个。")}
            </div>
          ) : null}
          <label className="field">
            <span>{tr("表清单（留空 = 该库全部基表）")}</span>
            <textarea
              className="input"
              aria-label={tr("表清单")}
              rows={3}
              placeholder={tr("每行一张表，如 t_sale")}
              value={tables}
              onChange={(e) => setTables(e.target.value)}
            />
          </label>
          <div className="panel-note">
            {tr("单次任务最多处理 200 张表；超出部分会被截断并在任务说明里写出来。")}
          </div>
          <div className="form-actions">
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => void submit()}
            >
              {tr("发起任务")}
            </button>
          </div>
        </div>
      ) : null}

      <table className="admin-table" aria-label={tr("提取任务列表")}>
        <thead>
          <tr>
            <th>{tr("任务")}</th>
            <th>{tr("数据源")}</th>
            <th>{tr("范围")}</th>
            <th>{tr("状态")}</th>
            <th>{tr("进度")}</th>
            <th>{tr("提案")}</th>
            <th>{tr("说明")}</th>
            <th>{tr("时间")}</th>
          </tr>
        </thead>
        <tbody>
          {loading ? (
            <tr>
              <td colSpan={8}>
                <div className="empty-state">{tr("正在加载…")}</div>
              </td>
            </tr>
          ) : items === null ? (
            <tr>
              <td colSpan={8}>
                <div className="empty-state">{tr("提取任务未加载，请查看上方提示后重试")}</div>
              </td>
            </tr>
          ) : rows.length === 0 ? (
            <tr>
              <td colSpan={8}>
                <div className="empty-state">{tr("暂无提取任务")}</div>
              </td>
            </tr>
          ) : (
            rows.map((job) => (
              <tr key={job.id}>
                <td>#{job.id}</td>
                <td>{job.datasource_id}</td>
                <td>
                  {job.scope.tables && job.scope.tables.length > 0
                    ? `${job.scope.tables.length} 张指定表`
                    : tr("全部基表")}
                  <div className="cell-sub">{tr("共")} {job.total_tables} {tr("张")}</div>
                </td>
                <td>
                  <span className={`status-tag ${JOB_TONES[job.status] ?? ''}`.trim()}>
                    {job.status_name}
                  </span>
                </td>
                <td>
                  {job.progress}%
                  <div className="cell-sub">
                    {tr("完成")} {job.done_tables} {tr("· 失败")} {job.failed_tables} {tr("· 跳过")}{' '}
                    {job.skipped_tables}
                  </div>
                </td>
                <td>{job.proposal_count}</td>
                <td className="detail-cell">{job.message ?? '—'}</td>
                <td>
                  {time(job.created_at)}
                  <div className="cell-sub">
                    {job.finished ? `结束 ${time(job.finished_at)}` : tr("进行中…")}
                  </div>
                </td>
              </tr>
            ))
          )}
        </tbody>
      </table>
      <div className="panel-note">
        {unfinished
          ? tr("有任务正在执行，页面每 3 秒自动刷新一次状态。")
          : tr("任务状态已全部收敛；执行中的任务会自动刷新。")}
      </div>
    </section>
  )
}
