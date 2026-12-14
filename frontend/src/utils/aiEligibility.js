const unitLabels = {
  stems: 'bông',
  bouquets: 'bó',
  items: 'sản phẩm',
}

const statusCopy = {
  INSUFFICIENT_STOCK: ['Không đủ tồn kho', 'Số lượng yêu cầu vượt quá tồn kho của variant đã kiểm tra.'],
  NO_MATCHING_VARIANT: ['Không có variant phù hợp', 'Sản phẩm chưa có quy cách phù hợp với yêu cầu. Hãy chọn quy cách khác hoặc xem chi tiết sản phẩm.'],
  NOT_VERIFIED: ['Chưa xác minh', 'API chưa xác nhận khả năng đặt hàng. Gửi yêu cầu với số lượng và đơn vị rõ ràng; giỏ hàng/checkout sẽ kiểm tra lại.'],
  QUANTITY_UNIT_UNCLEAR: ['Chưa xác minh', 'Cần làm rõ số lượng là bông, bó hay sản phẩm.'],
  STOCK_UNKNOWN: ['Chưa xác minh tồn kho', 'API chưa có dữ liệu tồn kho đáng tin cậy cho variant này.'],
  VARIANT_DATA_MISSING: ['Chưa xác minh variant', 'Sản phẩm chưa có đủ dữ liệu variant để kiểm tra.'],
  AVAILABILITY_UNKNOWN: ['Chưa xác minh khả năng cung ứng', 'API chưa xác định được trạng thái cung ứng.'],
  PREORDER_LEAD_TIME_NOT_MET: ['Chưa đáp ứng thời gian đặt trước', 'Ngày giao yêu cầu sớm hơn thời gian chuẩn bị tối thiểu.'],
  PREORDER_SCHEDULE_UNAVAILABLE: ['Chưa xác minh lịch đặt trước', 'Chưa có lịch khả dụng cho ngày yêu cầu.'],
  CAPACITY_UNAVAILABLE: ['Không đủ năng lực nhận đơn', 'Lịch giao không còn đủ công suất cho số lượng yêu cầu.'],
  LOCATION_REQUIRED: ['Chưa xác minh giao nhanh', 'Cần địa chỉ có tọa độ để API kiểm tra điều kiện giao nhanh.'],
  PRE_ORDER: ['Đặt trước chưa được xác nhận', 'Cần API xác nhận lịch đặt trước cho variant và ngày giao đã chọn.'],
}

const positiveInteger = value => Number.isInteger(Number(value)) && Number(value) > 0
const sameId = (left, right) => String(left ?? '') === String(right ?? '')

export function getAIEligibility(product, selection = {}) {
  const selectedVariantId = selection.variantId ?? ''
  const quantity = selection.quantity ?? ''
  const unit = selection.unit ?? ''
  const apiVariantId = product?.selected_variant_id ?? ''
  const apiQuantity = product?.requested_quantity ?? ''
  const apiUnit = product?.requested_unit ?? ''
  const changed = !sameId(selectedVariantId, apiVariantId)
    || String(quantity) !== String(apiQuantity)
    || String(unit) !== String(apiUnit)

  if (changed) {
    return {
      status: 'NOT_VERIFIED',
      label: 'Lựa chọn chưa được xác minh',
      message: 'Bạn vừa đổi variant, số lượng hoặc đơn vị. Hãy gửi lại yêu cầu để API kiểm tra lựa chọn mới trước khi thêm vào giỏ.',
      eligible: null,
      canAddToCart: false,
    }
  }

  const apiStatus = String(product?.eligibility_status || '').toUpperCase()
  const reasonCode = String(product?.eligibility_reason || '').toUpperCase()
  const hasVariant = product?.selected_variant_id !== null && product?.selected_variant_id !== undefined
  const completeOrderCheck = hasVariant
    && positiveInteger(product?.requested_quantity)
    && Object.hasOwn(unitLabels, product?.requested_unit)
    && positiveInteger(product?.selected_variant_order_quantity)
  const statusAllowsConfirmation = !apiStatus || ['IN_STOCK', 'PRE_ORDER','MADE_TO_ORDER','SAME_DAY'].includes(apiStatus)
  const apiConfirmed = product?.eligible_to_order === true && completeOrderCheck && statusAllowsConfirmation

  if (apiConfirmed) {
    const isPreorder = apiStatus === 'PRE_ORDER'
    return {
      status: isPreorder ? 'PRE_ORDER' : (apiStatus || 'IN_STOCK'),
      label: isPreorder ? 'Đặt trước · API đã kiểm tra lịch' : 'Đủ điều kiện theo xác nhận của API',
      message: product?.eligibility_message || (isPreorder
        ? 'API đã xác nhận variant và lịch đặt trước cho lựa chọn này.'
        : 'API đã kiểm tra variant và số lượng yêu cầu.'),
      eligible: true,
      canAddToCart: true,
    }
  }

  const failureStatus = apiStatus || reasonCode
  if (product?.eligible_to_order === false && failureStatus && failureStatus !== 'NOT_VERIFIED') {
    const [label, fallbackMessage] = statusCopy[failureStatus] || ['Chưa đủ điều kiện theo API', 'API chưa xác nhận khả năng đặt hàng cho lựa chọn này.']
    return {
      status: failureStatus,
      label,
      message: product?.eligibility_message || fallbackMessage,
      eligible: false,
      canAddToCart: false,
    }
  }

  return {
    status: 'NOT_VERIFIED',
    label: 'Chưa xác minh khả năng đặt hàng',
    message: product?.eligible_to_order === true
      ? 'API không trả đủ variant, đơn vị hoặc số lượng variant cần đặt để xác nhận lựa chọn này.'
      : (product?.eligibility_message || statusCopy[apiStatus]?.[1] || statusCopy.NOT_VERIFIED[1]),
    eligible: null,
    canAddToCart: false,
  }
}

export function unitLabel(unit) {
  return unitLabels[unit] || unit || 'chưa rõ đơn vị'
}
