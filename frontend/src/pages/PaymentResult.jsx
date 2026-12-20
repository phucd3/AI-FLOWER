import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api } from '../services/api'
import { qrSvgPath } from '../utils/qrSvg'
import PayOSPaymentDetails from '../components/PayOSPaymentDetails'

function payosOrderAmountNotice(amount) {
  const limit = Number(amount).toLocaleString('vi-VN')
  return `Đơn này nằm ngoài phạm vi payOS thử nghiệm (${limit} ₫). Nếu đã chuyển tiền, hãy giữ chứng từ và liên hệ hỗ trợ để đối soát đơn này.`
}

const labels = {
  PENDING: ['Đang chờ thanh toán', 'Hãy kiểm tra lại trước khi thanh toán lần nữa.'],
  UNPAID: ['Chưa thanh toán', 'Nếu chọn COD, hãy thanh toán khi nhận đơn hàng.'],
  PAID: ['Đã thanh toán', 'Hệ thống đã xác nhận thanh toán cho đơn hàng.'],
  FAILED: ['Thanh toán thất bại', 'Kiểm tra chi tiết đơn hàng trước khi thử lại.'],
  CANCELLED: ['Đã hủy thanh toán', 'Xem chi tiết đơn hàng để kiểm tra các bước tiếp theo.'],
  EXPIRED: ['Thanh toán hết hạn', 'Kiểm tra chi tiết đơn hàng trước khi tạo thanh toán mới.'],
  REFUNDED: ['Đã hoàn tiền', 'Giao dịch đã được hoàn tiền.'],
  PARTIALLY_REFUNDED: ['Đã hoàn một phần', 'Xem chi tiết đơn hàng để kiểm tra khoản hoàn.'],
  UNKNOWN: ['Chưa xác định được kết quả', 'Kiểm tra lại sau. Nếu tài khoản đã bị trừ tiền, hãy liên hệ hỗ trợ trước khi thử lần nữa.'],
}

const demoLabels = {
  PENDING: 'Đang chờ kết quả mô phỏng',
  SUCCESS: 'Thanh toán mô phỏng thành công',
  FAILED: 'Thanh toán mô phỏng thất bại',
  CANCELED: 'Đã hủy thanh toán mô phỏng',
}

const vietnamTime = new Intl.DateTimeFormat('vi-VN', {
  dateStyle: 'short', timeStyle: 'short', timeZone: 'Asia/Ho_Chi_Minh',
})

export default function PaymentResult() {
  const { id } = useParams()
  const [revision, refresh] = useState(0)
  const [result, setResult] = useState(null)
  const [creating, setCreating] = useState(false)
  const [expiredLink, setExpiredLink] = useState(null)
  const requestInFlight = useRef(false)
  const current = result?.id === id && result?.revision === revision ? result : null

  useEffect(() => {
    let active = true
    const orderId = encodeURIComponent(id)
    api.order(orderId).then(async order => {
      const payos = order.payment?.method === 'PAYOS' ? await api.payosStatus(orderId).catch(() => ({ status: 'UNKNOWN', can_create: false })) : null
      const demo = order.payment?.method === 'DEMO' ? await api.demoPaymentStatus(orderId) : null
      if (active) setResult({ id, revision, order, payos, demo })
    }).catch(error => {
      if (active) setResult({ id, revision, loadError: [401, 403, 404].includes(error.status) ? 'not_found' : 'retry' })
    })
    return () => { active = false }
  }, [id, revision])

  const createLink = async () => {
    if (!current?.payos?.can_create || requestInFlight.current) return
    requestInFlight.current = true
    setCreating(true)
    try {
      const payos = await api.createPayosLink(encodeURIComponent(id))
      setResult(previous => previous === current ? { ...previous, payos, linkError: null } : previous)
    } catch (error) {
      const linkError = error.message === 'PAYOS_PILOT_REAPPROVAL_REQUIRED'
        ? 'Báo giá đã hết hạn hoặc có thay đổi. Cần chủ dự án duyệt lại trước khi tạo link.'
        : error.message === 'PAYOS_PILOT_EXACT_AMOUNT_REQUIRED'
        ? payosOrderAmountNotice(error.minimumPayableVnd)
        : error.status === 409 ? 'Khung giao không còn phù hợp. Hãy kiểm tra chi tiết đơn hàng.'
          : 'Chưa lấy được link VietQR. Hãy kiểm tra lại trạng thái.'
      setResult(previous => previous === current ? { ...previous, payos: { status: 'UNKNOWN', can_create: false }, linkError } : previous)
    } finally {
      requestInFlight.current = false
      setCreating(false)
    }
  }

  const finishDemo = async outcome => {
    if (current?.demo?.status !== 'PENDING' || requestInFlight.current) return
    requestInFlight.current = true
    setCreating(true)
    try {
      const demo = await api.finishDemoPayment(encodeURIComponent(id), outcome)
      setResult(previous => previous === current ? { ...previous, demo, linkError: null } : previous)
    } catch (error) {
      setResult(previous => previous === current ? { ...previous, linkError: 'Chưa xác nhận được kết quả mô phỏng. Hãy kiểm tra lại.' } : previous)
    } finally {
      requestInFlight.current = false
      setCreating(false)
    }
  }

  const status = current?.payos?.status ?? current?.order?.payment_status
  const expiresAt = current?.payos?.expires_at
  const expiry = expiresAt ? Date.parse(expiresAt) : NaN
  const deadlineReached = Number.isFinite(expiry) && (expiredLink === expiresAt || expiry <= Date.now())
  useEffect(() => {
    const delay = expiry - Date.now()
    if (!Number.isFinite(delay)) return
    const timer = setTimeout(() => setExpiredLink(expiresAt), Math.max(0, delay))
    return () => clearTimeout(timer)
  }, [expiresAt, expiry])

  const hostedUrl = deadlineReached ? null : current?.payos?.checkout_url
  const qrCode = status === 'PENDING' && !deadlineReached && typeof current?.payos?.qr_payload === 'string'
    ? qrSvgPath(current.payos.qr_payload)
    : null
  const [title, description] = current?.payos && status === 'UNPAID'
    ? [labels.UNPAID[0], 'Tạo link VietQR để thanh toán đơn hàng qua payOS.']
    : (Object.hasOwn(labels, status) ? labels[status] : labels.UNKNOWN)
  return <main className="page">
    <div className="pageHeader"><h1>Kết quả thanh toán</h1></div>
    <section className="formCard">
      <div role="status">
        {!current ? <p>Đang kiểm tra thanh toán…</p> : current.loadError === 'not_found' ? <p>Không tìm thấy đơn hàng của bạn.</p>
          : current.loadError ? <p>Chưa tải được thông tin đơn hàng. Hãy kiểm tra lại.</p> : <>
          {current.order?.order_code && <p>Đơn {current.order.order_code}</p>}
          {current.payos?.pilot_reapproval_required && <p>Báo giá đã hết hạn hoặc có thay đổi. Cần chủ dự án duyệt lại trước khi tạo link.</p>}
          {current.payos && current.order?.total_amount != null && <p>
            Số tiền <strong>{Number(current.order.total_amount).toLocaleString('vi-VN')} ₫</strong>
          </p>}
          {current.demo ? <>
            <h2>{demoLabels[current.demo.status] || 'Đang kiểm tra thanh toán mô phỏng'}</h2>
            <p>Giao dịch thử nghiệm. Không có tiền được chuyển.</p>
          </> : <><h2>{title}</h2><p>{description}</p></>}
          {current.payos && status === 'PENDING' && <p>Nếu đã chuyển khoản, hãy kiểm tra lại trạng thái và liên hệ hỗ trợ nếu tiền đã bị trừ mà đơn vẫn đang chờ.</p>}
          {status === 'PENDING' && Number.isFinite(expiry) && <p>
            {deadlineReached ? 'Mã VietQR đã đến hạn. Hãy kiểm tra lại trạng thái.' : <>
              Thanh toán trước <time dateTime={expiresAt}>{vietnamTime.format(expiry)} (giờ Việt Nam)</time>
            </>}
          </p>}
          {current.payos?.pilot_amount_required_vnd > 0 && <p>{payosOrderAmountNotice(current.payos.pilot_amount_required_vnd)}</p>}
          {current.payos?.routing_review && <p>Đơn hàng đang chờ xác minh lại điểm giao nhận. Bộ phận vận hành sẽ kiểm tra trước khi phân công tài xế.</p>}
        </>}
      </div>
      {qrCode && <div style={{ margin: '16px 0', padding: 20, borderRadius: 14, background: '#fff', border: '1px solid var(--c-border)', textAlign: 'center', maxWidth: 320 }}>
        <p style={{ margin: '0 0 10px', fontWeight: 700, color: 'var(--c-botanical)' }}>Quét mã VietQR bằng ứng dụng ngân hàng</p>
        <svg viewBox={`0 0 ${qrCode.viewBoxSize} ${qrCode.viewBoxSize}`} width="272" height="272" role="img" shapeRendering="crispEdges"
          aria-label={`Mã VietQR thanh toán đơn ${current?.order?.order_code || id}`} style={{ display: 'block', margin: '0 auto', maxWidth: '100%', height: 'auto', background: '#fff' }}>
          <rect width={qrCode.viewBoxSize} height={qrCode.viewBoxSize} fill="#fff" />
          <path d={qrCode.path} fill="#000" />
        </svg>
      </div>}
      <PayOSPaymentDetails key={current?.payos?.transaction_code || id} payment={deadlineReached
        ? { ...current.payos, qr_payload: null, checkout_url: null }
        : current?.payos} />
      <div className="quick">
        {current?.demo?.status === 'PENDING' && <>
          <button type="button" className="primary" disabled={creating} onClick={() => finishDemo('SUCCESS')}>Mô phỏng thành công</button>
          <button type="button" className="ghost" disabled={creating} onClick={() => finishDemo('FAILED')}>Mô phỏng thất bại</button>
          <button type="button" className="ghost" disabled={creating} onClick={() => finishDemo('CANCELED')}>Hủy thanh toán mô phỏng</button>
        </>}
        {current?.payos?.can_create && ['PENDING', 'UNPAID'].includes(status) && <button type="button" className="primary" disabled={creating} onClick={createLink}>{creating ? 'Đang lấy link VietQR…' : 'Tạo link VietQR'}</button>}
        {status === 'PENDING' && typeof hostedUrl === 'string' && /^https:\/\/pay\.payos\.vn\/web\/[a-f0-9]{32}$/i.test(hostedUrl) && <a className="primary" href={hostedUrl} referrerPolicy="no-referrer">Mở trang thanh toán payOS</a>}
        <button type="button" className="ghost" disabled={!current || current.loadError === 'not_found' || creating} onClick={() => refresh(value => value + 1)}>Kiểm tra lại</button>
        {current?.order ? <Link className="ghost" to={`/orders/${encodeURIComponent(id)}`}>Chi tiết đơn hàng</Link> : <Link className="ghost" to="/orders">Đơn hàng của tôi</Link>}
      </div>
      {current?.linkError && <p role="alert">{current.linkError}</p>}
    </section>
  </main>
}
