import { useEffect, useRef, useState } from 'react'
import { api } from '../services/api'
import VoucherOfferTerms from './VoucherOfferTerms'
import { mixedMoney } from '../utils/mixedCheckout'

const vnd = amount => `${amount.toLocaleString('vi-VN')} ₫`
const methods = { INTERNAL: 'Giao nội thành', EXTERNAL: 'Giao qua hãng' }

export default function ShippingVoucherPreview({ groups, quotes, now, enabled, localEnabled, hold, pendingId, onHold, anyCheckout, anyOrder }) {
  const [code, setCode] = useState('')
  const [state, setState] = useState(null)
  const [busy, setBusy] = useState(false)
  const [holdError, setHoldError] = useState('')
  const request = useRef(null)
  const holdRequest = useRef(false)
  useEffect(() => () => request.current?.abort(), [])
  const proofs = groups.filter(group => !enabled || group.method === 'EXTERNAL' ||
    (localEnabled && quotes[group.key]?.method === 'COD')).map(group => quotes[group.key]).filter(quote => (quote?.shippingProofExpiresAt ?? quote?.expiresAt) > now)
    .map(quote => quote.shippingVoucherProof).filter(Boolean)
  const key = JSON.stringify([code, ...proofs.map(proof => proof.token)])
  const current = state?.key === key ? state : null
  if (!enabled && !proofs.length && !hold && !pendingId) return null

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
      setState({ key, rows, terms: result.voucher })
    } catch (error) {
      if (!controller.signal.aborted) setState({ key, error: error.message })
    }
  }

  async function runHold(action) {
    if (holdRequest.current) return
    holdRequest.current = true
    setBusy(true)
    setHoldError('')
    try { await action() }
    catch (error) { setHoldError(error.message || 'Chưa xác nhận được trạng thái voucher cước.') }
    finally { holdRequest.current = false; setBusy(false) }
  }

  function acceptHold(result, id) {
    if (result.hold_id !== id || !['HELD','EXPIRED','RELEASED'].includes(result.status)
        || (result.status === 'HELD' && !Array.isArray(result.groups))) throw new Error('Chưa xác minh được phiên giữ lượt.')
    onHold(result.status === 'RELEASED' ? null : result, null)
  }

  function reserve() {
    return runHold(async () => {
      if (!current?.rows || anyCheckout || anyOrder || pendingId) return
      const id = globalThis.crypto?.randomUUID?.()
      if (!id) throw new Error('Trình duyệt chưa hỗ trợ giữ lượt an toàn.')
      onHold(null, id)
      const expected_discounts_vnd = Object.fromEntries(current.rows.map(row =>
        [`${row.shop_id}:${row.fulfillment}`, row.shipping_discount_vnd]))
      try { acceptHold(await api.holdShippingVoucher({ hold_id:id, voucher_code:code.trim(), proofs, expected_discounts_vnd }),id) }
      catch (error) {
        if ([400,401,403,404,409,422].includes(error.status)) onHold(null,null)
        throw error
      }
    })
  }

  return <section className="mixedGroup" aria-labelledby="shipping-voucher-preview-heading">
    <h2 id="shipping-voucher-preview-heading">Xem trước voucher giảm cước</h2>
    {(hold || pendingId) ? <>
      {hold?.code && <p><strong>{hold.code}</strong> · <span className="voucherSelected">Đã chọn</span></p>}
      {hold?.status === 'HELD' && Date.parse(hold.expires_at)>now && mixedMoney(hold.total_shipping_discount_vnd)!=null &&
        <p>Giảm cước <strong>{vnd(mixedMoney(hold.total_shipping_discount_vnd))}</strong></p>}
      {hold && <p role="status">{Date.parse(hold.expires_at) > now && hold.status === 'HELD'
        ? 'Đã giữ voucher cước. Kiểm tra báo giá mới của nhóm trước khi đặt.' : 'Phiên giữ voucher cước đã hết hiệu lực.'}</p>}
      {pendingId && <button type="button" className="secondary" disabled={busy}
        onClick={() => runHold(async () => acceptHold(await api.readShippingVoucherHold(pendingId),pendingId))}>Tra cứu voucher cước</button>}
      <button type="button" className="secondary" disabled={busy || anyCheckout}
        onClick={() => runHold(async () => {const id=hold?.hold_id || pendingId; acceptHold(await api.cancelShippingVoucherHold(id),id);setState(null)})}>
        Bỏ ưu đãi cước cho nhóm chưa đặt
      </button>
    </> : <>
    <p>{!proofs.length ? 'Lấy báo giá nhóm giao còn hiệu lực để kiểm tra mã giảm cước.' :
      `Có ${proofs.length} nhóm đủ báo giá để kiểm tra mã giảm cước.`}</p>
    <form onSubmit={preview}>
      <label className="mixedChoice">Mã voucher giảm cước
        <input value={code} maxLength={40} autoComplete="off" onChange={event => setCode(event.target.value)} />
      </label>
      <button type="submit" className="secondary" disabled={!proofs.length || code.trim().length < 3 || current?.loading}>Xem mức giảm cước</button>
    </form>
    {current?.loading && <p role="status">Đang tính mức giảm…</p>}
    {current?.error && <p role="alert">{current.error}</p>}
    {current?.rows && <VoucherOfferTerms voucher={current.terms}/>}
    {current?.rows && <div role="status">{current.rows.map(row => <p key={`${row.shop_id}:${row.fulfillment}`}>
      {groups.find(group => group.shopId === row.shop_id && group.method === row.fulfillment)?.shop} · {methods[row.fulfillment]}<br/>
      Cước gốc {vnd(row.original_shipping_vnd)} · Giảm {vnd(row.shipping_discount_vnd)} · Cước dự kiến {vnd(row.customer_shipping_vnd)}
    </p>)}</div>}
    {enabled && current?.rows && <button type="button" className="primary" disabled={busy || anyCheckout || anyOrder}
      onClick={reserve}>Giữ voucher cước cho nhóm đã báo giá</button>}
    </>}
    {holdError && <p role="alert">{holdError}</p>}
  </section>
}
