import { useId, useRef, useState } from 'react'
import { useStore } from '../context/StoreContext'
import { api } from '../services/api'
import { voucherError } from '../utils/voucherForm'
import { businessNumber } from '../utils/businessInput'
import { voucherWallTime } from '../utils/vietnamTime'

const amounts = [
  ['minimum', 'Tiền hàng tối thiểu (VND)', false],
  ['maximum', 'Giảm tối đa (VND)', false],
  ['budget', 'Ngân sách (VND)', true],
  ['limit', 'Tổng lượt dùng', true],
  ['customerLimit', 'Lượt mỗi khách', true],
]
const currency = new Intl.NumberFormat('vi-VN')

function number(form, name, min, max, fallback, fractionDigits = 0) {
  const value = form.get(name)
  if (!value && fallback !== undefined) return fallback
  const parsed = businessNumber(value, { minimum: min, maximum: max, fractionDigits })
  if (!parsed) {
    const label = amounts.find(([key]) => key === name)?.[1] ?? (name === 'discount' ? 'Mức giảm' : 'Shop áp dụng')
    throw new Error(label + ' cần từ ' + currency.format(min) + ' đến ' + currency.format(max)
      + (fractionDigits ? '. Dùng dấu chấm, tối đa 2 chữ số phần lẻ.' : '. Chỉ nhập chữ số.'))
  }
  return parsed.units
}

function Amount({ name, label, required, decimal = false }) {
  return <label>{label}<input name={name} type="text" inputMode={decimal ? 'decimal' : 'numeric'}
    required={required}/></label>
}

export default function ShippingVoucherIssue({ role, shops }) {
  const { storefrontMode, storefrontModeStatus } = useStore()
  const localEnabled = storefrontModeStatus === 'ready' && storefrontMode?.local_shipping_voucher_checkout_enabled === true
  const prepaidEnabled = localEnabled && storefrontMode?.local_shipping_payos_vouchers_enabled === true
  const fulfillmentLabel = useId()
  const [mode, setMode] = useState('fixed')
  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState('')
  const [error, setError] = useState('')
  const [budget, setBudget] = useState(null)
  const pending = useRef(false)
  const composing = useRef(false)
  const isAdmin = role === 'ADMIN'
  const submit = async event => {
    event.preventDefault()
    if (pending.current || composing.current) return
    const element = event.currentTarget
    const form = new FormData(element)
    setError('')
    setFeedback('')
    try {
      const start = voucherWallTime(form.get('start'))
      const end = voucherWallTime(form.get('end'))
      if (!start || !end) throw new Error('Nhập ngày, giờ Việt Nam theo dd/MM/yyyy HH:mm, từ năm 2000 đến 2100.')
      if (start >= end || Date.parse(end) <= Date.now()) throw new Error('Thời điểm kết thúc phải sau thời điểm bắt đầu và còn hiệu lực.')
      const usage = number(form, 'limit', 1, 2147483647)
      const provinces = form.get('regions').trim().split(/[\s,]+/).filter(Boolean)
      if (provinces.length > 34 || provinces.some(code => !/^\d{2}$/.test(code)) || new Set(provinces).size !== provinces.length)
        throw new Error('Nhập danh sách mã tỉnh hoặc thành phố gồm hai chữ số, mỗi mã chỉ xuất hiện một lần.')
      const code = form.get('code').trim().toUpperCase()
      if (!/^[A-Z0-9][A-Z0-9_-]{2,39}$/.test(code)) throw new Error('Mã voucher cần từ 3 đến 40 ký tự hợp lệ.')
      const selectedFulfillment = form.get('fulfillment')
      const prepaid = prepaidEnabled && selectedFulfillment === 'INTERNAL_PAYOS'
      const payload = {
        code,
        funding_source: isAdmin ? 'PLATFORM_FUNDED' : 'SELLER_FUNDED',
        fulfillment: [prepaid || (localEnabled && selectedFulfillment === 'INTERNAL') ? 'INTERNAL' : 'EXTERNAL'],
        ...(prepaid ? { payment_method: 'PAYOS' } : {}),
        shop_id: number(form, 'shop', 1, 2147483647, isAdmin ? null : undefined),
        destination_codes: provinces,
        starts_at: start,
        ends_at: end,
        min_subtotal_vnd: number(form, 'minimum', 0, 9999999999, 0),
        max_discount_vnd: number(form, 'maximum', 1, 9999999999, null),
        fixed_vnd: mode === 'fixed' ? number(form, 'discount', 1, 9999999999) : null,
        percentage_bps: mode === 'percent' ? number(form, 'discount', 0.01, 100, undefined, 2) : null,
        usage_limit: usage,
        per_customer_limit: number(form, 'customerLimit', 1, usage),
        budget_vnd: number(form, 'budget', 1, 999999999999),
      }
      pending.current = true
      setBusy(true)
      const row = await api.issueShippingVoucher(role, payload)
      setFeedback('Đã phát hành voucher cước ' + row.code + '.')
    } catch (failure) {
      setError(failure.status ? voucherError(failure).form || failure.message : failure.message)
    } finally { pending.current = false; setBusy(false) }
  }
  const lookup = async event => {
    event.preventDefault()
    if (pending.current) return
    pending.current = true
    setBusy(true); setBudget(null); setError('')
    try { setBudget(await api.shippingVoucherBudget(new FormData(event.currentTarget).get('lookup').trim().toUpperCase())) }
    catch (failure) { setError(failure.status === 404 ? 'Không tìm thấy mã voucher cước.' : failure.message) }
    finally { pending.current = false; setBusy(false) }
  }
  return <details className="voucherEntry">
    <summary>Voucher vận chuyển</summary>
    <form onSubmit={submit} noValidate onCompositionStart={() => { composing.current = true }}
      onCompositionEnd={() => { composing.current = false }}>
      <p>{isAdmin ? 'AI FLOWER tài trợ' : 'Shop tài trợ'}{!localEnabled && ' · Giao toàn quốc qua hãng'}</p>
      <fieldset className="voucherFields" disabled={busy}>
        {localEnabled && <label><span id={fulfillmentLabel}>Phương thức giao</span>
          <select name="fulfillment" aria-labelledby={fulfillmentLabel} defaultValue="EXTERNAL">
          <option value="EXTERNAL">Giao qua hãng</option>
          <option value="INTERNAL">Giao nội thành (COD)</option>
          {prepaidEnabled && <option value="INTERNAL_PAYOS">Giao nội thành (payOS)</option>}
        </select></label>}
        <label>Mã voucher<input name="code" type="text" maxLength={40} required autoCapitalize="characters" /></label>
        <label>Shop áp dụng<select name="shop" required={!isAdmin}>
          <option value="">{isAdmin ? 'Tất cả Shop' : 'Chọn Shop'}</option>
          {shops.map(shop => <option key={shop.id} value={shop.id}>{shop.name}</option>)}
        </select></label>
        <label>Mã tỉnh/thành áp dụng<input name="regions" placeholder="Để trống nếu áp dụng mọi tỉnh/thành" maxLength={101}/></label>
        <label>Bắt đầu (giờ Việt Nam)<input name="start" type="text" placeholder="dd/MM/yyyy HH:mm" autoComplete="off" required/></label>
        <label>Kết thúc (giờ Việt Nam)<input name="end" type="text" placeholder="dd/MM/yyyy HH:mm" autoComplete="off" required/></label>
        <label>Hình thức giảm<select value={mode} onChange={event => setMode(event.target.value)}>
          <option value="fixed">Số tiền</option><option value="percent">Phần trăm</option>
        </select></label>
        <Amount key={mode} name="discount" label={mode === 'fixed' ? 'Mức giảm (VND)' : 'Mức giảm (%)'}
          required decimal={mode === 'percent'}/>
        {amounts.map(([name, label, required]) => <Amount key={name} {...{name, label, required}}/>)}
        <div><button type="submit" className="primary">{busy ? 'Đang xử lý…' : 'Phát hành voucher cước'}</button></div>
      </fieldset>
    </form>
    {isAdmin && <form className="voucherFields" onSubmit={lookup}>
      <label>Tra ngân sách theo mã voucher<input name="lookup" required pattern="[A-Za-z0-9_\-]{3,40}"/></label>
      <div><button type="submit" className="secondary" disabled={busy}>Tra ngân sách</button></div>
    </form>}
    {budget && <dl>
      {[
        ['Ngân sách', budget.budget_vnd], ['Đang giữ', budget.reserved_vnd],
        ['Đã dùng', budget.used_vnd], ['Đã giải phóng', budget.released_vnd],
        ['Đơn chờ xác minh thanh toán', budget.awaiting_payment_vnd],
        ['Tài trợ đã xác minh, chờ quyết toán', budget.awaiting_settlement_vnd],
        ['Tài trợ đã quyết toán', budget.settled_vnd],
        ...(budget.local_net_funding_vnd == null ? [] : [
          ['Tài trợ sàn đã đảo', budget.local_platform_reversed_vnd],
          ['Tài trợ Shop đã đảo', budget.local_seller_reversed_vnd],
          ['Tài trợ sau đảo', budget.local_net_funding_vnd],
        ]),
      ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{currency.format(value)} đ</dd></div>)}
    </dl>}
    {feedback && <p role="status">{feedback}</p>}
    {error && <p role="alert">{error}</p>}
  </details>
}
