import { useEffect, useState } from 'react'
import { CalendarDays, Download, TrendingUp } from 'lucide-react'
import { api } from '../services/api'
import './financialMIS.css'

const money = value => new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND', maximumFractionDigits: 0 }).format(Number(value || 0))
const number = value => new Intl.NumberFormat('vi-VN').format(Number(value || 0))
const today = () => { const d = new Date(); d.setDate(d.getDate() + 1); return d.toISOString().slice(0, 10) }
const monthAgo = () => { const d = new Date(); d.setDate(d.getDate() - 30); return d.toISOString().slice(0, 10) }
const download = blob => { const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = 'ai-flower-mis-doanh-thu-seller.csv'; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000) }

export default function SellerFinanceMIS() {
  const [filters, setFilters] = useState({ start: monthAgo(), end: today(), shop_id: '', bucket: 'day' })
  const [data, setData] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [exporting, setExporting] = useState(false)
  const load = async next => {
    setBusy(true); setError('')
    try { setData(await api.sellerFinanceMIS(next)) }
    catch (err) { setError(err.message || 'Không tải được báo cáo doanh thu.') }
    finally { setBusy(false) }
  }
  useEffect(() => { load(filters) }, [])
  const set = key => event => setFilters(current => ({ ...current, [key]: event.target.value }))
  const apply = event => { event.preventDefault(); load(filters) }
  const exportCSV = async () => {
    setExporting(true); setError('')
    try { download(await api.sellerFinanceMISCSV(filters)) }
    catch (err) { setError(err.message || 'Không xuất được CSV.') }
    finally { setExporting(false) }
  }
  const rows = data?.rows || []
  const summary = data?.summary || {}
  const max = Math.max(1, ...(data?.trends || []).flatMap(row => [Number(row.gmv_vnd), Number(row.seller_net_vnd)]))
  return <section className="sellerFinanceMIS" aria-label="Báo cáo MIS doanh thu Seller" aria-busy={busy}>
    <header className="sellerFinanceMISHead"><div><span><TrendingUp size={19}/></span><div><h3>MIS doanh thu cửa hàng</h3><p>Doanh số kỳ báo cáo, quyết toán và sản phẩm bán chạy.</p></div></div>
      <button className="secondary smallBtn" type="button" disabled={!data || exporting || busy} onClick={exportCSV}><Download size={15}/>{exporting ? 'Đang xuất…' : 'Xuất CSV'}</button></header>
    <form className="sellerFinanceMISFilters" onSubmit={apply}>
      <label><span><CalendarDays size={14}/> Từ ngày</span><input type="date" value={filters.start} onChange={set('start')} required/></label>
      <label><span><CalendarDays size={14}/> Đến trước</span><input type="date" value={filters.end} onChange={set('end')} required/></label>
      <label><span>Cửa hàng của tôi</span><select value={filters.shop_id} onChange={set('shop_id')}><option value="">Tất cả cửa hàng</option>{data?.shops?.map(shop => <option key={shop.shop_id} value={shop.shop_id}>{shop.shop_name}</option>)}</select></label>
      <label><span>Thời gian</span><select value={filters.bucket} onChange={set('bucket')}><option value="day">Ngày</option><option value="week">Tuần</option><option value="month">Tháng</option></select></label>
      <button className="secondary smallBtn" disabled={busy}>{busy ? 'Đang tải…' : 'Cập nhật'}</button>
    </form>
    {error && <p className="sellerFinanceMISError" role="alert">{error}</p>}
    {busy && <p role="status">Đang tổng hợp dữ liệu doanh thu…</p>}
    {data && <>
      <div className="sellerFinanceMISGrid">
        <article><small>Doanh số tiền hàng</small><strong>{money(summary.gmv_vnd)}</strong><span>{number(summary.orders)} đơn · {number(summary.parcels)} kiện</span></article>
        <article><small>Doanh số sau giảm giá và hoàn</small><strong>{money(summary.sales_after_refunds_vnd)}</strong><span>Tiền hàng trừ giảm giá và hoàn đã áp dụng</span></article>
        <article><small>Số sản phẩm bán</small><strong>{number(summary.products_sold)}</strong><span>Toàn bộ OrderItem đủ điều kiện, không chỉ 20 sản phẩm đứng đầu</span></article>
        <article><small>Hoa hồng</small><strong>{money(summary.commission_vnd)}</strong><span>Số đã quyết toán và số phân bổ trên kiện chờ</span></article>
        <article><small>Phí giao / chi phí giao</small><strong>{money(summary.shipping_revenue_vnd)}</strong><span>Chi phí đã xác minh: {money(summary.shipping_cost_verified_vnd)}</span></article>
        <article><small>Giảm giá</small><strong>{money(summary.discounts_vnd)}</strong><span>Phân bổ theo tỷ trọng tiền hàng</span></article>
        <article><small>Hoàn tiền</small><strong>{money(summary.refunds_vnd)}</strong><span>FinancialCase đã áp dụng</span></article>
        <article><small>Doanh thu thuần Seller</small><strong>{money(summary.seller_revenue_settled_vnd)}</strong><span>Đã xác minh quyết toán</span></article>
        <article><small>Chờ quyết toán</small><strong>{money(summary.seller_revenue_pending_estimate_vnd)}</strong><span>Ước tính, chưa ghi nhận là tiền khả dụng</span></article>
        <article><small>Nhận ngoài nền tảng</small><strong>{money(data.wallet.recognized_outside_platform)}</strong><span>COD đã đối soát trực tiếp theo sổ</span></article>
        <article><small>Khả dụng trong ví doanh thu</small><strong>{money(data.wallet.available)}</strong><span>Ảnh chụp số dư hiện tại</span></article>
        <article><small>Đang giữ / đã rút</small><strong>{money(data.wallet.reserved)} / {money(data.wallet.withdrawn)}</strong><span>Rút tiền không tính là chi phí hay doanh số</span></article>
        <article><small>Công nợ</small><strong>{money(Number(data.wallet.refund_debt || 0) + Number(data.wallet.commission_debt || 0))}</strong><span>Hoàn {money(data.wallet.refund_debt)} · hoa hồng {money(data.wallet.commission_debt)}</span></article>
        <article><small>Tiền nạp ví payOS</small><strong>{money(data.wallet.funding_excluded_from_revenue_vnd)}</strong><span>Tách riêng, không cộng vào doanh thu bán hàng</span></article>
      </div>
      <section className="sellerFinanceMISCard"><h4>Doanh số tiền hàng và doanh thu thuần theo kỳ</h4><p className="financeMISLegend"><span>Tiền hàng</span><span>Doanh thu Seller</span></p><div className="sellerFinanceMISChart">{data.trends.length ? data.trends.map(row => <div className="sellerFinanceMISChartGroup" key={row.date} title={`${row.date}: GMV ${money(row.gmv_vnd)} · Thuần ${money(row.seller_net_vnd)}`}><span className="gmv" style={{ height: `${Math.max(3, Number(row.gmv_vnd) / max * 100)}%` }}/><span className="net" style={{ height: `${Math.max(3, Number(row.seller_net_vnd) / max * 100)}%` }}/><small>{row.date}</small></div>) : <p>Chưa có dữ liệu trong kỳ.</p>}</div></section>
      <section className="sellerFinanceMISCard"><h4>Sản phẩm bán chạy</h4>{data.top_products.length ? <div className="sellerFinanceMISTable"><table><thead><tr><th>Sản phẩm</th><th>Số lượng</th><th>Doanh số</th></tr></thead><tbody>{data.top_products.map(row => <tr key={row.product_id}><td>{row.product_name}</td><td>{number(row.units)}</td><td>{money(row.sales_vnd)}</td></tr>)}</tbody></table></div> : <p>Chưa có sản phẩm bán trong kỳ.</p>}</section>
      <section className="sellerFinanceMISCard"><h4>Doanh thu và quyết toán theo đơn hàng</h4><div className="sellerFinanceMISTable"><table><thead><tr><th>Đơn / kiện</th><th>Cửa hàng</th><th>Trạng thái</th><th>Phương thức</th><th>Tiền hàng</th><th>Hoa hồng</th><th>Phí giao</th><th>Giảm giá</th><th>Hoàn tiền</th><th>Doanh thu Seller</th><th>Quyết toán</th></tr></thead><tbody>
        {rows.map(row => <tr key={row.seller_order_id}><td><b>{row.order_code}</b><small>Kiện #{row.seller_order_id} · {row.created_at?.slice(0,10)}</small></td><td>{row.shop_name}</td><td>{row.parcel_status}</td><td>{row.payment_method}</td><td>{money(row.goods_vnd)}</td><td>{money(row.commission_vnd)}</td><td>{money(row.shipping_charge_vnd)}<small>Chi phí: {row.shipping_cost_vnd == null ? 'chưa xác minh' : money(row.shipping_cost_vnd)}</small></td><td>{money(row.discount_vnd)}</td><td>{money(row.refund_vnd)}</td><td>{money(row.seller_revenue_vnd)}{row.seller_revenue_estimated && <small>Ước tính</small>}</td><td>{row.settlement_status === 'SETTLED' ? 'Đã quyết toán' : 'Chờ quyết toán'}</td></tr>)}
        {!rows.length && <tr><td colSpan="11">Không có giao dịch phù hợp bộ lọc.</td></tr>}
      </tbody></table></div></section>
      <nav className="sellerFinanceMISActions" aria-label="Tác vụ doanh thu"><a href="#seller-revenue-wallet">Mở Ví doanh thu</a><a href="#seller-withdrawal-request">Đến yêu cầu rút tiền</a></nav>
    </>}
  </section>
}
