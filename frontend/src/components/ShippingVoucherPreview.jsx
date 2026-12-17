import { useEffect, useRef, useState } from 'react'
import { api } from '../services/api'
import { mixedMoney } from '../utils/mixedCheckout'

const vnd = amount => `${amount.toLocaleString('vi-VN')} ₫`
const methods = { INTERNAL: 'Giao nội thành', EXTERNAL: 'Giao qua hãng' }

export default function ShippingVoucherPreview({ groups, quotes, now }) {
  const [code, setCode] = useState('')
  const [state, setState] = useState(null)
  const request = useRef(null)
  useEffect(() => () => request.current?.abort(), [])
  const proofs = groups.map(group => quotes[group.key]).filter(quote => quote?.expiresAt > now)
    .map(quote => quote.shippingVoucherProof).filter(Boolean)
  const key = JSON.stringify([code, ...proofs.map(proof => proof.token)])
  const current = state?.key === key ? state : null
  if (!proofs.length) return null

  async function preview(event) {
    event.preventDefault()
    if (current?.loading) return
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setState({ key, loading: true })
    try {
      const result = await api.shippingVoucherPreview({ voucher_code: code.trim(), proofs }, controller.signal)
      if (controller.signal.aborted) return
      const rows = result.groups
      if (result.status !== 'PREVIEW_ONLY' || !Array.isArray(rows) || !rows.length || rows.some(row =>
        !methods[row.fulfillment] || !groups.some(group => group.shopId === row.shop_id && group.method === row.fulfillment) ||
        ['original_shipping_vnd', 'shipping_discount_vnd', 'customer_shipping_vnd'].some(field => mixedMoney(row[field]) == null) ||
        row.original_shipping_vnd - row.shipping_discount_vnd !== row.customer_shipping_vnd)) {
        throw new Error('Chưa xác minh được số tiền giảm cước.')
      }
      setState({ key, rows })
    } catch (error) {
      if (!controller.signal.aborted) setState({ key, error: error.message })
    }
  }

  return <section className="mixedGroup" aria-labelledby="shipping-voucher-preview-heading">
    <h2 id="shipping-voucher-preview-heading">Xem trước voucher giảm cước</h2>
    <p>Ước tính trên {proofs.length}/{groups.length} nhóm có báo giá còn hiệu lực. Mức giảm hiện chưa áp dụng vào số tiền thanh toán.</p>
    <form onSubmit={preview}>
      <label className="mixedChoice">Mã voucher giảm cước
        <input value={code} maxLength={40} autoComplete="off" onChange={event => setCode(event.target.value)} />
      </label>
      <button type="submit" className="secondary" disabled={code.trim().length < 3 || current?.loading}>Xem mức giảm cước</button>
    </form>
    {current?.loading && <p role="status">Đang tính mức giảm…</p>}
    {current?.error && <p role="alert">{current.error}</p>}
    {current?.rows && <div role="status">{current.rows.map(row => <p key={`${row.shop_id}:${row.fulfillment}`}>
      {groups.find(group => group.shopId === row.shop_id && group.method === row.fulfillment)?.shop} · {methods[row.fulfillment]}<br/>
      Cước gốc {vnd(row.original_shipping_vnd)} · Giảm {vnd(row.shipping_discount_vnd)} · Cước dự kiến {vnd(row.customer_shipping_vnd)}
    </p>)}</div>}
  </section>
}
