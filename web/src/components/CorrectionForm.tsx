import { useState } from 'react'

import { submitCorrection } from '../api/web'
import { tr } from '../i18n';

const CATEGORY_HINTS = [
  { value: '', label: tr("类别（可选）") },
  { value: 'definition', label: tr("口径定义") },
  { value: 'metric', label: tr("指标含义") },
  { value: 'filter', label: tr("筛选规则") },
  { value: 'terminology', label: tr("业务术语") },
  { value: 'dimension', label: tr("维度理解") },
  { value: 'layout', label: tr("报告版式") },
  { value: 'style', label: tr("表达风格") },
]

type Props = { askId: number }

export function CorrectionForm({ askId }: Props) {
  const [open, setOpen] = useState(false)
  const [content, setContent] = useState('')
  const [category, setCategory] = useState('')
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const submit = async () => {
    const text = content.trim()
    if (!text || busy) return
    setBusy(true)
    setError(null)
    try {
      await submitCorrection(askId, text, category || undefined)
      setContent('')
      setOpen(false)
      setDone(true)
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : tr("提交失败，请稍后重试"))
    } finally {
      setBusy(false)
    }
  }

  if (done) {
    return (
      <p className="hint correction-done">
        {tr("已记录，系统整理后会影响后续分析。")}
      </p>
    )
  }

  return (
    <div className="correction">
      {!open ? (
        <button type="button" className="btn ghost" onClick={() => setOpen(true)}>
          {tr("纠正 / 补充")}
        </button>
      ) : (
        <form
          className="correction-form"
          aria-label={tr("纠正或补充业务要求")}
          onSubmit={(event) => {
            event.preventDefault()
            void submit()
          }}
        >
          <label className="sr-only" htmlFor={`correction-${askId}`}>
            {tr("纠正内容")}
          </label>
          <textarea
            id={`correction-${askId}`}
            rows={2}
            maxLength={2000}
            value={content}
            placeholder={tr("例如：销售额要扣除退款，之后都按这个口径")}
            onChange={(event) => setContent(event.target.value)}
          />
          <div className="memory-actions">
            <select
              aria-label={tr("记忆类别")}
              value={category}
              onChange={(event) => setCategory(event.target.value)}
            >
              {CATEGORY_HINTS.map((item) => (
                <option key={item.value} value={item.value}>{item.label}</option>
              ))}
            </select>
            <button type="submit" className="btn primary" disabled={busy || !content.trim()}>
              {busy ? tr("提交中…") : tr("提交")}
            </button>
            <button
              type="button"
              className="btn ghost"
              disabled={busy}
              onClick={() => {
                setOpen(false)
                setError(null)
              }}
            >
              {tr("取消")}
            </button>
          </div>
          {error && <p className="alert-text" role="alert">{error}</p>}
        </form>
      )}
    </div>
  )
}
