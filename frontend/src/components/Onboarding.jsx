import { useEffect, useState } from 'react'
import { CheckCircle2, ClipboardList, LogOut, RefreshCw } from 'lucide-react'
import { useStore } from '../context/StoreContext'
import { api } from '../services/api'
import { statusLabels } from './onboarding/presentation'
import './onboarding/approval.css'

export function OnboardingStatus() {
  const { logout } = useStore()
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(true)
  const [revision, setRevision] = useState(0)

  useEffect(() => {
    let live = true
    setLoading(true)
    setError('')
    api.onboardingStatus()
      .then(result => { if (live) setData(result) })
      .catch(failure => {
        if (live) setError(failure.status === 401 ? 'Phiên đã hết hạn hoặc tài khoản đã bị khóa.' : failure.message)
      })
      .finally(() => { if (live) setLoading(false) })
    return () => { live = false }
  }, [revision])

  const approved = data?.status === 'APPROVED'

  return <main className="page approval-workspace approval-status-page">
    <section className="approval-surface approval-status-card" aria-busy={loading} aria-labelledby="onboarding-status-title">
      <span className="approval-icon"><ClipboardList size={22} aria-hidden="true" /></span>
      <h1 id="onboarding-status-title">Hồ sơ đăng ký</h1>
      <p role="status">{loading ? 'Đang kiểm tra hồ sơ…' : data && <span className="approval-badge" data-status={data.status}>
        {statusLabels[data.status] ?? data.status}
      </span>}</p>
      {error && <p role="alert" className="approval-error">{error}</p>}
      {data && <>
        <ol className="approval-timeline approval-progress" aria-label="Tiến trình xét duyệt">
          <li><CheckCircle2 size={16} aria-hidden="true" /> Xác thực email</li>
          <li aria-current={!approved ? 'step' : undefined}>Xét duyệt hồ sơ</li>
          <li aria-current={approved ? 'step' : undefined}>Mở trang quản lý</li>
        </ol>
        {data.reason && <p className="approval-history-reason"><strong>Lý do</strong><br />{data.reason}</p>}
        {data.status === 'NEEDS_INFORMATION' && <p>Liên hệ quản trị viên AI FLOWER để bổ sung thông tin theo yêu cầu trên.</p>}
      </>}
      <div className="approval-actions">
        {approved
          ? <button type="button" className="admin-btn admin-btn-primary" onClick={() => window.location.reload()}>Mở trang quản lý</button>
          : <button type="button" className="admin-btn admin-btn-primary" disabled={loading} onClick={() => setRevision(value => value + 1)}>
            <RefreshCw size={16} aria-hidden="true" /> Kiểm tra lại
          </button>}
        <button type="button" className="admin-btn admin-btn-secondary" onClick={logout}><LogOut size={16} aria-hidden="true" /> Đăng xuất</button>
      </div>
    </section>
  </main>
}
