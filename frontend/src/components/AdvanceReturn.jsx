import { useState } from 'react'
import { api } from '../services/api'

export default function AdvanceReturn({ cod, id, status, seller = false, reload }) {
  const [file, setFile] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  if (!cod || !(cod.return_due || cod.return_reported || cod.return_confirmed)) return null
  const amount = Number(cod.return_amount)
  const canSubmit = Number.isFinite(amount) && amount > 0 && !cod.return_confirmed && !cod.admin_return_managed
    && (seller ? cod.return_due && !cod.return_reported : cod.return_reported)
  const submit = async event => {
    event.preventDefault()
    if (!canSubmit || !file || busy) return
    setBusy(true)
    setError('')
    try {
      const send = seller ? api.sellerReturnAdvance : api.driverConfirmAdvanceReturn
      await send(id, file, cod.return_amount)
      await reload()
      setFile(null)
    } catch (err) { setError(err.message) }
    finally { setBusy(false) }
  }
  return <section className="driverCashForm" aria-label="Hoàn tiền ứng cho tài xế">
    <h3>Hoàn tiền ứng cho tài xế</h3>
    <p>{status === 'ARRIVED_AT_SHOP' ? 'Trả lại tiền ứng nếu dừng lấy hàng' : 'Khi nhận lại hoa, shop hoàn tiền ứng cho tài xế'}{Number.isFinite(amount) ? `: ${amount.toLocaleString('vi-VN')}đ` : ''}.</p>
    <p role="status">{cod.admin_return_paid ? 'Admin đã xác minh khoản chi hộ cho tài xế.' : cod.admin_return_managed ? 'Admin đang đối soát khoản ứng.' : cod.return_confirmed ? 'Tài xế đã xác nhận nhận lại tiền ứng.' : cod.return_reported ? 'Shop đã báo hoàn tiền. Chờ tài xế xác nhận.' : 'Chờ shop ghi nhận hoàn tiền ứng.'}</p>
    {canSubmit && <form onSubmit={submit}>
      <label>Ảnh chứng từ hoàn tiền<input type="file" accept="image/jpeg,image/png,image/webp" required onChange={e => setFile(e.target.files?.[0] || null)} /></label>
      <button className="btnAction primary" disabled={busy || !file}>{busy ? 'Đang gửi…' : seller ? 'Ghi nhận đã hoàn tiền ứng' : 'Xác nhận đã nhận lại tiền ứng'}</button>
    </form>}
    {error && <p className="formError" role="alert">{error}</p>}
  </section>
}
