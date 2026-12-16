// 浏览器端 HTTP 封装：会话只走 HttpOnly Cookie。
// 这里不读写 localStorage、不设 Authorization —— 令牌对前端不可见。

import { getLanguage, tr } from '../i18n';

export const UNAUTHORIZED_EVENT = 'gx-unauthorized'

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

async function fail(response: Response): Promise<never> {
  let detail = tr("请求失败，请稍后重试")
  try {
    const body: unknown = await response.json()
    if (
      body &&
      typeof body === 'object' &&
      'detail' in body &&
      typeof (body as { detail: unknown }).detail === 'string'
    ) {
      detail = (body as { detail: string }).detail
    }
  } catch {
    // 非 JSON 错误体不解析，保留通用中文提示
  }
  throw new ApiError(response.status, detail)
}

function handleUnauthorized(response: Response): void {
  if (response.status === 401) {
    window.dispatchEvent(new Event(UNAUTHORIZED_EVENT))
  }
}

export async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set('Accept-Language', getLanguage())
  headers.set('X-Language', getLanguage())
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }
  const response = await fetch(path, {
    ...init,
    headers,
    credentials: 'same-origin',
  })
  handleUnauthorized(response)
  if (!response.ok) {
    return fail(response)
  }
  return (await response.json()) as T
}

export async function requestText(path: string): Promise<string> {
  const response = await fetch(path, { credentials: 'same-origin' })
  handleUnauthorized(response)
  if (!response.ok) {
    return fail(response)
  }
  return response.text()
}
