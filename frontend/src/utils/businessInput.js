import { CART_INTEGER_MAX } from './cartCheckout.js'

// Python str.isprintable accepts ASCII space but excludes other Unicode separators.
export function hasHiddenCatalogText(text) {
  return /[^\p{L}\p{M}\p{N}\p{P}\p{S} ]/u.test(text ?? '')
}

export function deliveryInputError({ address, city, district, note }) {
  if (typeof address !== 'string' || [...address.trim()].length < 5 || [...address].length > 255)
    return 'Địa chỉ cần từ 5 đến 255 ký tự. Hãy ghi rõ số nhà và tên đường.'
  if ([address, city, district].some(part => /\p{C}/u.test(part ?? '')))
    return 'Địa chỉ không được chứa ký tự điều khiển hoặc ký tự ẩn.'
  if ([city, district].some(part => [...(part ?? '')].length > 100))
    return 'Tên tỉnh, thành phố và quận, huyện tối đa 100 ký tự mỗi trường.'
  if (/\0/.test(note ?? '') || [...(note ?? '')].length > 2000)
    return 'Ghi chú giao hàng tối đa 2.000 ký tự và không chứa ký tự NUL.'
  return ''
}

export function validCatalogPrice(value, previous, minimum, commercial) {
  return /^[0-9]+(?:\.[0-9]{1,2})?$/.test(String(value))
    && Number(value) >= minimum && Number(value) <= 9999999999.99
    && (!commercial || Number(value) === Number(previous) || Number.isInteger(Number(value)))
}

export function validInventory(value, minimum = 0) {
  return /^[0-9]+$/.test(String(value)) && Number(value) >= minimum && Number(value) <= CART_INTEGER_MAX
}
