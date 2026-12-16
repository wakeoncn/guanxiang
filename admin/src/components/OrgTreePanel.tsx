/**
 * 组织树（只读，G2）：部门/岗位层级 → 可选展开人员节点。
 *
 * 两个刻意的取舍：
 *  1. **默认不含人员**：人员节点数量是部门的上百倍，默认拉全公司人名既是
 *     性能问题也是隐私问题。勾选后才请求，且勾选状态写进界面文字。
 *  2. **默认折叠**：树一展开就是几百个 DOM 节点；折叠状态下页面仍然可读。
 *  3. 触顶截断必须显示出来——半棵树看起来和整棵树一模一样。
 */
import { useCallback, useEffect, useState } from 'react'
import { fetchOrgNodes, type OrgNode, type OrgTree } from '../api/admin'
import { tr } from '../i18n';

const ORG_TYPES: Record<number, string> = {
  1: tr("组织"),
  2: tr("岗位"),
  3: tr("人员"),
}

function levelTag(node: OrgNode): string {
  return node.level ? `L${node.level}` : ''
}

function TreeNode({ node, depth }: { node: OrgNode; depth: number }) {
  const [open, setOpen] = useState(depth === 0)
  const hasChildren = node.children.length > 0
  return (
    <li className="tree-node">
      <div className="tree-row" style={{ paddingLeft: `${depth * 16}px` }}>
        {hasChildren ? (
          <button
            type="button"
            className="tree-toggle"
            aria-label={`${open ? tr("收起") : tr("展开")}${node.name}`}
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
          >
            {open ? '▾' : '▸'}
          </button>
        ) : (
          <span className="tree-toggle tree-toggle-empty" aria-hidden="true">
            ·
          </span>
        )}
        <span className="tree-name">{node.name}</span>
        <span className="cell-sub">
          {ORG_TYPES[node.node_type] ?? `类型 ${node.node_type}`}
          {levelTag(node) ? ` · ${levelTag(node)}` : ''}
        </span>
      </div>
      {hasChildren && open ? (
        <ul className="tree-list">
          {node.children.map((child) => (
            <TreeNode key={child.org_id} node={child} depth={depth + 1} />
          ))}
        </ul>
      ) : null}
    </li>
  )
}

export default function OrgTreePanel() {
  // null = 尚未取到（含加载失败）：不能与「组织架构为空」混为一谈
  const [tree, setTree] = useState<OrgTree | null>(null)
  const [includePeople, setIncludePeople] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')

  const load = useCallback(async (people: boolean) => {
    setLoading(true)
    try {
      setTree(await fetchOrgNodes(people))
      setError('')
    } catch (e) {
      setTree(null)
      setError(e instanceof Error && e.message ? e.message : tr("加载组织架构失败，请稍后重试"))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    void load(includePeople)
  }, [load, includePeople])

  return (
    <section className="admin-panel">
      <div className="admin-panel-header">
        <span>{tr("组织架构（只读）")}</span>
        <label className="field field-inline">
          <input
            type="checkbox"
            aria-label={tr("包含人员节点")}
            checked={includePeople}
            onChange={(e) => setIncludePeople(e.target.checked)}
          />
          <span>{tr("包含人员节点")}</span>
        </label>
      </div>

      {error ? (
        <div className="alert alert-error alert-action" role="alert">
          <span>{error}</span>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => void load(includePeople)}
          >
            {tr("重试")}
          </button>
        </div>
      ) : null}

      {tree?.truncated ? (
        <div className="alert">
          {tr("节点数已达上限，仅显示前")} {tree.total} {tr("个节点。请缩小范围后查看。")}
        </div>
      ) : null}

      {loading ? (
        <div className="empty-state">{tr("正在加载…")}</div>
      ) : tree === null ? (
        <div className="empty-state">{tr("组织架构未加载，请查看上方提示后重试")}</div>
      ) : tree.items.length === 0 ? (
        <div className="empty-state">
          {includePeople ? tr("暂无组织节点") : tr("暂无部门/岗位节点（可勾选「包含人员节点」查看人员）")}
        </div>
      ) : (
        <ul className="tree-list">
          {tree.items.map((node) => (
            <TreeNode key={node.org_id} node={node} depth={0} />
          ))}
        </ul>
      )}
    </section>
  )
}
