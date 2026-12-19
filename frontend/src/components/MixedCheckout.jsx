import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useStore } from '../context/StoreContext'
import { api, COMMERCIAL_LIVE } from '../services/api'
import { checkoutSelection, readCheckoutAttempt, VOUCHER_LENGTH } from '../utils/cartCheckout'
import { groupCheckoutLines, mixedCheckoutAvailable, mixedMoney, mixedTotals } from '../utils/mixedCheckout'
import MixedVoucherReservation from './MixedVoucherReservation'
import ShippingVoucherPreview from './ShippingVoucherPreview'
import CheckoutVoucherPicker from './CheckoutVoucherPicker'
import './mixed-checkout.css'

const methods = { INTERNAL: 'Giao nội thành', EXTERNAL: 'Giao qua hãng' }
const paymentLabels = { UNPAID: 'Chưa thanh toán', PENDING: 'Chờ xác minh', PAID: 'Đã thanh toán', FAILED: 'Thất bại',
  CANCELLED: 'Đã hủy', REFUNDED: 'Đã hoàn', PARTIALLY_REFUNDED: 'Đã hoàn một phần', EXPIRED: 'Hết hạn' }
const orderLabels = { PENDING: 'Chờ xác nhận', PENDING_PAYMENT: 'Chờ thanh toán',
  CONFIRMED: 'Đã xác nhận', PREPARING: 'Đang chuẩn bị', READY: 'Sẵn sàng',
  DELIVERING: 'Đang giao', DELIVERED: 'Đã giao', CANCELLED: 'Đã hủy', FAILED: 'Giao thất bại' }
const format = n => n == null ? 'Chưa xác định' : n.toLocaleString('vi-VN') + ' ₫'

function storedPlan(storageKey, ids) {
  try {
    const snapshot = JSON.parse(sessionStorage.getItem(storageKey))
    if (!Array.isArray(snapshot?.groups) || !snapshot.groups.length ||
      snapshot.groups.flatMap(group => group.ids).sort((a, b) => a - b).join(',') !== ids.join(',')) return null
    if (snapshot.groups.some(group => !Number.isInteger(group.shopId) || !methods[group.method]
      || group.key !== `${group.shopId}-${group.method.toLowerCase()}`)) return null
    return snapshot
  } catch { return null }
}

function summaryFromOrder(order) {
  if (!Number.isSafeInteger(order?.id) || order.id <= 0) throw Error('Chưa xác nhận được đơn hàng của nhóm.')
  return { orderId: order.id, method: order.payment?.method, amount: mixedMoney(order.total_amount),
    orderStatus: order.status, paymentStatus: order.payment_status || order.payment?.status }
}

function GroupCard({ group, Panel, summary, quote, pending, failure, report, scope, voucher, voucherConflict, onVoucher,
  cartReady, voucherPlanId, voucherBlocked, sharedDiscount, shippingHoldId, shippingPaymentMethod, voucherPicker }) {
  const [expanded, setExpanded] = useState(false)
  const [mounted, setMounted] = useState(false)
  const [checking, setChecking] = useState(false)
  const [checkError, setCheckError] = useState(false)
  const quoteUpdate = useCallback(value => report(group.key, 'quote', value), [report, group.key])
  const pendingUpdate = useCallback(value => report(group.key, 'pending', value), [report, group.key])
  const failureUpdate = useCallback(value => report(group.key, 'failure', value), [report, group.key])
  const orderUpdate = useCallback(order => report(group.key, 'order', summaryFromOrder(order)), [report, group.key])
  async function readOrder() {
    if (checking) return
    setChecking(true)
    setCheckError(false)
    try { orderUpdate(await api.order(summary.orderId)) }
    catch { setCheckError(true) }
    finally { setChecking(false) }
  }
  const methodLabel = group.method === 'EXTERNAL' || shippingPaymentMethod === 'PAYOS' ? 'Trả trước qua payOS' : 'Theo phương thức đã chọn'
  const status = summary?.orderId ? 'Đã tạo đơn' : pending ? 'Chờ đối chiếu yêu cầu'
    : failure ? 'Nhóm cần thử lại' : quote ? 'Có báo giá' : 'Chưa tạo đơn'
  return <article className="mixedGroup">
    <div className="mixedGroupHeading"><h2>{group.shop}</h2><span>{status}</span></div>
    <p>{group.seller === group.shop ? '' : `Seller ${group.seller} · `}{methods[group.method]} · {group.ids.length} dòng</p>
    {summary?.orderId ? <>
      <p>{paymentLabels[summary.paymentStatus] || 'Xem tình trạng thanh toán trong đơn'} · {orderLabels[summary.orderStatus] || 'Xem tình trạng giao trong đơn'}</p>
      <div className="mixedGroupActions">
        <Link className="secondary" to={`/orders/${summary.orderId}`}>Xem đơn #{summary.orderId}</Link>
        {summary.method === 'PAYOS' && summary.orderStatus === 'PENDING_PAYMENT' &&
          <Link className="primary" to={`/orders/${summary.orderId}/payment`}>Mở thanh toán của nhóm</Link>}
        <button type="button" className="secondary" disabled={checking} onClick={readOrder}>Cập nhật trạng thái</button>
      </div>
      {checkError&&<p role="alert">Chưa cập nhật được trạng thái. Đơn đã tạo vẫn có trong danh sách đơn hàng.</p>}
    </> : <>
      <p>{methodLabel}{quote ? ` · ${format(quote.amount)}` : ''}</p>
      {failure && !expanded && <p role="alert">{failure}</p>}
      <button type="button" className="secondary" aria-expanded={expanded} onClick={() => {
        setMounted(true)
        setExpanded(value => !value)
      }}>{expanded ? 'Thu gọn' : pending ? 'Mở để tra cứu hoặc gửi lại' : 'Mở báo giá và đặt nhóm'}</button>
      {mounted && <div hidden={!expanded} className="mixedPanel">
        {voucherPlanId ? <p>Voucher toàn sàn giảm {format(sharedDiscount)} cho nhóm này.</p> : !voucherPicker && <label>Mã voucher Shop của nhóm
          <input value={voucher} maxLength={VOUCHER_LENGTH} autoComplete="off"
            disabled={!cartReady} onChange={event => onVoucher(group.key, event.target.value)} />
        </label>}
        {voucherConflict && <p role="alert">Mã này đang được nhập ở nhiều nhóm. Chỉ giữ mã ở nhóm muốn áp dụng.</p>}
        <Panel group={{ ids: group.ids, shopId: group.shopId, scope, voucher, voucherConflict, voucherPlanId, voucherBlocked, shippingHoldId, shippingPaymentMethod,
          onQuote: quoteUpdate, onPending: pendingUpdate, onOrder: orderUpdate, onFailure: failureUpdate }} />
      </div>}
    </>}
  </article>
}

function MixedPlan({ ids, accountId, Internal, External, shippingVoucherEnabled, localShippingVoucherEnabled, localShippingPayosVouchersEnabled }) {
  const { cart, cartStatus } = useStore()
  const [choices,setChoices] = useState({})
  const [vouchers,setVouchers] = useState({})
  const [summary,setSummary] = useState({})
  const [now,setNow] = useState(Date.now)
  const storageKey = `flower-mixed-${accountId}-${ids.join('-')}`
  const [plan,setPlan] = useState(() => storedPlan(storageKey, ids))
  const planRef = useRef(plan)
  const persist = useCallback(next => {
    planRef.current = next
    setPlan(next)
    try { sessionStorage.setItem(storageKey, JSON.stringify(next)) } catch { /* This tab keeps the active plan. */ }
  }, [storageKey])
  const scopeOf = group => `mixed-${group.key}-${group.ids.join('-')}`
  const report = useCallback((key, type, value) => {
    if (type === 'order') {
      const state = planRef.current
      persist({ ...state, orders: { ...state.orders, [key]: value } })
      return
    }
    setSummary(current => ({ ...current, [key]: { ...current[key], [type]: value,
      ...(type === 'pending' && value ? { failure: null } : {}) } }))
  }, [persist])
  function onVoucher(key, value) {
    setVouchers(current => ({ ...current, [key]: value }))
  }
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [])
  const selected = cart.filter(line => ids.includes(line.cartId))
  const cartReady = cartStatus === 'ready'
  const groups = plan?.groups || groupCheckoutLines(selected, choices)
  const orders = plan?.orders || {}
  const quotes = Object.fromEntries(groups.map(group => [group.key, orders[group.key] || summary[group.key]?.quote]))
  const totals = mixedTotals(groups, quotes, now)
  const committedCount = Object.keys(orders).length
  const shippingHold = plan?.shippingHold
  const anyCheckout = groups.some(group => Boolean(summary[group.key]?.pending || readCheckoutAttempt(accountId, scopeOf(group))))
  function updateReservation(reservation, voucherRequestId) {
    const current = planRef.current
    persist({ ...current, reservation, voucherRequestId })
  }
  function updateShippingHold(shippingHold, shippingRequestId) {
    persist({ ...planRef.current, shippingHold, shippingRequestId })
  }
  const goodsReservation = plan?.reservation
  const unplaced = share => !orders[`${share.shop_id}-${share.fulfillment.toLowerCase()}`]
  const holdGroupAllowed = share => share.fulfillment === 'EXTERNAL'
    || (localShippingVoucherEnabled && (share.payment_method !== 'PAYOS' || localShippingPayosVouchersEnabled))
  const activeShippingHold = shippingHold?.status === 'HELD' && Date.parse(shippingHold.expires_at) > now
  const platformShares = Date.parse(goodsReservation?.expires_at) > now
    ? (goodsReservation.groups ?? []).filter(share => !share.cancelled && !share.order_id && unplaced(share)) : []
  const freightSavings = activeShippingHold
    ? (shippingHold.groups ?? []).filter(share => unplaced(share) && holdGroupAllowed(share))
      .reduce((sum,share) => sum + (mixedMoney(share.shipping_discount_vnd) ?? 0),0) : 0
  const shopChoices = groups.filter(group => !orders[group.key])
  const shopVoucherCodes = shippingVoucherEnabled ? Object.fromEntries(shopChoices.flatMap(group => {
    const code = vouchers[group.key]?.trim().toUpperCase()
    return code ? [[group.shopId, code]] : []
  })) : {}
  const appliedShopQuotes = shopChoices
    .map(group => ({ key: group.key, code: vouchers[group.key]?.trim().toUpperCase(), quote: quotes[group.key] }))
    .filter(({ code, quote }) => code && quote?.expiresAt > now && quote.goodsVoucher?.scope === 'SHOP'
      && code === quote.goodsVoucher.code.toUpperCase())
  const stackedPlatform = appliedShopQuotes.flatMap(({ quote }) =>
    quote.stackedPlatformVoucher ? [mixedMoney(quote.stackedPlatformVoucher.discount_vnd) ?? 0] : [])
  const totalSavings = platformShares.reduce((sum, share) => sum + (mixedMoney(share.discount_vnd) ?? 0), freightSavings)
    + appliedShopQuotes.reduce((sum, { quote }) => sum + (mixedMoney(quote.goodsVoucher.discount_vnd) ?? 0), 0)
    + stackedPlatform.reduce((sum, amount) => sum + amount, 0)
  const selectedCount = Number(platformShares.length > 0) + Number(freightSavings > 0) + appliedShopQuotes.length
    + stackedPlatform.length
  const offerProps = { groups, quotes, now, anyCheckout, anyOrder: committedCount > 0 }
  const platformPicker = <MixedVoucherReservation {...offerProps} reservation={goodsReservation}
    pendingId={plan?.voucherRequestId} onUpdate={updateReservation}
    shopVoucherCodes={shopVoucherCodes}
    showUnavailable={shippingVoucherEnabled}/>
  const shippingPicker = <ShippingVoucherPreview {...offerProps} enabled={shippingVoucherEnabled}
    localEnabled={localShippingVoucherEnabled}
    localPayosEnabled={localShippingPayosVouchersEnabled}
    hold={shippingHold} pendingId={plan?.shippingRequestId} onHold={updateShippingHold}/>
  return <main className="page mixedCheckout">
    <Link to="/cart">← Về giỏ hàng</Link>
    <h1>Thanh toán theo nhóm giao hàng</h1>
    <p>Mỗi nhóm thuộc một cửa hàng và một cách giao. Tổng dự kiến tính từ báo giá còn hiệu lực và các đơn chưa hủy hoặc hoàn tiền. Xem chi tiết từng đơn để đối chiếu số tiền đã thu và đã hoàn.</p>
    <p>Hoàn tất thanh toán của nhóm đang chờ payOS trước khi đặt nhóm trả trước tiếp theo.</p>
    {!plan ? <>
      {cartReady && selected.length !== ids.length && <p role="alert">Một số dòng đã chọn không còn trong giỏ.</p>}
      {selected.filter(line => line.selectedVariant?.shipping_method === 'BOTH').map(line =>
        <label className="mixedChoice" key={line.cartId}>{line.name}
          <select value={choices[line.cartId] || 'INTERNAL'}
            onChange={event => setChoices(current => ({ ...current, [line.cartId]: event.target.value }))}>
            <option value="INTERNAL">Giao nội thành</option><option value="EXTERNAL">Giao qua hãng</option>
          </select>
        </label>
      )}
      <ul>{groups.map(group => <li key={group.key}>{group.shop} · {methods[group.method]} · {group.ids.length} dòng</li>)}</ul>
      <button type="button" className="primary" disabled={!cartReady || selected.length !== ids.length || !groups.length}
        onClick={() => persist({ groups, orders: {} })}>Xác nhận nhóm giao</button>
    </> : <>
      {shippingVoucherEnabled ? <CheckoutVoucherPicker count={selectedCount} savings={totalSavings}>
        {shippingPicker}
        {platformPicker}
        <section className="mixedGroup" aria-labelledby="shop-vouchers-heading">
          <h2 id="shop-vouchers-heading">Voucher Shop</h2>
          {shopChoices.length === 0 && <p>Các nhóm đã tạo đơn.</p>}
          {shopChoices.map(group => {
            const code = vouchers[group.key] || ''
            const usingPlatform = platformShares.some(share => share.shop_id === group.shopId && share.fulfillment === group.method)
            const checked = appliedShopQuotes.some(choice => choice.key === group.key)
            const label = `${group.shop} · ${methods[group.method]}`
            if (usingPlatform) return <p key={group.key}>{label}<br/>Nhóm đang dùng voucher toàn sàn.</p>
            const hasOtherShopChoice = shopChoices.some(peer =>
              peer.key !== group.key && peer.shopId === group.shopId && vouchers[peer.key]?.trim())
            return <fieldset key={group.key} disabled={!cartReady || anyCheckout || hasOtherShopChoice}>
              <label className="mixedChoice">{label}
                <input value={code} maxLength={VOUCHER_LENGTH} autoComplete="off"
                  onChange={event => onVoucher(group.key,event.target.value)}/>
              </label>
              {hasOtherShopChoice ? <p>Shop đã có mã ở nhóm giao khác.</p> :
                code && <p>{checked ? 'Mã đã được kiểm tra theo báo giá.' : 'Lấy báo giá của nhóm để xác nhận mã.'}</p>}
            </fieldset>
          })}
        </section>
      </CheckoutVoucherPicker> : <>{platformPicker}{shippingPicker}</>}
      <aside className="mixedTotals" aria-label="Tổng checkout theo phương thức">
        <dl><div><dt>Thanh toán trước</dt><dd>{format(totals.prepaid)}</dd></div>
          <div><dt>Thanh toán khi nhận hàng</dt><dd>{format(totals.cod)}</dd></div>
          <div><dt>Tổng các nhóm đã có số tiền</dt><dd>{format(totals.prepaid == null ? null : totals.prepaid + totals.cod)}</dd></div></dl>
        <p role="status">{totals.counted}/{groups.length} nhóm có số tiền xác nhận · {committedCount}/{groups.length} nhóm đã tạo đơn</p>
        {committedCount < groups.length && <p>Các nhóm chưa tạo đơn vẫn cần xử lý riêng.</p>}
      </aside>
      {groups.map(group => {
        const scope = scopeOf(group)
        const entry = summary[group.key] || {}
        const shared = plan.reservation?.groups.find(item => item.shop_id === group.shopId && item.fulfillment === group.method)
        const voucherPlanId = shared && !shared.cancelled ? plan.reservation.plan_id : undefined
        const shippingCandidate = activeShippingHold
          ? shippingHold.groups?.find(share => share.shop_id === group.shopId && share.fulfillment === group.method)
          : null
        const shippingShare = shippingCandidate && holdGroupAllowed(shippingCandidate)
          ? shippingCandidate
          : null
        const shippingHoldId = shippingShare ? shippingHold.hold_id : undefined
        const voucher = voucherPlanId ? '' : (vouchers[group.key] || '')
        const code = voucher.trim().toUpperCase()
        const conflict = Boolean(code && Object.entries(vouchers).some(([key, value]) =>
          key !== group.key && value.trim().toUpperCase() === code))
        const quote = entry.quote?.expiresAt > now ? entry.quote : null
        return <GroupCard key={group.key} group={group} Panel={group.method === 'EXTERNAL' ? External : Internal}
          scope={scope} summary={orders[group.key]} quote={quote} report={report}
          pending={entry.pending ?? Boolean(readCheckoutAttempt(accountId, scope))} failure={entry.failure}
          voucher={voucher} voucherConflict={conflict} onVoucher={onVoucher} cartReady={cartReady}
          voucherPlanId={voucherPlanId} voucherBlocked={Boolean(plan.voucherRequestId || plan.shippingRequestId)}
          sharedDiscount={shared?.discount_vnd} shippingHoldId={shippingHoldId}
          shippingPaymentMethod={shippingShare?.payment_method} voucherPicker={shippingVoucherEnabled}/>
      })}
    </>}
  </main>
}

export default function MixedCheckout({ Internal, External }) {
  const { user, storefrontMode, storefrontModeStatus } = useStore()
  const [params] = useSearchParams()
  const { ids, error } = checkoutSelection(params)
  const sorted = ids?.sort((a,b) => a-b)
  const ready = user?.role === 'CUSTOMER' && mixedCheckoutAvailable(COMMERCIAL_LIVE, storefrontMode, storefrontModeStatus)
  if (!ready || error || !sorted?.length) return <main className="page">
    <h1>Thanh toán theo nhóm giao hàng</h1><p>Chưa thể mở các nhóm đã chọn.</p><Link to="/cart">Về giỏ hàng</Link>
  </main>
  return <MixedPlan key={`${user.id}-${sorted.join('-')}`} ids={sorted} accountId={user.id} Internal={Internal} External={External}
    shippingVoucherEnabled={storefrontMode?.shipping_voucher_checkout_enabled === true}
    localShippingVoucherEnabled={storefrontMode?.local_shipping_voucher_checkout_enabled === true}
    localShippingPayosVouchersEnabled={storefrontMode?.local_shipping_payos_vouchers_enabled === true}/>
}
