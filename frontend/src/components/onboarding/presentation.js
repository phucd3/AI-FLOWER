export const statusLabels = {
  PENDING: 'Chờ xét duyệt',
  APPROVED: 'Đã phê duyệt',
  REJECTED: 'Đã từ chối',
  NEEDS_INFORMATION: 'Cần bổ sung thông tin',
  LOCKED: 'Đã khóa',
}

export const roleLabels = { SELLER: 'Người bán', DRIVER: 'Tài xế' }

export const decisionLabels = {
  APPROVED: 'Phê duyệt',
  REJECTED: 'Từ chối',
  NEEDS_INFORMATION: 'Yêu cầu bổ sung',
  LOCKED: 'Khóa tài khoản',
}

const formatter = new Intl.DateTimeFormat('vi-VN', {
  dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Ho_Chi_Minh',
})

export function formatTime(value) {
  if (!value) return ''
  const date = new Date(value.endsWith('Z') || /[+-]\d{2}:\d{2}$/.test(value) ? value : `${value}Z`)
  return Number.isNaN(date.getTime()) ? '' : formatter.format(date)
}
