import { useState } from 'react'
import { BarChart3, CalendarDays, Download, Search, FileText } from 'lucide-react'
import { api } from '../services/api'

const METRICS = [
  ['orders', 'Đơn đã đặt'], ['ordering_customers', 'Khách đã đặt đơn'], ['new_customer_accounts', 'Tài khoản khách mới'],
  ['repeat_buyers_in_period', 'Khách đặt nhiều đơn trong kỳ'], ['captured_payment_orders', 'Đơn đã ghi nhận thanh toán'],
  ['cancelled_orders', 'Đơn đã hủy'], ['new_customer_accounts_with_paid_order', 'Khách mới có đơn đã thanh toán trong kỳ'],
  ['paid_order_pct', 'Tỷ lệ đơn đặt đã thanh toán'], ['new_customer_paid_pct', 'Tỷ lệ khách mới có đơn đã thanh toán'],
  ['placed_order_value_vnd', 'Tổng giá trị đơn đã đặt'], ['gross_external_collections_vnd', 'Tiền thu COD và payOS trước hoàn'],
  ['completed_wallet_refunds_vnd', 'Tiền hoàn qua ví'], ['unexpired_available_batch_units_now', 'Tồn lô còn hạn hiện tại'],
  ['customer_payos_wallet_funding_vnd', 'Customer nạp ví qua payOS'],
  ['seller_payos_wallet_funding_vnd', 'Seller nạp ví qua payOS'],
  ['driver_prepaid_credits_vnd', 'Ghi có ví tài xế từ đơn trả trước'],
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

const number = new Intl.NumberFormat('vi-VN')
const currency = new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND' })

function MetricChart({ title, rows, metric, format }) {
  const displayRows = rows.filter(row => row[metric] != null && Number.isFinite(Number(row[metric])))
  const max = Math.max(0, ...displayRows.map(row => Number(row[metric])))
  return <section className="mis-chart" aria-label={title}>
    <h4>{title}</h4>
    {displayRows.length ? <ul>{displayRows.map(row => {
      const value = Number(row[metric])
      const width = max > 0 ? `${Math.max(0, value) / max * 100}%` : '0%'
      return <li key={row.source}>
        <div className="mis-chart-label"><span>{SOURCE_LABELS[row.source] ?? row.source}</span><strong>{format.format(value)}</strong></div>
        <div className="mis-chart-track" aria-hidden="true"><span style={{ width }} /></div>
      </li>
    })}</ul> : <p className="mis-hint">Chưa có dữ liệu trong kỳ.</p>}
  </section>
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

  return <section className="admin-card commercial-mis" aria-labelledby="commercial-mis-title" aria-busy={busy}>
    <div className="admin-card-header">
      <div className="mis-heading">
        <span className="mis-heading-icon" aria-hidden="true"><BarChart3 size={22} /></span>
        <div><h2 className="admin-card-title" id="commercial-mis-title">MIS thương mại</h2><p className="admin-card-sub">Phân tích đơn hàng, dòng tiền, giao nhận và hiệu quả AI theo kỳ.</p></div>
      </div>
      {report && <button type="button" className="admin-btn admin-btn-secondary mis-action" disabled={busy} onClick={download}><Download size={17} aria-hidden="true" /> Xuất CSV</button>}
    </div>
    <div className="admin-card-body">
      <form className="mis-filter" onSubmit={load}>
        <label className="mis-field"><span><CalendarDays size={15} aria-hidden="true" /> Ngày bắt đầu (giờ Việt Nam)</span><input type="date" required value={start} onChange={event => setStart(event.target.value)} /></label>
        <label className="mis-field"><span><CalendarDays size={15} aria-hidden="true" /> Ngày kết thúc (không gồm)</span><input type="date" required value={end} onChange={event => setEnd(event.target.value)} /></label>
        <button type="submit" className="admin-btn admin-btn-primary mis-action" disabled={busy}><Search size={17} aria-hidden="true" /> {busy ? 'Đang xử lý…' : 'Xem báo cáo'}</button>
        <p className="mis-hint">Chọn khoảng từ 1 đến 93 ngày. Ngày kết thúc không được tính vào báo cáo.</p>
      </form>
      {error && <p className="mis-error" role="alert">{error}</p>}
      {busy && <p className="mis-hint" role="status">Đang xử lý…</p>}
      {!report && !busy && !error && <div className="mis-empty"><FileText size={22} aria-hidden="true" /><div><strong>Chưa chọn kỳ báo cáo</strong><p>Chọn khoảng ngày và bấm Xem báo cáo để phân tích dữ liệu thực tế.</p></div></div>}
      {report && <>
        <div className="mis-report-header"><span className="mis-mode">{report.data_mode}</span><span>{report.from} đến trước {report.to_exclusive} (giờ Việt Nam)</span></div>
        <section className="mis-section" aria-labelledby="mis-charts-title">
          <h3 id="mis-charts-title">Đơn hàng và tiền thu theo nguồn</h3>
          <div className="mis-charts">
            <MetricChart title="Số đơn đã đặt" rows={report.orders_by_source ?? []} metric="orders" format={number} />
            <MetricChart title="Tiền thu COD và payOS trước hoàn" rows={report.orders_by_source ?? []} metric="gross_external_collections_vnd" format={currency} />
          </div>
        </section>
        {[
          ['Đơn hàng và khách hàng', METRICS.slice(0, 10)],
          ['Dòng tiền và đối soát', METRICS.slice(10, 12).concat(METRICS.slice(13, 17))],
          ['Kho hàng, giao nhận và đánh giá', METRICS.slice(12, 13).concat(METRICS.slice(17, 22))],
          ['Hiệu quả tư vấn AI', METRICS.slice(22)],
        ].map(([title, items]) => <section className="mis-section" key={title}><h3>{title}</h3>
          <dl className="mis-metrics">{items.map(([key, label]) => <div className="mis-metric" key={key}>
            <dt>{label}</dt><dd>{report.metrics[key] == null ? '—' : <>{Number(report.metrics[key]).toLocaleString('vi-VN')}{key.endsWith('_vnd') ? ' ₫' : key.endsWith('_pct') ? '%' : ''}</>}</dd>
          </div>)}</dl>
        </section>)}
        <section className="mis-section"><h3>Chi tiết vận hành</h3>
          <div className="mis-breakdowns">{BREAKDOWNS.map(([key, label, dimension, metric]) => <details className="mis-detail" key={key}>
            <summary>{label}</summary>
            {report[key]?.length ? <div className="mis-detail-scroll"><table><thead><tr><th scope="col">Đối tượng</th><th scope="col">Số lượng</th></tr></thead><tbody>{report[key].map(row => <tr key={row[dimension]}><td>{row[dimension]}</td><td>{Number(row[metric]).toLocaleString('vi-VN')}</td></tr>)}</tbody></table></div> : <p className="mis-hint">Chưa có dữ liệu trong kỳ.</p>}
          </details>)}</div>
        </section>
      </>}
    </div>
  </section>
}
