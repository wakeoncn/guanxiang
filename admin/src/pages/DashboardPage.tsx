/**
 * 工作台：真实统计指标 + 近 7 日查询趋势 + 按角色下发的待办。
 *
 * 约束 6：看板只用真实数据——每个数字都来自 /api/admin/dashboard/*，
 * 0 是真实值（照实显示 0），只有「列表/趋势没有任何行」才显示空态；
 * 请求失败时显示中文错误，绝不用占位数字糊过去。
 */
import { useEffect, useState, type ReactNode } from 'react'
import {
  fetchDashboardSummary,
  fetchDashboardTodos,
  fetchDashboardTrend,
  type DashboardSummary,
  type DashboardTodos,
  type PendingApply,
  type TrendPoint,
  type UploadTodo,
} from '../api/admin'
import { tr } from '../i18n';

const TREND_DAYS = 7

const METRICS: Array<{ key: keyof DashboardSummary; label: string }> = [
  { key: 'users', label: tr("业务用户") },
  { key: 'domains', label: tr("数据域") },
  { key: 'tables', label: tr("登记表") },
  { key: 'api_keys', label: tr("生效密钥") },
  { key: 'uploads_7d', label: tr("近 7 日上传") },
  { key: 'queries_7d', label: tr("近 7 日查询") },
  { key: 'pending_approvals', label: tr("待审批事项") },
]

const UPLOAD_STATUS: Record<string, { text: string; tone: string }> = {
  confirming: { text: tr("待确认"), tone: 'warn' },
  failed: { text: tr("失败"), tone: 'err' },
  partial: { text: tr("部分失败"), tone: 'err' },
}

function errorText(reason: unknown): string {
  return reason instanceof Error && reason.message ? reason.message : tr("加载失败，请稍后重试")
}

/** 柱高按窗口内最大值归一化；全 0 时不画柱（由空态接管）。 */
function barHeight(count: number, max: number): string {
  if (max <= 0) return '0%'
  return `${Number(((count / max) * 100).toFixed(2))}%`
}

function TodoSection({
  title,
  count,
  children,
}: {
  title: string
  count: number
  children: ReactNode
}) {
  return (
    <div className="todo-section">
      <div className="todo-section-title">
        {title}（{count}）
      </div>
      {count === 0 ? <div className="empty-state">{tr("暂无待办")}</div> : children}
    </div>
  )
}

function ApplyItem({ apply }: { apply: PendingApply }) {
  // 类型名与目标名由服务端给（与审批中心同源）；用户被删时退回 ID，不假装有名字
  return (
    <li className="todo-item">
      <div className="todo-main">
        <span className="todo-title">{apply.apply_no}</span>
        <span className="status-tag warn">{tr("待审批")}</span>
      </div>
      <div className="todo-meta">
        {apply.user_name ?? `用户 ${apply.user_id}`} · {apply.apply_type_name} ·{' '}
        {apply.target_name}
      </div>
    </li>
  )
}

function UploadItem({ upload }: { upload: UploadTodo }) {
  const status = UPLOAD_STATUS[upload.status] ?? { text: upload.status, tone: '' }
  return (
    <li className="todo-item">
      <div className="todo-main">
        <span className="todo-title">{upload.upload_no}</span>
        <span className={`status-tag${status.tone ? ` ${status.tone}` : ''}`}>{status.text}</span>
      </div>
      <div className="todo-meta">
        <span className="todo-file">{upload.file_name}</span>
        {upload.target_table ? <span className="todo-target">→ {upload.target_table}</span> : null}
        {upload.total_rows ? <span className="todo-rows">{upload.total_rows} {tr("行")}</span> : null}
        {upload.fail_rows ? <span className="todo-fail">{tr("失败")} {upload.fail_rows} {tr("行")}</span> : null}
      </div>
    </li>
  )
}

export default function DashboardPage() {
  const [summary, setSummary] = useState<DashboardSummary | null>(null)
  const [points, setPoints] = useState<TrendPoint[]>([])
  const [todos, setTodos] = useState<DashboardTodos | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  useEffect(() => {
    let cancelled = false
    void (async () => {
      // allSettled：一个接口失败也要把其余结果丢掉并统一报错，
      // 而不是留下「三个数字里两个是真的」这种半真看板
      const [summaryResult, trendResult, todosResult] = await Promise.allSettled([
        fetchDashboardSummary(),
        fetchDashboardTrend(TREND_DAYS),
        fetchDashboardTodos(),
      ])
      if (cancelled) return
      if (summaryResult.status === 'rejected') {
        setError(errorText(summaryResult.reason))
        setLoading(false)
        return
      }
      if (trendResult.status === 'rejected') {
        setError(errorText(trendResult.reason))
        setLoading(false)
        return
      }
      if (todosResult.status === 'rejected') {
        setError(errorText(todosResult.reason))
        setLoading(false)
        return
      }
      setSummary(summaryResult.value)
      setPoints(trendResult.value.points)
      setTodos(todosResult.value)
      setLoading(false)
    })()
    return () => {
      cancelled = true
    }
  }, [])

  if (loading) {
    return (
      <div className="admin-page">
        <div className="empty-state">{tr("正在加载…")}</div>
      </div>
    )
  }

  if (error || !summary || !todos) {
    return (
      <div className="admin-page">
        <div className="alert alert-error" role="alert">
          {error || tr("加载失败，请稍后重试")}
        </div>
      </div>
    )
  }

  const max = points.reduce((acc, p) => Math.max(acc, p.count), 0)

  return (
    <div className="admin-page">
      <div className="metric-grid">
        {METRICS.map((m) => (
          <div className="metric-card" key={m.key}>
            <div className="metric-label">{m.label}</div>
            <div className="metric-value">{summary[m.key]}</div>
          </div>
        ))}
      </div>
      <div className="panel-grid">
        <section className="admin-panel">
          <div className="admin-panel-header">{tr("近 7 日查询趋势")}</div>
          {points.length === 0 || max === 0 ? (
            <div className="empty-state">{tr("暂无数据")}</div>
          ) : (
            <div className="trend-chart" role="img" aria-label={tr("近 7 日查询趋势")}>
              {points.map((p) => (
                <div className="trend-col" key={p.date}>
                  <div className="trend-bar" title={`${p.date}：${p.count}`}>
                    <div className="trend-bar-fill" style={{ height: barHeight(p.count, max) }} />
                  </div>
                  <div className="trend-bar-label">{p.date.slice(5)}</div>
                </div>
              ))}
            </div>
          )}
        </section>
        <section className="admin-panel">
          <div className="admin-panel-header">{tr("待办事项")}</div>
          <TodoSection title={tr("待审批申请")} count={todos.pending_approvals.length}>
            <ul className="todo-list">
              {todos.pending_approvals.map((a) => (
                <ApplyItem key={a.id} apply={a} />
              ))}
            </ul>
          </TodoSection>
          <TodoSection title={tr("待确认上传")} count={todos.pending_uploads.length}>
            <ul className="todo-list">
              {todos.pending_uploads.map((u) => (
                <UploadItem key={u.id} upload={u} />
              ))}
            </ul>
          </TodoSection>
          <TodoSection title={tr("失败上传")} count={todos.failed_uploads.length}>
            <ul className="todo-list">
              {todos.failed_uploads.map((u) => (
                <UploadItem key={u.id} upload={u} />
              ))}
            </ul>
          </TodoSection>
        </section>
      </div>
    </div>
  )
}
