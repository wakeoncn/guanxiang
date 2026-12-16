import { useSyncExternalStore } from 'react'

/**
 * 全局数据域选择：首页（多选）、快速查询与业务记忆（单选）共用一份状态，
 * 写入非 HttpOnly 的 Cookie，刷新、前进后退、切换页面都不丢。
 * Cookie 只存数据域 id，不含任何数据内容。
 */
const COOKIE_NAME = 'guanxiang_domains'
const COOKIE_MAX_AGE = 60 * 60 * 24 * 180
const SEPARATOR = '-'

let cachedRaw: string | null = null
let cachedIds: number[] = []
const listeners = new Set<() => void>()

function cookieSuffix(): string {
  const secure =
    typeof location !== 'undefined' && location.protocol === 'https:' ? '; Secure' : ''
  return `; path=/; SameSite=Lax${secure}`
}

function readRaw(): string {
  if (typeof document === 'undefined') return ''
  const prefix = `${COOKIE_NAME}=`
  for (const part of document.cookie.split(';')) {
    const item = part.trim()
    if (item.startsWith(prefix)) return decodeURIComponent(item.slice(prefix.length))
  }
  return ''
}

/** Cookie 是否存在（空选择也保留 key，用于区分「没选过」和「主动清空」）。 */
export function hasSelectionCookie(): boolean {
  if (typeof document === 'undefined') return false
  const prefix = `${COOKIE_NAME}=`
  return document.cookie.split(';').some((part) => part.trim().startsWith(prefix))
}

function parse(raw: string): number[] {
  const seen = new Set<number>()
  const ids: number[] = []
  for (const token of raw.split(SEPARATOR)) {
    const id = Number(token)
    if (Number.isInteger(id) && id > 0 && !seen.has(id)) {
      seen.add(id)
      ids.push(id)
    }
  }
  return ids
}

function write(ids: number[]): void {
  if (typeof document === 'undefined') return
  // 空选择也写入（值为空），保留 key 才能区分「没选过」与「用户主动清空」。
  document.cookie = `${COOKIE_NAME}=${ids.join(SEPARATOR)}; max-age=${COOKIE_MAX_AGE}${cookieSuffix()}`
}

function notify(): void {
  for (const listener of listeners) listener()
}

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

/** 读取当前选择（Cookie 变了才重新解析，保证快照引用稳定） */
export function getSelectedDomainIds(): number[] {
  const raw = readRaw()
  if (raw !== cachedRaw) {
    cachedRaw = raw
    cachedIds = parse(raw)
  }
  return cachedIds
}

/** 覆盖全局选择并写入 Cookie */
export function setSelectedDomainIds(ids: number[]): void {
  const unique: number[] = []
  for (const id of ids) {
    if (Number.isInteger(id) && id > 0 && !unique.includes(id)) unique.push(id)
  }
  write(unique)
  cachedRaw = null
  notify()
}

/** 按当前账号可见的数据域收敛选择：丢弃不可见的，空则回落到首个可见域。
 *
 * `allowEmpty` 用于首页：用户主动清空后保持空选择（交给界面提示至少选一个），
 * 但「从没选过」仍默认首个可见域。快速查询/业务记忆保持默认行为，避免单域
 * 选择器出现空值。
 */
export function reconcileDomainSelection(
  availableIds: number[],
  { allowEmpty = false }: { allowEmpty?: boolean } = {},
): number[] {
  const current = getSelectedDomainIds()
  const valid = current.filter((id) => availableIds.includes(id))
  let next: number[]
  if (valid.length > 0) {
    next = valid
  } else if (allowEmpty && current.length === 0 && hasSelectionCookie()) {
    // 只有「用户主动清空」（Cookie 存在但值为空）才保持空；
    // 已保存的域全部失去权限时仍回落到首个可见域。
    next = []
  } else {
    next = availableIds.slice(0, 1)
  }
  if (next.length !== current.length || next.some((id, index) => id !== current[index])) {
    setSelectedDomainIds(next)
  }
  return next
}

export function useDomainSelection(): [number[], (ids: number[]) => void] {
  const ids = useSyncExternalStore(subscribe, getSelectedDomainIds, getSelectedDomainIds)
  return [ids, setSelectedDomainIds]
}
