/**
 * API 客户端：泛型 fetch 助手。
 *
 * - 自动附带 JWT Bearer（token 存 localStorage）
 * - 401 → 清除 token 并广播 UNAUTHORIZED_EVENT（App 监听后回到登录页）
 * - 后端 FastAPI 错误结构 {detail} → 中文错误信息上抛；网络故障给明确中文文案
 */

import { getLanguage, tr } from '../i18n';

const TOKEN_KEY = 'guanxiang_token'

export const UNAUTHORIZED_EVENT = 'guanxiang:unauthorized'

export interface ApiError extends Error {
  status: number
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY)
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token)
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY)
}

/**
 * 从错误响应体里取出可读原因。
 *
 * 后端已统一返回中文字符串 detail；这里保留数组分支，是为了兼容
 * 旧版本/网关直接透传的 FastAPI 校验错误——只写「请求失败（HTTP 422）」
 * 等于把原因丢在服务端，用户拿不到任何可定位的信息。
 */
function errorText(data: unknown): string {
  if (!data || typeof data !== 'object') return ''
  const detail = (data as { detail?: unknown }).detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const parts = detail.map((item) => {
      if (typeof item === 'string') return item
      if (!item || typeof item !== 'object') return tr("参数不合法")
      const loc = (item as { loc?: unknown }).loc
      const field = Array.isArray(loc)
        ? loc.filter((part): part is string => typeof part === 'string' && part !== 'body').pop()
        : undefined
      const msg = (item as { msg?: unknown }).msg
      const reason = typeof msg === 'string' && msg ? msg : tr("参数不合法")
      return field ? `${field}：${reason}` : reason
    })
    return parts.length ? `请求参数有误：${parts.join('；')}` : ''
  }
  if (detail && typeof detail === 'object') {
    const message = (detail as { message?: unknown }).message
    return typeof message === 'string' && message ? message : tr("请求参数有误")
  }
  return ''
}

/** 带鉴权与统一错误处理的请求；返回原始响应（调用方决定怎么读 body）。 */
async function send(path: string, init: RequestInit = {}): Promise<Response> {
  const headers = new Headers(init.headers)
  headers.set('Accept', 'application/json')
  headers.set('Accept-Language', getLanguage())
  headers.set('X-Language', getLanguage())
  const token = getToken()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  // FormData 必须**不**设 Content-Type：浏览器要自己补 multipart 的 boundary，
  // 手动写成 application/json 会让后端直接 422（文件读不到）
  if (init.body !== undefined && !(init.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }

  let resp: Response
  try {
    resp = await fetch(path, { ...init, headers })
  } catch {
    throw new Error(tr("网络连接失败，请检查网络后重试"))
  }

  if (resp.status === 401) {
    clearToken()
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
    throw new Error(tr("登录已过期，请重新登录"))
  }

  if (!resp.ok) {
    const fallback = `请求失败（HTTP ${resp.status}）`
    let detail = fallback
    try {
      const data: unknown = await resp.json()
      detail = errorText(data) || fallback
      const code = (data as { error_code?: unknown } | null)?.error_code
      if (typeof code === 'string' && code && !detail.includes(code)) {
        detail = `${detail}（错误码 ${code}）`
      }
    } catch {
      // 保留默认中文文案
    }
    const err = new Error(detail) as ApiError
    err.status = resp.status
    throw err
  }

  return resp
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const resp = await send(path, init)
  if (resp.status === 204) return undefined as T
  return (await resp.json()) as T
}

export function apiGet<T>(path: string): Promise<T> {
  return request<T>(path)
}

export function apiPost<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: 'POST', body: JSON.stringify(body) })
}

export function apiPut<T>(path: string, body: unknown): Promise<T> {
  return request<T>(path, { method: 'PUT', body: JSON.stringify(body) })
}

/** 文件上传（multipart/form-data）：字段名与后端 `UploadFile = File(...)` 对齐 */
export function apiUpload<T>(path: string, file: File, field = 'file'): Promise<T> {
  const form = new FormData()
  form.append(field, file)
  return request<T>(path, { method: 'POST', body: form })
}

export function apiDelete<T>(path: string): Promise<T> {
  return request<T>(path, { method: 'DELETE' })
}

/**
 * 下载类响应（如审计 CSV 导出）。
 *
 * 刻意不走 `<a href>`：下载接口同样要求 Bearer 鉴权，链接带不上请求头；
 * 而且只有读到响应头，界面才能如实告知「这份导出被截断了」。
 */
export async function apiDownload(
  path: string,
): Promise<{ blob: Blob; headers: Headers }> {
  const resp = await send(path)
  return { blob: await resp.blob(), headers: resp.headers }
}
