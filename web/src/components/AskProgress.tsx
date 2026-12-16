import type { AskStatus } from '../api/web'
import { depthOption } from '../depth'
import { tr } from '../i18n';

const STAGE_LABELS: Record<string, string> = {
  planning: tr("理解问题"),
  exploring: tr("查看数据结构"),
  querying: tr("查询数据"),
  reporting: tr("生成报告"),
  done: tr("已完成"),
  failed: tr("失败"),
}

type Props = {
  ask: AskStatus
  notes?: string[]
  onRetry?: () => void
  retrying?: boolean
}

export function AskProgress({ ask, notes = [], onRetry, retrying = false }: Props) {
  if (ask.status === 'done') return null

  const failed = ask.status === 'failed'
  return (
    <div className={failed ? 'panel failed' : 'panel running'}>
      <div className="progress-head">
        <span className="dot" aria-hidden="true" />
        <b>{failed ? tr("分析没有完成") : STAGE_LABELS[ask.stage ?? ''] ?? tr("分析中")}</b>
        {!failed && (
          <span className="hint">
            {depthOption(ask.depth).label}{tr("深度 ·")} {depthOption(ask.depth).progress}
          </span>
        )}
      </div>
      {failed && (
        <>
          <p className="alert-text">{ask.error || tr("分析失败，请稍后重试")}</p>
          <p className="hint">
            {tr("系统已自动重试一次，仍未成功。你可以直接手动重试，不需要重新提问。")}
          </p>
          {onRetry && (
            <button type="button" className="btn" onClick={onRetry} disabled={retrying}>
              {retrying ? tr("正在重试…") : tr("重新分析")}
            </button>
          )}
        </>
      )}

      {!failed && notes.length > 0 && (
        <ul className="notes">
          {notes.map((note, index) => (
            <li key={`${index}-${note.slice(0, 12)}`}>{note}</li>
          ))}
        </ul>
      )}

      {!failed && ask.answer_md && (
        <div className="live-answer" aria-live="polite">
          <div className="hint">{tr("正在生成结论…")}</div>
          <p>{ask.answer_md}</p>
        </div>
      )}

      {ask.steps.length > 0 && (
        <details className="steps" open>
          <summary>{tr("查询轨迹（")}{ask.steps.length} {tr("步）")}</summary>
          <ol>
            {ask.steps.map((step, index) => (
              <li key={`${step.step ?? index}-${index}`}>
                <span className="tag">{step.action || tr("步骤")}</span>
                {typeof step.row_count === 'number' && (
                  <span className="hint"> {step.row_count} {tr("行")}</span>
                )}
                {step.error && <span className="down"> {step.error}</span>}
                {step.sql && <pre>{step.sql}</pre>}
              </li>
            ))}
          </ol>
        </details>
      )}
    </div>
  )
}
