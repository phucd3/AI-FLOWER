const accepted = new Set(['EXACT_MATCH', 'HIGH_CONFIDENCE_SIMILAR'])
const messages = Object.freeze({
  OUT_OF_DOMAIN: 'Ảnh này không thuộc nhóm hoa hoặc sản phẩm liên quan của AI FLOWER. Hãy gửi ảnh hoa hoặc sản phẩm bạn muốn tìm.',
  LOW_QUALITY_IMAGE: 'Ảnh chưa đủ rõ để đối chiếu. Hãy gửi ảnh rõ hơn, đủ sáng và chụp gần sản phẩm.',
  NO_MATCH: 'Chưa tìm thấy sản phẩm đủ tương đồng và đáp ứng điều kiện của bạn. Bạn có thể gửi ảnh khác hoặc tìm bằng mô tả.',
  AMBIGUOUS: 'Chưa đủ bằng chứng để xác định sản phẩm từ ảnh này. Hãy gửi ảnh rõ hơn hoặc bổ sung loại hoa và màu sắc.',
})

// A rejected or unsupported response must not resurrect catalogue suggestions.
// Keep this boundary even if an older server includes stale products in a reply.
export function normalizeImageSearchResult(result) {
  if (!result || typeof result.reply !== 'string') throw new Error('Phản hồi phân tích ảnh không hợp lệ.')
  let status = result.image_status || result.vision_status
  if (status === 'recognized' && result.vision_provider && result.intent === 'VISUAL_SEARCH') status = 'HIGH_CONFIDENCE_SIMILAR'
  if (!accepted.has(status) && !Object.hasOwn(messages, status)) status = 'AMBIGUOUS'
  if (accepted.has(status) && (!Array.isArray(result.products) || !result.products.length)) status = 'NO_MATCH'
  if (!accepted.has(status)) return { ...result, image_status: status, vision_status: status,
    intent: status, reply: messages[status], products: [], shops: [], suggestions: [], comparison: null }
  return { ...result, image_status: status, vision_status: status }
}

export function clearPreviousImageCards(messages) {
  return messages.map(message => message.role === 'ai' && message.retrievalMode
    && /image|vision|color_fallback/u.test(message.retrievalMode)
    ? { ...message, products: [], shops: [], suggestions: [], comparison: null } : message)
}
