export const mixedCheckoutAvailable = (commercial, mode, status) => commercial && status === 'ready'
  && mode?.mixed_checkout_enabled === true && mode.demo_read_only === false
  && mode.operations?.operational_guard !== true

export function groupCheckoutLines(lines, choices = {}, sellers = {}) {
  const groups = new Map()
  for (const line of lines) {
    if (!Number.isSafeInteger(line.shopId) || line.shopId <= 0) return []
    const available = line.selectedVariant?.shipping_method
    const method = available === 'BOTH' ? (choices[line.cartId] || 'INTERNAL') : (available || 'INTERNAL')
    if (!['INTERNAL', 'EXTERNAL'].includes(method)) return []
    const key = `${line.shopId}-${method.toLowerCase()}`
    if (!groups.has(key)) {
      groups.set(key, { key, shopId: line.shopId, shop: line.shop, seller: sellers[line.shopId] || line.shop,
        method, ids: [] })
    }
    groups.get(key).ids.push(line.cartId)
  }
  return [...groups.values()].sort((a, b) => a.shopId - b.shopId || a.method.localeCompare(b.method))
    .map(group => ({ ...group, ids: group.ids.sort((a, b) => a - b) }))
}

export function mixedMoney(value) {
  if (typeof value !== 'number' && !(typeof value === 'string' && /^\d+(?:\.0+)?$/u.test(value))) return null
  const n = Number(value)
  return Number.isSafeInteger(n) && n >= 0 ? n : null
}

export function mixedTotals(groups, summaries, now) {
  let prepaid = 0, cod = 0, counted = 0
  for (const group of groups) {
    const row = summaries[group.key]
    const amount = mixedMoney(row?.amount)
    if (amount == null || !['PAYOS', 'WALLET', 'COD'].includes(row.method)
      || (!row.orderId && (!Number.isFinite(row.expiresAt) || row.expiresAt <= now))
      || ['CANCELLED', 'FAILED', 'REFUNDED', 'PARTIALLY_REFUNDED'].includes(row.orderStatus)
      || ['CANCELLED', 'FAILED', 'REFUNDED', 'PARTIALLY_REFUNDED', 'EXPIRED'].includes(row.paymentStatus)) continue
    if (row.method === 'COD') cod += amount
    else prepaid += amount
    counted++
  }
  const safe = [prepaid,cod,prepaid+cod].every(Number.isSafeInteger)
  return { prepaid: safe ? prepaid : null, cod: safe ? cod : null, counted }
}
