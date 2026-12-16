/**
 * 首传建表面板（G3-2d）：粘贴表头与样例行 → AI 出建表设计提案。
 *
 * 三条规矩：
 *  1. **这一步不建表**。它只产出一条待审批提案；建表发生在采纳时（`app.meta.design`），
 *     而且执行的语句由服务端按校验过的列清单重建，不是 AI 写的那段 DDL。
 *  2. **只读数据源要提前说**：声明为只读的源在采纳时会被拒绝建表。等到点「采纳」
 *     才报错，等于让管理员白填一遍。
 *  3. **提交的行数如实截断**：接口只收 20 行样例，多出来的当场说清，不悄悄丢。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  createTableDesign,
  fetchDatasources,
  fetchDomains,
  type DatasourceItem,
  type DomainItem,
} from '../api/admin'
import { tr } from '../i18n';

/** 接口的 sample_rows 上限（后端 TableDesignRequest） */
const MAX_SAMPLE_ROWS = 20

/**
 * 粘贴解析：制表符优先（从 Excel 直接粘过来就是 TSV），否则按逗号。
 * 第一行是表头，其余是样例数据。
 */
export function parseDelimited(text: string): {
  headers: string[]
  rows: Array<Record<string, string>>
} {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0)
  const head = lines[0]
  if (!head) return { headers: [], rows: [] }
  const separator = head.includes('\t') ? '\t' : ','
  const headers = head.split(separator).map((cell) => cell.trim())
  const rows = lines.slice(1).map((line) => {
    const cells = line.split(separator)
    const row: Record<string, string> = {}
    headers.forEach((header, index) => {
      row[header] = (cells[index] ?? '').trim()
    })
    return row
  })
  return { headers, rows }
}

export default function TableDesignPanel({ onCreated }: { onCreated?: () => void }) {
  const [datasources, setDatasources] = useState<DatasourceItem[]>([])
  const [domains, setDomains] = useState<DomainItem[]>([])
  const [datasourceId, setDatasourceId] = useState('')
  const [domainId, setDomainId] = useState('')
  const [pasted, setPasted] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  const loadOptions = useCallback(async () => {
    try {
      const list = await fetchDatasources()
      setDatasources(list.items.filter((item) => item.status === 1))
    } catch {
      setDatasources([])
    }
    try {
      setDomains((await fetchDomains()).items)
    } catch {
      setDomains([])
    }
  }, [])

  useEffect(() => {
    void loadOptions()
  }, [loadOptions])

  const parsed = parseDelimited(pasted)
  const chosen = datasources.find((item) => String(item.id) === datasourceId) ?? null
  const willSubmit = parsed.rows.slice(0, MAX_SAMPLE_ROWS)

  const submit = async () => {
    if (!datasourceId) {
      setError(tr("请先选择数据源"))
      return
    }
    if (parsed.headers.length === 0) {
      setError(tr("请粘贴文件的首行表头（从 Excel 直接复制即可）"))
      return
    }
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const proposal = await createTableDesign({
        datasource_id: Number(datasourceId),
        domain_id: domainId ? Number(domainId) : null,
        headers: parsed.headers,
        sample_rows: willSubmit,
      })
      setMessage(
        `已生成建表设计提案 #${proposal.id}（${proposal.target_table}，待审批）。` +
          tr("这一步没有建表：请到「提案审批」页签核对列与类型后采纳。"),
      )
      setPasted('')
      onCreated?.()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("生成建表提案失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="admin-panel">
      <div className="admin-panel-header">{tr("首传建表设计")}</div>

      {error ? (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      ) : null}
      {message ? <div className="alert">{message}</div> : null}

      <div className="panel-form">
        <div className="panel-note">
          {tr("业务人员首次上传一个新格式的文件时，先用这里定表结构：把文件的首行表头与\n          几行样例粘进来，AI 给出表名、列与类型，管理员核对后采纳才会真正建表。")}
        </div>
        <div className="field-row">
          <label className="field field-inline">
            <span>{tr("数据源")}</span>
            <select
              className="input"
              aria-label={tr("建表数据源")}
              value={datasourceId}
              onChange={(e) => setDatasourceId(e.target.value)}
            >
              <option value="">{tr("请选择")}</option>
              {datasources.map((item) => (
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
              aria-label={tr("建表数据域")}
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
        {chosen && chosen.read_only ? (
          <div className="alert alert-error">
            {chosen.name} {tr("声明为只读数据源：采纳这条提案时会被拒绝建表。\n            请改选可写数据源，或先在「数据源」页签把它改为可写。")}
          </div>
        ) : null}
        <label className="field">
          <span>{tr("表头与样例数据（首行表头，其余为样例；支持 Excel 直接粘贴）")}</span>
          <textarea
            className="input"
            aria-label={tr("表头与样例数据")}
            rows={6}
            placeholder={tr("客户名称\t销量\t日期\n示例客户一\t120\t2026-10-01")}
            value={pasted}
            onChange={(e) => setPasted(e.target.value)}
          />
        </label>
        {parsed.headers.length > 0 ? (
          <>
            <div className="field-row">
              <span className="chip">{tr("识别到")} {parsed.headers.length} {tr("列")}</span>
              <span className="chip">
                {tr("样例行")} {parsed.rows.length}
                {parsed.rows.length > MAX_SAMPLE_ROWS
                  ? `（只提交前 ${MAX_SAMPLE_ROWS} 行）`
                  : ''}
              </span>
            </div>
            <table className="admin-table" aria-label={tr("粘贴预览")}>
              <thead>
                <tr>
                  {parsed.headers.map((header, index) => (
                    <th key={`${header}-${index}`}>{header}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {willSubmit.map((row, index) => (
                  <tr key={index}>
                    {parsed.headers.map((header, cellIndex) => (
                      <td key={`${header}-${cellIndex}`}>{row[header] ?? ''}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        ) : null}
        <div className="form-actions">
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            onClick={() => void submit()}
          >
            {tr("生成建表提案")}
          </button>
        </div>
      </div>
    </section>
  )
}
