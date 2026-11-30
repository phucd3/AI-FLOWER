import { useEffect, useMemo, useState } from 'react'
import { BarChart3, CalendarDays, Download, FileSpreadsheet, Filter, RefreshCw, Store } from 'lucide-react'
import { api } from '../services/api'
import './financialMIS.css'

const money = value => new Intl.NumberFormat('vi-VN', { style: 'currency', currency: 'VND', maximumFractionDigits: 0 }).format(Number(value || 0))
const count = value => new Intl.NumberFormat('vi-VN').format(Number(value || 0))
const today = () => { const date = new Date(); date.setDate(date.getDate() + 1); return date.toISOString().slice(0, 10) }
const defaultStart = () => { const date = new Date(); date.setDate(date.getDate() - 30); return date.toISOString().slice(0, 10) }
const download = (blob, name) => { const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000) }

function Metric({ label, value, note, onClick, active = false }) {
  return <button type="button" className={`financeMISMetric${active ? ' isActive' : ''}`} onClick={onClick}>
    <span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}
  </button>
}

function TrendChart({ rows }) {
  const max = Math.max(1, ...rows.flatMap(row => [Number(row.commission_vnd), Number(row.shipping_revenue_vnd), Number(row.gross_profit_verified_vnd)]))
  return <div className="financeMISTrend" role="img" aria-label="Biểu đồ hoa hồng, phí vận chuyển và lãi gộp đã quyết toán theo thời gian">
    {rows.length ? rows.map(row => <div className="financeMISDay" key={row.date}>
      <div className="financeMISBars"><i title={`Hoa hồng ${money(row.commission_vnd)}`} style={{ height: `${Math.max(3, Number(row.commission_vnd) / max * 100)}%` }} />
        <i title={`Phí ship ${money(row.shipping_revenue_vnd)}`} style={{ height: `${Math.max(3, Number(row.shipping_revenue_vnd) / max * 100)}%` }} />
        <i title={`Lãi gộp ${money(row.gross_profit_verified_vnd)}`} style={{ height: `${Math.max(3, Number(row.gross_profit_verified_vnd) / max * 100)}%` }} />
      </div><small>{row.date}</small>
    </div>) : <p className="financeMISHint">Chưa có giao dịch trong khoảng ngày này.</p>}
  </div>
}

export default function CommercialMIS() {
  const [filters, setFilters] = useState({ start: defaultStart(), end: today(), shop_id: '', parcel_status: '', settlement_status: '', payment_method: '', source: '', bucket: 'day' })
  const [report, setReport] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [exporting, setExporting] = useState(false)
  const request = async next => {
    setBusy(true); setError('')
    try { const data = await api.adminFinanceMIS(next); setReport(data); return data }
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
    try { download(await api.adminFinanceMISCSV(filters), 'ai-flower-mis-tai-chinh-admin.csv') }
    catch (err) { setError(err.message || 'Không xuất được CSV.') }
    finally { setExporting(false) }
  }
  const sourceText = filters.source || report?.data_mode || '—'
  return <section className="admin-card commercial-mis financeMIS" aria-label="MIS tài chính Admin" aria-busy={busy}>
    <header className="financeMISHead"><div className="financeMISTitle"><span><BarChart3 size={21}/></span><div><h2 id="commercial-mis-title">MIS tài chính</h2><p>Doanh số, quyết toán và lãi gộp theo dữ liệu thương mại hiện có.</p></div></div>
      <button type="button" className="admin-btn admin-btn-secondary mis-action" onClick={exportCSV} disabled={!report || exporting || busy}><Download size={16}/>{exporting ? 'Đang xuất…' : 'Xuất CSV đã lọc'}</button>
    </header>
    <form className="financeMISFilters" onSubmit={apply}>
      <label><span><CalendarDays size={14}/> Từ ngày</span><input type="date" value={filters.start} onChange={e => change('start')(e.target.value)} required/></label>
      <label><span><CalendarDays size={14}/> Đến trước</span><input type="date" value={filters.end} onChange={e => change('end')(e.target.value)} required/></label>
      <label><span><Store size={14}/> Cửa hàng</span><select value={filters.shop_id} onChange={e => change('shop_id')(e.target.value)}><option value="">Tất cả cửa hàng</option>{report?.shops?.map(shop => <option key={shop.shop_id} value={shop.shop_id}>{shop.shop_name}</option>)}</select></label>
      <label><span><Filter size={14}/> Trạng thái kiện</span><select value={filters.parcel_status} onChange={e => change('parcel_status')(e.target.value)}><option value="">Tất cả</option>{['CONFIRMED','PREPARING','READY','DELIVERING','DELIVERED','CANCELLED','FAILED'].map(s => <option key={s} value={s}>{s}</option>)}</select></label>
      <label><span>Nguồn dữ liệu</span><select value={filters.source} onChange={e => change('source')(e.target.value)}><option value="">{report?.data_mode || 'Theo môi trường hiện tại'}</option><option value="LIVE">LIVE</option><option value="TEST">TEST</option></select></label>
      <label><span>Thanh toán</span><select value={filters.payment_method} onChange={e => change('payment_method')(e.target.value)}><option value="">Tất cả phương thức</option><option value="COD">COD</option><option value="PAYOS">payOS</option><option value="WALLET">Ví</option></select></label>
      <label><span>Đơn vị thời gian</span><select value={filters.bucket} onChange={e => change('bucket')(e.target.value)}><option value="day">Ngày</option><option value="week">Tuần</option><option value="month">Tháng</option></select></label>
      <button className="admin-btn admin-btn-primary mis-action" disabled={busy}><RefreshCw size={16}/>{busy ? 'Đang tải…' : 'Cập nhật báo cáo'}</button>
    </form>
    <p className="financeMISProvenance"><FileSpreadsheet size={14}/> Nguồn {sourceText} · {report?.from || filters.start} đến trước {report?.to_exclusive || filters.end} (giờ Việt Nam). Phí giao thực tế và lãi gộp chỉ cộng từ kiện đã quyết toán.</p>
    {error && <p className="mis-error" role="alert">{error}</p>}
    {busy && <p className="financeMISHint" role="status">Đang tổng hợp dữ liệu…</p>}
    {report && <>
      <div className="financeMISKpis">
        <Metric label="GMV tiền hàng" value={money(summary.gmv_vnd)} note={`${count(summary.orders)} đơn · ${count(summary.parcels)} kiện`} onClick={() => drill('')}/>
        <Metric label="Tiền thực thu phân bổ" value={money(summary.collected_vnd)} note="Một đơn nhiều shop được phân bổ, không nhân đôi"/>
        <Metric label="Doanh số sau hoàn" value={money(summary.sales_after_refunds_vnd)} note={`Hoàn đã duyệt ${money(summary.refunds_vnd)}`}/>
        <Metric label="Hoa hồng" value={money(summary.commission_vnd)} note="Quyết toán thực tế + mức ghi nhận trên kiện chờ"/>
        <Metric label="Phí vận chuyển" value={money(summary.shipping_revenue_vnd)}/>
        <Metric label="Chi phí giao đã xác minh" value={money(summary.shipping_cost_verified_vnd)} note={`${count(summary.settled_parcels)} kiện đã quyết toán`}/>
        <Metric label="Lãi gộp nền tảng đã xác minh" value={money(summary.gross_platform_profit_verified_vnd)} note={summary.gross_platform_profit_scope}/>
        <Metric label="Doanh thu Seller chờ quyết toán" value={money(summary.seller_revenue_pending_estimate_vnd)} note="Ước tính từ phân bổ checkout" onClick={() => drill('PENDING')} active={filters.settlement_status === 'PENDING'}/>
      </div>
      <div className="financeMISSections">
        <section className="financeMISCard"><h3>Diễn biến thu và lãi gộp</h3><div className="financeMISLegend"><span>Hoa hồng</span><span>Phí ship</span><span>Lãi gộp đã quyết toán</span></div><TrendChart rows={report.trends}/></section>
        <section className="financeMISCard"><h3>Shop theo GMV</h3>{report.top_shops?.length ? <ol className="financeMIRanking">{report.top_shops.slice(0, 8).map(shop => <li key={shop.shop_id}><span>{shop.shop_name}</span><b>{money(shop.gmv_vnd)}</b></li>)}</ol> : <p className="financeMISHint">Chưa có dữ liệu shop.</p>}</section>
        <section className="financeMISCard"><h3>Nguồn thu theo phương thức</h3>{report.payment_methods?.length ? <ul className="financeMIRanking">{report.payment_methods.map(method => <li key={method.method}><span>{method.method} · {count(method.orders)} đơn</span><b>{money(method.collected_vnd)}</b></li>)}</ul> : <p className="financeMISHint">Chưa có khoản thu.</p>}</section>
        <section className="financeMISCard"><h3>Số dư và đối soát hiện tại</h3><div className="financeMISBalances"><p><span>Số dư ví Seller</span><b>{money(report.balances.seller_wallet_current_vnd)}</b></p><p><span>Ví Driver khả dụng</span><b>{report.balances.driver_wallet_available_vnd == null ? 'Chưa khả dụng' : money(report.balances.driver_wallet_available_vnd)}</b></p><p><span>COD báo thu chờ đối soát</span><b>{money(report.balances.cod_reported_waiting_reconciliation_vnd)}</b></p><p><span>Seller đang giữ để rút</span><b>{money(report.balances.seller_withdrawal_reserved_vnd)}</b></p><p><span>Seller đã chi</span><b>{money(report.balances.seller_paid_vnd)}</b></p><p><span>Chờ quyết toán</span><b>{money(report.balances.pending_settlement_estimate_vnd)}</b></p><p><span>Driver đang giữ / đã chi</span><b>{report.balances.driver_withdrawal_reserved_vnd == null ? 'Chưa khả dụng' : `${money(report.balances.driver_withdrawal_reserved_vnd)} / ${money(report.balances.driver_paid_vnd)}`}</b></p></div><small>Số dư và yêu cầu rút là ảnh chụp hiện tại, độc lập với bộ lọc kỳ. COD chờ đối soát chỉ gồm báo thu chưa có quyết định.</small></section>
      </div>
      <section className="financeMISCard financeMISDetail" id="admin-finance-mis-detail"><div className="financeMISDetailHead"><div><h3>Chi tiết theo kiện / shop</h3><p>{count(rows.length)} dòng theo bộ lọc hiện tại</p></div><div className="financeMISDrill"><button type="button" onClick={() => drill('')}>Tất cả</button><button type="button" onClick={() => drill('SETTLED')}>Đã quyết toán</button><button type="button" onClick={() => drill('PENDING')}>Chờ quyết toán</button></div></div>
        <div className="financeMITable"><table><thead><tr><th>Mã đơn / kiện</th><th>Shop · Seller</th><th>Trạng thái</th><th>Phương thức</th><th>Tiền hàng</th><th>Hoa hồng</th><th>Phí ship</th><th>Chi phí giao</th><th>Giảm giá</th><th>Hoàn tiền</th><th>Doanh thu Seller</th><th>Lãi gộp xác minh</th><th>Quyết toán</th></tr></thead><tbody>
          {rows.map(row => <tr key={row.seller_order_id}><td><b>{row.order_code}</b><small>Kiện #{row.seller_order_id} · {row.created_at?.slice(0,10)}</small></td><td><b>{row.shop_name}</b><small>{row.seller_name}</small></td><td>{row.parcel_status}</td><td>{row.payment_method}<small>{row.payment_status} · {row.source}</small></td><td>{money(row.goods_vnd)}</td><td>{money(row.commission_vnd)}</td><td>{money(row.shipping_charge_vnd)}</td><td>{row.shipping_cost_vnd == null ? 'Chưa quyết toán' : money(row.shipping_cost_vnd)}</td><td>{money(row.discount_vnd)}</td><td>{money(row.refund_vnd)}</td><td>{money(row.seller_revenue_vnd)}{row.seller_revenue_estimated && <small>Ước tính</small>}</td><td>{row.gross_platform_profit_vnd == null ? '—' : money(row.gross_platform_profit_vnd)}</td><td><span className={`financeMISStatus ${row.settlement_status.toLowerCase()}`}>{row.settlement_status === 'SETTLED' ? 'Đã quyết toán' : 'Đang chờ'}</span></td></tr>)}
          {!rows.length && <tr><td colSpan="13" className="financeMISEmpty">Không có kiện phù hợp với bộ lọc hiện tại.</td></tr>}
        </tbody></table></div>
      </section>
    </>}
  </section>
}
