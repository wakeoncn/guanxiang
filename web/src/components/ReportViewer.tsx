import { useEffect, useRef, useState } from 'react'

import { getReport } from '../api/web'
import { tr } from '../i18n';

type Props = {
  askId: number
  warnings?: { code: string; message: string }[]
  /** 版式重跑完成后 finished_at 变化，用它触发重新取报告 */
  refreshKey?: string | number | null
  onRetry?: () => void
  retrying?: boolean
}

export function ReportViewer({
  askId,
  warnings = [],
  refreshKey = null,
  onRetry,
  retrying = false,
}: Props) {
  const frameRef = useRef<HTMLIFrameElement>(null)
  const [html, setHtml] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [height, setHeight] = useState(520)

  useEffect(() => {
    let cancelled = false
    setHtml(null)
    setError(null)
    getReport(askId)
      .then((page) => {
        if (!cancelled) setHtml(page)
      })
      .catch((exc: unknown) => {
        if (!cancelled) {
          setError(exc instanceof Error ? exc.message : tr("报告加载失败"))
        }
      })
    return () => {
      cancelled = true
    }
  }, [askId, refreshKey])

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      // 只接受来自本 iframe 的高度消息，避免页面里其他 frame 干扰
      if (event.source !== frameRef.current?.contentWindow) return
      const data: unknown = event.data
      if (
        data &&
        typeof data === 'object' &&
        (data as { type?: unknown }).type === 'gx-height'
      ) {
        const next = (data as { height?: unknown }).height
        if (typeof next === 'number' && Number.isFinite(next)) {
          setHeight(Math.min(Math.max(next, 240), 4000))
        }
      }
    }
    window.addEventListener('message', onMessage)
    return () => window.removeEventListener('message', onMessage)
  }, [])

  const layoutFallback = warnings.some((warning) => warning.code === 'LAYOUT_FALLBACK')

  return (
    <section className="report-card">
      <div className="report-card-head">
        <span className="hint">{tr("含数据，请勿外传")}</span>
        <a className="btn ghost" href={`/api/web/asks/${askId}/report?download=1`}>
          {tr("下载 HTML")}
        </a>
      </div>

      {warnings.length > 0 && (
        <div className="warnbox" role="status">
          <b>{tr("请核对：")}</b>
          {warnings.map((warning) => warning.message).join('；')}
          {layoutFallback && onRetry && (
            <div className="warnbox-actions">
              <button
                type="button"
                className="btn"
                onClick={onRetry}
                disabled={retrying}
              >
                {retrying ? tr("正在重新生成…") : tr("重新生成版式")}
              </button>
              <span className="hint">{tr("不会重新查询数据，只重做版式")}</span>
            </div>
          )}
        </div>
      )}

      {error && <p className="alert-text">{error}</p>}
      {!error && html === null && (
        <>
          <div className="skeleton skeleton-report" aria-hidden="true" />
          <p className="sr-only">{tr("报告加载中…")}</p>
        </>
      )}
      {html !== null && (
        <iframe
          ref={frameRef}
          className="report-frame"
          title={tr("查询报告")}
          sandbox="allow-scripts"
          referrerPolicy="no-referrer"
          srcDoc={html}
          style={{ height }}
        />
      )}
    </section>
  )
}
