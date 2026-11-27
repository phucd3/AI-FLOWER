import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronRight, Package, Sparkles, Star, Truck } from 'lucide-react'
import { formatMoney } from '../services/aiService'
import { getAIEligibility, unitLabel } from '../utils/aiEligibility'
import { useStore } from '../context/StoreContext'

export default function AIProductCard({ p, compact = false, onAdd }) {
  const { products } = useStore() || {}
  const storeProduct = products?.find(item => item.id === p.id)
  const imageUrl = p.image_url || (p.image_urls && p.image_urls[0]) || storeProduct?.image_url || (storeProduct?.image_urls && storeProduct.image_urls[0]) || null
  const [imgFailed, setImgFailed] = useState(false)
  const [adding, setAdding] = useState(false)
  const [addError, setAddError] = useState('')
  const selection = {
    variantId: p.selected_variant_id ?? '',
    quantity: p.requested_quantity ?? '',
    unit: p.requested_unit ?? '',
  }
  const eligibility = getAIEligibility(p, selection)
  const selectedVariant = p.variants?.find(v => String(v.id) === String(p.selected_variant_id))
  const orderQuantity = p.selected_variant_order_quantity
  const canAdd = eligibility.canAddToCart && Boolean(selectedVariant) && Number.isInteger(Number(orderQuantity)) && Number(orderQuantity) > 0

  const addSelectedVariant = async () => {
    if (!canAdd || !onAdd || adding) return
    setAdding(true)
    setAddError('')
    try {
      await onAdd(p, selectedVariant, [], Number(orderQuantity))
    } catch (error) {
      setAddError(error?.message || 'Không thể thêm sản phẩm vào giỏ.')
    } finally {
      setAdding(false)
    }
  }

  const priceLabel = p.displayPrice != null
    ? formatMoney(p.displayPrice)
    : (p.minPrice === p.maxPrice ? formatMoney(p.minPrice) : `${formatMoney(p.minPrice)} – ${formatMoney(p.maxPrice)}`)

  return <div className={`chatProduct ${compact ? 'compactProduct' : 'richProduct'}`} data-testid="ai-product-card">
    <div className="chatProductTop">
      <Link to={`/product/${p.id}`} className="chatProductMain">
        {imageUrl && !imgFailed ? (
          <div className="chatProductThumbWrap">
            <img className="chatProductThumb" src={imageUrl} alt={p.name} onError={() => setImgFailed(true)} />
          </div>
        ) : (
          <span className="chatProductEmoji">{p.emoji || '🌸'}</span>
        )}
        <div className="chatProductInfo"><b>{p.name}</b><small>{p.shop}</small></div>
      </Link>
    </div>
    <div className="chatMetaGrid">
      <div><strong>{priceLabel}</strong><small>{p.displayVariant ? 'Giá theo ngân sách' : 'Khoảng giá'}</small></div>
      <div>{p.reviews > 0 && p.rating != null ? <><strong><Star size={12} fill="currentColor"/> {p.rating}</strong><small>{p.reviews} đánh giá</small></> : <small>Chưa có đánh giá</small>}</div>
      <div><strong><Truck size={12}/> {p.deliveryLabel}</strong><small>Ngày giao</small></div>
      {!compact && <div><strong><Package size={12}/> {p.stock > 0 ? `${p.stock} sản phẩm` : 'Theo lịch đặt'}</strong><small>Tồn tổng tham khảo</small></div>}
    </div>
    {!compact && p.recommendationReason && <div className="reason"><Sparkles size={11}/> {p.recommendationReason}</div>}
    {eligibility.canAddToCart ? (
      <div className="aiEligibility confirmed" role="status" aria-live="polite">
        <b>{eligibility.label}</b>
        <small>{eligibility.message}</small>
        {p.selected_variant_name && <small>{`${p.selected_variant_name} · ${orderQuantity ?? '—'} variant cần đặt · ${unitLabel(p.requested_unit)}`}</small>}
      </div>
    ) : compact ? (
      <div className="aiEligibility compactEligibility" role="status" aria-live="polite">
        <small>{eligibility.label === 'Chưa xác minh' || eligibility.label === 'Chưa xác minh khả năng đặt hàng' ? 'Chọn mẫu & ngày giao tại trang chi tiết' : eligibility.label}</small>
      </div>
    ) : (
      <div className="aiEligibility" role="status" aria-live="polite">
        <b>{eligibility.label}</b>
        <small>{eligibility.message}</small>
        {p.selected_variant_name && <small>{`${p.selected_variant_name} · ${orderQuantity ?? '—'} variant cần đặt · ${unitLabel(p.requested_unit)}`}</small>}
      </div>
    )}
    {canAdd && onAdd && <button className="primary" type="button" onClick={addSelectedVariant} disabled={adding}>
      {adding ? 'Đang thêm vào giỏ…' : 'Thêm vào giỏ'}
    </button>}
    {addError && <div className="formError" role="alert">{addError}</div>}
    <Link className="chatDetail" to={`/product/${p.id}`}>Xem chi tiết để chọn <ChevronRight size={13}/></Link>
  </div>
}
