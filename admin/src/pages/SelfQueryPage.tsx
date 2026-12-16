/**
 * 数据查询页（G4-3）：选域 → 选表 → 勾列 / 设筛选 → 看结果（可翻页）。
 *
 * 这一页**没有 SQL 输入框**，请求体里也只有表/列/筛选值：
 * SQL 由服务端从白名单里的表列拼出来，值一律按字面量转义，然后走与
 * `/api/analysis/query` 完全相同的四层防线（白名单 → 权限注入 → 只读执行 → 审计）。
 * 生成的 SQL 会原样返回，界面只做只读展示——不是让人改，是让人信。
 *
 * 两条与其它页一致的规矩：
 *  - **加载失败 ≠ 没有数据**：域/表加载失败显示原因 + 重试，不摆空态；
 *  - **不行就说为什么**：没绑定业务用户的管理员根本发不出查询（行级权限
 *    按业务用户注入），这一点在入口处讲明白，而不是等点击后 401 弹回登录页。
 *
 * 翻页：每页 20 条，靠 `offset` 往后翻。翻页 = 带着同一组条件再查一次
 * （改条件、改页大小都会回到第 1 页），不做「前端缓存全部再切片」——
 * 那等于把整张表拉进浏览器，也就绕开了服务端的行数上限。
 */
import { useCallback, useEffect, useState } from 'react'
import {
  fetchAnalysisDomains,
  fetchAnalysisSchema,
  filterQuery,
  type AnalysisDomain,
  type AnalysisSchema,
  type AnalysisTable,
  type FilterCondition,
  type FilterOp,
  type FilterQueryResult,
} from '../api/admin'
import { tr } from '../i18n';

const OP_OPTIONS: Array<{ value: FilterOp; label: string }> = [
  { value: 'eq', label: tr("等于") },
  { value: 'in', label: tr("属于（多个值）") },
  { value: 'like', label: tr("包含") },
  { value: 'gte', label: tr("不小于") },
  { value: 'lte', label: tr("不大于") },
]

/** 每页行数：默认 20，可选 20/50/100（上限仍由服务端把着） */
const PAGE_SIZES = [20, 50, 100]
const DEFAULT_PAGE_SIZE = PAGE_SIZES[0]!

function message(e: unknown, fallback: string): string {
  return e instanceof Error && e.message ? e.message : fallback
}

/** 值输入框：逗号分隔（中英文逗号都认），等号类只用第一个 */
function parseValues(text: string): string[] {
  return text
    .split(/[,，]/)
    .map((value) => value.trim())
    .filter((value) => value !== '')
}

function columnLabel(column: { column_name: string; column_comment: string | null }): string {
  return column.column_comment ? `${column.column_comment}（${column.column_name}）` : column.column_name
}

export default function SelfQueryPage({ hasBusinessIdentity }: { hasBusinessIdentity: boolean }) {
  const [domains, setDomains] = useState<AnalysisDomain[] | null>(null)
  const [domainsError, setDomainsError] = useState('')
  const [domainId, setDomainId] = useState<number | null>(null)

  const [schema, setSchema] = useState<AnalysisSchema | null>(null)
  const [schemaError, setSchemaError] = useState('')
  const [schemaLoading, setSchemaLoading] = useState(false)
  const [tableName, setTableName] = useState('')

  const [columns, setColumns] = useState<string[]>([])
  const [filterColumn, setFilterColumn] = useState('')
  const [filterOp, setFilterOp] = useState<FilterOp>('eq')
  const [filterValue, setFilterValue] = useState('')
  const [filters, setFilters] = useState<FilterCondition[]>([])
  const [filterError, setFilterError] = useState('')

  const [result, setResult] = useState<FilterQueryResult | null>(null)
  const [queryError, setQueryError] = useState('')
  const [querying, setQuerying] = useState(false)
  const [pageSize, setPageSize] = useState(DEFAULT_PAGE_SIZE)
  /** 第几页，从 1 开始（界面上直接说「第 N 页」，不让人自己 +1） */
  const [page, setPage] = useState(1)

  const loadDomains = useCallback(async () => {
    setDomainsError('')
    try {
      const data = await fetchAnalysisDomains()
      setDomains(data.items)
    } catch (e) {
      setDomains(null)
      setDomainsError(message(e, tr("加载数据域失败，请稍后重试")))
    }
  }, [])

  useEffect(() => {
    // 没有业务用户身份就不能查（行级权限按业务用户注入）：
    // 这里的请求必然 401，而客户端会把 401 当成登录失效——所以干脆不发
    if (hasBusinessIdentity) void loadDomains()
  }, [hasBusinessIdentity, loadDomains])

  const loadSchema = useCallback(async (id: number) => {
    setSchemaLoading(true)
    setSchemaError('')
    setSchema(null)
    setTableName('')
    setColumns([])
    setFilters([])
    setResult(null)
    setQueryError('')
    try {
      setSchema(await fetchAnalysisSchema(id))
    } catch (e) {
      setSchemaError(message(e, tr("加载表结构失败，请稍后重试")))
    } finally {
      setSchemaLoading(false)
    }
  }, [])

  const currentTable: AnalysisTable | undefined = schema?.tables.find(
    (t) => t.table_name === tableName,
  )
  const tableColumns = currentTable?.columns ?? []
  // 结果表头用登记的中文列名（悬停仍显示库里的原始列名）：
  // 中文名一样来自服务端元数据，前端不自己编
  const comments = new Map(
    tableColumns.map((column) => [column.column_name, column.column_comment]),
  )

  const pickDomain = (id: number | null) => {
    setDomainId(id)
    if (id === null) {
      setSchema(null)
      setTableName('')
      setColumns([])
      setFilters([])
      setResult(null)
      return
    }
    void loadSchema(id)
  }

  const pickTable = (name: string) => {
    const table = schema?.tables.find((item) => item.table_name === name)
    setTableName(name)
    // 默认全选：绝大多数查询是想看这一行数据。默认一列不选，等于每张表都先让
    // 用户勾十几次再能查——选择成本全落在用户身上，而漏勾一列要重来一遍。
    setColumns(table ? table.columns.map((column) => column.column_name) : [])
    setFilters([])
    setResult(null)
    setQueryError('')
    setFilterColumn('')
  }

  const allSelected =
    tableColumns.length > 0 && tableColumns.every((column) => columns.includes(column.column_name))

  const toggleAllColumns = () => {
    setColumns(allSelected ? [] : tableColumns.map((column) => column.column_name))
  }

  const toggleColumn = (name: string) => {
    setColumns((current) =>
      current.includes(name) ? current.filter((c) => c !== name) : [...current, name],
    )
  }

  const addFilter = () => {
    const values = parseValues(filterValue)
    if (!filterColumn) {
      setFilterError(tr("请先选择要筛选的列"))
      return
    }
    if (values.length === 0) {
      setFilterError(tr("请填写筛选值"))
      return
    }
    if (values.length > 1 && (filterOp === 'eq' || filterOp === 'like')) {
      setFilterError(tr("「等于」「包含」只能填一个值；多个值请改用「属于」"))
      return
    }
    // 同一列不重复加条件：AND 同一个列的两个条件容易让人误以为是 OR
    if (filters.some((item) => item.column === filterColumn)) {
      setFilterError(`「${filterColumn}」已有筛选条件，请先删除再改`)
      return
    }
    setFilterError('')
    setFilters([...filters, { column: filterColumn, op: filterOp, values }])
    setFilterColumn('')
    setFilterValue('')
    setFilterOp('eq')
  }

  /** 查某一页：翻页与首次查询是同一条路径，避免两套参数各写一遍 */
  const runQuery = async (targetPage = 1, size = pageSize) => {
    if (domainId === null || !tableName || columns.length === 0) return
    setQuerying(true)
    setQueryError('')
    try {
      const data = await filterQuery({
        domain_id: domainId,
        table: tableName,
        columns,
        filters,
        limit: size,
        ...(targetPage > 1 ? { offset: (targetPage - 1) * size } : {}),
      })
      setResult(data)
      setPageSize(size)
      setPage(targetPage)
    } catch (e) {
      // 翻页失败时保留原来的结果会让人以为翻页没反应：清掉并说原因
      setResult(null)
      setQueryError(message(e, tr("查询失败，请稍后重试")))
    } finally {
      setQuerying(false)
    }
  }

  if (!hasBusinessIdentity) {
    return (
      <div className="admin-page">
        <section className="admin-panel">
          <div className="admin-panel-header">{tr("数据查询")}</div>
          <div className="empty-state">
            {tr("当前账号未绑定业务用户，无法按数据范围查询：行级权限是按业务用户的可见范围注入的，\n            没有绑定就没有可用的范围。请联系系统管理员为你绑定业务用户后再使用本页。")}
          </div>
        </section>
      </div>
    )
  }

  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="admin-panel-header">
          <span>{tr("选择数据")}</span>
        </div>
        <div className="panel-form">
          <div className="field-row">
            <label className="field field-inline">
              <span>{tr("数据域")}</span>
              <select
                className="input"
                aria-label={tr("数据域")}
                value={domainId ?? ''}
                onChange={(e) => pickDomain(e.target.value ? Number(e.target.value) : null)}
              >
                <option value="">{tr("请选择数据域")}</option>
                {(domains ?? []).map((domain) => (
                  <option key={domain.id} value={domain.id}>
                    {domain.domain_name}
                  </option>
                ))}
              </select>
            </label>
            {schema && schema.tables.length > 0 ? (
              <label className="field field-inline">
                <span>{tr("数据表")}</span>
                <select
                  className="input"
                  aria-label={tr("数据表")}
                  value={tableName}
                  onChange={(e) => pickTable(e.target.value)}
                >
                  <option value="">{tr("请选择数据表")}</option>
                  {schema.tables.map((table) => (
                    <option key={table.table_name} value={table.table_name}>
                      {table.business_name}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
          </div>
          <div className="panel-note">
            {tr("只读查询：这里不需要写 SQL，也没有 SQL 输入框。表、列与可用的比较方式都来自该数据域的登记信息，\n            查询值由服务端按字面量处理；结果仍按你的行级权限过滤。")}
          </div>
        </div>

        {domainsError ? (
          <div className="alert alert-error alert-action" role="alert">
            <span>{domainsError}</span>
            <button type="button" className="btn btn-ghost" onClick={() => void loadDomains()}>
              {tr("重试")}
            </button>
          </div>
        ) : null}
        {domains !== null && domains.length === 0 ? (
          <div className="empty-state">{tr("没有可查询的数据域，请联系管理员为你开通")}</div>
        ) : null}

        {schemaLoading ? <div className="empty-state">{tr("正在加载表结构…")}</div> : null}
        {schemaError ? (
          <div className="alert alert-error alert-action" role="alert">
            <span>{schemaError}</span>
            {domainId !== null ? (
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => void loadSchema(domainId)}
              >
                {tr("重试")}
              </button>
            ) : null}
          </div>
        ) : null}
        {schema && schema.tables.length === 0 ? (
          <div className="empty-state">{tr("该数据域下还没有登记表")}</div>
        ) : null}
      </section>

      {currentTable ? (
        <section className="admin-panel">
          <div className="admin-panel-header">
            <span>{tr("选择列与筛选条件")}</span>
            <button type="button" className="btn btn-ghost" onClick={toggleAllColumns}>
              {allSelected ? tr("全不选") : tr("全选")}
            </button>
          </div>
          <div className="panel-form">
            <div className="field-row">
              {tableColumns.map((column) => (
                <label key={column.column_name} className="field field-inline">
                  <input
                    type="checkbox"
                    aria-label={column.column_comment ?? column.column_name}
                    checked={columns.includes(column.column_name)}
                    onChange={() => toggleColumn(column.column_name)}
                  />
                  <span>{columnLabel(column)}</span>
                </label>
              ))}
            </div>

            <div className="field-row">
              <label className="field field-inline">
                <span>{tr("筛选列")}</span>
                <select
                  className="input"
                  aria-label={tr("筛选列")}
                  value={filterColumn}
                  onChange={(e) => setFilterColumn(e.target.value)}
                >
                  <option value="">{tr("不筛选")}</option>
                  {tableColumns.map((column) => (
                    <option key={column.column_name} value={column.column_name}>
                      {columnLabel(column)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field field-inline">
                <span>{tr("比较方式")}</span>
                <select
                  className="input"
                  aria-label={tr("比较方式")}
                  value={filterOp}
                  onChange={(e) => setFilterOp(e.target.value as FilterOp)}
                >
                  {OP_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field field-inline">
                <span>{tr("筛选值")}</span>
                <input
                  className="input"
                  aria-label={tr("筛选值")}
                  placeholder={tr("多个值用逗号分隔")}
                  value={filterValue}
                  onChange={(e) => setFilterValue(e.target.value)}
                />
              </label>
              <label className="field field-inline">
                <span>{tr("每页")}</span>
                <select
                  className="input"
                  aria-label={tr("每页行数")}
                  value={String(pageSize)}
                  onChange={(e) => {
                    const next = Number(e.target.value)
                    setPageSize(next)
                    // 已经有结果时立刻按新页大小重查第 1 页；还没查过就等下次点「查询」
                    if (result) void runQuery(1, next)
                  }}
                >
                  {PAGE_SIZES.map((size) => (
                    <option key={size} value={String(size)}>
                      {size} {tr("条")}
                    </option>
                  ))}
                </select>
              </label>
              <button type="button" className="btn btn-ghost" onClick={addFilter}>
                {tr("添加条件")}
              </button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={querying || columns.length === 0}
                onClick={() => void runQuery(1)}
              >
                {tr("查询")}
              </button>
            </div>

            {filterError ? (
              <div className="alert alert-warn" role="alert">
                {filterError}
              </div>
            ) : null}

            {filters.length > 0 ? (
              <div className="field-row">
                {filters.map((item) => (
                  <span key={item.column} className="status-tag">
                    {item.column}{' '}
                    {OP_OPTIONS.find((option) => option.value === item.op)?.label ?? item.op}{' '}
                    {item.values.join('、')}
                    <button
                      type="button"
                      className="btn btn-ghost"
                      aria-label={`删除条件${item.column}`}
                      onClick={() => setFilters(filters.filter((f) => f.column !== item.column))}
                    >
                      {tr("删除")}
                    </button>
                  </span>
                ))}
              </div>
            ) : null}
            <div className="panel-note">{tr("多个条件之间是「同时满足」（AND）。")}</div>
          </div>
        </section>
      ) : null}

      {queryError ? (
        <div className="alert alert-error" role="alert">
          {queryError}
        </div>
      ) : null}

      {result ? (
        <section className="admin-panel">
          <div className="admin-panel-header">
            <span>{tr("查询结果")}</span>
          </div>
          <div className="panel-form">
            <div className="panel-note">
              {tr("第")} {page} {tr("页，本页")} {result.row_count} {tr("行，耗时")} {result.cost_ms} {tr("毫秒。")}
              {result.has_more ? tr("还有更多数据，点「下一页」继续看。") : tr("已经是最后一页。")}
              {result.permission_injected
                ? tr("行级权限已按你的可见范围注入。")
                : tr("本次查询未涉及需要行级过滤的表。")}
            </div>
            <div className="field-row">
              <button
                type="button"
                className="btn btn-ghost"
                disabled={querying || page <= 1}
                onClick={() => void runQuery(page - 1)}
              >
                {tr("上一页")}
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                disabled={querying || !result.has_more}
                onClick={() => void runQuery(page + 1)}
              >
                {tr("下一页")}
              </button>
              {/* 翻页是「带着同一组条件再查一次」，不是从已拉取的行里切片 */}
              <span className="cell-sub">
                {tr("每页")} {result.limit} {tr("条；翻页会按同样的筛选条件重新查询，不会把整张表拉到浏览器里。")}
              </span>
            </div>
            <details>
              <summary>{tr("生成的 SQL（只读；末尾多取 1 行用于判断是否还有下一页）")}</summary>
              <pre>{result.sql}</pre>
            </details>
          </div>
          <table className="admin-table" aria-label={tr("查询结果")}>
            <thead>
              <tr>
                {result.columns.map((column) => (
                  <th key={column} title={column}>
                    {comments.get(column) ?? column}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {result.rows.length === 0 ? (
                <tr>
                  <td colSpan={result.columns.length || 1}>
                    <div className="empty-state">{tr("当前条件下没有数据")}</div>
                  </td>
                </tr>
              ) : (
                result.rows.map((row, index) => (
                  <tr key={index}>
                    {result.columns.map((column) => (
                      <td key={column}>{row[column] === null ? '—' : String(row[column])}</td>
                    ))}
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </section>
      ) : null}
    </div>
  )
}
