import { Link, useNavigate } from 'react-router-dom'
import { ArrowRight, Check, ChevronLeft, Heart, LockKeyhole, Minus, PackageCheck, Plus, ShieldCheck, Sparkles, Tag, Trash2, Truck } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useStore } from '../context/StoreContext'

const money = n => Number(n || 0).toLocaleString('vi-VN') + 'đ'

function CartItem({ item, selected, onToggle, onRemove, onUpdateQuantity }) {
  const { products } = useStore()
  const [updating, setUpdating] = useState(false)
  const [error, setError] = useState('')
  const updateQuantity = async quantity => {
    setUpdating(true); setError('')
    try { await onUpdateQuantity(item.cartId, quantity) }
    catch (err) { setError(err.message || 'Không thể cập nhật số lượng.') }
    finally { setUpdating(false) }
  }
  const remove = async () => {
    setUpdating(true); setError('')
    try { await onRemove(item.cartId) }
    catch (err) { setError(err.message || 'Không thể xóa sản phẩm khỏi giỏ.') }
    finally { setUpdating(false) }
  }
  const itemTotal = (item.price + item.selectedOptions.reduce((sum, o) => sum + o.price, 0)) * item.quantity
  const stockLimited = item.selectedVariant.availability_type === 'IN_STOCK'
  const canIncrease = !stockLimited || item.quantity < item.selectedVariant.stock_quantity
  const storeProduct = products?.find(p => p.id === item.productId)
  const storeVariant = storeProduct?.variants?.find(v => v.id === item.variantId)
  const displayImage = item.image_url || storeVariant?.image_urls?.[0] || storeProduct?.image_url || storeProduct?.image_urls?.[0] || null

  return (
    <article className="cartLine" aria-busy={updating} style={{
      display: 'flex', gap: 16, padding: '20px', borderRadius: 16, background: 'var(--c-surface)',
      border: `1px solid ${selected ? 'var(--c-border)' : 'var(--c-border)'}`,
      boxShadow: selected ? 'var(--shadow-card)' : 'none',
      opacity: selected ? 1 : 0.7, transition: 'all 0.2s', marginBottom: 12,
    }}>
      {/* Checkbox */}
      <label style={{ display: 'flex', alignItems: 'flex-start', paddingTop: 4, cursor: 'pointer', flexShrink: 0 }}>
        <input type="checkbox" checked={selected} onChange={() => onToggle(item.cartId)}
          aria-label={`Chọn ${item.name}`}
          style={{ width: 18, height: 18, accentColor: 'var(--c-primary)', cursor: 'pointer' }} />
      </label>

      {/* Product image */}
      <Link to={`/product/${item.productId}`} className="cartLineImage"
        style={{ display: 'block', width: 90, height: 90, borderRadius: 12, overflow: 'hidden', background: 'var(--c-canvas)', border: '1px solid var(--c-border)', flexShrink: 0, position: 'relative', textDecoration: 'none' }}>
        {displayImage ? (
          <img src={displayImage} alt={item.name}
            style={{ width: '100%', height: '100%', objectFit: 'cover', transition: 'transform 0.4s var(--ease-spring)' }}
            onMouseEnter={e => e.currentTarget.style.transform = 'scale(1.08)'}
            onMouseLeave={e => e.currentTarget.style.transform = 'scale(1)'} />
        ) : (
          <span style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%', fontSize: 36 }}>{item.emoji || '🌸'}</span>
        )}
        <button className="cartLineSave" aria-label={`Lưu ${item.name}`} onClick={e => { e.preventDefault(); e.stopPropagation() }}
          style={{ position: 'absolute', top: 4, right: 4, width: 24, height: 24, borderRadius: '50%', background: 'rgba(255,255,255,0.9)', border: 'none', cursor: 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--c-primary)' }}>
          <Heart size={12} />
        </button>
      </Link>

      {/* Product info */}
      <div className="cartLineBody" style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: 6 }}>
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <span style={{ fontSize: '0.78rem', color: 'var(--c-sage)', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 4 }}>
            <Sparkles size={11} /> {item.shop}
          </span>
          <span style={{ fontSize: '0.72rem', color: '#38a169', fontWeight: 600, display: 'flex', alignItems: 'center', gap: 3 }}>
            <Check size={10} /> {item.selectedVariant.availability_type === 'IN_STOCK' ? 'Có sẵn' : 'Nhận đặt trước'}
          </span>
        </div>
        <Link to={`/product/${item.productId}`} style={{ textDecoration: 'none', color: 'var(--c-text)', fontWeight: 700, fontSize: '0.95rem', lineHeight: 1.3 }}>
          {item.name}
        </Link>
        <p style={{ margin: 0, fontSize: '0.82rem', color: 'var(--c-muted)' }}>
          {item.selectedVariant.name}{item.selectedOptions.length ? ` · ${item.selectedOptions.map(o => o.name).join(', ')}` : ''}
        </p>

        {/* Bottom row */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginTop: 'auto', flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <span style={{ fontSize: '0.78rem', color: 'var(--c-muted)' }}>Số lượng</span>
            <div style={{ display: 'inline-flex', alignItems: 'center', border: '1px solid var(--c-border)', borderRadius: 8, overflow: 'hidden' }}>
              <button type="button" aria-label={`Giảm số lượng ${item.name}`} disabled={updating || item.quantity <= 1} onClick={() => updateQuantity(item.quantity - 1)}
                style={{ width: 28, height: 28, background: 'var(--c-canvas)', border: 'none', cursor: item.quantity <= 1 ? 'not-allowed' : 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--c-text)', opacity: item.quantity <= 1 ? 0.4 : 1 }}>
                <Minus size={12} />
              </button>
              <b style={{ minWidth: 32, textAlign: 'center', fontSize: '0.9rem', color: 'var(--c-text)' }}>{item.quantity}</b>
              <button type="button" aria-label={`Tăng số lượng ${item.name}`} disabled={updating || !canIncrease} onClick={() => updateQuantity(item.quantity + 1)}
                style={{ width: 28, height: 28, background: 'var(--c-canvas)', border: 'none', cursor: !canIncrease ? 'not-allowed' : 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--c-text)', opacity: !canIncrease ? 0.4 : 1 }}>
                <Plus size={12} />
              </button>
            </div>
          </div>
          <strong className="cartLinePrice" style={{ marginLeft: 'auto', fontSize: '1.05rem', color: 'var(--c-primary)', fontWeight: 800 }}>{money(itemTotal)}</strong>
          <button type="button" disabled={updating} onClick={remove}
            style={{ display: 'flex', alignItems: 'center', gap: 4, padding: '5px 10px', borderRadius: 8, border: '1px solid #fed7d7', background: '#fff5f5', color: '#c53030', cursor: 'pointer', fontSize: '0.8rem', fontWeight: 600, transition: 'all 0.2s' }}>
            <Trash2 size={13} /> Xoá
          </button>
        </div>
        {error && <small role="alert" style={{ color: '#a32937', fontSize: '0.78rem' }}>{error}</small>}
      </div>
    </article>
  )
}

export default function Cart() {
  const { cart, removeFromCart, updateCartQuantity } = useStore()
  const navigate = useNavigate()
  const [code, setCode] = useState('')
  const [message, setMessage] = useState('')
  const [deselected, setDeselected] = useState(() => new Set())

  useEffect(() => {
    setDeselected(prev => {
      if (!prev.size) return prev
      const live = new Set(cart.map(item => item.cartId))
      const next = new Set([...prev].filter(id => live.has(id)))
      return next.size === prev.size ? prev : next
    })
  }, [cart])

  const isSelected = item => !deselected.has(item.cartId)
  const selectedItems = cart.filter(isSelected)
  const selectedIds = selectedItems.map(item => item.cartId)
  const allSelected = cart.length > 0 && selectedItems.length === cart.length
  const toggleItem = id => setDeselected(prev => { const next = new Set(prev); if (next.has(id)) next.delete(id); else next.add(id); return next })
  const toggleAll = () => setDeselected(allSelected ? new Set(cart.map(item => item.cartId)) : new Set())
  const selectedTotal = selectedItems.reduce((sum, item) => sum + (item.lineTotal ?? (item.price + item.selectedOptions.reduce((s, o) => s + o.price, 0)) * item.quantity), 0)

  const goCheckout = () => {
    if (!selectedItems.length) { setMessage('Hãy chọn ít nhất 1 sản phẩm để thanh toán.'); return }
    navigate(`/checkout?items=${selectedIds.join(',')}`, { state: { voucherCode: code.trim() } })
  }

  if (!cart.length) {
    return (
      <main className="page cartPage" style={{ background: 'var(--c-canvas)' }}>
        <div style={{ maxWidth: 1200, margin: '0 auto', padding: '40px 24px' }}>
          <span style={{ display: 'block', fontSize: '0.72rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700, marginBottom: 4 }}>GIỎ HÀNG</span>
          <h1 style={{ fontFamily: 'var(--font-display)', fontSize: '2.5rem', color: 'var(--c-botanical)', margin: '0 0 40px' }}>Giỏ hàng của bạn</h1>
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', padding: '80px 24px', background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)', textAlign: 'center' }}>
            <div style={{ position: 'relative', marginBottom: 24 }}>
              <span style={{ fontSize: 72, display: 'block', animation: 'float 3s ease-in-out infinite' }}>🛒</span>
              <Sparkles size={22} style={{ position: 'absolute', top: 0, right: -10, color: 'var(--c-primary)' }} />
            </div>
            <h2 style={{ fontFamily: 'var(--font-display)', fontSize: '1.75rem', color: 'var(--c-botanical)', marginBottom: 8 }}>Giỏ hoa đang chờ bạn</h2>
            <p style={{ color: 'var(--c-muted)', marginBottom: 28, maxWidth: 400 }}>Những bó hoa xinh vẫn đang đợi được trao gửi yêu thương.</p>
            <Link to="/search" className="primary" style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
              Khám phá hoa <ArrowRight size={16} />
            </Link>
          </div>
        </div>
      </main>
    )
  }

  return (
    <main className="page cartPage" style={{ background: 'var(--c-canvas)' }}>
      <div style={{ maxWidth: 1200, margin: '0 auto', padding: '40px 24px' }}>
        {/* Header */}
        <div className="cartPageHeading">
          <div>
            <span style={{ display: 'block', fontSize: '0.72rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700, marginBottom: 4 }}>GIỎ HÀNG · <i style={{ fontStyle: 'normal' }}>{cart.length} sản phẩm</i></span>
            <h1 style={{ fontFamily: 'var(--font-display)', fontSize: 'clamp(1.8rem, 4vw, 2.5rem)', color: 'var(--c-botanical)', margin: 0 }}>Những lựa chọn thật đẹp</h1>
          </div>
          <Link to="/search" style={{ display: 'flex', alignItems: 'center', gap: 6, color: 'var(--c-primary)', fontWeight: 600, textDecoration: 'none', fontSize: '0.9rem' }}>
            <ChevronLeft size={16} /> Tiếp tục mua sắm
          </Link>
        </div>

        {/* Benefits strip */}
        <div className="cartBenefits">
          {[
            { icon: <Truck size={18}/>, t: 'Giao hoa tận nơi', s: 'Đúng hẹn, nâng niu từng bó hoa' },
            { icon: <PackageCheck size={18}/>, t: 'Hoa tươi chọn lọc', s: 'Được chuẩn bị riêng cho bạn' },
            { icon: <ShieldCheck size={18}/>, t: 'Thanh toán an tâm', s: 'Thông tin luôn được bảo mật' },
          ].map((b, i) => (
            <div key={i} style={{ display: 'flex', gap: 12, alignItems: 'center', padding: '12px 16px', background: 'var(--c-surface)', borderRadius: 12, border: '1px solid var(--c-border)' }}>
              <span style={{ color: 'var(--c-sage)', flexShrink: 0 }}>{b.icon}</span>
              <div>
                <b style={{ display: 'block', fontSize: '0.85rem', fontWeight: 700 }}>{b.t}</b>
                <small style={{ color: 'var(--c-muted)', fontSize: '0.78rem' }}>{b.s}</small>
              </div>
            </div>
          ))}
        </div>

        {/* Two-column layout */}
        <div className="customerSplitLayout">

          {/* Items column */}
          <section>
            {/* Select all header */}
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '14px 20px', background: 'var(--c-surface)', borderRadius: 12, border: '1px solid var(--c-border)', marginBottom: 12 }}>
              <div>
                <h2 style={{ margin: 0, fontSize: '1rem', fontWeight: 700, color: 'var(--c-text)' }}>Hoa trong giỏ</h2>
                <span style={{ fontSize: '0.8rem', color: 'var(--c-muted)' }}>{selectedItems.length}/{cart.length} sản phẩm được chọn</span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer', fontSize: '0.85rem', fontWeight: 600, color: 'var(--c-text)' }}>
                  <input type="checkbox" checked={allSelected} onChange={toggleAll} style={{ width: 16, height: 16, accentColor: 'var(--c-primary)' }} /> Chọn tất cả
                </label>
                <span style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: '0.78rem', color: 'var(--c-muted)' }}>
                  <LockKeyhole size={12} /> An tâm mua sắm
                </span>
              </div>
            </div>

            {/* Cart items */}
            <div>
              {cart.map(item => (
                <CartItem key={item.cartId} item={item} selected={isSelected(item)} onToggle={toggleItem} onRemove={removeFromCart} onUpdateQuantity={updateCartQuantity} />
              ))}
            </div>

            {/* Note */}
            <div style={{ display: 'flex', gap: 12, alignItems: 'center', padding: '14px 18px', background: 'var(--c-primary-light)', borderRadius: 12, border: '1px solid var(--c-primary-glow)', marginTop: 8 }}>
              <Sparkles size={18} style={{ color: 'var(--c-primary)', flexShrink: 0 }} />
              <p style={{ margin: 0, fontSize: '0.85rem', color: 'var(--c-primary-dark)' }}>
                <b>Một lựa chọn đầy tinh tế</b><br />
                <span style={{ opacity: 0.85 }}>Hãy thêm lời nhắn ở bước thanh toán để món quà trở nên đặc biệt hơn.</span>
              </p>
            </div>
          </section>

          {/* Summary */}
          <aside className="customerSummary" style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-hover)', overflow: 'hidden' }}>
            <div style={{ background: 'linear-gradient(135deg, var(--c-botanical) 0%, var(--c-sage) 100%)', padding: '20px 24px', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <div>
                <span style={{ display: 'block', fontSize: '0.68rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'rgba(255,255,255,0.7)', marginBottom: 2 }}>TỔNG ĐƠN HÀNG</span>
                <h2 style={{ margin: 0, color: '#fff', fontSize: '1.1rem', fontFamily: 'var(--font-display)' }}>Tóm tắt đơn hàng</h2>
              </div>
              <Tag size={22} style={{ color: 'rgba(255,255,255,0.7)' }} />
            </div>

            <div style={{ padding: '20px 24px', display: 'flex', flexDirection: 'column', gap: 16 }}>
              {/* Voucher */}
              <div style={{ display: 'flex', gap: 8 }}>
                <input value={code} onChange={e => setCode(e.target.value)} aria-label="Mã ưu đãi" placeholder="Mã ưu đãi (áp dụng khi thanh toán)"
                  style={{ flex: 1, padding: '10px 14px', borderRadius: 10, border: '1px solid var(--c-border)', fontSize: '0.9rem', background: 'var(--c-canvas)', color: 'var(--c-text)', outline: 'none' }} />

              </div>

              {message && <small role="alert" style={{ color: '#c53030', fontSize: '0.82rem', background: '#fff5f5', padding: '8px 12px', borderRadius: 8, display: 'block' }}>{message}</small>}
              

              {/* Summary rows */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10, padding: '12px 0', borderTop: '1px solid var(--c-border)', borderBottom: '1px solid var(--c-border)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.9rem' }}>
                  <span style={{ color: 'var(--c-muted)' }}>Tạm tính ({selectedItems.length} món)</span>
                  <b style={{ color: 'var(--c-text)' }}>{money(selectedTotal)}</b>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.9rem' }}>
                  <span style={{ color: 'var(--c-muted)' }}>Phí giao hàng</span>
                  <b style={{ color: 'var(--c-muted)' }}>Tính theo địa chỉ nhận</b>
                </div>
                
              </div>

              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline' }}>
                <span style={{ fontWeight: 700, color: 'var(--c-text)' }}>Tổng thanh toán</span>
                <b style={{ fontSize: '1.1rem', color: 'var(--c-muted)' }}>Chưa thể tính</b>
              </div>

              {!selectedItems.length && (
                <small style={{ color: '#c53030', fontSize: '0.82rem', background: '#fff5f5', padding: '8px 12px', borderRadius: 8, display: 'block' }}>
                  Hãy chọn ít nhất 1 sản phẩm để thanh toán.
                </small>
              )}

              <button disabled={!selectedItems.length} onClick={goCheckout}
                style={{ width: '100%', padding: '16px', borderRadius: 12, border: 'none', background: selectedItems.length ? 'linear-gradient(135deg, var(--c-primary) 0%, var(--c-primary-dark) 100%)' : 'var(--c-border)', color: '#fff', fontWeight: 800, fontSize: '1rem', cursor: selectedItems.length ? 'pointer' : 'not-allowed', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8, boxShadow: selectedItems.length ? '0 8px 24px var(--c-primary-glow)' : 'none', transition: 'all 0.2s' }}>
                Tiến hành thanh toán{selectedItems.length !== cart.length ? ` (${selectedItems.length} món)` : ''} <ArrowRight size={17} />
              </button>

              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 6, fontSize: '0.78rem', color: 'var(--c-muted)' }}>
                <LockKeyhole size={13} /> Thanh toán an toàn và bảo mật
              </div>
            </div>
          </aside>
        </div>
      </div>
    </main>
  )
}
