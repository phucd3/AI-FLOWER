import { useEffect, useState } from 'react'
import { useStore } from '../context/StoreContext'
import { api } from '../services/api'

const statusLabels = {
  PENDING: 'Chờ xét duyệt',
  APPROVED: 'Đã phê duyệt',
  REJECTED: 'Đã từ chối',
  NEEDS_INFORMATION: 'Cần bổ sung thông tin',
  LOCKED: 'Đã khóa',
}
const choices = {
  APPROVED: 'Phê duyệt',
  REJECTED: 'Từ chối',
  NEEDS_INFORMATION: 'Yêu cầu bổ sung',
  LOCKED: 'Khóa tài khoản',
}
const fieldLabels = {
  phone: 'Số điện thoại', business_name: 'Tên cửa hàng', shop_address: 'Địa chỉ cửa hàng',
  vehicle_type: 'Loại phương tiện', vehicle_number: 'Biển số', service_area: 'Khu vực hoạt động',
}

export function OnboardingStatus() {
  const { logout } = useStore()
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const refresh = async () => {
    setError('')
    try { setData(await api.onboardingStatus()) }
    catch (err) { setError(err.status === 401 ? 'Phiên đã hết hạn hoặc tài khoản đã bị khóa.' : err.message) }
  }
  useEffect(() => { refresh() }, [])
  return <main className="page">
    <section className="dataCard">
      <h1>Hồ sơ đăng ký</h1>
      {error && <p role="alert">{error}</p>}
      <p role="status">{data ? statusLabels[data.status] : 'Đang kiểm tra hồ sơ…'}</p>
      {data?.reason && <p>{data.reason}</p>}
      {data?.status === 'NEEDS_INFORMATION' && <p>Liên hệ quản trị viên Academic Demo để bổ sung thông tin theo yêu cầu trên.</p>}
      {data?.status === 'APPROVED'
        ? <button type="button" onClick={() => window.location.reload()}>Mở trang quản lý</button>
        : <button type="button" onClick={refresh}>Kiểm tra lại</button>}
      <button type="button" onClick={logout}>Đăng xuất</button>
    </section>
  </main>
}

export function AdminOnboarding() {
  const [rows, setRows] = useState([])
  const [after, setAfter] = useState(0)
  const [detail, setDetail] = useState(null)
  const [status, setStatus] = useState('APPROVED')
  const [reason, setReason] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(true)

  useEffect(() => {
    let mounted = true
    setBusy(true)
    api.listOnboarding(after).then(data => { if (mounted) setRows(data) })
      .catch(err => { if (mounted) setError(err.message) })
      .finally(() => { if (mounted) setBusy(false) })
    return () => { mounted = false }
  }, [after])

  const open = async id => {
    setBusy(true)
    setError('')
    try {
      const data = await api.onboardingDetail(id)
      setDetail(data)
      setStatus(data.status === 'APPROVED' ? 'LOCKED' : 'APPROVED')
      setReason('')
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  const decide = async event => {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError('')
    try {
      const updated = await api.reviewOnboarding(detail.id, { status, reason, expected_status: detail.status })
      setRows(current => current.map(row => row.id === updated.id ? updated : row))
      await open(updated.id)
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }

  return <section className="admin-card">
    <h2>Hồ sơ Seller và Driver</h2>
    {error && <p role="alert">{error}</p>}
    {busy && <p role="status">Đang tải…</p>}
    {!busy && rows.length === 0 && <p>Không có hồ sơ trên trang này.</p>}
    <ul>
      {rows.map(row => <li key={row.id}><button type="button" disabled={busy} onClick={() => open(row.id)}>
        {row.name} · {row.role} · {statusLabels[row.status]}
      </button></li>)}
    </ul>
    {after > 0 && <button type="button" disabled={busy} onClick={() => { setDetail(null); setAfter(0) }}>Trang đầu</button>}
    {rows.length === 25 && <button type="button" disabled={busy} onClick={() => {
      setDetail(null); setAfter(rows.at(-1).id)
    }}>Trang sau</button>}
    {detail && <article>
      <h3>{detail.name}</h3>
      <dl>
        <dt>Email</dt><dd>{detail.email}</dd>
        <dt>Trạng thái</dt><dd>{statusLabels[detail.status]}</dd>
        {detail.reason && <><dt>Lý do</dt><dd>{detail.reason}</dd></>}
        {Object.entries(fieldLabels).filter(([key]) => detail.details[key]).map(([key, label]) =>
          <div key={key}><dt>{label}</dt><dd>{detail.details[key]}</dd></div>)}
      </dl>
      {detail.status !== 'LOCKED' && <form onSubmit={decide}>
        <label>Quyết định <select value={status} onChange={event => setStatus(event.target.value)}>
          {Object.entries(choices).filter(([next]) => next !== detail.status && (detail.status !== 'APPROVED' || next === 'LOCKED'))
            .map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label>Lý do <textarea value={reason} onChange={event => setReason(event.target.value)}
          maxLength={1000} required={status !== 'APPROVED'} /></label>
        <button disabled={busy}>Lưu quyết định</button>
      </form>}
      {detail.decisions.length > 0 && <section>
        <h4>Lịch sử xét duyệt</h4>
        <ul>{detail.decisions.map(item => <li key={item.id}>
          {statusLabels[item.status]} · Admin #{item.admin_id} · {new Date(item.created_at + 'Z').toLocaleString('vi-VN')}
          {item.reason && <p>{item.reason}</p>}
        </li>)}</ul>
      </section>}
    </article>}
  </section>
}
