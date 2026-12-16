import { useCallback, useEffect, useRef, useState } from 'react'

import { AskForm } from '../components/AskForm'
import { AskProgress } from '../components/AskProgress'
import { CorrectionForm } from '../components/CorrectionForm'
import { DepthSelector } from '../components/DepthSelector'
import { ReportViewer } from '../components/ReportViewer'
import {
  createAsk,
  getAsk,
  getThread,
  retryAsk,
  subscribeAsk,
  type AskEvent,
  type AskStatus,
  type AskStep,
  type Thread,
} from '../api/web'
import { DEFAULT_DEPTH, depthOption, type DepthKey } from '../depth'
import { tr } from '../i18n';

type Props = { threadId: number; onBack: () => void }

const ACTIVE = new Set(['pending', 'running'])

function mergeStep(steps: AskStep[], step: AskStep, index: number): AskStep[] {
  const next = steps.slice()
  if (Number.isInteger(index) && index >= 0 && index < next.length) {
    next[index] = step
  } else {
    next.push(step)
  }
  return next
}

function mergePolled(prev: AskStatus[], next: AskStatus[]): AskStatus[] {
  // 轮询结果可能比刚收到的实时帧旧，别把更长/更新的内容覆盖回去
  return next.map((item) => {
    const old = prev.find((ask) => ask.id === item.id)
    if (!old || !ACTIVE.has(item.status)) return item
    const keepText = (old.answer_md?.length ?? 0) > (item.answer_md?.length ?? 0)
    const keepSteps = old.steps.length > item.steps.length
    if (!keepText && !keepSteps) return item
    return {
      ...item,
      answer_md: keepText ? old.answer_md ?? null : item.answer_md ?? null,
      steps: keepSteps ? old.steps : item.steps,
    }
  })
}

export function ThreadPage({ threadId, onBack }: Props) {
  const [thread, setThread] = useState<Thread | null>(null)
  const [asks, setAsks] = useState<AskStatus[]>([])
  const [notes, setNotes] = useState<Record<number, string[]>>({})
  const [sseDown, setSseDown] = useState<Record<number, boolean>>({})
  const [busy, setBusy] = useState(false)
  const [retrying, setRetrying] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [depth, setDepth] = useState<DepthKey>(DEFAULT_DEPTH)

  const sourcesRef = useRef<Map<number, () => void>>(new Map())
  const closedRef = useRef<Set<number>>(new Set())
  const handlerRef = useRef<(askId: number, event: AskEvent) => void>(() => {})
  const depthThreadRef = useRef<number | null>(null)

  const load = useCallback(async () => {
    try {
      const detail = await getThread(threadId)
      setThread(detail.thread)
      const statuses = await Promise.all(detail.asks.map((item) => getAsk(item.id)))
      setAsks((prev) => mergePolled(prev, statuses))
      setError(null)
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("线程加载失败"))
    } finally {
      setLoaded(true)
    }
  }, [threadId])

  useEffect(() => {
    setLoaded(false)
    setAsks([])
    setNotes({})
    setSseDown({})
    setThread(null)
    setDepth(DEFAULT_DEPTH)
    depthThreadRef.current = null
    closedRef.current.clear()
    void load()
  }, [load])

  // 线程首次加载时用线程默认档初始化；之后用户可改，轮询刷新不覆盖。
  useEffect(() => {
    if (!thread || depthThreadRef.current === thread.id) return
    depthThreadRef.current = thread.id
    setDepth(depthOption(thread.depth).key)
  }, [thread])

  const closeStream = useCallback((askId: number) => {
    closedRef.current.add(askId)
    sourcesRef.current.get(askId)?.()
    sourcesRef.current.delete(askId)
  }, [])

  const applyEvent = useCallback(
    (askId: number, event: AskEvent) => {
      if (event.type === 'snapshot') {
        const snapshot = event
        setAsks((prev) =>
          prev.map((ask) => {
            if (ask.id !== askId) return ask
            const nextDepth = snapshot.depth ?? ask.depth
            return {
              ...ask,
              status: snapshot.status,
              stage: snapshot.stage ?? ask.stage ?? null,
              ...(nextDepth ? { depth: nextDepth } : {}),
              answer_md: snapshot.answer_md ?? null,
              steps: snapshot.steps,
              charts: snapshot.charts,
              warnings: snapshot.warnings,
              error: snapshot.error ?? null,
              report_ready: snapshot.report_ready,
            }
          }),
        )
      } else if (event.type === 'stage') {
        setAsks((prev) =>
          prev.map((ask) => (ask.id === askId ? { ...ask, stage: event.stage } : ask)),
        )
      } else if (event.type === 'step') {
        setAsks((prev) =>
          prev.map((ask) =>
            ask.id === askId
              ? { ...ask, steps: mergeStep(ask.steps, event.step, event.index) }
              : ask,
          ),
        )
      } else if (event.type === 'text') {
        setAsks((prev) =>
          prev.map((ask) => (ask.id === askId ? { ...ask, answer_md: event.text } : ask)),
        )
      } else if (event.type === 'note') {
        setNotes((prev) => {
          const list = prev[askId] ?? []
          if (list[list.length - 1] === event.text) return prev
          return { ...prev, [askId]: [...list, event.text] }
        })
      } else if (event.type === 'done') {
        closeStream(askId)
        void load()
      } else if (event.type === 'failed') {
        closeStream(askId)
        setAsks((prev) =>
          prev.map((ask) =>
            ask.id === askId
              ? {
                  ...ask,
                  status: 'failed',
                  stage: 'failed',
                  error: event.error || tr("分析失败，请稍后重试"),
                }
              : ask,
          ),
        )
      }
    },
    [closeStream, load],
  )

  useEffect(() => {
    handlerRef.current = applyEvent
  }, [applyEvent])

  const activeIds = asks.filter((ask) => ACTIVE.has(ask.status)).map((ask) => ask.id)
  const activeKey = activeIds.join(',')

  useEffect(() => {
    if (!activeKey) return
    const cleanups: (() => void)[] = []
    for (const askId of activeIds) {
      if (closedRef.current.has(askId) || sourcesRef.current.has(askId)) continue
      const close = subscribeAsk(
        askId,
        (event) => handlerRef.current(askId, event),
        () => setSseDown((prev) => (prev[askId] ? prev : { ...prev, [askId]: true })),
      )
      sourcesRef.current.set(askId, close)
      cleanups.push(() => {
        close()
        sourcesRef.current.delete(askId)
      })
    }
    return () => cleanups.forEach((fn) => fn())
    // 只在活动任务集合变化时重订；事件处理走 handlerRef，避免反复重连
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeKey])

  // SSE 不可用时退回轮询（只有真正断流的任务才轮询，避免双通道打架）
  const polling = asks.some((ask) => ACTIVE.has(ask.status) && sseDown[ask.id])
  useEffect(() => {
    if (!polling) return
    const timer = window.setTimeout(() => {
      void load()
    }, 1500)
    return () => window.clearTimeout(timer)
  }, [asks, polling, load])

  const followUp = async (question: string) => {
    setBusy(true)
    setError(null)
    try {
      await createAsk(threadId, question, depth)
      await load()
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("追问失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  const retry = async (askId: number) => {
    setRetrying(askId)
    setError(null)
    try {
      await retryAsk(askId)
      closedRef.current.delete(askId)
      setSseDown((prev) => {
        const next = { ...prev }
        delete next[askId]
        return next
      })
      setNotes((prev) => ({ ...prev, [askId]: [] }))
      await load()
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("重试失败，请稍后重试"))
    } finally {
      setRetrying(null)
    }
  }

  const running = asks.some((ask) => ACTIVE.has(ask.status))

  return (
    <div className="page thread-page">
      <div className="thread-head">
        <button type="button" className="btn ghost" onClick={onBack}>
          {tr("← 返回")}
        </button>
        <div>
          <h1>{thread?.title ?? tr("分析线程")}</h1>
          {thread?.domains && thread.domains.length > 0 && (
            <div className="domain-tags thread-domain-tags" aria-label={tr("本线程的数据域")}>
              {thread.domains.map((domain) => (
                <span className="domain-tag" key={domain.id}>
                  {domain.domain_name}
                </span>
              ))}
            </div>
          )}
          {thread && (
            <span className="depth-badge">
              {tr("思考深度：")}
              <b>{depthOption(depth).label} · {depthOption(depth).rounds} {tr("步")}</b>
            </span>
          )}
          <span className="hint">{tr("同一线程内可以连续追问，系统会参考上一轮结论")}</span>
        </div>
      </div>

      {error && <p className="alert-text" role="alert">{error}</p>}
      {!loaded && <p className="hint">{tr("加载中…")}</p>}
      {loaded && asks.length === 0 && !error && (
        <div className="empty-state">
          <b>{tr("还没有分析结果")}</b>
          <p>{tr("在下方输入问题开始分析。")}</p>
        </div>
      )}

      <div className="timeline">
        {asks.map((ask) => (
          <article className="turn" key={ask.id}>
            <div className="turn-question">
              <span className="turn-index">{tr("第")} {ask.seq} {tr("问")}</span>
              <h2>{ask.question}</h2>
            </div>
            {ask.status === 'done' && ask.report_ready ? (
              <ReportViewer
                askId={ask.id}
                warnings={ask.warnings}
                refreshKey={ask.finished_at ?? null}
                onRetry={() => void retry(ask.id)}
                retrying={retrying === ask.id}
              />
            ) : (
              <AskProgress
                ask={ask}
                notes={notes[ask.id] ?? []}
                onRetry={() => void retry(ask.id)}
                retrying={retrying === ask.id}
              />
            )}
            {(ask.status === 'done' || ask.status === 'failed') && (
              <CorrectionForm askId={ask.id} />
            )}
          </article>
        ))}
      </div>

      <div className="follow-up">
        <h3>{tr("继续追问")}</h3>
        {thread && (
          <DepthSelector
            value={depth}
            onChange={setDepth}
            disabled={busy || running}
          />
        )}
        <AskForm
          onSubmit={followUp}
          busy={busy || running}
          placeholder={tr("例如：那同比呢？哪一个组织节点/分类拖累最大？")}
          submitLabel={tr("追问")}
        />
      </div>
    </div>
  )
}
