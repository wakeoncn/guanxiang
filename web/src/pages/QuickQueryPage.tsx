import { useEffect, useState } from 'react'

import {
  filterQuery,
  getSchema,
  listDomains,
  type Domain,
  type FilterResult,
  type Schema,
  type TableMeta,
} from '../api/web'
import { reconcileDomainSelection, useDomainSelection } from '../domainSelection'
import { tr } from '../i18n';

const PAGE_SIZE = 20

export function QuickQueryPage() {
  const [domains, setDomains] = useState<Domain[]>([])
  const [selectedDomainIds, setSelectedDomainIds] = useDomainSelection()
  // 快速查询一次只查一个域：沿用全局选择的首个域
  const domainId = selectedDomainIds[0] ?? null
  const [schema, setSchema] = useState<Schema | null>(null)
  const [table, setTable] = useState<TableMeta | null>(null)
  const [columns, setColumns] = useState<string[]>([])
  const [filterColumn, setFilterColumn] = useState('')
  const [filterValue, setFilterValue] = useState('')
  const [result, setResult] = useState<FilterResult | null>(null)
  const [offset, setOffset] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    listDomains()
      .then((data) => {
        setDomains(data.items)
        reconcileDomainSelection(data.items.map((domain) => domain.id))
      })
      .catch((exc: unknown) =>
        setError(exc instanceof Error ? exc.message : tr("数据域加载失败")),
      )
  }, [])

  useEffect(() => {
    if (domainId === null) return
    setSchema(null)
    setTable(null)
    setResult(null)
    getSchema(domainId)
      .then((data) => {
        setSchema(data)
        selectTable(data.tables[0] ?? null)
      })
      .catch((exc: unknown) =>
        setError(exc instanceof Error ? exc.message : tr("数据结构加载失败")),
      )
  }, [domainId])

  const selectTable = (next: TableMeta | null) => {
    setTable(next)
    setColumns(next ? next.columns.map((column) => column.column_name) : [])
    setFilterColumn(next?.columns[0]?.column_name ?? '')
    setResult(null)
  }

  const run = async (nextOffset: number) => {
    if (domainId === null || !table || columns.length === 0) {
      setError(tr("请选择数据表与至少一个列"))
      return
    }
    setBusy(true)
    setError(null)
    try {
      const data = await filterQuery({
        domain_id: domainId,
        table: table.table_name,
        columns,
        filters:
          filterColumn && filterValue.trim()
            ? [{ column: filterColumn, op: 'eq', values: [filterValue.trim()] }]
            : [],
        limit: PAGE_SIZE,
        offset: nextOffset,
      })
      setResult(data)
      setOffset(nextOffset)
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("查询失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const toggleColumn = (name: string) => {
    setColumns((current) =>
      current.includes(name) ? current.filter((item) => item !== name) : [...current, name],
    )
  }

  return (
    <div className="page quick-page">
      <h1>{tr("快速查询")}</h1>
      <p className="hero-sub">
        {tr("选表、选列、加条件即可取数；SQL 由服务端生成，数据范围按你的权限过滤。")}
      </p>
      {error && <p className="alert-text" role="alert">{error}</p>}

      <div className="quick-grid">
        <div className="panel query-builder">
          <div className="field-row">
            <label htmlFor="quick-domain">{tr("数据域")}</label>
            <select
              id="quick-domain"
              value={domainId ?? ''}
              onChange={(event) => setSelectedDomainIds([Number(event.target.value)])}
            >
              {domains.map((domain) => (
                <option key={domain.id} value={domain.id}>{domain.domain_name}</option>
              ))}
            </select>

            <label htmlFor="quick-table">{tr("数据表")}</label>
            <select
              id="quick-table"
              value={table?.table_name ?? ''}
              onChange={(event) =>
                selectTable(schema?.tables.find((item) => item.table_name === event.target.value) ?? null)
              }
            >
              {(schema?.tables ?? []).map((item) => (
                <option key={item.table_name} value={item.table_name}>
                  {item.business_name || item.table_name}
                </option>
              ))}
            </select>
          </div>

          {table && (
            <fieldset className="column-picker">
              <legend>{tr("返回列（默认全选）")}</legend>
              {table.columns.map((column) => (
                <label key={column.column_name}>
                  <input
                    type="checkbox"
                    checked={columns.includes(column.column_name)}
                    onChange={() => toggleColumn(column.column_name)}
                  />
                  {column.column_comment || column.column_name}
                </label>
              ))}
            </fieldset>
          )}

          <div className="field-row">
            <label htmlFor="quick-filter-col">{tr("筛选列")}</label>
            <select
              id="quick-filter-col"
              value={filterColumn}
              onChange={(event) => setFilterColumn(event.target.value)}
            >
              {(table?.columns ?? []).map((column) => (
                <option key={column.column_name} value={column.column_name}>
                  {column.column_comment || column.column_name}
                </option>
              ))}
            </select>
            <label htmlFor="quick-filter-value">{tr("等于")}</label>
            <input
              id="quick-filter-value"
              value={filterValue}
              placeholder={tr("留空表示不筛选")}
              onChange={(event) => setFilterValue(event.target.value)}
            />
            <button type="button" className="btn primary" disabled={busy} onClick={() => void run(0)}>
              {busy ? tr("查询中…") : tr("查询")}
            </button>
          </div>
        </div>

        {result ? (
          <div className="panel result-panel">
            <h2>{tr("查询结果")}</h2>
            <p className="hint">{tr("本页")} {result.row_count} {tr("行 · 服务端生成 SQL（只读）")}</p>
            <textarea className="sql-box" readOnly value={result.sql} rows={3} aria-label={tr("生成的 SQL")} />
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    {result.columns.map((column) => <th key={column}>{column}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {result.rows.map((row, index) => (
                    <tr key={index}>
                      {result.columns.map((column) => (
                        <td key={column}>{String(row[column] ?? '')}</td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {result.notice && (
              <p className="alert-text" role="alert">{result.notice}</p>
            )}
            {result.rows.length === 0 && !result.notice && (
              <p className="hint">{tr("没有符合条件的数据。")}</p>
            )}
            <div className="pager">
              <button
                type="button"
                className="btn ghost"
                disabled={busy || offset === 0}
                onClick={() => void run(Math.max(0, offset - PAGE_SIZE))}
              >
                {tr("上一页")}
              </button>
              <span className="hint">{tr("第")} {Math.floor(offset / PAGE_SIZE) + 1} {tr("页")}</span>
              <button
                type="button"
                className="btn ghost"
                disabled={busy || !result.has_more}
                onClick={() => void run(offset + PAGE_SIZE)}
              >
                {tr("下一页")}
              </button>
            </div>
          </div>
        ) : (
          <div className="result-placeholder">
            {tr("选择数据表与列，点击「查询」查看结果")}
          </div>
        )}
      </div>
    </div>
  )
}
