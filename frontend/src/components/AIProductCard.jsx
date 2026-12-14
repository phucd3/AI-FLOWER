import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronRight, GitCompare, Package, Sparkles, Star, Truck } from 'lucide-react'
import { formatMoney } from '../services/aiService'
import { getAIEligibility, unitLabel } from '../utils/aiEligibility'
import SoldQuantity from './SoldQuantity'
import { useStore } from '../context/StoreContext'
import { productSoldEvidence, materialLabel } from '../utils/storefrontProduct'

export default function AIProductCard({ p, compact = false, onAdd, onCompare }) {
  const { products } = useStore() || {}
  const storeProduct = products?.find(item => item.id === p.id)
  const sold = productSoldEvidence(p, storeProduct)
  const imageUrl = p.image_url || (p.image_urls && p.image_urls[0]) || storeProduct?.image_url || (storeProduct?.image_urls && storeProduct.image_urls[0]) || null
  const [imgFailed, setImgFailed] = useState(false)
  const [adding, setAdding] = useState(false)
  const [addError, setAddError] = useState('')
  const [added, setAdded] = useState(false)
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
    setAdded(false)
    try {
      await onAdd(p, selectedVariant, [], Number(orderQuantity))
      setAdded(true)
    } catch (error) {
      setAddError(error?.message || 'Không thể thêm sản phẩm vào giỏ.')
    } finally {
      setAdding(false)
    }
  }

  const matchedVariantId = p.selected_variant_id || p.displayVariantId || null
  const detailPath = matchedVariantId ? `/product/${p.id}?variant=${encodeURIComponent(matchedVariantId)}` : `/product/${p.id}`
  const hasMadeToOrder = (p.variants || []).some(v => v.availability_type === 'MADE_TO_ORDER')
  const stockLabel = p.stock > 0 ? `${p.stock} sản phẩm` : hasMadeToOrder ? 'Làm theo đơn' : 'Hết hàng'
  const priceLabel = p.displayPrice != null
    ? formatMoney(p.displayPrice)
    : (p.minPrice === p.maxPrice ? formatMoney(p.minPrice) : `${formatMoney(p.minPrice)} – ${formatMoney(p.maxPrice)}`)

  return <div className={`chatProduct ${compact ? 'compactProduct' : 'richProduct'}`} data-testid="ai-product-card">
    {p.material_type&&<small>{materialLabel(p.material_type)}</small>}
    <div className="chatProductTop">
      <Link to={detailPath} className="chatProductMain">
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
    <SoldQuantity value={sold.value} status={sold.status}/>
    <div className="chatMetaGrid">
      <div><strong>{priceLabel}</strong><small>{p.selected_variant_name || p.displayVariant?.name || (p.variants?.length > 1 ? `${p.variants.length} biến thể` : 'Khoảng giá')}</small></div>
      <div>{p.reviews > 0 && p.rating != null ? <><strong><Star size={12} fill="currentColor"/> {p.rating}</strong><small>{p.reviews} đánh giá</small></> : <small>Chưa có đánh giá</small>}</div>
      <div><strong><Truck size={12}/> {p.deliveryLabel}</strong><small>Ngày giao</small></div>
      {!compact && <div><strong><Package size={12}/> {stockLabel}</strong><small>Tồn tổng tham khảo</small></div>}
    </div>
    {!compact && p.recommendationReason && <div className="reason"><Sparkles size={11}/> {p.recommendationReason}</div>}
    {eligibility.canAddToCart ? (
      <div className="aiEligibility confirmed" role="status" aria-live="polite">
        <b>{eligibility.label}</b>
        <small>{eligibility.message}</small>
        {p.selected_variant_name && <small>{`${p.selected_variant_name} · Số lượng đặt ${orderQuantity ?? '—'} · ${unitLabel(p.requested_unit)}`}</small>}
      </div>
    ) : compact ? (
      <div className="aiEligibility compactEligibility" role="status" aria-live="polite">
        <small>{eligibility.label === 'Chưa xác minh' || eligibility.label === 'Chưa xác minh khả năng đặt hàng' ? 'Chọn mẫu & ngày giao tại trang chi tiết' : eligibility.label}</small>
      </div>
    ) : (
      <details className="aiEligibility">
        <summary>{eligibility.label}</summary>
        <small>{eligibility.message}</small>
        {p.selected_variant_name && <small>{`${p.selected_variant_name} · Số lượng đặt ${orderQuantity ?? '—'} · ${unitLabel(p.requested_unit)}`}</small>}
      </details>
    )}
    <div className="chatProductActions">
      <Link className="chatDetail" to={detailPath}>Xem chi tiết <ChevronRight size={13}/></Link>
      {onCompare && <button type="button" className="chatCompare" onClick={() => onCompare(p)} aria-label={`So sánh ${p.name}`}><GitCompare size={13}/> So sánh</button>}
      {canAdd && onAdd && <button className="primary" type="button" onClick={addSelectedVariant} disabled={adding}>
        {adding ? 'Đang thêm vào giỏ…' : 'Thêm vào giỏ'}
      </button>}
    </div>
    {addError && <div className="formError" role="alert">{addError}</div>}
    {added && <small role="status">Đã thêm vào giỏ.</small>}
  </div>
}
