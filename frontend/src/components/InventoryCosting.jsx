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
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [selected, setSelected] = useState('')
  const [history, setHistory] = useState([])
  const selectedLot = lots.find(item => item.id === Number(selected))
  const variants = products.flatMap(product => (product.variants || []).filter(variant => variant.sku)
    .map(variant => ({ ...variant, label: product.name + ' · ' + variant.name })))
  const load = async () => {
    const [suppliers, items] = await Promise.all([api.sellerCosting(shopId,'suppliers'),api.sellerCosting(shopId,'lots')])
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
          row => ({item_id:Number(row.item_id),batch_id:Number(selected),condition:row.condition,quantity:Number(row.quantity),evidence:row.evidence}),load)}>
          <label>Mã dòng đơn<input name="item_id" type="number" min="1" required/></label>
          <label>Số thực nhận<input name="quantity" type="number" min="1" required/></label>
          <label>Tình trạng<select name="condition"><option value="GOOD">Đạt chất lượng</option><option value="DAMAGED">Hư hỏng</option><option value="EXPIRED">Hết hạn</option></select></label>
          <label>Chứng từ nhận hàng<input name="evidence" required minLength={3} maxLength={100}/></label>
          <button className="secondary" disabled={busy}>Ghi nhận hàng hoàn</button>
        </form>
      </details>
    </>}
    <form className="sellerFinanceMISFilters" onSubmit={async event => {
      event.preventDefault()
      try { setReport(await api.sellerCosting(shopId,'report?' + new URLSearchParams(period))) } catch (error) { setError(error.message) }
    }}>
      <label>Từ ngày<input type="date" value={period.start} onChange={e => setPeriod({...period,start:e.target.value})} required/></label>
      <label>Đến trước<input type="date" value={period.end} onChange={e => setPeriod({...period,end:e.target.value})} required/></label>
      <button className="secondary">Xem giá vốn và lãi gộp</button>
    </form>
    <details className="incidentAction"><summary>Khai chi phí cho kỳ đã chọn</summary>
      <form className="sellerFinanceMISFilters" onSubmit={submit('POST','expense-declarations', row => ({...row,...period}))}>
        <label>Đóng gói (VND)<input name="packing" type="number" min="0" step=".01" required/></label>
        <label>Phí giao nhà bán chịu (VND)<input name="seller_freight" type="number" min="0" step=".01" required/></label>
        <label>Vận hành (VND)<input name="operations" type="number" min="0" step=".01" required/></label>
        <label>Chứng từ tổng hợp<input name="evidence_ref" minLength={3} maxLength={100} required/></label>
        <button className="secondary" disabled={busy}>Xác nhận chi phí kỳ</button>
      </form>
    </details>
    {report && <div className="sellerFinanceMISGrid">
      <article>Tồn khả dụng<strong>{money(report.inventory_value_vnd)}</strong><small>{report.costed_available_units}/{report.available_units} đơn vị có giá vốn</small></article>
      <article>Giá vốn hàng bán<strong>{money(report.cogs_vnd)}</strong><small>{report.units_costed}/{report.units_observed} đơn vị có giá vốn</small></article>
      <article>Doanh thu đã quyết toán sau hoàn<strong>{money(report.seller_net_revenue_vnd)}</strong></article>
      <article>Lãi gộp<strong>{money(report.gross_profit_vnd)}</strong></article>
      <article>Hao hụt có giá vốn ghi nhận<strong>{money(report.recorded_waste_cost_vnd)}</strong><small>{report.unpriced_waste_events} phiếu thiếu giá vốn{report.has_untracked_waste && " · Có hao hụt lịch sử thiếu chứng từ"}</small></article>
      <article>Lợi nhuận sau chi phí<strong>{money(report.operating_profit_vnd)}</strong><small>{report.margin_pct == null ? "Biên lợi nhuận chưa xác định" : "Biên lợi nhuận " + report.margin_pct + "%"}</small></article>
    </div>}
  </section>
}
