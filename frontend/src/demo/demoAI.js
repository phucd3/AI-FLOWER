/**
 * AI-FLOWER DEMO — Simulated AI FLOWER Assistant (rule-based)
 * SIMULATED AI — NOT CONNECTED TO LIVE AI MODEL
 * Zero external API calls. Zero cost. Zero database writes.
 */

import { DEMO_CATALOG } from './demoData.js'

const normalize = s => String(s || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd')

function parseBudget(text) {
  const t = normalize(text)
  const patterns = [
    /(?:tam|khoang|budget|ngan sach|gia)\s*(?:la|tam|khoang)?\s*([0-9]+(?:[.,][0-9]+)?)\s*(k|nghin|ngan|trieu|tr)?\b/,
    /([0-9]+(?:[.,][0-9]+)?)\s*(k|nghin|ngan|trieu|tr)\b/,
    /([0-9]{5,9})(?:\s*d|\s*vnd)?\b/,
  ]
  let match = null
  for (const re of patterns) { match = t.match(re); if (match) break }
  if (!match) return null
  let value = Number(String(match[1]).replace(/,/g, '.'))
  const unit = match[2] || ''
  if (unit === 'k' || unit === 'nghin' || unit === 'ngan') value *= 1000
  if (unit === 'trieu' || unit === 'tr') value *= 1_000_000
  if (value < 10000 && !unit) value *= 1000
  if (!Number.isFinite(value) || value <= 0) return null
  const isMax = /(duoi|toi da|khong qua|tam|khoang)/.test(t)
  return { value, mode: isMax ? 'max' : 'target' }
}

function detectOccasion(text) {
  const t = normalize(text)
  if (/(valentine|tinh yeu|nguoi yeu|bo trai|ban gai|kỷ niem|ky niem|dieu em)/.test(t)) return 'love'
  if (/(sinh nhat|birthday)/.test(t)) return 'birthday'
  if (/(me|ba|gia dinh|bo|cha|nguoi than)/.test(t)) return 'family'
  if (/(khai truong|khai nghiep|cua hang|van phong|chuc mung|khai|grand open|mo cua)/.test(t)) return 'opening'
  if (/(cuoi|co dau|dam hoi|dinh hon)/.test(t)) return 'wedding'
  if (/(ban be|ban|be|chuc mung|tot nghiep)/.test(t)) return 'friend'
  if (/(tang le|vieng|thu phap|dam tang)/.test(t)) return 'condolence'
  return null
}

function detectRecipient(text) {
  const t = normalize(text)
  if (/(nguoi yeu|ban gai|bo trai)/.test(t)) return 'partner'
  if (/\bme\b/.test(t)) return 'mom'
  if (/\bba\b|\bbo\b|\bcha\b/.test(t)) return 'dad'
  if (/(ban be|ban than)/.test(t)) return 'friend'
  if (/(sếp|sep|sep|sep|sep boss)/.test(t)) return 'boss'
  if (/(co dau|anh re|dam cuoi)/.test(t)) return 'bride'
  return null
}

const OCCASION_CATEGORIES = {
  love: ['Tình yêu', 'Combo'],
  birthday: ['Sinh nhật', 'Combo', 'Cao cấp'],
  family: ['Sinh nhật', 'Tối giản', 'Combo'],
  opening: ['Khai trương'],
  wedding: ['Cưới', 'Cao cấp'],
  friend: ['Sinh nhật', 'Combo', 'Tối giản'],
  condolence: ['Tối giản'],
}

const OCCASION_LABELS = {
  love: 'tình yêu',
  birthday: 'sinh nhật',
  family: 'tặng người thân',
  opening: 'khai trương',
  wedding: 'cưới',
  friend: 'tặng bạn bè',
  condolence: 'chia buồn',
}

const RECIPIENT_LABELS = {
  partner: 'người yêu',
  mom: 'mẹ',
  dad: 'bố/cha',
  friend: 'bạn bè',
  boss: 'cấp trên',
  bride: 'cô dâu',
}

const RESPONSE_TEMPLATES = {
  greeting: () => `Xin chào! 🌸 Mình là AI FLOWER Assistant (Demo). Mình sẽ giúp bạn tìm bó hoa phù hợp dựa trên dịp, người nhận và ngân sách. Hãy cho mình biết:\n\n• Bạn muốn tặng hoa cho **ai**?\n• Dịp **gì** (sinh nhật, tình yêu, khai trương…)?\n• **Ngân sách** khoảng bao nhiêu?\n\n*(Lưu ý: Đây là AI mô phỏng demo — không kết nối model AI thật)*`,
  found: (count, occasion, budget) => {
    const parts = []
    if (occasion) parts.push(`dịp **${OCCASION_LABELS[occasion] || occasion}**`)
    if (budget) parts.push(`ngân sách khoảng **${budget.toLocaleString('vi-VN')}đ**`)
    const context = parts.length ? ` cho ${parts.join(', ')}` : ''
    return `Mình tìm được **${count} gợi ý**${context}. Đây là những sản phẩm phù hợp nhất từ catalog demo:`
  },
  noResult: () => `Mình chưa tìm được sản phẩm phù hợp với yêu cầu này. Hãy thử:\n• Điều chỉnh ngân sách (ví dụ: "dưới 500k")\n• Mô tả dịp tặng (sinh nhật, tình yêu, khai trương…)\n• Hoặc xem tất cả sản phẩm trong danh mục`,
  budget_low: () => `Ngân sách dưới 200k có thể hơi hạn chế cho bó hoa. Mình vẫn gợi ý những lựa chọn tốt nhất trong tầm giá này:`,
}

function reasonFor(product, occasion, recipient, budget) {
  const reasons = []
  if (occasion === 'love' && product.category === 'Tình yêu') reasons.push('Phù hợp hoàn hảo cho dịp tình yêu')
  if (occasion === 'birthday' && product.category === 'Sinh nhật') reasons.push('Lý tưởng cho buổi sinh nhật')
  if (occasion === 'opening' && product.category === 'Khai trương') reasons.push('Thiết kế sang trọng cho khai trương')
  if (occasion === 'wedding' && product.category === 'Cưới') reasons.push('Tinh tế và trang trọng cho ngày cưới')
  if (recipient === 'mom') reasons.push('Màu sắc dịu dàng phù hợp tặng mẹ')
  if (recipient === 'partner') reasons.push('Lãng mạn và ý nghĩa cho người yêu')
  if (budget) {
    const price = Number(product.variants?.[0]?.price || product.price)
    const diff = Math.abs(price - budget.value)
    if (budget.mode === 'max' && price <= budget.value) reasons.push(`Nằm trong ngân sách ${budget.value.toLocaleString('vi-VN')}đ`)
    else if (diff / budget.value < 0.1) reasons.push('Giá gần đúng ngân sách bạn mong muốn')
  }
  if (product.rating >= 4.9) reasons.push(`Đánh giá xuất sắc ${product.rating}⭐`)
  if (!reasons.length) reasons.push('Được khách hàng đặt mua nhiều')
  return reasons[0]
}

export function getDemoAIResponse(message, conversationHistory = []) {
  const allText = [...conversationHistory.map(m => m.content || ''), message].join(' ')
  const t = normalize(message)
  const isGreeting = /^(xin chao|hello|hi|chao|hey|alo|bắt đầu|bat dau|giup|giup toi)/.test(normalize(message.trim())) && message.length < 30

  if (isGreeting) {
    return { text: RESPONSE_TEMPLATES.greeting(), products: [] }
  }

  const occasion = detectOccasion(allText)
  const recipient = detectRecipient(allText)
  const budget = parseBudget(allText)

  // Filter catalog
  let candidates = [...DEMO_CATALOG]

  if (occasion && OCCASION_CATEGORIES[occasion]) {
    const cats = OCCASION_CATEGORIES[occasion]
    const byCat = candidates.filter(p => cats.includes(p.category))
    if (byCat.length >= 1) candidates = byCat
  }

  if (budget) {
    const withVariant = candidates.filter(p => {
      const prices = p.variants.map(v => v.price)
      if (budget.mode === 'max') return prices.some(pr => pr <= budget.value)
      return prices.some(pr => pr <= budget.value * 1.3)
    })
    if (withVariant.length >= 1) candidates = withVariant
  }

  // Sort by relevance (rating × reviews)
  candidates = candidates
    .map(p => ({ ...p, _score: p.rating * Math.log10(p.reviews + 1) }))
    .sort((a, b) => b._score - a._score)
    .slice(0, 4)

  if (!candidates.length) {
    return { text: RESPONSE_TEMPLATES.noResult(), products: [] }
  }

  const productsWithReason = candidates.map(p => ({
    ...p,
    recommendationReason: reasonFor(p, occasion, recipient, budget),
  }))

  const budgetValue = budget?.value
  const isBudgetLow = budgetValue && budgetValue < 200000
  let text = isBudgetLow
    ? RESPONSE_TEMPLATES.budget_low()
    : RESPONSE_TEMPLATES.found(candidates.length, occasion, budgetValue)

  if (recipient) {
    text += `\n\nGợi ý cho **${RECIPIENT_LABELS[recipient] || 'người thân'}** của bạn ở trên. Bạn có muốn thêm thiệp viết tay hoặc quà kèm theo không?`
  }

  return { text, products: productsWithReason }
}
