import { hasHiddenCatalogText } from './businessInput.js'
import { parseApiTimestamp } from './vietnamTime.js'

export const voucherLabels = {
  code: 'Mã voucher', name: 'Tên voucher', discount_type: 'Cách giảm giá', discount_value: 'Mức giảm',
  max_discount: 'Giảm tối đa (đ)', min_subtotal: 'Tiền hàng tối thiểu (đ)', usage_limit: 'Tổng lượt dùng',
  per_customer_limit: 'Lượt dùng mỗi khách', starts_at: 'Bắt đầu (giờ Việt Nam)', ends_at: 'Kết thúc (giờ Việt Nam)',
  shop_id: 'Cửa hàng', funded_by: 'Nguồn tài trợ', budget_vnd: 'Ngân sách (đ)', product_ids: 'Sản phẩm áp dụng',
  variant_ids: 'SKU áp dụng', is_active: 'Cho phép áp dụng khi đủ điều kiện', target_segment: 'Phân khúc khách hàng',
}

export const fundingLabels = { SELLER: 'Nhà bán', PLATFORM: 'Sàn', CO_FUNDED: 'Đồng tài trợ' }

export function newVoucher(role, shop) {
  return {
    code: '', name: '', discount_type: 'PERCENTAGE', discount_value: '', max_discount: '',
    min_subtotal: '', usage_limit: '', per_customer_limit: '1', starts_at: '', ends_at: '', is_active: true,
    scope: role === 'SELLER' ? 'SHOP' : 'PLATFORM', shop_id: shop ? String(shop.id) : '',
    selection: 'ALL', funded_by: '', budget_vnd: '', allow_partial_discount: false, product_ids: [], variant_ids: [],
  }
}

// The input is a wall time in Vietnam, regardless of the browser's timezone.
export function vietnamWallTime(value) {
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value) || value.startsWith('0000')) return null
  const date = new Date(value + ':00+07:00')
  if (!Number.isFinite(date.getTime())) return null
  const roundtrip = new Date(date.getTime() + 7 * 3600_000).toISOString().slice(0, 16)
  return roundtrip === value ? value + ':00+07:00' : null
}

export function voucherPayload(draft, { role, shops, products, variants, academic = false }) {
  const errors = {}
  const body = { is_active: draft.is_active, scope: draft.scope }
  for (const [key, min, max] of [['code', 3, 40], ['name', 1, 160]]) {
    const raw = draft[key]
    const value = key === 'code' ? raw.trim().toUpperCase() : raw.trim()
    if ([...value].length < min || [...value].length > max || hasHiddenCatalogText(raw)) {
      errors[key] = 'Nhập từ ' + min + ' đến ' + max + ' ký tự in được.'
    }
    body[key] = value
  }
  body.discount_type = draft.discount_type
  if (!['FIXED', 'PERCENTAGE'].includes(draft.discount_type)) errors.discount_type = 'Chọn cách giảm giá.'
  for (const [key, required, min, max] of [
    ['discount_value', true, 0.01, draft.discount_type === 'PERCENTAGE' ? 100 : 9999999999.99],
    ['max_discount', false, 0.01, 9999999999.99],
    ['min_subtotal', false, 0, 9999999999.99],
  ]) {
    const raw = draft[key].trim()
    if (!raw && !required) continue
    const wholeVnd = academic && (key !== 'discount_value' || draft.discount_type === 'FIXED')
    if (wholeVnd && !/^[0-9]{1,10}$/.test(raw)) {
      errors[key] = 'Nhập số tiền nguyên VND.'
    } else if (!/^[0-9]{1,10}(?:\.[0-9]{1,2})?$/.test(raw) || Number(raw) < min || Number(raw) > max) {
      errors[key] = 'Nhập số từ ' + min.toLocaleString('vi-VN') + ' đến ' + max.toLocaleString('vi-VN') + '. Dùng dấu chấm cho phần lẻ, tối đa 2 chữ số.'
    }
    body[key] = raw
  }
  function positiveInteger(key, maximum, required) {
    const raw = draft[key].trim()
    if (!raw && !required) return
    const value = Number(raw)
    if (!/^[0-9]+$/.test(raw) || value < 1 || value > maximum) {
      errors[key] = 'Nhập số nguyên từ 1 đến ' + maximum.toLocaleString('vi-VN') + '.'
    }
    body[key] = value
  }
  positiveInteger('usage_limit', 2147483647, false)
  positiveInteger('per_customer_limit', 2147483647, true)
  if (body.usage_limit && body.per_customer_limit > body.usage_limit) {
    errors.per_customer_limit = 'Lượt dùng mỗi khách không được vượt tổng lượt dùng.'
  }
  for (const key of ['starts_at', 'ends_at']) {
    if (!draft[key]) continue
    const value = vietnamWallTime(draft[key])
    if (!value) errors[key] = 'Nhập ngày và giờ hợp lệ.'
    else body[key] = value
  }
  if (body.starts_at && body.ends_at && body.starts_at >= body.ends_at) {
    errors.ends_at = 'Thời điểm kết thúc phải sau thời điểm bắt đầu.'
  }

  if (draft.scope === 'SHOP') {
    const id = Number(draft.shop_id)
    if (!shops.some(shop => shop.id === id)) errors.shop_id = 'Chọn cửa hàng thuộc phạm vi của bạn.'
    else body.shop_id = id
  } else if (role !== 'ADMIN' || draft.scope !== 'PLATFORM') {
    errors.shop_id = 'Cần chọn phạm vi cửa hàng thuộc quyền.'
  }
  if (draft.selection === 'SELECTED') {
    if (!draft.product_ids.length && !draft.variant_ids.length) {
      errors.product_ids = 'Chọn ít nhất một sản phẩm hoặc SKU.'
    }
    for (const [key, entries] of [['product_ids', products], ['variant_ids', variants]]) {
      const ids = draft[key]
      if (ids.length > 100 || new Set(ids).size !== ids.length || ids.some(id => {
        const entry = entries.get(id)
        return !entry || (draft.scope === 'SHOP' && entry.shop_id !== body.shop_id)
      })) errors[key] = 'Chọn tối đa 100 mục khác nhau trong phạm vi đã chọn.'
      if (ids.length) body[key] = ids
    }
  }

  if (draft.funded_by || draft.selection === 'SELECTED') {
    const allowed = role === 'SELLER' ? ['SELLER'] : Object.keys(fundingLabels)
    if (!allowed.includes(draft.funded_by) || (draft.scope !== 'SHOP' && draft.funded_by !== 'PLATFORM')) {
      errors.funded_by = 'Chọn nguồn tài trợ phù hợp với cửa hàng và quyền hiện có.'
    }
    body.funded_by = draft.funded_by
    if (draft.allow_partial_discount === true) body.allow_partial_discount = true
    positiveInteger('budget_vnd', 999999999999, true)
  }
  return { body, errors }
}

export function voucherError(error) {
  if (error.status === 409 && error.message === 'Mã voucher đã tồn tại') {
    return { code: 'Mã voucher đã tồn tại.' }
  }
  if (error.status === 422 && error.message === 'Sản phẩm hoặc SKU chưa thuộc cửa hàng của voucher') {
    return { product_ids: 'Kiểm tra lại sản phẩm và SKU thuộc phạm vi cửa hàng.' }
  }
  if ((error.status === 403 && error.message === 'Shop không thuộc seller')
    || (error.status === 404 && error.message === 'Không tìm thấy cửa hàng của voucher')) {
    return { shop_id: 'Cửa hàng không còn trong phạm vi được phép.' }
  }
  if (error.status === 403 && error.message === 'Cần quyền Admin để đề xuất ngân sách của sàn') {
    return { funded_by: 'Tài khoản nhà bán chỉ được dùng ngân sách nhà bán.' }
  }
  if (error.status === 401) return { form: 'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.' }
  if (error.status === 403) return { form: 'Chức năng tạo voucher chưa được phép trong phiên hoặc môi trường này.' }
  if (error.status === 429) return { form: error.retryAfterSeconds
    ? 'Quá nhiều yêu cầu. Thử lại sau ' + error.retryAfterSeconds + ' giây.'
    : 'Quá nhiều yêu cầu. Vui lòng đợi rồi thao tác lại.' }
  const fields = {}
  for (const item of error.validationIssues ?? []) {
    const field = item?.loc?.[1]
    if (Object.hasOwn(voucherLabels, field)) fields[field] = voucherLabels[field] + ' không hợp lệ. Hãy kiểm tra lại.'
  }
  if (Object.keys(fields).length) return fields
  return { form: error.status === 422
    ? 'Hãy kiểm tra thời hạn, phạm vi và điều kiện voucher.'
    : 'Chưa xác nhận được kết quả tạo voucher. Làm mới danh sách trước khi gửi lại.' }
}

export function voucherStatus(voucher, now = Date.now()) {
  if (!voucher.is_active) return 'Chưa hiệu lực'
  const start = parseApiTimestamp(voucher.starts_at)
  const end = parseApiTimestamp(voucher.ends_at)
  if (end && end.getTime() <= now) return 'Đã hết hạn'
  if (start && start.getTime() > now) return 'Chưa bắt đầu'
  if (voucher.usage_limit != null && voucher.used_count >= voucher.usage_limit) return 'Đã hết lượt'
  return 'Đang hiệu lực'
}
