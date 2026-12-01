/* Backend auth errors that are still in English, mapped to friendly Vietnamese copy. */
const MESSAGES = {
  'Email OTP chưa được cấu hình Resend.': 'Dịch vụ gửi mã xác thực đang tạm gián đoạn. Vui lòng thử lại sau.',
  'Email OTP chưa được cấu hình SMTP.': 'Dịch vụ gửi mã xác thực đang tạm gián đoạn. Vui lòng thử lại sau.',
  'Không thể gửi email OTP.': 'Dịch vụ gửi mã xác thực đang tạm gián đoạn. Vui lòng thử lại sau.',
  'Incorrect email or password': 'Email hoặc mật khẩu không đúng. Vui lòng kiểm tra lại.',
  'Incorrect username or password': 'Email hoặc mật khẩu không đúng. Vui lòng kiểm tra lại.',
  'Email already exists': 'Email này đã được đăng ký. Hãy đăng nhập hoặc khôi phục mật khẩu.',
  'Too many requests': 'Bạn đã gửi quá nhiều yêu cầu. Vui lòng chờ rồi thử lại.',
  'Rate limit unavailable': 'Dịch vụ xác thực đang tạm gián đoạn. Vui lòng thử lại sau.',
  'Forbidden': 'Bạn không có quyền thực hiện thao tác này.',
  'Failed to fetch': 'Không kết nối được tới máy chủ AI FLOWER. Vui lòng thử lại.',
}

export function authMessage(error) {
  const raw = typeof error === 'string' ? error : (error?.message || '')
  if (!raw) return 'Có lỗi xảy ra, vui lòng thử lại.'
  return MESSAGES[raw] || raw
}
