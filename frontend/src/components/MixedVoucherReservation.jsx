import { useEffect, useRef, useState } from 'react'
import { api } from '../services/api'
import { VOUCHER_LENGTH } from '../utils/cartCheckout'
import VoucherOfferTerms from './VoucherOfferTerms'
import { mixedMoney } from '../utils/mixedCheckout'
import { checkoutErrorMessage } from '../utils/checkoutSchedule'

const groupLabel = { INTERNAL: 'Giao nội thành', EXTERNAL: 'Giao qua hãng' }
const displayMoney = amount => `${amount.toLocaleString('vi-VN')} ₫`
const groupKey = group => `${group.shopId}:${group.method}`

export default function MixedVoucherReservation({ groups, quotes, now, anyCheckout, anyOrder, reservation,
  pendingId, onUpdate, shopVoucherCodes = {}, showUnavailable = false }) {
  const [available, setAvailable] = useState(false)
  const [code, setCode] = useState('')
  const [preview, setPreview] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const active = useRef(false)
  useEffect(() => {
    const controller = new AbortController()
    api.mixedVoucherSupport(controller.signal).then(value => setAvailable(value.available === true)).catch(() => {})
    return () => controller.abort()
  }, [])

  if (!groups.length || (!available && !reservation && !pendingId && !showUnavailable)) return null
  const voucherCode = code.trim().toUpperCase()
  const hasShopVoucher = Object.keys(shopVoucherCodes).length > 0
  const shopKey = JSON.stringify(shopVoucherCodes)
  const input = { voucher_code: voucherCode, groups: groups.map(group => ({ shop_id: group.shopId,
    fulfillment: group.method, cart_item_ids: group.ids })) }
  const proofEntries = groups.map(group => {
    const quote = quotes[group.key]
    const proof = quote?.voucherProof
    return [groupKey(group), (quote?.voucherProofExpiresAt ?? quote?.expiresAt) > now && proof?.token && proof?.service_date ? proof : null]
  })
  const ready = proofEntries.every(([, proof]) => proof !== null)
  const quoteProofs = ready ? Object.fromEntries(proofEntries) : undefined
  const quoteProofKey = JSON.stringify(quoteProofs)
  const accepted = preview?.code === voucherCode && preview.shopKey === shopKey
    && preview.quoteProofKey === quoteProofKey ? preview : null

  async function run(action) {
    if (active.current) return
    active.current = true
    setBusy(true)
    setError('')
    try { await action() }
    catch (failure) { setError(checkoutErrorMessage(failure)) }
    finally { active.current = false; setBusy(false) }
  }
  function showPreview() {
    return run(async () => {
      setPreview(null)
      const result = await api.mixedVoucherPreview({
        ...input,
        ...(hasShopVoucher ? { shop_voucher_codes: shopVoucherCodes } : {}),
        ...(quoteProofs ? { quote_proofs: quoteProofs } : {}),
      })
      const amount = mixedMoney(result.discount_vnd)
      const shares = Object.fromEntries(groups.map(group => [groupKey(group),
        mixedMoney(result.group_discounts_vnd?.[groupKey(group)])]))
      if (result.status !== 'PREVIEW_ONLY' || !amount || Object.values(shares).some(value => value === null) ||
          Object.values(shares).reduce((total, value) => total + value, 0) !== amount) {
        throw new Error('Chưa xác minh được phần giảm của từng nhóm.')
      }
      const shopAmounts = Object.values(result.shop_vouchers ?? {}).map(share => mixedMoney(share.discount_vnd))
      if (shopAmounts.some(value => value == null) || (hasShopVoucher && result.reservation_available !== false))
        throw new Error('Chưa xác minh được phép tính voucher Shop và voucher toàn sàn.')
      setPreview({ code: voucherCode, shopKey, quoteProofKey, amount, shares, terms: result.voucher,
        adjusted: result.voucher_discount_adjusted || Object.values(result.shop_vouchers ?? {})
          .some(share => share.voucher_discount_adjusted),
        shopDiscount: shopAmounts.reduce((total,value) => total + value,0) })
    })
  }
  function showReservation(value, id) {
    if (value?.plan_id === id && value.status === 'CANCELLED_UNCOMMITTED') {
      setPreview(null)
      onUpdate(null, null)
      return
    }
    if (value?.plan_id !== id || !Array.isArray(value.groups) || !Number.isFinite(Date.parse(value.expires_at)) ||
        value.groups.some(group => !groupLabel[group.fulfillment] || !mixedMoney(group.discount_vnd) ||
          !groups.some(candidate => candidate.shopId === group.shop_id && candidate.method === group.fulfillment))) {
      throw new Error('Chưa xác nhận được phản hồi giữ lượt. Hãy tra cứu lại phiên.')
    }
    onUpdate(value, null)
  }
  function reserve() {
    return run(async () => {
      if (!ready || !accepted || anyCheckout || anyOrder || hasShopVoucher) return
      const id = pendingId || globalThis.crypto?.randomUUID?.()
      if (!id) throw new Error('Trình duyệt chưa hỗ trợ giữ lượt voucher an toàn.')
      onUpdate(null, id)
      let result
      try {
        result = await api.reserveMixedVoucher({ ...input, plan_id: id, expected_discount_vnd: accepted.amount,
          expected_group_discounts_vnd: accepted.shares, quote_proofs: quoteProofs })
      } catch (failure) {
        if (!pendingId && [400, 401, 403, 404, 409, 422].includes(failure.status)) onUpdate(null, null)
        throw failure
      }
      showReservation(result, id)
    })
  }
  return <section className="mixedGroup" aria-labelledby="mixed-voucher-heading">
    <h2 id="mixed-voucher-heading">Voucher toàn sàn</h2>
    {!available && !reservation && !pendingId ? <p>Chưa xác nhận được quyền áp dụng voucher toàn sàn cho phiên này.</p> :
    reservation ? <>
      {reservation.code && <p><strong>{reservation.code}</strong> · <span className="voucherSelected">Đã giữ lượt</span></p>}
      <ul>{reservation.groups.map(group => <li key={`${group.shop_id}:${group.fulfillment}`}>
        {groups.find(item => item.shopId === group.shop_id && item.method === group.fulfillment)?.shop}
        {' · '}{groupLabel[group.fulfillment]}{' · '}{displayMoney(group.discount_vnd)}
        {group.cancelled ? ' · Đã bỏ ưu đãi' : ''}
      </li>)}</ul>
      {Date.parse(reservation.expires_at) <= now && <p>Các nhóm chưa đặt đã hết thời hạn giữ ưu đãi.</p>}
      <button className="secondary" type="button" disabled={busy || anyCheckout || reservation.groups.every(group => group.cancelled || group.order_id)}
        onClick={() => run(async () => showReservation(await api.cancelMixedVoucher(reservation.plan_id), reservation.plan_id))}>
        Bỏ ưu đãi các nhóm chưa đặt
      </button>
      {!anyOrder && reservation.groups.every(group => group.cancelled && !group.order_id) &&
        <button className="secondary" type="button" onClick={() => { setPreview(null); onUpdate(null, null) }}>Dùng mã khác</button>}
    </> : <>
      {hasShopVoucher && <p>Có thể xem phần giảm toàn sàn sau voucher Shop. Với nhóm giao qua hãng hỗ trợ tổ hợp, nhập mã toàn sàn trong báo giá của nhóm.</p>}
      {!ready && <p>Lấy báo giá còn hiệu lực cho tất cả nhóm trước khi giữ lượt.</p>}
      {anyOrder && <p>Chỉ giữ ưu đãi chung trước khi tạo đơn đầu tiên.</p>}
      <label className="mixedChoice">Nhập mã voucher toàn sàn
        <input value={code} autoComplete="off" maxLength={VOUCHER_LENGTH} disabled={busy || anyOrder}
          onChange={event => { setCode(event.target.value); setError(''); setPreview(null) }} />
      </label>
      <div className="mixedGroupActions">
        <button className="secondary" type="button" onClick={showPreview}
          disabled={busy || voucherCode.length < 3 || anyOrder || anyCheckout}>Xem phân bổ</button>
        {accepted && !hasShopVoucher && <button className="primary" type="button" onClick={reserve}
          disabled={busy || !ready || anyOrder || anyCheckout || Boolean(pendingId)}>Giữ một lượt cho các nhóm</button>}
        {pendingId && <button className="secondary" type="button" disabled={busy}
          onClick={() => run(async () => showReservation(await api.readMixedVoucher(pendingId), pendingId))}>Tra cứu giữ lượt</button>}
        {pendingId && <button className="secondary" type="button" disabled={busy}
          onClick={() => run(async () => showReservation(await api.cancelMixedVoucher(pendingId), pendingId))}>Dừng yêu cầu giữ lượt</button>}
      </div>
      {accepted && <VoucherOfferTerms voucher={accepted.terms}/>}
      {accepted?.adjusted && <p role="status">Mức giảm đã được điều chỉnh theo giá trị thanh toán tối thiểu của từng đơn hàng.</p>}
      {hasShopVoucher && accepted && <p>Giảm tiền hàng từ Shop {displayMoney(accepted.shopDiscount)}.
        Giá trị bên dưới là phần giảm thêm của voucher toàn sàn trên tiền hàng còn lại.</p>}
      {accepted && <p role="status">Tổng giảm {displayMoney(accepted.amount)}.
        {' '}{groups.map(group => `${group.shop} (${groupLabel[group.method]}) ${displayMoney(accepted.shares[groupKey(group)])}`).join(' · ')}</p>}
    </>}
    {error && <p role="alert">{error}</p>}
  </section>
}
