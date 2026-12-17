export const CART_INTEGER_MAX = 2147483647
export const VOUCHER_LENGTH = 40
export const DELIVERY_NOTE_LENGTH = 2000
const attemptStorageKey = 'ai_flower_checkout_attempt'

export function checkoutSelection(params) {
  const values = params.getAll('items')
  if (!values.length) return { ids: null, error: false }
  const ids = values[0].split(',')
  if (values.length !== 1 || ids.some(id => !/^[0-9]{1,10}$/.test(id) || Number(id) < 1 || Number(id) > CART_INTEGER_MAX)) {
    return { ids: [], error: true }
  }
  return { ids: [...new Set(ids.map(Number))], error: false }
}

export function cartSelectionSignature(items) {
  return JSON.stringify(items.map(item => item.selectedVariant?.shipping_method&&item.selectedVariant.shipping_method!=='INTERNAL'
    ?[item.cartId,item.quantity,item.lineTotal,item.selectedVariant.shipping_method]:[item.cartId,item.quantity,item.lineTotal]).sort((a,b)=>a[0]-b[0]))
}

export function cartLineStatus(item) {
  const reasons = {
    SHOP_INACTIVE: 'Cửa hàng ngừng nhận đơn',
    PRODUCT_UNAVAILABLE: 'Sản phẩm đã ngừng bán',
    VARIANT_UNAVAILABLE: 'Mẫu đã ngừng bán',
    OPTION_UNAVAILABLE: 'Tùy chọn đã ngừng bán',
    QUOTE_PRICE_CHANGED: 'Giá phụ kiện đã thay đổi. Hãy yêu cầu shop báo giá lại.',
  }
  if (item.commerceIssue) return { label: reasons[item.commerceIssue] || 'Tạm chưa thể đặt', canCheckout: false, canIncrease: false }
  const variant = item.selectedVariant
  if (['IN_STOCK','SAME_DAY'].includes(variant.availability_type)) {
    if (!Number.isInteger(variant.stock_quantity)) return { label: 'Chưa xác nhận tồn kho', canCheckout: false, canIncrease: false }
    const stock = variant.stock_quantity
    const label = stock <= 0 ? 'Hết hàng' : stock < item.quantity ? 'Chỉ còn ' + stock : (variant.availability_type==='SAME_DAY'?'Hoa trong ngày · Còn ':'Có sẵn · Còn ') + stock
    return { label, canCheckout: stock >= item.quantity, canIncrease: stock > item.quantity && item.quantity < CART_INTEGER_MAX }
  }
  const label = { PRE_ORDER: 'Đặt trước', MADE_TO_ORDER: 'Làm theo yêu cầu' }[variant.availability_type]
  return { label: label || 'Chưa xác nhận cách đặt', canCheckout: Boolean(label), canIncrease: Boolean(label) && item.quantity < CART_INTEGER_MAX }
}

const accountAttemptKey = (id, scope) => attemptStorageKey + '_' + id + (scope ? '_' + scope : '')

export function readCheckoutAttempt(accountId, scope) {
  if (!accountId) return null
  try {
    const accountKey = accountAttemptKey(accountId, scope)
    const legacy = scope ? null : sessionStorage.getItem(attemptStorageKey)
    const value = JSON.parse(sessionStorage.getItem(accountKey) || legacy || 'null')
    if (!value?.key || (value.accountId && value.accountId !== accountId)) return null
    if (!sessionStorage.getItem(accountKey)) saveCheckoutAttempt({ ...value, accountId }, accountId, scope)
    return value
  } catch { return null }
}

export function saveCheckoutAttempt(value, accountId, scope) {
  if (!accountId) return
  try {
    const key = accountAttemptKey(accountId, scope)
    if (value) sessionStorage.setItem(key, JSON.stringify(value))
    else sessionStorage.removeItem(key)
    if (!scope) {
      const legacy = JSON.parse(sessionStorage.getItem(attemptStorageKey) || 'null')
      if (legacy && (!legacy.accountId || legacy.accountId === accountId)) sessionStorage.removeItem(attemptStorageKey)
    }
  } catch { /* Browsers with session storage disabled can only recover in the current page. */ }
}

export async function checkoutFingerprint(body) {
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(body)))
  return Array.from(new Uint8Array(bytes), value => value.toString(16).padStart(2, '0')).join('')
}
