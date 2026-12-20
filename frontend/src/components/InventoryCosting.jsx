import { useEffect, useRef, useState } from 'react'
import { api } from '../services/api'
import { money, vnPeriod } from './FinanceMISParts'
import { businessDate } from '../utils/checkoutSchedule'
import { checkoutFingerprint } from '../utils/cartCheckout'
import { vietnamDateTime } from '../utils/vietnamTime'

export default function InventoryCosting({ shopId, products }) {
  const [availability, setAvailability] = useState('loading')
  const [attempt, setAttempt] = useState(0)
  const [refreshNeeded, setRefreshNeeded] = useState(false)
  const [ready, setReady] = useState(false)
  const inFlight = useRef(false)
  const attempts = useRef({})
  const storageKey = 'ai_flower_inventory_attempt_' + shopId
  const historySequence = useRef(0)
  const [vendors, setVendors] = useState([])
  const [lots, setLots] = useState([])
  const [period, setPeriod] = useState(() => vnPeriod(30))
  const [report, setReport] = useState(null)
  const [dispatches, setDispatches] = useState([])
  const [alerts, setAlerts] = useState([])
  const [reportedPeriod, setReportedPeriod] = useState(null)
  const [selectedSKU, setSelectedSKU] = useState('')
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [selected, setSelected] = useState('')
  const [history, setHistory] = useState([])
  const selectedLot = lots.find(item => item.id === Number(selected))
  const variants = products.flatMap(product => (product.variants || []).filter(variant => variant.sku)
    .map(variant => ({ ...variant, label: product.name + ' · ' + variant.name })))
  const load = async () => {
    const [suppliers, items, outbound, warnings] = await Promise.all([
      api.sellerCosting(shopId, 'suppliers'), api.sellerCosting(shopId, 'lots'),
      api.sellerCosting(shopId, 'dispatches'), api.sellerCosting(shopId, 'alerts'),
    ])
    setDispatches(outbound)
    setAlerts(warnings)
    setVendors(suppliers)
    setLots(items)
  }
  const reload = async () => {
    setError('')
    try {
      await load()
      setReady(true)
      setRefreshNeeded(false)
    } catch {
      setRefreshNeeded(true)
      setError('Chưa tải được kho mới nhất. Vui lòng thử lại.')
    }
  }
  useEffect(() => {
    let active = true
    setAvailability('loading')
    setError('')
    api.sellerCosting(shopId, 'availability').then(state => {
      if (!active) return
      setAvailability(state.enabled ? 'enabled' : 'disabled')
      if (state.enabled) return reload()
    }).catch(() => { if (active) setAvailability('error') })
    return () => { active = false }
  }, [shopId, attempt])
  const readPending = scope => {
    if (attempts.current[scope]) return attempts.current[scope]
    try { return JSON.parse(sessionStorage.getItem(storageKey + scope) || 'null') }
    catch { return null }
  }
  const savePending = (scope, record) => {
    attempts.current[scope] = record
    try {
      if (record) sessionStorage.setItem(storageKey + scope, JSON.stringify(record))
      else sessionStorage.removeItem(storageKey + scope)
    } catch { /* Session storage is optional on the current page. */ }
  }
  const submit = (method, path, transform, refresh = load) => async event => {
    event.preventDefault()
    if (inFlight.current || refreshNeeded || !ready) return
    const form = event.currentTarget
    inFlight.current = true
    setBusy(true); setError(''); setMessage('')
    let scope, previous, posted = false
    try {
      const payload = transform(Object.fromEntries(new FormData(form)))
      const target = typeof path === 'function' ? path(payload) : path
      const body = JSON.stringify(payload)
      const fingerprint = await checkoutFingerprint({ method, target, payload })
      scope = '|' + method + '|' + (typeof path === 'function' ? target.split('/')[0] : target.startsWith('lots/') ? 'lots-adjust' : target)
      previous = readPending(scope)
      if (previous && previous.fingerprint !== fingerprint) {
        setError('Một yêu cầu kho cùng loại chưa rõ kết quả. Khôi phục đúng nội dung cũ để gửi lại cùng mã, hoặc liên hệ hỗ trợ để đối chiếu.')
        return
      }
      const record = previous || { fingerprint, key: crypto.randomUUID() }
      savePending(scope, record)
      await api.sellerCosting(shopId, target, { method, body, headers: { 'Idempotency-Key': record.key } })
      posted = true
      savePending(scope, null)
      setMessage('Đã ghi nhận.')
      await refresh()
    } catch (error) {
      if (posted) {
        setRefreshNeeded(true)
        setError('Đã ghi nhận. Danh sách chưa tải lại được, hãy dùng Tải lại kho.')
      } else {
        const rejected = error.status >= 400 && error.status < 500 && ![408, 425, 429].includes(error.status)
        if (scope && !previous && rejected) savePending(scope, null)
        setError(rejected ? error.message : 'Chưa xác nhận được kết quả ghi kho. Giữ nguyên thông tin khi thử lại.')
      }
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }
  const chartMax = Math.max(1, ...(report?.days || []).flatMap(row => [Math.abs(Number(row.revenue)), Math.abs(Number(row.gross))]))
  if (availability !== 'enabled') return <section className="dataCard sellerFinanceMIS" aria-label="Nhà cung cấp và giá vốn">
    <h2>Nhà cung cấp và giá vốn</h2>
    {availability === 'loading' ? <p role="status">Đang kiểm tra chức năng kho giá vốn…</p>
      : availability === 'disabled' ? <p>Kho giá vốn chưa được bật trong môi trường này.</p>
        : <p role="alert">Chưa kiểm tra được kho giá vốn. <button type="button" className="secondary" onClick={() => setAttempt(value => value + 1)}>Thử lại</button></p>}
  </section>
  return <section className="dataCard sellerFinanceMIS" aria-label="Nhà cung cấp và giá vốn">
    <h2>Nhà cung cấp và giá vốn</h2>
    {error && <p role="alert" className="formError">{error}</p>}
    {message && <p role="status">{message}</p>}
    {refreshNeeded && <button type="button" className="secondary" onClick={reload}>Tải lại kho</button>}
    {!ready && !refreshNeeded && <p role="status">Đang tải dữ liệu kho…</p>}
    <fieldset disabled={busy || refreshNeeded || !ready} style={{ margin: 0, padding: 0, border: 0, minWidth: 0 }}>
    <details className="incidentAction"><summary>Nhà cung cấp ({vendors.length})</summary>
      {vendors.map(row => <p key={row.id}>{row.code} · {row.name} · {row.active ? 'Đang sử dụng' : 'Đã ngừng'} · {money(row.received_value)} đã nhập · {row.wasted_units} đơn vị hao hụt</p>)}
      <form className="sellerFinanceMISFilters" onSubmit={submit('PUT', row => 'suppliers/' + encodeURIComponent(row.code),
        row => ({...row,active:row.active === 'true'}))}>
        <label>Mã<input name="code" required maxLength={40}/></label>
        <label>Tên<input name="name" required maxLength={120}/></label>
        <label>Liên hệ<input name="contact" maxLength={120}/></label>
        <label>Địa chỉ<input name="address" maxLength={255}/></label>
        <label>Trạng thái<select name="active"><option value="true">Đang sử dụng</option><option value="false">Ngừng sử dụng</option></select></label>
        <button className="secondary" disabled={busy}>Lưu nhà cung cấp</button>
      </form>
    </details>
    <details className="incidentAction"><summary>Nhập lô có giá vốn</summary>
      <form className="sellerFinanceMISFilters" onSubmit={submit('POST','lots', row => ({...row,
        variant_id:Number(row.variant_id),supplier_id:Number(row.supplier_id), quantity:Number(row.quantity), expires_on:row.expires_on || null,sale_date:row.sale_date||null}))}>
        <label>SKU<select name="variant_id" required><option value="">Chọn SKU</option>{variants.map(v => <option key={v.id} value={v.id}>{v.sku} · {v.label}</option>)}</select></label>
        <label>Nhà cung cấp<select name="supplier_id" required><option value="">Chọn nhà cung cấp</option>{vendors.filter(v => v.active).map(v => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
        <label>Mã lô<input name="code" required maxLength={80}/></label>
        <label>Số lượng<input type="number" name="quantity" min="1" max="1000000" step="1" required/></label>
        <label>Giá vốn một đơn vị (VND)<input type="number" name="unit_cost" min="0" step=".01" required/></label>
        <label>Ngày nhập<input type="date" name="received_on" max={businessDate()} required/></label>
        <label>Chính sách<select name="policy"><option value="FEFO">Hoa tươi · ưu tiên hạn gần</option><option value="LONG_LIFE">Bảo quản lâu</option></select></label>
        <label>Ngày bán duy nhất (SKU hoa trong ngày)<input type="date" name="sale_date" min={businessDate()}/></label>
        <label>Hạn dùng<input type="date" name="expires_on" min={businessDate()}/></label>
        <label>Mã chứng từ<input name="evidence" minLength={3} maxLength={100} required/></label>
        <button className="secondary" disabled={busy}>Ghi phiếu nhập</button>
      </form>
    </details>
    <div className="financeMITable" tabIndex={0}><table><thead><tr><th>Lô / SKU</th><th>Nhà cung cấp</th><th>Hạn dùng</th><th>Khả dụng</th><th>Tổng lô</th><th>Hao hụt</th><th>Giá vốn</th><th>Phiếu nhập</th></tr></thead>
      <tbody>{lots.map(item => <tr key={item.id}><td>{item.batch_code}<small>{item.sku} · {item.variant} · {vietnamDateTime(item.received_at,{dateStyle:'short'})}</small></td>
        <td>{item.supplier || 'Chưa xác định'}</td><td>{item.expires_at === '9999-12-31' ? 'Dài hạn' : item.expires_at}</td>
        <td>{item.status === 'ACTIVE' && item.expires_at >= businessDate() && (!item.sale_date||item.sale_date===businessDate()) ? item.available_quantity : 0}</td><td>{item.quantity}</td><td>{item.wasted_quantity}</td><td>{money(item.unit_cost)}</td><td>{item.receipt_ref || 'Chưa xác định'}</td></tr>)}</tbody></table></div>
    <label>Chọn lô để xem biến động<select value={selected} onChange={async event => {
      const id = event.target.value
      const request = ++historySequence.current
      setSelected(id); setHistory([])
      if (id) try {
        const rows = await api.sellerCosting(shopId, 'lots/' + id + '/history')
        if (request === historySequence.current) setHistory(rows)
      } catch { if (request === historySequence.current) setError('Chưa tải được lịch sử biến động lô.') }
    }}><option value="">Chọn lô</option>{lots.map(item => <option key={item.id} value={item.id}>{item.batch_code} · {item.sku}</option>)}</select></label>
    {selectedLot && <>
      <ul>{history.map(item => <li key={item.id}>{({RECEIPT:'Nhập',COUNT_IN:'Kiểm kê tăng',COUNT_OUT:'Kiểm kê giảm',WASTE:'Hao hụt',RETURN:'Hoàn kho',RETURN_WASTE:'Hàng hoàn hỏng'})[item.action]} · {item.quantity} · {item.evidence_ref} · {vietnamDateTime(item.created_at)}</li>)}</ul>
      <details className="incidentAction"><summary>Điều chỉnh sau kiểm kê</summary>
        <form className="sellerFinanceMISFilters" onSubmit={submit('POST','lots/' + selected + '/adjust', row => ({...row,quantity:Number(row.quantity)}),
          async () => { await load(); setHistory(await api.sellerCosting(shopId,'lots/' + selected + '/history')) })}>
          <label>Lý do<select name="action"><option value="COUNT_IN">Kiểm kê tăng</option><option value="COUNT_OUT">Kiểm kê giảm</option><option value="WASTE">Hao hụt</option></select></label>
          <label>Số lượng<input name="quantity" type="number" min="1" max="1000000" step="1" step="1" required/></label>
          <label>Mã chứng từ<input name="evidence" required minLength={3} maxLength={100}/></label>
          <button className="secondary" disabled={busy}>Ghi điều chỉnh</button>
        </form>
      </details>
      <details className="incidentAction"><summary>Hoàn hàng theo dòng đơn</summary>
        <form className="sellerFinanceMISFilters" onSubmit={submit('POST', row => 'returns/' + row.item_id,
          row => ({item_id:Number(row.item_id),batch_id:Number(selected),condition:row.condition,quantity:Number(row.quantity),evidence:row.evidence,
            refund_case_id: row.refund_case_id || null, incident_event_id: row.incident_event_id ? Number(row.incident_event_id) : null}),load)}>
          <label>Mã dòng đơn<input name="item_id" type="number" min="1" required/></label>
          <label>Số thực nhận<input name="quantity" type="number" min="1" max="1000000" step="1" required/></label>
          <label>Tình trạng<select name="condition"><option value="GOOD">Đạt chất lượng</option><option value="DAMAGED">Hư hỏng</option><option value="EXPIRED">Hết hạn</option></select></label>
          <label>Mã hồ sơ hoàn tiền đã duyệt<input name="refund_case_id" minLength={32} maxLength={32}/></label>
          <label>Mã biên bản kiểm hàng trả (kiện giao thất bại)<input name="incident_event_id" type="number" min="1"/></label>
          <label>Chứng từ nhận hàng<input name="evidence" required minLength={3} maxLength={100}/></label>
          <button className="secondary" disabled={busy}>Ghi nhận hàng hoàn</button>
        </form>
      </details>
    </>}
    <details className="incidentAction">
      <summary>Đối chiếu lô thực xuất trước khi bàn giao</summary>
      {!dispatches.length && <p>Chưa có kiện chờ xác nhận lô.</p>}
      {dispatches.map(parcel => <form key={parcel.id} className="financeBox" onSubmit={submit('PUT', 'dispatches/' + parcel.id,
        row => ({evidence: row.evidence, lots: parcel.lots.map(({code, ...lot}) => lot)}))}>
        <strong>Kiện #{parcel.id}</strong>
        <ul>{parcel.lots.map(lot => <li key={`${lot.item_id}:${lot.batch_id}`}>Dòng #{lot.item_id} · Lô {lot.code} · SL {lot.quantity}</li>)}</ul>
        {parcel.confirmed ? <p>Đã xác nhận số và lô thực xuất</p> : <>
          <label>Mã phiếu soạn đã đối chiếu<input name="evidence" required minLength={3} maxLength={100}/></label>
          <label className="financeConfirm check-card"><input type="checkbox" required/>Hàng bàn giao khớp lô và số lượng trên.</label>
          <button className="secondary" disabled={busy}>Xác nhận lô bàn giao</button>
        </>}
      </form>)}
    </details>
    <form className="sellerFinanceMISFilters" onSubmit={async event => {
      event.preventDefault()
      try { setReport(await api.sellerCosting(shopId,'report?' + new URLSearchParams(period))); setReportedPeriod({...period}); setSelectedSKU('') } catch (error) { setError(error.message) }
    }}>
      <label>Từ ngày<input type="date" value={period.start} onChange={e => setPeriod({...period,start:e.target.value})} required/></label>
      <label>Đến trước<input type="date" value={period.end} onChange={e => setPeriod({...period,end:e.target.value})} required/></label>
      <button className="secondary">Xem giá vốn và lãi gộp</button>
    </form>
    <details className="incidentAction"><summary>Khai chi phí cho kỳ đã chọn</summary>
      <form className="sellerFinanceMISFilters" onSubmit={submit('POST','expense-declarations', row => ({...row,...period}))}>
        <label>Đóng gói (VND)<input name="packing" type="number" min="0" step=".01" required/></label>
        <label>Tổng phí giao nhà bán chịu, gồm phân bổ đã duyệt (VND)<input name="seller_freight" type="number" min="0" step=".01" required/></label>
        <label>Vận hành (VND)<input name="operations" type="number" min="0" step=".01" required/></label>
        <label>Chứng từ tổng hợp<input name="evidence_ref" minLength={3} maxLength={100} required/></label>
        <button className="secondary" disabled={busy}>Xác nhận chi phí kỳ</button>
      </form>
    </details>
    {!!alerts.length && <section className="incidentAction">
      <h4>Copilot kho · Quy tắc từ dữ liệu</h4>
      <ul>{alerts.map((item, index) => <li key={index}>
        {item.product && <strong>{item.product} {item.sku && '· ' + item.sku} </strong>}
        {item.code === 'EXPIRING' && `${item.units} đơn vị hết hạn trong 3 ngày. Kiểm chất lượng và ưu tiên lô FEFO.`}
        {item.code === 'LOW_STOCK' && `Còn ${item.available}, bán ${item.sold_28d} trong 28 ngày. Kiểm tra lịch nhập và hạn bảo quản.`}
        {item.code === 'SLOW' && `Còn ${item.available}, bán ${item.sold_28d} trong 28 ngày. Rà tồn trước khi nhập tiếp.`}
        {item.code === 'WASTE' && `Đã ghi hao hụt ${item.units} đơn vị trong 28 ngày. Xem lịch sử lô.`}
        {item.code === 'LOW_MARGIN' && `Biên đã xác minh ${item.margin_pct}%. Kiểm tra giá vốn và chi phí theo kỳ.`}
      </li>)}</ul>
    </section>}
    {report && <div className="sellerFinanceMISGrid">
      <article>Tồn khả dụng hiện tại<strong>{money(report.inventory_value_vnd)}</strong><small>{report.costed_available_units}/{report.available_units} đơn vị có giá vốn</small></article>
      {report.closed_sale_units!=null&&<article>Hàng chưa giữ · đã đóng ngày bán<strong>{money(report.closed_sale_value_vnd)}</strong><small>{report.closed_sale_units} đơn vị chưa giữ · không nhận đơn mới · chưa ghi hao hụt</small></article>}
      {report.upcoming_sale_units!=null&&<article>Hàng chưa giữ · chưa đến ngày bán<strong>{money(report.upcoming_sale_value_vnd)}</strong><small>{report.upcoming_sale_units} đơn vị chưa giữ · chưa nhận đơn</small></article>}
      <article>Giá vốn hàng bán<strong>{money(report.cogs_vnd)}</strong><small>{report.units_costed}/{report.units_observed} đơn vị có giá vốn</small></article>
      <article>Doanh thu đã quyết toán sau hoàn<strong>{money(report.seller_net_revenue_vnd)}</strong></article>
      {report.carrier_freight_income_vnd!==undefined&&<article>Cước giao qua hãng thuộc Nhà bán<strong>{money(report.carrier_freight_income_vnd)}</strong><small>Đã trừ phần cước hoàn cho Khách theo hồ sơ.</small></article>}
      {report.carrier_invoice_cost_vnd!==undefined&&<article>Chi phí hãng có chứng từ<strong>{money(report.carrier_invoice_cost_vnd)}</strong><small>Đối chiếu trong tổng phí giao khai báo; không trừ thêm lần nữa.</small></article>}
      {report.verified_seller_freight_floor_vnd!==undefined&&<article>Tổng phí giao cần đối chiếu tối thiểu<strong>{money(report.verified_seller_freight_floor_vnd)}</strong><small>Gồm chứng từ hãng và phân bổ giao thất bại đã duyệt.</small></article>}
      {report.declared_freight_covers_verified===false&&<p role="alert">Tổng phí giao khai báo thấp hơn các chứng từ đã xác minh. Chưa thể xác định lợi nhuận sau chi phí.</p>}
      {report.return_timing_review_required&&<p role="status">Hàng hoàn còn thiếu chứng từ xác định thời điểm quyết toán. Giá vốn và lợi nhuận liên quan chưa xác định; lịch sử xuất và hoàn được giữ nguyên.</p>}
      <article>Lãi gộp đã xác minh<strong>{money(report.gross_profit_vnd)}</strong></article>
      <article>Lãi gộp dự kiến<strong>{money(report.forecast_gross_vnd)}</strong></article>
      <article>Giảm giá vốn do hàng tốt nhập lại<strong>{money(report.returned_cogs_adjustment_vnd)}</strong></article>
      <article>Hao hụt có giá vốn ghi nhận<strong>{money(report.recorded_waste_cost_vnd)}</strong><small>{report.unpriced_waste_events} phiếu thiếu giá vốn{report.has_untracked_waste && " · Có hao hụt lịch sử thiếu chứng từ"}</small></article>
      <article>Lợi nhuận sau chi phí<strong>{money(report.operating_profit_vnd)}</strong><small>{report.margin_pct == null ? "Biên lợi nhuận chưa xác định" : "Biên lợi nhuận " + report.margin_pct + "%"}</small></article>
    </div>}
    {report && <details className="incidentAction" open>
      <summary>Chi tiết SKU, nhà cung cấp và doanh thu theo ngày</summary>
      <p>Kỳ {reportedPeriod.start} đến trước {reportedPeriod.end} · Ngày quyết toán và ngày ghi điều chỉnh (UTC+7)</p>
      <button type="button" className="secondary" onClick={async () => {
        try {
          const file = await api.sellerCostingCSV(shopId, reportedPeriod)
          const url = URL.createObjectURL(file)
          const link = document.createElement('a')
          link.href = url; link.download = 'gia-von-va-ton-kho.csv'; link.click()
          window.setTimeout(() => URL.revokeObjectURL(url), 1000)
        } catch (err) { setError(err.message) }
      }}>Xuất CSV</button>
      <label>Lọc SKU<select value={selectedSKU} onChange={event => setSelectedSKU(event.target.value)}>
        <option value="">Tất cả SKU</option>{report.skus.map(row => <option key={row.variant_id} value={row.variant_id}>{row.sku || row.product || 'SKU #' + row.variant_id}</option>)}
      </select></label>
      <ul className="financeList">{report.skus.filter(row => !selectedSKU || String(row.variant_id) === selectedSKU).map(row =>
        <li key={row.variant_id}><strong>{row.product} · {row.sku || 'Chưa có SKU'}</strong>
          <span>Bán {row.sold_units} · Hoàn {row.returned_units} · Hao hụt {row.waste_units}</span>
          <span>Giá vốn {money(row.known ? row.cogs : null)} · Hao hụt {money(row.waste_known ? row.waste_cost : null)}</span>
        </li>)}</ul>
      <h4>Giá vốn theo nhà cung cấp</h4>
      <ul>{report.suppliers.map((row, index) => <li key={index}>{row.name || 'Chưa xác định'} · {row.units} xuất bán · {money(row.known===false?null:row.cogs)}</li>)}</ul>
      <h4>Doanh thu và lãi gộp theo ngày (VND)</h4>
      <div className="inventoryCostChart">
        {report.days.map(day => <div key={day.date} title={day.date + ' · Doanh thu ' + money(day.revenue) + ' · Lãi gộp ' + money(day.gross)}>
          <time>{day.date.slice(5)}</time>
          <div className="inventoryCostBars">{[day.revenue, day.gross].map((value, index) => Number(value) !== 0 && value != null &&
            <i key={index} data-gross={index === 1} data-negative={Number(value) < 0}
              style={{width: 100 * Math.abs(Number(value)) / chartMax + '%'}}/>)}</div>
          <small>{money(day.revenue)} · {money(day.gross)}</small>
        </div>)}
      </div>
    </details>}
    </fieldset>
  </section>
}
