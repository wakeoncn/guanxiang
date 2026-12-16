import { request } from './client'

export type AuthConfig = {
  login_enabled: boolean
  mode: string
}

export type Me = {
  user_id: number
  name: string
  domain_count: number
}

export const getAuthConfig = () => request<AuthConfig>('/api/auth/web/config')

export const getMe = () => request<Me>('/api/web/me')

export const webLogin = (username: string, password: string) =>
  request<{ user_id: number; name: string }>('/api/auth/web/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })

export const logout = () =>
  request<{ ok: boolean }>('/api/auth/web/logout', { method: 'POST' })
