export function maskEmail(email) {
  const value = String(email || '').trim()
  const at = value.indexOf('@')
  if (at <= 0) return value ? '***' : ''
  const local = value.slice(0, at)
  const domain = value.slice(at + 1)
  const visible = local.length > 2 ? local.slice(0, 2) : local.slice(0, 1)
  return `${visible}${'*'.repeat(Math.max(2, local.length - visible.length))}@${domain}`
}

export function maskPhone(phone) {
  const value = String(phone || '').trim()
  if (!value) return ''
  const digits = value.replace(/\D/g, '')
  if (digits.length < 4) return '***'
  const suffix = digits.slice(-3)
  return `${'*'.repeat(Math.max(3, digits.length - 3))}${suffix}`
}
