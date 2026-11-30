import { useEffect, useState } from 'react'
import { CalendarDays, Download, TrendingUp } from 'lucide-react'
import { api } from '../services/api'
import './financialMIS.css'

import { BasisFilter, ParcelTable, ReportMeta, RevenueStages, TrendChart, money, vnPeriod } from './FinanceMISParts'

const number = value => new Intl.NumberFormat('vi-VN').format(Number(value || 0))
const download = blob => { const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = 'ai-flower-mis-doanh-thu-seller.csv'; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000) }

export default function SellerFinanceMIS() {
  const [filters, setFilters] = useState({ ...vnPeriod(30), date_basis: "created", shop_id: '', bucket: 'day' })
  const [applied, setApplied] = useState(null)
  const [data, setData] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [exporting, setExporting] = useState(false)
  const load = async next => {
    setBusy(true); setError('')
    try { setData(await api.sellerFinanceMIS(next)); setApplied(next) }
    catch (err) { setError(err.message || 'Không tải được báo cáo doanh thu.') }
    finally { setBusy(false) }
  }
  useEffect(() => { load(filters) }, [])
  const set = key => event => setFilters(current => ({ ...current, [key]: event.target.value }))
  const apply = event => { event.preventDefault(); load(filters) }
  const exportCSV = async () => {
    setExporting(true); setError('')
    try { download(await api.sellerFinanceMISCSV(applied)) }
    catch (err) { setError(err.message || 'Không xuất được CSV.') }
    finally { setExporting(false) }
  }
  const rows = data?.rows || []
  const summary = data?.summary || {}
  return <section className="sellerFinanceMIS" aria-label="Báo cáo MIS doanh thu Seller" aria-busy={busy}>
    <header className="sellerFinanceMISHead"><div><span><TrendingUp size={19}/></span><div><h3>MIS doanh thu cửa hàng</h3><p>Doanh số kỳ báo cáo, quyết toán và sản phẩm bán chạy.</p></div></div>
      <button className="secondary smallBtn" type="button" disabled={!data || exporting || busy} onClick={exportCSV}><Download size={15}/>{exporting ? 'Đang xuất…' : 'Xuất CSV'}</button></header>
    <form className="sellerFinanceMISFilters" onSubmit={apply}>
      <label><span><CalendarDays size={14}/> Từ ngày</span><input type="date" value={filters.start} onChange={set('start')} required/></label>
      <label><span><CalendarDays size={14}/> Đến trước</span><input type="date" value={filters.end} onChange={set('end')} required/></label>
      <label><span>Cửa hàng của tôi</span><select value={filters.shop_id} onChange={set('shop_id')}><option value="">Tất cả cửa hàng</option>{data?.shops?.map(shop => <option key={shop.shop_id} value={shop.shop_id}>{shop.shop_name}</option>)}</select></label>
      <label><span>Thời gian</span><select value={filters.bucket} onChange={set('bucket')}><option value="day">Ngày</option><option value="week">Tuần</option><option value="month">Tháng</option></select></label>
      <BasisFilter value={filters.date_basis} onChange={set("date_basis")}/>
      <button className="secondary smallBtn" disabled={busy}>{busy ? 'Đang tải…' : 'Cập nhật'}</button>
    </form>
    <ReportMeta data={data} quick={period => { const next = { ...filters, ...period }; setFilters(next); load(next) }}/>
    {error && <p className="sellerFinanceMISError" role="alert">{error}</p>}
    {busy && <p role="status">Đang tổng hợp dữ liệu doanh thu…</p>}
    {data && <>
      <div className="sellerFinanceMISGrid">
        <article><small>Doanh số tiền hàng</small><strong>{money(summary.gmv_vnd)}</strong><span>{number(summary.orders)} đơn · {number(summary.parcels)} kiện</span></article>
        <article><small>Doanh số sau giảm giá và hoàn</small><strong>{money(summary.sales_after_refunds_vnd)}</strong><span>Tiền hàng đã tính giảm giá, trừ phần hoàn tiền hàng</span></article>
        <article><small>Số sản phẩm bán</small><strong>{number(summary.products_sold)}</strong><span>Kiện đã giao, thanh toán đủ, không có hoàn tiền hàng</span></article>
        <article><small>Hoa hồng đã quyết toán</small><strong>{money(summary.commission_settled_vnd)}</strong><span>Dự kiến {money(summary.commission_expected_vnd)}</span></article>
        <article><small>Phí giao / chi phí giao</small><strong>{money(summary.shipping_revenue_vnd)}</strong><span>Chi phí đã xác minh: {money(summary.shipping_cost_verified_vnd)}</span></article>
        <article><small>Giảm giá</small><strong>{money(summary.discounts_vnd)}</strong><span>Phần giảm giá chưa nằm trong tiền hàng</span></article>
        <article><small>Hoàn tiền</small><strong>{money(summary.refunds_vnd)}</strong><span>Tổng hoàn đã áp dụng</span></article>
        <article><small>Doanh thu thuần Seller</small><strong>{money(summary.seller_revenue_settled_vnd)}</strong><span>Đã xác minh quyết toán</span></article>
        <article><small>Chờ quyết toán</small><strong>{money(summary.seller_revenue_pending_estimate_vnd)}</strong><span>Ước tính, chưa ghi nhận là tiền khả dụng</span></article>
        <article><small>Nhận ngoài nền tảng</small><strong>{money(data.wallet.recognized_outside_platform)}</strong><span>COD đã đối soát trực tiếp theo sổ</span></article>
        <article><small>Khả dụng trong ví doanh thu</small><strong>{money(data.wallet.available)}</strong><span>Ảnh chụp số dư hiện tại</span></article>
        <article><small>Đang giữ / đã rút</small><strong>{money(data.wallet.reserved)} / {money(data.wallet.withdrawn)}</strong><span>Rút tiền không tính là chi phí hay doanh số</span></article>
        <article><small>Công nợ</small><strong>{money(Number(data.wallet.refund_debt || 0) + Number(data.wallet.commission_debt || 0))}</strong><span>Hoàn {money(data.wallet.refund_debt)} · hoa hồng {money(data.wallet.commission_debt)}</span></article>
        <article><small>Tiền nạp ví payOS</small><strong>{money(data.wallet.funding_excluded_from_revenue_vnd)}</strong><span>Tách riêng, không cộng vào doanh thu bán hàng</span></article>
      </div>
      <section className="sellerFinanceMISCard"><h4>Doanh thu theo giai đoạn</h4><RevenueStages summary={summary}/></section>
      <section className="sellerFinanceMISCard"><h4>Doanh số và doanh thu đã quyết toán</h4>
        <TrendChart rows={data.trends} series={[[ 'gmv_vnd', 'Tiền hàng'], ['seller_net_vnd', 'Doanh thu đã quyết toán']]}
          summary={summary} previous={data.previous_summary}/>
      </section>
      <section className="sellerFinanceMISCard"><h4>Sản phẩm bán chạy</h4>{data.top_products.length ? <div className="sellerFinanceMISTable"><table><thead><tr><th>Sản phẩm</th><th>Số lượng</th><th>Doanh số</th></tr></thead><tbody>{data.top_products.map(row => <tr key={row.product_id}><td>{row.product_name}</td><td>{number(row.units)}</td><td>{money(row.sales_vnd)}</td></tr>)}</tbody></table></div> : <p>Chưa có sản phẩm bán trong kỳ.</p>}</section>
      <section className="sellerFinanceMISCard"><h4>Doanh thu và quyết toán theo kiện</h4><ParcelTable rows={rows}/></section>
      <nav className="sellerFinanceMISActions" aria-label="Tác vụ doanh thu"><a href="#seller-revenue-wallet">Mở Ví doanh thu</a><a href="#seller-withdrawal-request">Đến yêu cầu rút tiền</a></nav>
    </>}
  </section>
}
