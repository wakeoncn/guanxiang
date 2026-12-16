/**
 * 审批中心（G2）：待审批收件箱 → 通过 / 驳回。
 *
 * 三条设计取舍：
 *  1. **名字由服务端给**：收件箱显示「张三 · 身份层级 · 三级组织 · 华东」，
 *     不是「用户 7 · 目标 3」。翻译在 app/approval/service.enrich_applies 里做一次，
 *     工作台与这里共用；前端再抄一份映射必然漂移。
 *  2. **通过就是授权**：身份申请通过后，服务端会在同一事务里把该用户的维度值
 *     规则同步为最新身份（只放宽）。页面必须把这句话摆在按钮旁边——审批人按的是
 *     「他能看到哪些数据」，不是一条流程记录。
 *  3. **驳回必须写理由**：申请人看不到理由就只能重复提交。通过可以不写。
 *     「列表未加载」与「没有待审批」也严格区分，前者不显示空态。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  approveApply,
  fetchPendingApplies,
  type ApprovalAction,
  type PendingApply,
} from '../api/admin'
import { tr } from '../i18n';

const ACTION_LABELS: Record<ApprovalAction, string> = {
  approve: tr("通过"),
  reject: tr("驳回"),
}

/** 申请范围：组织节点申请显示节点名，域与分类只有目标名 */
function scopeOf(item: PendingApply): string {
  return item.target_name
}

function time(value: string | null): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

export default function ApprovalsPage() {
  // null = 尚未取到（含加载失败）：不能与「取到了但没有待审批」混为一谈
  const [items, setItems] = useState<PendingApply[] | null>(null)
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState<{ item: PendingApply; action: ApprovalAction } | null>(
    null,
  )
  const [comment, setComment] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const result = await fetchPendingApplies()
      setItems(result.items)
      setError('')
    } catch (e) {
      setItems(null)
      setError(e instanceof Error && e.message ? e.message : tr("加载待审批列表失败，请稍后重试"))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load()
  }, [load])

  const startDecision = (item: PendingApply, action: ApprovalAction) => {
    setPending({ item, action })
    setComment('')
    setError('')
    setMessage('')
  }

  const cancelDecision = () => {
    setPending(null)
    setComment('')
  }

  const submit = async () => {
    if (!pending) return
    const { item, action } = pending
    const reason = comment.trim()
    if (action === 'reject' && !reason) {
      setError(tr("驳回必须填写理由，申请人需要知道哪里不符合要求"))
      return
    }
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const result = await approveApply(item.apply_no, action, reason || null)
      const who = item.user_name ?? `用户 ${item.user_id}`
      setMessage(
        result.status === 'approved'
          ? `已通过申请：${item.apply_no}（${who}）—— 该用户的行级权限已按最新身份同步`
          : `已驳回申请：${item.apply_no}（${who}）`,
      )
      cancelDecision()
      await load()
    } catch (e) {
      // 409/404/403 的中文原因由服务端给出（如「申请已处理：approved」），原样透出
      setError(e instanceof Error && e.message ? e.message : tr("审批失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const rows = items ?? []

  return (
    <div className="admin-page">
      {pending ? (
        <section className="admin-panel" aria-label={tr("审批确认")}>
          <div className="admin-panel-header">
            {ACTION_LABELS[pending.action]}{tr("申请：")}{pending.item.apply_no}
          </div>
          <div className="panel-form">
            <div className="panel-note">
              {tr("申请人")} {pending.item.user_name ?? `用户 ${pending.item.user_id}`} ·{' '}
              {pending.item.apply_type_name} · {scopeOf(pending.item)}
            </div>
            <div className="panel-note">
              {pending.action === 'approve'
                ? tr("通过后立即生效：该用户的行级可见范围按最新身份同步（只放宽，不删除管理员已配的值）。")
                : tr("驳回不改变任何权限，理由会留档。")}
            </div>
            <label className="field">
              <span>{pending.action === 'reject' ? tr("驳回理由（必填）") : tr("审批意见（可选）")}</span>
              <textarea
                className="input"
                aria-label={tr("审批意见")}
                rows={3}
                value={comment}
                onChange={(e) => setComment(e.target.value)}
              />
            </label>
            <div className="form-actions">
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void submit()}
              >
                {tr("确认")}{ACTION_LABELS[pending.action]}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={busy}
                onClick={cancelDecision}
              >
                {tr("取消")}
              </button>
            </div>
          </div>
        </section>
      ) : null}

      <section className="admin-panel">
        <div className="admin-panel-header">
          <span>{tr("待审批申请（")}{items === null ? '—' : rows.length}）</span>
          <button type="button" className="btn" onClick={() => void load()}>
            {tr("刷新")}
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

        <table className="admin-table">
          <thead>
            <tr>
              <th>{tr("申请单号")}</th>
              <th>{tr("申请人")}</th>
              <th>{tr("申请类型")}</th>
              <th>{tr("申请范围")}</th>
              <th>{tr("申请理由")}</th>
              <th>{tr("申请时间")}</th>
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
                  <div className="empty-state">{tr("待审批列表未加载，请查看上方提示后重试")}</div>
                </td>
              </tr>
            ) : rows.length === 0 ? (
              <tr>
                <td colSpan={7}>
                  <div className="empty-state">{tr("暂无待审批申请")}</div>
                </td>
              </tr>
            ) : (
              rows.map((item) => (
                <tr key={item.id}>
                  <td>{item.apply_no}</td>
                  <td>
                    {item.user_name ?? `用户 ${item.user_id}`}
                    <div className="cell-sub">ID {item.user_id}</div>
                  </td>
                  <td>{item.apply_type_name}</td>
                  <td>{scopeOf(item)}</td>
                  <td>{item.reason ?? '—'}</td>
                  <td>{time(item.apply_time)}</td>
                  <td className="row-actions">
                    <button
                      type="button"
                      className="btn btn-primary"
                      aria-label={`通过${item.apply_no}`}
                      disabled={busy}
                      onClick={() => startDecision(item, 'approve')}
                    >
                      {tr("通过")}
                    </button>
                    <button
                      type="button"
                      className="btn btn-ghost"
                      aria-label={`驳回${item.apply_no}`}
                      disabled={busy}
                      onClick={() => startDecision(item, 'reject')}
                    >
                      {tr("驳回")}
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </section>
    </div>
  )
}
