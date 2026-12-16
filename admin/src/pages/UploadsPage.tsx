/**
 * 数据上传页（G4-2）：预检 → 确认写入 → 批次管理/回滚。
 *
 * 三条与后端行为对齐的规矩：
 *  1. **预检不写库**：页面上「预检」和「确认写入」是两个按钮、两句话，
 *     不会让人以为自己已经导完了。
 *  2. **能否回滚由服务端给**（`rollbackable`）：upsert 批次同样是 success，
 *     但它覆盖了原值、回滚不回去——按 status 自己猜就会给出一个必然失败的按钮。
 *  3. **动手前说清后果**：回滚/删除都要二次确认，确认条写明会删哪些行、
 *     删了能不能恢复。
 */
import { useCallback, useEffect, useState, type ChangeEvent } from 'react'
import {
  confirmUpload,
  deleteBatchRecord,
  fetchBatches,
  rollbackBatch,
  uploadFile,
  type ImportBatch,
  type UploadConfirmResult,
  type UploadReport,
} from '../api/admin'
import { tr } from '../i18n';

function message(e: unknown, fallback: string): string {
  return e instanceof Error && e.message ? e.message : fallback
}

function cell(value: string | number | null | undefined): string {
  return value === null || value === undefined || value === '' ? '—' : String(value)
}

function time(value: string | null): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

function statusClass(batch: ImportBatch): string {
  if (batch.status === 'success') return 'status-tag ok'
  if (batch.status === 'partial') return 'status-tag warn'
  if (batch.status === 'failed') return 'status-tag err'
  return 'status-tag'
}

/** 待执行的危险动作：先展示后果，点确认才发请求 */
type PendingAction = { kind: 'rollback' | 'delete'; batch: ImportBatch }

export default function UploadsPage() {
  const [file, setFile] = useState<File | null>(null)
  const [report, setReport] = useState<UploadReport | null>(null)
  const [confirmed, setConfirmed] = useState<UploadConfirmResult | null>(null)
  const [uploading, setUploading] = useState(false)
  const [confirming, setConfirming] = useState(false)
  const [error, setError] = useState('')

  // null = 尚未加载（含失败）：与「一条批次都没有」严格区分
  const [batches, setBatches] = useState<ImportBatch[] | null>(null)
  const [listError, setListError] = useState('')
  const [loading, setLoading] = useState(true)
  const [notice, setNotice] = useState('')
  const [pending, setPending] = useState<PendingAction | null>(null)
  const [acting, setActing] = useState(false)

  const loadBatches = useCallback(async () => {
    setLoading(true)
    setListError('')
    try {
      setBatches((await fetchBatches()).items)
    } catch (e) {
      setBatches(null)
      setListError(message(e, tr("加载入库批次失败，请稍后重试")))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void loadBatches()
  }, [loadBatches])

  const pick = (e: ChangeEvent<HTMLInputElement>) => {
    // 换了文件就把上一份的结论清掉：留着旧报告会让人以为新文件也预检过了
    setFile(e.target.files?.[0] ?? null)
    setReport(null)
    setConfirmed(null)
    setError('')
    setNotice('')
  }

  const doPreview = async () => {
    if (!file) return
    setUploading(true)
    setError('')
    setNotice('')
    setConfirmed(null)
    try {
      setReport(await uploadFile(file))
    } catch (e) {
      setReport(null)
      setError(message(e, tr("预检失败，请稍后重试")))
    } finally {
      setUploading(false)
    }
  }

  const doConfirm = async () => {
    if (!report) return
    setConfirming(true)
    setError('')
    try {
      const result = await confirmUpload(report.upload_no)
      setConfirmed(result)
      // 预检报告已经没意义了：这份文件已落库，留着「确认写入」再点一次会再写一批
      setReport(null)
      setFile(null)
      void loadBatches()
    } catch (e) {
      setError(message(e, tr("确认写入失败，请稍后重试")))
    } finally {
      setConfirming(false)
    }
  }

  const runPending = async () => {
    if (!pending) return
    setActing(true)
    setError('')
    setNotice('')
    try {
      if (pending.kind === 'rollback') {
        const result = await rollbackBatch(pending.batch.batch_no)
        setNotice(`已回滚 ${result.rolled_back_rows} 行`)
      } else {
        await deleteBatchRecord(pending.batch.batch_no)
        setNotice(`已删除批次记录 ${pending.batch.batch_no}`)
      }
      setPending(null)
      void loadBatches()
    } catch (e) {
      setError(message(e, tr("操作失败，请稍后重试")))
    } finally {
      setActing(false)
    }
  }

  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="admin-panel-header">{tr("数据上传")}</div>
        <div className="panel-note">
          {tr("预检只读业务库、不做任何写入；确认后才会整批写入并生成入库批次号。\n          维度表走「存在即更新」，会覆盖原值且不可回滚。")}
        </div>

        <div className="panel-form">
          <div className="field-row">
            <label className="field field-inline">
              <span>{tr("上传文件")}</span>
              <input
                className="input"
                type="file"
                accept=".xlsx,.xls,.csv"
                aria-label={tr("选择文件")}
                onChange={pick}
              />
            </label>
            <button
              type="button"
              className="btn btn-primary"
              disabled={!file || uploading}
              onClick={() => void doPreview()}
            >
              {uploading ? tr("正在预检…") : tr("预检")}
            </button>
          </div>
          <div className="panel-note">{tr("支持 .xlsx / .xls / .csv，单个文件不超过 100MB。")}</div>
        </div>

        {error ? (
          <div className="alert alert-error" role="alert">
            {error}
          </div>
        ) : null}
        {notice ? <div className="alert">{notice}</div> : null}

        {report ? (
          <div className="panel-form" aria-label={tr("预检结果")}>
            <div className="form-actions">
              <span>{tr("预检结果（尚未写入）")}</span>
              <button
                type="button"
                className="btn btn-primary"
                disabled={confirming}
                onClick={() => void doConfirm()}
              >
                {confirming ? tr("正在写入…") : tr("确认写入")}
              </button>
            </div>
            <div className="field-row">
              <div className="field">
                <span>{tr("目标表")}</span>
                <strong>{cell(report.target_table)}</strong>
              </div>
              <div className="field">
                <span>{tr("上传类型")}</span>
                <strong>{cell(report.upload_type)}</strong>
              </div>
              <div className="field">
                <span>{tr("识别置信度")}</span>
                <strong>{tr("置信度")} {Math.round(report.confidence * 100)}%</strong>
              </div>
              <div className="field">
                <span>{tr("合计行数")}</span>
                <strong>{tr("合计")} {report.quality.total_rows} {tr("行")}</strong>
              </div>
              <div className="field">
                <span>{tr("错误数")}</span>
                <strong>{report.quality.error_count} {tr("处")}</strong>
              </div>
            </div>
            <div className="panel-note">{report.quality.summary}</div>
            {report.needs_confirm ? (
              <div className="alert">
                {tr("识别置信度未达自动阈值，需要人工核对目标表后再确认写入。")}
              </div>
            ) : null}
            {report.duplicate.hit_count > 0 ? (
              <div className="alert alert-warn">
                {tr("抽样命中")} {report.duplicate.hit_count} {tr("行已在库，确认前请核实是否重复导入。")}
              </div>
            ) : null}

            {report.columns.length > 0 ? (
              <table className="admin-table" aria-label={tr("列画像")}>
                <thead>
                  <tr>
                    <th>{tr("文件列")}</th>
                    <th>{tr("库内列")}</th>
                    <th>{tr("类型")}</th>
                    <th>{tr("空值率")}</th>
                    <th>{tr("唯一值")}</th>
                    <th>{tr("示例值")}</th>
                  </tr>
                </thead>
                <tbody>
                  {report.columns.map((column) => (
                    <tr key={column.file_column}>
                      <td>{column.file_column}</td>
                      <td>{cell(column.db_column)}</td>
                      <td>{cell(column.data_type)}</td>
                      <td>{(column.null_rate * 100).toFixed(1)}%</td>
                      <td>{column.unique_count}</td>
                      <td className="cell-sub">{column.samples.join('、') || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : null}
          </div>
        ) : null}

        {confirmed ? (
          <div className="panel-form" aria-label={tr("写入结果")}>
            <div className="form-actions">
              <span>{tr("写入完成")}</span>
            </div>
            <div className="panel-note">
              {tr("批次")} {confirmed.batch_no} {tr("· 目标表")} {confirmed.target_table}
            </div>
            <div className="panel-note">
              {confirmed.mode === 'upsert'
                ? `存在即更新：新建 ${confirmed.inserted_rows} 行、更新 ${confirmed.updated_rows} 行（更新会覆盖原值，不可回滚）。`
                : `本次写入 ${confirmed.success_rows} 行（失败 ${confirmed.fail_rows} 行），可按批次回滚。`}
            </div>
          </div>
        ) : null}
      </section>

      <section className="admin-panel">
        <div className="admin-panel-header">
          <span>{tr("入库批次")}</span>
          <button
            type="button"
            className="btn btn-ghost"
            disabled={loading}
            onClick={() => void loadBatches()}
          >
            {tr("刷新")}
          </button>
        </div>

        {listError ? (
          <div className="alert alert-error alert-action" role="alert">
            <span>{listError}</span>
            <button type="button" className="btn btn-ghost" onClick={() => void loadBatches()}>
              {tr("重试")}
            </button>
          </div>
        ) : null}

        {pending ? (
          <div className="alert alert-error alert-action" role="alert">
            <span>
              {pending.kind === 'rollback'
                ? `确定回滚批次 ${pending.batch.batch_no}？将从 ${pending.batch.target_table} 删除本批写入的 ${pending.batch.success_rows} 行（BATCH_ID = ${pending.batch.batch_no}），删除后不可恢复。`
                : `确定删除批次记录 ${pending.batch.batch_no}？只删这条留痕记录，不会改动业务表里已写入的行。`}
            </span>
            <span className="form-actions">
              <button
                type="button"
                className="btn btn-danger"
                disabled={acting}
                onClick={() => void runPending()}
              >
                {pending.kind === 'rollback' ? tr("确认回滚") : tr("确认删除")}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={acting}
                onClick={() => setPending(null)}
              >
                {tr("取消")}
              </button>
            </span>
          </div>
        ) : null}

        {loading ? (
          <div className="empty-state">{tr("正在加载入库批次…")}</div>
        ) : batches === null ? (
          <div className="empty-state">{tr("入库批次未加载，请查看上方提示后重试")}</div>
        ) : batches.length === 0 ? (
          <div className="empty-state">{tr("还没有入库批次")}</div>
        ) : (
          <table className="admin-table" aria-label={tr("入库批次")}>
            <thead>
              <tr>
                <th>{tr("批次号")}</th>
                <th>{tr("目标表")}</th>
                <th>{tr("写入方式")}</th>
                <th>{tr("状态")}</th>
                <th>{tr("行数")}</th>
                <th>{tr("操作人")}</th>
                <th>{tr("完成时间")}</th>
                <th>{tr("操作")}</th>
              </tr>
            </thead>
            <tbody>
              {batches.map((batch) => (
                <tr key={batch.batch_no}>
                  <td>
                    {batch.batch_no}
                    <div className="cell-sub">{cell(batch.file_name)}</div>
                  </td>
                  <td>{batch.target_table}</td>
                  <td>{batch.write_mode_name}</td>
                  <td>
                    <span className={statusClass(batch)}>{batch.status_name}</span>
                    {batch.remark ? <div className="cell-sub">{batch.remark}</div> : null}
                  </td>
                  <td>
                    {batch.success_rows} / {batch.total_rows}
                    {batch.fail_rows > 0 ? (
                      <div className="cell-sub">{tr("失败")} {batch.fail_rows} {tr("行")}</div>
                    ) : null}
                  </td>
                  <td>{cell(batch.admin_name)}</td>
                  <td>{time(batch.finished_at)}</td>
                  <td>
                    <span className="row-actions">
                      <button
                        type="button"
                        className="btn btn-ghost"
                        disabled={!batch.rollbackable || acting}
                        title={batch.rollbackable ? undefined : tr("该批次无法回滚")}
                        onClick={() => setPending({ kind: 'rollback', batch })}
                      >
                        {tr("回滚")}
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost"
                        disabled={!batch.deletable || acting}
                        title={batch.deletable ? undefined : tr("仍带业务行，请先回滚")}
                        onClick={() => setPending({ kind: 'delete', batch })}
                      >
                        {tr("删除记录")}
                      </button>
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </div>
  )
}
