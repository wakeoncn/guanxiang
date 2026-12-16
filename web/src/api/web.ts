import { DEFAULT_DEPTH, type DepthKey } from '../depth'
import { request, requestText } from './client'

export type Domain = {
  id: number
  domain_code: string
  domain_name: string
  description?: string | null
}

export type ColumnMeta = {
  column_name: string
  column_comment?: string | null
  sample_values?: string | null
}

export type TableMeta = {
  table_name: string
  business_name?: string | null
  columns: ColumnMeta[]
}

export type Schema = {
  domain: { id: number; domain_name: string; domain_code: string }
  tables: TableMeta[]
  metrics: unknown[]
  disabled_metrics: unknown[]
}

export type Thread = {
  id: number
  domain_id: number
  domain_ids?: number[]
  domains?: { id: number; domain_name: string }[]
  depth?: DepthKey
  title: string
  ask_count: number
  last_ask_at?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export type AskSummary = {
  id: number
  seq: number
  question: string
  depth?: DepthKey
  status: AskStatusKind
  stage?: string | null
  report_ready: boolean
  created_at?: string | null
  finished_at?: string | null
}

export type AskStatusKind = 'pending' | 'running' | 'done' | 'failed'

export type AskStep = {
  step?: number
  action?: string
  sql?: string
  purpose?: string
  row_count?: number | null
  cost_ms?: number | null
  chart_id?: string | null
  error?: string | null
}

export type Chart = {
  id: string
  type: string
  title: string
  unit?: string
  insight?: string
  labels: (string | number)[]
  series: { name: string; values: number[] }[]
}

export type Warning = { code: string; message: string }

export type AskStatus = {
  id: number
  thread_id: number
  seq: number
  question: string
  depth?: DepthKey
  status: AskStatusKind
  stage?: string | null
  answer_md?: string | null
  charts: Chart[]
  steps: AskStep[]
  warnings: Warning[]
  error?: string | null
  report_ready: boolean
  cost_ms?: number | null
  prompt_tokens?: number | null
  completion_tokens?: number | null
  created_at?: string | null
  finished_at?: string | null
}

export type ThreadDetail = { thread: Thread; asks: AskSummary[] }

export type FilterCondition = {
  column: string
  op: 'eq' | 'in' | 'like' | 'gte' | 'lte'
  values: string[]
}

export type FilterPayload = {
  domain_id: number
  table: string
  columns: string[]
  filters: FilterCondition[]
  limit?: number
  offset?: number
}

export type FilterResult = {
  columns: string[]
  rows: Record<string, unknown>[]
  row_count: number
  truncated: boolean
  limit: number
  offset: number
  has_more: boolean
  sql: string
  // 权限范围：denied = 当前账号在该域无可见范围，空结果不是「没数据」
  permission_scope?: 'terminal' | 'domain' | 'denied'
  notice?: string
}

export const listDomains = () => request<{ items: Domain[] }>('/api/web/domains')

export const getSchema = (domainId: number) =>
  request<Schema>(`/api/web/schema?domain_id=${domainId}`)

export const listThreads = () =>
  request<{ items: Thread[] }>('/api/web/threads')

export const createThread = (
  domainIds: number[],
  question: string,
  depth: DepthKey = DEFAULT_DEPTH,
) =>
  request<{ thread_id: number; ask: { id: number; seq: number } }>(
    '/api/web/threads',
    {
      method: 'POST',
      body: JSON.stringify({ domain_ids: domainIds, question, depth }),
    },
  )

export const getThread = (threadId: number) =>
  request<ThreadDetail>(`/api/web/threads/${threadId}`)

export const createAsk = (
  threadId: number,
  question: string,
  depth?: DepthKey,
) =>
  request<{ thread_id: number; ask: { id: number; seq: number } }>(
    `/api/web/threads/${threadId}/asks`,
    {
      method: 'POST',
      body: JSON.stringify(depth ? { question, depth } : { question }),
    },
  )

export const getAsk = (askId: number) =>
  request<AskStatus>(`/api/web/asks/${askId}`)

export type AskEvent =
  | {
      type: 'snapshot'
      status: AskStatusKind
      stage?: string | null
      depth?: DepthKey
      answer_md?: string | null
      steps: AskStep[]
      charts: Chart[]
      warnings: Warning[]
      error?: string | null
      report_ready: boolean
    }
  | { type: 'stage'; stage: string }
  | { type: 'step'; step: AskStep; index: number }
  | { type: 'text'; text: string }
  | { type: 'note'; text: string }
  | { type: 'done'; report_ready?: boolean }
  | { type: 'failed'; error?: string }

export type RetryMode = 'analysis' | 'layout'

const EVENT_TYPES = ['snapshot', 'stage', 'step', 'text', 'note', 'done', 'failed']

/**
 * 订阅实时进度（SSE）。返回取消订阅函数；浏览器不支持或连接失败时
 * 调用 onError，由页面退回轮询。
 */
export function subscribeAsk(
  askId: number,
  onEvent: (event: AskEvent) => void,
  onError?: () => void,
): () => void {
  if (typeof EventSource === 'undefined') {
    onError?.()
    return () => {}
  }
  const source = new EventSource(`/api/web/asks/${askId}/events`, {
    withCredentials: true,
  })
  const listeners = EVENT_TYPES.map((type) => {
    const handler = (event: MessageEvent) => {
      if (!event.data) return
      try {
        onEvent(JSON.parse(event.data) as AskEvent)
      } catch {
        /* 忽略无法解析的帧 */
      }
    }
    source.addEventListener(type, handler as EventListener)
    return [type, handler] as const
  })
  source.onerror = () => onError?.()
  return () => {
    for (const [type, handler] of listeners) {
      source.removeEventListener(type, handler as EventListener)
    }
    source.close()
  }
}

export const retryAsk = (askId: number) =>
  request<{ mode: RetryMode; ask_id: number }>(
    `/api/web/asks/${askId}/retry`,
    { method: 'POST' },
  )

export const getReport = (askId: number) =>
  requestText(`/api/web/asks/${askId}/report`)

export const deleteThread = (threadId: number) =>
  request<{ deleted: boolean }>(`/api/web/threads/${threadId}`, {
    method: 'DELETE',
  })

export const filterQuery = (payload: FilterPayload) =>
  request<FilterResult>('/api/web/filter-query', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

// ---- 业务记忆 ------------------------------------------------------------ #

export type MemoryCategory = {
  value: string
  label: string
  consolidatable: boolean
}

export type UserMemory = {
  id: number
  memory_key: string
  title: string
  content: string
  category: string
  category_label: string
  source: string
  source_label: string
  relation: string
  relation_label: string
  global_memory_id?: number | null
  version: number
  evidence_count: number
  created_at?: string | null
  updated_at?: string | null
}

export type GlobalMemoryBrief = {
  id: number
  memory_key: string
  title: string
  content: string
  category: string
  category_label: string
  supporting_user_count: number
  source: string
  source_label: string
  updated_at?: string | null
}

export type MemoryList = {
  items: UserMemory[]
  globals: GlobalMemoryBrief[]
  limits: { max_entries: number; max_content_chars: number; max_title_chars: number }
  categories: MemoryCategory[]
  relations: { value: string; label: string }[]
}

export type MemoryInput = {
  domain_id: number
  title: string
  content: string
  category: string
}

export type CorrectionResult = { id: number; status: string }

export const listMemories = (domainId: number) =>
  request<MemoryList>(`/api/web/memories?domain_id=${domainId}`)

export const createMemory = (payload: MemoryInput) =>
  request<UserMemory>('/api/web/memories', {
    method: 'POST',
    body: JSON.stringify(payload),
  })

export const updateMemory = (
  memoryId: number,
  payload: Omit<MemoryInput, 'domain_id'>,
) =>
  request<UserMemory>(`/api/web/memories/${memoryId}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })

export const deleteMemory = (memoryId: number) =>
  request<{ deleted: boolean }>(`/api/web/memories/${memoryId}`, {
    method: 'DELETE',
  })

export const submitCorrection = (
  askId: number,
  content: string,
  categoryHint?: string,
) =>
  request<CorrectionResult>(`/api/web/asks/${askId}/corrections`, {
    method: 'POST',
    body: JSON.stringify({ content, category_hint: categoryHint || null }),
  })
