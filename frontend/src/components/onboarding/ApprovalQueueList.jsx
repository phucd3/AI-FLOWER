import { Bike, ChevronRight, Search, Store } from 'lucide-react'
import EmptyState from './EmptyState'
import { formatTime, roleLabels, statusLabels } from './presentation'

export default function ApprovalQueueList({
  rows, selectedId, onSelect, filters, onFilter, page, loading, error, canAdvance, onPrevious, onNext, onReload,
}) {
  return <section className="approval-surface approval-queue" aria-labelledby="approval-queue-title" aria-busy={loading}>
    <div className="approval-section-head">
      <h3 id="approval-queue-title">Danh sách hồ sơ</h3>
      <p>Tìm kiếm và bộ lọc áp dụng cho trang hiện tại.</p>
    </div>
    <div className="approval-filters">
      <label className="approval-search">
        <span>Tìm theo họ tên</span>
        <span><Search size={17} aria-hidden="true" /><input type="search" value={filters.search}
          onChange={event => onFilter('search', event.target.value)} placeholder="Nhập họ tên" /></span>
      </label>
      <label><span id="approval-filter-role">Vai trò</span><select aria-labelledby="approval-filter-role" value={filters.role} onChange={event => onFilter('role', event.target.value)}>
        <option value="">Tất cả vai trò</option>
        {Object.entries(roleLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
      <label><span id="approval-filter-status">Trạng thái</span><select aria-labelledby="approval-filter-status" value={filters.status} onChange={event => onFilter('status', event.target.value)}>
        <option value="">Tất cả trạng thái</option>
        {Object.entries(statusLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select></label>
    </div>
    {loading ? <p className="approval-feedback" role="status">Đang tải danh sách…</p>
      : error ? <div className="approval-feedback" role="alert"><p>{error}</p><button type="button" className="admin-btn admin-btn-secondary" onClick={onReload}>Thử lại</button></div>
      : rows.length === 0 ? <EmptyState title="Không có hồ sơ phù hợp">Thử đổi bộ lọc hoặc chuyển trang.</EmptyState>
      : <ul className="approval-queue-items">{rows.map(row => {
        const Icon = row.role === 'DRIVER' ? Bike : Store
        const time = formatTime(row.created_at || row.verified_at)
        return <li key={row.id}>
          <button type="button" className="approval-queue-item" aria-current={row.id === selectedId ? 'true' : undefined}
            onClick={() => onSelect(row.id)}>
            <span className="approval-icon"><Icon size={17} aria-hidden="true" /></span>
            <span className="approval-queue-copy">
              <strong>{row.name}</strong>
              <span>{roleLabels[row.role] ?? row.role}</span>
              <span className="approval-badge" data-status={row.status}>{statusLabels[row.status] ?? row.status}</span>
              <span className="approval-queue-description">{row.reason || (row.role === 'DRIVER' ? 'Đăng ký giao hoa' : 'Đăng ký mở gian hàng')}</span>
              {time && <small>{row.created_at ? 'Gửi hồ sơ' : 'Xác thực email'} · {time}</small>}
            </span>
            <ChevronRight size={17} aria-hidden="true" />
          </button>
        </li>
      })}</ul>}
    <div className="approval-pagination" aria-label="Phân trang hồ sơ">
      <button type="button" className="admin-btn admin-btn-secondary" onClick={onPrevious} disabled={loading || page === 1}>Trang trước</button>
      <span>Trang {page}</span>
      <button type="button" className="admin-btn admin-btn-secondary" onClick={onNext} disabled={loading || !canAdvance}>Trang sau</button>
    </div>
  </section>
}
