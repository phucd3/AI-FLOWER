export const PASSWORD_POLICY_HINT = 'Ít nhất 12 ký tự, có chữ cái và ký tự khác ngoài khoảng trắng. Tối đa 72 byte UTF-8.'

export function newPasswordError(password) {
  if ([...password].length < 12) return 'Mật khẩu phải có ít nhất 12 ký tự.'
  if (new TextEncoder().encode(password).length > 72 || /[\u0000\p{Cs}]/u.test(password)) {
    return 'Mật khẩu quá dài hoặc chứa ký tự không được hỗ trợ.'
  }
  // Python str.isspace() also recognizes four legacy separators.
  if (!/\p{L}/u.test(password) || !/[^\p{L}\p{White_Space}\u001C-\u001F]/u.test(password)) {
    return 'Mật khẩu phải có chữ cái và ít nhất một ký tự khác ngoài khoảng trắng.'
  }
  return ''
}

export function confirmationError(password, confirmation) {
  return password === confirmation ? '' : 'Mật khẩu xác nhận chưa khớp.'
}

export function changedPasswordError(current, next, commercial) {
  if (commercial) return newPasswordError(next) || (current === next ? 'Mật khẩu mới cần khác mật khẩu hiện tại.' : '')
  return next.length < 6 ? 'Mật khẩu mới cần có ít nhất 6 ký tự.' : ''
}
