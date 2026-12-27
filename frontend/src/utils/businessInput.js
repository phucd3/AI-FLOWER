import { CART_INTEGER_MAX } from './cartCheckout.js'

// Python str.isprintable accepts ASCII space but excludes other Unicode separators.
export function hasHiddenCatalogText(text) {
  return /[^\p{L}\p{M}\p{N}\p{P}\p{S} ]/u.test(text ?? '')
}

export function businessNumber(value, { minimum = 0, maximum, fractionDigits = 0, wholeDigits = 15 }) {
  if (!['string', 'number'].includes(typeof value) || !Number.isFinite(minimum) || !Number.isFinite(maximum)) return null
  if (!Number.isInteger(fractionDigits) || fractionDigits < 0 || fractionDigits > 2) return null
  const text = String(value)
  const match = /^([0-9]+)(?:\.([0-9]{1,2}))?$/.exec(text)
  if (!match || match[0] !== text || match[1].length > wholeDigits || (match[2]?.length ?? 0) > fractionDigits) return null
  const scale = 10 ** fractionDigits
  const units = Number(match[1]) * scale + Number((match[2] ?? '').padEnd(fractionDigits, '0'))
  const number = units / scale
  if (!Number.isSafeInteger(units) || number < minimum || number > maximum) return null
  return { number, units, text }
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

export function validCatalogPrice(value, previous, minimum) {
  const parsed = businessNumber(value, { minimum, maximum: 9999999999.99, fractionDigits: 2, wholeDigits: 10 })
  return parsed !== null && (parsed.number === Number(previous) || !parsed.text.includes('.'))
}

export function validInventory(value, minimum = 0) {
  return businessNumber(value, { minimum, maximum: CART_INTEGER_MAX }) !== null
}
