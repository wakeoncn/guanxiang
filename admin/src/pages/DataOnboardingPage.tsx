/**
 * 数据接入页（G3-2d）：数据源 → 提取任务 → 提案审批 → 首传建表。
 *
 * 页签顺序就是这条链路本身，因为它是**一条链路**：先有数据源，才能跑提取任务；
 * 任务产出的提案要人批过才生效；新格式的文件要先定表结构才能接收上传。
 * 打散成四个页面会让人看不出前后关系。
 *
 * 页签按能力过滤（服务端按角色下发 capabilities）：数据管理员看到数据源与提取任务，
 * 业务管理员只看到提案审批。**藏起来只是体验**——每个接口仍自带 require_roles，
 * 前端少画一个按钮不等于服务端放行。
 */
import { useState } from 'react'
import DatasourcePanel from '../components/DatasourcePanel'
import MetaJobPanel from '../components/MetaJobPanel'
import ProposalWorkbench from '../components/ProposalWorkbench'
import TableDesignPanel from '../components/TableDesignPanel'
import { tr } from '../i18n';

type Tab = 'datasources' | 'jobs' | 'proposals' | 'design'

export default function DataOnboardingPage({
  capabilities = [],
}: {
  capabilities?: string[]
}) {
  const canIngest = capabilities.includes('datasource.manage')
  const canRunJob = capabilities.includes('meta.job.run')
  const canApprove = capabilities.includes('meta.proposal.approve')

  // 提案页签对三种管理员都开放：发起方要能确认自己提了什么，
  // 审批方要能看到待办；页内的采纳/驳回再按 canApprove 控制。
  const tabs: Array<{ key: Tab; label: string }> = [
    ...(canIngest ? [{ key: 'datasources' as const, label: tr("数据源") }] : []),
    ...(canRunJob ? [{ key: 'jobs' as const, label: tr("提取任务") }] : []),
    { key: 'proposals', label: tr("提案审批") },
    ...(canIngest ? [{ key: 'design' as const, label: tr("首传建表") }] : []),
  ]

  const [tab, setTab] = useState<Tab>(tabs[0]?.key ?? 'proposals')
  const current = tabs.some((item) => item.key === tab) ? tab : (tabs[0]?.key ?? 'proposals')

  return (
    <div className="admin-page">
      <section className="admin-panel">
        <div className="admin-panel-header">{tr("数据接入")}</div>
        <div className="panel-note">
          {tr("接入的每一步都留痕并需人确认：AI 只产出提案，采纳前不会写进语义层，\n          也不影响任何问数结果。")}
        </div>
        <div className="tab-bar" role="tablist" aria-label={tr("数据接入环节")}>
          {tabs.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              className="tab-btn"
              aria-selected={current === item.key}
              onClick={() => setTab(item.key)}
            >
              {item.label}
            </button>
          ))}
        </div>
      </section>

      {current === 'datasources' && canIngest ? <DatasourcePanel /> : null}
      {current === 'jobs' && canRunJob ? <MetaJobPanel /> : null}
      {current === 'proposals' ? <ProposalWorkbench canApprove={canApprove} /> : null}
      {current === 'design' && canIngest ? (
        <TableDesignPanel onCreated={() => setTab('proposals')} />
      ) : null}
    </div>
  )
}
