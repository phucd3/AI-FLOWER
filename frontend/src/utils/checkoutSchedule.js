const businessClock = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Ho_Chi_Minh', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
})

function businessStamp(now) {
  const parts = Object.fromEntries(businessClock.formatToParts(now).map(part => [part.type, part.value]))
  return parts.year + '-' + parts.month + '-' + parts.day + ' ' + parts.hour + ':' + parts.minute
}

export function businessDate(now = Date.now(), days = 0) {
  return businessStamp(now + days * 86_400_000).slice(0, 10)
}

export function formatDeliveryDate(date) {
  return date ? date.split('-').reverse().join('/') : ''
}

export function deliverySlotStatus(info, date, now) {
  const start = /^([01][0-9]|2[0-3]):[0-5][0-9](?=-)/.exec(info.slot)?.[0]
  if (!start) return 'unavailable'
  if (date + ' ' + start <= businessStamp(now)) return 'past'
  const cutoff = Date.parse(info.order_cutoff_utc)
  if (Number.isFinite(cutoff) && now >= cutoff) return 'cutoff'
  if (info.available) return 'available'
  if (info.shops?.some(shop => ['full', 'express_capacity_full'].includes(shop.reason))) return 'full'
  return 'unavailable'
}

const DELIVERY_REASONS = {
  CALENDAR_DISABLED: 'Lịch giao hàng chưa được mở.',
  NO_ACTIVE_SLOTS: 'Cửa hàng chưa có khung giờ giao đang hoạt động.',
  ROUTING_NOT_CONFIGURED: 'Dịch vụ báo phí theo tuyến đường chưa được cấu hình.',
  DESTINATION_COORDINATES_MISSING: 'Địa chỉ đã lưu chưa có ghim. Hãy chọn điểm trên bản đồ và lưu lại.',
  DESTINATION_UNVERIFIED: 'Điểm giao cần được xác minh trước khi đặt hàng.',
  PICKUP_UNVERIFIED: 'Điểm lấy hàng của cửa hàng đang chờ xác minh.',
  SHOP_CITY_UNSUPPORTED: 'Cửa hàng chưa hỗ trợ giao đến tỉnh hoặc thành phố này.',
  ROUTE_CANNOT_MEET_WINDOW: 'Tuyến xe máy không kịp đến trong khung giờ này. Hãy chọn giờ muộn hơn.',
  ROUTE_EXCEEDS_EXPRESS_SLA: 'Tuyến này vượt thời gian giao nhanh. Hãy thử giao tiêu chuẩn.',
  EXPRESS_OUTSIDE_RADIUS: 'Điểm giao nằm ngoài bán kính giao nhanh. Hãy thử giao tiêu chuẩn.',
  zone_not_configured: 'Cửa hàng chưa cấu hình vùng giao.',
  outside_delivery_zone: 'Địa chỉ nằm ngoài vùng giao của cửa hàng.',
  outside_radius: 'Địa chỉ nằm ngoài bán kính giao của cửa hàng.',
  outside_operating_hours: 'Ngoài giờ hoạt động của cửa hàng.',
  invalid_operating_hours: 'Cửa hàng cần cập nhật giờ hoạt động.',
  shop_closed_date: 'Cửa hàng nghỉ ngày này.',
  slot_not_configured: 'Cửa hàng không mở khung giờ này.',
  past_or_preparation: 'Đã qua hoặc không đủ thời gian chuẩn bị.',
  express_disabled: 'Cửa hàng chưa mở giao nhanh.',
  scheduled_disabled: 'Cửa hàng chưa mở giao tiêu chuẩn.',
  full: 'Khung giờ đã hết chỗ.',
  express_capacity_full: 'Đã hết công suất giao nhanh trong ngày.',
  preorder_window: 'Sản phẩm cần thêm thời gian đặt trước.',
  calendar_missing: 'Sản phẩm đặt trước chưa có lịch cho ngày này.',
  capacity: 'Sản phẩm đã hết công suất theo ngày.',
  stock: 'Tồn kho hoặc số lô còn hạn không đủ cho ngày này.',
  stock_unknown: 'Chưa xác nhận được tồn kho.',
  products_unavailable_on_date: 'Sản phẩm không khả dụng vào ngày giao.',
  COMMERCIAL_PILOT_EXPOSURE_LIMIT: 'Đợt pilot đã chạm hạn mức an toàn cộng dồn; hiện chưa thể nhận thêm đơn.',
  PAYOS_PILOT_AMOUNT_LIMIT: 'Tổng thanh toán payOS của đơn vượt hạn mức hiện tại. Hãy chọn Ví AI FLOWER hoặc COD.',
  CHECKOUT_MINIMUM_PAYABLE_SCHEMA_UNAVAILABLE: 'Chưa thể xác nhận chính sách thanh toán. Vui lòng thử lại sau.',
  PAYOS_SINGLE_SHOP_PILOT: 'Trong đợt pilot, payOS chỉ hỗ trợ đơn từ một cửa hàng. Hãy chọn Ví AI FLOWER hoặc COD.',
  PAYOS_WHOLE_VND_REQUIRED: 'Số tiền cần thanh toán phải là số nguyên đồng Việt Nam.',
  PAYOS_DELIVERY_WINDOW_TOO_SOON: 'Khung giao đã quá gần để tạo thanh toán payOS. Hãy chọn khung muộn hơn.',
  PAYOS_PENDING_ORDER_EXISTS: 'Bạn đang có đơn payOS chờ xử lý. Hãy kiểm tra đơn đó trước khi đặt tiếp.',
  CHECKOUT_TOTAL_CHANGED: 'Tổng tiền vừa thay đổi. Hãy kiểm tra lại báo giá trước khi đặt hàng.',
}

export function deliveryReason(reason, fallback = 'Chưa thể báo phí cho tuyến này.') {
  return DELIVERY_REASONS[reason] || fallback
}

function minimumPayableLabel(minimum = 1000) {
  return `${minimum.toLocaleString('vi-VN')} ₫`
}

export function voucherMinimumNotice(quote, method) {
  if (quote?.voucher_discount_adjusted) {
    return `Mức giảm đã được điều chỉnh để bảo đảm giá trị thanh toán tối thiểu ${minimumPayableLabel(quote.minimum_payable_vnd)}.`
  }
  if (method === 'PAYOS' && quote?.minimum_payable_vnd > 1000) {
    return `Thanh toán qua payOS yêu cầu tối thiểu ${minimumPayableLabel(quote.minimum_payable_vnd)} mỗi đơn.`
  }
  return ''
}

export function exactPayosPilotNotice(amount) {
  return `Đợt thử payOS chỉ nhận đơn đúng ${minimumPayableLabel(amount)}. Bạn có thể chọn phương thức khác nếu được hỗ trợ hoặc quay về giỏ để đổi lựa chọn.`
}

export function checkoutErrorMessage(error) {
  if (error?.message === 'PAYOS_PILOT_REAPPROVAL_REQUIRED') {
    return 'Báo giá hoặc điều kiện giao nhận đã thay đổi. Cần chủ dự án duyệt lại trước khi dùng VietQR.'
  }
  if (error?.message === 'PAYOS_PILOT_EXACT_AMOUNT_REQUIRED') {
    return exactPayosPilotNotice(error.minimumPayableVnd)
  }
  if (error?.message === 'CHECKOUT_MINIMUM_PAYABLE') {
    return `Giá trị thanh toán tối thiểu cho mỗi đơn hàng là ${minimumPayableLabel(error.minimumPayableVnd)}. Vui lòng điều chỉnh giỏ hàng hoặc ưu đãi.`
  }
  if (error?.message === 'CHECKOUT_VOUCHER_MINIMUM_CONFLICT') {
    return `Tổ hợp voucher không đáp ứng ngưỡng thanh toán tối thiểu ${minimumPayableLabel(error.minimumPayableVnd)}. Vui lòng chọn ưu đãi khác.`
  }
  const raw = error?.message || ''
  if (/customer coordinates missing/i.test(raw)) return 'Địa chỉ nhận hoa chưa có tọa độ. Hãy chọn địa chỉ đã lưu hoặc chọn một vị trí chính xác từ gợi ý địa chỉ.'
  if (raw === 'PAYMENT_PROVIDER_UNAVAILABLE') return 'Phương thức thanh toán này hiện chưa khả dụng.'
  if (raw === 'SLOT_FULL' || /slot is full/i.test(raw)) return 'Khung giờ đã đầy. Hãy chọn một khung giờ khác.'
  if (DELIVERY_REASONS[raw]) return DELIVERY_REASONS[raw]
  if (raw === 'CHECKOUT_TOTAL_INVALID') return 'Tổng tiền không hợp lệ. Đơn cần tổng thanh toán dương. Hãy kiểm tra lại giỏ, ưu đãi và điểm đổi.'
  if (raw === 'DELIVERY_QUOTE_CHANGED') return 'Báo giá đã thay đổi hoặc hết hạn. Vui lòng kiểm tra lại trước khi đặt hàng.'
  if (error?.status === 429) return 'Bạn đã gửi nhiều yêu cầu. Hãy chờ một chút rồi thử lại.'
  if (error?.status === 401) return 'Phiên đăng nhập đã hết hạn. Hãy đăng nhập lại.'
  if (/[À-ỹĐđ]/.test(raw)) return raw
  return 'Chưa thể hoàn tất yêu cầu. Vui lòng kiểm tra địa chỉ, lịch giao và thử lại.'
}
