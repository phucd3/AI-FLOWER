import { useEffect, useState } from 'react'
import { api } from '../services/api'
import { money, vnPeriod } from './FinanceMISParts'
import { vietnamDateTime } from '../utils/vietnamTime'

export default function InventoryCosting({ shopId, products }) {
  const [available, setAvailable] = useState(false)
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
  useEffect(() => {
    api.sellerCosting(shopId,'availability').then(state => {
      setAvailable(state.enabled)
      if (state.enabled) return load()
    }).catch(error => setError(error.message))
  }, [shopId])
  const submit = (method, path, transform, refresh = load) => async event => {
    event.preventDefault()
    if (busy) return
    const form = event.currentTarget
    const fields = Object.fromEntries(new FormData(form))
    const payload = transform(fields)
    setBusy(true); setError(''); setMessage('')
    try {
      const target = typeof path === 'function' ? path(payload) : path
      const idempotentKey = form.dataset.request || crypto.randomUUID()
      form.dataset.request = idempotentKey
      await api.sellerCosting(shopId,target,{method,body:JSON.stringify(payload),headers:{'Idempotency-Key':idempotentKey}})
      delete form.dataset.request
      setMessage('Đã ghi nhận.')
      await refresh()
    } catch (error) { setError(error.message) }
    finally { setBusy(false) }
  }
  const chartMax = Math.max(1, ...(report?.days || []).flatMap(row => [Math.abs(Number(row.revenue)), Math.abs(Number(row.gross))]))
  if (!available) return null
  return <section className="dataCard sellerFinanceMIS" aria-label="Nhà cung cấp và giá vốn">
    <h2>Nhà cung cấp và giá vốn</h2>
    {error && <p role="alert" className="formError">{error}</p>}
    {message && <p role="status">{message}</p>}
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
        variant_id:Number(row.variant_id),supplier_id:Number(row.supplier_id), quantity:Number(row.quantity), expires_on:row.expires_on || null}))}>
        <label>SKU<select name="variant_id" required><option value="">Chọn SKU</option>{variants.map(v => <option key={v.id} value={v.id}>{v.sku} · {v.label}</option>)}</select></label>
        <label>Nhà cung cấp<select name="supplier_id" required><option value="">Chọn nhà cung cấp</option>{vendors.filter(v => v.active).map(v => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
        <label>Mã lô<input name="code" required maxLength={80}/></label>
        <label>Số lượng<input type="number" name="quantity" min="1" step="1" required/></label>
        <label>Giá vốn một đơn vị (VND)<input type="number" name="unit_cost" min="0" step=".01" required/></label>
        <label>Ngày nhập<input type="date" name="received_on" required/></label>
        <label>Chính sách<select name="policy"><option value="FEFO">Hoa tươi · ưu tiên hạn gần</option><option value="LONG_LIFE">Bảo quản lâu</option></select></label>
        <label>Hạn dùng<input type="date" name="expires_on"/></label>
        <label>Mã chứng từ<input name="evidence" minLength={3} maxLength={100} required/></label>
        <button className="secondary" disabled={busy}>Ghi phiếu nhập</button>
      </form>
    </details>
    <div className="financeMITable" tabIndex={0}><table><thead><tr><th>Lô / SKU</th><th>Nhà cung cấp</th><th>Hạn dùng</th><th>Tồn khả dụng</th><th>Hao hụt</th><th>Giá vốn</th><th>Phiếu nhập</th></tr></thead>
      <tbody>{lots.map(item => <tr key={item.id}><td>{item.batch_code}<small>{item.sku} · {item.variant} · {vietnamDateTime(item.received_at,{dateStyle:'short'})}</small></td>
        <td>{item.supplier || 'Chưa xác định'}</td><td>{item.expires_at === '9999-12-31' ? 'Dài hạn' : item.expires_at}</td>
        <td>{item.available_quantity}</td><td>{item.wasted_quantity}</td><td>{money(item.unit_cost)}</td><td>{item.receipt_ref || 'Chưa xác định'}</td></tr>)}</tbody></table></div>
    <label>Chọn lô để xem biến động<select value={selected} onChange={async event => {
      const id = event.target.value
      setSelected(id); setHistory([])
      if (id) try { setHistory(await api.sellerCosting(shopId,'lots/' + id + '/history')) } catch (error) { setError(error.message) }
    }}><option value="">Chọn lô</option>{lots.map(item => <option key={item.id} value={item.id}>{item.batch_code} · {item.sku}</option>)}</select></label>
    {selectedLot && <>
      <ul>{history.map(item => <li key={item.id}>{({RECEIPT:'Nhập',COUNT_IN:'Kiểm kê tăng',COUNT_OUT:'Kiểm kê giảm',WASTE:'Hao hụt',RETURN:'Hoàn kho',RETURN_WASTE:'Hàng hoàn hỏng'})[item.action]} · {item.quantity} · {item.evidence_ref} · {vietnamDateTime(item.created_at)}</li>)}</ul>
      <details className="incidentAction"><summary>Điều chỉnh sau kiểm kê</summary>
        <form className="sellerFinanceMISFilters" onSubmit={submit('POST','lots/' + selected + '/adjust', row => ({...row,quantity:Number(row.quantity)}),
          async () => { await load(); setHistory(await api.sellerCosting(shopId,'lots/' + selected + '/history')) })}>
          <label>Lý do<select name="action"><option value="COUNT_IN">Kiểm kê tăng</option><option value="COUNT_OUT">Kiểm kê giảm</option><option value="WASTE">Hao hụt</option></select></label>
          <label>Số lượng<input name="quantity" type="number" min="1" step="1" required/></label>
          <label>Mã chứng từ<input name="evidence" required minLength={3} maxLength={100}/></label>
          <button className="secondary" disabled={busy}>Ghi điều chỉnh</button>
        </form>
      </details>
      <details className="incidentAction"><summary>Hoàn hàng theo dòng đơn</summary>
        <form className="sellerFinanceMISFilters" onSubmit={submit('POST', row => 'returns/' + row.item_id,
          row => ({item_id:Number(row.item_id),batch_id:Number(selected),condition:row.condition,quantity:Number(row.quantity),evidence:row.evidence,
            refund_case_id: row.refund_case_id || null, incident_event_id: row.incident_event_id ? Number(row.incident_event_id) : null}),load)}>
          <label>Mã dòng đơn<input name="item_id" type="number" min="1" required/></label>
          <label>Số thực nhận<input name="quantity" type="number" min="1" required/></label>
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
          <label className="financeConfirm"><input type="checkbox" required/>Hàng bàn giao khớp lô và số lượng trên.</label>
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
      <article>Tồn khả dụng<strong>{money(report.inventory_value_vnd)}</strong><small>{report.costed_available_units}/{report.available_units} đơn vị có giá vốn</small></article>
      <article>Giá vốn hàng bán<strong>{money(report.cogs_vnd)}</strong><small>{report.units_costed}/{report.units_observed} đơn vị có giá vốn</small></article>
      <article>Doanh thu đã quyết toán sau hoàn<strong>{money(report.seller_net_revenue_vnd)}</strong></article>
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
      <ul>{report.suppliers.map((row, index) => <li key={index}>{row.name || 'Chưa xác định'} · {row.units} xuất bán · {money(row.cogs)}</li>)}</ul>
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
  </section>
}
