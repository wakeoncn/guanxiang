/**
 * 用户与组织页（G2）：检索 → 详情 + 权限快照 → 启用/停用；组织树只读。
 *
 * 三条与其它页一致的规矩：
 *  1. **不自己编数据**：手机号用服务端打码值，身份层级名、Key 可用性都由服务端给。
 *  2. **加载失败 ≠ 没有数据**：检索失败时显示原因 + 重试，不摆「未找到用户」。
 *  3. **停用要说清后果**：`sys_user.status` 是取数开关，确认面板列明「谁、多少把 Key」。
 */
import { useCallback, useEffect, useState } from 'react'
import { fetchUserDetail, searchUsers, type AdminUser, type UserDetail } from '../api/admin'
import OrgTreePanel from '../components/OrgTreePanel'
import UserDetailPanel from '../components/UserDetailPanel'
import { tr } from '../i18n';

/** 状态筛选（停用某人之后还要能把他找回来） */
type StatusFilter = 'all' | '1' | '0'

const STATUS_OPTIONS: Array<{ value: StatusFilter; label: string }> = [
  { value: 'all', label: tr("全部状态") },
  { value: '1', label: tr("启用中") },
  { value: '0', label: tr("已停用") },
]

function statusOf(filter: StatusFilter): 0 | 1 | undefined {
  return filter === 'all' ? undefined : filter === '1' ? 1 : 0
}

export default function UsersPage() {
  const [keyword, setKeyword] = useState('')
  const [status, setStatus] = useState<StatusFilter>('all')
  // null = 尚未检索（含检索失败）：与「检索到了但没有匹配」严格区分
  const [items, setItems] = useState<AdminUser[] | null>(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [detail, setDetail] = useState<UserDetail | null>(null)
  const [detailError, setDetailError] = useState('')
  const [detailLoading, setDetailLoading] = useState(false)

  const runSearch = useCallback(async (text: string, filter: StatusFilter) => {
    setLoading(true)
    setError('')
    try {
      const result = await searchUsers(text.trim(), 50, statusOf(filter))
      setItems(result.items)
    } catch (e) {
      setItems(null)
      setError(e instanceof Error && e.message ? e.message : tr("检索用户失败，请稍后重试"))
    } finally {
      setLoading(false)
    }
  }, [])

  const openDetail = useCallback(async (userId: number) => {
    setDetailLoading(true)
    setDetailError('')
    try {
      setDetail(await fetchUserDetail(userId))
    } catch (e) {
      setDetail(null)
      setDetailError(e instanceof Error && e.message ? e.message : tr("加载用户详情失败，请稍后重试"))
    } finally {
      setDetailLoading(false)
    }
  }, [])

  // 进入页面先给一屏数据（空关键字 = 前 50 个用户），而不是让人对着空表发呆
  useEffect(() => {
    void runSearch('', 'all')
  }, [runSearch])

  const reload = useCallback(() => {
    void runSearch(keyword, status)
    if (detail) void openDetail(detail.id)
  }, [detail, keyword, openDetail, runSearch, status])

  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="admin-panel-header">
          <span>{tr("用户检索")}</span>
        </div>
        <div className="panel-form">
          <div className="field-row">
            <label className="field field-inline">
              <span>{tr("关键字")}</span>
              <input
                className="input"
                aria-label={tr("用户检索")}
                placeholder={tr("姓名 / 账号 / 手机号")}
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void runSearch(keyword, status)
                }}
              />
            </label>
            <label className="field field-inline">
              <span>{tr("状态")}</span>
              <select
                className="input"
                aria-label={tr("状态筛选")}
                value={status}
                onChange={(e) => {
                  const next = e.target.value as StatusFilter
                  setStatus(next)
                  // 立即重查：停用之后要能马上筛出「已停用」的那批人
                  void runSearch(keyword, next)
                }}
              >
                {STATUS_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            <button
              type="button"
              className="btn btn-primary"
              disabled={loading}
              onClick={() => void runSearch(keyword, status)}
            >
              {tr("搜索")}
            </button>
          </div>
          <div className="panel-note">
            {tr("手机号一律以打码形式返回（138****0000）；需要原始号码的场景请另立接口并审计。")}
          </div>
        </div>

        {error ? (
          <div className="alert alert-error alert-action" role="alert">
            <span>{error}</span>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => void runSearch(keyword, status)}
            >
              {tr("重试")}
            </button>
          </div>
        ) : null}

        <table className="admin-table">
          <thead>
            <tr>
              <th>{tr("姓名")}</th>
              <th>{tr("账号")}</th>
              <th>{tr("职位")}</th>
              <th>{tr("手机号")}</th>
              <th>{tr("状态")}</th>
              <th>{tr("操作")}</th>
            </tr>
          </thead>
          <tbody>
            {loading ? (
              <tr>
                <td colSpan={6}>
                  <div className="empty-state">{tr("正在检索…")}</div>
                </td>
              </tr>
            ) : items === null ? (
              <tr>
                <td colSpan={6}>
                  <div className="empty-state">{tr("用户列表未加载，请查看上方提示后重试")}</div>
                </td>
              </tr>
            ) : items.length === 0 ? (
              <tr>
                <td colSpan={6}>
                  <div className="empty-state">{tr("未找到匹配的用户")}</div>
                </td>
              </tr>
            ) : (
              items.map((item) => (
                <tr key={item.id}>
                  <td>{item.name}</td>
                  <td>{item.username ?? '—'}</td>
                  <td>{item.position ?? '—'}</td>
                  <td>{item.phone_masked ?? '—'}</td>
                  <td>
                    <span className={`status-tag ${item.status === 1 ? 'ok' : 'err'}`}>
                      {item.status === 1 ? tr("启用中") : tr("已停用")}
                    </span>
                  </td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-ghost"
                      aria-label={`查看${item.name}详情`}
                      onClick={() => void openDetail(item.id)}
                    >
                      {tr("详情")}
                    </button>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </section>

      {detailError ? (
        <div className="alert alert-error" role="alert">
          {detailError}
        </div>
      ) : null}
      {detailLoading ? (
        <section className="admin-panel">
          <div className="empty-state">{tr("正在加载用户详情…")}</div>
        </section>
      ) : detail ? (
        <UserDetailPanel detail={detail} onChanged={reload} />
      ) : null}

      <OrgTreePanel />
    </div>
  )
}
