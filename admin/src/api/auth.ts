import { apiGet } from './client'
import { tr } from '../i18n';

export interface Me {
  user_id: number | null
  admin_id: number | null
  name: string | null
}

export interface LoginResult {
  token: string
  admin_id: number
  user_id: number | null
  name: string
  role: string | null
  is_admin?: boolean
}

/**
 * 用户名 + 口令登录。
 *
 * 刻意不用 `apiPost`：客户端对 401 的统一处理是「清 token + 广播失效 + 提示登录已过期」，
 * 那是给**已登录**请求准备的；登录接口的 401 意思是「用户名或密码不正确」，
 * 交给用户看。所以这里直连 fetch，只把后端的 detail 原样上抛。
 */
export async function login(username: string, password: string): Promise<LoginResult> {
  let resp: Response
  try {
    resp = await fetch('/api/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ username, password }),
    })
  } catch {
    throw new Error(tr("网络连接失败，请检查网络后重试"))
  }

  if (!resp.ok) {
    let detail = ''
    try {
      const data: unknown = await resp.json()
      if (
        typeof data === 'object' && data !== null &&
        typeof (data as { detail?: unknown }).detail === 'string'
      ) {
        detail = (data as { detail: string }).detail
      }
    } catch {
      // 非 JSON 响应（网关错误页等）：退回通用文案
    }
    throw new Error(detail || `登录失败（HTTP ${resp.status}）`)
  }

  return (await resp.json()) as LoginResult
}

export function fetchMe(): Promise<Me> {
  return apiGet<Me>('/api/auth/me')
}
