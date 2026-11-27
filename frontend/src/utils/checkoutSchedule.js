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

export function deliverySlotStatus(info, date, now) {
  const start = /^([01][0-9]|2[0-3]):[0-5][0-9](?=-)/.exec(info.slot)?.[0]
  if (!start) return 'unavailable'
  if (date + ' ' + start <= businessStamp(now)) return 'past'
  if (info.available) return 'available'
  if (info.shops?.some(shop => ['full', 'express_capacity_full'].includes(shop.reason))) return 'full'
  return 'unavailable'
}

export function checkoutErrorMessage(error) {
  const raw = error?.message || ''
  if (/customer coordinates missing/i.test(raw)) return 'Địa chỉ nhận hoa chưa có tọa độ. Hãy chọn địa chỉ đã lưu hoặc chọn một vị trí chính xác từ gợi ý địa chỉ.'
  if (raw === 'PAYMENT_PROVIDER_UNAVAILABLE') return 'Phương thức thanh toán này hiện chưa khả dụng.'
  if (raw === 'SLOT_FULL' || /slot is full/i.test(raw)) return 'Khung giờ đã đầy. Hãy chọn một khung giờ khác.'
  if (error?.status === 401) return 'Phiên đăng nhập đã hết hạn. Hãy đăng nhập lại.'
  if (/[À-ỹĐđ]/.test(raw)) return raw
  return 'Chưa thể hoàn tất yêu cầu. Vui lòng kiểm tra địa chỉ, lịch giao và thử lại.'
}
