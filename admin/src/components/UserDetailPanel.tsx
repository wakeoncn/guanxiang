/**
 * 用户详情（G2）：档案 + 权限快照 + 启停。
 *
 * 「停用」不是改个标记：`sys_user.status` 是取数链路的开关（API Key 解析、
 * SSO 登录都要求 status=1）。所以确认面板必须把后果说全 —— 尤其「他手上
 * 还有几把生效中的 Key 会一起失效」——而不是一句「确定要停用吗」。
 * 权限数据本身不动：恢复时原样生效。
 */
import { useEffect, useState } from 'react'
import { setUserStatus, type UserDetail } from '../api/admin'
import { tr } from '../i18n';

function time(value: string | null | undefined): string {
  return value ? value.replace('T', ' ').slice(0, 19) : '—'
}

function listOr(values: string[], empty = '—'): string {
  return values.length > 0 ? values.join('、') : empty
}

export default function UserDetailPanel({
  detail,
  onChanged,
}: {
  detail: UserDetail
  onChanged: () => void
}) {
  const [confirming, setConfirming] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')

  // 切换用户时清掉上一位的确认面板与提示，避免「按了确认却作用在别人身上」
  useEffect(() => {
    setConfirming(false)
    setError('')
    setMessage('')
  }, [detail.id])

  const disabled = detail.status === 0
  const target: 0 | 1 = disabled ? 1 : 0

  const submit = async () => {
    setBusy(true)
    setError('')
    setMessage('')
    try {
      await setUserStatus(detail.id, target)
      setMessage(target === 0 ? `已停用用户：${detail.name}` : `已启用用户：${detail.name}`)
      setConfirming(false)
      onChanged()
    } catch (e) {
      setError(e instanceof Error && e.message ? e.message : tr("操作失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="admin-panel">
      <div className="admin-panel-header">
        <span>
          {detail.name}
          <span className={`status-tag ${disabled ? 'err' : 'ok'}`}>
            {disabled ? tr("已停用") : tr("启用中")}
          </span>
        </span>
        <button
          type="button"
          className={disabled ? 'btn btn-primary' : 'btn btn-ghost'}
          aria-label={disabled ? tr("启用该用户") : tr("停用该用户")}
          disabled={busy}
          onClick={() => setConfirming(true)}
        >
          {disabled ? tr("启用") : tr("停用")}
        </button>
      </div>

      {error ? (
        <div className="alert alert-error" role="alert">
          {error}
        </div>
      ) : null}
      {message ? <div className="alert">{message}</div> : null}

      {confirming ? (
        <div className="panel-form" aria-label={tr("用户启停确认")}>
          <div className="alert alert-error">
            {target === 0
              ? `停用后 ${detail.name} 立即无法取数：控制台查询与${
                  detail.active_api_keys.length > 0
                    ? `其 ${detail.active_api_keys.length} 把生效中的 API Key`
                    : tr("其 API Key")
                }一并失效。权限数据不改动，重新启用后原样生效。`
              : `启用后 ${detail.name} 恢复取数，权限按其现有身份与规则生效。`}
          </div>
          <div className="form-actions">
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy}
              onClick={() => void submit()}
            >
              {tr("确认")}{target === 0 ? tr("停用") : tr("启用")}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              disabled={busy}
              onClick={() => setConfirming(false)}
            >
              {tr("取消")}
            </button>
          </div>
        </div>
      ) : null}

      <div className="panel-form">
        <div className="field-row">
          <span className="chip">{tr("账号")} {detail.username ?? '—'}</span>
          <span className="chip">{tr("职位")} {detail.position ?? '—'}</span>
          <span className="chip">{tr("手机号")} {detail.phone_masked ?? '—'}</span>
          <span className="chip">
            {tr("组织")} {detail.org_node ? detail.org_node.name : (detail.org_id ?? '—')}
          </span>
        </div>
        <div className="panel-note">
          {tr("创建于")} {time(detail.created_at)} {tr("· 更新于")} {time(detail.updated_at)} {tr("· 用户 ID")} {detail.id}
        </div>
      </div>

      <div className="admin-panel-header">{tr("权限快照")}</div>
      <table className="admin-table">
        <tbody>
          <tr>
            <th>{tr("身份")}</th>
            <td>
              {detail.identity.length === 0 ? (
                tr("—（无身份：强管控维度下取不到数据）")
              ) : (
                <ul className="todo-list">
                  {detail.identity.map((item) => (
                    <li
                      className="todo-item"
                      key={`${item.scope_type}-${item.node_id ?? ''}`}
                    >
                      <div className="todo-main">
                        <span className="todo-title">
                          {item.scope_label}
                          {item.node_name ? ` · ${item.node_name}` : ''}
                          {item.scope_type === 'node'
                            ? item.include_descendants
                              ? tr("（含下级）")
                              : tr("（仅本节点）")
                            : ''}
                        </span>
                        <span className="cell-sub">{tr("来源")} {item.source ?? '—'}</span>
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </td>
          </tr>
          <tr>
            <th>{tr("数据域")}</th>
            <td>
              {detail.domains.length === 0
                ? tr("—（无数据域授权：任何查询都会被拒）")
                : listOr(detail.domains.map((d) => d.domain_name))}
            </td>
          </tr>
          <tr>
            <th>{tr("分类")}</th>
            <td>{listOr(detail.category_perms, tr("—（不限制）"))}</td>
          </tr>
          <tr>
            <th>{tr("生效中的 API Key")}</th>
            <td>
              {detail.active_api_keys.length === 0
                ? '—'
                : detail.active_api_keys
                    .map(
                      (k) =>
                        `${k.key_prefix}…（${k.name}，${
                          k.expires_at ? `过期 ${time(k.expires_at)}` : tr("长期有效")
                        }）`,
                    )
                    .join('；')}
            </td>
          </tr>
        </tbody>
      </table>
      <div className="panel-note">
        {tr("逐维度的规则值请在「权限规则」页查看与配置；本页只汇总他凭什么能看到数据。")}
      </div>
    </section>
  )
}
