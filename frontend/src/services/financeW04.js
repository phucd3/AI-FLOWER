const statuses = {
  APPLIED:'Đã ghi nhận', PENDING:'Chờ xử lý', REJECTED:'Đã từ chối', FAILED:'Thất bại',
  PAID:'Đã thanh toán', REVIEW:'Cần đối soát', UNASSIGNED:'Chưa lập hồ sơ',
  RELEASED:'Đã giải phóng', RETURNED:'Đã xác nhận hoàn về nguồn', APPROVED:'Đã duyệt',
}
const labels = {
  CUSTOMER:'Khách hàng', SELLER:'Nhà bán', DRIVER:'Tài xế',
  CUSTOMER_ORDER:'Hoàn đơn hàng', SELLER_CAPITAL_DEBIT:'Hoàn vào vốn tự nạp',
  SELLER_COMMISSION_REVENUE:'Hoàn hoa hồng vào doanh thu', DRIVER_FEE:'Hoàn phí tài xế vào ví thu nhập', COD_SURPLUS:'COD thu thừa', DRIVER_COD_ADVANCE:'Hoàn ứng COD', WALLET:'Ví AI FLOWER', ORIGINAL:'Nguồn thanh toán ban đầu',
  PAYOS:'payOS', COD:'Thu tiền khi giao', MOCK:'Cổng thanh toán kiểm thử', INTERNAL:'Sổ nội bộ',
  RELEASE:'Giải phóng vào ví', RETURN:'Hoàn về nguồn', COMMISSION:'Phí nền tảng', REFUND_DEBT:'Công nợ hoàn tiền',
  COD_RECOVERY:'Thu hồi khoản ứng COD', PROMOTION_RESERVE:'Dự phòng khuyến mãi', CAPITAL_RETURN:'Hoàn trả vốn',
  LEGAL:'Pháp lý', PROVIDER:'Nhà cung cấp', ACCOUNT:'Tài khoản', RISK:'Rủi ro',
  FUNDING:'Nạp tiền', WALLET_SPEND:'Chi từ ví', REFUND:'Hoàn tiền', WITHDRAWAL:'Rút tiền',
  CUSTODY_UNVERIFIED:'Chưa xác minh nơi giữ tiền', CUSTODY_SHORTFALL:'Thiếu tiền bảo đảm',
  UNBOUND_PROVIDER_RECEIPTS:'Chứng từ chưa gắn giao dịch', LEGACY_CAPITAL_REVIEW:'Vốn cũ cần đối soát',
  LEDGER_MISMATCH:'Sổ tài chính chưa khớp',
  PAYMENT_POLICY_REQUIRED:'Thiếu chính sách hiệu lực', PAYMENT_POLICY_LIMIT:'Vượt hạn mức chính sách',
  ORDER_PAYMENT_REVIEW:'Thanh toán đơn hàng cần kiểm tra', AMOUNT_MISMATCH:'Số tiền không khớp',
  EVIDENCE_VERIFIED:'Đã kiểm chứng từ', EVIDENCE_REJECTED:'Chứng từ không hợp lệ',
  'order-overpayment':'Thanh toán thừa của đơn hàng',
  W084_REVIEW_VERIFICATION_REQUIRED:'Hồ sơ cần được xác minh trước khi duyệt.',
  W084_REVIEW_VERIFICATION_EXPIRED:'Xác minh đã hết hạn. Hãy tải lại và xác minh lại hồ sơ.',
  W084_REVIEW_EVIDENCE_VERSION_CHANGED:'Phiên bản xác minh đã thay đổi. Hãy tải lại hồ sơ.',
  W084_REVIEW_SOURCE_CHANGED:'Nguồn tiền đã thay đổi. Cần xác minh lại hồ sơ.',
  W084_NEW_VERIFICATION_EVIDENCE_REQUIRED:'Hãy nhập mã chứng từ của lần xác minh mới.',
  W084_INDEPENDENT_CHECKER_EVIDENCE_REQUIRED:'Người duyệt cần mã chứng từ kiểm tra độc lập.',
  W084_REVIEW_DECISION_DISABLED:'Quyết định tài chính đang khóa. Hồ sơ tiếp tục chờ xử lý.',
  W084_REVIEW_INTAKE_DISABLED:'Tiếp nhận đối soát đang tạm dừng.',
}
const requestErrors = {
  401:'Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.',
  403:'Tài khoản hoặc chế độ hiện tại chưa cho phép thao tác này.',
  404:'Hồ sơ không còn khả dụng. Hãy tải lại.',
  409:'Dữ liệu hoặc điều kiện đã thay đổi. Hãy tải lại trước khi thử lại.',
  422:'Kiểm tra số tiền, mã chứng từ và các trường bắt buộc.',
  429:'Thao tác quá nhanh. Vui lòng thử lại sau.',
  503:'Dịch vụ tài chính đang tạm dừng. Hãy tải lại để kiểm tra kết quả.',
}
const formatter = new Intl.NumberFormat('vi-VN', { style:'currency', currency:'VND', maximumFractionDigits:2 })

export const moneyW04 = value => value == null ? 'Chưa xác định' : formatter.format(value)
export const statusW04 = value => statuses[value] || 'Chưa xác định'
export const labelW04 = (value, fallback='Chưa xác định') => labels[value] || fallback
export function errorW04(error) {
  if (error.name === 'TimeoutError') return 'Máy chủ phản hồi quá lâu. Hãy kiểm tra hồ sơ trước khi gửi lại.'
  if (error.message?.startsWith('Chưa xác định kết quả')) return error.message
  if (labels[error.message]) return labels[error.message]
  const message = requestErrors[error.status] || 'Không tải được dữ liệu. Vui lòng thử lại.'
  return error.retryAfterSeconds ? message + ' Thử lại sau ' + error.retryAfterSeconds + ' giây.' : message
}
export const integerVnd = value => {
  const amount = Number(value)
  return /^\d+$/.test(String(value)) && Number.isSafeInteger(amount) && amount > 0 ? amount : null
}
export const acknowledgedFinanceW04 = result => Boolean(result &&
  (typeof result.id === 'string' || typeof result.case_id === 'string') &&
  (result.accepted_at || Object.hasOwn(statuses,result.status)))
export const canCheck = (row, actor, enabled) => enabled && row.status === 'PENDING' && Number.isSafeInteger(row.maker_id) && row.maker_id !== actor
export const explicitFinanceDecision = (decision, approvalAllowed) => decision==='APPROVE' && !approvalAllowed ? '' : decision
export const isFinanceReviewStop = error => error.status===503 && (
  error.message==='W084_REVIEW_DECISION_DISABLED' || error.message==='W084_REVIEW_INTAKE_DISABLED'
)
