export function maskEmail(email) {
  const value = String(email || '').trim()
  if (!value) return ''
  const parts = /^([^@\s]+)@([^@\s]+)$/.exec(value)
  if (!parts) return '***'
  const [, local, domain] = parts
  const visible = local.length > 2 ? local.slice(0, 2) : local.slice(0, 1)
  return `${visible}${'*'.repeat(Math.max(2, local.length - visible.length))}@${domain}`
}

export function maskPhone(phone) {
  const value = String(phone || '').trim()
  if (!value) return ''
  const digits = value.replace(/\D/g, '')
  if (digits.length < 7) return '***'
  return `${digits.slice(0, 2)}${'*'.repeat(digits.length - 4)}${digits.slice(-2)}`
}
