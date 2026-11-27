import { reviewRating } from './reviewRating'
import { api } from './api'

import { absoluteMedia } from './media'

const money = n => Number(n || 0).toLocaleString('vi-VN') + 'đ'

function parseBudgetFromText(text) {
  const t = String(text || '').toLowerCase().replace(/\s+/g, ' ')
  const patterns = [
    /(?:tầm|khoảng|budget|ngân sách|giá)\s*(?:là|tầm|khoảng)?\s*([0-9]+(?:[.,][0-9]+)?)\s*(k|nghìn|ngàn|triệu|tr)?\b/,
    /([0-9]+(?:[.,][0-9]+)?)\s*(k|nghìn|ngàn|triệu|tr)\b/,
    /([0-9]{5,9})(?:\s*đ|\s*vnđ)?\b/,
  ]
  let match = null
  for (const re of patterns) { match = t.match(re); if (match) break }
  if (!match) return null
  const rawNumber = String(match[1])
  const unit = match[2] || ''
  let value
  if (!unit && /^[0-9]{1,3}(?:[.,][0-9]{3})+$/.test(rawNumber)) value = Number(rawNumber.replace(/[.,]/g, ''))
  else value = Number(rawNumber.replace(/,/g, '.'))
  if (unit === 'k' || unit === 'nghìn' || unit === 'ngàn') value *= 1000
  if (unit === 'triệu' || unit === 'tr') value *= 1000000
  if (value < 10000 && !unit) value *= 1000
  if (!Number.isFinite(value) || value <= 0) return null
  const isUpperBound = /(dưới|tối đa|không quá|<=|thấp hơn|trong khoảng|tầm|khoảng)/.test(t)
  const isLowerBound = /(trên|từ|>=|cao hơn|ít nhất)/.test(t)
  return { value, mode: isLowerBound && !isUpperBound ? 'min' : isUpperBound ? 'max' : 'target' }
}

function resolveBudget(conversation = []) {
  for (let i = conversation.length - 1; i >= 0; i -= 1) {
    if (conversation[i]?.role !== 'user') continue
    const parsed = parseBudgetFromText(conversation[i].content)
    if (parsed) return parsed
  }
  return null
}

function chooseVariantForBudget(variants, budget) {
  if (!budget || !Array.isArray(variants) || !variants.length) return null
  const normalized = variants
    .map(v => ({ ...v, numericPrice: Number(v.price || v.unit_price || 0) }))
    .filter(v => Number.isFinite(v.numericPrice) && v.numericPrice > 0)
  if (!normalized.length) return null

  if (budget.mode === 'max') {
    const eligible = normalized.filter(v => v.numericPrice <= budget.value)
    return eligible.sort((a, b) => b.numericPrice - a.numericPrice)[0] || null
  }
  if (budget.mode === 'min') {
    const eligible = normalized.filter(v => v.numericPrice >= budget.value)
    return eligible.sort((a, b) => a.numericPrice - b.numericPrice)[0] || null
  }
  return normalized.sort((a, b) => Math.abs(a.numericPrice - budget.value) - Math.abs(b.numericPrice - budget.value))[0] || null
}

export function enrichProducts(rawProducts, conversation = []) {
  const budget = resolveBudget(conversation)
  return (rawProducts || []).map(p => {
    const variants = p.variants || []
    const selected = chooseVariantForBudget(variants, budget)
    return {
      ...p,
      image_url: absoluteMedia(p.image_url),
      image_urls: (p.image_urls || []).map(absoluteMedia),
      shop: p.shop_name || 'FlowerAI Seller',
      shopCity: p.shop_city || '',
      shopDistrict: p.shop_district || '',
      price: Number(p.base_price || 0),
      rating: reviewRating(p),
      reviews: Number(p.review_count || 0),
      review_count: Number(p.review_count || 0),
      minPrice: Number(p.min_price || p.base_price || 0),
      maxPrice: Number(p.max_price || p.base_price || 0),
      stock: Number(p.stock_quantity || 0),
      deliveryAvailable: p.delivery_available,
      requestedDeliveryDate: p.requested_delivery_date,
      earliestDeliveryDate: p.earliest_delivery_date,
      deliveryLabel: p.delivery_label || 'Chưa chọn ngày giao',
      variants,
      displayVariant: selected || null,
      displayPrice: selected ? selected.numericPrice : null,
      displayVariantId: selected?.id || null,
      displayBudget: budget,
      recommendationReason: p.recommendation_reason || '',
      emoji: '🌸',
    }
  })
}


export async function sendAIMessage({ message, conversation = [], maxProducts = 6 }) {
  const payload = {
    message: message || '',
    conversation,
    max_products: maxProducts,
  }
  const normalizedMessage = String(message || '').toLowerCase().normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd')
  if (/\b(express|hoa toc|giao nhanh)\b/.test(normalizedMessage)) {
    try {
      const addresses = await api.addresses()
      const address = addresses.find(item => item.is_default) || addresses[0]
      if (address?.id) payload.address_id = address.id
    } catch {
      // Search can still explain that Express cannot be verified without a saved address.
    }
  }
  let result
  try {
    result = await api.aiSearch(payload)
  } catch (error) {
    // Older API deployments may not have Phase 6A yet; keep the existing chat flow.
    if (![401, 403, 404, 405].includes(error.status)) throw error
    result = await api.aiChat(payload)
  }

  const products = enrichProducts(result.products, conversation)

  const shops = (result.shops || []).map(s => ({...s, rating: reviewRating(s)}))

  return {
    text: result.reply,
    products,
    shops,
    intent: result.intent,
    suggestions: result.suggestions || [],
    comparison: result.comparison || null,
    retrievalMode: result.retrieval_mode || 'deterministic_fallback',
    semanticEnabled: Boolean(result.semantic_enabled),
  }
}

export const formatMoney = money


export async function sendAIImage(file, conversation = []) {
  const result = await api.aiImageSearch(file, conversation)
  const products = (result.products || []).map(p => ({
    ...p,
    image_url: absoluteMedia(p.image_url),
    image_urls: (p.image_urls || []).map(absoluteMedia),
    shop: p.shop_name || 'FlowerAI Seller', shopCity: p.shop_city || '', shopDistrict: p.shop_district || '', price: Number(p.base_price || 0), rating: reviewRating(p),
    reviews: Number(p.review_count || 0), review_count: Number(p.review_count || 0), minPrice: Number(p.min_price || p.base_price || 0),
    maxPrice: Number(p.max_price || p.base_price || 0), stock: Number(p.stock_quantity || 0), deliveryAvailable: p.delivery_available,
    requestedDeliveryDate: p.requested_delivery_date, earliestDeliveryDate: p.earliest_delivery_date, deliveryLabel: p.delivery_label || 'Chưa chọn ngày giao',
    variants: p.variants || [], recommendationReason: p.recommendation_reason || '', emoji: '🌸',
  }))
  return {text: result.reply, products, intent: result.intent, suggestions: result.suggestions || [], comparison: result.comparison || null}
}
