import { useId } from 'react'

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
  REVIEW: 'Cần kiểm tra bút toán',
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
    {data?.updated_at && <small>Cập nhật {new Date(data.updated_at).toLocaleString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh' })} (giờ Việt Nam)</small>}
  </div>
}

export function TrendChart({ rows, series, summary, previous }) {
  const titleId = useId()
  const values = rows.flatMap(row => series.map(([key]) => Number(row[key])))
  const high = Math.max(1, ...values)
  const low = Math.min(0, ...values)
  const width = Math.max(350, 125 + rows.length * (series.length * 9 + 12))
  const step = (width - 125) / Math.max(1, rows.length)
  const y = value => 12 + 130 * (high - value) / (high - low)
  return <div>
    <div className="financeMISLegend">{series.map(([, label]) => <span key={label}>{label}</span>)}</div>
    <div className="financeMISChartScroll"><svg width={width} height="173" role="img" aria-labelledby={titleId}>
      <title id={titleId}>Biểu đồ theo thời gian, đơn vị VND</title>
      {[high, 0, ...(low < 0 ? [low] : [high / 2])].map((value, i) => <g key={i}>
        <text x="115" y={y(value) + 4} textAnchor="end">{money(value)}</text>
        <line x1="120" x2={width} y1={y(value)} y2={y(value)} stroke="#d7cdca"/>
      </g>)}
      {rows.map((row, i) => <g key={row.date}>
        {series.map(([key, label], j) => {
          const value = Number(row[key])
          return value === 0 ? null : <rect key={key} tabIndex="0" aria-label={row.date + ' ' + label + ' ' + money(value)}
            className={'misSeries' + j} x={125 + i * step + j * 9} width="8"
            y={Math.min(y(value), y(0))} height={Math.abs(y(value) - y(0))}>
            <title>{row.date} · {label} · {money(row[key])}</title>
          </rect>
        })}
        <text x={125 + i * step} y="161"><title>{row.date}</title>{row.date.slice(5)}</text>
      </g>)}
    </svg></div>
    {previous && <p className="financeMISHint">GMV kỳ này {money(summary.gmv_vnd)} · Kỳ trước {money(previous.gmv_vnd)}</p>}
  </div>
}

export function ParcelTable({ rows, admin = false }) {
  return <div className="financeMITable" tabIndex="0" aria-label="Chi tiết tài chính theo kiện"><table><thead><tr>
    <th>Đơn và kiện</th><th>Quyết toán</th><th>Cửa hàng</th><th>Thanh toán</th><th>Tiền hàng</th>
    <th>Hoa hồng và phí giao</th><th>Hoàn tiền</th><th>Doanh thu nhà bán</th>{admin && <th>Lãi gộp</th>}
  </tr></thead><tbody>
    {rows.map(row => <tr key={row.seller_order_id}>
      <td><b>{row.order_code}</b><small>Kiện #{row.seller_order_id} · {status(row.parcel_status)}</small>
        <small>Tạo {row.created_at?.slice(0, 10)}</small>
        {row.paid_at && <small>Thanh toán {row.paid_at.slice(0, 10)}</small>}</td>
      <td><b>{status(row.revenue_stage)}</b>{row.settled_at && <small>{row.settled_at.slice(0, 10)} · {status(row.ledger_status)} · {status(row.settlement_custody)}</small>}
        {row.ledger_id && <small>Bút toán #{row.ledger_id} · {money(row.wallet_credit_vnd)}</small>}</td>
      <td>{row.shop_name}</td><td>{status(row.payment_method)}<small>{status(row.payment_status)}</small>
        {Number(row.cod_unconfirmed_vnd) > 0 && <small>{money(row.cod_unconfirmed_vnd)} COD chưa xác nhận</small>}
        {Number(row.cod_pending_vnd) > 0 && <small>{money(row.cod_pending_vnd)} báo thu chờ duyệt</small>}</td>
      <td>{money(row.goods_vnd)}</td>
      <td>{money(row.commission_vnd)} hoa hồng<small>{money(row.shipping_charge_vnd)} phí giao</small>
        {row.shipping_cost_vnd != null && <small>{money(row.shipping_cost_vnd)} chi phí giao</small>}</td>
      <td>{money(row.refund_vnd)}</td><td>{money(row.seller_revenue_vnd)}{row.seller_revenue_estimated && <small>Ước tính</small>}</td>
      {admin && <td>{money(row.gross_platform_profit_vnd)}</td>}
    </tr>)}
    {!rows.length && <tr><td colSpan={admin ? 9 : 8}>Không có kiện phù hợp.</td></tr>}
  </tbody></table></div>
}

export function RevenueStages({ summary }) {
  return <div className="financeMISBalances">
    {Object.entries(summary.revenue_stages || {}).map(([stage, amount]) => <p key={stage}><span>{status(stage)}</span><b>{money(amount)}</b></p>)}
  </div>
}
