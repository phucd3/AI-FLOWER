import { ArrowLeft, BriefcaseBusiness, FileText, UserRound } from 'lucide-react'
import ApprovalHistory from './ApprovalHistory'
import EmptyState from './EmptyState'
import { formatTime, roleLabels, statusLabels } from './presentation'

function Fields({ items }) {
  return <dl className="approval-fields">{items.filter(([, value]) => value).map(([label, value]) => <div key={label}>
    <dt>{label}</dt><dd>{value}</dd>
  </div>)}</dl>
}

export default function ApprovalDetailCard({ detail, onBack }) {
  const info = detail.details ?? {}
  const business = detail.role === 'SELLER'
    ? [['Tên cửa hàng', info.business_name], ['Địa chỉ cửa hàng', info.shop_address]]
    : [['Loại phương tiện', info.vehicle_type], ['Biển số', info.vehicle_number], ['Khu vực hoạt động', info.service_area]]

  return <>
    <div className="approval-surface approval-detail-head">
      <div><h3>{detail.name}</h3><p>{roleLabels[detail.role] ?? detail.role}</p></div>
      <span className="approval-badge" data-status={detail.status}>{statusLabels[detail.status] ?? detail.status}</span>
      <button type="button" className="admin-btn admin-btn-secondary approval-mobile-back" onClick={onBack}>
        <ArrowLeft size={15} aria-hidden="true" /> Danh sách
      </button>
    </div>
    <section className="approval-surface approval-section">
      <h3><UserRound size={18} aria-hidden="true" /> Thông tin cơ bản</h3>
      <Fields items={[
        ['Họ tên', detail.name], ['Email', detail.email], ['Vai trò', roleLabels[detail.role] ?? detail.role],
        ['Số điện thoại', info.phone], ['Trạng thái', statusLabels[detail.status] ?? detail.status],
        ['Xác thực email (giờ Việt Nam)', formatTime(detail.verified_at)], ['Lý do gần nhất', detail.reason],
      ]} />
    </section>
    <section className="approval-surface approval-section">
      <h3><BriefcaseBusiness size={18} aria-hidden="true" /> Thông tin nghiệp vụ</h3>
      {business.some(([, value]) => value) ? <Fields items={business} /> : <EmptyState title="Chưa có thông tin nghiệp vụ" />}
    </section>
    <section className="approval-surface approval-section">
      <h3><FileText size={18} aria-hidden="true" /> Tài liệu và minh chứng</h3>
      <EmptyState title="Không có tài liệu đính kèm trong dữ liệu hồ sơ" />
    </section>
    <ApprovalHistory decisions={detail.decisions ?? []} />
  </>
}
