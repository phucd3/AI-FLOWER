import { useState } from 'react'
import { api } from '../services/api'
import { vietnamDateTime as when } from '../utils/vietnamTime'

const types = { AFD: 'Thanh toán đơn', AFV: 'Nạp ví khách hàng', AFS: 'Nạp ví nhà bán' }
const roles = { CUSTOMER: 'Khách hàng', SELLER: 'Nhà bán', DRIVER: 'Tài xế', ADMIN: 'Quản trị viên' }
const statuses = {
  UNKNOWN: 'Chờ kiểm tra', PENDING: 'Chờ thanh toán', PAID: 'Đã xác minh',
  EXPIRED: 'Hết hạn', CANCELLED: 'Đã hủy', FAILED: 'Thất bại', REVIEW: 'Cần đối soát',
}

export default function AdminPayOSLookup({ walletFundings }) {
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
    <p className="financeHint">Tài khoản AI FLOWER được xác định từ chủ đơn hoặc chủ ví. Danh tính người chuyển khoản ngân hàng chưa được xác minh ở đây.</p>
    <form className="financeForm" onSubmit={search}>
      <label>Tra theo <select value={kind} disabled={busy} onChange={e => {
        setKind(e.target.value)
        setValue('')
        setResult(null)
        setError('')
      }}>
        <option value="code">Mã tra cứu nội bộ</option>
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
      {result.truncated && <p>Kết quả đã giới hạn. Dùng mã tra cứu hoặc mã tham chiếu để tra chính xác.</p>}
      <ul className="financeList">{result.rows.map((row, index) =>
        <li key={row.transaction_code || index}>
          <strong>{types[row.kind]} · {Number(row.amount_vnd).toLocaleString('vi-VN')} ₫</strong>
          <small>{row.requires_review ? 'Cần đối soát' : (row.verified ? 'Đã xác minh' : statuses[row.status] || 'Chưa xác minh')} · {when(row.created_at)}</small>
          {row.flower_account && <small>Tài khoản AI FLOWER · {roles[row.flower_account.role] || 'Vai trò chưa xác định'} #{row.flower_account.id}
            {row.flower_account.display_name && ` · ${row.flower_account.display_name}`}</small>}
          {row.order_id ? <small>Đơn {row.order_code || '#' + row.order_id}</small>
            : row.funding_id && <small>Hồ sơ nạp ví {row.funding_id}</small>}
          <small>Mã tra cứu nội bộ · {row.transaction_code || 'Không có'}</small>
          <small>Nội dung VietQR đã cấp · {row.transfer_description ||
            (row.transfer_description_withheld ? 'Đã ẩn nội dung ngoài định dạng của sàn' : 'Chưa đọc được')}</small>
          <small>{[row.bank_reference_tail && `Mã ngân hàng …${row.bank_reference_tail}`,
            row.account_tail && `Tài khoản nhận …${row.account_tail}`].filter(Boolean).join(' · ')}</small>
          {row.funding_id && walletFundings?.some(item => item.id === row.funding_id) &&
            <a href={`#payos-funding-${row.funding_id}`}>Mở hồ sơ đối soát nạp ví</a>}
        </li>
      )}</ul>
    </>}
  </section>
}
