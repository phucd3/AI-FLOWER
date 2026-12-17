import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../services/api'
import { useStore } from '../context/StoreContext'
import { vietnamDateTime } from '../utils/vietnamTime'
import '../components/voucher-workspace.css'
import '../components/community-center.css'

const money = value => new Intl.NumberFormat('vi-VN').format(Number(value)) + ' đ'
const statusLabels = {
  FOLLOW_REQUIRED: 'Cần theo dõi Shop để sử dụng', UNAVAILABLE: 'Chưa khả dụng hoặc đã hết hạn',
  USAGE_LIMIT: 'Đã dùng hết lượt của bạn', FUNDING_PENDING: 'Chờ phê duyệt tài trợ',
  SEGMENT_INELIGIBLE: 'Chưa thuộc nhóm khách áp dụng', AVAILABLE_TO_SAVE: 'Có thể lưu',
}

export default function VoucherCenter({ enabled = false }) {
  const { user } = useStore()
  const [tab, setTab] = useState('discover')
  const [offset, setOffset] = useState(0)
  const [rows, setRows] = useState(null)
  const [next, setNext] = useState(false)
  const [error, setError] = useState('')
  const [version, setVersion] = useState(0)
  const [busy, setBusy] = useState(null)
  useEffect(() => {
    setRows(null); setError('')
    if (!enabled || user?.role !== 'CUSTOMER') return
    const controller = new AbortController()
    const request = tab === 'following' ? api.communityFollowing(offset, controller.signal)
      : api.communityVouchers(tab === 'saved', offset, controller.signal)
    request.then(data => {
      if (!Array.isArray(data?.items)) throw new Error('Invalid marketing list')
      if (!controller.signal.aborted) { setRows(data.items); setNext(data.has_more === true) }
    }).catch(() => { if (!controller.signal.aborted) setError('Chưa tải được dữ liệu. Vui lòng thử lại.') })
    return () => controller.abort()
  }, [enabled, tab, offset, version, user?.id, user?.role])
  if (!enabled) return <main className="container"><h1>Ưu đãi của bạn</h1><p>Chức năng này chưa được mở trên môi trường hiện tại.</p></main>
  if (user?.role !== 'CUSTOMER') return <main className="container"><h1>Ưu đãi của bạn</h1><p>Hãy đăng nhập tài khoản Khách hàng để xem ưu đãi.</p><Link to="/login">Đăng nhập</Link></main>
  const save = async id => {
    if (busy != null) return
    setBusy(id); setError('')
    try { await api.communitySaveVoucher(id); setVersion(v => v + 1) }
    catch { setError('Chưa lưu được voucher. Điều kiện có thể đã thay đổi; hãy tải lại để kiểm tra.') }
    finally { setBusy(null) }
  }
  return <main className="community-center voucherWorkspace">
    <h1>Ưu đãi của bạn</h1>
    <p>Lưu mã để tìm lại nhanh. Lưu voucher không giữ chỗ ngân sách hoặc lượt dùng; hệ thống kiểm tra điều kiện và tổng tiền khi thanh toán.</p>
    <nav className="communityTabs" aria-label="Mục ưu đãi">
      {[['discover', 'Săn voucher'], ['saved', 'Kho voucher'], ['following', 'Shop đang theo dõi']].map(([key, label]) =>
        <button key={key} type="button" aria-pressed={tab === key} onClick={() => { setTab(key); setOffset(0) }}>{label}</button>)}
      <button type="button" onClick={() => setVersion(v => v + 1)}>Làm mới ưu đãi</button>
    </nav>
    {error && <div role="alert"><p>{error}</p><button type="button" onClick={() => setVersion(v => v + 1)}>Thử lại</button></div>}
    {!error && rows == null && <p role="status">Đang tải…</p>}
    {rows?.length === 0 && <p>{tab === 'following' ? 'Bạn chưa theo dõi Shop nào đang hoạt động.' : tab === 'saved' ? 'Kho voucher của bạn đang trống.' : 'Chưa có voucher được phát hành.'}</p>}
    <ul className="voucherList">{rows?.map(row => tab === 'following'
      ? <li key={row.id}><Link to={'/shop/' + row.id}>{row.name}</Link>{row.city && <p>{row.city}</p>}</li>
      : <li className="voucherEntry communityVoucherCard" key={row.id}>
        <h2>{row.code} · {row.name}</h2>
        <p>{row.discount_type === 'PERCENTAGE' ? Number(row.discount_value) + '%' : money(row.discount_value)}
          {row.max_discount != null && ' · Tối đa ' + money(row.max_discount)}</p>
        <p>Tiền hàng tối thiểu {money(row.min_subtotal)}</p>
        <p>{row.scope === 'SHOP' ? <Link to={'/shop/' + row.shop_id}>Xem Shop áp dụng</Link> : 'Ưu đãi toàn sàn'}{row.followers_only && ' · Dành cho người đang theo dõi Shop'}</p>
        {(row.product_ids.length > 0 || row.variant_ids.length > 0) && <p>Chỉ áp dụng sản phẩm/SKU được chọn; kiểm tra lại tại giỏ hàng.</p>}
        {row.ends_at && <p>Hết hạn: {vietnamDateTime(row.ends_at)}</p>}
        <p role="status">{statusLabels[row.status] || 'Cần kiểm tra lại điều kiện'}</p>
        <button type="button" disabled={busy != null || row.saved || row.status !== 'AVAILABLE_TO_SAVE'} onClick={() => save(row.id)}>
          {busy === row.id ? 'Đang lưu…' : row.saved ? 'Đã lưu' : 'Lưu voucher'}
        </button>
      </li>)}</ul>
    {rows && (offset > 0 || next) && <nav aria-label="Trang ưu đãi" className="voucherToolbar">
      <button type="button" disabled={offset === 0} onClick={() => setOffset(v => Math.max(0, v - 20))}>Trang trước</button>
      <button type="button" disabled={!next} onClick={() => setOffset(v => v + 20)}>Trang sau</button>
    </nav>}
  </main>
}
