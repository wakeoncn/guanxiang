/**
 * 管理端接口（G2）：身份与导航、工作台聚合。
 *
 * 导航与能力清单一律来自后端 `/api/admin/me/role`（唯一事实源）——
 * 前端不自己维护「哪个角色能看哪页」的副本，否则两边一定会漂移。
 */
import { apiDelete, apiDownload, apiGet, apiPost, apiPut, apiUpload } from './client'

export interface NavItem {
  key: string
  label: string
  group: string
  /** 该页面上当前角色可执行的动作（如 upload.confirm） */
  capabilities: string[]
}

export interface AdminMe {
  admin_id: number
  role: string
  role_name: string
  nav: NavItem[]
  capabilities: string[]
  /** 是否同时绑定了业务用户；false 时按数据范围查询会被分析接口 401 拒绝 */
  has_business_identity: boolean
}

export interface DashboardSummary {
  users: number
  domains: number
  tables: number
  api_keys: number
  uploads_7d: number
  queries_7d: number
  pending_approvals: number
}

export interface TrendPoint {
  date: string
  count: number
}

export interface DashboardTrend {
  days: number
  points: TrendPoint[]
}

export interface PendingApply {
  id: number
  apply_no: string
  user_id: number
  apply_type: string
  target: string
  reason: string | null
  status: string
  apply_time: string | null
  /** 服务端补的中文名：前端不自己翻译 apply_type/target（否则两处必然漂移） */
  user_name: string | null
  apply_type_name: string
  target_name: string
}

export interface UploadTodo {
  id: number
  upload_no: string
  file_name: string
  target_table: string | null
  status: string
  total_rows: number
  fail_rows: number
  created_at: string | null
}

export interface DashboardTodos {
  pending_approvals: PendingApply[]
  pending_uploads: UploadTodo[]
  failed_uploads: UploadTodo[]
}

export function fetchAdminMe(): Promise<AdminMe> {
  return apiGet<AdminMe>('/api/admin/me/role')
}

export function fetchDashboardSummary(): Promise<DashboardSummary> {
  return apiGet<DashboardSummary>('/api/admin/dashboard/summary')
}

export function fetchDashboardTrend(days = 7): Promise<DashboardTrend> {
  return apiGet<DashboardTrend>(`/api/admin/dashboard/trend?days=${days}`)
}

export function fetchDashboardTodos(): Promise<DashboardTodos> {
  return apiGet<DashboardTodos>('/api/admin/dashboard/todos')
}

/* ------------------------------------------------------------------ *
 * 权限规则页（G2）：维度注册 + 规则编辑 + 可见范围预览
 * ------------------------------------------------------------------ */

export interface PermDimension {
  dimension_key: string
  dimension_name: string
  domain_id: number | null
  source_table: string
  source_column: string
  resolve_kind: 'direct' | 'mapped'
  resolve_table: string | null
  resolve_column: string | null
  governed: boolean
  active: boolean
  value_count: number
  rule_count: number
  notice?: string
}

export interface DimValue {
  dim_value: string
  active: boolean
  synced_at: string | null
}

export interface DimValuePage {
  dimension_key: string
  total: number
  limit: number
  offset: number
  values: DimValue[]
}

/** 有效权限三态：拒绝（强管控无规则）/ 全量 / 受约束 */
export type PermState = 'denied' | 'unrestricted' | 'filtered'

export interface PermEffectiveDimension {
  dimension_key: string
  dimension_name: string
  governed: boolean
  kind: 'direct' | 'mapped'
  domain_id: number | null
  values: string[]
  allow_all: boolean
  sources: string[]
  state: PermState
  /** 该维度在本域是否有专属规则（false = 只有全域规则或没有规则） */
  has_local_rule: boolean
}

export interface PermRuleRow {
  dimension_key: string
  rule_values: string[]
  source: string
  granted_at: string | null
}

export interface PermView {
  user_id: number
  domain_id: number | null
  rules: PermRuleRow[]
  effective: PermEffectiveDimension[]
  denies_all: boolean
  denied_dimensions: string[]
  saved?: number
  cleared?: string[]
}

export interface PermPreviewFilter {
  dimension_key: string
  dimension_name: string
  kind: 'direct' | 'mapped'
  values: string[]
  values_truncated: boolean
}

export interface PermPreviewTable {
  table_name: string
  business_name: string
  total_rows: number | null
  visible_rows: number | null
  enforced: boolean
  skipped_reason: string | null
  unenforceable_dimensions: string[]
  distribution: Array<{ value: string | number | null; rows: number }>
}

export interface PermPreview {
  user_id: number
  domain_id: number
  denies_all: boolean
  denied_dimensions: string[]
  unrestricted_dimensions: string[]
  filters: PermPreviewFilter[]
  tables: PermPreviewTable[]
  tables_truncated: boolean
  queries_left: number
  notice: string
}

export interface PermRuleInput {
  dimension_key: string
  values: string[]
  allow_all: boolean
}

export interface DomainItem {
  id: number
  domain_code: string
  domain_name: string
  description: string | null
  status: number
}

export interface AdminUser {
  id: number
  name: string
  username: string | null
  position: string | null
  org_id: string | null
  /** 服务端已打码（138****0000）——原始号码不出接口 */
  phone_masked: string | null
  status: number
}

export function fetchPermDimensions(): Promise<{ dimensions: PermDimension[] }> {
  return apiGet<{ dimensions: PermDimension[] }>('/api/admin/perm-dimensions')
}

export function createPermDimension(body: {
  dimension_key: string
  dimension_name: string
  source_table: string
  source_column: string
  domain_id: number | null
  resolve_kind: 'direct' | 'mapped'
  resolve_table: string | null
  resolve_column: string | null
  governed: boolean
}): Promise<PermDimension> {
  return apiPost<PermDimension>('/api/admin/perm-dimensions', body)
}

export function updatePermDimension(
  dimensionKey: string,
  body: Record<string, unknown>,
): Promise<PermDimension> {
  return apiPut<PermDimension>(
    `/api/admin/perm-dimensions/${encodeURIComponent(dimensionKey)}`,
    body,
  )
}

export function deactivatePermDimension(dimensionKey: string): Promise<PermDimension> {
  return apiDelete<PermDimension>(
    `/api/admin/perm-dimensions/${encodeURIComponent(dimensionKey)}`,
  )
}

export function fetchDimValues(dimensionKey: string, limit = 50): Promise<DimValuePage> {
  return apiGet<DimValuePage>(
    `/api/admin/perm-dimensions/${encodeURIComponent(dimensionKey)}/values?limit=${limit}`,
  )
}

export function syncDimValues(dimensionKey: string): Promise<{
  dimension_key: string
  source: string
  synced: number
  added: number
  stale: number
  truncated: boolean
}> {
  return apiPost(
    `/api/admin/perm-dimensions/${encodeURIComponent(dimensionKey)}/sync-values`,
    {},
  )
}

export function fetchPermView(userId: number, domainId: number | null): Promise<PermView> {
  const domain = domainId === null ? '' : `&domain_id=${domainId}`
  return apiGet<PermView>(`/api/admin/perm-rules?user_id=${userId}${domain}`)
}

export function savePermRules(body: {
  user_id: number
  domain_id: number | null
  rules: PermRuleInput[]
}): Promise<PermView> {
  return apiPut<PermView>('/api/admin/perm-rules', body)
}

export function fetchPermPreview(userId: number, domainId: number): Promise<PermPreview> {
  return apiPost<PermPreview>('/api/admin/perm-preview', {
    user_id: userId,
    domain_id: domainId,
  })
}

export function fetchDomains(): Promise<{ items: DomainItem[] }> {
  return apiGet<{ items: DomainItem[] }>('/api/admin/domains')
}

export function searchUsers(
  keyword: string,
  limit = 20,
  status?: 0 | 1,
): Promise<{ items: AdminUser[] }> {
  const query = keyword ? `&keyword=${encodeURIComponent(keyword)}` : ''
  const state = status === undefined ? '' : `&status=${status}`
  return apiGet<{ items: AdminUser[] }>(`/api/admin/users?limit=${limit}${query}${state}`)
}

/* ------------------------------------------------------------------ *
 * 用户与组织页（G2）：详情 / 启停 / 组织树
 * ------------------------------------------------------------------ */

/** 用户的一条身份（数据范围）：节点 / 本人 / 全量 */
export interface UserIdentity {
  scope_type: string
  scope_label: string
  node_id: string | null
  node_name: string | null
  include_descendants: boolean
  role_label: string | null
  source: string | null
}

export interface UserDomain {
  id: number
  domain_code: string
  domain_name: string
  description: string | null
}

export interface UserApiKey {
  id: number
  key_prefix: string
  name: string
  expires_at: string | null
}

export interface OrgNodeRef {
  org_id: string
  name: string
  node_type: number
  hierarchy_path: string | null
  level: number | null
}

export interface UserDetail extends AdminUser {
  created_at: string | null
  updated_at: string | null
  org_node: OrgNodeRef | null
  identity: UserIdentity[]
  domains: UserDomain[]
  category_perms: string[]
  /** 仅生效中的 Key：停用会让它们立即失效，界面必须先说清楚 */
  active_api_keys: UserApiKey[]
}

export interface OrgNode extends OrgNodeRef {
  children: OrgNode[]
}

export interface OrgTree {
  items: OrgNode[]
  total: number
  /** true = 节点数触顶被截断，界面必须自报，不能把半棵树当整棵树 */
  truncated: boolean
  people_included: boolean
}

export function fetchUserDetail(userId: number): Promise<UserDetail> {
  return apiGet<UserDetail>(`/api/admin/users/${userId}`)
}

export function setUserStatus(
  userId: number,
  status: 0 | 1,
): Promise<{ id: number; status: number }> {
  return apiPost<{ id: number; status: number }>(`/api/admin/users/${userId}/status`, {
    status,
  })
}

export function fetchOrgNodes(includePeople: boolean): Promise<OrgTree> {
  return apiGet<OrgTree>(`/api/admin/org-nodes?include_people=${includePeople ? 1 : 0}`)
}

/* ------------------------------------------------------------------ *
 * API 密钥页（G2）：签发（明文一次性）/ 列表 / 吊销
 * ------------------------------------------------------------------ */

/** 可用性三态由服务端判定（与鉴权同源），前端不自己比时间 */
export type ApiKeyState = 'active' | 'expired' | 'revoked'

export interface ApiKeyItem {
  id: number
  key_prefix: string
  user_id: number
  user_name: string | null
  username: string | null
  name: string
  status: number
  state: ApiKeyState
  last_used_at: string | null
  created_at: string | null
  expires_at: string | null
  /** null = 随绑定用户全部数据域 */
  domain_ids: number[] | null
  total_calls: number
}

/** 签发响应：api_key 明文仅此一次返回，之后任何接口都取不到 */
export interface IssuedApiKey {
  id: number
  api_key: string
  user_id: number
  name: string
  expires_at: string | null
  domain_ids: number[] | null
}

export function fetchApiKeys(): Promise<{ items: ApiKeyItem[] }> {
  return apiGet<{ items: ApiKeyItem[] }>('/api/admin/api-keys')
}

export function issueApiKey(body: {
  user_id: number
  name: string
  expires_at: string | null
  domain_ids: number[] | null
}): Promise<IssuedApiKey> {
  return apiPost<IssuedApiKey>('/api/admin/api-keys', body)
}

export function revokeApiKey(keyId: number): Promise<{ id: number; status: number }> {
  return apiDelete<{ id: number; status: number }>(`/api/admin/api-keys/${keyId}`)
}

/* ------------------------------------------------------------------ *
 * 审批中心（G2）：待审批收件箱 + 通过/驳回
 * ------------------------------------------------------------------ */

export type ApprovalAction = 'approve' | 'reject'

export interface ApprovalResult {
  apply_no: string
  status: 'approved' | 'rejected'
}

export function fetchPendingApplies(): Promise<{ items: PendingApply[] }> {
  return apiGet<{ items: PendingApply[] }>('/api/apply/pending')
}

export function approveApply(
  applyNo: string,
  action: ApprovalAction,
  comment: string | null,
): Promise<ApprovalResult> {
  return apiPost<ApprovalResult>('/api/approve', {
    apply_no: applyNo,
    action,
    comment,
  })
}

/* ------------------------------------------------------------------ *
 * 管理员账号（G2-8c，仅系统管理员）
 * ------------------------------------------------------------------ */

/** 角色下拉规格：中文名与「权限范围」提示都由服务端给，前端不另抄一套 */
export interface AccountRoleSpec {
  role: string
  label: string
  scope_hint: string
}

export interface AdminAccount {
  id: number
  name: string
  /** 登录名；null = 老账号，还没开通登录 */
  username: string | null
  /** 有没有口令（老账号只有手机号，登不进来） */
  can_login: boolean
  /** 服务端已打码（138****0000）——原号不出接口 */
  phone_masked: string | null
  role_type: string
  role_name: string
  scope: string | null
  status: number
  created_at: string | null
  updated_at: string | null
}

export interface AccountPage {
  items: AdminAccount[]
  total: number
  limit: number
  roles: AccountRoleSpec[]
}

export function fetchAccounts(): Promise<AccountPage> {
  return apiGet<AccountPage>('/api/admin/accounts')
}

export interface AccountCreateBody {
  name: string
  role_type: string
  phone?: string
  scope: string | null
  /** 登录名与口令成对出现：只给一个后端会 422 */
  username?: string
  password?: string
}

export interface AccountCreated {
  id: number
  name: string
  role_type: string
  username: string | null
  can_login: boolean
}

export function createAccount(body: AccountCreateBody): Promise<AccountCreated> {
  return apiPost<AccountCreated>('/api/admin/accounts', body)
}

/** 只提交要改的字段；`scope: ''` 表示清空（不传则保持原样） */
export function updateAccount(
  adminId: number,
  body: {
    name?: string
    role_type?: string
    scope?: string
    phone?: string
    username?: string
    /** 重置口令；不传即不改 */
    password?: string
  },
): Promise<{ id: number; changed: number }> {
  return apiPut<{ id: number; changed: number }>(`/api/admin/accounts/${adminId}`, body)
}

export function setAccountStatus(
  adminId: number,
  status: 0 | 1,
): Promise<{ id: number; status: number }> {
  return apiPost<{ id: number; status: number }>(`/api/admin/accounts/${adminId}/status`, {
    status,
  })
}

/* ------------------------------------------------------------------ *
 * 数据域与语义层（G2-8b）：域 CRUD + 7 类业务层资源
 * ------------------------------------------------------------------ */

/** 字段输入类型：界面按类型选控件，不按字段名猜 */
export type ResourceFieldKind = 'text' | 'textarea' | 'number' | 'status'

export interface ResourceField {
  name: string
  label: string
  kind: ResourceFieldKind
  required: boolean
}

export interface ResourceMeta {
  key: string
  label: string
  table: string
  /** true = 全平台共用，不按数据域隔离（字段元数据 / 同义词） */
  global: boolean
  fields: ResourceField[]
}

/** 业务层条目：列随资源类型变化，服务端 SELECT * 返回 */
export type BusinessItem = Record<string, unknown> & { id: number }

export function fetchDomainResources(): Promise<{ items: ResourceMeta[] }> {
  return apiGet<{ items: ResourceMeta[] }>('/api/admin/domain-resources')
}

export function createDomain(body: {
  domain_code: string
  domain_name: string
  description: string | null
}): Promise<{ id: number; domain_code: string; domain_name: string }> {
  return apiPost<{ id: number; domain_code: string; domain_name: string }>(
    '/api/admin/domains',
    body,
  )
}

export function updateDomain(
  domainId: number,
  body: { domain_name?: string; description?: string | null; status?: 0 | 1 },
): Promise<{ id: number }> {
  return apiPut<{ id: number }>(`/api/admin/domains/${domainId}`, body)
}

/** 停用（服务端是软停：status=0，数据不动，随时可再启用） */
export function disableDomain(domainId: number): Promise<{ id: number }> {
  return apiDelete<{ id: number }>(`/api/admin/domains/${domainId}`)
}

export function listBusinessItems(
  domainId: number,
  resource: string,
): Promise<{ items: BusinessItem[] }> {
  return apiGet<{ items: BusinessItem[] }>(`/api/admin/domains/${domainId}/${resource}`)
}

/** 写入一律包一层 fields：服务端按白名单挑列，白名单外的键会被丢弃 */
export function createBusinessItem(
  domainId: number,
  resource: string,
  fields: Record<string, unknown>,
): Promise<{ id: number }> {
  return apiPost<{ id: number }>(`/api/admin/domains/${domainId}/${resource}`, { fields })
}

export function updateBusinessItem(
  domainId: number,
  resource: string,
  itemId: number,
  fields: Record<string, unknown>,
): Promise<{ id: number }> {
  return apiPut<{ id: number }>(`/api/admin/domains/${domainId}/${resource}/${itemId}`, {
    fields,
  })
}

export function deleteBusinessItem(
  domainId: number,
  resource: string,
  itemId: number,
): Promise<{ id: number }> {
  return apiDelete<{ id: number }>(`/api/admin/domains/${domainId}/${resource}/${itemId}`)
}

/* ------------------------------------------------------------------ *
 * 审计日志（G2-8）：管理操作 / 问数审计双 tab + 筛选 + CSV 导出
 * ------------------------------------------------------------------ */

/** 动作键 → 中文名由服务端下发（前端不另抄一份，否则新增动作时界面出现英文键） */
export interface AuditAction {
  action: string
  label: string
}

export interface AdminOpRow {
  id: number
  admin_id: number
  admin_role: string | null
  action: string
  target: string | null
  /** 服务端已脱敏并还原成对象；解析失败时是 {raw: ...} */
  detail: Record<string, unknown> | null
  ip: string | null
  status: number
  created_at: string | null
  /** 服务端补的中文名：前端不自己翻译角色与动作键（两处必然漂移） */
  admin_name: string | null
  admin_role_name: string
  action_name: string
}

export interface QueryLogRow {
  id: number
  user_id: number
  api_key_id: number | null
  session_id: number | null
  question: string
  sql_text: string | null
  result_rows: number | null
  cost_ms: number | null
  created_at: string | null
}

export interface AuditPage<T> {
  items: T[]
  total: number
  limit: number
  offset: number
}

export interface AuditFilters {
  start: string
  end: string
  /** 管理操作：动作键 */
  action: string
  /** 管理操作：管理员 ID */
  adminId: string
  /** 问数审计：业务用户 ID */
  userId: string
  /** 问数审计：提问 / SQL 关键字 */
  keyword: string
}

export const EMPTY_AUDIT_FILTERS: AuditFilters = {
  start: '',
  end: '',
  action: '',
  adminId: '',
  userId: '',
  keyword: '',
}

function auditQuery(kind: 'ops' | 'queries', filters: AuditFilters, limit: number): string {
  const params = new URLSearchParams()
  params.set('limit', String(limit))
  if (filters.start) params.set('start', filters.start)
  if (filters.end) params.set('end', filters.end)
  if (kind === 'ops') {
    if (filters.action) params.set('action', filters.action)
    if (filters.adminId) params.set('admin_id', filters.adminId)
  } else {
    if (filters.userId) params.set('user_id', filters.userId)
    if (filters.keyword) params.set('keyword', filters.keyword)
  }
  return params.toString()
}

export function fetchAuditActions(): Promise<{ items: AuditAction[] }> {
  return apiGet<{ items: AuditAction[] }>('/api/admin/audit/actions')
}

export function fetchAuditOps(
  filters: AuditFilters,
  limit = 50,
): Promise<AuditPage<AdminOpRow>> {
  return apiGet<AuditPage<AdminOpRow>>(`/api/admin/audit/ops?${auditQuery('ops', filters, limit)}`)
}

export function fetchAuditQueries(
  filters: AuditFilters,
  limit = 50,
): Promise<AuditPage<QueryLogRow>> {
  return apiGet<AuditPage<QueryLogRow>>(
    `/api/admin/audit/queries?${auditQuery('queries', filters, limit)}`,
  )
}

export interface AuditExport {
  blob: Blob
  rows: number
  limit: number
  /** true = 导出到顶被截断：界面必须自报，否则文件会被当成全量 */
  truncated: boolean
}

export async function exportAudit(
  kind: 'ops' | 'queries',
  filters: AuditFilters,
): Promise<AuditExport> {
  const { blob, headers } = await apiDownload(
    `/api/admin/audit/export.csv?kind=${kind}&${auditQuery(kind, filters, 5000)}`,
  )
  const number = (name: string): number => Number(headers.get(name) ?? 0) || 0
  return {
    blob,
    rows: number('X-Export-Rows'),
    limit: number('X-Export-Limit'),
    truncated: headers.get('X-Export-Truncated') === '1',
  }
}

/* ------------------------------------------------------------------ *
 * 数据接入（G3）：数据源 / 提取任务 / 提案审批 / 首传建表
 * ------------------------------------------------------------------ */

/** 连通测试三态由服务端判定：`never`（从未检测）与 `failed` 不是一回事 */
export type DatasourceCheckState = 'never' | 'ok' | 'failed'

/** 驱动：四大关系库 + 本地只读 SQLite 演示文件 */
export type DatasourceDriver = 'mysql' | 'postgresql' | 'oracle' | 'sqlserver' | 'sqlite'

export interface DatasourceItem {
  id: number
  code: string
  name: string
  driver: DatasourceDriver
  /** 服务端给的中文驱动名：前端不另抄一份驱动表 */
  driver_label: string
  host: string
  port: number
  db_user: string
  db_name: string
  charset: string
  /** 驱动扩展参数：PostgreSQL schema/sslmode、Oracle mode、SQL Server instance */
  params: Record<string, string>
  /** 密码**环境变量名**（DS_<编码>_PASSWORD）——是名字，永远不是值 */
  secret_ref: string
  /** 只回状态不回密码：连长度都不给（约束 2） */
  secret_configured: 'configured' | 'not_configured'
  /** 密码来源：界面加密保存 / 环境变量 / 未配置 */
  password_configured: 'encrypted' | 'env' | 'none'
  domain_id: number | null
  read_only: number
  /** 1 = 平台查询源：问数 / 上传 / 权限预览都连它（全局唯一） */
  is_default: number
  status: number
  remark: string | null
  check_state: DatasourceCheckState
  last_check_at: string | null
  last_check_message: string | null
  created_at: string | null
  updated_at: string | null
}

export interface DatasourceInput {
  code: string
  name: string
  driver: DatasourceDriver
  /** sqlite 不需要主机/账号：提交 null，由服务端填固定占位值 */
  host: string | null
  /** 缺省由服务端按驱动给默认端口 */
  port: number | null
  db_user: string | null
  /** 关系库是库名/服务名；sqlite 是数据库文件绝对路径 */
  db_name: string
  charset: string | null
  params: Record<string, string> | null
  /** 只写字段：服务端加密后落库，绝不回显；不传=保持，空串=清除 */
  password?: string | null
  domain_id: number | null
  read_only: number
  remark: string | null
}

/** 连通测试结果：连不上是正常返回值（ok:false + 中文原因），不是报错 */
export interface DatasourceTestResult {
  ok: boolean
  message: string
  datasource: DatasourceItem
}

export function fetchDatasources(): Promise<{ items: DatasourceItem[]; total: number }> {
  return apiGet<{ items: DatasourceItem[]; total: number }>('/api/admin/datasources')
}

/** 请求体里没有密码字段：密码只经环境变量（服务端按编码派生变量名） */
export function createDatasource(body: DatasourceInput): Promise<DatasourceItem> {
  return apiPost<DatasourceItem>('/api/admin/datasources', body)
}

export function updateDatasource(
  dsId: number,
  body: Partial<DatasourceInput>,
): Promise<DatasourceItem> {
  return apiPut<DatasourceItem>(`/api/admin/datasources/${dsId}`, body)
}

export function setDatasourceStatus(dsId: number, status: 0 | 1): Promise<DatasourceItem> {
  return apiPost<DatasourceItem>(`/api/admin/datasources/${dsId}/status`, { status })
}

/** 设为平台查询源（全局唯一；换源会自动清掉旧的那条标记） */
export function setDefaultDatasource(dsId: number): Promise<DatasourceItem> {
  return apiPost<DatasourceItem>(`/api/admin/datasources/${dsId}/default`, {})
}

export function testDatasource(dsId: number): Promise<DatasourceTestResult> {
  return apiPost<DatasourceTestResult>(`/api/admin/datasources/${dsId}/test`, {})
}

/* ------------------------------------------------------------------ *
 * 大模型配置：可配多个，全局只启用一个
 * ------------------------------------------------------------------ */

export type LlmProvider = 'openai' | 'anthropic'

export interface LlmConfigItem {
  id: number
  code: string
  name: string
  provider: LlmProvider
  /** 服务端给的中文名：前端不另抄一份提供方表 */
  provider_name: string
  base_url: string
  model: string
  /** 密钥**环境变量名**（LLM_<编码>_API_KEY）——是名字，永远不是值 */
  secret_ref: string
  /** 只回状态不回密钥（约束 2） */
  secret_configured: 'configured' | 'not_configured'
  /** 1 = 启用中（全局唯一） */
  is_default: number
  check_state: DatasourceCheckState
  last_check_at: string | null
  last_check_message: string | null
  remark: string | null
  created_at: string | null
  updated_at: string | null
}

export interface LlmConfigInput {
  code: string
  name: string
  provider: LlmProvider
  base_url: string
  model: string
  remark: string | null
}

/** 连通测试结果：调不通是正常返回值（ok:false + 中文原因），不是报错 */
export interface LlmTestResult {
  ok: boolean
  message: string
  config: LlmConfigItem
}

export function fetchLlmConfigs(): Promise<{ items: LlmConfigItem[]; total: number }> {
  return apiGet<{ items: LlmConfigItem[]; total: number }>('/api/admin/llm-configs')
}

/** 请求体里没有密钥字段：密钥只经环境变量（服务端按编码派生变量名） */
export function createLlmConfig(body: LlmConfigInput): Promise<LlmConfigItem> {
  return apiPost<LlmConfigItem>('/api/admin/llm-configs', body)
}

/** code 不可改：改了编码就等于换了密钥变量名 */
export function updateLlmConfig(
  cfgId: number,
  body: Partial<Omit<LlmConfigInput, 'code'>>,
): Promise<LlmConfigItem> {
  return apiPut<LlmConfigItem>(`/api/admin/llm-configs/${cfgId}`, body)
}

/** 启用这一条（全局唯一；启用别的会自动让旧的失效） */
export function activateLlmConfig(cfgId: number): Promise<LlmConfigItem> {
  return apiPost<LlmConfigItem>(`/api/admin/llm-configs/${cfgId}/activate`, {})
}

export function testLlmConfig(cfgId: number): Promise<LlmTestResult> {
  return apiPost<LlmTestResult>(`/api/admin/llm-configs/${cfgId}/test`, {})
}

export function deleteLlmConfig(cfgId: number): Promise<{ deleted: boolean; id: number }> {
  return apiDelete<{ deleted: boolean; id: number }>(`/api/admin/llm-configs/${cfgId}`)
}

/** 提取任务状态：`partial` 是一等公民（一批独立提案，不该因个别失败全废） */
export type MetaJobStatus = 'pending' | 'running' | 'done' | 'partial' | 'failed'

export interface MetaJob {
  id: number
  datasource_id: number
  domain_id: number | null
  /** 任务范围；空对象 = 该库全部基表（执行时才内省出来） */
  scope: { tables?: string[] }
  status: MetaJobStatus
  status_name: string
  total_tables: number
  done_tables: number
  failed_tables: number
  skipped_tables: number
  proposal_count: number
  message: string | null
  created_by: number | null
  started_at: string | null
  finished_at: string | null
  created_at: string | null
  updated_at: string | null
  /** 服务端判定：为真就不必再轮询 */
  finished: boolean
  progress: number
}

export function fetchMetaJobs(): Promise<{ items: MetaJob[]; total: number }> {
  return apiGet<{ items: MetaJob[]; total: number }>('/api/admin/meta-jobs')
}

export function fetchMetaJob(jobId: number): Promise<MetaJob> {
  return apiGet<MetaJob>(`/api/admin/meta-jobs/${jobId}`)
}

/** 发起提取任务：立即返回 pending，任务在后台跑，靠轮询看结果 */
export function createMetaJob(body: {
  datasource_id: number
  domain_id: number | null
  tables: string[]
}): Promise<MetaJob> {
  return apiPost<MetaJob>('/api/admin/meta-jobs', body)
}

export type ProposalKind = 'table_semantics' | 'table_design'
export type ProposalStatus = 'pending' | 'approved' | 'rejected'

export interface MetaProposal {
  id: number
  job_id: number | null
  kind: ProposalKind
  kind_name: string
  datasource_id: number | null
  domain_id: number | null
  target_table: string
  /** AI 原始提案（服务端已还原成对象） */
  payload: Record<string, unknown>
  /** 管理员改过的版本；生效时以它为准（人的判断高于模型） */
  edited_payload: Record<string, unknown> | null
  edited: boolean
  confidence: number | null
  /** 1 = 置信度低于阈值：界面要显眼提示，但不阻断审批 */
  low_confidence: number
  status: ProposalStatus
  status_name: string
  reject_reason: string | null
  reviewed_by: number | null
  reviewed_at: string | null
  applied_at: string | null
  created_at: string | null
  updated_at: string | null
}

export interface ProposalCounts {
  pending: number
  approved: number
  rejected: number
}

/** 建表提案的 DDL 对照：草案（AI 写的，不执行）vs 重建（服务端真会执行的） */
export interface DdlPreview {
  draft: string | null
  rebuilt: string | null
  columns: Array<Record<string, unknown>>
  error: string | null
  same: boolean
}

/** 采纳结果：服务端回报真写了什么，界面据此显示「生效明细」 */
export interface ApplySummary {
  proposal_id: number
  kind: string
  target_table: string
  counts: Record<string, number>
  dropped_columns?: string[]
  dropped_metrics?: string[]
  warnings?: string[]
}

export interface ProposalPage {
  items: MetaProposal[]
  total: number
  limit: number
  offset: number
}

export function fetchMetaProposals(params: {
  status?: ProposalStatus | ''
  kind?: ProposalKind | ''
  limit?: number
} = {}): Promise<ProposalPage> {
  const query = new URLSearchParams()
  if (params.status) query.set('status', params.status)
  if (params.kind) query.set('kind', params.kind)
  query.set('limit', String(params.limit ?? 50))
  return apiGet<ProposalPage>(`/api/admin/meta-proposals?${query.toString()}`)
}

export function fetchProposalCounts(): Promise<ProposalCounts> {
  return apiGet<ProposalCounts>('/api/admin/meta-proposals/counts')
}

export function fetchMetaProposal(proposalId: number): Promise<MetaProposal> {
  return apiGet<MetaProposal>(`/api/admin/meta-proposals/${proposalId}`)
}

export function fetchDdlPreview(proposalId: number): Promise<DdlPreview> {
  return apiGet<DdlPreview>(`/api/admin/meta-proposals/${proposalId}/ddl-preview`)
}

/** 改提案（只在待审批时可改）；传的是**完整** payload，不是补丁 */
export function editMetaProposal(
  proposalId: number,
  payload: Record<string, unknown>,
): Promise<MetaProposal> {
  return apiPut<MetaProposal>(`/api/admin/meta-proposals/${proposalId}`, { payload })
}

/** 采纳 = 唯一会让 AI 结果影响问数的入口 */
export function approveMetaProposal(proposalId: number): Promise<ApplySummary> {
  return apiPost<ApplySummary>(`/api/admin/meta-proposals/${proposalId}/approve`, {})
}

export function rejectMetaProposal(
  proposalId: number,
  reason: string,
): Promise<MetaProposal> {
  return apiPost<MetaProposal>(`/api/admin/meta-proposals/${proposalId}/reject`, { reason })
}

// ---------------------------------------------------------------------------
// 数据上传（G4-2）
// ---------------------------------------------------------------------------

/** 列级画像（预检报告里的一行） */
export interface UploadColumnProfile {
  file_column: string
  db_column: string
  data_type: string | null
  null_rate: number
  unique_count: number
  samples: string[]
}

export interface UploadIssue {
  row_no: number
  column: string | null
  code: string
  msg: string
}

/** 预检报告：`needs_confirm` 为真时后端要求人工确认（正是本页的作用） */
export interface UploadReport {
  upload_no: string
  target_table: string | null
  upload_type: string | null
  confidence: number
  needs_confirm: boolean
  hit_columns: string[]
  missing_columns: string[]
  column_mapping: Record<string, string>
  columns: UploadColumnProfile[]
  quality: {
    total_rows: number
    error_count: number
    summary: string
    issues: UploadIssue[]
  }
  duplicate: {
    hit_count: number
    samples: Array<{ matched: boolean; count: number; sample: Record<string, unknown> }>
  }
}

/** 确认结果：mode=upsert 时 updated_rows>0 表示覆盖了原值，且不可回滚 */
export interface UploadConfirmResult {
  batch_no: string
  target_table: string
  mode: 'insert' | 'upsert'
  success_rows: number
  fail_rows: number
  inserted_rows: number
  updated_rows: number
  rollbackable: boolean
}

/** 批次行：status_name / write_mode_name / rollbackable / deletable 均由服务端给 */
export interface ImportBatch {
  id: number
  batch_no: string
  target_table: string
  total_rows: number
  success_rows: number
  fail_rows: number
  status: string
  status_name: string
  write_mode: string | null
  write_mode_name: string
  rollbackable: boolean
  deletable: boolean
  finished_at: string | null
  remark: string | null
  upload_no: string | null
  file_name: string | null
  admin_name: string | null
}

/** 预检：只读，不写业务库；返回 upload_no 供确认 */
export function uploadFile(file: File): Promise<UploadReport> {
  return apiUpload<UploadReport>('/api/upload', file)
}

/** 确认写入：这一步才真正写业务库 */
export function confirmUpload(uploadNo: string): Promise<UploadConfirmResult> {
  return apiPost<UploadConfirmResult>('/api/upload/confirm', { upload_no: uploadNo })
}

export function fetchBatches(): Promise<{ items: ImportBatch[] }> {
  return apiGet<{ items: ImportBatch[] }>('/api/upload/batches')
}

export function rollbackBatch(
  batchNo: string,
): Promise<{ batch_no: string; rolled_back_rows: number }> {
  return apiPost<{ batch_no: string; rolled_back_rows: number }>(
    `/api/upload/${encodeURIComponent(batchNo)}/rollback`,
    {},
  )
}

/** 删除批次记录（只对已回滚/失败/upsert 批次开放；服务端仍会再判一次） */
export function deleteBatchRecord(batchNo: string): Promise<{ batch_no: string; deleted: boolean }> {
  return apiDelete<{ batch_no: string; deleted: boolean }>(
    `/api/upload/batches/${encodeURIComponent(batchNo)}`,
  )
}

/** 首传文件 → AI 建表设计提案（pending；这一步不建表、不写语义层） */
export function createTableDesign(body: {
  datasource_id: number
  domain_id: number | null
  headers: string[]
  sample_rows: Array<Record<string, string>>
  domain_hint?: string | null
}): Promise<MetaProposal> {
  return apiPost<MetaProposal>('/api/admin/table-designs', body)
}

// --------------------------------------------------------------------------
// 数据查询（G4-3）：调用方只给表/列/筛选值，SQL 由服务端生成
// --------------------------------------------------------------------------

/** 当前账号有权限的数据域（/api/analysis/domains） */
export interface AnalysisDomain {
  id: number
  domain_code: string
  domain_name: string
  description?: string | null
}

export interface AnalysisColumn {
  column_name: string
  column_comment: string | null
  sample_values: string | null
}

export interface AnalysisTable {
  table_name: string
  business_name: string
  channel?: string | null
  date_range?: string | null
  columns: AnalysisColumn[]
  /** true = 该表受行级权限锚定，结果会自动按身份过滤 */
  terminal_bearing: boolean
}

export interface AnalysisSchema {
  domain: AnalysisDomain
  tables: AnalysisTable[]
  metrics: Array<Record<string, unknown>>
  disabled_metrics: string[]
}

export type FilterOp = 'eq' | 'in' | 'like' | 'gte' | 'lte'

export interface FilterCondition {
  column: string
  op: FilterOp
  values: string[]
}

export interface FilterQueryPayload {
  domain_id: number
  table: string
  columns: string[]
  filters: FilterCondition[]
  /** 每页行数，缺省 20 */
  limit?: number
  /** 跳过的行数（翻页用）；第一页不带 */
  offset?: number
  purpose?: string
}

export interface FilterQueryResult {
  columns: string[]
  rows: Array<Record<string, unknown>>
  row_count: number
  truncated: boolean
  /** 本页的每页行数（服务端 clamp 后的值，界面按它显示「每页 N 条」） */
  limit: number
  /** 本页跳过的行数 */
  offset: number
  /** 是否还有下一页（服务端多取一行判断，不是靠「这一页满了」猜的） */
  has_more: boolean
  cost_ms: number
  /** 服务端生成的 SQL（只读展示，不接受调用方改写） */
  sql: string
  permission_injected: boolean
  permission_dimensions: string[]
  permission_scope: 'terminal' | 'domain' | null
  effective_year_months: Array<[number, number]> | null
}

export function fetchAnalysisDomains(): Promise<{ items: AnalysisDomain[] }> {
  return apiGet<{ items: AnalysisDomain[] }>('/api/analysis/domains')
}

export function fetchAnalysisSchema(domainId: number): Promise<AnalysisSchema> {
  return apiGet<AnalysisSchema>(`/api/analysis/schema?domain_id=${domainId}`)
}

/** 维度筛选式查询：请求体里没有 SQL，值由服务端作为字面量转义 */
export function filterQuery(payload: FilterQueryPayload): Promise<FilterQueryResult> {
  return apiPost<FilterQueryResult>('/api/analysis/filter-query', payload)
}

// ---- 业务记忆（管理端） -------------------------------------------------- #

export interface MemoryOption {
  value: string
  label: string
}

export interface MemoryCategoryOption extends MemoryOption {
  consolidatable: boolean
}

export interface MemoryLimits {
  max_entries: number
  max_global_entries: number
  max_content_chars: number
  max_title_chars: number
}

export interface MemoryGlobalItem {
  id: number
  domain_id: number
  domain_name: string | null
  memory_key: string
  title: string
  content: string
  category: string
  category_label: string
  status: string
  status_label: string
  source: string
  source_label: string
  admin_locked: boolean
  supporting_user_count: number
  confidence: number | null
  activation_reason: string | null
  version: number
  reviewed_at: string | null
  activated_at: string | null
  archived_reason: string | null
  created_at: string | null
  updated_at: string | null
}

export interface MemoryUserItem {
  id: number
  user_id: number
  user_name: string | null
  domain_id: number
  domain_name: string | null
  memory_key: string
  title: string
  content: string
  category: string
  category_label: string
  source: string
  source_label: string
  relation: string
  relation_label: string
  status: string
  status_label: string
  archived_reason: string | null
  version: number
  evidence_count: number
  created_at: string | null
  updated_at: string | null
}

export interface MemoryRunItem {
  id: number
  run_type: string
  run_type_label: string
  triggered_by: number | null
  scope_domain_id: number | null
  scope_user_id: number | null
  status: string
  status_label: string
  stats: Record<string, unknown>
  error_message: string | null
  started_at: string | null
  heartbeat_at: string | null
  finished_at: string | null
  created_at: string | null
}

export interface MemoryGlobalPage {
  items: MemoryGlobalItem[]
  total: number
  limits: MemoryLimits
  statuses: MemoryOption[]
  categories: MemoryCategoryOption[]
}

export interface MemoryUserPage {
  items: MemoryUserItem[]
  total: number
  limits: MemoryLimits
  statuses: MemoryOption[]
  categories: MemoryCategoryOption[]
}

function queryString(params: Record<string, string | number | null | undefined>): string {
  const parts = Object.entries(params)
    .filter(([, value]) => value !== undefined && value !== null && value !== '')
    .map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`)
  return parts.length ? `?${parts.join('&')}` : ''
}

export interface MemoryGlobalFilter {
  domain_id?: number | null
  status?: string | null
  keyword?: string | null
  limit?: number
  offset?: number
}

export function fetchMemoryGlobals(filter: MemoryGlobalFilter = {}): Promise<MemoryGlobalPage> {
  return apiGet<MemoryGlobalPage>(`/api/admin/memory/globals${queryString({ ...filter })}`)
}

export function createMemoryGlobal(body: {
  domain_id: number
  title: string
  content: string
  category: string
  status: string
}): Promise<MemoryGlobalItem> {
  return apiPost<MemoryGlobalItem>('/api/admin/memory/globals', body)
}

export function updateMemoryGlobal(
  globalId: number,
  body: { title: string; content: string; category: string },
): Promise<MemoryGlobalItem> {
  return apiPut<MemoryGlobalItem>(`/api/admin/memory/globals/${globalId}`, body)
}

export function activateMemoryGlobal(globalId: number): Promise<MemoryGlobalItem> {
  return apiPost<MemoryGlobalItem>(`/api/admin/memory/globals/${globalId}/activate`, {})
}

export function archiveMemoryGlobal(
  globalId: number,
  reason?: string,
): Promise<MemoryGlobalItem> {
  return apiPost<MemoryGlobalItem>(
    `/api/admin/memory/globals/${globalId}/archive`,
    { reason: reason || null },
  )
}

export interface MemoryUserFilter {
  domain_id?: number | null
  user_id?: number | null
  status?: string | null
  keyword?: string | null
  limit?: number
  offset?: number
}

export function fetchMemoryUsers(filter: MemoryUserFilter = {}): Promise<MemoryUserPage> {
  return apiGet<MemoryUserPage>(`/api/admin/memory/users${queryString({ ...filter })}`)
}

export function archiveMemoryUser(
  memoryId: number,
  reason: string,
): Promise<{ archived: boolean; id: number }> {
  return apiPost<{ archived: boolean; id: number }>(
    `/api/admin/memory/users/${memoryId}/archive`,
    { reason },
  )
}

export function fetchMemoryRuns(limit = 20): Promise<{ items: MemoryRunItem[] }> {
  return apiGet<{ items: MemoryRunItem[] }>(`/api/admin/memory/runs${queryString({ limit })}`)
}

export function triggerMemoryConsolidate(): Promise<{ accepted: boolean }> {
  return apiPost<{ accepted: boolean }>('/api/admin/memory/consolidate', {})
}
