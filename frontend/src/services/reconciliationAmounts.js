// Presentation/validation only. Backend remains authoritative for every amount.
const currency = new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND', maximumFractionDigits: 2 })
function decimal(value) {
  if (typeof value !== 'number' && typeof value !== 'string') return null
  if (typeof value === 'string' && !/^[+-]?\d+(?:\.\d+)?$/.test(value)) return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}
export function reconciliationMoney(value) {
  return decimal(value) === null ? 'Chưa xác định' : currency.format(value)
}
function amount(value) {
  const number = decimal(value)
  // Avoid making a monetary decision from an imprecise cents projection.
  return number !== null && Math.abs(number) <= Number.MAX_SAFE_INTEGER / 100 ? number : null
}
function sum(first, second) {
  const a = amount(first), b = amount(second)
  if (a === null || b === null) return null
  const total = Math.round((a + b) * 100) / 100
  return Number.isFinite(total) && Math.abs(total) <= Number.MAX_SAFE_INTEGER / 100 ? total : null
}
export function reconciliationAmounts(row) {
  const data = row.details || {}
  const total = row.kind === 'REFUND' ? sum(data.goods, data.freight) : amount(data.amount ?? data.actual)
  const fundingTotal = row.funding_return ? sum(row.funding_return.seller_vnd, row.funding_return.platform_vnd) : null
  return { amount: total, fundingTotal, complete: total !== null && (!row.funding_return || fundingTotal !== null) }
}
