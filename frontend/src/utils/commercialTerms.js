export function commercialTermsPublication(env) {
  const operator = env.VITE_COMMERCIAL_OPERATOR_NAME?.trim().replace(/\b(?:ai[ -]flower|flowerai)\b/gi, 'AI FLOWER') || ''
  const address = env.VITE_COMMERCIAL_OPERATOR_ADDRESS?.trim() || ''
  const support = env.VITE_COMMERCIAL_SUPPORT_EMAIL?.trim() || ''
  const validSupport = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(support)
  const periods = {
    orders: retentionMonths(env.VITE_COMMERCIAL_ORDERS_RETENTION_MONTHS),
    evidence: retentionMonths(env.VITE_COMMERCIAL_DELIVERY_EVIDENCE_RETENTION_MONTHS),
    payments: retentionMonths(env.VITE_COMMERCIAL_PAYMENTS_RETENTION_MONTHS),
  }
  const approved = env.VITE_COMMERCIAL_TERMS_APPROVED === 'true' &&
    Boolean(operator && address && validSupport && Object.values(periods).every(Boolean))

  return { operator, address, support, validSupport, periods, approved }
}

function retentionMonths(value) {
  if (!/^[1-9]\d*$/.test(value?.trim() || '')) return null
  const months = Number(value)
  return Number.isSafeInteger(months) ? months : null
}
