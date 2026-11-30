import { useEffect, useMemo, useState } from 'react'
import { BarChart3, CalendarDays, Download, FileSpreadsheet, Filter, RefreshCw, Store } from 'lucide-react'
import { api } from '../services/api'
import './financialMIS.css'

import { BasisFilter, ParcelTable, ReportMeta, RevenueStages, TrendChart, money, status, vnPeriod } from './FinanceMISParts'

const percent = value => value == null ? 'Chưa đủ dữ liệu' : count(value) + '%'
const count = value => new Intl.NumberFormat('vi-VN').format(Number(value || 0))
const download = (blob, name) => { const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000) }

function Metric({ label, value, note, onClick, active = false }) {
  const Tag = onClick ? "button" : "article"
  return <Tag type={onClick ? "button" : undefined} className={`financeMISMetric${active ? ' isActive' : ''}`} onClick={onClick}>
    <span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}
  </Tag>
}

export default function CommercialMIS() {
  const [filters, setFilters] = useState({ ...vnPeriod(30), date_basis: "created", shop_id: '', parcel_status: '', settlement_status: '', payment_method: '', source: '', bucket: 'day' })
  const [applied, setApplied] = useState(null)
  const [report, setReport] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [exporting, setExporting] = useState(false)
  const request = async next => {
    setBusy(true); setError('')
    try { const data = await api.adminFinanceMIS(next); setReport(data); setApplied(next); return data }
    catch (err) { setError(err.message || 'Không thể tải báo cáo tài chính.'); return null }
    finally { setBusy(false) }
  }
  useEffect(() => { request(filters) }, [])
  const rows = report?.rows || []
  const summary = report?.summary || {}
  const allSources = useMemo(() => [...new Set((report?.rows || []).map(row => row.source))], [report])
  const change = key => value => setFilters(current => ({ ...current, [key]: value }))
  const apply = event => { event.preventDefault(); request(filters) }
  const drill = settlement_status => { const next = { ...filters, settlement_status }; setFilters(next); request(next).then(() => document.getElementById('admin-finance-mis-detail')?.scrollIntoView({ behavior: 'smooth', block: 'start' })) }
  const exportCSV = async () => {
    setExporting(true); setError('')
    try { download(await api.adminFinanceMISCSV(applied), 'ai-flower-mis-tai-chinh-admin.csv') }
    catch (err) { setError(err.message || 'Không xuất được CSV.') }
    finally { setExporting(false) }
  }
  const sourceText = applied?.source || report?.data_mode || '—'
  return <section className="admin-card commercial-mis financeMIS" aria-label="MIS tài chính Admin" aria-busy={busy}>
    <header className="financeMISHead"><div className="financeMISTitle"><span><BarChart3 size={21}/></span><div><h2 id="commercial-mis-title">MIS tài chính</h2><p>Doanh số, quyết toán và lãi gộp theo dữ liệu thương mại hiện có.</p></div></div>
      <button type="button" className="admin-btn admin-btn-secondary mis-action" onClick={exportCSV} disabled={!report || exporting || busy}><Download size={16}/>{exporting ? 'Đang xuất…' : 'Xuất CSV đã lọc'}</button>
    </header>
    <form className="financeMISFilters" onSubmit={apply}>
      <label><span><CalendarDays size={14}/> Từ ngày</span><input type="date" value={filters.start} onChange={e => change('start')(e.target.value)} required/></label>
      <label><span><CalendarDays size={14}/> Đến trước</span><input type="date" value={filters.end} onChange={e => change('end')(e.target.value)} required/></label>
      <label><span><Store size={14}/> Cửa hàng</span><select value={filters.shop_id} onChange={e => change('shop_id')(e.target.value)}><option value="">Tất cả cửa hàng</option>{report?.shops?.map(shop => <option key={shop.shop_id} value={shop.shop_id}>{shop.shop_name}</option>)}</select></label>
      <label><span><Filter size={14}/> Trạng thái kiện</span><select value={filters.parcel_status} onChange={e => change('parcel_status')(e.target.value)}><option value="">Tất cả</option>{['CONFIRMED','PREPARING','READY','DELIVERING','DELIVERED','CANCELLED','FAILED'].map(s => <option key={s} value={s}>{status(s)}</option>)}</select></label>
      <label><span>Nguồn dữ liệu</span><select value={filters.source} onChange={e => change('source')(e.target.value)}><option value="">{report?.data_mode || 'Theo môi trường hiện tại'}</option><option value="LIVE">LIVE</option><option value="TEST">TEST</option></select></label>
      <label><span>Thanh toán</span><select value={filters.payment_method} onChange={e => change('payment_method')(e.target.value)}><option value="">Tất cả phương thức</option><option value="COD">COD</option><option value="PAYOS">payOS</option><option value="WALLET">Ví</option></select></label>
      <label><span>Đơn vị thời gian</span><select value={filters.bucket} onChange={e => change('bucket')(e.target.value)}><option value="day">Ngày</option><option value="week">Tuần</option><option value="month">Tháng</option></select></label>
      <BasisFilter value={filters.date_basis} onChange={e => change("date_basis")(e.target.value)}/>
      <button className="admin-btn admin-btn-primary mis-action" disabled={busy}><RefreshCw size={16}/>{busy ? 'Đang tải…' : 'Cập nhật báo cáo'}</button>
    </form>
    <ReportMeta data={report} quick={period => { const next = { ...filters, ...period }; setFilters(next); request(next) }}/>
    <p className="financeMISProvenance"><FileSpreadsheet size={14}/> Nguồn {sourceText} · {report?.from || filters.start} đến trước {report?.to_exclusive || filters.end} (giờ Việt Nam). Phí giao thực tế và lãi gộp chỉ cộng từ kiện đã quyết toán.</p>
    {error && <p className="mis-error" role="alert">{error}</p>}
    {busy && <p className="financeMISHint" role="status">Đang tổng hợp dữ liệu…</p>}
    {report && <>
      <div className="financeMISKpis">
        <Metric label="GMV tiền hàng" value={money(summary.gmv_vnd)} note={`${count(summary.orders)} đơn · ${count(summary.parcels)} kiện`} onClick={() => drill('')}/>
        <Metric label="Thanh toán ghi nhận" value={money(summary.collected_vnd)} note="Một đơn nhiều shop được phân bổ, không nhân đôi"/>
        <Metric label="Doanh số sau hoàn" value={money(summary.sales_after_refunds_vnd)} note={`Hoàn đã duyệt ${money(summary.refunds_vnd)}`}/>
        <Metric label="GMV bình quân mỗi đơn" value={money(summary.aov_vnd)} note="GMV chia số đơn theo bộ lọc"/>
        <Metric label="Thực thu ngoài ví" value={money(summary.external_receipts_vnd)} note="payOS và chứng từ COD đã duyệt"/>
        <Metric label="Hoa hồng dự kiến" value={money(summary.commission_expected_vnd)}/>
        <Metric label="Hoa hồng đã quyết toán" value={money(summary.commission_settled_vnd)}/>
        <Metric label="COD chưa xác nhận" value={money(summary.cod_unconfirmed_vnd)} note={money(summary.cod_pending_vnd) + ' đã báo thu, chờ đối soát'}/>
        <Metric label="Phí giao dự kiến" value={money(summary.shipping_estimated_vnd)} note={money(summary.shipping_settled_vnd) + " đã quyết toán"}/>
        <Metric label="Chi phí giao đã xác minh" value={money(summary.shipping_cost_verified_vnd)} note={`${count(summary.settled_parcels)} kiện đã quyết toán`}/>
        <Metric label="Lãi gộp nền tảng đã xác minh" value={money(summary.gross_platform_profit_verified_vnd)} note={summary.gross_platform_profit_scope}/>
        <Metric label="Doanh thu Seller chờ quyết toán" value={money(summary.seller_revenue_pending_estimate_vnd)} note="Ước tính từ phân bổ checkout" onClick={() => drill('PENDING')} active={filters.settlement_status === 'PENDING'}/>
      </div>
      <div className="financeMISSections">
        <section className="financeMISCard"><h3>Diễn biến theo kỳ</h3><TrendChart rows={report.trends}
          series={[[ 'commission_vnd', 'Hoa hồng đã quyết toán'], ['shipping_revenue_vnd', 'Phí giao đã quyết toán'], ['gross_profit_verified_vnd', 'Lãi gộp']]}
          summary={summary} previous={report.previous_summary}/></section>
        <section className="financeMISCard"><h3>Doanh thu nhà bán theo giai đoạn</h3><RevenueStages summary={summary}/></section>
        <section className="financeMISCard"><h3>Nguồn thu theo phương thức</h3>{report.payment_methods?.length ? <ul className="financeMIRanking">{report.payment_methods.map(method => <li key={method.method}><span>{status(method.method)} · {count(method.orders)} đơn</span><b>{money(method.collected_vnd)}</b></li>)}</ul> : <p className="financeMISHint">Chưa có khoản thu.</p>}</section>
        <section className="financeMISCard"><h3>Số dư và đối soát hiện tại</h3><div className="financeMISBalances"><p><span>Số dư ví Seller</span><b>{money(report.balances.seller_wallet_current_vnd)}</b></p><p><span>Ví Driver khả dụng</span><b>{report.balances.driver_wallet_available_vnd == null ? 'Chưa khả dụng' : money(report.balances.driver_wallet_available_vnd)}</b></p><p><span>COD báo thu chờ đối soát</span><b>{money(report.balances.cod_reported_waiting_reconciliation_vnd)}</b></p><p><span>Seller đang giữ để rút</span><b>{money(report.balances.seller_withdrawal_reserved_vnd)}</b></p><p><span>Seller đã chi</span><b>{money(report.balances.seller_paid_vnd)}</b></p><p><span>Chờ quyết toán</span><b>{money(report.balances.pending_settlement_estimate_vnd)}</b></p><p><span>Driver đang giữ / đã chi</span><b>{report.balances.driver_withdrawal_reserved_vnd == null ? 'Chưa khả dụng' : `${money(report.balances.driver_withdrawal_reserved_vnd)} / ${money(report.balances.driver_paid_vnd)}`}</b></p></div><small>Số dư và yêu cầu rút là ảnh chụp hiện tại, độc lập với bộ lọc kỳ. COD chờ đối soát chỉ gồm báo thu chưa có quyết định.</small></section>
      </div>
      <section className="financeMISCard"><h3>Kết quả giao hàng</h3>
        <p>Hoàn thành đơn {percent(summary.order_completion_pct)} · Giao thành công {percent(summary.delivery_success_pct)} · Đúng hạn {percent(summary.sla_on_time_pct)}</p>
        <small>Đúng hạn xét {summary.sla_evaluated} kiện có đủ mốc giao và hạn. Giao thành công xét các kiện đã có kết quả giao.</small>
      </section>
      <section className="financeMISCard"><h3>MIS theo cửa hàng</h3><div className="financeMITable" tabIndex="0"><table>
        <thead><tr><th>Cửa hàng</th><th>Đơn</th><th>GMV</th><th>Hoa hồng</th><th>Phí giao</th><th>Hoàn tiền</th><th>Doanh thu nhà bán</th><th>Lãi gộp</th><th>Đúng hạn</th></tr></thead>
        <tbody>{report.top_shops.map(shop => <tr key={shop.shop_id}><td>{shop.shop_name}</td><td>{shop.orders}</td>
          <td>{money(shop.gmv_vnd)}</td><td>{money(shop.commission_expected_vnd)} dự kiến<small>{money(shop.commission_settled_vnd)} đã quyết toán</small></td>
          <td>{money(shop.shipping_estimated_vnd)} dự kiến<small>{money(shop.shipping_settled_vnd)} đã quyết toán</small><small>{money(shop.shipping_cost_verified_vnd)} chi phí</small></td>
          <td>{money(shop.refunds_vnd)}</td><td>{money(shop.seller_revenue_settled_vnd)} đã quyết toán<small>{money(shop.seller_revenue_pending_estimate_vnd)} dự kiến</small></td>
          <td>{money(shop.gross_platform_profit_verified_vnd)}</td><td>{percent(shop.sla_on_time_pct)}</td></tr>)}</tbody>
      </table></div></section>
      <section className="financeMISCard"><h3>Sản phẩm bán chạy · {count(summary.products_sold)} sản phẩm</h3>
        <ol className="financeMIRanking">{report.top_products.map(product => <li key={product.product_id}><span>{product.product_name}</span><b>{count(product.units)}</b></li>)}</ol>
      </section>
      <section className="financeMISCard"><h3>Chứng từ thu COD</h3><div className="financeMITable" tabIndex="0"><table>
        <thead><tr><th>Kiện / Sự kiện</th><th>Luồng tiền</th><th>Số tiền</th><th>Người giữ hoặc báo tiền</th><th>Trạng thái</th><th>Chứng từ</th></tr></thead>
        <tbody>{report.cod_evidence.map(item => <tr key={item.report_id}><td>#{item.seller_order_id} / #{item.report_id}</td>
          <td>{item.kind === 'DRIVER_ADVANCE' ? 'Tài xế ứng cho cửa hàng' : item.kind === 'SELLER_ADVANCE_RECEIPT' ? 'Cửa hàng nhận ứng' : 'Thu từ khách'}</td>
          <td>{money(item.amount_vnd)}</td><td>{item.custody_hint ? 'Tài xế khai đang giữ' : 'Người báo'} · #{item.reported_by ?? 'chưa rõ'}</td><td>{status(item.status)}</td>
          <td>{item.has_evidence ? <a href={item.evidence_url}>Mở chứng từ</a> : 'Chưa có tệp'}</td></tr>)}</tbody>
      </table></div>
        <small>Khoản tài xế ứng cho cửa hàng được theo dõi riêng. COD còn thiếu báo thu hoặc xác nhận: {money(Math.max(0, Number(summary.cod_unconfirmed_vnd) - Number(summary.cod_pending_vnd)))}.</small>
      </section>
      <section className="financeMISCard financeMISDetail" id="admin-finance-mis-detail"><div className="financeMISDetailHead"><div><h3>Chi tiết theo kiện / shop</h3><p>{count(rows.length)} dòng theo bộ lọc hiện tại</p></div><div className="financeMISDrill"><button type="button" onClick={() => drill('')}>Tất cả</button><button type="button" onClick={() => drill('SETTLED')}>Đã quyết toán</button><button type="button" onClick={() => drill('PENDING')}>Chờ quyết toán</button></div></div>
        <ParcelTable rows={rows} admin/>
      </section>
    </>}
  </section>
}
