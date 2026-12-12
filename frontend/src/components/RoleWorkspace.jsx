import { ArrowRight, BarChart3, Boxes, CircleHelp, ClipboardList, LayoutDashboard, PanelLeftClose, PanelLeftOpen, Search, Settings, ShieldCheck, Sparkles, Store, Truck, Users, Wallet } from 'lucide-react'
import { useRef, useState } from 'react'
import { vietnamDateTime } from '../utils/vietnamTime'
import './role-workspace.css'

const icons = { overview: LayoutDashboard, orders: ClipboardList, products: Store, inventory: Boxes,
  deliveries: Truck, drivers: Truck, incidents: ShieldCheck, finance: Wallet, sellerFinance: Wallet,
  wallets: Wallet, vouchers: ClipboardList, crm: Users, users: Users, mis: BarChart3, copilot: Sparkles, settings: Settings, system: Settings }

export function WorkspaceNav({ groups, tab, onChange, role, counts = {}, collapsed = false, onToggle }) {
  const items = groups.flatMap(group => group.items)
  const move = event => {
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End'].includes(event.key)) return
    const tabs = [...event.currentTarget.querySelectorAll('[role="tab"]')]
    const current = tabs.indexOf(event.target)
    if (current < 0) return
    event.preventDefault()
    const direction = ['ArrowLeft', 'ArrowUp'].includes(event.key) ? -1 : 1
    const index = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1 : (current + direction + tabs.length) % tabs.length
    tabs[index].focus()
    if (index !== current) onChange(items[index].key, { replace: true })
  }
  return <nav className={`roleSidebar${collapsed ? ' isCollapsed' : ''}`} aria-label={role === 'seller' ? 'Các nhóm quản lý cửa hàng' : 'Các nhóm quản trị'}>
    <div className="roleSidebarBrand"><span>AF</span><div><b>{role === 'seller' ? 'Seller Center' : 'Admin Center'}</b><small>Không gian làm việc</small></div>
      {onToggle && <button type="button" className="roleSidebarToggle" aria-label={collapsed ? 'Mở rộng thanh điều hướng' : 'Thu gọn thanh điều hướng'} aria-expanded={!collapsed} onClick={onToggle}>{collapsed ? <PanelLeftOpen size={17}/> : <PanelLeftClose size={17}/>}</button>}
    </div>
    <label className="roleMobileWorkspace">{role === 'admin' && onToggle ? 'Chọn mục quản trị' : 'Chuyển workspace'}<select value={tab} onChange={event => onChange(event.target.value)}>
      {groups.map(group => <optgroup key={group.label} label={group.label}>{group.items.map(item => <option key={item.key} value={item.key}>{item.label}</option>)}</optgroup>)}
    </select></label>
    <div className="roleTabGroups" role="tablist" aria-label={role === 'seller' ? 'Quản lý shop' : 'Điều hướng quản trị'} aria-orientation="vertical" onKeyDown={move}>
      {groups.map(group => <div className="roleNavGroup" key={group.label} role="presentation"><p role="presentation">{group.label}</p>
        {group.items.map(item => { const Icon = icons[item.key] || Store; return <button key={item.key} type="button"
          role="tab" id={`${role}-tab-${item.key}`} aria-selected={tab === item.key} aria-controls={`${role}-workspace-panel`}
          aria-label={collapsed ? item.label : undefined} title={collapsed ? item.label : undefined}
          tabIndex={tab === item.key ? 0 : -1} className={tab === item.key ? 'isActive' : ''} onClick={() => onChange(item.key)}>
          <Icon size={17} aria-hidden="true"/><span>{item.label}</span>{Number.isSafeInteger(counts[item.key]) && counts[item.key] >= 0 && <small aria-label={`${counts[item.key]} hồ sơ`}>{counts[item.key]}</small>}
        </button> })}
      </div>)}
    </div>
  </nav>
}
export function WorkspaceHeading({ groups, tab, onHome }) {
  const group = groups.find(group => group.items.some(item => item.key === tab))
  const item = group?.items.find(item => item.key === tab)
  return <header className="rolePageHeading">{onHome ? <nav className="workspaceBreadcrumb" aria-label="Đường dẫn trang"><button type="button" onClick={onHome}>Admin Center</button><span aria-hidden="true">/</span><span>{group?.label}</span></nav> : <span>{group?.label}</span>}<h2>{item?.label}</h2><p>{item?.description}</p></header>
}
export function WorkspaceFinder({ groups, onChange }) {
  const [query, setQuery] = useState('')
  const input = useRef(null)
  const normalize = value => value.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/g, 'd')
  const matches = query.trim() ? groups.flatMap(group => group.items).filter(item => normalize(item.label+' '+item.description).includes(normalize(query.trim()))) : []
  const open = item => { onChange(item.key); setQuery(''); input.current?.focus() }
  return <div className="workspaceFinder"><form onSubmit={event => { event.preventDefault(); if (matches[0]) open(matches[0]) }}>
    <label><Search size={17} aria-hidden="true"/><input ref={input} type="search" maxLength={80} value={query} aria-label="Tìm chức năng quản trị" placeholder="Tìm chức năng quản trị…" onChange={event => setQuery(event.target.value)} onKeyDown={event => { if (event.key==='Escape') setQuery('') }}/></label>
  </form>{query.trim() && <div className="workspaceFinderResults"><p role="status">{matches.length} chức năng phù hợp · Enter mở kết quả đầu tiên</p><ul>{matches.slice(0,8).map(item => <li key={item.key}><button type="button" onClick={() => open(item)}>{item.label}<ArrowRight size={14}/></button></li>)}</ul></div>}</div>
}
export function WorkspaceMetric({ label, value, unit, period, source, definition, onClick, tone = '' }) {
  return <article className={`roleMetric ${tone}`}><div className="roleMetricLabel">{label}</div><strong>{value == null ? 'Chưa xác định' : value}</strong>
    <small>{unit} · {period}</small>
    <details><summary><CircleHelp size={13} aria-hidden="true"/> Định nghĩa & nguồn</summary><p>{definition}</p><p>Nguồn: {source}.</p></details>
    {onClick && <button type="button" className="roleTextAction" onClick={onClick}>Xem chi tiết <ArrowRight size={13} aria-hidden="true"/></button>}
  </article>
}
export function PriorityWork({ items, note }) {
  return <section className="roleCard rolePriority" aria-label="Công việc ưu tiên"><header><div><span className="roleEyebrow">CẦN XỬ LÝ</span><h3>Công việc ưu tiên</h3></div><span>Trạng thái hiện tại</span></header>
    {note && <p className="roleMuted">{note}</p>}<div className="rolePriorityGrid">{items.map(item => <button type="button" key={item.label} onClick={item.onClick}>
      <div><b>{item.label}</b><small>{item.text}</small></div><strong>{item.count == null ? '—' : item.count}</strong><ArrowRight size={16} aria-hidden="true"/>
    </button>)}</div></section>
}
export function OrderTimeline({ events }) {
  return <ol className="roleTimeline" aria-label="Tiến trình đơn hàng">{events.map(([label, time]) => <li key={label} className={time ? 'isRecorded' : ''}>
    <b>{label}</b><span>{time ? vietnamDateTime(time) : 'Chưa ghi nhận'}</span></li>)}</ol>
}
export function OrderFilter({ query, onQuery, status, onStatus, statuses, count, children }) {
  return <div className="roleOrderFilters"><label>Tìm đơn hàng<input type="search" maxLength={200} value={query} onChange={event => onQuery(event.target.value)} placeholder="Mã đơn, khách hàng, sản phẩm…"/></label>
    <label>Trạng thái đơn<select value={status} onChange={event => onStatus(event.target.value)}><option value="ALL">Tất cả trạng thái</option>{statuses.map(([key, label]) => <option key={key} value={key}>{label}</option>)}</select></label>
    <p role="status">{count} đơn phù hợp</p>{children}</div>
}
