/**
 * AI FLOWER E-COMMERCE DEMO
 * Self-contained SPA — No backend, No auth, No database writes.
 * All data is simulated demo data.
 * SIMULATED DEMO DATA — NOT REAL PRODUCTS OR TRANSACTIONS
 */
import { useState, useEffect, useRef, useCallback } from 'react'
import { DEMO_CATALOG, DEMO_CATEGORIES, DEMO_SHOPS, money, DEMO_DISCLAIMER } from '../demoData.js'
import { getDemoAIResponse } from '../demoAI.js'

// ─── Cart helpers (localStorage, no backend) ─────────────────────────────────
const CART_KEY = 'flowerai_ecommerce_demo_cart_v1'
function loadCart() {
  try { return JSON.parse(localStorage.getItem(CART_KEY) || '[]') } catch { return [] }
}
function saveCart(cart) {
  try { localStorage.setItem(CART_KEY, JSON.stringify(cart)) } catch {}
}

// ─── Main app ─────────────────────────────────────────────────────────────────
export default function EcommerceDemo() {
  const [view, setView] = useState('shop') // 'shop' | 'detail' | 'cart' | 'checkout' | 'ai' | 'image'
  const [selectedProduct, setSelectedProduct] = useState(null)
  const [cart, setCart] = useState(loadCart)
  const [addedMsg, setAddedMsg] = useState(false)

  // persist cart
  useEffect(() => { saveCart(cart) }, [cart])

  const cartCount = cart.reduce((sum, x) => sum + x.quantity, 0)
  const cartTotal = cart.reduce((sum, x) => sum + x.lineTotal, 0)

  const openProduct = useCallback(product => {
    setSelectedProduct(product)
    setView('detail')
    setAddedMsg(false)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }, [])

  const goTo = useCallback(v => {
    setView(v)
    window.scrollTo({ top: 0, behavior: 'smooth' })
  }, [])

  const addToCart = useCallback((product, variant, options, quantity) => {
    const linePrice = Number(variant?.price || product.price) + options.reduce((s, o) => s + o.price, 0)
    setCart(prev => {
      const key = `${product.id}__${variant?.id || ''}__${options.map(o => o.id).sort().join(',')}`
      const existing = prev.find(x => x.key === key)
      if (existing) {
        const updated = prev.map(x => x.key === key ? { ...x, quantity: x.quantity + quantity, lineTotal: (x.quantity + quantity) * linePrice } : x)
        return updated
      }
      return [...prev, {
        key,
        cartId: Date.now() + Math.random(),
        productId: product.id,
        name: product.name,
        shop: product.shop,
        emoji: product.emoji,
        variant: variant?.name || '—',
        options: options.map(o => o.name),
        price: linePrice,
        quantity,
        lineTotal: linePrice * quantity,
      }]
    })
    setAddedMsg(true)
    setTimeout(() => setAddedMsg(false), 2200)
  }, [])

  const removeFromCart = useCallback(key => {
    setCart(prev => prev.filter(x => x.key !== key))
  }, [])

  const updateQty = useCallback((key, qty) => {
    if (qty < 1) return
    setCart(prev => prev.map(x => x.key === key ? { ...x, quantity: qty, lineTotal: x.price * qty } : x))
  }, [])

  return (
    <div>
      {/* ── Disclaimer banner (always visible) ── */}
      <div className="demoBanner">
        ⚠️ {DEMO_DISCLAIMER} — Đây là demo sản phẩm mô phỏng. Không có đơn hàng thật được tạo.
      </div>

      {/* ── Header ── */}
      <header className="demoHeader">
        <div className="demoBrand" onClick={() => goTo('shop')}>
          <span className="brandEmoji">🌸</span>
          <div>
            <b>AI FLOWER</b>
            <small>E-Commerce Demo</small>
          </div>
        </div>
        <nav className="demoNav">
          <button className={view === 'shop' ? 'active' : ''} onClick={() => goTo('shop')}>🏪 Marketplace</button>
          <button className={view === 'ai' ? 'active' : ''} onClick={() => goTo('ai')}>🤖 AI Assistant</button>
          <button className={view === 'image' ? 'active' : ''} onClick={() => goTo('image')}>📷 Tìm bằng ảnh</button>
          <button className={`demoNavCart ${view === 'cart' ? 'active' : ''}`} onClick={() => goTo('cart')}>
            🛒 Giỏ hàng
            {cartCount > 0 && <i>{cartCount > 99 ? '99+' : cartCount}</i>}
          </button>
        </nav>
      </header>

      {/* ── View router ── */}
      {view === 'shop' && <ShopView onOpenProduct={openProduct} />}
      {view === 'detail' && selectedProduct && (
        <DetailView
          product={selectedProduct}
          onBack={() => goTo('shop')}
          onAddToCart={addToCart}
          onViewCart={() => goTo('cart')}
          addedMsg={addedMsg}
          catalog={DEMO_CATALOG}
          onOpenProduct={openProduct}
        />
      )}
      {view === 'cart' && (
        <CartView
          cart={cart}
          total={cartTotal}
          onRemove={removeFromCart}
          onUpdateQty={updateQty}
          onCheckout={() => goTo('checkout')}
          onContinue={() => goTo('shop')}
        />
      )}
      {view === 'checkout' && (
        <CheckoutView cart={cart} total={cartTotal} onBack={() => goTo('cart')} onShop={() => goTo('shop')} />
      )}
      {view === 'ai' && (
        <AIView onOpenProduct={openProduct} onAddToCart={addToCart} />
      )}
      {view === 'image' && (
        <ImageSearchView onOpenProduct={openProduct} />
      )}

      <footer className="demoFooter">
        <div>🌸 AI FLOWER E-Commerce Demo · {DEMO_DISCLAIMER}</div>
        <div style={{ marginTop: 4 }}>Dữ liệu mô phỏng · Không kết nối Backend · Không ghi Database</div>
      </footer>
    </div>
  )
}

// ═══════════════════════════════════════════════════════════════════════════════
// SHOP VIEW — Marketplace
// ═══════════════════════════════════════════════════════════════════════════════
function ShopView({ onOpenProduct }) {
  const [q, setQ] = useState('')
  const [category, setCategory] = useState('Tất cả')
  const [sort, setSort] = useState('relevance')
  const [inputQ, setInputQ] = useState('')

  const filtered = DEMO_CATALOG.filter(p => {
    const matchCat = category === 'Tất cả' || p.category === category
    const matchQ = !q || `${p.name} ${p.shop} ${p.description} ${p.tags?.join(' ')}`.toLowerCase().includes(q.toLowerCase())
    return matchCat && matchQ
  })

  const sorted = [...filtered].sort((a, b) => {
    if (sort === 'priceAsc') return (a.variants[0]?.price || a.price) - (b.variants[0]?.price || b.price)
    if (sort === 'priceDesc') return (b.variants[0]?.price || b.price) - (a.variants[0]?.price || a.price)
    if (sort === 'rating') return b.rating - a.rating
    return 0
  })

  const handleSearch = () => setQ(inputQ)

  return (
    <div className="demoView">
      {/* Hero */}
      <div className="demoHero">
        <div className="eyebrow">🌸 MUA HOA THÔNG MINH VỚI AI</div>
        <h1>Tìm đúng bó hoa,<br /><em>trao đúng cảm xúc.</em></h1>
        <p>Marketplace hoa tươi đa cửa hàng. AI tư vấn theo dịp, người nhận và ngân sách.</p>
        <div className="demoSearch">
          <input
            value={inputQ}
            onChange={e => setInputQ(e.target.value)}
            onKeyDown={e => e.key === 'Enter' && handleSearch()}
            placeholder="Tìm hoa theo tên, dịp, màu sắc..."
          />
          <button onClick={handleSearch}>Tìm kiếm</button>
        </div>
      </div>

      {/* Category filter */}
      <div className="demoCategories">
        {DEMO_CATEGORIES.map(cat => (
          <button
            key={cat}
            className={`demoCatChip ${category === cat ? 'active' : ''}`}
            onClick={() => setCategory(cat)}
          >
            {cat}
          </button>
        ))}
        <select value={sort} onChange={e => setSort(e.target.value)} style={{ marginBottom: 12, border: '1px solid #eadfd8', borderRadius: 8, padding: '5px 10px', fontSize: 12, background: '#fff', color: '#806f68' }}>
          <option value="relevance">Phù hợp nhất</option>
          <option value="rating">Đánh giá cao</option>
          <option value="priceAsc">Giá thấp → cao</option>
          <option value="priceDesc">Giá cao → thấp</option>
        </select>
      </div>

      {/* Product grid */}
      <div style={{ padding: '12px 5% 4px', maxWidth: 1280, margin: '0 auto' }}>
        <span style={{ fontSize: 12, color: '#9a8e87' }}>{sorted.length} sản phẩm {q && `· "${q}"`}</span>
      </div>
      <div className="demoGrid">
        {sorted.map(p => (
          <article key={p.id} className="demoCard" onClick={() => onOpenProduct(p)}>
            <div className="demoCardPhoto">
              <div className="demoCardBadge">{p.category}</div>
              <span>{p.emoji}</span>
            </div>
            <div className="demoCardBody">
              <div className="demoCardShop">🏪 {p.shop}</div>
              <div className="demoCardName">{p.name}</div>
              <div className="demoCardDesc">{p.description}</div>
              <div className="demoCardBottom">
                <span className="demoCardPrice">{money(p.variants[0]?.price || p.price)}</span>
                <span className="demoCardRating">⭐ {p.rating} ({p.reviews})</span>
              </div>
              <div className="demoCardCTA" style={{ marginTop: 10 }}>Xem chi tiết →</div>
            </div>
          </article>
        ))}
        {!sorted.length && (
          <div style={{ gridColumn: '1/-1', textAlign: 'center', padding: 50, color: '#9a8e87' }}>
            <div style={{ fontSize: 50 }}>🌷</div>
            <p style={{ marginTop: 10 }}>Chưa tìm thấy sản phẩm phù hợp. Thử từ khoá khác.</p>
          </div>
        )}
      </div>

      {/* Shops strip */}
      <div style={{ background: '#f4ede8', padding: '30px 5%', marginTop: 10 }}>
        <div style={{ maxWidth: 1280, margin: '0 auto' }}>
          <div className="demoSectionLabel">CỬA HÀNG ĐỐI TÁC</div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(200px, 1fr))', gap: 14, marginTop: 12 }}>
            {DEMO_SHOPS.map(shop => (
              <div key={shop.id} style={{ background: '#fff', border: '1px solid #eee7df', borderRadius: 14, padding: '16px 14px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 }}>
                  <span style={{ fontSize: 24 }}>🏪</span>
                  <div>
                    <b style={{ display: 'block', fontSize: 13 }}>{shop.name}</b>
                    <span style={{ fontSize: 10, color: '#9a8e87' }}>⭐ {shop.rating} · {shop.orders.toLocaleString('vi-VN')} đơn</span>
                  </div>
                </div>
                <div style={{ fontSize: 11, color: '#81766f' }}>{shop.description}</div>
                <div style={{ fontSize: 10, color: '#b0a39a', marginTop: 6 }}>📍 {shop.location}</div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}

// ═══════════════════════════════════════════════════════════════════════════════
// DETAIL VIEW — Product Detail
// ═══════════════════════════════════════════════════════════════════════════════
function DetailView({ product, onBack, onAddToCart, onViewCart, addedMsg, catalog, onOpenProduct }) {
  const [variant, setVariant] = useState(product.variants[0] || null)
  const [options, setOptions] = useState([])
  const [qty, setQty] = useState(1)

  // Reset when product changes
  useEffect(() => {
    setVariant(product.variants[0] || null)
    setOptions([])
    setQty(1)
  }, [product.id])

  const price = Number(variant?.price || product.price) + options.reduce((s, o) => s + o.price, 0)
  const related = catalog.filter(p => p.id !== product.id && (p.shopId === product.shopId || p.category === product.category)).slice(0, 3)

  const toggleOption = opt => {
    setOptions(prev => prev.includes(opt) ? prev.filter(o => o !== opt) : [...prev, opt])
  }

  const handleAdd = () => {
    if (!variant) return
    onAddToCart(product, variant, options, qty)
  }

  return (
    <div className="demoView">
      <div className="demoDetail">
        {/* Breadcrumb */}
        <div className="demoBreadcrumb">
          <button onClick={onBack}>← Khám phá</button>
          <span>/</span>
          <span>{product.category}</span>
          <span>/</span>
          <span style={{ color: '#292624', fontWeight: 700 }}>{product.name}</span>
        </div>

        <div className="demoDetailGrid">
          {/* Media */}
          <div>
            <div className="demoDetailMedia">
              <span>{product.emoji}</span>
            </div>
            <div style={{ marginTop: 10, background: '#fff9f5', border: '1px solid #f0ddd5', borderRadius: 10, padding: '10px 14px', fontSize: 12, color: '#9d5c65', fontWeight: 700, display: 'flex', alignItems: 'center', gap: 6 }}>
              🖼️ Demo: Sản phẩm sử dụng emoji minh họa thay cho ảnh thật
            </div>
          </div>

          {/* Info */}
          <div className="demoDetailInfo">
            <div className="demoDetailShop">🏪 {product.shop} <span>✓ Đã xác thực</span></div>
            <h1>{product.name}</h1>
            <div className="demoDetailRating">
              ⭐ <strong>{product.rating}</strong> · {product.reviews} đánh giá
            </div>
            <div className="demoDetailPrice">{money(price)}</div>
            <div className="demoDetailDesc">{product.description}</div>

            {/* Variants */}
            <div className="demoVariantLabel">Chọn mẫu / kích thước</div>
            <div className="demoVariantList">
              {product.variants.map(v => (
                <button
                  key={v.id}
                  className={`demoVariantBtn ${variant?.id === v.id ? 'selected' : ''}`}
                  onClick={() => setVariant(v)}
                >
                  {v.name}
                  <small className="demoVariantPrice">{money(v.price)}</small>
                </button>
              ))}
            </div>

            {/* Options */}
            {product.options?.length > 0 && (
              <>
                <div className="demoOptionsLabel">Thêm vào đơn hàng</div>
                <div className="demoOptionList">
                  {product.options.map(o => (
                    <button
                      key={o.id}
                      className={`demoOptionBtn ${options.includes(o) ? 'selected' : ''}`}
                      onClick={() => toggleOption(o)}
                    >
                      {o.name} <span style={{ color: '#9d5c65' }}>+{money(o.price)}</span>
                    </button>
                  ))}
                </div>
              </>
            )}

            {/* Qty + Buy */}
            <div className="demoBuyRow">
              <div className="demoQty">
                <button onClick={() => setQty(q => Math.max(1, q - 1))}>−</button>
                <span>{qty}</span>
                <button onClick={() => setQty(q => q + 1)}>+</button>
              </div>
              <button className="demoBuyBtn" onClick={handleAdd} disabled={!variant}>
                🛒 Thêm vào giỏ
              </button>
              <button className="demoViewCartBtn" onClick={onViewCart}>
                Xem giỏ →
              </button>
            </div>

            {addedMsg && (
              <div className="demoAddedMsg">✓ Đã thêm vào giỏ hàng!</div>
            )}

            {/* Demo notice */}
            <div style={{ marginTop: 16, background: '#fff4ee', border: '1px solid #f0d9d2', borderRadius: 10, padding: '10px 14px', fontSize: 11, color: '#7a4b40', fontWeight: 700 }}>
              🔒 SIMULATED DEMO DATA — Giỏ hàng lưu cục bộ. Không có giao dịch thật.
            </div>

            {/* Product info */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 10, marginTop: 20 }}>
              {[
                { label: 'Danh mục', value: product.category },
                { label: 'Màu sắc', value: product.color },
                { label: 'Dịp phù hợp', value: product.occasion },
                { label: 'Cửa hàng', value: product.shop },
              ].map(({ label, value }) => (
                <div key={label} style={{ background: '#fff', border: '1px solid #eee7df', borderRadius: 10, padding: '10px 12px' }}>
                  <div style={{ fontSize: 10, color: '#9a8e87' }}>{label}</div>
                  <div style={{ fontSize: 13, fontWeight: 700, marginTop: 3 }}>{value}</div>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* Related */}
        {related.length > 0 && (
          <div style={{ marginTop: 40 }}>
            <div className="demoSectionLabel">CÓ THỂ BẠN CŨNG THÍCH</div>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 16, marginTop: 12 }}>
              {related.map(p => (
                <article key={p.id} className="demoCard" onClick={() => onOpenProduct(p)}>
                  <div className="demoCardPhoto" style={{ height: 140 }}>
                    <span>{p.emoji}</span>
                  </div>
                  <div className="demoCardBody">
                    <div className="demoCardName" style={{ fontSize: 13 }}>{p.name}</div>
                    <div className="demoCardPrice">{money(p.variants[0]?.price || p.price)}</div>
                  </div>
                </article>
              ))}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}

// ═══════════════════════════════════════════════════════════════════════════════
// CART VIEW
// ═══════════════════════════════════════════════════════════════════════════════
function CartView({ cart, total, onRemove, onUpdateQty, onCheckout, onContinue }) {
  if (!cart.length) {
    return (
      <div className="demoView">
        <div className="demoCartPage">
          <div className="demoCartPageHeader">
            <h1>🛒 Giỏ hàng</h1>
          </div>
          <div className="demoCartEmpty">
            <div className="emptyEmoji">🛒</div>
            <h2>Giỏ hoa đang chờ bạn</h2>
            <p>Khám phá và chọn những bó hoa xinh cho người thân yêu.</p>
            <button className="demoPrimary" onClick={onContinue}>🌸 Khám phá hoa</button>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="demoView">
      <div className="demoCartPage">
        <div className="demoCartPageHeader">
          <h1>🛒 Giỏ hàng</h1>
          <p>{cart.length} sản phẩm · Nhấn thanh toán để xem preview đơn hàng</p>
        </div>

        <div className="demoCartLayout">
          {/* Items */}
          <div>
            {cart.map(item => (
              <div key={item.key} className="demoCartItem">
                <div className="demoCartEmoji">{item.emoji}</div>
                <div>
                  <div className="demoCartItemName">{item.name}</div>
                  <div className="demoCartItemSub">
                    {item.variant}{item.options.length ? ` · ${item.options.join(', ')}` : ''}
                  </div>
                  <div className="demoCartItemSub">🏪 {item.shop}</div>
                  <div className="demoCartItemQty">
                    <button onClick={() => onUpdateQty(item.key, item.quantity - 1)}>−</button>
                    <span>{item.quantity}</span>
                    <button onClick={() => onUpdateQty(item.key, item.quantity + 1)}>+</button>
                  </div>
                  <button className="demoCartRemove" onClick={() => onRemove(item.key)}>
                    🗑 Xoá
                  </button>
                </div>
                <div>
                  <div className="demoCartItemPrice">{money(item.lineTotal)}</div>
                </div>
              </div>
            ))}
            <button
              style={{ marginTop: 10, fontSize: 12, color: '#9d5c65', fontWeight: 700, display: 'flex', alignItems: 'center', gap: 5 }}
              onClick={onContinue}
            >
              ← Tiếp tục mua sắm
            </button>
          </div>

          {/* Summary */}
          <div className="demoCartRight">
            <div className="demoCartSummary">
              <h2>Tóm tắt đơn hàng</h2>
              {cart.map(item => (
                <div className="demoSummaryRow" key={item.key}>
                  <span>{item.name} × {item.quantity}</span>
                  <b>{money(item.lineTotal)}</b>
                </div>
              ))}
              <div className="demoSummaryRow">
                <span>Phí giao hàng</span>
                <b style={{ color: '#3b7d4b' }}>Demo miễn phí</b>
              </div>
              <div className="demoSummaryTotal">
                <span>Tổng</span>
                <b>{money(total)}</b>
              </div>
              <button className="demoCheckoutBtn" onClick={onCheckout}>
                Tiến hành thanh toán →
              </button>
              <div style={{ marginTop: 12, textAlign: 'center', fontSize: 11, color: '#a09288', fontWeight: 700 }}>
                🔒 DEMO — Không tạo đơn hàng thật
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

// ═══════════════════════════════════════════════════════════════════════════════
// CHECKOUT PREVIEW (no API, no payment, no order)
// ═══════════════════════════════════════════════════════════════════════════════
function CheckoutView({ cart, total, onBack, onShop }) {
  const [confirmed, setConfirmed] = useState(false)

  if (confirmed) {
    return (
      <div className="demoView">
        <div className="demoCheckout">
          <div style={{ textAlign: 'center', padding: '50px 20px' }}>
            <div style={{ fontSize: 70, marginBottom: 16 }}>🎉</div>
            <h1 style={{ fontSize: 28, marginBottom: 10 }}>Xem trước đặt hàng</h1>
            <p style={{ color: '#81766f', marginBottom: 20, fontSize: 15 }}>
              Trong hệ thống thật, đơn hàng sẽ được tạo và giao tới bạn.<br />
              <strong>Đây là demo — không có đơn hàng nào được ghi nhận.</strong>
            </p>
            <div style={{ background: '#fff4ee', border: '1px solid #f0d9d2', borderRadius: 14, padding: '18px 24px', display: 'inline-block', marginBottom: 24 }}>
              <div style={{ fontSize: 12, fontWeight: 700, color: '#7c3030', marginBottom: 6 }}>
                DEMO ONLY — NO REAL ORDER CREATED
              </div>
              <div style={{ fontSize: 20, fontWeight: 700, color: '#9d5c65' }}>
                💐 {cart.length} sản phẩm · {money(total)}
              </div>
            </div>
            <div style={{ display: 'flex', gap: 12, justifyContent: 'center' }}>
              <button className="demoPrimary" onClick={onShop}>🌸 Tiếp tục mua sắm</button>
              <button className="demoGhost" onClick={onBack}>← Quay lại giỏ</button>
            </div>
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="demoView">
      <div className="demoCheckout">
        <div className="demoCheckoutBanner">
          DEMO ONLY — NO REAL ORDER CREATED · Đây là màn hình xem trước. Không có thanh toán thật.
        </div>

        <button className="demoBack" onClick={onBack}>← Quay lại giỏ hàng</button>

        <div className="demoCheckoutCard">
          <h2>🌸 Sản phẩm đặt hàng</h2>
          {cart.map(item => (
            <div key={item.key} className="demoCheckoutItem">
              <span className="emoji">{item.emoji}</span>
              <div className="info">
                <b>{item.name}</b>
                <small>{item.variant} · {item.shop} · SL: {item.quantity}</small>
              </div>
              <span className="price">{money(item.lineTotal)}</span>
            </div>
          ))}
          <div className="demoCheckoutTotalRow">
            <span>Tổng cộng</span>
            <span>{money(total)}</span>
          </div>
        </div>

        <div className="demoCheckoutCard">
          <h2>📋 Thông tin giao hàng (Demo)</h2>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
            {['Họ và tên', 'Số điện thoại', 'Địa chỉ', 'Thời gian giao'].map(label => (
              <div key={label} style={{ gridColumn: label === 'Địa chỉ' || label === 'Thời gian giao' ? '1 / -1' : 'auto' }}>
                <label style={{ fontSize: 11, fontWeight: 700, color: '#766b64', display: 'block', marginBottom: 4 }}>{label}</label>
                <input
                  readOnly
                  value={`[Demo — ${label}]`}
                  style={{ width: '100%', border: '1px solid #e2d8d0', borderRadius: 8, padding: '10px 12px', fontSize: 13, background: '#faf7f4', color: '#9a8e87' }}
                />
              </div>
            ))}
          </div>
          <div style={{ marginTop: 12, fontSize: 11, color: '#a09288', fontWeight: 700 }}>
            ℹ️ Demo: Trường thông tin giao hàng chỉ hiển thị minh hoạ, không được gửi đi đâu.
          </div>
        </div>

        <div className="demoCheckoutCard">
          <h2>💳 Phương thức thanh toán (Demo)</h2>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {['Tiền mặt khi nhận (COD)', 'Chuyển khoản ngân hàng', 'Ví MoMo / ZaloPay'].map(method => (
              <label key={method} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '12px 14px', border: '1px solid #eadfd8', borderRadius: 10, cursor: 'pointer', background: '#fff' }}>
                <input type="radio" name="payment" defaultChecked={method.includes('COD')} style={{ accentColor: '#9d5c65' }} />
                <span style={{ fontSize: 13 }}>{method}</span>
                <span style={{ marginLeft: 'auto', fontSize: 10, color: '#a09288', fontWeight: 700 }}>DEMO</span>
              </label>
            ))}
          </div>
        </div>

        <button className="demoCheckoutConfirmBtn" onClick={() => setConfirmed(true)}>
          🎉 Xác nhận đặt hàng (Demo Preview)
        </button>
        <div style={{ textAlign: 'center', marginTop: 10, fontSize: 11, fontWeight: 700, color: '#7c3030' }}>
          DEMO ONLY — NO REAL ORDER CREATED · Không có giao dịch tài chính
        </div>
      </div>
    </div>
  )
}

// ═══════════════════════════════════════════════════════════════════════════════
// AI FLOWER ASSISTANT
// SIMULATED AI — NOT CONNECTED TO LIVE AI MODEL
// ═══════════════════════════════════════════════════════════════════════════════
const AI_WELCOME = {
  role: 'ai',
  text: 'Xin chào! 🌸 Mình là AI FLOWER Assistant (Demo). Hãy kể cho mình nghe:\n\n• Bạn muốn tặng hoa cho **ai**?\n• Dịp **gì** (sinh nhật, tình yêu, khai trương…)?\n• **Ngân sách** khoảng bao nhiêu?\n\nMình sẽ gợi ý bó hoa phù hợp nhất cho bạn!',
  products: [],
}

const AI_SUGGESTIONS = [
  { emoji: '🌹', text: 'Tặng người yêu nhân dịp Valentine, ngân sách 500k' },
  { emoji: '🌻', text: 'Hoa sinh nhật cho bạn thân, tươi vui dưới 400k' },
  { emoji: '🪻', text: 'Giỏ hoa khai trương văn phòng, khoảng 1 triệu' },
  { emoji: '🌷', text: 'Hoa cao cấp nhập khẩu tặng sếp' },
  { emoji: '💐', text: 'Combo hoa và quà tặng sinh nhật mẹ' },
]

function renderText(text) {
  return text.split(/(\*\*[^\n]+?\*\*)/g).map((part, index) =>
    index % 2 ? <strong key={index}>{part.slice(2, -2)}</strong> : part
  )
}

function AIView({ onOpenProduct, onAddToCart }) {
  const [messages, setMessages] = useState([AI_WELCOME])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const [conversation, setConversation] = useState([])
  const bodyRef = useRef(null)

  useEffect(() => {
    if (bodyRef.current) bodyRef.current.scrollTop = bodyRef.current.scrollHeight
  }, [messages, loading])

  const send = async (msg = input) => {
    const message = String(msg || '').trim()
    if (!message || loading) return
    setInput('')
    const userMsg = { role: 'user', text: message }
    setMessages(prev => [...prev, userMsg])
    setLoading(true)
    const nextConv = [...conversation, { role: 'user', content: message }]

    // Simulate a small delay for realism
    await new Promise(r => setTimeout(r, 600 + Math.random() * 400))
    const result = getDemoAIResponse(message, nextConv)
    const aiMsg = { role: 'ai', text: result.text, products: result.products || [] }
    setMessages(prev => [...prev, aiMsg])
    setConversation([...nextConv, { role: 'assistant', content: result.text }])
    setLoading(false)
  }

  const handleAddToCart = (product) => {
    onAddToCart(product, product.variants[0], [], 1)
  }

  return (
    <div className="demoView">
      <div className="demoAIPage">
        {/* Left: Intro */}
        <div className="demoAIIntro">
          <div className="demoAIBadge">🤖 AI FLOWER Assistant</div>
          <h1>Tìm đúng bó hoa<br /><em>cho đúng người.</em></h1>
          <p>
            Nói cho AI biết bạn muốn tặng hoa cho ai, nhân dịp gì và ngân sách bao nhiêu.
            AI sẽ gợi ý những bó hoa phù hợp nhất từ catalog demo.
          </p>
          <div style={{ background: '#fff4ee', border: '1px solid #f0d9d2', borderRadius: 12, padding: '12px 16px', fontSize: 12, color: '#7a4b40', fontWeight: 700, marginBottom: 24 }}>
            ⚠️ SIMULATED AI — NOT CONNECTED TO LIVE AI MODEL<br />
            <span style={{ fontWeight: 400, fontSize: 11 }}>AI này dùng bộ luật demo, không gọi API AI bên ngoài, không phát sinh chi phí.</span>
          </div>

          <div className="demoAISuggestions">
            <h3>💡 Thử hỏi AI:</h3>
            <div className="demoAISuggestionList">
              {AI_SUGGESTIONS.map(s => (
                <button key={s.text} className="demoAISuggestionBtn" onClick={() => send(s.text)}>
                  <span className="demoAISuggestionEmoji">{s.emoji}</span>
                  <span>{s.text}</span>
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Right: Chat */}
        <div className="demoAIChat">
          <div className="demoAIChatHead">
            <div className="demoAIAvatar">🌸</div>
            <div>
              <b>AI FLOWER Assistant</b>
              <small>Tư vấn hoa thông minh</small>
            </div>
            <div className="demoAIChatBadge">DEMO MODE</div>
          </div>

          <div className="demoAIChatBody" ref={bodyRef}>
            {messages.map((msg, i) => (
              <div key={i} className={`demoAIMsg ${msg.role}`}>
                <div>
                  <div style={{ whiteSpace: 'pre-line' }}>{renderText(msg.text)}</div>
                  {/* Product recommendations */}
                  {msg.role === 'ai' && msg.products?.length > 0 && (
                    <div className="demoAIProducts">
                      {msg.products.map(p => (
                        <div key={p.id} className="demoAIProductCard">
                          <span className="demoAIProductEmoji">{p.emoji}</span>
                          <div className="demoAIProductInfo">
                            <b>{p.name}</b>
                            <span className="shop">🏪 {p.shop}</span>
                            {p.recommendationReason && (
                              <span className="reason">✨ {p.recommendationReason}</span>
                            )}
                          </div>
                          <div>
                            <div className="demoAIProductPrice">{money(p.variants?.[0]?.price || p.price)}</div>
                            <button
                              className="demoAIProductCTA"
                              onClick={() => onOpenProduct(p)}
                              style={{ display: 'flex', alignItems: 'center', gap: 3, marginTop: 4, background: 'none', border: 'none', fontSize: 10, color: '#9d5c65', cursor: 'pointer', fontWeight: 700 }}
                            >
                              Xem chi tiết →
                            </button>
                            <button
                              onClick={() => handleAddToCart(p)}
                              style={{ display: 'flex', alignItems: 'center', gap: 3, marginTop: 3, background: 'none', border: '1px solid #e9d6d0', borderRadius: 7, padding: '3px 8px', fontSize: 10, color: '#9d5c65', cursor: 'pointer', fontWeight: 700 }}
                            >
                              🛒 Thêm giỏ
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            ))}
            {loading && (
              <div className="demoAIMsg ai">
                <div>
                  <span className="demoAITyping">
                    <span /><span /><span />
                  </span>
                </div>
              </div>
            )}
          </div>

          <div className="demoAIChatInput">
            <input
              value={input}
              onChange={e => setInput(e.target.value)}
              onKeyDown={e => e.key === 'Enter' && send()}
              placeholder="Nhập câu hỏi, dịp tặng, ngân sách..."
              disabled={loading}
            />
            <button className="demoAISendBtn" onClick={() => send()} disabled={loading || !input.trim()}>
              ➤
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}

// ═══════════════════════════════════════════════════════════════════════════════
// IMAGE SEARCH DEMO
// SIMULATED IMAGE SEARCH — NOT REAL AI RECOGNITION
// ═══════════════════════════════════════════════════════════════════════════════
const IMAGE_RESULTS_POOL = {
  default: ['demo-001', 'demo-002', 'demo-003'],
  warm: ['demo-001', 'demo-005', 'demo-002'],
  cool: ['demo-003', 'demo-007', 'demo-004'],
  festive: ['demo-006', 'demo-005', 'demo-001'],
  minimal: ['demo-004', 'demo-007', 'demo-003'],
  wedding: ['demo-008', 'demo-003', 'demo-001'],
}

function pickSimulatedResults(fileName) {
  const n = (fileName || '').toLowerCase()
  if (/rose|hong|love|heart|red/.test(n)) return IMAGE_RESULTS_POOL.warm
  if (/blue|lavender|cool|calm|cam|tu cau/.test(n)) return IMAGE_RESULTS_POOL.cool
  if (/wedding|cuoi|bride/.test(n)) return IMAGE_RESULTS_POOL.wedding
  if (/khai|open|grand/.test(n)) return IMAGE_RESULTS_POOL.festive
  if (/baby|white|minimal/.test(n)) return IMAGE_RESULTS_POOL.minimal
  // Random pick for unmatched
  const pools = Object.values(IMAGE_RESULTS_POOL)
  return pools[Math.floor(Math.random() * pools.length)]
}

function ImageSearchView({ onOpenProduct }) {
  const [preview, setPreview] = useState(null)
  const [analyzing, setAnalyzing] = useState(false)
  const [results, setResults] = useState(null)
  const fileRef = useRef(null)

  const handleFile = e => {
    const file = e.target.files?.[0]
    if (!file) return
    if (!file.type.startsWith('image/')) { alert('Vui lòng chọn file ảnh.'); return }
    const url = URL.createObjectURL(file)
    setPreview({ file, url })
    setResults(null)
    e.target.value = ''
  }

  const analyze = async () => {
    if (!preview) return
    setAnalyzing(true)
    // Simulate analysis delay
    await new Promise(r => setTimeout(r, 1200 + Math.random() * 800))
    const ids = pickSimulatedResults(preview.file.name)
    const found = ids.map(id => DEMO_CATALOG.find(p => p.id === id)).filter(Boolean)
    setResults(found)
    setAnalyzing(false)
  }

  return (
    <div className="demoView">
      <div className="demoImagePage">
        <h1>📷 Tìm hoa bằng hình ảnh</h1>
        <p>Tải lên ảnh bó hoa bạn thích. AI sẽ gợi ý những sản phẩm tương tự từ catalog.</p>

        <div className="demoImageSimBadge">
          🔬 SIMULATED IMAGE SEARCH — NOT REAL AI RECOGNITION
        </div>

        {!preview ? (
          <div
            className="demoImageDropzone"
            onClick={() => fileRef.current?.click()}
          >
            <div className="dropIcon">🖼️</div>
            <h2>Chọn ảnh từ thiết bị</h2>
            <p>Nhấn để chọn ảnh JPG, PNG hoặc WebP từ điện thoại hoặc laptop.</p>
            <p style={{ marginTop: 8, fontSize: 11, fontWeight: 700, color: '#9d5c65' }}>Ảnh chỉ được xử lý cục bộ — không upload ra Internet.</p>
            <input ref={fileRef} type="file" accept="image/*" style={{ display: 'none' }} onChange={handleFile} />
          </div>
        ) : (
          <>
            <div className="demoImagePreview">
              <img src={preview.url} alt="Ảnh đã chọn" />
              <div className="demoImagePreviewInfo">
                <h3>Ảnh đã chọn</h3>
                <p style={{ wordBreak: 'break-all' }}>{preview.file.name}</p>
                <p style={{ fontSize: 11, color: '#9a8e87' }}>Kích thước: {(preview.file.size / 1024).toFixed(1)} KB</p>
                <p style={{ marginTop: 8, fontSize: 11, fontWeight: 700, color: '#7c3030' }}>
                  ⚠️ Ảnh chỉ xử lý cục bộ trong trình duyệt. Không upload Backend. Không gọi AI Vision API.
                </p>
                <div style={{ marginTop: 14, display: 'flex', gap: 10 }}>
                  <button
                    className="demoAnalyzeBtn"
                    onClick={analyze}
                    disabled={analyzing}
                  >
                    {analyzing ? '🔍 Đang phân tích...' : '🔍 Tìm sản phẩm tương tự'}
                  </button>
                  <button
                    className="demoGhost"
                    onClick={() => { setPreview(null); setResults(null) }}
                    style={{ padding: '10px 16px', fontSize: 13 }}
                  >
                    Chọn ảnh khác
                  </button>
                </div>
              </div>
            </div>

            {analyzing && (
              <div style={{ textAlign: 'center', padding: '30px 20px', color: '#9a8e87' }}>
                <div style={{ fontSize: 40, marginBottom: 10 }}>🔍</div>
                <p>Đang phân tích đặc điểm hình ảnh mô phỏng...</p>
              </div>
            )}

            {results && (
              <div className="demoImageResults">
                <div className="demoImageSimNote">
                  ⚠️ SIMULATED IMAGE SEARCH — Kết quả được chọn từ catalog demo dựa trên tên file và ngẫu nhiên.
                  Không phải nhận diện AI thật.
                </div>
                <h2>Sản phẩm tương tự gợi ý</h2>
                <div className="demoGrid" style={{ padding: 0 }}>
                  {results.map(p => (
                    <article key={p.id} className="demoCard" onClick={() => onOpenProduct(p)}>
                      <div className="demoCardPhoto">
                        <div className="demoCardBadge">{p.category}</div>
                        <span>{p.emoji}</span>
                      </div>
                      <div className="demoCardBody">
                        <div className="demoCardShop">🏪 {p.shop}</div>
                        <div className="demoCardName">{p.name}</div>
                        <div className="demoCardDesc">{p.description}</div>
                        <div className="demoCardBottom">
                          <span className="demoCardPrice">{money(p.variants[0]?.price || p.price)}</span>
                          <span className="demoCardRating">⭐ {p.rating}</span>
                        </div>
                        <div className="demoCardCTA" style={{ marginTop: 10 }}>Xem chi tiết →</div>
                      </div>
                    </article>
                  ))}
                </div>
              </div>
            )}
          </>
        )}
      </div>
    </div>
  )
}
