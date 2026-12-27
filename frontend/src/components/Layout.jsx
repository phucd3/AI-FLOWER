import { useEffect, useRef, useState } from 'react'
import { Link, NavLink, useLocation, useNavigate } from 'react-router-dom'
import { ArrowUp, Camera, LogOut, Menu, MessageCircle, Search, ShieldCheck, ShoppingBag, Sparkles, Store, UserRound, X } from 'lucide-react'
import { useStore } from '../context/StoreContext'
import { useNotifications } from '../hooks/useNotifications'
import { useDropdown } from '../hooks/useDropdown'
import { maskEmail } from '../utils/privacy'
import AIChat from './AIChat'
import { floatingAssistantAllowed } from '../utils/assistantHistory'
import CatalogSearch from './CatalogSearch'
import { suggestionDestination } from '../utils/catalogSuggestions'
import NotificationBell from './NotificationBell'
import ToastHost from './ToastHost'
import FinanceConfirmation from './FinanceConfirmation'
import { COMMERCIAL_LIVE } from '../services/api'

const commercialClass = COMMERCIAL_LIVE ? ' commercial-ui' : ''

function focusMainContent(event) {
  const target = document.getElementById('main-content')
  if (!target) return
  event.preventDefault()
  target.focus()
}

const NAV_LINKS = [
  { to: '/', label: 'Trang chủ', end: true },
  { to: '/search', label: 'Khám phá' },
  { to: '/sellers', label: 'Cửa hàng' },
  { to: '/wallet', label: 'Ví AI FLOWER' },
  { to: '/ai', label: COMMERCIAL_LIVE ? 'Trợ lý AI' : 'AI Assistant' },
]

export default function Layout({ children }) {
  const nav = useNavigate()
  const location = useLocation()
  const { cart, user, logout, storefrontMode } = useStore()
  const notifications = useNotifications(user)
  const profileMenu = useDropdown()
  const [menuOpen, setMenuOpen] = useState(false)
  const [scrolled, setScrolled] = useState(false)
  const [showTop, setShowTop] = useState(false)
  const [query, setQuery] = useState('')
  const demoReadOnly = storefrontMode?.demo_read_only === true
  const drawerRef = useRef(null)
  const menuButtonRef = useRef(null)

  const cartCount = cart.reduce((total, item) => total + Number(item.quantity || 1), 0)
  const unreadMessages = notifications.unreadMessages
  const roleLink = user?.role === 'SELLER'
    ? { to: '/seller', label: 'Kênh người bán', icon: <Store size={14} /> }
    : user?.role === 'ADMIN' ? { to: '/admin', label: 'Quản trị', icon: <ShieldCheck size={14} /> } : null
  // Sellers and admins must never see the customer storefront chrome. Treat every
  // non-auth route as back office for them so redirects stay seamless.
  const isAuthPage = ['/login', '/register', '/forgot-password'].includes(location.pathname)
  const isBackOffice = Boolean(user && user.role !== 'CUSTOMER' && !isAuthPage)
  const demoNotice = demoReadOnly
    ? <small className="storefrontModeLabel" role="status">Trình diễn · Chỉ xem</small>
    : storefrontMode?.academic_test === true
      ? <small className="storefrontModeLabel" role="status" title="Dữ liệu học thuật. Thanh toán thật cần phê duyệt riêng.">
        {storefrontMode.operations?.cod_checkout === true ? 'Học thuật · COD thử nghiệm' : 'Học thuật · COD chưa mở'}
      </small>
      : null

  useEffect(() => {
    setMenuOpen(false)
    profileMenu.close()
  }, [location.pathname, location.search])

  useEffect(() => {
    const onScroll = () => {
      setScrolled(window.scrollY > 6)
      setShowTop(window.scrollY > 700)
    }
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])

  const closeDrawer = () => {
    setMenuOpen(false)
    menuButtonRef.current?.focus()
  }

  useEffect(() => {
    if (!menuOpen) return undefined
    const previous = document.body.style.overflow
    const compactNavigation = window.matchMedia('(max-width: 800px)')
    document.body.style.overflow = 'hidden'
    const onResize = event => { if (!event.matches) setMenuOpen(false) }
    const onKeyDown = event => {
      if (event.key === 'Escape') { closeDrawer(); return }
      if (event.key !== 'Tab') return
      const controls = [...(drawerRef.current?.querySelectorAll('a[href], button:not(:disabled), input:not(:disabled)') || [])]
      const active = document.activeElement
      const index = controls.indexOf(active)
      if (index < 0 || (event.shiftKey ? index === 0 : index === controls.length - 1)) {
        event.preventDefault()
        controls[event.shiftKey ? controls.length - 1 : 0]?.focus()
      }
    }
    compactNavigation.addEventListener('change', onResize)
    document.addEventListener('keydown', onKeyDown)
    const focusTimer = window.setTimeout(() => drawerRef.current?.querySelector('.drawerClose')?.focus(), 60)
    return () => {
      window.clearTimeout(focusTimer)
      document.body.style.overflow = previous
      compactNavigation.removeEventListener('change', onResize)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [menuOpen])

  const submitSearch = (value, item) => {
    setMenuOpen(false)
    nav(suggestionDestination(value, item))
  }

  const signOut = async () => {
    profileMenu.close()
    setMenuOpen(false)
    if (await logout()) nav('/login', { replace: true })
  }

  if (isBackOffice) {
    return <div className={`backOfficeShell ${user?.role === 'ADMIN' ? 'adminShell' : user?.role === 'DRIVER' ? 'driverShell' : 'sellerShell'}${commercialClass}`}>
      {COMMERCIAL_LIVE && <a className="storefrontSkip" href="#main-content" onClick={focusMainContent}>Chuyển đến nội dung</a>}
      <div className="backOfficeTopbar" role={COMMERCIAL_LIVE ? 'banner' : undefined}>
        <Link to={user?.role === 'DRIVER' ? '/driver' : '/'} className="brand"><span>🌸</span><div><b>AI FLOWER</b>{demoNotice || <small>{user?.role === 'ADMIN' ? 'Quản trị hệ thống' : user?.role === 'DRIVER' ? 'Trung tâm tài xế' : 'Trung tâm người bán'}</small>}</div></Link>
        {user?.role === 'SELLER' && location.pathname !== '/seller' && <nav className="backOfficeNav" aria-label="Điều hướng người bán">
          <Link to="/seller">Tổng quan</Link>
          <Link to="/seller?tab=shop">Thông tin shop</Link>
          <Link to="/seller?tab=products">Sản phẩm</Link>
          <Link to="/seller?tab=inventory">Tồn kho</Link>
          <Link to="/seller?tab=orders">Đơn hàng</Link>
          <Link to="/seller?tab=settings">Bảo mật</Link>
          <Link className={location.pathname.startsWith('/messages') ? 'active' : ''} to="/messages">Hộp thư</Link>
        </nav>}
        {user?.role === 'DRIVER' && <nav className="backOfficeNav" aria-label={COMMERCIAL_LIVE ? 'Điều hướng tài khoản tài xế' : 'Điều hướng tài xế'}><Link to="/driver">Bảng điều khiển</Link></nav>}
        <div className="backOfficeActions">{COMMERCIAL_LIVE && <NotificationBell user={user} data={notifications} />}<span title={user?.full_name}>{user?.full_name || 'Tài khoản'}</span><button type="button" onClick={signOut} title="Kết thúc các phiên đăng nhập hiện tại"><LogOut size={15}/> Đăng xuất</button></div>
      </div>
      <div className="backOfficeContent" id="main-content" tabIndex={COMMERCIAL_LIVE ? -1 : undefined}>{children}</div>
      <ToastHost />
      {COMMERCIAL_LIVE && user?.role === 'ADMIN' && <FinanceConfirmation />}
    </div>
  }

  return <div className={`app${commercialClass}${COMMERCIAL_LIVE && location.pathname === '/ai' ? ' assistantApp' : ''}`}>
    {COMMERCIAL_LIVE && <a className="storefrontSkip" href="#main-content" onClick={focusMainContent}>Chuyển đến nội dung</a>}
    <header className={scrolled ? 'isScrolled' : ''}>
      <Link to="/" className="brand"><span>🌸</span><div><b>AI FLOWER</b>{demoNotice || <small>Marketplace</small>}</div></Link>
      <nav className="mainNav" aria-label="Điều hướng chính">
        {NAV_LINKS.map(link => <NavLink key={link.to} to={link.to} end={link.end}>{link.label}</NavLink>)}
        {roleLink && <NavLink to={roleLink.to}>{roleLink.icon} {roleLink.label}</NavLink>}
      </nav>
      <div className="actions">
        <Link reloadDocument to="/image-search" className="messageAction" aria-label="Mở tìm kiếm hình ảnh"><Camera size={20} aria-hidden="true"/></Link>
        <button
          type="button"
          className="cartAction"
          onClick={() => nav('/cart')}
          title="Giỏ hàng"
          aria-label={cartCount > 0 ? `Giỏ hàng, ${cartCount} sản phẩm` : 'Giỏ hàng'}
        >
          <ShoppingBag size={20} />
          {cartCount > 0 && <i>{cartCount > 99 ? '99+' : cartCount}</i>}
        </button>
        <NotificationBell user={user} data={notifications} />
        <button
          type="button"
          className="messageAction"
          onClick={() => nav(user ? '/messages' : '/login')}
          title="Tin nhắn"
          aria-label={unreadMessages > 0 ? `Tin nhắn, ${unreadMessages} chưa đọc` : 'Tin nhắn'}
        >
          <MessageCircle size={20} />
          {unreadMessages > 0 && <i>{unreadMessages > 99 ? '99+' : unreadMessages}</i>}
        </button>
        <div className="profileMenu" ref={profileMenu.rootRef} {...profileMenu.hoverProps}>
          <button
            type="button"
            ref={profileMenu.triggerRef}
            className={profileMenu.open ? 'profileTrigger active' : 'profileTrigger'}
            title={user ? user.full_name : 'Đăng nhập'}
            aria-label={user ? 'Mở menu tài khoản' : 'Đăng nhập'}
            aria-controls={user && profileMenu.open ? 'account-links' : undefined}
            aria-expanded={user ? profileMenu.open : undefined}
            onClick={() => (user ? profileMenu.toggle() : nav('/login'))}
          >
            <UserRound size={20} />
          </button>
          {user && profileMenu.open && <div className="profileDropdown" id="account-links" role="group" aria-label="Liên kết tài khoản">
            <div className="profileDropdownUser"><UserRound size={16} /><span>{user.full_name}</span></div>
            <Link to="/profile" onClick={() => profileMenu.close()}>Tài khoản của tôi</Link>
            {user.role === 'CUSTOMER' && <Link to="/settings" onClick={() => profileMenu.close()}>Cài đặt tài khoản</Link>}
            <Link to="/profile?tab=orders" onClick={() => profileMenu.close()}>Đơn mua</Link>
            {user.role === 'CUSTOMER' && <Link to="/wallet" onClick={() => profileMenu.close()}>Ví AI FLOWER</Link>}
            {roleLink && <Link to={roleLink.to} onClick={() => profileMenu.close()}>{roleLink.icon} {roleLink.label}</Link>}
            <Link to="/messages" onClick={() => profileMenu.close()}>Tin nhắn</Link>
            <button type="button" onClick={signOut} title="Kết thúc các phiên đăng nhập hiện tại"><LogOut size={15} /> Đăng xuất</button>
          </div>}
        </div>
        <button
          type="button"
          ref={menuButtonRef}
          className="menuToggle"
          onClick={() => setMenuOpen(open => !open)}
          aria-label={menuOpen ? 'Đóng menu' : 'Mở menu'}
          aria-expanded={menuOpen}
          aria-controls="mobileMenu"
        >
          {menuOpen ? <X size={20} /> : <Menu size={20} />}
        </button>
      </div>
    </header>

    {menuOpen && <div className="drawerBackdrop" onClick={closeDrawer} aria-hidden="true" />}
    <aside id="mobileMenu" className={`mobileDrawer${menuOpen ? ' isOpen' : ''}`} ref={drawerRef} role={menuOpen ? 'dialog' : undefined} aria-modal={menuOpen || undefined} aria-label="Menu điều hướng">
      <div className="drawerHead">
        <Link to="/" className="brand" onClick={() => setMenuOpen(false)}><span>🌸</span><div><b>AI FLOWER</b><small>Chợ hoa trực tuyến</small></div></Link>
        <button type="button" className="drawerClose" onClick={closeDrawer} aria-label="Đóng menu"><X size={18} /></button>
      </div>
      <CatalogSearch value={query} onChange={setQuery} onSubmit={submitSearch}
        label="Tìm kiếm sản phẩm" placeholder="Tìm hoa theo dịp, màu, ngân sách…"
        buttonLabel="Tìm" enabled={menuOpen} imageSearchTo="/image-search"/>
      <div className="drawerLinks">
        {NAV_LINKS.map(link => <NavLink key={link.to} to={link.to} end={link.end} className={({ isActive }) => `drawerLink${isActive ? ' isActive' : ''}`}>{link.label}</NavLink>)}
        {roleLink && <NavLink to={roleLink.to} className={({ isActive }) => `drawerLink${isActive ? ' isActive' : ''}`}>{roleLink.icon} {roleLink.label}</NavLink>}
      </div>
      <div className="drawerQuick">
        <Link to="/cart" className="drawerQuickItem"><ShoppingBag size={16} /> Giỏ hàng <b>{cartCount}</b></Link>
        <Link to={user ? '/messages' : '/login'} className="drawerQuickItem"><MessageCircle size={16} /> Tin nhắn <b>{unreadMessages}</b></Link>
        <Link to={user ? (user.role === 'SELLER' ? '/seller' : user.role === 'ADMIN' ? '/admin' : '/profile?tab=orders') : '/login'} className="drawerQuickItem">Đơn hàng <b>{notifications.unseenOrderCount}</b></Link>
      </div>
      {user ? <div className="drawerUser">
        <div className="drawerUserCard">
          <span className="drawerUserAvatar" aria-hidden="true">{(user.full_name || 'U').trim().charAt(0).toUpperCase()}</span>
          <div><b>{user.full_name}</b><small>{maskEmail(user.email)}</small></div>
        </div>
        <Link className="drawerAction" to="/profile">Tài khoản của tôi</Link>
        {user.role === 'CUSTOMER' && <Link className="drawerAction" to="/settings">Cài đặt tài khoản</Link>}
        <Link className="drawerAction" to="/profile?tab=orders">Đơn mua</Link>
        <button type="button" className="drawerAction isDanger" onClick={signOut} title="Kết thúc các phiên đăng nhập hiện tại"><LogOut size={15} /> Đăng xuất</button>
      </div> : <div className="drawerUser">
        <Link className="drawerPrimary" to="/login">Đăng nhập</Link>
        <Link className="drawerAction" to="/register">Tạo tài khoản mới</Link>
      </div>}
      {!COMMERCIAL_LIVE && <button type="button" className="drawerAi" onClick={() => { setMenuOpen(false); nav('/ai') }}>
        <Sparkles size={16} /> Trợ lý AI tư vấn hoa
      </button>}
    </aside>

    <div className="routeView" id="main-content" tabIndex={COMMERCIAL_LIVE ? -1 : undefined} key={location.pathname}>{children}</div>
    {!isAuthPage && floatingAssistantAllowed(location.pathname,user?.role) && <AIChat key={user?.id||'guest'} hidden={menuOpen||profileMenu.open} />}
    {!isAuthPage && showTop && <button type="button" className="toTop" onClick={() => window.scrollTo({ top: 0, behavior: 'smooth' })} aria-label="Về đầu trang" title="Về đầu trang"><ArrowUp size={17} /></button>}

    {(!COMMERCIAL_LIVE || location.pathname !== '/ai') && <footer className="siteFooter">
      <div className="siteFooterInner">
        <div className="siteFooterBrand">
          <Link to="/" className="brand"><span>🌸</span><div><b>AI FLOWER</b><small>Marketplace</small></div></Link>
          <p>Sàn hoa tươi AI FLOWER giúp bạn tìm hoa theo dịp và chọn khung giờ giao.</p>
        </div>
        <div className="siteFooterCol">
          <b>Khám phá</b>
          <Link to="/search">Tìm hoa theo dịp</Link>
          <Link to="/sellers">Cửa hàng gần bạn</Link>
          <Link to="/ai">Trợ lý AI tư vấn</Link>
        </div>
        <div className="siteFooterCol">
          <b>Tài khoản</b>
          {user ? <>
            <Link to="/profile">Tài khoản của tôi</Link>
            {user.role === 'CUSTOMER' && <Link to="/settings">Cài đặt tài khoản</Link>}
            <Link to="/profile?tab=orders">Đơn mua</Link>
            <Link to="/messages">Tin nhắn</Link>
          </> : <>
            <Link to="/login">Đăng nhập</Link>
            <Link to="/register">Tạo tài khoản</Link>
            <Link to="/forgot-password">Quên mật khẩu</Link>
          </>}
        </div>
        <div className="siteFooterCol">
          <b>Hỗ trợ</b>
          <Link to="/messages">Chat cùng nhà vườn</Link>
          <Link to="/ai">Hỏi AI FLOWER</Link>
          {COMMERCIAL_LIVE ? <Link to="/terms">Điều khoản và quyền riêng tư</Link> : <span>Thanh toán &amp; giao hoa mô phỏng cho bản demo</span>}
        </div>
      </div>
      <div className="siteFooterBar">
        <small>© 2026 AI FLOWER · AI-powered flower commerce</small>
        <small>Làm cho những người yêu hoa Việt Nam 🌸</small>
      </div>
    </footer>}
    <ToastHost />
  </div>
}
