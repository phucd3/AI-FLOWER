import { useEffect, useState } from 'react'
import { CalendarDays, Download, TrendingUp } from 'lucide-react'
import { api } from '../services/api'
import './financialMIS.css'
import DeliveryIncident from './DeliveryIncident'

import { BasisFilter, DeliveryKPIs, ParcelTable, ReportMeta, RevenueStages, TrendChart, money, vnPeriod } from './FinanceMISParts'

const number = value => new Intl.NumberFormat('vi-VN').format(Number(value || 0))
const download = blob => { const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = 'ai-flower-mis-doanh-thu-seller.csv'; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000) }

export default function SellerFinanceMIS() {
  const [filters, setFilters] = useState({ ...vnPeriod(7), date_basis: "created", shop_id: '', bucket: 'day' })
  const [incidentParcel, setIncidentParcel] = useState(null)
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
      <DeliveryKPIs summary={summary} onSelect={() => document.getElementById('seller-mis-parcels')?.scrollIntoView({ block: 'start' })}/>
      <div className="sellerFinanceMISGrid">
        <article><small>Doanh số tiền hàng</small><strong>{money(summary.gmv_vnd)}</strong><span>{number(summary.orders)} đơn · {number(summary.parcels)} kiện</span></article>
        <article><small>Doanh số đã thanh toán sau hoàn</small><strong>{money(summary.sales_after_refunds_vnd)}</strong><span>Tiền hàng đã tính giảm giá, trừ phần hoàn tiền hàng</span></article>
        <article><small>Đơn vị bán đã xác định</small><strong>{number(summary.products_sold)}</strong><span>Kiện đã giao, tiền hàng đã xác nhận</span></article>
        <article><small>Hoa hồng đã quyết toán</small><strong>{money(summary.commission_settled_vnd)}</strong><span>Dự kiến {money(summary.commission_expected_vnd)}</span></article>
        <article><small>Phí giao nền tảng / chi phí nền tảng</small><strong>{money(summary.shipping_revenue_vnd)}</strong><span>Chi phí đã xác minh: {money(summary.shipping_cost_verified_vnd)}</span><span>Cước hãng thuộc Nhà bán: {money(summary.carrier_seller_freight_vnd)} · chi phí hãng: {money(summary.carrier_seller_cost_vnd)}</span></article>
        {(Number(summary.platform_shipping_voucher_vnd) > 0 || Number(summary.seller_shipping_voucher_vnd) > 0) &&
          <article><small>Voucher vận chuyển qua hãng</small><strong>{money(summary.carrier_customer_freight_vnd)}</strong>
            <span>Cước khách trả trên kiện đã quyết toán</span>
            <span>Sàn tài trợ {money(summary.platform_shipping_voucher_vnd)} · Shop chịu {money(summary.seller_shipping_voucher_vnd)}</span>
            <span>Cước Shop được hưởng {money(summary.carrier_seller_freight_vnd)} · chi phí hãng {money(summary.carrier_seller_cost_vnd)}</span>
          </article>}
        <article><small>Giảm giá</small><strong>{money(summary.discounts_vnd)}</strong><span>Phần giảm giá chưa nằm trong tiền hàng</span></article>
        <article><small>Hoàn tiền</small><strong>{money(summary.refunds_vnd)}</strong><span>Tổng hoàn đã áp dụng</span></article>
        <article><small>Doanh thu thuần Seller</small><strong>{money(summary.seller_revenue_settled_vnd)}</strong><span>Đã xác minh quyết toán</span></article>
        <article><small>Chờ quyết toán</small><strong>{money(summary.seller_revenue_pending_estimate_vnd)}</strong><span>Ước tính, chưa ghi nhận là tiền khả dụng</span></article>
        <article><small>Doanh thu sau phần hoàn của nhà bán</small><strong>{money(summary.seller_revenue_after_refunds_vnd)}</strong><span>Trên kiện đã quyết toán</span></article>
        <article><small>Giá vốn, chi phí và lợi nhuận</small><strong>Chưa xác định</strong><span>Thiếu giá vốn theo lô và chi phí nhà bán</span></article>
        <article><small>Nhận ngoài nền tảng</small><strong>{money(data.wallet.recognized_outside_platform)}</strong><span>COD đã đối soát trực tiếp theo sổ</span></article>
        <article><small>Khả dụng trong ví doanh thu</small><strong>{money(data.wallet.available)}</strong><span>Ảnh chụp số dư hiện tại</span></article>
        <article><small>Đang giữ / đã rút</small><strong>{money(data.wallet.reserved)} / {money(data.wallet.withdrawn)}</strong><span>Rút tiền không tính là chi phí hay doanh số</span></article>
        <article><small>Công nợ</small><strong>{money(Number(data.wallet.refund_debt || 0) + Number(data.wallet.commission_debt || 0))}</strong><span>Hoàn {money(data.wallet.refund_debt)} · hoa hồng {money(data.wallet.commission_debt)}</span></article>
        <article><small>Tiền nạp ví payOS</small><strong>{money(data.wallet.funding_excluded_from_revenue_vnd)}</strong><span>Tách riêng, không cộng vào doanh thu bán hàng</span></article>
      </div>
      <section className="sellerFinanceMISCard"><h4>Doanh thu theo giai đoạn</h4><RevenueStages summary={summary}/></section>
      <section className="sellerFinanceMISCard"><h4>Doanh số và doanh thu đã quyết toán</h4>
        <TrendChart rows={data.trends} series={[[ 'gmv_vnd', 'Tiền hàng', 'gmv_vnd'], ['seller_net_vnd', 'Doanh thu đã quyết toán', 'seller_revenue_settled_vnd']]}
          summary={summary} previous={data.previous_summary}/>
      </section>
      <section className="sellerFinanceMISCard"><h4>Sản phẩm bán chạy</h4>
        {!!summary.quantity_review_parcels && <p>{summary.quantity_review_parcels} kiện hoàn tiền hàng thiếu số lượng trả theo sản phẩm.</p>}
        {data.top_products.length ? <div className="sellerFinanceMISTable"><table><thead><tr><th>Sản phẩm</th><th>Số lượng</th><th>Doanh số</th></tr></thead><tbody>{data.top_products.map(row => <tr key={row.product_id}><td>{row.product_name}</td><td>{number(row.units)}</td><td>{money(row.sales_vnd)}</td></tr>)}</tbody></table></div> : <p>{summary.orders ? "Có đơn nhưng chưa có sản phẩm đủ điều kiện để tính bán." : "Chưa phát sinh đơn trong kỳ."}</p>}</section>
      <section className="sellerFinanceMISCard"><h4>Tồn kho và theo dõi nhu cầu nhập</h4>
        <small>Ảnh chụp sổ kho hiện tại. Giữ cho đơn tính theo phân bổ ghi nhận. Tốc độ bán tham khảo trong 28 ngày, theo biến thể/SKU.</small>
        <div className="financeMITable" tabIndex="0"><table>
          <thead><tr><th>Sản phẩm / SKU</th><th>Tồn theo sổ</th><th>Khả dụng</th><th>Đang giữ</th><th>Sắp hết hạn</th><th>Hết hạn</th><th>Hao hụt</th><th>Đơn vị bán / 28 ngày</th><th>Nhập kho</th></tr></thead>
          <tbody>{data.inventory?.map(item => <tr key={item.variant_id}>
            <td>{item.product_name}<small>{item.variant_name} · {item.sku || 'Chưa có SKU'}</small>
              {!!item.batches.length && <details><summary>{item.batches.length} lô</summary>{item.batches.map(batch => <small key={batch.code}>{batch.code} · nhập {batch.received_at?.slice(0,10)} · hạn {batch.expiry} · còn {batch.available}</small>)}</details>}
            </td>
            <td>{item.observed_stock}</td><td>{item.available}</td><td>{item.held}</td><td>{item.expires_soon}</td><td>{item.expired}</td><td>{item.wasted}</td><td>{item.product_units_28d}</td>
            <td>{item.product_units_28d >= 4 && item.available <= item.product_units_28d / 4
              ? (item.expires_soon ? 'Kiểm lô sắp hết hạn trước khi nhập' : 'Kiểm tra nhu cầu nhập theo biến thể')
              : 'Theo dõi thêm'}</td>
          </tr>)}</tbody>
        </table></div>
        <p className="financeMISHint">Giá vốn, giá trị tồn kho và chi phí hao hụt chưa xác định.</p>
      </section>
      <section className="sellerFinanceMISCard" id="seller-mis-parcels"><h4>Doanh thu và quyết toán theo kiện</h4><ParcelTable rows={rows} onIncident={setIncidentParcel}/></section>
      <nav className="sellerFinanceMISActions" aria-label="Tác vụ doanh thu"><a href="#seller-revenue-wallet">Mở Ví doanh thu</a><a href="#seller-withdrawal-request">Đến yêu cầu rút tiền</a></nav>
    </>}
    {incidentParcel != null && <DeliveryIncident key={incidentParcel} parcelId={incidentParcel} onClose={() => setIncidentParcel(null)}/>}
  </section>
}
