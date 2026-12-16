import { useEffect, useState } from 'react'

import { AskForm } from '../components/AskForm'
import { DepthSelector } from '../components/DepthSelector'
import { HistoryList } from '../components/HistoryList'
import {
  createThread,
  deleteThread,
  listDomains,
  listThreads,
  type Domain,
  type Thread,
} from '../api/web'
import {
  getSelectedDomainIds,
  reconcileDomainSelection,
  useDomainSelection,
} from '../domainSelection'
import {
  type DepthKey,
  autoDepthForCount,
  higherDepth,
} from '../depth'
import { tr } from '../i18n';

type Props = { onOpenThread: (threadId: number) => void }

const MAX_DOMAINS = 4

const SUGGESTIONS = [
  tr("今年各月销售额趋势"),
  tr("各省销售额排名与同比"),
  tr("最近三个月异常下滑的客户/业务对象"),
]

export function HomePage({ onOpenThread }: Props) {
  const [domains, setDomains] = useState<Domain[]>([])
  const [selectedDomainIds, setSelectedDomainIds] = useDomainSelection()
  const [depth, setDepth] = useState<DepthKey>(() =>
    autoDepthForCount(getSelectedDomainIds().length),
  )
  const [domainInvalid, setDomainInvalid] = useState(false)
  const [threads, setThreads] = useState<Thread[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const refreshThreads = () => {
    listThreads()
      .then((result) => setThreads(result.items))
      .catch(() => setThreads([]))
  }

  useEffect(() => {
    listDomains()
      .then((result) => {
        setDomains(result.items)
        // 丢弃当前账号已不可见的域；用户主动清空时保持空选择（提示至少选一个）
        const next = reconcileDomainSelection(
          result.items.map((domain) => domain.id),
          { allowEmpty: true },
        )
        if (next.length > 0) {
          setDepth((prev) => higherDepth(prev, autoDepthForCount(next.length)))
        }
      })
      .catch((exc: unknown) =>
        setError(exc instanceof Error ? exc.message : tr("数据域加载失败")),
      )
    refreshThreads()
  }, [])

  const applyDomains = (next: number[]) => {
    setSelectedDomainIds(next)
    if (next.length > 0) {
      setDomainInvalid(false)
      setDepth((prev) => higherDepth(prev, autoDepthForCount(next.length)))
    }
  }

  const toggleDomain = (domainId: number) => {
    const current = getSelectedDomainIds()
    if (current.includes(domainId)) {
      // 允许取消到 0 个域；未选域时由红框提示，而不是在这里静默拦住。
      applyDomains(current.filter((id) => id !== domainId))
      return
    }
    if (current.length >= MAX_DOMAINS) return
    applyDomains([...current, domainId])
  }

  const ensureDomains = () => {
    if (selectedDomainIds.length === 0) {
      setDomainInvalid(true)
      return false
    }
    return true
  }

  const ask = async (question: string) => {
    if (!ensureDomains()) return
    setDomainInvalid(false)
    setBusy(true)
    setError(null)
    try {
      const result = await createThread(selectedDomainIds, question, depth)
      onOpenThread(result.thread_id)
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("提问失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const remove = async (threadId: number) => {
    try {
      await deleteThread(threadId)
      refreshThreads()
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("删除失败，请稍后重试"))
    }
  }

  return (
    <div className="page home-page">
      <section className="hero">
        <p className="hero-kicker">{tr("智能问数 · 权限内取数")}</p>
        <h1>{tr("问一个业务问题，拿到可以直接转发的报告")}</h1>
        <p className="hero-sub">
          {tr("系统会读取数据目录、执行只读查询、生成图表与报告；数据范围按你的权限自动过滤。")}
        </p>
        {error && <p className="alert-text" role="alert">{error}</p>}
        <div
          className={domainInvalid ? 'domain-picker invalid' : 'domain-picker'}
          aria-describedby={domainInvalid ? 'domain-error' : undefined}
        >
          <span className="domain-picker-label">{tr("数据域")}</span>
          <div className="domain-tags" role="group" aria-label={tr("数据域（可多选）")}>
            {domains.length === 0 && <span className="hint">{tr("（暂无可用数据域）")}</span>}
            {domains.map((domain) => {
              const selected = selectedDomainIds.includes(domain.id)
              const disabled = !selected && selectedDomainIds.length >= MAX_DOMAINS
              return (
                <button
                  key={domain.id}
                  type="button"
                  className="domain-tag"
                  aria-pressed={selected}
                  disabled={disabled}
                  onClick={() => toggleDomain(domain.id)}
                >
                  {selected && <span className="domain-tag-check" aria-hidden="true">✓</span>}
                  {domain.domain_name}
                </button>
              )
            })}
          </div>
        </div>
        <p className="hint domain-picker-hint">
          {tr("可多选：系统会分别查询各数据域，并合并成一份报告")}
        </p>
        {domainInvalid && (
          <p id="domain-error" className="domain-error" role="alert">
            {tr("请至少选择一个数据域")}
          </p>
        )}
        <DepthSelector value={depth} onChange={setDepth} />
        <AskForm
          onSubmit={ask}
          beforeSubmit={ensureDomains}
          busy={busy}
          suggestions={SUGGESTIONS}
        />
      </section>

      <section className="history">
        <div className="section-head">
          <h2>{tr("我的提问")}</h2>
          <span className="hint">{tr("仅本人可见 · 永久保存")}</span>
        </div>
        <HistoryList items={threads} onOpen={onOpenThread} onDelete={remove} />
      </section>
    </div>
  )
}
