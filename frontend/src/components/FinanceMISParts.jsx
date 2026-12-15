import { useEffect, useId, useRef, useState } from 'react'
import { vietnamDateTime } from '../utils/vietnamTime'

export const money = value => value == null ? 'Chưa có số liệu' : new Intl.NumberFormat('vi-VN', {
  style: 'currency', currency: 'VND', maximumFractionDigits: 2,
}).format(Number(value))

export const status = value => ({
  CONFIRMED: 'Đã xác nhận', PREPARING: 'Đang chuẩn bị', READY: 'Sẵn sàng',
  DELIVERING: 'Đang giao', DELIVERED: 'Đã giao', CANCELLED: 'Đã hủy', FAILED: 'Giao thất bại',
  PENDING: 'Đang chờ', PAID: 'Đã thanh toán', PARTIALLY_PAID: 'Thanh toán một phần',
  REFUNDED: 'Đã hoàn', PARTIALLY_REFUNDED: 'Hoàn một phần', WALLET: 'Ví', PAYOS: 'payOS',
  SETTLED: 'Đã quyết toán', NOT_DELIVERED: 'Chưa giao', NOT_PAID: 'Chưa thu đủ tiền',
  RECONCILIATION: 'Đã giao, cần đối soát', ELIGIBLE: 'Đủ điều kiện nghiệp vụ', EXCLUDED: 'Ngoài phạm vi quyết toán',
  PLATFORM: 'Nền tảng giữ', DIRECT: 'Thu trực tiếp', APPROVED: 'Đã duyệt', REJECTED: 'Đã từ chối', MATCHED: 'Khớp sổ ví', NO_CREDIT: 'Không phát sinh ghi có',
  REVIEW: 'Cần kiểm tra bút toán', COD_REVIEW: 'COD báo thu chờ đối soát',
  COD_UNCONFIRMED: 'COD chưa xác nhận thu', PAYMENT_REVIEW: 'Thanh toán cần kiểm tra',
  EARLY: 'Giao sớm', ON_TIME: 'Đúng SLA', LATE: 'Giao trễ', AT_RISK: 'Nguy cơ trễ',
  CREATED: 'Mới tạo', SEARCHING_DRIVER: 'Đang tìm tài xế', DRIVER_ASSIGNED: 'Đã phân công',
  DRIVER_ACCEPTED: 'Tài xế đã nhận', DRIVER_TO_SHOP: 'Tài xế đang đến shop', ARRIVED_AT_SHOP: 'Tài xế đã đến shop',
  PICKED_UP: 'Đã lấy hàng', DRIVER_TO_CUSTOMER: 'Đang giao', ARRIVED_AT_CUSTOMER: 'Đã tới điểm giao',
  RETURN_PENDING: 'Chờ trả hàng', EXPIRED: 'Hết hạn', WAIT_RETURN: 'Chờ trả hàng', WAIT_REFUND: 'Chờ hoàn tiền', WAIT_REDELIVERY: 'Có đề nghị giao lại',
  RETURNED: 'Đã trả hàng', UNPAID: 'Chưa thanh toán', READY_FOR_PICKUP: 'Chờ lấy hàng',
  OVERDUE: 'Quá hạn', OPEN: 'Trong hạn', UNKNOWN: 'Thiếu mốc',
  FAST: 'Giao nhanh', EXPRESS: 'Giao nhanh', STANDARD: 'Giao theo khung', SCHEDULED: 'Giao theo khung',
}[value] || value)

export function vnPeriod(days) {
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Ho_Chi_Minh' }).format(new Date())
  const offset = n => new Date(Date.parse(today) + n * 86400000).toISOString().slice(0, 10)
  return { start: offset(1 - days), end: offset(1) }
}

export function BasisFilter({ value, onChange }) {
  return <label><span>Mốc ngày</span><select value={value} onChange={onChange}>
    <option value="created">Ngày tạo đơn</option><option value="paid">Ngày thanh toán</option>
    <option value="settled">Ngày quyết toán</option>
  </select></label>
}

export function ReportMeta({ data, quick }) {
  return <div className="financeMISDrill">
    {[7, 30, 90].map(days => <button key={days} type="button" onClick={() => quick(vnPeriod(days))}>{days} ngày</button>)}
    {data?.updated_at && <small>Cập nhật {vietnamDateTime(data.updated_at)} (giờ Việt Nam)</small>}
  </div>
}

export function TrendChart({ rows: fullRows, series, summary, previous, trimEmpty = false }) {
  const titleId = useId()
  const viewport = useRef(null)
  const [viewportWidth, setViewportWidth] = useState(0)
  useEffect(() => {
    const target = viewport.current
    const observer = new ResizeObserver(([entry]) => setViewportWidth(entry.contentRect.width))
    observer.observe(target)
    return () => observer.disconnect()
  }, [])
  const amount = value => value == null || value === '' || !Number.isFinite(Number(value))
    ? null : Number(value)
  const hasAmounts = row => series.some(([key]) => amount(row[key]) !== 0)
  const first = fullRows.findIndex(hasAmounts)
  const last = fullRows.findLastIndex(hasAmounts)
  const rows = trimEmpty && first >= 0 ? fullRows.slice(first, last + 1) : fullRows
  const values = rows.flatMap(row => series.map(([key]) => amount(row[key]))).filter(value => value !== null)
  const high = Math.max(1, ...values)
  const low = Math.min(0, ...values)
  const step = Math.max(series.length * 11 + 10, viewportWidth / Math.max(1, rows.length))
  const width = step * Math.max(1, rows.length)
  const y = value => 12 + 130 * (high - value) / (high - low)
  const ticks = [high, 0, low < 0 ? low : high / 2]
  const hasMissing = rows.some(row => series.some(([key]) => amount(row[key]) === null))
  return <div>
    {hasMissing && <p className="financeMISHint">Dấu ? biểu thị chưa có số liệu.</p>}
    <div className="financeMISLegend">{series.map(([, label]) => <span key={label}>{label}</span>)}</div>
    <div className="financeMISChart">
      <svg width="90" height="173" aria-label="Trục tiền Việt Nam đồng">
        {ticks.map(value => <text key={value} x="84" y={y(value) + 4} textAnchor="end">{money(value)}</text>)}
      </svg>
      <div ref={viewport} className="financeMISChartScroll" tabIndex="0">
        <svg width={width} height="173" role="img" aria-labelledby={titleId}>
          <title id={titleId}>Biểu đồ theo thời gian, đơn vị VND</title>
          {ticks.map(value => <line key={value} x1="0" x2={width} y1={y(value)} y2={y(value)} stroke="#d7cdca"/>)}
          {rows.map((row, i) => <g key={row.date}>
            {series.map(([key, label], j) => {
              const value = amount(row[key])
              const x = i * step + (step - series.length * 11) / 2 + j * 11
              if (value === null) return <text key={key} tabIndex="0" x={x + 4} y="147" textAnchor="middle"
                aria-label={row.date + ' ' + label + ' chưa có số liệu'}>?
                <title>{row.date} · {label} · Chưa có số liệu</title>
              </text>
              return value === 0 ? null : <rect key={key} tabIndex="0" aria-label={row.date + ' ' + label + ' ' + money(value)}
                className={'misSeries' + j} x={x} width="9"
                y={Math.min(y(value), y(0))} height={Math.abs(y(value) - y(0))}>
                <title>{row.date} · {label} · {money(row[key])}</title>
              </rect>
            })}
            <text x={(i + .5) * step} y="161" textAnchor="middle"><title>{row.date}</title>{row.date.slice(5)}</text>
          </g>)}
        </svg>
      </div>
    </div>
    {previous && <div className="financeMISComparison">
      {series.filter(([, , summaryKey]) => summaryKey).map(([key, label, summaryKey]) => <p key={key}>
        <strong>{label}</strong> · {money(summary[summaryKey])} kỳ này · {money(previous[summaryKey])} kỳ trước
      </p>)}
    </div>}
  </div>
}

export function DeliveryKPIs({ summary, onSelect }) {
  const rates = [
    ['Hoàn thành đơn', summary.order_completion_pct, summary.completed_orders, summary.order_denominator, 'Đơn đã giao / toàn bộ đơn trong kỳ'],
    ['Tiến độ giao', summary.delivery_progress_pct, summary.delivered_parcels, summary.delivery_denominator, 'Kiện đã giao / kiện hợp lệ'],
    ['Giao thành công', summary.delivery_success_pct, summary.delivered_parcels, summary.delivery_outcomes, 'Kiện đã giao / kiện đã có kết quả cuối cùng'],
    ['Đúng SLA', summary.sla_on_time_pct, summary.sla_counts?.ON_TIME, summary.sla_evaluated, 'Đúng hạn / kiện đã giao có đủ mốc để đánh giá'],
  ]
  return <div className="financeMISKpis">{rates.map(([label, value, numerator, denominator, formula], index) =>
    <button className="financeMISMetric" type="button" key={label} onClick={() => onSelect(index === rates.length - 1 ? 'sla' : 'delivered')}>
      <span>{label}</span><strong>{value == null ? 'Chưa có mẫu' : value.toLocaleString('vi-VN') + '%'}</strong>
      <small>{numerator ?? 0}/{denominator ?? 0} · {formula}</small>
    </button>)}</div>
}

export function SLAAlerts({ rows, onSelect }) {
  if (!rows?.length) return null
  return <section className="financeMISCard financeMISAlerts"><h3>Cần điều phối</h3>
    <ul>{rows.map(row => <li key={row.seller_order_id}>
      <button type="button" className="secondary smallBtn" onClick={() => onSelect(row.seller_order_id)}>{row.order_code} · kiện #{row.seller_order_id}</button>
      <strong>{status(row.sla_status)}{row.sla_minutes != null && ' ' + row.sla_minutes.toLocaleString('vi-VN') + ' phút'}</strong>
      <span>{status(row.delivery_mode)} · Tiền hàng {money(row.goods_vnd)} · {row.sla_status === 'OVERDUE' ? 'Đã qua hạn giao' : 'Gần hạn hoặc ETA vượt hạn'}. Kiểm tra vị trí chuyến và điều phối tài xế.</span>
    </li>)}</ul>
  </section>
}

export function BreakdownBars({ entries }) {
  const max = Math.max(1, ...entries.map(([, amount]) => Number(amount || 0)))
  return <ul className="financeMISBreakdown">{entries.map(([label, amount]) => <li key={label}>
    <span>{label}</span><strong>{money(amount)}</strong>
    <div className="financeMISBarTrack" aria-hidden="true">{Number(amount) > 0 && <i style={{ width: (Number(amount) / max * 100) + '%' }}/>}</div>
  </li>)}</ul>
}

export function ParcelTable({ rows, admin = false, onIncident }) {
  return <div className="financeMITable" tabIndex="0" aria-label="Chi tiết tài chính theo kiện"><table><thead><tr>
    <th>Đơn và kiện</th><th>Quyết toán</th><th>Cửa hàng</th><th>Thanh toán</th><th>Tiền hàng</th>
    <th>Hoa hồng và phí giao</th><th>Hoàn tiền</th><th>Doanh thu nhà bán</th>{admin && <th>Lãi gộp</th>}
  </tr></thead><tbody>
    {rows.map(row => <tr key={row.seller_order_id}>
      <td>{onIncident && row.job_id
        ? <button type="button" className="incidentLink" onClick={() => onIncident(row.seller_order_id)}>{row.order_code}</button>
        : <b>{row.order_code}</b>}<small>Kiện #{row.seller_order_id} · {status(row.parcel_status)}{row.dispatch_no_driver ? ' · Dừng giao do thiếu tài xế' : ''}</small>
        <small>Tạo {row.created_at?.slice(0, 10)}</small>
        {row.paid_at && <small>Thanh toán {row.paid_at.slice(0, 10)}</small>}</td>
      <td><b>{status(row.revenue_stage)}</b>{row.settled_at && <small>{row.settled_at.slice(0, 10)} · {status(row.ledger_status)} · {status(row.settlement_custody)}</small>}
        {row.ledger_id && <small>Bút toán #{row.ledger_id} · {money(row.wallet_credit_vnd)}</small>}</td>
      <td>{row.shop_name}
        <small>{status(row.delivery_mode)} · {status(row.sla_status)}</small>
        {row.delivery_attempt_count > 1 && <small>{row.delivery_attempt_count} lần giao · {row.failed_attempt_count} lần lỗi</small>}
        {row.sla_minutes != null && <small>{row.sla_minutes.toLocaleString('vi-VN')} phút</small>}
        {row.sla_end_at && <small>Hạn {row.sla_end_at.slice(0, 16).replace('T', ' ')}</small>}
        {row.delivered_at && <small>Giao {row.delivered_at.slice(0, 16).replace('T', ' ')}</small>}
      </td><td>{status(row.payment_method)}<small>{status(row.payment_stage ?? row.payment_status)}</small>
        {Number(row.cod_unconfirmed_vnd) > 0 && <small>{money(row.cod_unconfirmed_vnd)} COD chưa xác nhận</small>}
        {Number(row.cod_pending_vnd) > 0 && <small>{money(row.cod_pending_vnd)} báo thu chờ duyệt</small>}</td>
      <td>{money(row.goods_vnd)}</td>
      <td>{money(row.commission_vnd)} hoa hồng<small>{money(row.shipping_charge_vnd)} phí giao{row.fulfillment_method==='EXTERNAL'?' thuộc Nhà bán':''}</small>
        {row.shipping_cost_vnd != null && <small>{money(row.shipping_cost_vnd)} chi phí {row.fulfillment_method==='EXTERNAL'?'hãng do Nhà bán chịu':'giao'}</small>}</td>
      <td>{money(row.refund_vnd)}</td><td>{money(row.seller_revenue_vnd)}{row.seller_revenue_estimated && <small>Ước tính</small>}</td>
      {admin && <td>{money(row.gross_platform_profit_vnd)}</td>}
    </tr>)}
    {!rows.length && <tr><td colSpan={admin ? 9 : 8}>Không có kiện phù hợp.</td></tr>}
  </tbody></table></div>
}

export function RevenueStages({ summary }) {
  return <>
    <BreakdownBars entries={Object.entries(summary.revenue_stages || {}).map(([stage, amount]) => [status(stage), amount])}/>
    <small>{summary.settled_parcels ?? 0} kiện đã quyết toán · {summary.settlement_pct == null ? 'Chưa phát sinh' : summary.settlement_pct.toLocaleString('vi-VN') + '% số kiện trong phạm vi quyết toán'}</small>
  </>
}
