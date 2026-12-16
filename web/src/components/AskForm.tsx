import { useState } from 'react'
import { tr } from '../i18n';

type Props = {
  onSubmit: (question: string) => void | Promise<void>
  /** 返回 false 时阻止提交（例如未选数据域），并保留已输入的问题。 */
  beforeSubmit?: () => boolean
  busy?: boolean
  placeholder?: string
  submitLabel?: string
  suggestions?: string[]
}

export function AskForm({
  onSubmit,
  beforeSubmit,
  busy = false,
  placeholder = tr("用一句话描述你想了解的业务问题，例如：今年各月销售额趋势"),
  submitLabel = tr("开始分析"),
  suggestions = [],
}: Props) {
  const [question, setQuestion] = useState('')

  const submit = () => {
    const text = question.trim()
    if (!text || busy) return
    if (beforeSubmit && !beforeSubmit()) return
    setQuestion('')
    void onSubmit(text)
  }

  return (
    <form
      className="ask-form"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      <label className="sr-only" htmlFor="ask-question">
        {tr("问题")}
      </label>
      <textarea
        id="ask-question"
        value={question}
        placeholder={placeholder}
        rows={3}
        maxLength={2000}
        onChange={(event) => setQuestion(event.target.value)}
        onKeyDown={(event) => {
          if ((event.metaKey || event.ctrlKey) && event.key === 'Enter') {
            event.preventDefault()
            submit()
          }
        }}
      />
      <div className="ask-form-foot">
        <span className="hint">{tr("Ctrl / ⌘ + Enter 发送")}</span>
        <button type="submit" className="btn primary" disabled={busy || !question.trim()}>
          {busy ? tr("提交中…") : submitLabel}
        </button>
      </div>
      {suggestions.length > 0 && (
        <div className="suggestion-row" role="group" aria-label={tr("示例问题")}>
          {suggestions.map((item) => (
            <button
              key={item}
              type="button"
              className="suggestion-chip"
              onClick={() => setQuestion(item)}
            >
              {item}
            </button>
          ))}
        </div>
      )}
    </form>
  )
}
