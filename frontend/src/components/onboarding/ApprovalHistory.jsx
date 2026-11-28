import { Clock3 } from 'lucide-react'
import EmptyState from './EmptyState'
import { decisionLabels, formatTime } from './presentation'

export default function ApprovalHistory({ decisions }) {
  return <section className="approval-surface approval-section" aria-labelledby="approval-history-title">
    <h3 id="approval-history-title"><Clock3 size={18} aria-hidden="true" /> Lịch sử xét duyệt</h3>
    {!decisions.length ? <EmptyState title="Chưa có quyết định xét duyệt" /> :
      <ol className="approval-timeline">{decisions.map(item => <li key={item.id}>
        <strong className="approval-badge" data-status={item.status}>{decisionLabels[item.status] ?? item.status}</strong>
        <p>Admin #{item.admin_id}{formatTime(item.created_at) && <> · {formatTime(item.created_at)} (giờ Việt Nam)</>}</p>
        {item.reason && <p className="approval-history-reason">{item.reason}</p>}
      </li>)}</ol>}
  </section>
}
