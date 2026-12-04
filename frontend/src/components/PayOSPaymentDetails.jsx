import { useState } from 'react'

export default function PayOSPaymentDetails({ payment }) {
  const [feedback, setFeedback] = useState('')
  const code = payment?.transaction_code
  const description = payment?.transfer_description
  const hasLink = payment?.qr_payload || payment?.checkout_url
  if (!code && !description && !hasLink) return null
  async function copy() {
    try {
      await navigator.clipboard.writeText(code)
      setFeedback('Đã sao chép mã giao dịch.')
    } catch {
      setFeedback('Hãy chọn và sao chép mã giao dịch.')
    }
  }
  return <div>
    {code && <p>Mã tra cứu nội bộ <strong>{code}</strong>{' '}
      <button type="button" className="secondary smallBtn" onClick={copy}>Sao chép mã</button></p>}
    {description && <p>Nội dung trong VietQR <strong>{description}</strong></p>}
    {hasLink && <p>Dùng đúng VietQR đã cấp và giữ nguyên nội dung chuyển khoản.</p>}
    {feedback && <p role="status">{feedback}</p>}
  </div>
}
