export const PUBLIC_REGISTRATION_TERMS_VERSION = 'public-registration-2026-11-v1'

export function commercialTermsVersion(env) {
  return env.VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS === 'true'
    ? PUBLIC_REGISTRATION_TERMS_VERSION : 'owner-pilot-2026-11-v1'
}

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
    (commercialTermsVersion(env) !== PUBLIC_REGISTRATION_TERMS_VERSION ||
      env.VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS_APPROVED === 'true') &&
    Boolean(operator && address && validSupport && Object.values(periods).every(Boolean))

  return { operator, address, support, validSupport, periods, approved }
}

export function canShowPublicEmailSignup(options, env) {
  return options?.email_public === true && options.commercial_email_public === true &&
    options.terms_version === PUBLIC_REGISTRATION_TERMS_VERSION &&
    commercialTermsVersion(env) === options.terms_version && commercialTermsPublication(env).approved
}

function retentionMonths(value) {
  if (!/^[1-9]\d*$/.test(value?.trim() || '')) return null
  const months = Number(value)
  return Number.isSafeInteger(months) ? months : null
}
