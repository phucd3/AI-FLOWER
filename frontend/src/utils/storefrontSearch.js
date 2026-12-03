export function normVi(text) {
  return String(text || '')
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/đ/g, 'd')
    .replace(/\s+/g, ' ')
    .trim()
}

export function parseSearchQuery(raw) {
  let text = normVi(raw)
  let queryMax = null
  let invalidBudget = false
  text = text.replace(/(?:\b(?:duoi|toi da|khong qua)\s+|<=\s*)(\S+)(?:\s+(k|nghin|ngan|trieu|tr|vnd|d)\b)?/g,
    (match, amount, separatedUnit) => {
      const parts = amount.match(/^(\d+(?:[.,]\d+)*)(k|nghin|ngan|trieu|tr|vnd|d)?$/)
      if (!parts || (parts[2] && separatedUnit)) {
        // "Dưới" can also be part of an ordinary phrase, e.g. "dưới ánh nắng".
        if (match.startsWith('<=') || /^[+\-\d]/.test(amount) || /^(?:infinity|nan)$/i.test(amount)) invalidBudget = true
        return match
      }
      const rawNumber = parts[1]
      const unit = parts[2] || separatedUnit
      const grouped = /^\d{1,3}(?:[.,]\d{3})+$/.test(rawNumber)
      let value = grouped ? Number(rawNumber.replace(/[.,]/g, '')) : Number(rawNumber.replace(',', '.'))
      if (['k', 'nghin', 'ngan'].includes(unit) || (!unit && value < 10000 && !grouped)) value *= 1000
      if (['trieu', 'tr'].includes(unit)) value *= 1000000
      if (Number.isSafeInteger(Math.floor(value))) queryMax = Math.min(queryMax ?? Infinity, Math.floor(value))
      else invalidBudget = true
      return ' '
    })
  const tokens = text.split(' ').filter(t => t && !['hoa', 'bo', 'tang', 'mua', 'tim', 'cho', 'mau'].includes(t))
  return { queryMax, tokens, invalidBudget }
}

export function searchQuery(raw) {
  return String(raw ?? '').trim().replace(/\s+/g, ' ').slice(0, 200)
}

export function catalogPageNumber(raw) {
  return /^\d{1,4}$/.test(raw || '') && Number(raw) > 0 && Number(raw) <= 5000 ? Number(raw) : 1
}

export function maxVnd(raw) {
  const value = String(raw ?? '').trim()
  return /^\d{1,15}$/.test(value) ? Number(value) : null
}
