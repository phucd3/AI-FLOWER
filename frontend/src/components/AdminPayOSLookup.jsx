import { useState } from 'react'
import { api } from '../services/api'
import { vietnamDateTime as when } from '../utils/vietnamTime'

const types = { AFD: 'Thanh toán đơn', AFV: 'Nạp ví khách hàng', AFS: 'Nạp ví nhà bán' }
const statuses = {
  UNKNOWN: 'Chờ kiểm tra', PENDING: 'Chờ thanh toán', PAID: 'Đã xác minh',
  EXPIRED: 'Hết hạn', CANCELLED: 'Đã hủy', FAILED: 'Thất bại', REVIEW: 'Cần đối soát',
}

export default function AdminPayOSLookup() {
  const [kind, setKind] = useState('code')
  const [value, setValue] = useState('')
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState(null)
  const [error, setError] = useState('')
  async function search(event) {
    event.preventDefault()
    if (busy || !value.trim()) return
    setBusy(true)
    setError('')
    setResult(null)
    try { setResult(await api.adminLookupPayos({kind, value: value.trim()})) }
    catch (failure) { setError(failure.message) }
    finally { setBusy(false) }
  }
  return <section className="financeBox">
    <h3>Tra cứu khoản thu payOS</h3>
    <form className="financeForm" onSubmit={search}>
      <label>Tra theo <select value={kind} disabled={busy} onChange={e => {
        setKind(e.target.value)
        setValue('')
        setResult(null)
        setError('')
      }}>
        <option value="code">Mã giao dịch</option>
        <option value="order">Mã đơn</option>
        <option value="bank">Mã tham chiếu ngân hàng</option>
        <option value="account">4 số cuối tài khoản nhận</option>
      </select></label>
      <label>Nội dung tra cứu <input required value={value} disabled={busy}
        onChange={e => setValue(e.target.value)} maxLength={kind === 'account' ? 4 : 128}
        inputMode={kind === 'account' ? 'numeric' : 'text'} autoComplete="off" /></label>
      <button type="submit" className="secondary" disabled={busy}>{busy ? 'Đang tra cứu…' : 'Tra cứu'}</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {result && <>
      <p role="status">{result.rows.length ? `${result.rows.length} kết quả` : 'Không tìm thấy giao dịch phù hợp.'}</p>
      {result.truncated && <p>Kết quả đã giới hạn. Dùng mã giao dịch hoặc mã tham chiếu để tra chính xác.</p>}
      <ul className="financeList">{result.rows.map((row, index) =>
        <li key={row.transaction_code || index}>
          <strong>{types[row.kind]} · {Number(row.amount_vnd).toLocaleString('vi-VN')} ₫</strong>
          <small>{row.requires_review ? 'Cần đối soát' : (row.verified ? 'Đã xác minh' : statuses[row.status] || 'Chưa xác minh')} · {when(row.created_at)}</small>
          <small>{[row.transaction_code, row.order_id && `Đơn ${row.order_code || '#' + row.order_id}`,
            row.bank_reference_tail && `Mã ngân hàng …${row.bank_reference_tail}`,
            row.account_tail && `Tài khoản nhận …${row.account_tail}`].filter(Boolean).join(' · ')}</small>
        </li>
      )}</ul>
    </>}
  </section>
}
