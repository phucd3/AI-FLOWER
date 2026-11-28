import { Inbox } from 'lucide-react'

export default function EmptyState({ title, children }) {
  return <div className="approval-empty">
    <span className="approval-icon"><Inbox size={20} aria-hidden="true" /></span>
    <strong>{title}</strong>
    {children && <p>{children}</p>}
  </div>
}
