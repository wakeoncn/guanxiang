import type { Thread } from '../api/web'
import { tr } from '../i18n';

type Props = {
  items: Thread[]
  onOpen: (threadId: number) => void
  onDelete: (threadId: number) => void
}

export function HistoryList({ items, onOpen, onDelete }: Props) {
  if (items.length === 0) {
    return (
      <div className="empty-state">
        <b>{tr("还没有提问记录")}</b>
        <p>{tr("选一个数据域，问出第一个问题吧。")}</p>
      </div>
    )
  }
  return (
    <ul className="history-list">
      {items.map((thread) => (
        <li key={thread.id}>
          <button type="button" className="history-main" onClick={() => onOpen(thread.id)}>
            <span className="history-title">{thread.title}</span>
            <span className="hint">
              {thread.ask_count} {tr("次提问")}
              {thread.last_ask_at ? ` · ${new Date(thread.last_ask_at).toLocaleString('zh-CN')}` : ''}
            </span>
          </button>
          <button
            type="button"
            className="btn ghost danger"
            aria-label={`删除 ${thread.title}`}
            onClick={() => onDelete(thread.id)}
          >
            {tr("删除")}
          </button>
        </li>
      ))}
    </ul>
  )
}
