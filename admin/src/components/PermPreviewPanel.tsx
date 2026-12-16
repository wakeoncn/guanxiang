/**
 * 可见范围预览面板（G2 权限规则页下半部分）。
 *
 * 保存规则前必须能回答：**这样配，这个人到底还能看到多少行？**
 * 面板只呈现服务端计数结果（含无法计数时的原因），绝不替服务端估算。
 */
import type { PermPreview } from '../api/admin'
import { tr } from '../i18n';

const SKIP_REASONS: Record<string, string> = {
  denies_all: tr("强管控维度无规则 → 查询返回空结果"),
  unenforceable: tr("规则无法在该表落地（缺列），未给出可见行数"),
  inject_failed: tr("权限注入失败，未给出可见行数"),
  count_failed: tr("计数失败或超时，未给出可见行数"),
  budget: tr("预览查询次数已达上限，未给出可见行数"),
}

function rows(value: number | null): string {
  return value === null ? '—' : String(value)
}

export default function PermPreviewPanel({ preview }: { preview: PermPreview | null }) {
  if (!preview) return null

  return (
    <section className="admin-panel">
      <div className="admin-panel-header">{tr("可见范围预览")}</div>
      <div className={`alert${preview.denies_all ? ' alert-error' : ''}`}>
        {preview.notice}
      </div>
      {preview.filters.length === 0 ? (
        <div className="empty-state">{tr("当前规则不产生任何维度约束")}</div>
      ) : (
        <ul className="chip-list">
          {preview.filters.map((f) => (
            <li className="chip" key={f.dimension_key}>
              {f.dimension_name}：
              {f.values.length > 6
                ? `${f.values.slice(0, 6).join('、')} 等 ${f.values.length} 个值`
                : f.values.join('、')}
              {f.values_truncated ? tr("（已截断展示）") : ''}
            </li>
          ))}
        </ul>
      )}
      <table className="admin-table">
        <thead>
          <tr>
            <th>{tr("表")}</th>
            <th>{tr("总行数")}</th>
            <th>{tr("可见行数")}</th>
            <th>{tr("说明")}</th>
          </tr>
        </thead>
        <tbody>
          {preview.tables.map((t) => (
            <tr key={t.table_name}>
              <td>
                {t.business_name}
                <div className="cell-sub">{t.table_name}</div>
              </td>
              <td>{rows(t.total_rows)}</td>
              <td>{rows(t.visible_rows)}</td>
              <td>
                {t.skipped_reason
                  ? (SKIP_REASONS[t.skipped_reason] ?? t.skipped_reason)
                  : tr("计数已按当前规则施加权限约束")}
                {t.unenforceable_dimensions.length > 0
                  ? `（无法落地的维度：${t.unenforceable_dimensions.join('、')}）`
                  : ''}
                {t.distribution.length > 0 ? (
                  <div className="cell-sub">
                    {tr("可见值分布：")}
                    {t.distribution
                      .map((d) => `${d.value ?? tr("空")} ${d.rows}`)
                      .join(' / ')}
                  </div>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {preview.tables_truncated ? (
        <div className="panel-note">{tr("仅核对了前若干张表，其余表未计数")}</div>
      ) : null}
    </section>
  )
}
