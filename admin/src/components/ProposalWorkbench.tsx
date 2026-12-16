/**
 * 提案审批工作台（G3-2d）：AI 提的元数据在这里被人过一遍。
 *
 * 五条规矩：
 *  1. **采纳是唯一会改变问数的动作**。按钮旁边必须写清这一点——审批人按的不是
 *     「确认一条记录」，而是「这批表从此可以被问数」。
 *  2. **采纳失败 = 提案仍待审批**：服务层整体回滚，页面照原样显示 422 的中文原因，
 *     不能把失败渲染成「已采纳」。
 *  3. **批量采纳遇到失败就停**：一条失败通常意味着系统性问题（数据源连不上），
 *     继续跑只会把同一条错误重复 N 遍。停下来并如实报告「其后 N 条未处理」。
 *  4. **低置信只提示，不阻断**：阈值是提醒，不是规则。
 *  5. **建表提案要把「AI 写的 DDL」与「服务端会执行的语句」并列**：让「AI 写的
 *     SQL 不执行」这条规矩看得见，而不是只写在文档里。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  approveMetaProposal,
  editMetaProposal,
  fetchDdlPreview,
  fetchMetaProposals,
  fetchProposalCounts,
  rejectMetaProposal,
  type ApplySummary,
  type DdlPreview,
  type MetaProposal,
  type ProposalCounts,
  type ProposalKind,
  type ProposalStatus,
} from '../api/admin'
import { tr } from '../i18n';

const STATUS_TONES: Record<string, string> = {
  pending: 'warn',
  approved: 'ok',
  rejected: 'err',
}

const COUNT_LABELS: Record<string, string> = {
  columns: tr("列"),
  metrics: tr("指标"),
  synonyms: tr("同义词"),
  relations: tr("表关系"),
  dimensions: tr("权限维度"),
  mappings: tr("上传列映射"),
}

function time(value: string | null): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

function asText(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'number' || typeof value === 'boolean') return String(value)
  return ''
}

/** 提案内容来自 AI 或管理员手改，字段随时可能是任意类型——一律当不可信数据读 */
function asList(payload: Record<string, unknown>, key: string): Array<Record<string, unknown>> {
  const value = payload[key]
  if (!Array.isArray(value)) return []
  return value.filter(
    (item): item is Record<string, unknown> => typeof item === 'object' && item !== null,
  )
}

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {}
}

function updateAt(
  payload: Record<string, unknown>,
  key: string,
  index: number,
  field: string,
  value: string,
): Record<string, unknown> {
  const items = asList(payload, key).map((item, i) =>
    i === index ? { ...item, [field]: value } : item,
  )
  return { ...payload, [key]: items }
}

function updateTableField(
  payload: Record<string, unknown>,
  field: string,
  value: string,
): Record<string, unknown> {
  return { ...payload, table: { ...asRecord(payload.table), [field]: value } }
}

/**
 * 改建表提案的列名，并同步改写指向它的文件列映射。
 *
 * 不同步的话映射会指向一个已经不存在的列——服务端注册上传路由时会把它过滤掉，
 * 于是「管理员改了列名」的后果是「上传时这一列静默丢失」。
 */
export function renameDesignColumn(
  payload: Record<string, unknown>,
  index: number,
  next: string,
): Record<string, unknown> {
  const columns = asList(payload, 'columns')
  const current = asText(columns[index]?.column_name)
  const updated = updateAt(payload, 'columns', index, 'column_name', next)
  const mapping = payload.column_mapping
  if (!current || current === next || typeof mapping !== 'object' || mapping === null) {
    return updated
  }
  const rewritten: Record<string, unknown> = {}
  for (const [header, target] of Object.entries(mapping as Record<string, unknown>)) {
    rewritten[header] = target === current ? next : target
  }
  return { ...updated, column_mapping: rewritten }
}

/** 置信度展示：服务端只给数值与 low_confidence 标记，百分比是显示问题 */
function confidenceText(item: MetaProposal): string {
  if (item.confidence === null) return tr("AI 未给出置信度")
  return `置信度 ${Math.round(item.confidence * 100)}%`
}

function countLabel(key: string, value: number): string {
  if (key === 'route_created') return value ? tr("上传路由：已创建") : tr("上传路由：已存在")
  return `${COUNT_LABELS[key] ?? key} ${value}`
}

export default function ProposalWorkbench({ canApprove }: { canApprove: boolean }) {
  // null = 尚未取到（含加载失败）：与「取到了但没有提案」严格区分
  const [items, setItems] = useState<MetaProposal[] | null>(null)
  const [counts, setCounts] = useState<ProposalCounts | null>(null)
  const [status, setStatus] = useState<ProposalStatus | ''>('pending')
  const [kind, setKind] = useState<ProposalKind | ''>('')
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [selected, setSelected] = useState<MetaProposal | null>(null)
  const [draft, setDraft] = useState<Record<string, unknown> | null>(null)
  const [preview, setPreview] = useState<DdlPreview | null>(null)
  const [rejecting, setRejecting] = useState(false)
  const [reason, setReason] = useState('')
  const [applied, setApplied] = useState<ApplySummary | null>(null)
  const [checked, setChecked] = useState<number[]>([])
  const [batchNote, setBatchNote] = useState('')

  const load = useCallback(async (nextStatus: ProposalStatus | '', nextKind: ProposalKind | '') => {
    setLoading(true)
    try {
      const [page, tally] = await Promise.all([
        fetchMetaProposals({ status: nextStatus, kind: nextKind }),
        fetchProposalCounts(),
      ])
      setItems(page.items)
      setCounts(tally)
      setError('')
    } catch (e) {
      setItems(null)
      setError(e instanceof Error && e.message ? e.message : tr("加载提案失败，请稍后重试"))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load(status, kind)
  }, [kind, load, status])

  const refresh = () => load(status, kind)

  const open = async (item: MetaProposal) => {
    setSelected(item)
    setDraft(item.edited_payload ?? item.payload)
    setPreview(null)
    setRejecting(false)
    setReason('')
    setApplied(null)
    setError('')
    setMessage('')
    if (item.kind === 'table_design' && canApprove) {
      try {
        setPreview(await fetchDdlPreview(item.id))
      } catch (e) {
        setError(e instanceof Error && e.message ? e.message : tr("加载 DDL 对照失败"))
      }
    }
  }

  const close = () => {
    setSelected(null)
    setDraft(null)
    setPreview(null)
    setRejecting(false)
    setApplied(null)
  }

  const dirty =
    selected !== null &&
    draft !== null &&
    JSON.stringify(draft) !== JSON.stringify(selected.edited_payload ?? selected.payload)

  const save = async () => {
    if (!selected || !draft) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const updated = await editMetaProposal(selected.id, draft)
      setSelected(updated)
      setDraft(updated.edited_payload ?? updated.payload)
      setMessage(tr("已保存修改。生效时以修改后的内容为准（人的判断高于模型）。"))
      await refresh()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("保存提案失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const approve = async (item: MetaProposal) => {
    setBusy(true)
    setError('')
    setMessage('')
    setBatchNote('')
    try {
      const summary = await approveMetaProposal(item.id)
      setApplied(summary)
      setMessage(`已采纳：${summary.target_table}。这批元数据已生效，问数链路立即可见。`)
      await refresh()
    } catch (e) {
      // 生效失败时提案仍是待审批（服务层整体回滚），原样透出 422 的中文原因
      setError(
        (e instanceof Error && e.message ? e.message : tr("采纳失败，请稍后重试")) +
          tr("（提案仍为待审批，可修改后重试）"),
      )
    } finally {
      setBusy(false)
    }
  }

  const reject = async () => {
    if (!selected) return
    const text = reason.trim()
    if (!text) {
      setError(tr("驳回必须填写理由：三个月后回头看「为什么没要这张表」，只有理由能回答"))
      return
    }
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const updated = await rejectMetaProposal(selected.id, text)
      setMessage(`已驳回：${updated.target_table}`)
      close()
      await refresh()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("驳回失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const batchApprove = async () => {
    const targets = (items ?? []).filter(
      (item) => checked.includes(item.id) && item.status === 'pending',
    )
    if (targets.length === 0) return
    setBusy(true)
    setError('')
    setMessage('')
    setBatchNote('')
    const done: string[] = []
    const left: number[] = []
    try {
      for (let index = 0; index < targets.length; index += 1) {
        const item = targets[index]
        if (!item) continue
        try {
          await approveMetaProposal(item.id)
          done.push(item.target_table)
        } catch (e) {
          const why = e instanceof Error && e.message ? e.message : tr("未知原因")
          // 未处理的留在勾选里：管理员改完原因就能接着跑，不用重新挑一遍
          left.push(...targets.slice(index).map((rest) => rest.id))
          setBatchNote(
            `批量采纳在「${item.target_table}」处停止：${why}。` +
              (targets.length - index - 1 > 0
                ? `其后 ${targets.length - index - 1} 条未处理——一条失败通常是` +
                  tr("数据源或配置的问题，继续跑只会把同一条错误重复一遍。")
                : tr("已处理到最后一条。")),
          )
          break
        }
      }
      if (done.length > 0) {
        setMessage(`已采纳 ${done.length} 条：${done.join('、')}`)
      }
      setChecked(left)
      await refresh()
    } finally {
      setBusy(false)
    }
  }

  const rows = items ?? []
  const pendingChecked = rows.filter(
    (item) => checked.includes(item.id) && item.status === 'pending',
  )
  const columns = asList(draft ?? {}, 'columns')
  const mapping = asRecord((draft ?? {}).column_mapping)

  return (
    <section className="admin-panel">
      <div className="admin-panel-header">
        <span>
          {tr("提案审批")}
          {counts
            ? `（待审批 ${counts.pending} · 已采纳 ${counts.approved} · 已驳回 ${counts.rejected}）`
            : ''}
        </span>
        <button type="button" className="btn" onClick={() => void refresh()}>
          {tr("刷新")}
        </button>
      </div>

      {!canApprove ? (
        <div className="panel-note">
          {tr("当前角色只能查看提案：发起提取与审批采纳是两拨人（采纳会改变问数的可见数据）。\n          采纳、驳回与修改需要业务管理员或系统管理员。")}
        </div>
      ) : null}

      {error ? (
        <div className="alert alert-error alert-action" role="alert">
          <span>{error}</span>
          {items === null && !loading ? (
            <button type="button" className="btn btn-ghost" onClick={() => void refresh()}>
              {tr("重试")}
            </button>
          ) : null}
        </div>
      ) : null}
      {batchNote ? <div className="alert alert-error">{batchNote}</div> : null}
      {message ? <div className="alert">{message}</div> : null}

      {applied ? (
        <div className="panel-form" aria-label={tr("生效明细")}>
          <div className="field-row">
            <span className="chip">{tr("目标表")} {applied.target_table}</span>
            {Object.entries(applied.counts).map(([key, value]) => (
              <span className="chip" key={key}>
                {countLabel(key, value)}
              </span>
            ))}
          </div>
          {(applied.warnings ?? []).map((text, index) => (
            <div className="alert" key={`warn-${index}`}>
              {tr("注意：")}{text}
            </div>
          ))}
          <div className="panel-note">
            {tr("以上是服务端实际写入的条数；被丢弃的列与指标会在注意项里列出。")}
          </div>
        </div>
      ) : null}

      <div className="table-toolbar">
        <label className="field field-inline">
          <span>{tr("状态")}</span>
          <select
            className="input"
            aria-label={tr("状态筛选")}
            value={status}
            onChange={(e) => setStatus(e.target.value as ProposalStatus | '')}
          >
            <option value="">{tr("全部状态")}</option>
            <option value="pending">{tr("待审批")}</option>
            <option value="approved">{tr("已采纳")}</option>
            <option value="rejected">{tr("已驳回")}</option>
          </select>
        </label>
        <label className="field field-inline">
          <span>{tr("类型")}</span>
          <select
            className="input"
            aria-label={tr("类型筛选")}
            value={kind}
            onChange={(e) => setKind(e.target.value as ProposalKind | '')}
          >
            <option value="">{tr("全部类型")}</option>
            <option value="table_semantics">{tr("表语义提案")}</option>
            <option value="table_design">{tr("建表设计提案")}</option>
          </select>
        </label>
        {canApprove && pendingChecked.length > 0 ? (
          <>
            <span className="chip">{tr("已选")} {pendingChecked.length} {tr("条待审批")}</span>
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => void batchApprove()}
            >
              {tr("批量采纳")}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              disabled={busy}
              onClick={() => setChecked([])}
            >
              {tr("清除选择")}
            </button>
          </>
        ) : null}
      </div>

      <table className="admin-table" aria-label={tr("元数据提案")}>
        <thead>
          <tr>
            {canApprove ? <th>{tr("选择")}</th> : null}
            <th>{tr("目标表")}</th>
            <th>{tr("类型")}</th>
            <th>{tr("置信度")}</th>
            <th>{tr("状态")}</th>
            <th>{tr("提交时间")}</th>
            <th>{tr("操作")}</th>
          </tr>
        </thead>
        <tbody>
          {loading ? (
            <tr>
              <td colSpan={canApprove ? 7 : 6}>
                <div className="empty-state">{tr("正在加载…")}</div>
              </td>
            </tr>
          ) : items === null ? (
            <tr>
              <td colSpan={canApprove ? 7 : 6}>
                <div className="empty-state">{tr("提案未加载，请查看上方提示后重试")}</div>
              </td>
            </tr>
          ) : rows.length === 0 ? (
            <tr>
              <td colSpan={canApprove ? 7 : 6}>
                <div className="empty-state">{tr("当前筛选条件下没有提案")}</div>
              </td>
            </tr>
          ) : (
            rows.map((item) => (
              <tr key={item.id}>
                {canApprove ? (
                  <td>
                    <input
                      type="checkbox"
                      aria-label={`选择${item.target_table}`}
                      disabled={item.status !== 'pending'}
                      checked={checked.includes(item.id)}
                      onChange={() =>
                        setChecked((prev) =>
                          prev.includes(item.id)
                            ? prev.filter((id) => id !== item.id)
                            : [...prev, item.id],
                        )
                      }
                    />
                  </td>
                ) : null}
                <td>
                  {item.target_table}
                  <div className="cell-sub">
                    #{item.id}
                    {item.edited ? tr(" · 已修改") : ''}
                  </div>
                </td>
                <td>{item.kind_name}</td>
                <td>
                  {confidenceText(item)}
                  {item.low_confidence === 1 ? (
                    <div>
                      <span className="status-tag warn">{tr("低置信，请重点核对")}</span>
                    </div>
                  ) : null}
                </td>
                <td>
                  <span className={`status-tag ${STATUS_TONES[item.status] ?? ''}`.trim()}>
                    {item.status_name}
                  </span>
                  {item.reject_reason ? (
                    <div className="cell-sub">{tr("驳回理由：")}{item.reject_reason}</div>
                  ) : null}
                </td>
                <td>{time(item.created_at)}</td>
                <td className="row-actions">
                  <button
                    type="button"
                    className="btn"
                    aria-label={`查看${item.target_table}`}
                    onClick={() => void open(item)}
                  >
                    {item.status === 'pending' && canApprove ? tr("查看 / 编辑") : tr("查看")}
                  </button>
                </td>
              </tr>
            ))
          )}
        </tbody>
      </table>

      {selected && draft ? (
        <div className="panel-form" aria-label={tr("提案详情")}>
          <div className="admin-panel-header">
            <span>
              {selected.target_table}
              <span className={`status-tag ${STATUS_TONES[selected.status] ?? ''}`.trim()}>
                {selected.status_name}
              </span>
            </span>
            <button type="button" className="btn btn-ghost" onClick={close}>
              {tr("关闭")}
            </button>
          </div>
          <div className="field-row">
            <span className="chip">{selected.kind_name}</span>
            <span className="chip">{confidenceText(selected)}</span>
            {selected.edited ? <span className="chip">{tr("已由管理员修改")}</span> : null}
            <span className="chip">{tr("数据源")} {selected.datasource_id ?? '—'}</span>
            <span className="chip">{tr("数据域")} {selected.domain_id ?? '—'}</span>
          </div>
          {selected.low_confidence === 1 ? (
            <div className="alert alert-error">
              {tr("AI 对这张表的判断置信度较低：请逐列核对后再采纳，认不出的列直接删掉。")}
            </div>
          ) : null}

          {selected.kind === 'table_design' ? (
            <>
              <div className="panel-note">
                {tr("表名以提案的目标表名")} <strong>{selected.target_table}</strong> {tr("为准；\n                采纳时会在数据源里新建这张表并登记上传路由，表已存在则拒绝。")}
              </div>
              {preview ? (
                <div className="panel-form" aria-label={tr("DDL 对照")}>
                  <div className="field">
                    <span>{tr("AI 写的 DDL（草案，不会被执行）")}</span>
                    <div className="sql-cell">{preview.draft ?? tr("（AI 未给出 DDL）")}</div>
                  </div>
                  <div className="field">
                    <span>{tr("服务端将执行的语句（按校验过的列清单重建）")}</span>
                    <div className="sql-cell">{preview.rebuilt ?? '—'}</div>
                  </div>
                  <div className="panel-note">
                    {preview.error
                      ? `当前列清单无法生成建表语句：${preview.error}`
                      : preview.same
                        ? tr("两者语义一致（注释与排版差异已忽略）。")
                        : tr("两者不一致——执行的以上面那条重建语句为准。")}
                  </div>
                </div>
              ) : null}
            </>
          ) : null}

          <table className="admin-table" aria-label={tr("列清单")}>
            <thead>
              <tr>
                <th>{tr("列名")}</th>
                {selected.kind === 'table_design' ? <th>{tr("类型")}</th> : null}
                <th>{tr("中文说明")}</th>
                {selected.kind === 'table_semantics' ? <th>{tr("语义")}</th> : null}
              </tr>
            </thead>
            <tbody>
              {columns.length === 0 ? (
                <tr>
                  <td colSpan={4}>
                    <div className="empty-state">{tr("提案里没有列定义")}</div>
                  </td>
                </tr>
              ) : (
                columns.map((column, index) => (
                  <tr key={`${asText(column.column_name)}-${index}`}>
                    <td>
                      {canApprove && selected.status === 'pending' ? (
                        <input
                          className="input"
                          aria-label={`列名${index}`}
                          value={asText(column.column_name)}
                          onChange={(e) =>
                            setDraft(
                              selected.kind === 'table_design'
                                ? renameDesignColumn(draft, index, e.target.value)
                                : updateAt(draft, 'columns', index, 'column_name', e.target.value),
                            )
                          }
                        />
                      ) : (
                        asText(column.column_name)
                      )}
                      {selected.kind === 'table_design' &&
                      Object.values(mapping).includes(asText(column.column_name)) ? (
                        <div className="cell-sub">
                          {tr("文件列：")}
                          {Object.entries(mapping)
                            .filter(([, target]) => target === asText(column.column_name))
                            .map(([header]) => header)
                            .join('、')}
                        </div>
                      ) : null}
                    </td>
                    {selected.kind === 'table_design' ? (
                      <td>
                        {canApprove && selected.status === 'pending' ? (
                          <input
                            className="input"
                            aria-label={`类型${index}`}
                            value={asText(column.data_type)}
                            onChange={(e) =>
                              setDraft(
                                updateAt(draft, 'columns', index, 'data_type', e.target.value),
                              )
                            }
                          />
                        ) : (
                          asText(column.data_type)
                        )}
                      </td>
                    ) : null}
                    <td>
                      {canApprove && selected.status === 'pending' ? (
                        <input
                          className="input"
                          aria-label={`说明${index}`}
                          value={asText(column.column_comment)}
                          onChange={(e) =>
                            setDraft(
                              updateAt(
                                draft,
                                'columns',
                                index,
                                'column_comment',
                                e.target.value,
                              ),
                            )
                          }
                        />
                      ) : (
                        asText(column.column_comment) || '—'
                      )}
                    </td>
                    {selected.kind === 'table_semantics' ? (
                      <td>
                        {canApprove && selected.status === 'pending' ? (
                          <input
                            className="input"
                            aria-label={`语义${index}`}
                            value={asText(column.semantics)}
                            onChange={(e) =>
                              setDraft(
                                updateAt(draft, 'columns', index, 'semantics', e.target.value),
                              )
                            }
                          />
                        ) : (
                          asText(column.semantics) || '—'
                        )}
                      </td>
                    ) : null}
                  </tr>
                ))
              )}
            </tbody>
          </table>

          {selected.kind === 'table_semantics' ? (
            <>
              <div className="field-row">
                <label className="field field-inline">
                  <span>{tr("业务名")}</span>
                  <input
                    className="input"
                    aria-label={tr("业务名")}
                    disabled={!canApprove || selected.status !== 'pending'}
                    value={asText(asRecord(draft.table).business_name)}
                    onChange={(e) => setDraft(updateTableField(draft, 'business_name', e.target.value))}
                  />
                </label>
                <label className="field field-inline">
                  <span>{tr("一句话说明")}</span>
                  <input
                    className="input"
                    aria-label={tr("一句话说明")}
                    disabled={!canApprove || selected.status !== 'pending'}
                    value={asText(asRecord(draft.table).description)}
                    onChange={(e) => setDraft(updateTableField(draft, 'description', e.target.value))}
                  />
                </label>
              </div>

              <div className="panel-note">
                {tr("指标（")}{asList(draft, 'metrics').length}{tr("）· 维度候选（")}
                {asList(draft, 'dimensions').length}{tr("）· 同义词（")}
                {asList(draft, 'synonyms').length}{tr("）· 表关系（")}
                {asList(draft, 'relations').length}）
              </div>
              <ul className="todo-list">
                {asList(draft, 'metrics').map((metric, index) => (
                  <li className="todo-item" key={`metric-${index}`}>
                    <div className="todo-main">
                      <span className="todo-title">
                        {asText(metric.metric_name) || tr("（未命名指标）")}
                      </span>
                      <span className="cell-sub">
                        {asText(metric.column_name) ? `列 ${asText(metric.column_name)}` : tr("未指定列")}
                      </span>
                    </div>
                    <div className="todo-meta">
                      {asText(metric.definition) ? (
                        <span>{tr("口径：")}{asText(metric.definition)}</span>
                      ) : (
                        <span className="status-tag err">
                          {tr("没有口径，采纳时不会写入语义层")}
                        </span>
                      )}
                    </div>
                  </li>
                ))}
                {asList(draft, 'dimensions').map((dimension, index) => (
                  <li className="todo-item" key={`dim-${index}`}>
                    <div className="todo-main">
                      <span className="todo-title">
                        {asText(dimension.dimension_name) || asText(dimension.dimension_key)}
                      </span>
                      <span className="cell-sub">{tr("列")} {asText(dimension.column_name)}</span>
                    </div>
                    <div className="todo-meta">
                      <span>
                        {tr("采纳后登记为权限维度候选，不开启强管控：要收紧可见范围得另外去权限规则页配置")}
                      </span>
                    </div>
                  </li>
                ))}
              </ul>
            </>
          ) : null}

          {canApprove && selected.status === 'pending' ? (
            <div className="form-actions">
              <button
                type="button"
                className="btn"
                disabled={busy || !dirty}
                onClick={() => void save()}
              >
                {dirty ? tr("保存修改") : tr("无未保存的修改")}
              </button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={busy}
                onClick={() => void approve(selected)}
              >
                {tr("采纳并生效")}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={busy}
                onClick={() => setRejecting((v) => !v)}
              >
                {tr("驳回")}
              </button>
            </div>
          ) : null}

          {rejecting ? (
            <div className="panel-form" aria-label={tr("驳回确认")}>
              <div className="alert alert-error">
                {tr("驳回不改动语义层与权限，理由会留档（申请人看不到理由就只能重复提交）。")}
              </div>
              <label className="field">
                <span>{tr("驳回理由（必填）")}</span>
                <textarea
                  className="input"
                  aria-label={tr("驳回理由")}
                  rows={3}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </label>
              <div className="form-actions">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={busy}
                  onClick={() => void reject()}
                >
                  {tr("确认驳回")}
                </button>
                <button
                  type="button"
                  className="btn btn-ghost"
                  disabled={busy}
                  onClick={() => setRejecting(false)}
                >
                  {tr("取消")}
                </button>
              </div>
            </div>
          ) : null}

          {canApprove && selected.status === 'pending' ? (
            <div className="panel-note">
              {tr("采纳会把这批元数据写进语义层，此后这些表立即进入问数可见范围；\n              生效是原子的：中途失败则整体回滚，提案仍是待审批。")}
            </div>
          ) : null}
        </div>
      ) : null}
    </section>
  )
}
