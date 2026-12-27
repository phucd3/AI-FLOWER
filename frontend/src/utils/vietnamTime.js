const zone = 'Asia/Ho_Chi_Minh'
const voucherStartYear = 2000
const voucherEndYear = 2100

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

// A voucher schedule is Vietnam wall time regardless of the device timezone.
export function voucherWallTime(value) {
  if (typeof value !== 'string') return null
  const displayed = /^([0-9]{2})\/([0-9]{2})\/([0-9]{4}) ([0-9]{2}:[0-9]{2})$/.exec(value)
  const iso = displayed ? displayed[3] + '-' + displayed[2] + '-' + displayed[1] + 'T' + displayed[4] : value
  if (iso.length !== 16 || !/^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}$/.test(iso)) return null
  const year = Number(iso.slice(0, 4))
  if (year < voucherStartYear || year > voucherEndYear) return null
  const result = iso + ':00+07:00'
  const timestamp = Date.parse(result)
  if (!Number.isFinite(timestamp)) return null
  return new Date(timestamp + 7 * 3600_000).toISOString().slice(0, 16) === iso ? result : null
}

export function voucherDateTime(value) {
  const timestamp = parseApiTimestamp(value)
  if (!timestamp) return '—'
  const results = new Intl.DateTimeFormat('vi-VN', {
    timeZone: zone, day: '2-digit', month: '2-digit', year: 'numeric',
    hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
  }).formatToParts(timestamp)
  const parts = Object.fromEntries(results.filter(part => part.type !== 'literal').map(part => [part.type, part.value]))
  return parts.day + '/' + parts.month + '/' + parts.year + ' ' + parts.hour + ':' + parts.minute
}
