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
  const reply = status === 'AMBIGUOUS' && typeof result.vision_reason === 'string' && result.vision_reason.startsWith('conflicting_declared_')
    ? 'Ảnh này khớp với các sản phẩm có thông tin chưa thống nhất. Mình tạm không gợi ý để tránh chọn sai mẫu; bạn có thể tìm bằng mô tả.'
    : status === 'AMBIGUOUS' && result.vision_reason === 'insufficient_declared_flower_or_color'
      ? 'Thông tin loại hoa hoặc màu của mẫu này chưa đủ để đối chiếu đáng tin cậy. Mình tạm không gợi ý; bạn có thể gửi ảnh khác hoặc tìm bằng mô tả.'
      : messages[status]
  if (!accepted.has(status)) return { ...result, image_status: status, vision_status: status,
    intent: status, reply, products: [], shops: [], suggestions: [], comparison: null }
  return { ...result, image_status: status, vision_status: status }
}

export function clearPreviousImageCards(messages) {
  return messages.map(message => message.role === 'ai' && message.retrievalMode
    && /image|vision|color_fallback/u.test(message.retrievalMode)
    ? { ...message, products: [], shops: [], suggestions: [], comparison: null } : message)
}
