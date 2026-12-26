import { normalizeImageSearchResult } from '../utils/imageSearchResult'
import { reviewRating } from './reviewRating'
import { ACADEMIC_DEMO, COMMERCIAL_LIVE, api } from './api'
import { embedLocalImage } from './localImage'
import { matchesLocalImageModel, MODEL_BYTES } from '../utils/localImageModel'
import { academicCatalogImage } from '../utils/academicCatalog'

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
  const isUpperBound = /(dưới|tối đa|không quá|<=|thấp hơn)/.test(t)
  const isLowerBound = /(trên|từ|>=|cao hơn|ít nhất)/.test(t)
  return { value, mode: isLowerBound && !isUpperBound ? 'min' : isUpperBound ? 'max' : 'target' }
}

function resolveBudget(conversation = []) {
  for (let i = conversation.length - 1; i >= 0; i -= 1) {
    if (conversation[i]?.role !== 'user') continue
    if (/bỏ giới hạn giá|bỏ ngân sách|giá nào cũng được/i.test(conversation[i].content)) return null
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
      image_url: absoluteMedia(p.image_url) || (ACADEMIC_DEMO ? academicCatalogImage(p) : null),
      image_urls: (p.image_urls || []).map(absoluteMedia),
      shop: p.shop_name || 'AI FLOWER Seller',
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


export async function sendAIMessage({ message, conversation = [], maxProducts = 6, signal }) {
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
  signal?.throwIfAborted()
  let result
  try {
    result = await api.aiSearch(payload, signal)
  } catch (error) {
    // Older API deployments may not have Phase 6A yet; keep the existing chat flow.
    if (signal?.aborted || ![404, 405].includes(error.status)) throw error
    result = await api.aiChat(payload, signal)
  }

  if (typeof result.reply !== "string") throw new Error("Phản hồi trợ lý không hợp lệ.")
  const products = enrichProducts(result.products, [...conversation, { role: 'user', content: message }])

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


export function localImageCapability(data) {
  const value = data?.local_visual_search
  return value?.enabled === true && value.dimensions === 768 && value.image_sent_to_provider === false
    && value.species_recognition === false && value.requires_active_customer === true && value.download_required === true
    && value.weights_bytes === MODEL_BYTES && matchesLocalImageModel(value.descriptor) ? value.descriptor : null
}

export function imageSearchError(error) {
  if (error?.status === 429) return 'Đã đạt giới hạn lượt tìm kiếm. Bạn có thể tìm bằng mô tả và thử lại sau.'
  if (error?.status === 401) return 'Hãy đăng nhập lại tài khoản Khách hàng để tìm ảnh.'
  if (error?.status === 403) return 'Tài khoản chưa có quyền tìm ảnh. Bạn vẫn có thể tìm bằng mô tả.'
  if (error?.status === 413) return 'Ảnh quá lớn. Chọn ảnh JPG, PNG hoặc WebP tối đa 8 MB.'
  if (error?.status === 422) return 'Dữ liệu tìm ảnh chưa hợp lệ hoặc mô hình đã thay đổi. Hãy tải lại trang và thử bằng mô tả.'
  if (error?.status >= 500) return 'Dịch vụ tìm ảnh chưa sẵn sàng. Bạn có thể tìm bằng mô tả.'
  return 'Thiết bị chưa xử lý được ảnh hoặc kết nối bị gián đoạn. Hãy thử ảnh rõ hơn, đổi thiết bị hoặc tìm bằng mô tả.'
}

export async function sendAIImage(file, conversation = [], signal, { localModel, onStatus } = {}) {
  let local
  if (COMMERCIAL_LIVE) {
    if (!matchesLocalImageModel(localModel)) throw new Error('Chưa xác minh được mô hình tìm ảnh.')
    const result = await embedLocalImage(file, { signal, onStatus, model: localModel })
    signal?.throwIfAborted()
    if (result.image_status === 'LOW_QUALITY_IMAGE') {
      const rejected = normalizeImageSearchResult({ reply: '', image_status: result.image_status })
      return { text: rejected.reply, products: [], suggestions: [], comparison: null,
        intent: rejected.intent, imageStatus: rejected.image_status, visionStatus: rejected.image_status,
        retrievalMode: 'image_domain_rejection' }
    }
    local = { local_embedding: result.vector, local_model: result.model, local_image_sha256: result.image_sha256 }
    onStatus?.('Đang đối chiếu với sản phẩm trong catalog…')
  }
  const result = normalizeImageSearchResult(await api.aiImageSearch(COMMERCIAL_LIVE ? null : file, conversation, signal, local))
  if (typeof result.reply !== "string") throw new Error("Phản hồi phân tích ảnh không hợp lệ.")
  const products = enrichProducts(result.products)
  return {text: result.reply, products, intent: result.intent, suggestions: result.suggestions || [],
    comparison: result.comparison || null, retrievalMode: result.retrieval_mode || (COMMERCIAL_LIVE ? 'local_image_similarity' : 'color_fallback'),
    imageStatus: result.image_status, visionStatus: result.vision_status, visionProvider: result.vision_provider, visionModel: result.vision_model,
    visionAttributes: result.vision_status === 'recognized' && result.vision_provider && result.retrieval_mode !== 'local_image_similarity'
      ? result.vision_attributes : null }
}


export async function searchCatalogImage(embedding, filters, signal, requiresCustomer = false) {
  const result = normalizeImageSearchResult(await api.catalogImageSearch({
    local_embedding: embedding.vector,
    local_model: embedding.model,
    local_image_sha256: embedding.image_sha256,
    ...filters,
  }, signal, requiresCustomer))
  return { status: result.image_status, message: result.reply, products: enrichProducts(result.products) }
}
