import { useRef, useState } from 'react'
import { CheckCircle2, CircleX, ClipboardList, LockKeyhole } from 'lucide-react'
import { decisionLabels } from './presentation'

const icons = { APPROVED: CheckCircle2, REJECTED: CircleX, NEEDS_INFORMATION: ClipboardList, LOCKED: LockKeyhole }
const reasonTemplates = ['Thông tin hồ sơ chưa đầy đủ.', 'Thông tin nghiệp vụ không khớp.', 'Chưa xác minh được thông tin đăng ký.']
const reasonLimit = 1000

export default function ApprovalDecisionPanel({ detail, onSave }) {
  const [choice, setChoice] = useState('')
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const dialog = useRef(null)
  const saveButton = useRef(null)
  const submitting = useRef(false)
  const options = detail.status === 'APPROVED' ? ['LOCKED'] : Object.keys(decisionLabels).filter(key => key !== detail.status)
  const valid = Boolean(choice) && reason.length <= reasonLimit && (choice === 'APPROVED' || reason.trim())

  const confirm = event => {
    event.preventDefault()
    if (!valid || submitting.current || dialog.current?.open) return
    setError('')
    dialog.current.showModal()
  }

  async function save() {
    if (!valid || submitting.current) return
    submitting.current = true
    setSaving(true)
    setError('')
    try {
      await onSave({ status: choice, reason: reason.trim(), expected_status: detail.status })
      dialog.current?.close()
    } catch (failure) {
      setError(failure.message || 'Không lưu được quyết định. Vui lòng thử lại.')
    } finally {
      submitting.current = false
      setSaving(false)
    }
  }

  if (detail.status === 'LOCKED') return <section className="approval-surface approval-section">
    <h3><LockKeyhole size={18} aria-hidden="true" /> Quyết định xét duyệt</h3>
    <p className="approval-muted">Hồ sơ đã khóa.</p>
  </section>

  return <section className="approval-surface approval-section">
    <h3><ClipboardList size={18} aria-hidden="true" /> Quyết định xét duyệt</h3>
    <form className="approval-decision" onSubmit={confirm}>
      <fieldset>
        <legend>Chọn quyết định</legend>
        <div className="approval-options">{options.map(key => {
          const Icon = icons[key]
          return <label key={key} className="approval-option" data-status={key}>
            <input type="radio" name="approval-decision" value={key} checked={choice === key} required
              onChange={() => setChoice(key)} />
            <Icon size={17} aria-hidden="true" />
            <span>{decisionLabels[key]}</span>
          </label>
        })}</div>
      </fieldset>
      {choice === 'REJECTED' && <label><span id="approval-rejection-template">Mẫu lý do từ chối</span>
        <select aria-labelledby="approval-rejection-template" value={reasonTemplates.includes(reason) ? reason : ''} onChange={event => setReason(event.target.value)}>
          <option value="">Tự nhập lý do</option>
          {reasonTemplates.map(template => <option key={template}>{template}</option>)}
        </select>
      </label>}
      {choice && <label><span id="approval-reason-label">Lý do {choice === 'APPROVED' ? '(không bắt buộc)' : '(bắt buộc)'}</span>
        <textarea aria-labelledby="approval-reason-label" value={reason} onChange={event => setReason(event.target.value)} maxLength={reasonLimit}
          required={choice !== 'APPROVED'} rows={3} aria-describedby="approval-reason-count" />
        <small id="approval-reason-count">{reason.length}/{reasonLimit} ký tự</small>
      </label>}
      <div className="approval-actions">
        <button type="submit" className="admin-btn admin-btn-primary" ref={saveButton} disabled={!valid || saving}>Lưu quyết định</button>
      </div>
    </form>
    <dialog ref={dialog} className="approval-dialog" aria-labelledby="approval-confirm-title"
      onCancel={event => { if (submitting.current) event.preventDefault() }}
      onClose={() => { setError(''); saveButton.current?.focus() }}>
      <h3 id="approval-confirm-title">Xác nhận quyết định</h3>
      <p><strong>{decisionLabels[choice]}</strong> hồ sơ của <strong>{detail.name}</strong>?</p>
      {reason.trim() && <p className="approval-confirm-reason">{reason.trim()}</p>}
      {error && <p className="approval-error" role="alert">{error}</p>}
      <div className="approval-actions">
        <button type="button" className="admin-btn admin-btn-secondary" autoFocus onClick={() => dialog.current.close()} disabled={saving}>Quay lại</button>
        <button type="button" className="admin-btn admin-btn-primary" onClick={save} disabled={saving}>
          {saving ? 'Đang lưu…' : 'Xác nhận lưu'}
        </button>
      </div>
    </dialog>
  </section>
}
