import { ReviewImages } from '../components/ReviewImages'
import { useEffect, useMemo, useRef, useState } from 'react'
import { ArrowLeft, Maximize2, MessageCircle, Play, ShieldCheck, ShoppingBag, Star, Truck, Volume2, VolumeX, X } from 'lucide-react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { useStore } from '../context/StoreContext'
import ProductCard from '../components/ProductCard'
import SoldQuantity from '../components/SoldQuantity'
import { api, COMMERCIAL_LIVE } from '../services/api'
import { reviewRating } from '../services/reviewRating'
import { purchaseLimit, formatProductPrice, variantPrice, productPrice, materialLabel } from '../utils/storefrontProduct'
import { buildProductGallery, nextProductImage } from '../utils/productGallery'

const money = n => Number(n || 0).toLocaleString('vi-VN') + 'đ'

function Stars({ value }) {
  if (value == null) return null
  return (
    <span className="stars" aria-label={`${value} trên 5 sao`} style={{ display: 'inline-flex', gap: 2, color: '#F59E0B' }}>
      {[1, 2, 3, 4, 5].map(star => (
        <Star key={star} size={14} fill={star <= Math.round(value) ? 'currentColor' : 'none'} />
      ))}
    </span>
  )
}

export default function ProductDetail() {
  const { id } = useParams()
  return <ProductDetails key={id} id={id} />
}

function ProductDetails({ id }) {
  const nav = useNavigate()
  const [searchParams] = useSearchParams()
  const requestedVariantId = Number(searchParams.get('variant'))
  const { products, addToCart, refreshCart, catalogLoading, error: catalogError, retryCatalog, loading: sessionLoading, user } = useStore()
  const [detail, setDetail] = useState(null)
  const [detailError, setDetailError] = useState(null)
  const [attempt, setAttempt] = useState(0)
  const product = COMMERCIAL_LIVE ? detail : products.find(item => item.id === Number(id))
  const loading = COMMERCIAL_LIVE ? !detail && !detailError : catalogLoading
  const unavailable = COMMERCIAL_LIVE ? detailError?.status === 404 : !catalogError
  const variants = (product?.variants || []).filter(item => item.is_active !== false)
  const [saving, setSaving] = useState(false)
  const pending = useRef(false)
  const [purchaseNotice, setPurchaseNotice] = useState('')
  const [pendingCheckout, setPendingCheckout] = useState(null)
  const [variantId, setVariantId] = useState(() => (Number.isInteger(requestedVariantId) && requestedVariantId > 0 ? requestedVariantId : null))
  const fromPrice = product ? productPrice(product)?.min : null
  const variant = variants.find(item => item.id === variantId)
    || variants.find(item => purchaseLimit(item) > 0 && variantPrice(item) === fromPrice)
    || variants[0]
  const limit = purchaseLimit(variant)
  const canBuy = limit > 0 && variantPrice(variant) != null
  const [options, setOptions] = useState([])
  const [quantity, setQuantity] = useState(1)
  const [mediaKey, setMediaKey] = useState(null)
  const swipeStart = useRef(null)
  const swiped = useRef(false)
  const [zoomedMedia, setZoomedMedia] = useState(null)
  const [failedImages, setFailedImages] = useState({})
  const zoomDialog = useRef(null)
  const closeZoom = () => {
    zoomDialog.current?.close()
    setZoomedMedia(null)
  }
  const markImageFailed = url => setFailedImages(current => ({ ...current, [url]: true }))
  const [isVideoMuted, setIsVideoMuted] = useState(true)
  const mainVideoRef = useRef(null)
  const dialogVideoRef = useRef(null)
  const [videoNotice, setVideoNotice] = useState('')
  const [reviewsList, setReviewsList] = useState(null)
  const [reviewSummary, setReviewSummary] = useState(null)

  useEffect(() => { window.scrollTo({ top: 0, left: 0, behavior: 'auto' }) }, [id])
  useEffect(() => {
    if (!COMMERCIAL_LIVE) return
    let active = true
    api.product(id).then(value => {
      if (active) setDetail({ ...value, shop: value.shop_name, category: value.occasion || 'Khác', reviews: value.review_count })
    }).catch(error => { if (active) setDetailError(error) })
    return () => { active = false }
  }, [id, attempt])

  useEffect(() => {
    const dialog = zoomDialog.current
    if (!dialog) return
    if (zoomedMedia && !dialog.open) dialog.showModal()
    if (!zoomedMedia && dialog.open) dialog.close()
  }, [zoomedMedia])

  useEffect(() => {
    if (product) {
      api.reviews(product.id).then(setReviewsList).catch(() => setReviewsList(null))
      api.reviewSummary(product.id).then(setReviewSummary).catch(() => setReviewSummary(null))
    }
  }, [product])

  const related = useMemo(() => {
    if (!product) return []
    return products.filter(item => item.id !== product.id && (item.shop_id === product.shop_id || item.category === product.category)).slice(0, 4)
  }, [products, product])

  if (loading) return (
    <main className="page productDetailPage">
      <div className="productDetailOverview">
        <div className="skeleton" style={{ height: 480, borderRadius: 'var(--r-xl)' }} />
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {[200, 300, 150, 100, 200, 160].map((w, i) => (
            <div key={i} className="skeleton" style={{ height: 20 + i * 4, width: `${w}px`, maxWidth: '100%', borderRadius: 8 }} />
          ))}
        </div>
      </div>
    </main>
  )

  if (!product) return (
    <main className="page productDetailPage">
      <div style={{ textAlign: 'center', padding: '100px 24px' }}>
        <div style={{ fontSize: 72, marginBottom: 16 }}>🌷</div>
        <h2 style={{ fontFamily: 'var(--font-display)', color: 'var(--c-botanical)', fontSize: '2rem', marginBottom: 8 }}>{unavailable ? 'Không tìm thấy sản phẩm' : 'Không thể tải sản phẩm'}</h2>
        <p style={{ color: 'var(--c-muted)', marginBottom: 24 }}>{unavailable ? 'Sản phẩm này đã không còn hoặc đường dẫn không đúng.' : 'Vui lòng thử tải lại.'}</p>
        {!unavailable && <button className="secondary" type="button" onClick={() => {
          if (COMMERCIAL_LIVE) { setDetailError(null); setAttempt(n => n + 1) }
          else retryCatalog()
        }}>Thử lại</button>}
        <Link className="primary" to="/search">Quay lại khám phá</Link>
      </div>
    </main>
  )

  const price = variantPrice(variant)
  const toggleVideoMute = event => {
    event?.stopPropagation()
    if (mainVideoRef.current) {
      const nextMuted = !mainVideoRef.current.muted
      mainVideoRef.current.muted = nextMuted
      setIsVideoMuted(nextMuted)
      if (!nextMuted) { mainVideoRef.current.volume = 1.0; mainVideoRef.current.play().catch(() => {}) }
    } else { setIsVideoMuted(prev => !prev) }
  }

  const { entries: gallery, byVariant } = buildProductGallery(product, window.location.origin, COMMERCIAL_LIVE)
  const activeMedia = Math.max(0, gallery.findIndex(item => item.key === mediaKey))
  const mainItem = gallery[activeMedia]
  const selectMedia = key => {
    mainVideoRef.current?.pause()
    dialogVideoRef.current?.pause()
    setVideoNotice('')
    setIsVideoMuted(true)
    setMediaKey(key)
    setZoomedMedia(null)
  }
  const finishVideo = () => {
    const image = nextProductImage(gallery.filter(item => !failedImages[item.url]), byVariant.get(variant?.id))
    if (image) {
      setIsVideoMuted(true)
      setMediaKey(image.key)
      setZoomedMedia(current => current ? { type: 'image', url: image.url } : null)
    }
  }
  const videoFailed = () => { setVideoNotice('Video hiện không phát được. Bạn có thể xem ảnh sản phẩm.'); finishVideo() }
  const handleSwipe = event => {
    const start = swipeStart.current
    swipeStart.current = null
    if (!start || event.pointerType !== 'touch' || mainItem?.type === 'video') return
    const dx = event.clientX - start.x
    const dy = event.clientY - start.y
    if (Math.abs(dx) < 40 || Math.abs(dx) <= Math.abs(dy)) return
    swiped.current = true
    const target = gallery[activeMedia + (dx < 0 ? 1 : -1)]
    if (target) selectMedia(target.key)
  }
  const reviews = reviewsList?.length ?? Number(product.reviews || 0)
  const rating = reviewsList == null ? reviewRating(product)
    : reviews ? reviewsList.reduce((sum, review) => sum + review.rating, 0) / reviews : null
  const checkoutLine = cartId => nav('/checkout?items=' + cartId, { state: { fromBuyNow: true } })
  const addProduct = async buy => {
    if (pending.current || !canBuy || quantity > limit || sessionLoading) return
    if (!user) {
      nav('/login', { state: { from: '/product/' + id + '?variant=' + variant.id } })
      return
    }
    pending.current = true
    setSaving(true)
    setPurchaseNotice('')
    try {
      const added = await addToCart(product, variant, options, quantity)
      if (buy && Number.isSafeInteger(added.cartId) && added.cartId > 0) {
        if (added.refreshed) checkoutLine(added.cartId)
        else setPendingCheckout(added.cartId)
      } else if (buy) {
        setPurchaseNotice('Đã ghi vào giỏ. Hãy mở giỏ hàng để chọn sản phẩm cần thanh toán.')
      }
    } catch (error) {
      setPurchaseNotice(error.status === 409 ? error.message : 'Chưa xác nhận được việc thêm vào giỏ. Vui lòng kiểm tra giỏ trước khi thử lại.')
    } finally {
      pending.current = false
      setSaving(false)
    }
  }
  const resumeCheckout = async () => {
    if (pending.current) return
    pending.current = true
    setSaving(true)
    try {
      const items = await refreshCart()
      if (items?.some(item => item.cartId === pendingCheckout)) checkoutLine(pendingCheckout)
      else setPurchaseNotice('Chưa tải được dòng cần thanh toán. Vui lòng thử lại hoặc mở giỏ hàng.')
    } finally {
      pending.current = false
      setSaving(false)
    }
  }

  const btnBase = { border: 'none', borderRadius: 12, fontWeight: 700, cursor: 'pointer', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 8, transition: 'all 0.2s var(--ease-spring)', fontSize: '0.95rem' }

  return (
    <main className="page productDetailPage" style={{ background: 'var(--c-canvas)' }}>
      {/* Breadcrumb */}
      <div style={{ maxWidth: 1200, margin: '0 auto', padding: '20px 24px 0' }}>
        <nav className="productBreadcrumb" aria-label="Đường dẫn sản phẩm">
          <Link to="/search" style={{ display: 'flex', alignItems: 'center', gap: 4, color: 'var(--c-primary)', textDecoration: 'none', fontWeight: 600 }}>
            <ArrowLeft size={14} /> Khám phá
          </Link>
          <span>/</span><span>{product.category}</span><span>/</span>
          <b style={{ color: 'var(--c-text)' }}>{product.name}</b>
        </nav>
      </div>

      {/* Product overview */}
      <section className="productDetailOverview">

        {/* Media */}
        <div>
          <div className="productGalleryView"
            onPointerDown={event => {
              swiped.current = false
              if (event.pointerType === 'touch') swipeStart.current = { x: event.clientX, y: event.clientY }
            }}
            onClickCapture={event => {
              if (swiped.current && event.detail > 0) {
                event.preventDefault()
                event.stopPropagation()
                swiped.current = false
              }
            }}
            onPointerUp={handleSwipe} onPointerCancel={() => { swipeStart.current = null }}
            style={{ position: 'relative', borderRadius: 'var(--r-xl)', overflow: 'hidden', background: 'var(--c-surface)', boxShadow: 'var(--shadow-hover)', marginBottom: 12, aspectRatio: '4/3' }}>
            {mainItem.type === 'image' && !failedImages[mainItem.url] && (
              <button type="button" onClick={() => setZoomedMedia({ type: 'image', url: mainItem.url })} aria-label="Phóng to"
                style={{ display: 'block', width: '100%', height: '100%', background: 'none', border: 'none', cursor: 'zoom-in', padding: 0 }}>
                <img src={mainItem.url} onError={() => markImageFailed(mainItem.url)} alt={`${product.name} - ảnh ${activeMedia + 1}`}
                  style={{ width: '100%', height: '100%', objectFit: COMMERCIAL_LIVE ? 'contain' : 'cover', transition: 'transform 0.5s var(--ease-spring)' }}
                  onMouseEnter={e => { if (!COMMERCIAL_LIVE) e.currentTarget.style.transform = 'scale(1.04)' }}
                  onMouseLeave={e => e.currentTarget.style.transform = 'scale(1)'} />
              </button>
            )}
            {mainItem?.type === 'video' && (
              <div style={{ width: '100%', height: '100%', position: 'relative' }}>
                <video key={mainItem.key} ref={mainVideoRef} src={mainItem.url} controls autoPlay={COMMERCIAL_LIVE && !zoomedMedia}
                  playsInline preload="metadata" muted={isVideoMuted} onEnded={finishVideo} onError={videoFailed}
                  onPlay={() => { dialogVideoRef.current?.pause(); setVideoNotice('') }}
                  onVolumeChange={() => { if (mainVideoRef.current) setIsVideoMuted(mainVideoRef.current.muted) }}
                  style={{ width: '100%', height: '100%', objectFit: COMMERCIAL_LIVE ? 'contain' : 'cover' }} />
                <div style={{ position: 'absolute', top: 12, right: 12, display: 'flex', gap: 8 }}>
                  {[{ label: 'Mở video toàn màn hình', icon: <Maximize2 size={14}/>, action: () => {
                    const time = mainVideoRef.current?.currentTime || 0
                    mainVideoRef.current?.pause()
                    setZoomedMedia({ type: 'video', url: mainItem.url, time })
                  } },
                    { label: '', icon: isVideoMuted ? <VolumeX size={14}/> : <Volume2 size={14}/>, action: toggleVideoMute }].map((btn, i) => (
                    <button key={i} type="button" onClick={btn.action} aria-label={btn.label || (isVideoMuted ? 'Bật tiếng' : 'Tắt tiếng')}
                      style={{ background: 'rgba(0,0,0,0.6)', color: '#fff', border: 'none', borderRadius: 8, padding: '6px 12px', cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 5, fontSize: '0.8rem', backdropFilter: 'blur(8px)' }}>
                      {btn.icon} {btn.label}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {(mainItem.type === 'emoji' || failedImages[mainItem.url]) && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%', fontSize: 96 }} role="img" aria-label="Chưa có ảnh sản phẩm">{product.emoji || '🌸'}</div>
            )}
          </div>

          {videoNotice && <p className="productVideoNotice" role="status">{videoNotice}</p>}
          {/* Thumbnails */}
          <div style={{ display: 'flex', gap: 8, overflowX: 'auto', paddingBottom: 4 }}>
            {gallery.map((item, index) => {
              const isActive = activeMedia === index
              return (
                <button key={item.key} type="button" aria-pressed={isActive}
                  onClick={() => selectMedia(item.key)}
                  aria-label={item.type === 'video' ? 'Xem video' : `Xem ảnh ${index + 1}`}
                  style={{ flex: '0 0 72px', height: 72, borderRadius: 10, overflow: 'hidden', border: `2px solid ${isActive ? 'var(--c-primary)' : 'transparent'}`, cursor: 'pointer', background: 'var(--c-surface)', padding: 0, position: 'relative', boxShadow: isActive ? '0 0 0 3px var(--c-primary-glow)' : 'var(--shadow-card)', transition: 'all 0.2s' }}>
                  {item.type === 'image' && (failedImages[item.url]
                    ? <span aria-hidden="true">{product.emoji || '🌸'}</span>
                    : <img src={item.url} alt="" loading="lazy" onError={() => markImageFailed(item.url)} style={{ width: '100%', height: '100%', objectFit: 'cover' }} />)}
                  {item.type === 'video' && (<>
                    <video src={item.url} muted preload="metadata" style={{ width: '100%', height: '100%', objectFit: 'cover' }} />
                    <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(0,0,0,0.3)', color: '#fff' }}><Play size={18} fill="currentColor" /></div>
                  </>)}
                  {item.type === 'emoji' && <span style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', height: '100%', fontSize: 28 }}>{item.url}</span>}
                </button>
              )
            })}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 10, fontSize: '0.78rem', color: 'var(--c-muted)' }}>
            <ShieldCheck size={13} style={{ color: 'var(--c-sage)' }} />
            Toàn bộ hình ảnh và video sản phẩm từ người bán
          </div>
        </div>

        {/* Product info */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.85rem' }}>
            <Link to={"/shop/" + product.shop_id} style={{ color: 'var(--c-sage)', fontWeight: 600 }}>
              {product.shop || "Cửa hàng"}
            </Link>
          </div>

          <h1 style={{ fontFamily: 'var(--font-display)', fontSize: 'clamp(1.4rem, 2.5vw, 2rem)', color: 'var(--c-botanical)', lineHeight: 1.25, margin: 0 }}>{product.name}</h1>

          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            {rating != null && <strong style={{ color: '#F59E0B', fontWeight: 800 }}>{rating.toFixed(1)}</strong>}
            <Stars value={rating} />
            <span style={{ color: 'var(--c-muted)', fontSize: '0.85rem' }}>{reviews.toLocaleString('vi-VN')} đánh giá</span>
            <SoldQuantity value={product.sold_quantity} status={product.sold_quantity_status} className="productSoldDetail"/>
          </div>

          <div style={{ background: 'var(--c-primary-light)', borderRadius: 'var(--r-xl)', padding: '18px 20px', border: '1px solid var(--c-primary-glow)' }}>
            <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
              <strong style={{ fontSize: 'clamp(1.8rem, 3vw, 2.4rem)', color: 'var(--c-primary)', fontWeight: 800, letterSpacing: '-0.02em' }}>{formatProductPrice(price)}</strong>
              {!COMMERCIAL_LIVE && price != null && <>
                <s style={{ color: 'var(--c-muted)', fontSize: '1rem' }}>{money(price * 1.25)}</s>
                <span style={{ background: 'var(--c-primary)', color: '#fff', padding: '2px 10px', borderRadius: 20, fontSize: '0.78rem', fontWeight: 700 }}>-20%</span>
              </>}
            </div>
            {!COMMERCIAL_LIVE && <small style={{ color: 'var(--c-muted)', fontSize: '0.78rem', display: 'block', marginTop: 4 }}>Giá tốt hôm nay · Có thể áp dụng mã giảm giá của shop</small>}
          </div>

          {[{ icon: <Truck size={16}/>, t: 'Giao hoa', s: 'Xem phương thức và phí giao tại bước thanh toán' }].map((b, i) => (
            <div key={i} style={{ display: 'flex', gap: 12, alignItems: 'center', padding: '10px 14px', background: 'var(--c-surface)', borderRadius: 10, border: '1px solid var(--c-border)' }}>
              <span style={{ color: 'var(--c-sage)', flexShrink: 0 }}>{b.icon}</span>
              <div><b style={{ display: 'block', fontSize: '0.88rem', fontWeight: 600 }}>{b.t}</b><span style={{ fontSize: '0.8rem', color: 'var(--c-muted)' }}>{b.s}</span></div>
            </div>
          ))}

          {/* Variants */}
          <div>
            <h3 style={{ fontSize: '0.88rem', fontWeight: 700, marginBottom: 6, display: 'flex', gap: 8, alignItems: 'baseline' }}>
              Chọn mẫu <small style={{ fontWeight: 400, color: 'var(--c-muted)', fontSize: '0.8rem' }}>{variant ? variant.name : 'Chưa chọn'}</small>
            </h3>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
              {variants.map(item => {
                const sel = variant?.id === item.id
                return (
                  <button key={item.id || item.name} type="button" aria-pressed={sel} disabled={saving || pendingCheckout != null}
                    onClick={() => {
                      setVariantId(item.id)
                      setQuantity(1)
                      selectMedia(byVariant.get(item.id) || nextProductImage(gallery)?.key || gallery[0]?.key)
                    }}
                    style={{ padding: '8px 16px', borderRadius: 'var(--r-pill)', cursor: 'pointer', fontSize: '0.85rem', fontWeight: 600, transition: 'all 0.2s', border: `2px solid ${sel ? 'var(--c-primary)' : 'var(--c-border)'}`, background: sel ? 'var(--c-primary)' : 'var(--c-surface)', color: sel ? '#fff' : 'var(--c-text)' }}>
                    {item.name}
                    <small style={{ display: 'block', fontSize: '0.72rem', opacity: 0.85 }}>{formatProductPrice(variantPrice(item))}</small>
                  </button>
                )
              })}
            </div>
          </div>

          <p className="variantSold">Biến thể đang chọn: <SoldQuantity value={variant?.sold_quantity} status={variant?.sold_quantity_status}/></p>

          {/* Options */}
          {product.options?.length > 0 && (
            <div>
              <h3 style={{ fontSize: '0.88rem', fontWeight: 700, marginBottom: 8 }}>Thêm vào đơn hàng</h3>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                {product.options.map(item => {
                  const sel = options.includes(item)
                  return (
                    <button key={item.name} disabled={saving || pendingCheckout != null} onClick={() => setOptions(c => c.includes(item) ? c.filter(o => o !== item) : [...c, item])}
                      style={{ padding: '8px 16px', borderRadius: 'var(--r-pill)', cursor: 'pointer', fontSize: '0.85rem', fontWeight: 600, transition: 'all 0.2s', border: `2px solid ${sel ? 'var(--c-sage)' : 'var(--c-border)'}`, background: sel ? 'var(--c-sage)' : 'var(--c-surface)', color: sel ? '#fff' : 'var(--c-text)' }}>
                      {item.name}<small style={{ display: 'block', fontSize: '0.72rem', opacity: 0.85 }}>+{money(item.price)}</small>
                    </button>
                  )
                })}
              </div>
            </div>
          )}

          <p role="status">{!canBuy ? (['IN_STOCK','SAME_DAY'].includes(variant?.availability_type) && limit === 0 ? 'Mẫu đã hết hàng' : 'Mẫu hiện chưa thể đặt')
            : variant.availability_type === 'PRE_ORDER' ? 'Đặt trước · Kiểm tra lịch khi thanh toán'
            : variant.availability_type === 'MADE_TO_ORDER' ? 'Làm theo yêu cầu · Kiểm tra lịch khi thanh toán'
            : (variant.availability_type==='SAME_DAY'?'Hoa trong ngày · Tồn có thể bán: ':'Tồn có thể bán hiện tại: ') + limit}</p>
          {/* Buy row */}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'flex-end' }}>
            <div>
              <label style={{ display: 'block', fontSize: '0.78rem', fontWeight: 600, color: 'var(--c-muted)', marginBottom: 6 }}>Số lượng</label>
              <div style={{ display: 'inline-flex', alignItems: 'center', border: '2px solid var(--c-border)', borderRadius: 10, overflow: 'hidden', background: 'var(--c-surface)' }}>
                <button type="button" aria-label="Giảm số lượng" disabled={saving || quantity <= 1} onClick={() => setQuantity(n => Math.max(1, n - 1))}
                  style={{ width: 36, height: 44, background: 'none', border: 'none', cursor: 'pointer', fontSize: '1.3rem', color: 'var(--c-text)', fontWeight: 700 }}>−</button>
                <span style={{ minWidth: 44, textAlign: 'center', fontWeight: 800, fontSize: '1.1rem', color: 'var(--c-text)' }}>{quantity}</span>
                <button type="button" aria-label="Tăng số lượng" disabled={saving || !canBuy || quantity >= limit} onClick={() => setQuantity(n => Math.min(limit, n + 1))}
                  style={{ width: 36, height: 44, background: 'none', border: 'none', cursor: 'pointer', fontSize: '1.3rem', color: 'var(--c-text)', fontWeight: 700 }}>+</button>
              </div>
            </div>
            <button className="addButton" onClick={() => addProduct(false)} disabled={!canBuy || saving || sessionLoading || pendingCheckout != null} title={!variant ? 'Vui lòng chọn mẫu trước' : ''}
              style={{ ...btnBase, flex: 1, minWidth: 160, padding: '14px 20px', background: variant ? 'linear-gradient(135deg, var(--c-primary) 0%, var(--c-primary-dark) 100%)' : 'var(--c-border)', color: variant ? '#fff' : 'var(--c-muted)', cursor: variant ? 'pointer' : 'not-allowed', boxShadow: variant ? '0 4px 20px var(--c-primary-glow)' : 'none' }}>
              <ShoppingBag size={18} /> {saving ? "Đang xử lý…" : "Thêm vào giỏ"}
            </button>
            <button className="buyButton" onClick={() => addProduct(true)} disabled={!canBuy || saving || sessionLoading || pendingCheckout != null}
              style={{ ...btnBase, padding: '14px 20px', border: `2px solid ${variant ? 'var(--c-primary)' : 'var(--c-border)'}`, background: 'transparent', color: variant ? 'var(--c-primary)' : 'var(--c-muted)', cursor: variant ? 'pointer' : 'not-allowed', whiteSpace: 'nowrap' }}>
              Mua ngay
            </button>
          </div>

          {pendingCheckout != null && <div role="status">
            Đã ghi vào giỏ. Cần tải lại trước khi thanh toán dòng vừa thêm.
            <button type="button" className="secondary" disabled={saving} onClick={resumeCheckout}>Tải lại giỏ</button>
            <Link to="/cart">Mở giỏ hàng</Link>
          </div>}
          {purchaseNotice && <p role="alert">{purchaseNotice}</p>}

          {/* Shop card */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 14, padding: '16px', background: 'var(--c-surface)', borderRadius: 14, border: '1px solid var(--c-border)', boxShadow: 'var(--shadow-card)' }}>
            <div style={{ width: 44, height: 44, borderRadius: '50%', background: 'var(--c-primary-light)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 24, flexShrink: 0 }}>🌸</div>
            <div style={{ flex: 1 }}>
              <b style={{ display: 'block', fontSize: '0.9rem', fontWeight: 700, color: 'var(--c-text)' }}><Link to={"/shop/" + product.shop_id}>{product.shop || "Cửa hàng"}</Link></b>
              <span style={{ fontSize: '0.78rem', color: 'var(--c-muted)' }}>Thông tin liên hệ được bảo mật</span>
            </div>
            <button onClick={() => {
              if (!user) return nav('/login')
              const vId = variant?.id || product.variants?.[0]?.id
              const vParam = vId ? `&pin_variant=${vId}` : ''
              const optParam = options?.length ? `&options=${options.map(o => o.id).join(',')}` : ''
              nav(`/messages?shop=${product.shop_id}&name=${encodeURIComponent(product.shop)}&pin_product=${product.id}${vParam}${optParam}`)
            }} style={{ display: 'flex', alignItems: 'center', gap: 6, padding: '8px 14px', borderRadius: 10, border: '1px solid var(--c-border)', background: 'transparent', color: 'var(--c-primary)', cursor: 'pointer', fontSize: '0.85rem', fontWeight: 600, whiteSpace: 'nowrap', transition: 'all 0.2s' }}>
              <MessageCircle size={14} /> Nhắn shop
            </button>
          </div>
        </div>
      </section>

      {/* Description */}
      <section style={{ maxWidth: 1200, margin: '0 auto', padding: '0 24px 32px' }}>
        <div style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', border: '1px solid var(--c-border)', padding: '32px', boxShadow: 'var(--shadow-card)' }}>
          <span style={{ fontSize: '0.72rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700 }}>CHI TIẾT SẢN PHẨM</span>
          <h2 style={{ fontFamily: 'var(--font-display)', fontSize: '1.5rem', color: 'var(--c-botanical)', margin: '4px 0 24px' }}>Thông tin từ người bán</h2>
          <div className="productDetailReviews">
            <div>
              <p style={{ color: 'var(--c-muted)', lineHeight: 1.8, marginBottom: 16 }}>{product.description || 'Người bán chưa cung cấp mô tả.'}</p>
            </div>
            <div style={{ background: 'var(--c-canvas)', borderRadius: 14, padding: 20 }}>
              {[['Chất liệu',materialLabel(product.material_type)],['Danh mục', product.category], ['Màu sắc', product.color || 'Theo mẫu'], ['Loại hoa', product.flower_type || 'Chưa cung cấp'], ['Phù hợp', product.occasion || 'Mọi dịp']].map(([k, v]) => (
                <div key={k} style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.88rem', padding: '10px 0', borderBottom: '1px solid var(--c-border)' }}>
                  <span style={{ color: 'var(--c-muted)' }}>{k}</span>
                  <b style={{ color: 'var(--c-text)' }}>{v}</b>
                </div>
              ))}
            </div>
          </div>
        </div>
      </section>

      {/* Reviews */}
      <section style={{ maxWidth: 1200, margin: '0 auto', padding: '0 24px 40px' }}>
        <div style={{ background: 'var(--c-surface)', borderRadius: 'var(--r-xl)', border: '1px solid var(--c-border)', padding: '32px', boxShadow: 'var(--shadow-card)' }}>
          <span style={{ fontSize: '0.72rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700 }}>ĐÁNH GIÁ</span>
          <h2 style={{ fontFamily: 'var(--font-display)', fontSize: '1.5rem', color: 'var(--c-botanical)', margin: '4px 0 24px' }}>Chia sẻ từ khách hàng đã mua</h2>
          <div style={{ display: 'flex', gap: 20, marginBottom: 24, padding: 20, background: 'var(--c-canvas)', borderRadius: 14, alignItems: 'center', flexWrap: 'wrap' }}>
            <div style={{ textAlign: 'center', flexShrink: 0 }}>
              {rating != null && <strong style={{ display: 'block', fontSize: '3rem', color: '#F59E0B', fontWeight: 800, lineHeight: 1 }}>{rating.toFixed(1)}</strong>}
              <Stars value={rating} />
              <span style={{ display: 'block', fontSize: '0.78rem', color: 'var(--c-muted)', marginTop: 4 }}>{reviews.toLocaleString('vi-VN')} đánh giá</span>
            </div>
            {reviewSummary?.summary && (
              <div style={{ flex: 1, background: 'var(--c-surface)', borderRadius: 12, padding: '14px 18px', border: '1px solid var(--c-border)', minWidth: 200 }}>
                <b style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: '0.88rem', color: 'var(--c-botanical)', marginBottom: 6 }}>Thống kê đánh giá</b>
                <p style={{ margin: 0, fontSize: '0.88rem', color: 'var(--c-text)', lineHeight: 1.65 }}>{reviewSummary.summary}</p>
                {reviewSummary.highlights?.map(item => <small key={item} style={{ display: 'block', color: 'var(--c-sage)', marginTop: 4 }}>✓ {item}</small>)}
              </div>
            )}
          </div>
          {user && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '10px 16px', background: 'var(--c-primary-light)', borderRadius: 10, marginBottom: 20, fontSize: '0.85rem', color: 'var(--c-primary)' }}>
              <Star size={14} /> Sau khi xác nhận đã nhận đủ hoa và đối chiếu chứng từ giao, bạn có thể đánh giá tại <Link to="/profile" style={{ color: 'var(--c-primary)', fontWeight: 700 }}>Đơn mua</Link>.
            </div>
          )}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            {(reviewsList || []).map(review => (
              <article key={review.id} style={{ display: 'flex', gap: 14, padding: '16px', background: 'var(--c-canvas)', borderRadius: 12, border: '1px solid var(--c-border)' }}>
                <div style={{ width: 42, height: 42, borderRadius: '50%', background: 'var(--c-primary)', color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center', fontWeight: 700, fontSize: '1.1rem', flexShrink: 0 }}>
                  {(review.customer_name || 'K')[0]}
                </div>
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4, flexWrap: 'wrap' }}>
                    <b style={{ fontSize: '0.9rem', fontWeight: 700, color: 'var(--c-text)' }}>{review.customer_name || 'Khách hàng'}</b>
                    <Stars value={review.rating} />
                    <small style={{ color: 'var(--c-muted)', fontSize: '0.78rem' }}>Đã mua · {new Date(review.created_at).toLocaleDateString('vi-VN')}</small>
                  </div>
                  <p style={{ margin: 0, fontSize: '0.9rem', color: 'var(--c-text)', lineHeight: 1.65 }}>{review.comment || 'Khách hàng không để lại nhận xét.'}</p>
                  <ReviewImages row={review} />
                </div>
              </article>
            ))}
          </div>
        </div>
      </section>

      {/* Related */}
      {related.length > 0 && (
        <section style={{ maxWidth: 1200, margin: '0 auto', padding: '0 24px 60px' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-end', marginBottom: 24 }}>
            <div>
              <span style={{ fontSize: '0.72rem', letterSpacing: '0.08em', textTransform: 'uppercase', color: 'var(--c-primary)', fontWeight: 700 }}>KHÁM PHÁ THÊM</span>
              <h2 style={{ fontFamily: 'var(--font-display)', fontSize: '1.75rem', color: 'var(--c-botanical)', margin: '4px 0 0' }}>Có thể bạn cũng thích</h2>
            </div>
            <Link to="/search" style={{ color: 'var(--c-primary)', fontWeight: 600, textDecoration: 'none' }}>Xem thêm →</Link>
          </div>
          <div className="grid marketplaceProductGrid">{related.map(item => <ProductCard p={item} key={item.id} />)}</div>
        </section>
      )}

      {zoomedMedia && (
        <dialog ref={zoomDialog} className="productMediaDialog" aria-label="Ảnh và video sản phẩm"
          onClick={event => { if (event.target === event.currentTarget) closeZoom() }}
          onCancel={event => { event.preventDefault(); closeZoom() }}>
          <button type="button" className="productMediaClose" autoFocus onClick={closeZoom} aria-label="Đóng"><X size={22} /></button>
          {zoomedMedia.type === 'video' ? (
            <video key={zoomedMedia.url} ref={dialogVideoRef} src={zoomedMedia.url} controls autoPlay playsInline preload="auto"
              muted={isVideoMuted} onPlay={() => mainVideoRef.current?.pause()}
              onLoadedMetadata={event => { event.currentTarget.currentTime = Math.min(zoomedMedia.time || 0, event.currentTarget.duration || 0) }}
              onEnded={finishVideo} onError={videoFailed} />
          ) : failedImages[zoomedMedia.url] ? <p>Ảnh không khả dụng.</p> : (
            <img src={zoomedMedia.url} alt={`${product.name} - ảnh phóng to`} onError={() => markImageFailed(zoomedMedia.url)} />
          )}
        </dialog>
      )}
    </main>
  )
}
