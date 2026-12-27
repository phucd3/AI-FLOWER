import { Star, ShoppingBag, Zap } from 'lucide-react'
import { Link, useNavigate } from 'react-router-dom'
import { useId, useRef, useState } from 'react'
import { formatProductPrice, productPrice, materialLabel, variantPrice } from '../utils/storefrontProduct'
import { catalogCardDescription, quickAddQuantity, quickAddVariants } from '../utils/catalogQuickAdd'
import { useStore } from '../context/StoreContext'
import { COMMERCIAL_LIVE } from '../services/api'
import SoldQuantity from './SoldQuantity'

export default function ProductCard({ p, detailLabel = 'Xem chi tiết', detailPath = `/product/${p.id}` }) {
  const [failedImage, setFailedImage] = useState(null)
  const [variantId, setVariantId] = useState('')
  const [quantity, setQuantity] = useState('1')
  const [adding, setAdding] = useState(false)
  const [feedback, setFeedback] = useState(null)
  const inFlight = useRef(false)
  const feedbackId = useId()
  const nav = useNavigate()
  const { user, cart, cartStatus, loading, storefrontMode, storefrontModeStatus, addToCart } = useStore()
  const variants = quickAddVariants(p)
  const variant = variants.length === 1 ? variants[0] : variants.find(item => String(item.id) === variantId)
  const selectedPrice = variant && variantPrice(variant)
  const price = productPrice(p)
  const description = catalogCardDescription(p, storefrontMode?.academic_test)
  const mayAdd = storefrontMode?.demo_read_only !== true && (!user || user.role === 'CUSTOMER')
  const canChoose = mayAdd && variants.length > 0
  const cartUnverified = user && cartStatus !== 'ready'
  const ready = !loading && (!COMMERCIAL_LIVE || storefrontModeStatus === 'ready')
  const resetFeedback = () => setFeedback(null)

  const add = async event => {
    event.preventDefault()
    // A synchronous lock covers repeated keyboard activation and pending saves.
    // Pointer click counts also cover a second click after a very fast response.
    if (!ready || !canChoose || cartUnverified || inFlight.current || event.nativeEvent.detail > 1) return
    const selection = quickAddQuantity(quantity, p, variant, cart)
    if (selection.error) {
      setFeedback({ error: true, text: selection.error })
      return
    }
    if (!user) {
      const resumePath = `/product/${p.id}?variant=${variant.id}`
      nav('/login', { state: { from: resumePath } })
      return
    }
    inFlight.current = true
    setAdding(true)
    resetFeedback()
    try {
      const result = await addToCart(p, variant, [], selection.quantity)
      setFeedback({ text: result.refreshed ? 'Đã thêm vào giỏ.' : 'Đã ghi vào giỏ. Hãy mở giỏ để kiểm tra.' })
    } catch (error) {
      setFeedback({
        error: true,
        text: error.status === 409 ? 'Mẫu hoặc số lượng vừa thay đổi. Xem chi tiết để kiểm tra.' :
          'Chưa xác nhận được việc thêm. Hãy kiểm tra giỏ trước khi thử lại.',
      })
    } finally {
      inFlight.current = false
      setAdding(false)
    }
  }

  return (
    <article className="card productCard">
      <div className="photo">
        <Link className="productCardPhotoLink" to={detailPath} aria-label={`Xem ảnh và chi tiết ${p.name}`}>
          {p.image_url && p.image_url !== failedImage
            ? <img className="productImage" src={p.image_url} alt={p.name} loading="lazy" onError={() => setFailedImage(p.image_url)} />
            : <div className="flower" aria-hidden="true">{p.emoji || '🌸'}</div>}
        </Link>
        {p.express_delivery && <span className="productCardExpress"><Zap size={10} aria-hidden="true"/> Có hỗ trợ giao nhanh</span>}
        {p.category && <span className="tag">{p.category}</span>}
      </div>
      <div className="cardBody">
        <div className="shop">{p.shop}</div>
        <h3><Link className="productCardLink" to={detailPath} aria-label={`Xem chi tiết ${p.name}`}>{p.name}</Link></h3>
        <p className="marketplaceCardDescription">{description}</p>
        <div className="productCardEvidence">
          <div className="rating">
            {p.reviews > 0 && p.rating != null ? <>
              <Star size={13} fill="currentColor" aria-hidden="true" /> {p.rating} · {p.reviews} đánh giá
            </> : 'Chưa có đánh giá'}
          </div>
          {p.material_type && <small>{materialLabel(p.material_type)}</small>}
          <SoldQuantity value={p.sold_quantity} status={p.sold_quantity_status}/>
        </div>
        <div className="cardBottom">
          <strong>{selectedPrice ? formatProductPrice(selectedPrice) : price ? (price.min !== price.max ? 'Từ ' : '') + formatProductPrice(price.min) : 'Chưa thể đặt'}</strong>
          {mayAdd && <form className="productQuickAdd" onSubmit={add} aria-label={`Thêm vào giỏ ${p.name}`} noValidate>
            <div className="productQuickFields">
              {variants.length > 1
                ? <select aria-label={`Chọn mẫu ${p.name}`} value={variant ? String(variant.id) : ''} disabled={adding} onChange={event => { setVariantId(event.target.value); resetFeedback() }}>
                  <option value="">Chọn mẫu</option>
                  {variants.map(option => <option key={option.id} value={option.id}>{option.name} · {formatProductPrice(variantPrice(option))}</option>)}
                </select>
                : <small className="productQuickVariant" title={variant?.name}>{variant?.name || 'Chưa có mẫu để đặt'}</small>}
              {canChoose && <input type="text" inputMode="numeric" aria-label={`Số lượng ${p.name}`} value={quantity} disabled={adding}
                aria-describedby={feedback?.error ? feedbackId : undefined} onChange={event => { setQuantity(event.target.value); resetFeedback() }} />}
            </div>
            <button type="submit" className="primary productQuickButton" disabled={!ready || !canChoose || adding || cartUnverified}
              onClick={event => { if (event.detail > 1) event.preventDefault() }}>
              <ShoppingBag size={14} aria-hidden="true"/> {adding ? 'Đang thêm…' : 'Thêm vào giỏ'}
            </button>
            <small className="productQuickFeedback" id={feedbackId} role={feedback?.error ? 'alert' : 'status'}>{feedback?.text}</small>
          </form>}
          <Link className="cardHint" to={detailPath} aria-label={`Xem chi tiết và chọn mẫu ${p.name}`}>{detailLabel}</Link>
        </div>
      </div>
    </article>
  )
}
