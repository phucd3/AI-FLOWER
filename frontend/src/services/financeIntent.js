// A pending record survives reload. Only a server acknowledgement or a definite
// pre-write rejection may release a key. Never store evidence or bank details.
export function financeIntentSlot(userId, operation) {
  if (!Number.isSafeInteger(userId) || userId <= 0) throw new Error('Cần đăng nhập lại để xác minh tài khoản.')
  return 'flowerai.finance.v1.' + userId + '.' + operation
}

export function pendingFinanceIntent(slot) {
  const value = localStorage.getItem(slot)
  return value === null ? null : JSON.parse(value)
}

export function acknowledgeFinanceIntent(slot, serverKey) {
  if (serverKey && pendingFinanceIntent(slot)?.key === serverKey) localStorage.removeItem(slot)
}

export async function submitFinanceIntent(slot, payload, send, recovery) {
  if (!navigator.locks) throw new Error('Trình duyệt chưa hỗ trợ khóa giao dịch. Vui lòng dùng trình duyệt mới.')
  return navigator.locks.request(slot, { ifAvailable: true }, async lock => {
    if (!lock) throw new Error('Yêu cầu đang được xử lý ở một cửa sổ khác.')
    const prior = pendingFinanceIntent(slot)
    const key = prior?.key || crypto.randomUUID()
    const bytes = new TextEncoder().encode(JSON.stringify([key, payload]))
    const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      byte => byte.toString(16).padStart(2, '0')).join('')
    if (prior && prior.digest !== digest) throw new Error('Kết quả yêu cầu trước chưa xác định. Hãy đối chiếu hoặc gửi lại đúng nội dung ban đầu.')
    localStorage.setItem(slot, JSON.stringify({ key, digest, recovery }))
    try {
      const result = await send(key)
      localStorage.removeItem(slot)
      return result
    } catch (error) {
      if (!prior && (error.beforeWrite || [400, 401, 403, 404, 409, 422, 429].includes(error.status))) {
        localStorage.removeItem(slot)
      } else {
        throw new Error('Chưa xác định kết quả giao dịch. Kiểm tra hồ sơ hoặc gửi lại cùng nội dung để đối chiếu.', { cause: error })
      }
      throw error
    }
  })
}
