import { useEffect, useRef, useState } from 'react'
import './finance-confirmation.css'

const amounts = new Set(['amount', 'verified_amount', 'confirmed_amount', 'shipping_cost', 'failed_fee',
  'seller_fee', 'driver_fee', 'platform_fee'])
const names = {
  amount: 'Số tiền', verified_amount: 'Số tiền xác minh', confirmed_amount: 'Số tiền thu',
  shipping_cost: 'Chi phí giao', failed_fee: 'Phí giao thất bại', seller_fee: 'Shop chịu',
  driver_fee: 'Tài xế chịu', platform_fee: 'Nền tảng chịu', evidence_ref: 'Mã chứng từ',
  evidence: 'Chứng từ', movement_ref: 'Mã giao dịch', reference: 'Mã giao dịch',
  reason_code:'Mã lý do',action:'Thao tác',full_name:'Họ tên mới',recipient_ids:'ID tài khoản nhận',role:'Nhóm vai trò',title:'Tiêu đề thông báo',body:'Nội dung thông báo',
  beneficiary_last_four: 'Bốn số cuối tài khoản', reason: 'Lý do', transfer_image: 'Ảnh chứng từ',
}
const terms = {
  LOCK:'Khóa tài khoản',UNLOCK:'Mở lại tài khoản',DISABLE:'Vô hiệu hóa tài khoản',UPDATE_PROFILE:'Cập nhật họ tên',
  CUSTOMER:'Customer',SELLER:'Seller',DRIVER:'Driver',
  AUTHORIZE_RETURN:'Yêu cầu hoàn hàng',VERIFY_RETURN:'Xác minh kiểm hàng hoàn',RESOLVE:'Kết luận hồ sơ',EVIDENCE:'Bổ sung chứng từ',
  EVIDENCE_VERIFIED: 'Đã đối chiếu chứng từ', EVIDENCE_REJECTED: 'Chứng từ chưa đạt',
  BENEFICIARY_MISMATCH: 'Thụ hưởng không khớp', INELIGIBLE: 'Không đủ điều kiện',
  BANK_REJECTED: 'Ngân hàng từ chối', UNEXECUTED_CONFIRMED: 'Chưa chuyển tiền',
  DUPLICATE_REQUEST: 'Yêu cầu trùng',
}
const money = value => new Intl.NumberFormat('vi-VN', { style:'currency', currency:'VND', maximumFractionDigits: 2 }).format(value)

export default function FinanceConfirmation() {
  const [entry, setEntry] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const dialog = useRef(null)
  useEffect(() => {
    const open = event => {
      if (dialog.current.open) { event.detail.reject(new Error('Đang có thao tác cần xác thực')); return }
      setEntry(event.detail)
      setError('')
      dialog.current.showModal()
    }
    window.addEventListener('flowerai-finance-confirmation', open)
    return () => window.removeEventListener('flowerai-finance-confirmation', open)
  }, [])
  const close = () => {
    entry?.reject(Object.assign(new Error('Đã hủy thao tác'), { beforeWrite: true }))
    dialog.current.close()
    setEntry(null)
  }
  return <dialog ref={dialog} className="codEvidenceDialog financeConfirmation" aria-labelledby="finance-confirmation-title" onCancel={event => {
    event.preventDefault()
    if (!busy) close()
  }}>
    {entry && <form className="financeBox" onSubmit={async event => {
      event.preventDefault()
      if (busy) return
      setBusy(true)
      setError('')
      const input = event.currentTarget.elements.namedItem('finance-password')
      const password = input.value
      input.value = ''
      try {
        entry.resolve(await entry.confirm(password))
        dialog.current.close()
        setEntry(null)
      } catch (err) { setError(err.message); input.focus() }
      finally { setBusy(false) }
    }}>
      <h3 id="finance-confirmation-title">{['ACCOUNT','NOTIFICATION','EXTERNAL_CLAIM'].includes(entry.context?.kind)?'Xác nhận thao tác quản trị':'Xác nhận nghiệp vụ tài chính'}</h3>
      <p>{entry.context?.title || 'Xác thực thao tác đã chọn'}{entry.context?.recipient && ` · ${entry.context.recipient}`}</p>
      {entry.context?.reference && <p>Mã hồ sơ <strong>{entry.context.reference}</strong></p>}
      {entry.context?.amount != null && <p>Số tiền hồ sơ <strong>{money(entry.context.amount)}</strong></p>}
      <dl>{Object.entries(entry.body || {}).filter(([key, value]) => Object.hasOwn(names,key) && value != null && value !== '')
        .map(([key, value]) => <div key={key}><dt>{names[key]}</dt>
          <dd>{key === 'transfer_image' ? 'Đã chọn ảnh' : amounts.has(key) ? money(value) : Array.isArray(value)?value.join(', '):['action','role','reason_code'].includes(key)&&Object.hasOwn(terms,value)?terms[value]:value}</dd></div>)}</dl>
      {entry.context?.kind==='EXTERNAL_CLAIM'&&<section aria-label="Nội dung quyết định hồ sơ giao nhận">
        <p>Hồ sơ #{entry.body?.root_id} · phiên bản {entry.body?.expected_revision}</p>
        {entry.body?.details?.outcome&&<p>Kết luận: {entry.body.details.outcome==='RELEASE'?'Kết thúc giữ tiền theo hồ sơ':'Cho phép lập hồ sơ hoàn tiền; tiếp tục giữ tiền'}</p>}
        {entry.body?.details?.responsibility&&<p>Trách nhiệm: {({SELLER:'Shop',CARRIER:'Hãng vận chuyển',CUSTOMER:'Customer'})[entry.body.details.responsibility]||'Chưa xác định'}</p>}
        {entry.body?.details?.platform_freight_reversal_vnd>0&&<p>Đảo tài trợ cước sàn
          {' '}<b>{money(entry.body.details.platform_freight_reversal_vnd)}</b></p>}
        {entry.body?.details?.goods_vnd!=null&&<p>Tiền hàng đề nghị hoàn: <b>{money(entry.body.details.goods_vnd)}</b> · Cước đề nghị hoàn: <b>{money(entry.body.details.freight_vnd)}</b></p>}
        {!!entry.body?.details?.lines?.length&&<p>Số dòng yêu cầu hoàn: {entry.body.details.lines.length} · Tổng số lượng: {entry.body.details.lines.reduce((sum,line)=>sum+line.quantity,0)}</p>}
        {!!entry.body?.details?.return_lines?.length&&<ul>{entry.body.details.return_lines.map(line=><li key={`${line.order_item_id}:${line.batch_id}`}>Dòng #{line.order_item_id} · {line.batch_id == null ? 'không theo lô' : `lô #${line.batch_id}`} · {line.quantity} · {({GOOD:'Có thể nhập lại kho',DAMAGED:'Hàng hỏng',EXPIRED:'Hết hạn',UNSALEABLE:'Không thể tái bán'})[line.condition]||'Chưa xác định'}</li>)}</ul>}
        <p>Chứng từ được dẫn: {entry.body?.details?.document_ids?.length||0}. Quyết định này không xác nhận đã chuyển tiền.</p>
      </section>}
      {Math.max(Number(entry.context?.amount || 0), ...[...amounts].map(key => Number(entry.body?.[key] || 0))) >= entry.limit * 0.8 &&
        <p role="alert">Giao dịch gần hoặc vượt hạn mức {money(entry.limit)}. Đối chiếu lại số tiền và người nhận.</p>}
      {error && <p role="alert">{error}</p>}
      <label>Mật khẩu Admin<input type="password" name="finance-password" autoComplete="current-password" required autoFocus /></label>
      <div className="codDialogHead">
        <button type="button" className="secondary" disabled={busy} onClick={close}>Hủy</button>
        <button type="submit" className="btn" disabled={busy}>{busy ? 'Đang xác thực…' : 'Xác nhận thao tác'}</button>
      </div>
    </form>}
  </dialog>
}
