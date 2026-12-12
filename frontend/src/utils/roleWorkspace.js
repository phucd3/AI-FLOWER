import { parseApiTimestamp } from './vietnamTime.js'
import { isSellerOrderActive } from './sellerOrderSummary.js'

export const SELLER_WORKSPACES = [
  { label: 'Điều hành', items: [{ key: 'overview', label: 'Tổng quan', description: 'Tình hình cửa hàng và công việc cần ưu tiên.' }, { key: 'orders', label: 'Đơn hàng', description: 'Tìm đơn, theo dõi giao nhận và xử lý theo trạng thái.' }, { key: 'incidents', label: 'Sự cố đơn hàng', commercial: true, description: 'Nguyên nhân, vai trò xử lý và chứng từ của từng kiện.' }] },
  { label: 'Thương mại', items: [{ key: 'products', label: 'Sản phẩm', description: 'Danh mục, biến thể, giá và trạng thái hiển thị.' }, { key: 'inventory', label: 'Tồn kho', description: 'Số lượng khả dụng, lô hàng, hạn dùng và giá vốn.' }, { key: 'shop', label: 'Cửa hàng', description: 'Thông tin shop, trang trí, lịch nghỉ giao và quy cách đóng gói.' }] },
  { label: 'Phát triển', items: [{ key: 'finance', label: 'Ví doanh thu', description: 'Phân biệt khoản dự kiến, đã quyết toán và nghĩa vụ cần đối soát.' }, { key: 'crm', label: 'Khách hàng', commercial: true, description: 'Hồ sơ khách hàng và hoạt động chăm sóc.' }, { key: 'copilot', label: 'AI Copilot', description: 'Cảnh báo và đề xuất dựa trên dữ liệu của cửa hàng.' }] },
  { label: 'Hệ thống', items: [{ key: 'settings', label: 'Bảo mật', description: 'Tài khoản, mật khẩu và kết nối đăng nhập.' }] },
]
const ACADEMIC_ADMIN_WORKSPACES = [
  { label: 'Tổng quan', items: [{ key: 'overview', label: 'Tổng quan', description: 'Công việc ưu tiên và trạng thái vận hành toàn sàn.' }] },
  { label: 'Vận hành', items: [{ key: 'incidents', label: 'Yêu cầu đơn hàng', commercial: true, description: 'Hồ sơ sự cố, chứng từ và người xử lý tiếp theo.' }, { key: 'deliveries', label: 'Vận đơn & Tuyến giao', description: 'Điều phối, bàn giao, đối soát COD và bằng chứng giao hàng.' }, { key: 'drivers', label: 'Đội ngũ Tài xế', description: 'Năng lực, trạng thái và hồ sơ tài xế.' }] },
  { label: 'Thương mại', items: [{ key: 'orders', label: 'Toàn bộ Đơn hàng', description: 'Tìm kiếm và đối chiếu trạng thái đơn, thanh toán và lịch giao.' }, { key: 'catalogCategories', label: 'Danh mục sản phẩm', commercial: true, description: 'Quản lý phân loại sản phẩm toàn sàn.' }, { key: 'reviews', label: 'Đánh giá sản phẩm', description: 'Quản lý đánh giá và kiểm chứng quyền phản hồi.' }, { key: 'onboarding', label: 'Duyệt hồ sơ', description: 'Tiếp nhận hồ sơ tham gia sàn theo quyền hiện có.' }] },
  { label: 'Tài chính', items: [{ key: 'sellerFinance', label: 'Đối soát nhà bán', description: 'Quyết toán, nghĩa vụ và hồ sơ tài chính có kiểm soát.' }, { key: 'wallets', label: 'Ví & Dòng tiền', description: 'Tra cứu số dư và sổ giao dịch. Các thao tác chịu cổng tài chính.' }] },
  { label: 'Khách hàng', items: [{ key: 'crm', label: 'Khách hàng & CRM', commercial: true, description: 'Chăm sóc khách hàng và phân tích quan hệ.' }] },
  { label: 'MIS', items: [{ key: 'mis', label: 'Báo cáo & Phân tích', description: 'Báo cáo theo kỳ, bộ lọc, nguồn dữ liệu và drill-down.' }, { key: 'copilot', label: 'AI Copilot vận hành', description: 'Chỉ số và gợi ý hỗ trợ quyết định; không tự thực hiện giao dịch.' }] },
  { label: 'Hệ thống', items: [{ key: 'users', label: 'Người dùng & Cửa hàng', description: 'Tài khoản, vai trò và trạng thái các cửa hàng.' }] },
]

export const ADMIN_WORKSPACES = [
  { label: 'Dashboard và MIS', items: [{ key: 'overview', label: 'Tổng quan', description: 'Công việc ưu tiên và trạng thái vận hành toàn sàn.' }, { key: 'mis', label: 'Báo cáo & Phân tích', description: 'Báo cáo theo kỳ, bộ lọc, nguồn dữ liệu và drill-down.' }, { key: 'copilot', label: 'AI Copilot vận hành', description: 'Gợi ý hỗ trợ quyết định từ dữ liệu; không tự thực hiện giao dịch.' }] },
  { label: 'Trung tâm hồ sơ', items: [{ key: 'incidents', label: 'Yêu cầu đơn hàng', commercial: true, description: 'Hàng đợi sự cố, chứng từ, hạn xử lý và bước tiếp theo.' }, { key: 'onboarding', label: 'Duyệt hồ sơ', description: 'Duyệt đăng ký nhà bán và tài xế theo quyền hiện có.' }] },
  { label: 'Đơn hàng và vận hành', items: [{ key: 'orders', label: 'Toàn bộ Đơn hàng', description: 'Tìm đơn, đối chiếu thanh toán và tiến trình xử lý.' }] },
  { label: 'Vận đơn và tài xế', items: [{ key: 'deliveries', label: 'Vận đơn & Tuyến giao', description: 'Điều phối, bàn giao, COD và bằng chứng giao hàng.' }, { key: 'drivers', label: 'Đội ngũ Tài xế', description: 'Năng lực, trạng thái và hồ sơ tài xế.' }] },
  { label: 'Nhà bán và sản phẩm', items: [{ key: 'catalogCategories', label: 'Danh mục sản phẩm', commercial: true, description: 'Quản lý phân loại sản phẩm toàn sàn.' }, { key: 'reviews', label: 'Đánh giá sản phẩm', description: 'Quản lý đánh giá và quyền phản hồi.' }] },
  { label: 'Tài khoản và CRM', items: [{ key: 'users', label: 'Người dùng & Cửa hàng', description: 'Tài khoản, vai trò và trạng thái nhà bán.' }, { key: 'crm', label: 'Khách hàng & CRM', commercial: true, description: 'Hồ sơ khách hàng và hoạt động chăm sóc.' }] },
  { label: 'Tài chính và đối soát', items: [{ key: 'sellerFinance', label: 'Đối soát nhà bán', description: 'Thanh toán, nghĩa vụ, hồ sơ hoàn và lịch sử tài chính.' }, { key: 'wallets', label: 'Ví & Dòng tiền', description: 'Tra cứu số dư và sổ giao dịch theo quyền.' }] },
  { label: 'Hệ thống', items: [{ key: 'system', label: 'Cấu hình & Nhật ký', commercial: true, description: 'Trạng thái vận hành chỉ đọc và truy cập lịch sử hồ sơ.' }] },
]
const VOUCHERS = { key: 'vouchers', label: 'Voucher', commercial: true, description: 'Tra cứu mã ưu đãi và tạo voucher theo quyền hiện có.' }

export function workspaceGroups(groups, commercial, unavailable = []) {
  const source = groups === ADMIN_WORKSPACES && !commercial ? ACADEMIC_ADMIN_WORKSPACES : groups
  return source.map(group => {
    const includeVouchers = (groups === ADMIN_WORKSPACES && group.label === 'Nhà bán và sản phẩm')
      || (groups === SELLER_WORKSPACES && group.label === 'Thương mại')
    const items = includeVouchers ? [...group.items, VOUCHERS] : group.items
    return { ...group, items: items.filter(item => (!item.commercial || commercial) && !unavailable.includes(item.key)) }
  }).filter(group => group.items.length)
}
export function workspaceTab(params, groups) {
  const wanted = params.get('tab')
  return groups.flatMap(group => group.items).some(item => item.key === wanted) ? wanted : 'overview'
}
export function workspaceParams(params, tab) {
  const next = new URLSearchParams(params)
  if (tab === 'overview') next.delete('tab'); else next.set('tab', tab)
  // A detail or action belongs to the workspace where it was opened.
  for (const key of ['incident', 'parcel', 'case', 'action']) next.delete(key)
  return next
}
export function filterOrderRows(rows, query = '', status = 'ALL') {
  const normalize = value => String(value ?? '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd')
  const needle = normalize(query.trim()).slice(0, 200)
  return rows.filter(row => (status === 'ALL' || row.status === status) && (!needle ||
    [row.id, row.order_id, row.order_code, row.customer_name, row.customer_phone, row.shipping_address, row.shop_name, ...(row.items || []).map(item => item.product_name)].some(value => normalize(value).includes(needle))))
}
export function recordActionAvailable(commercial, mode, status, row, action) {
  if (!commercial) return true
  if (status !== 'ready' || mode?.demo_read_only !== false) return false
  if (Object.hasOwn(mode, 'operations') && typeof mode.operations?.operational_guard !== 'boolean') return false
  if (mode.operations?.operational_guard === true) return mode.operations.cod_checkout === true && row?.operations?.[action] === true
  return row?.operations?.[action] !== false
}
export function durationMinutes(value) {
  if (value == null || value === '' || typeof value === 'boolean' || !Number.isFinite(Number(value))) return 'Chưa xác định'
  const minutes = Math.floor(Math.abs(Number(value)))
  if (minutes === 0) return 'Dưới 1 phút'
  const days = Math.floor(minutes / 1440), hours = Math.floor(minutes % 1440 / 60), rest = minutes % 60
  return [days && `${days} ngày`, hours && `${hours} giờ`, rest && `${rest} phút`].filter(Boolean).join(' ')
}
export function orderDeadline(order) {
  const supplied = parseApiTimestamp(order.sla?.sla_end_at || order.delivery?.sla_deadline_at)
  if (supplied) return supplied
  const end = order.requested_time_slot?.split('-').pop()?.trim()
  return order.requested_delivery_date && /^\d{2}:\d{2}$/.test(end || '')
    ? parseApiTimestamp(`${order.requested_delivery_date}T${end}:00+07:00`) : null
}
export function overdueLabel(order, now = new Date()) {
  const deadline = orderDeadline(order)
  return deadline && deadline < now ? 'Quá hạn ' + durationMinutes((now - deadline) / 60000) : 'Chưa có mốc quá hạn'
}
const amount = value => value == null || typeof value === 'boolean' || String(value).trim() === ''
  || !Number.isFinite(Number(value)) ? null : Number(value)
export function sellerFinanceSnapshot(orders, loaded) {
  if (!loaded || !Array.isArray(orders)) return { expected: null, settled: null, unresolved: null }
  const estimated = orders.filter(order => order.settled_revenue == null && (isSellerOrderActive(order)
    || (order.status === 'DELIVERED' && order.payment_status !== 'REFUNDED')))
  const settled = orders.filter(order => order.settled_revenue != null)
  const sum = (rows, field) => rows.some(row => amount(row[field]) == null) ? null : rows.reduce((value, row) => value + amount(row[field]), 0)
  return { expected: sum(estimated, 'seller_payout'), settled: sum(settled, 'settled_revenue'),
    unresolved: estimated.filter(order => order.status === 'DELIVERED').length }
}
