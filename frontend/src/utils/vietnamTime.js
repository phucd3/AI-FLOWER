const zone = 'Asia/Ho_Chi_Minh'

export function parseApiTimestamp(value) {
  if (!value) return null
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value
  const input = String(value)
  if (!/^\d{4}-\d{2}-\d{2}[T ]/.test(input)) return null
  const parsed = new Date(/[zZ]$|[+-]\d{2}:?\d{2}$/.test(input) ? input : input.replace(' ', 'T') + 'Z')
  return Number.isNaN(parsed.getTime()) ? null : parsed
}

export function vietnamDateTime(value, options) {
  const timestamp = parseApiTimestamp(value)
  return timestamp?.toLocaleString('vi-VN', { ...options, timeZone: zone }) ?? '—'
}
