import { useEffect, useMemo, useRef, useState } from 'react'
import { BarChart3, CalendarDays, Download, FileSpreadsheet, Filter, RefreshCw, Store } from 'lucide-react'
import { api } from '../services/api'
import './financialMIS.css'

import { BasisFilter, BreakdownBars, DeliveryKPIs, ParcelTable, ReportMeta, RevenueStages, SLAAlerts, TrendChart, money, status, vnPeriod } from './FinanceMISParts'

const percent = value => value == null ? 'Chưa đủ dữ liệu' : count(value) + '%'
const count = value => new Intl.NumberFormat('vi-VN').format(Number(value || 0))
const download = (blob, name) => { const url = URL.createObjectURL(blob); const a = document.createElement('a'); a.href = url; a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000) }

function Metric({ label, value, note, onClick, active = false, visible = true }) {
  if (!visible) return null
  const Tag = onClick ? "button" : "article"
  return <Tag type={onClick ? "button" : undefined} className={`financeMISMetric${active ? ' isActive' : ''}`} onClick={onClick}>
    <span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}
  </Tag>
}

export default function CommercialMIS({ onIncident, onCOD }) {
  const [filters, setFilters] = useState({ ...vnPeriod(30), date_basis: "created", shop_id: '', parcel_status: '', settlement_status: '', payment_method: '', source: '', bucket: 'day' })
  const [applied, setApplied] = useState(null)
  const [report, setReport] = useState(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [exporting, setExporting] = useState(false)
  const requestSequence = useRef(0)
  const request = async next => {
    const sequence = ++requestSequence.current
    setBusy(true); setError('')
    try {
      const data = await api.adminFinanceMIS(next)
      if (sequence !== requestSequence.current) return null
      setReport(data); setApplied(next)
      return data
    } catch (err) {
      if (sequence === requestSequence.current) setError(err.message || 'Không thể tải báo cáo tài chính.')
      return null
    } finally { if (sequence === requestSequence.current) setBusy(false) }
  }
  useEffect(() => { request(filters); return () => { requestSequence.current++ } }, [])
  const [detail, setDetail] = useState(null)
  const [view, setView] = useState('overview')
  const show = (...groups) => groups.includes(view)
  const [shopSort, setShopSort] = useState('gmv_vnd')
  const rows = (report?.rows || []).filter(row => detail === null || row.seller_order_id === detail
    || (detail === 'delivered' && row.parcel_status === 'DELIVERED')
    || (detail === 'sla' && row.sla_on_time != null))
  const reveal = selection => {
    setDetail(selection)
    document.getElementById('admin-finance-mis-detail')?.scrollIntoView({ block: 'start' })
  }
  const summary = report?.summary || {}
  const allSources = useMemo(() => [...new Set((report?.rows || []).map(row => row.source))], [report])
  const change = key => value => setFilters(current => ({ ...current, [key]: value }))
  const apply = event => { event.preventDefault(); request(filters) }
  const drill = settlement_status => { setDetail(null); const next = { ...filters, settlement_status }; setFilters(next); request(next).then(() => document.getElementById('admin-finance-mis-detail')?.scrollIntoView({ behavior: 'smooth', block: 'start' })) }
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
      <label><span>Nguồn dữ liệu</span><select value={filters.source} onChange={e => change('source')(e.target.value)}><option value="">{report?.data_mode || 'Theo môi trường hiện tại'}</option><option value="LIVE">LIVE · tất cả nguồn</option><option value="LIVE_OWNER_PILOT">LIVE · Owner pilot</option><option value="LIVE_CUSTOMER">LIVE · khách hàng</option><option value="LIVE_UNATTRIBUTED">LIVE · chưa xác định nguồn</option><option value="TEST">TEST</option></select></label>
      <label><span>Thanh toán</span><select value={filters.payment_method} onChange={e => change('payment_method')(e.target.value)}><option value="">Tất cả phương thức</option><option value="COD">COD</option><option value="PAYOS">payOS</option><option value="WALLET">Ví</option></select></label>
      <label><span>Đơn vị thời gian</span><select value={filters.bucket} onChange={e => change('bucket')(e.target.value)}><option value="day">Ngày</option><option value="week">Tuần</option><option value="month">Tháng</option></select></label>
      <BasisFilter value={filters.date_basis} onChange={e => change("date_basis")(e.target.value)}/>
      <button className="admin-btn admin-btn-primary mis-action" disabled={busy}><RefreshCw size={16}/>{busy ? 'Đang tải…' : 'Cập nhật báo cáo'}</button>
    </form>
    <ReportMeta data={report} quick={period => { const next = { ...filters, ...period }; setFilters(next); request(next) }}/>
    <p className="financeMISProvenance"><FileSpreadsheet size={14}/> Nguồn {sourceText} · {report?.from || filters.start} đến trước {report?.to_exclusive || filters.end} (giờ Việt Nam). Phí giao thực tế và lãi gộp chỉ cộng từ kiện đã quyết toán.</p>
    {error && <p className="mis-error" role="alert">{error}</p>}
    {busy && <p className="financeMISHint" role="status">Đang tổng hợp dữ liệu… {report && 'Báo cáo bên dưới thuộc lần tải trước.'}</p>}
    {!busy && error && report && <p>Đang hiển thị báo cáo đã tải trước đó.</p>}
    {report?.generated_at && <p>Ảnh chụp lúc {new Date(report.generated_at).toLocaleString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh' })}. Báo cáo dùng trạng thái hiện tại. CSV tạo ảnh chụp mới khi xuất.</p>}
    {report && <>
      <section className="financeMISCard financeMISAlerts">
        <h3>Cần xử lý trong phạm vi báo cáo</h3>
        <p>Danh sách bám bộ lọc đang áp dụng. Xem mục công việc ở Tổng quan để xử lý ngoài kỳ.</p>
        <SLAAlerts rows={report.alerts} onSelect={onIncident || reveal}/>
        <ul className="financeMIRanking">
          {report.rows.filter(row => row.pending_incidents?.length || Number(row.failed_payment_due_vnd) > 0).map(row => <li key={row.seller_order_id}>
            <button type="button" className="incidentLink" onClick={() => onIncident?.(row.seller_order_id)}>{row.order_code} · kiện #{row.seller_order_id}</button>
            <span>{[row.pending_incidents?.length && row.pending_incidents.length + ' yêu cầu',
              Number(row.failed_payment_due_vnd) > 0 && status(row.failed_payment_state) + ' · ' + money(row.failed_payment_due_vnd)].filter(Boolean).join(' · ')}</span>
          </li>)}
          {report.cod_evidence.filter(row => row.status === 'PENDING').map(row => <li key={row.report_id}>
            <button type="button" className="incidentLink" onClick={() => onCOD ? onCOD(row.report_id) : setView('reconciliation')}>Báo COD #{row.report_id}</button>
            <span>Chờ duyệt · {money(row.amount_vnd)}</span>
          </li>)}
        </ul>
      </section>
      <nav className="financeMISDrill" aria-label="Nhóm chỉ số MIS">
        {[['overview','Tổng quan'],['sales','Doanh số'],['profit','Lợi nhuận'],['receivables','Công nợ'],['reconciliation','Đối soát'],['operations','Vận hành']]
          .map(([key,label]) => <button key={key} type="button" aria-pressed={view === key} onClick={() => setView(key)}>{label}</button>)}
      </nav>
      {show("overview","operations") && <DeliveryKPIs summary={summary} onSelect={reveal}/>}
      <div className="financeMISKpis">
        <Metric visible={show("overview","sales")} label="GMV tiền hàng" value={money(summary.gmv_vnd)} note={`${count(summary.orders)} đơn · ${count(summary.parcels)} kiện · tiền hàng theo phân bổ đặt đơn`} onClick={() => drill('')}/>
        <Metric visible={show("overview","sales","reconciliation")} label="Thanh toán ghi nhận" value={money(summary.collected_vnd)} note="Một đơn nhiều shop được phân bổ, không nhân đôi"/>
        <Metric visible={show("sales")} label="Doanh số đã thanh toán sau hoàn" value={money(summary.paid_goods_after_refunds_vnd)} note="Tiền hàng đã thanh toán, gồm kiện chờ giao hoặc giao thất bại"/>
        <Metric visible={show("sales")} label="Doanh số đủ điều kiện ghi nhận" value={money(summary.sales_after_refunds_vnd)} note={`Hoàn đã duyệt ${money(summary.refunds_vnd)}`}/>
        <Metric visible={show("sales")} label="GMV bình quân mỗi đơn" value={money(summary.aov_vnd)} note="GMV chia số đơn theo bộ lọc"/>
        <Metric visible={show("sales","reconciliation")} label="Thực thu ngoài ví" value={money(summary.external_receipts_vnd)} note="payOS và chứng từ COD đã duyệt"/>
        <Metric visible={show("profit")} label="Hoa hồng dự kiến" value={money(summary.commission_expected_vnd)}/>
        <Metric visible={show("profit")} label="Hoa hồng đã quyết toán" value={money(summary.commission_settled_vnd)}/>
        <Metric visible={show("reconciliation","receivables")} label="COD chưa xác nhận" value={money(summary.cod_unconfirmed_vnd)} note={money(summary.cod_pending_vnd) + ' đã báo thu, chờ đối soát'}/>
        <Metric visible={show("reconciliation")} label="Thanh toán cần kiểm tra" value={count(summary.payment_review_orders) + ' đơn'} note="Thất bại, hết hạn hoặc lệch trạng thái; COD chờ duyệt có chỉ số riêng"/>
        <Metric visible={show("profit")} label="Phí giao theo báo giá" value={money(summary.shipping_estimated_vnd)} note="Toàn bộ kiện trong kỳ"/>
        <Metric visible={show("profit")} label="Phí giao đã quyết toán" value={money(summary.shipping_settled_vnd)} note="Phần đã quyết toán trong tổng phí; theo chứng từ"/>
        <Metric visible={show("profit")} label="Chi phí giao đã xác minh" value={money(summary.shipping_cost_verified_vnd)} note={`${count(summary.settled_parcels)} kiện đã quyết toán`}/>
        <Metric visible={show("profit")} label="Lãi gộp trước điều chỉnh hoàn" value={money(summary.gross_platform_profit_verified_vnd)} note={summary.gross_platform_profit_scope}/>
        <Metric visible={show("profit")} label="Chi ưu đãi sàn sau hoàn" value={money(summary.platform_marketing_cost_vnd)} note="Voucher và điểm trên kiện đã quyết toán, trừ phần tài trợ đã thu hồi"/>
        <Metric visible={show("profit") && Number(summary.platform_shipping_voucher_vnd) > 0}
          label="Voucher cước do sàn tài trợ" value={money(summary.platform_shipping_voucher_vnd)} note="Phần tài trợ trên kiện đã quyết toán"/>
        <Metric visible={show("profit") && Number(summary.platform_shipping_funding_reversed_vnd)>0}
          label="Đã đảo tài trợ cước sàn" value={money(summary.platform_shipping_funding_reversed_vnd)}
          note={`Tài trợ ròng trên kiện đã quyết toán ${money(summary.platform_shipping_funding_net_vnd)}`}/>
        <Metric visible={show("profit") && Number(summary.pending_shipment_funding_reversed_vnd)>0}
          label="Đã đảo tài trợ cước của kiện chưa quyết toán" value={money(summary.pending_shipment_funding_reversed_vnd)}/>
        <Metric visible={show("overview","profit")} label="Lãi gộp sau điều chỉnh hoàn" value={money(summary.gross_profit_after_refunds_vnd)} note="Lãi gộp ban đầu trừ phần hoàn nền tảng chịu trên kiện đã quyết toán"/>
        <Metric visible={show("receivables")} label="Doanh thu Seller chờ quyết toán" value={money(summary.seller_revenue_pending_estimate_vnd)} note="Ước tính từ phân bổ checkout" onClick={() => drill('PENDING')} active={filters.settlement_status === 'PENDING'}/>
      </div>
      <div className="financeMISSections">
        <section className="financeMISCard" hidden={!show("profit")}><h3>Doanh thu, chi phí và lãi gộp nền tảng</h3><TrendChart rows={report.trends} trimEmpty
          series={[[ 'platform_revenue_vnd', 'Doanh thu quyết toán', 'platform_revenue_vnd'],
            ['delivery_cost_vnd', 'Chi phí giao', 'shipping_cost_verified_vnd'],
            ['profit_after_refunds_vnd', 'Lãi gộp sau điều chỉnh', 'gross_profit_after_refunds_vnd'],
            ...(Number(summary.platform_shipping_voucher_vnd) > 0
              ? [['platform_shipping_voucher_vnd', 'Sàn tài trợ cước', 'platform_shipping_voucher_vnd']] : []),
            ...(Number(summary.platform_shipping_funding_reversed_vnd)>0
              ? [['platform_shipping_funding_reversed_vnd','Đảo tài trợ cước sàn','platform_shipping_funding_reversed_vnd']] : [])]}
          summary={summary} previous={report.previous_summary}/></section>
        <section className="financeMISCard" hidden={!show("sales","receivables")}><h3>Doanh thu nhà bán theo giai đoạn</h3><RevenueStages summary={summary}/></section>
        <section className="financeMISCard" hidden={!show("sales","reconciliation")}><h3>Cơ cấu thanh toán theo phương thức</h3>
          <BreakdownBars entries={report.payment_methods.map(method => [status(method.method) + ' · ' + method.orders + ' đơn', method.collected_vnd])}/>
        </section>
        <section className="financeMISCard" hidden={!show("receivables","reconciliation")}><h3>Số dư và đối soát hiện tại</h3><div className="financeMISBalances"><p><span>Số dư ví Seller</span><b>{money(report.balances.seller_wallet_current_vnd)}</b></p><p><span>Ví Driver khả dụng</span><b>{report.balances.driver_wallet_available_vnd == null ? 'Chưa khả dụng' : money(report.balances.driver_wallet_available_vnd)}</b></p><p><span>COD báo thu chờ đối soát trong kỳ</span><b>{money(report.balances.cod_reported_waiting_reconciliation_vnd)}</b></p><p><span>Seller đang giữ để rút</span><b>{money(report.balances.seller_withdrawal_reserved_vnd)}</b></p><p><span>Seller đã chi</span><b>{money(report.balances.seller_paid_vnd)}</b></p><p><span>Chờ quyết toán trong kỳ</span><b>{money(report.balances.pending_settlement_estimate_vnd)}</b></p><p><span>Driver đang giữ / đã chi</span><b>{report.balances.driver_withdrawal_reserved_vnd == null ? 'Chưa khả dụng' : `${money(report.balances.driver_withdrawal_reserved_vnd)} / ${money(report.balances.driver_paid_vnd)}`}</b></p></div><small>Số dư và yêu cầu rút là ảnh chụp hiện tại, độc lập với bộ lọc kỳ. COD chờ đối soát chỉ gồm báo thu chưa có quyết định.</small></section>
      </div>
      <section className="financeMISCard" hidden={!show("reconciliation","operations")}><h3>Thanh toán của kiện giao lỗi</h3>
        <p>{summary.failed_paid_unresolved_orders} đơn còn đối soát · {money(summary.failed_paid_outstanding_vnd)}</p>
        <ul className="financeMIRanking">{report.rows.filter(row => row.failed_payment_state).map(row => <li key={row.seller_order_id}>
          <button type="button" className="incidentLink" onClick={() => onIncident?.(row.seller_order_id)}>{row.order_code} · kiện #{row.seller_order_id}</button>
          <b>{status(row.failed_payment_state)} · {money(row.failed_payment_due_vnd)}</b>
        </li>)}</ul>
      </section>
      <section className="financeMISCard" hidden={!show("operations")}><h3>Kết quả SLA</h3>
        <p>Không tìm được tài xế · {summary.dispatch_no_driver_pct == null ? 'Chưa có mẫu' : summary.dispatch_no_driver_pct.toLocaleString('vi-VN') + '%'}
          {' '}({summary.dispatch_no_driver_parcels ?? 0}/{summary.dispatch_outcomes ?? 0} kiện đã có kết quả điều phối)</p>
        <p>{summary.delivery_attempt_count} lần giao · {summary.failed_attempt_count} lần lỗi · {summary.prior_sla_breaches} hạn cũ đã vi phạm</p>
        <p>{['EARLY', 'ON_TIME', 'LATE', 'AT_RISK', 'OVERDUE'].map(key => status(key) + ' ' + (summary.sla_counts?.[key] ?? 0)).join(' · ')}</p>
      </section>
      <section className="financeMISCard" hidden={!show("sales","profit")}><h3>MIS theo cửa hàng</h3>
        <label className="financeMISSort">Xếp theo <select value={shopSort} onChange={event => setShopSort(event.target.value)}>
          <option value="gmv_vnd">GMV</option><option value="commission_settled_vnd">Hoa hồng đã quyết toán</option>
          <option value="gross_profit_after_refunds_vnd">Lãi gộp sau điều chỉnh</option><option value="sla_on_time_pct">Đúng SLA</option><option value="orders">Số đơn</option>
        </select></label>
        <div className="financeMITable" tabIndex="0"><table>
        <thead><tr><th>Cửa hàng</th><th>Đơn</th><th>GMV</th><th>Hoa hồng</th><th>Phí giao</th><th>Hoàn tiền</th><th>Doanh thu nhà bán</th><th>Lãi gộp</th><th>Đúng hạn</th></tr></thead>
        <tbody>{[...report.top_shops].sort((a,b) => Number(b[shopSort] ?? -Infinity) - Number(a[shopSort] ?? -Infinity)).map(shop => <tr key={shop.shop_id}><td>{shop.shop_name}</td><td>{shop.orders}</td>
          <td>{money(shop.gmv_vnd)}</td><td>{money(shop.commission_expected_vnd)} dự kiến<small>{money(shop.commission_settled_vnd)} đã quyết toán</small></td>
          <td>{money(shop.shipping_estimated_vnd)} dự kiến<small>{money(shop.shipping_settled_vnd)} đã quyết toán</small><small>{money(shop.shipping_cost_verified_vnd)} chi phí</small></td>
          <td>{money(shop.refunds_vnd)}</td><td>{money(shop.seller_revenue_settled_vnd)} đã quyết toán<small>{money(shop.seller_revenue_pending_estimate_vnd)} dự kiến</small></td>
          <td>{money(shop.gross_profit_after_refunds_vnd)}</td><td>{percent(shop.sla_on_time_pct)}</td></tr>)}</tbody>
      </table></div></section>
      <section className="financeMISCard" hidden={!show("sales")}><h3>Sản phẩm bán chạy · {count(summary.products_sold)} đơn vị đã xác định</h3>
        {!!summary.quantity_review_parcels && <p>{summary.quantity_review_parcels} kiện hoàn tiền hàng thiếu số lượng trả theo sản phẩm.</p>}
        <ol className="financeMIRanking">{report.top_products.map(product => <li key={product.product_id}><span>{product.product_name}</span><b>{count(product.units)}</b></li>)}</ol>
      </section>
      <section className="financeMISCard" hidden={!show("reconciliation")}><h3>Chứng từ thu COD</h3><div className="financeMITable" tabIndex="0"><table>
        <thead><tr><th>Kiện / Sự kiện</th><th>Luồng tiền</th><th>Số tiền</th><th>Người giữ hoặc báo tiền</th><th>Trạng thái</th><th>Chứng từ</th></tr></thead>
        <tbody>{report.cod_evidence.map(item => <tr key={item.report_id}><td>#{item.seller_order_id} / #{item.report_id}</td>
          <td>{item.kind === 'DRIVER_ADVANCE' ? 'Tài xế ứng cho cửa hàng' : item.kind === 'SELLER_ADVANCE_RECEIPT' ? 'Cửa hàng nhận ứng' : 'Thu từ khách'}</td>
          <td>{money(item.amount_vnd)}</td><td>{item.custody_hint ? 'Tài xế khai đang giữ' : 'Người báo'} · #{item.reported_by ?? 'chưa rõ'}</td><td>{status(item.status)}</td>
          <td>{item.has_evidence ? <a href={item.evidence_url}>Mở chứng từ</a> : 'Chưa có tệp'}</td></tr>)}</tbody>
      </table></div>
        {report.obligations && <p>Công nợ các kiện trong kỳ · Hoàn tiền {money(report.obligations.refund_vnd)} · Hoa hồng {money(report.obligations.commission_vnd)}</p>}
        <small>Khoản tài xế ứng cho cửa hàng được theo dõi riêng. COD còn thiếu báo thu hoặc xác nhận: {money(Math.max(0, Number(summary.cod_unconfirmed_vnd) - Number(summary.cod_pending_vnd)))}.</small>
      </section>
      <section className="financeMISCard financeMISDetail" id="admin-finance-mis-detail"><div className="financeMISDetailHead"><div><h3>Chi tiết theo kiện / shop</h3><p>{count(rows.length)} dòng theo bộ lọc hiện tại</p></div><div className="financeMISDrill"><button type="button" onClick={() => drill('')}>Tất cả</button><button type="button" onClick={() => drill('SETTLED')}>Đã quyết toán</button><button type="button" onClick={() => drill('PENDING')}>Chờ quyết toán</button></div></div>
        {detail !== null && <button type="button" className="secondary smallBtn" onClick={() => setDetail(null)}>Bỏ lọc chi tiết</button>}
        <ParcelTable rows={rows} admin onIncident={onIncident}/>
      </section>
    </>}
  </section>
}
