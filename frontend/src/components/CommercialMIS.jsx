import { useState } from 'react'
import { api } from '../services/api'

const METRICS = [
  ['orders', 'Đơn đã đặt'], ['ordering_customers', 'Khách đã đặt đơn'], ['new_customer_accounts', 'Tài khoản khách mới'],
  ['repeat_buyers_in_period', 'Khách đặt nhiều đơn trong kỳ'], ['captured_payment_orders', 'Đơn đã ghi nhận thanh toán'],
  ['cancelled_orders', 'Đơn đã hủy'], ['new_customer_accounts_with_paid_order', 'Khách mới có đơn đã thanh toán trong kỳ'],
  ['paid_order_pct', 'Tỷ lệ đơn đặt đã thanh toán'], ['new_customer_paid_pct', 'Tỷ lệ khách mới có đơn đã thanh toán'],
  ['placed_order_value_vnd', 'Tổng giá trị đơn đã đặt'], ['gross_external_collections_vnd', 'Tiền thu COD và payOS trước hoàn'],
  ['completed_wallet_refunds_vnd', 'Tiền hoàn qua ví'], ['unexpired_available_batch_units_now', 'Tồn lô còn hạn hiện tại'],
  ['external_refunds_vnd', 'Hoàn tiền ngoài ví theo sổ đối soát'],
  ['net_collected_after_external_refunds_vnd', 'Tiền thu sau hoàn ngoài ví'],
  ['reported_cod_cash_vnd', 'COD báo cáo đã thu'], ['reconciled_cod_cash_vnd', 'COD đã duyệt đối soát'],
  ['sla_deliveries_evaluated', 'Kiện đã giao có SLA'], ['deliveries_within_sla', 'Kiện giao đúng SLA'],
  ['sla_on_time_pct', 'Tỷ lệ giao đúng SLA'],
  ['reviews_submitted', 'Lượt gửi đánh giá'], ['avg_submitted_rating', 'Điểm đánh giá trung bình'],
  ['ai_advised_customers', 'Khách nhận tư vấn có sản phẩm'],
  ['ai_advised_customers_with_paid_order_within_7d', 'Khách đã thanh toán trong 7 ngày sau tư vấn'],
  ['ai_gemini_advice_queries', 'Lượt tư vấn dùng Gemini'],
  ['ai_advised_customer_paid_pct', 'Tỷ lệ khách đã thanh toán trong 7 ngày sau tư vấn'],
]

const BREAKDOWNS = [
  ['orders_by_day', 'Đơn theo ngày', 'date', 'orders'],
  ['seller_parcels', 'Kiện theo Seller', 'seller_id', 'parcels'],
  ['top_products', 'Sản phẩm giao và thanh toán đủ', 'product_id', 'units'],
  ['driver_deliveries', 'Kiện đã giao theo Driver', 'driver_id', 'deliveries'],
]

const SOURCE_LABELS = {
  TEST: 'TEST', LIVE_OWNER_PILOT: 'LIVE OWNER PILOT', LIVE_CUSTOMER: 'LIVE CUSTOMER',
  LIVE_UNATTRIBUTED: 'LIVE · chưa rõ nguồn',
}

export default function CommercialMIS() {
  const [start, setStart] = useState('')
  const [end, setEnd] = useState('')
  const [report, setReport] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const load = async event => {
    event.preventDefault()
    setBusy(true)
    setError('')
    setReport(null)
    try { setReport(await api.commercialMIS(start, end)) }
    catch { setError('Không thể tải báo cáo. Kiểm tra khoảng ngày từ 1 đến 93 ngày và quyền Admin.') }
    finally { setBusy(false) }
  }

  const download = async () => {
    setBusy(true)
    setError('')
    try {
      const blob = await api.commercialMISCSV(report.from, report.to_exclusive)
      const url = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = 'commercial-mis.csv'
      anchor.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch { setError('Không thể xuất báo cáo CSV.') }
    finally { setBusy(false) }
  }

  return <section className="admin-card" aria-labelledby="commercial-mis-title">
    <div className="admin-card-header"><h2 id="commercial-mis-title">MIS thương mại</h2></div>
    <div className="admin-card-body">
      <form onSubmit={load}>
        <label>Ngày bắt đầu (giờ Việt Nam) <input type="date" required value={start} onChange={event => setStart(event.target.value)} /></label>{' '}
        <label>Ngày kết thúc (không gồm) <input type="date" required value={end} onChange={event => setEnd(event.target.value)} /></label>{' '}
        <button type="submit" className="admin-btn admin-btn-primary" disabled={busy}>Xem báo cáo</button>
      </form>
      {error && <p role="alert">{error}</p>}
      {busy && <p role="status">Đang xử lý…</p>}
      {report && <>
        <p>{report.data_mode} · {report.from} đến trước {report.to_exclusive} (giờ Việt Nam)</p>
        {report.orders_by_source?.length > 0 && <section aria-label="Nguồn đơn và tiền thu">
          <h3>Nguồn đơn và tiền thu COD/payOS</h3>
          <ul>{report.orders_by_source.map(row => <li key={row.source}>
            <strong>{SOURCE_LABELS[row.source] ?? row.source}</strong> · {row.orders} đơn · Thu trước hoàn {Number(row.gross_external_collections_vnd).toLocaleString('vi-VN')} ₫
          </li>)}</ul>
        </section>}
        <dl>{METRICS.map(([key, label]) => <div key={key}>
          <dt>{label}</dt><dd>{report.metrics[key] == null ? '—' : <>{Number(report.metrics[key]).toLocaleString('vi-VN')}{key.endsWith('_vnd') ? ' ₫' : key.endsWith('_pct') ? '%' : ''}</>}</dd>
        </div>)}</dl>
        {BREAKDOWNS.map(([key, label, dimension, metric]) => report[key].length > 0 && <details key={key}>
          <summary>{label}</summary>
          <ul>{report[key].map(row => <li key={row[dimension]}>{row[dimension]} · {row[metric]}</li>)}</ul>
        </details>)}
        <button type="button" className="admin-btn admin-btn-secondary" disabled={busy} onClick={download}>Xuất CSV</button>
      </>}
    </div>
  </section>
}
